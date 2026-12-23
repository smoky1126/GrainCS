"""Phase 3 Gmail Connector:
- OAuth2 connection & auto-refreshing access tokens (read/send for CS mailbox receiving cs@ & hello@)
- Incremental sync with mailbox tagging (cs@ vs hello@), Shopify contact form parsing, & attachment metadata
- Inline attachment byte proxy (for viewing customer FPS/PayMe payment proof screenshots inside GrainCS)
- Threaded RFC 2822 reply sender (supports Gmail 'Send mail as' group alias)
- 'Learn Tone from Sent Emails' importer to seed inbox_style_samples from real past CS replies
"""

from __future__ import annotations

import base64
import email.utils
import html
import json
import re
import time
from datetime import datetime, timedelta, timezone
from email.header import Header
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from backend.config import ROOT, AppSettings
from backend.db import get_conn, log_sync, utc_now_iso
from backend.services.inbox_service import (
    CONSUMER_EMAIL_DOMAINS,
    auto_resolve_stale_open_threads,
    detect_payment_proof,
    find_matching_orders,
    load_blocked_sender_patterns,
    parse_shopify_contact_form,
    record_outbound_message,
    upsert_inbound_message,
)
from backend.services.kb_service import add_style_sample

# Known automated / platform / logistics / SaaS / bank / tech vendor domains.
# Real bakery customers do NOT email from these (Shopify Contact Us forms are
# whitelisted BEFORE this check; consumer webmail like gmail.com & root icloud.com
# are NEVER in this list).
NON_CUSTOMER_DOMAINS = frozenset(
    {
        # E-commerce & store ops platforms
        "shopify.com",
        "shopifyemail.com",
        "bundler.app",
        "zapiet.com",
        "zapier.com",
        "klaviyo.com",
        "mailchimp.com",
        "mandrillapp.com",
        "judge.me",
        "yotpo.com",
        "omnisend.com",
        "shoplineapp.com",
        "boutir.com",
        # Delivery & logistics platforms
        "lalamove.com",
        "lalamove.com.hk",
        "gogox.com",
        "gogovan.com.hk",
        "zeek.one",
        "sf-express.com",
        "dhl.com",
        "fedex.com",
        "ups.com",
        "foodpanda.hk",
        "foodpanda.com",
        "deliveroo.hk",
        "deliveroo.com",
        "keeta.com",
        "openrice.com",
        "uber.com",
        "grab.com",
        # Apple / Google / Tech / Cloud / Dev / Productivity SaaS
        "apple.com",
        "apple.com.hk",
        "itunes.com",
        "google.com",
        "youtube.com",
        "cloudflare.com",
        "github.com",
        "vercel.com",
        "microsoft.com",
        "office.com",
        "adobe.com",
        "canva.com",
        "figma.com",
        "notion.so",
        "slack.com",
        "zoom.us",
        "dropbox.com",
        "docusign.com",
        "docusign.net",
        "atlassian.com",
        "linear.app",
        "openai.com",
        "anthropic.com",
        "namecheap.com",
        "godaddy.com",
        "wix.com",
        "squarespace.com",
        "wordpress.com",
        "hubspot.com",
        "zendesk.com",
        "intercom.io",
        "intercom-mail.com",
        "freshdesk.com",
        "typeform.com",
        "calendly.com",
        "trello.com",
        "asana.com",
        "airtable.com",
        "monday.com",
        "amazon.com",
        "amazonses.com",
        "sendgrid.net",
        "twilio.com",
        "ycloud.com",
        # Social / Ad networks
        "meta.com",
        "facebookmail.com",
        "facebook.com",
        "instagram.com",
        "whatsapp.com",
        "linkedin.com",
        "tiktok.com",
        "pinterest.com",
        "twitter.com",
        "x.com",
        # Payments / Accounting / Banks (automated statements & receipts)
        "stripe.com",
        "paypal.com",
        "asiapay.com",
        "paydollar.com",
        "mpay.com.hk",
        "xero.com",
        "intuit.com",
        "quickbooks.com",
        "airwallex.com",
        "wise.com",
        "payoneer.com",
        "hsbc.com.hk",
        "hangseng.com",
        "bochk.com",
        "dbs.com",
        "sc.com",
        "citibank.com.hk",
        "za.group",
        "mox.com",
        "octopus.com.hk",
    }
)

# Subdomains of consumer providers that are strictly system-generated (e.g. insideicloud.icloud.com),
# while root @icloud.com remains allowed for real human customers.
NON_CUSTOMER_SUBDOMAIN_SUFFIXES = (
    ".icloud.com",
)

NOISE_LOCAL_PART_RE = re.compile(
    r"^(?:"
    r"no[-_.]?reply|donotreply|do[-_.]?not[-_.]?reply|.+[-_.]no[-_.]?reply"
    r"|mailer[-_.]?daemon|postmaster|bounce[s]?|bounces\+.*"
    r"|notification[s]?|notify|.+[-_.]notification[s]?"
    r"|newsletter[s]?|news|marketing|promo|promotions|updates|digest"
    r"|automated|auto[-_.]?reply|autoresponder"
    r"|billing|invoice[s]?|receipt[s]?|payout[s]?|payment[s]?|statements?"
    r"|alert[s]?|security|mailer|daemon|system|robot|bot"
    r"|appleid|icloud|insideapple|workspace[-_.]?noreply|cloudplatform[-_.]?noreply"
    r")(?:[-_.+].*)?$",
    re.I,
)

# Bulk/ESP headers that normal human senders never attach, even when routed through Google Groups
BULK_ESP_HEADERS = (
    "feedback-id",
    "x-sg-eid",
    "x-mailgun-sid",
    "x-ses-outgoing",
    "x-mc-user",
    "x-klaviyo-message-id",
    "x-campaign-id",
    "x-campaignid",
    "list-unsubscribe-post",
    "x-marketo-id",
    "x-hubspot-mid",
)

JUNK_SUBJECT_KEYWORDS = (
    "unsubscribe",
    "newsletter",
    "limited time offer",
    "special offer",
    "black friday",
    "cyber monday",
    "seo service",
    "backlink",
    "guest post",
    "web design proposal",
    "increase your traffic",
    "security alert",
    "new sign-in",
    "verify your email",
    "verification code",
    "one-time password",
    "otp code",
    "subscription renewed",
    "two-factor",
    "2-step verification",
    "password reset",
    "suspicious login",
    "login alert",
    "storage is almost full",
    "icloud storage",
    "icloud+",
    "icloud 儲存空間",
    "icloud 照片",
    "your apple",
    "apple id",
    "your receipt from",
    "payment receipt from",
    "lalamove",
    "trip summary",
    "your invoice",
    "tax invoice",
    "billing statement",
    "monthly statement",
    "weekly summary",
    "daily digest",
    "payout sent",
    "plan will renew soon",
    "update to shopify",
    "shopify payments",
    "whatsapp usernames",
    "for lease",
    "advertising billboard",
    "business awards",
    "automatic reply",
    "out of office",
    "退訂",
    "電子報",
    "廣告合作",
    "推廣優惠",
    "安全快訊",
    "驗證碼",
    "儲存空間已滿",
    "儲存空間即將已滿",
    "登入通知",
    "密碼重設",
    "系統通知",
    "自動回覆",
    "月結單",
    "電子帳單",
    "付款收據",
    "信用卡代碼化",
    "推廣活動",
    "約章",
)

# Known automated/vendor sender display names (after stripping Google Groups "'Name' via Group")
NON_CUSTOMER_DISPLAY_NAMES = frozenset(
    {
        "icloud",
        "apple",
        "shopify",
        "shopify billing",
        "zapier",
        "zapier billing",
        "lalamove",
        "asiapay",
        "whatsapp for business",
        "bundler.app support",
        "google",
        "google workspace",
        "google cloud",
        "stripe",
        "paypal",
        "xero",
        "canva",
        "meta",
        "meta for business",
        "facebook",
        "instagram",
        "mailchimp",
        "klaviyo",
        "cloudflare",
        "zapiet",
        "dropbox",
        "docusign",
        "zoom",
        "slack",
    }
)

# Automated store order notifications (when NOT a customer reply starting with Re:/回覆)
AUTOMATED_STORE_SUBJECT_RE = re.compile(
    r"^(?:"
    r"order\s*#?\d+\s+(?:confirmed|placed|canceled|cancelled|refunded|fulfilled|updated)\b"
    r"|訂單\s*#?\d+\s*(?:已確認|已成立|已取消|已退款|已出貨|已完成)"
    r"|balance\s+paid\s+for\s+order\s*#?\d+"
    r"|new\s+order\s*#?\d+"
    r"|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)\s+\d{1,2},?\s+\d{4}\s+bill\s+for\b"
    r")",
    re.I,
)

GROUP_VIA_NAME_RE = re.compile(r"^['\"]?(.+?)['\"]?\s+via\s+.+$", re.I)
GROUP_SUBJ_PREFIX_RE = re.compile(r"^(?:\[[^\]]{1,24}\]\s*)+")
HUMAN_REPLY_PREFIX_RE = re.compile(r"^(?:re|fwd|fw|回覆|回复|轉寄|转发)\s*[:：︰]", re.I)


def clean_group_display_name(raw_name: str) -> str:
    """Strip Google Workspace Groups DMARC rewrite wrapper: \"'Jane Wong' via CS\" -> 'Jane Wong'."""
    name = (raw_name or "").strip().strip('"').strip()
    m = GROUP_VIA_NAME_RE.match(name)
    if m:
        name = m.group(1).strip().strip("'\"")
    return name


def strip_group_subject_prefix(subject: str) -> str:
    """Strip Google Groups subject prefix tags like '[CS] ' or '[Hello] '."""
    return GROUP_SUBJ_PREFIX_RE.sub("", (subject or "").strip()).strip()


def resolve_real_gmail_sender(
    headers_map: dict[str, str],
    cs_mailboxes: tuple[str, ...] = (),
) -> tuple[str, str]:
    """Recover the true sender (name, email) even when Google Workspace Groups DMARC-rewrites
    `From:` to \"'Original Sender' via CS <cs@company.com>\".

    Inspects X-Original-Sender, X-Original-From, Reply-To, and embedded email in the via-display-name.
    """
    from_raw = headers_map.get("from", "")
    raw_name, from_addr = email.utils.parseaddr(from_raw)
    clean_name = clean_group_display_name(raw_name)
    from_addr_low = (from_addr or "").strip().lower()
    cs_set = {m.strip().lower() for m in cs_mailboxes if m.strip()}

    is_group_rewritten = bool(
        (from_addr_low and from_addr_low in cs_set)
        or GROUP_VIA_NAME_RE.match((raw_name or "").strip().strip('"'))
    )
    if not is_group_rewritten:
        return (clean_name or from_addr_low, from_addr_low)

    # Try headers where Google Groups preserves the original sender address
    for hdr_key in ("x-original-sender", "x-original-from", "reply-to"):
        val = headers_map.get(hdr_key, "")
        if not val:
            continue
        for part in val.split(","):
            cand_name, cand_addr = email.utils.parseaddr(part)
            cand_low = (cand_addr or "").strip().lower()
            if cand_low and "@" in cand_low and cand_low not in cs_set:
                return (clean_name or clean_group_display_name(cand_name) or cand_low, cand_low)

    # Fallback: sometimes Google Groups puts the email right inside "'user@yahoo.com' via CS"
    m_emb = re.search(r"([a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,})", clean_name, re.I)
    if m_emb:
        emb = m_emb.group(1).strip().lower()
        if emb not in cs_set:
            return (clean_name, emb)

    return (clean_name or from_addr_low, from_addr_low)

# Gmail search query exclusions for high-volume non-customer senders so maxResults
# pulls real customer inquiries instead of filling up with Apple/Lalamove receipts.
GMAIL_QUERY_EXCLUDES = (
    "-from:lalamove.com",
    "-from:apple.com",
    "-from:insideicloud.icloud.com",
    "-from:itunes.com",
    "-from:mailer-daemon",
    "-from:google.com",
    "-from:facebookmail.com",
    "-from:linkedin.com",
)


def _match_non_customer_domain(sender_addr: str) -> str:
    """Return matched vendor domain if sender belongs to a known non-customer platform/vendor."""
    addr = (sender_addr or "").strip().lower()
    if "@" not in addr:
        return ""
    domain = addr.split("@", 1)[1].strip().rstrip(".")
    if not domain or domain in CONSUMER_EMAIL_DOMAINS:
        return ""
    for sub_suffix in NON_CUSTOMER_SUBDOMAIN_SUFFIXES:
        if domain.endswith(sub_suffix):
            return domain
    if domain in NON_CUSTOMER_DOMAINS:
        return domain
    for vendor in NON_CUSTOMER_DOMAINS:
        if domain.endswith(f".{vendor}"):
            return vendor
    return ""


def _match_blocked_pattern(sender_addr: str, blocked_patterns: set[str]) -> str:
    addr = (sender_addr or "").strip().lower()
    if not addr or not blocked_patterns:
        return ""
    if addr in blocked_patterns:
        return addr
    if "@" in addr:
        domain = addr.split("@", 1)[1].strip().lower()
        if f"@{domain}" in blocked_patterns:
            return f"@{domain}"
        for pat in blocked_patterns:
            if pat.startswith("@") and domain.endswith(f".{pat[1:]}"):
                return pat
    return ""


def match_allowed_cs_mailbox(headers_map: dict[str, str], cs_mailboxes: tuple[str, ...]) -> str:
    """Strictly verify an email actually belongs to an allowed CS group mailbox (e.g. cs@ / hello@).
    Returns mailbox tag (e.g. 'cs@' or 'hello@'), or '' if it is a personal/non-CS email (MUST DROP!).
    """
    if not cs_mailboxes:
        return ""
    envelope = " ".join(
        [
            headers_map.get("to", ""),
            headers_map.get("cc", ""),
            headers_map.get("delivered-to", ""),
            headers_map.get("x-original-to", ""),
            headers_map.get("list-id", ""),
            headers_map.get("from", ""),
        ]
    ).lower()
    for addr in cs_mailboxes:
        clean = addr.strip().lower()
        if not clean or "@" not in clean:
            continue
        group_list_id = clean.replace("@", ".")
        if clean in envelope or group_list_id in envelope:
            return clean.split("@", 1)[0] + "@"
    return ""


def is_likely_junk_or_automated(
    headers_map: dict[str, str],
    sender_addr: str,
    subject: str,
    body_text: str,
    attachments: list[dict[str, Any]] | None = None,
    cs_mailboxes: tuple[str, ...] = (),
    blocked_patterns: set[str] | None = None,
    sender_name: str = "",
) -> tuple[bool, str]:
    """Filter out automated vendor notifications (Apple, iCloud, Lalamove, Shopify system alerts,
    SaaS billing/receipts), automated store order confirmations, newsletters, and cold spam —
    while NEVER dropping real Shopify Contact Us forms, real customer replies (Re:/回覆),
    real customer payment proofs, known Shopify customers, or human emails routed through
    our own Google Workspace Groups.
    """
    addr_low = (sender_addr or "").strip().lower()
    clean_name_low = clean_group_display_name(sender_name).lower()
    raw_subj = (subject or "").strip()
    clean_subj = strip_group_subject_prefix(raw_subj)
    subj_low = clean_subj.lower()
    local_part = addr_low.split("@", 1)[0] if "@" in addr_low else addr_low
    cs_set = {m.strip().lower() for m in cs_mailboxes if m.strip()}
    is_human_reply_or_fwd = bool(
        HUMAN_REPLY_PREFIX_RE.match(raw_subj) or HUMAN_REPLY_PREFIX_RE.match(clean_subj)
    )

    # Step 1 — Whitelist true Shopify Store Contact Us forms FIRST
    # (Shopify sends contact forms from mailer@shopify.com with Precedence: bulk).
    form = parse_shopify_contact_form(subject, body_text, addr_low)
    if form["is_contact_form"]:
        return False, ""

    # Step 2 — Hard Block: CS-blocked custom senders/domains
    if blocked_patterns is None:
        try:
            blocked_patterns = load_blocked_sender_patterns()
        except Exception:
            blocked_patterns = set()
    blocked_hit = _match_blocked_pattern(addr_low, blocked_patterns)
    if blocked_hit:
        return True, f"blocked-sender:{blocked_hit}"

    # Step 3 — Hard Block: Known non-customer vendor/platform/logistics/tech domains & display names
    # (Runs BEFORE payment-proof detection so Apple/iCloud/Lalamove/Shopify receipts are NEVER whitelisted!)
    vendor_hit = _match_non_customer_domain(addr_low)
    if vendor_hit:
        return True, f"vendor-domain:{vendor_hit}"

    if clean_name_low and (
        clean_name_low in NON_CUSTOMER_DISPLAY_NAMES
        or clean_name_low.endswith("(shopify)")
        or "shopify billing" in clean_name_low
        or "zapier billing" in clean_name_low
    ):
        return True, f"vendor-name:{clean_name_low}"

    # Step 3b — Hard Block: Automated store order confirmations / billing alerts (NOT human replies!)
    if not is_human_reply_or_fwd and AUTOMATED_STORE_SUBJECT_RE.match(clean_subj):
        return True, "automated-store-notification"

    # Step 4 — Hard Block: Automated / system / billing / noreply sender local-parts
    if local_part and NOISE_LOCAL_PART_RE.match(local_part):
        return True, "noise-sender"

    # Step 5 — Hard Block: Explicit auto-submitted / auto-reply / bulk precedence headers
    auto_sub = headers_map.get("auto-submitted", "").lower()
    if auto_sub and auto_sub != "no":
        return True, f"auto-submitted:{auto_sub}"
    if headers_map.get("x-autoreply") or headers_map.get("x-autorespond"):
        return True, "auto-reply"
    prec = headers_map.get("precedence", "").lower()
    if any(p in prec for p in ("bulk", "junk", "auto_reply")):
        return True, f"precedence:{prec}"

    # Step 6 — Whitelist: Sender matches a real customer in local Shopify orders DB (never match own cs@ mailbox!)
    if addr_low and addr_low not in cs_set and find_matching_orders(customer_email=addr_low, limit=1):
        return False, ""

    # Step 7 — Whitelist: Customer payment proof (FPS / PayMe / bank slip) from a human sender
    if addr_low not in cs_set and detect_payment_proof(subject, body_text, attachments):
        return False, ""

    # Step 8 — Filter external mailing lists & automated bulk ESP headers
    # Detect whether List-ID / List-Unsubscribe came from our OWN Google Workspace Group (e.g. cs.domain.com)
    own_group_tokens: set[str] = set()
    for mb in cs_mailboxes:
        clean_mb = mb.strip().lower()
        if "@" in clean_mb:
            local, dom = clean_mb.split("@", 1)
            own_group_tokens.add(f"{local}.{dom}")
            own_group_tokens.add(f"{local}+unsubscribe@{dom}")

    list_id = headers_map.get("list-id", "").lower()
    list_unsub = headers_map.get("list-unsubscribe", "").lower()
    is_own_google_group = bool(
        own_group_tokens
        and (
            any(tok in list_id for tok in own_group_tokens)
            or any(tok in list_unsub for tok in own_group_tokens)
        )
    )

    if not is_own_google_group:
        if list_unsub or list_id:
            return True, "list-unsubscribe"
        if "list" in prec:
            return True, f"precedence:{prec}"

    for esp_hdr in BULK_ESP_HEADERS:
        if headers_map.get(esp_hdr):
            return True, f"esp-header:{esp_hdr}"

    # Step 9 — Filter obvious marketing / spam / automated receipt / system alert subjects
    # Skip if subject looks like a human reply or forward (Re: / Fwd: / 回覆: / 轉寄:)
    if not is_human_reply_or_fwd and any(kw in subj_low for kw in JUNK_SUBJECT_KEYWORDS):
        return True, "junk-subject"

    return False, ""

GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.modify",
]


def _resolve_path(raw: str) -> Path:
    p = Path(raw).expanduser()
    return p if p.is_absolute() else ROOT / p


def gmail_oauth_client_ready(settings: AppSettings) -> bool:
    if not settings.gmail_oauth_client_file:
        return False
    p = _resolve_path(settings.gmail_oauth_client_file)
    return p.is_file()


def gmail_connected(settings: AppSettings) -> bool:
    if not settings.gmail_token_file:
        return False
    p = _resolve_path(settings.gmail_token_file)
    if not p.is_file():
        return False
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return bool(data.get("refresh_token") or data.get("access_token"))
    except Exception:
        return False


def _load_oauth_client(settings: AppSettings) -> dict[str, Any]:
    p = _resolve_path(settings.gmail_oauth_client_file)
    raw = json.loads(p.read_text(encoding="utf-8"))
    cfg = raw.get("web") or raw.get("installed") or raw
    return {
        "client_id": cfg["client_id"],
        "client_secret": cfg["client_secret"],
        "auth_uri": cfg.get("auth_uri") or "https://accounts.google.com/o/oauth2/v2/auth",
        "token_uri": cfg.get("token_uri") or "https://oauth2.googleapis.com/token",
    }


def build_gmail_auth_url(settings: AppSettings, redirect_uri: str, state: str = "graincs") -> str:
    cfg = _load_oauth_client(settings)
    params = {
        "client_id": cfg["client_id"],
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(GMAIL_SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    }
    return f"{cfg['auth_uri']}?{urlencode(params)}"


async def exchange_gmail_code(settings: AppSettings, code: str, redirect_uri: str) -> dict[str, Any]:
    cfg = _load_oauth_client(settings)
    async with httpx.AsyncClient(timeout=20.0) as client:
        r = await client.post(
            cfg["token_uri"],
            data={
                "code": code,
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        r.raise_for_status()
        tok = r.json()
    tok["expires_at"] = time.time() + int(tok.get("expires_in") or 3600)
    tok_path = _resolve_path(settings.gmail_token_file)
    tok_path.parent.mkdir(parents=True, exist_ok=True)
    tok_path.write_text(json.dumps(tok, indent=2), encoding="utf-8")
    return {"connected": True}


async def _get_gmail_access_token(settings: AppSettings) -> str:
    tok_path = _resolve_path(settings.gmail_token_file)
    if not tok_path.is_file():
        raise RuntimeError("尚未連線 Gmail 帳號")
    tok = json.loads(tok_path.read_text(encoding="utf-8"))
    if tok.get("access_token") and float(tok.get("expires_at") or 0) > time.time() + 120:
        return str(tok["access_token"])

    refresh_token = tok.get("refresh_token")
    if not refresh_token:
        raise RuntimeError("Gmail refresh_token 缺失，請重新授權連線")
    cfg = _load_oauth_client(settings)
    async with httpx.AsyncClient(timeout=20.0) as client:
        r = await client.post(
            cfg["token_uri"],
            data={
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        r.raise_for_status()
        refreshed = r.json()
    tok["access_token"] = refreshed["access_token"]
    tok["expires_at"] = time.time() + int(refreshed.get("expires_in") or 3600)
    tok_path.write_text(json.dumps(tok, indent=2), encoding="utf-8")
    return str(tok["access_token"])


def _b64url_decode(data: str) -> bytes:
    pad = "=" * ((4 - len(data) % 4) % 4)
    return base64.urlsafe_b64decode(data + pad)


def _extract_body_and_attachments(payload: dict[str, Any], message_id: str) -> tuple[str, list[dict[str, Any]]]:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[dict[str, Any]] = []

    def _walk(part: dict[str, Any]) -> None:
        mime = str(part.get("mimeType") or "").lower()
        filename = str(part.get("filename") or "").strip()
        body = part.get("body") or {}
        att_id = str(body.get("attachmentId") or "").strip()

        if filename or att_id:
            attachments.append(
                {
                    "message_id": message_id,
                    "attachment_id": att_id,
                    "filename": filename or "attachment",
                    "mime_type": mime,
                    "size": int(body.get("size") or 0),
                }
            )
            return

        data = body.get("data")
        if data:
            try:
                decoded = _b64url_decode(data).decode("utf-8", errors="replace")
            except Exception:
                decoded = ""
            if mime == "text/plain":
                plain_parts.append(decoded)
            elif mime == "text/html":
                html_parts.append(decoded)

        for sub in part.get("parts") or []:
            _walk(sub)

    _walk(payload)

    if plain_parts:
        text = "\n".join(plain_parts).strip()
    elif html_parts:
        raw = "\n".join(html_parts)
        raw = re.sub(r"<style[\s\S]*?</style>|<script[\s\S]*?</script>", "", raw, flags=re.I)
        raw = re.sub(r"<br\s*/?>", "\n", raw, flags=re.I)
        raw = re.sub(r"</p>|</div>|</li>", "\n", raw, flags=re.I)
        text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
        text = re.sub(r"\n{3,}", "\n\n", text).strip()
    else:
        text = ""

    return text, attachments


def _header_map(payload: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for h in payload.get("headers") or []:
        name = str(h.get("name") or "").lower()
        if name and name not in out:
            out[name] = str(h.get("value") or "")
    return out


def disconnect_gmail(settings: AppSettings, clear_threads: bool = False) -> dict[str, Any]:
    """Remove stored Gmail OAuth token (so another CS account can connect) and optionally clear synced Gmail threads."""
    tok_path = _resolve_path(settings.gmail_token_file)
    if tok_path.is_file():
        tok_path.unlink()
    cleared = 0
    if clear_threads:
        with get_conn() as conn:
            cur = conn.execute("DELETE FROM inbox_threads WHERE channel = 'gmail'")
            cleared = cur.rowcount
    return {"disconnected": True, "cleared_threads": cleared}


def purge_non_customer_gmail_threads(
    settings: AppSettings,
    *,
    heal_group_rewritten: bool = True,
) -> dict[str, Any]:
    """Re-evaluate existing unreplied Gmail threads in SQLite against the current customer filter
    and remove automated/vendor notifications (Lalamove, Apple, iCloud, Shopify system alerts, etc.).

    When `heal_group_rewritten=True`, also drops unreplied threads whose `customer_email` was
    previously corrupted to our own Google Group address (e.g. `cs@...` via DMARC `From:` rewrite)
    so the subsequent Gmail sync immediately re-evaluates them using `X-Original-Sender` / `Reply-To`
    — filtering out vendor notifications while re-importing real customers with their true email.
    Never deletes any thread that CS has already replied to.
    """
    blocked = load_blocked_sender_patterns()
    cs_set = {m.strip().lower() for m in settings.gmail_cs_mailboxes if m.strip()}
    purged_ids: list[int] = []
    reasons_count: dict[str, int] = {}

    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT t.id, t.subject, t.customer_name, t.customer_email,
                   m.sender_name, m.sender_address, m.body_text, m.attachments_json
            FROM inbox_threads t
            LEFT JOIN inbox_messages m ON m.id = (
                SELECT id FROM inbox_messages
                WHERE thread_id = t.id AND direction = 'in'
                ORDER BY id ASC LIMIT 1
            )
            WHERE t.channel = 'gmail'
              AND NOT EXISTS (
                  SELECT 1 FROM inbox_messages out_m
                  WHERE out_m.thread_id = t.id AND out_m.direction = 'out'
              )
            """
        ).fetchall()

        for r in rows:
            sender_addr = str(r["sender_address"] or r["customer_email"] or "").strip()
            sender_name = str(r["sender_name"] or r["customer_name"] or "").strip()
            subject = str(r["subject"] or "")
            body_text = str(r["body_text"] or "")
            try:
                atts = json.loads(r["attachments_json"] or "[]")
            except Exception:
                atts = []

            is_junk, reason = is_likely_junk_or_automated(
                {},
                sender_addr,
                subject,
                body_text,
                atts,
                cs_mailboxes=settings.gmail_cs_mailboxes,
                blocked_patterns=blocked,
                sender_name=sender_name,
            )
            if not is_junk and heal_group_rewritten and (
                sender_addr.lower() in cs_set
                or bool(GROUP_VIA_NAME_RE.match(sender_name.strip().strip('"')))
            ):
                is_junk = True
                reason = "group-dmarc-resync"

            if is_junk:
                purged_ids.append(int(r["id"]))
                key = reason.split(":", 1)[0] or "filtered"
                reasons_count[key] = reasons_count.get(key, 0) + 1

        if purged_ids:
            placeholders = ",".join("?" for _ in purged_ids)
            conn.execute(f"DELETE FROM inbox_threads WHERE id IN ({placeholders})", purged_ids)

    return {
        "purged": len(purged_ids),
        "checked": len(rows),
        "reasons": reasons_count,
    }


def _gmail_internal_date_iso(raw_ms: Any) -> str | None:
    try:
        ms = int(raw_ms)
        if ms <= 0:
            return None
        return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).isoformat(timespec="seconds")
    except Exception:
        return None


def _is_older_than_days(iso_ts: str | None, days: int = 90) -> bool:
    if not iso_ts:
        return False
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt) > timedelta(days=days)
    except ValueError:
        return False


def _strip_quoted_reply(body: str) -> str:
    lines: list[str] = []
    for line in (body or "").splitlines():
        s = line.strip()
        if s.startswith(">") or re.match(r"^On .+ wrote:$", s) or re.match(r"^-{3,}\s*Original Message", s, re.I):
            break
        lines.append(line)
    return "\n".join(lines).strip() or (body or "").strip()


async def _sync_gmail_thread_replies_and_solved_state(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    settings: AppSettings,
) -> int:
    """Inspect open Gmail threads against Gmail's live thread state:
    - Import any SENT / staff replies made directly in Gmail web/mobile as outbound messages
    - Auto-mark threads as 'resolved' (已解決) if staff sent the latest message OR the thread
      was archived in Gmail (no INBOX label) OR is older than 90 days.
    """
    own_domains = {
        m.strip().lower().split("@", 1)[1]
        for m in settings.gmail_cs_mailboxes
        if "@" in m
    }
    staff_emails = {e.strip().lower() for e in settings.users.keys()}
    cs_set = {m.strip().lower() for m in settings.gmail_cs_mailboxes if m.strip()}

    with get_conn() as conn:
        open_threads = conn.execute(
            """
            SELECT id, external_thread_id, customer_email
            FROM inbox_threads
            WHERE channel = 'gmail'
              AND status = 'open'
              AND external_thread_id != ''
              AND external_thread_id NOT LIKE 'manual_%'
            ORDER BY last_message_at DESC
            LIMIT 45
            """
        ).fetchall()

    resolved_count = 0
    for th in open_threads:
        tid = int(th["id"])
        ext_tid = str(th["external_thread_id"])
        tr = await client.get(
            f"https://gmail.googleapis.com/gmail/v1/users/me/threads/{ext_tid}",
            headers=headers,
            params={"format": "full"},
        )
        if tr.status_code != 200:
            continue
        t_msgs = tr.json().get("messages") or []
        if not t_msgs:
            continue

        has_inbox = False
        latest_ts = ""
        latest_is_staff = False

        for m in t_msgs:
            mid = str(m.get("id") or "")
            labels = set(m.get("labelIds") or [])
            if "DRAFT" in labels or "TRASH" in labels or "SPAM" in labels:
                continue
            if "INBOX" in labels:
                has_inbox = True

            payload = m.get("payload") or {}
            hmap = _header_map(payload)
            s_name, s_addr = resolve_real_gmail_sender(hmap, settings.gmail_cs_mailboxes)
            s_low = (s_addr or "").strip().lower()
            m_iso = _gmail_internal_date_iso(m.get("internalDate")) or utc_now_iso()

            is_staff_sent = bool(
                "SENT" in labels
                or (s_low in staff_emails)
                or (
                    s_low
                    and s_low not in cs_set
                    and any(s_low.endswith(f"@{d}") for d in own_domains)
                )
            )
            if is_staff_sent and mid:
                raw_body, _ = _extract_body_and_attachments(payload, mid)
                clean_reply = _strip_quoted_reply(raw_body or str(m.get("snippet") or ""))
                if clean_reply:
                    record_outbound_message(
                        thread_id=tid,
                        body_text=clean_reply[:4000],
                        actor_email=s_low or "cs@gmail",
                        actor_name=s_name or "CS (Gmail)",
                        external_message_id=mid,
                        ai_draft_used=False,
                        resolve_thread=True,
                        created_at=m_iso,
                        log_audit_entry=False,
                    )

            if m_iso >= latest_ts:
                latest_ts = m_iso
                latest_is_staff = is_staff_sent

        if latest_is_staff or (not has_inbox) or _is_older_than_days(latest_ts, days=90):
            with get_conn() as conn:
                cur = conn.execute(
                    """
                    UPDATE inbox_threads
                    SET status = 'resolved', unread_count = 0, updated_at = ?
                    WHERE id = ? AND status != 'resolved'
                    """,
                    (utc_now_iso(), tid),
                )
                if cur.rowcount:
                    resolved_count += 1

    return resolved_count


async def sync_gmail_inbox(settings: AppSettings, max_results: int = 120) -> dict[str, Any]:
    """Pull recent customer emails delivered to configured group mailboxes (e.g. cs@ / hello@) into SQLite."""
    if not gmail_connected(settings):
        return {"synced": 0, "status": "not_connected", "detail": "尚未連線 Gmail"}
    if not settings.gmail_cs_mailboxes:
        return {
            "synced": 0,
            "status": "missing_mailbox_config",
            "detail": "尚未在 company.toml [inbox] 設定 gmail_cs_mailboxes（已暫停同步，以免匯入個人信箱）",
        }

    # First clean up previously ingested automated/vendor threads and heal old DMARC `via CS` threads
    purge_res = purge_non_customer_gmail_threads(settings, heal_group_rewritten=True)
    blocked_patterns = load_blocked_sender_patterns()

    with get_conn() as conn:
        known_msg_ids = {
            str(r["external_message_id"])
            for r in conn.execute(
                "SELECT external_message_id FROM inbox_messages WHERE external_message_id != ''"
            ).fetchall()
        }

    token = await _get_gmail_access_token(settings)
    headers = {"Authorization": f"Bearer {token}"}

    clauses: list[str] = []
    for addr in settings.gmail_cs_mailboxes:
        clauses.append(f"to:{addr}")
        clauses.append(f"cc:{addr}")
        if "@" in addr:
            local, dom = addr.split("@", 1)
            clauses.append(f"list:{local}.{dom}")
    or_q = " OR ".join(clauses)
    excludes = " ".join(GMAIL_QUERY_EXCLUDES)
    query = f"({or_q}) -category:promotions -category:social -category:forums -in:spam -in:trash {excludes}"

    ingested = 0
    skipped_junk = 0
    skipped_existing = 0
    total_checked = 0
    page_token: str | None = None
    per_page = min(max(max_results, 40), 120)

    async with httpx.AsyncClient(timeout=30.0) as client:
        # Scan up to 2 pages (max ~240 messages) if page 1 is mostly automated notifications
        for page_idx in range(2):
            params: dict[str, Any] = {"q": query, "maxResults": per_page}
            if page_token:
                params["pageToken"] = page_token
            r = await client.get(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages",
                headers=headers,
                params=params,
            )
            r.raise_for_status()
            body_json = r.json()
            msg_refs = body_json.get("messages") or []
            total_checked += len(msg_refs)

            for ref in reversed(msg_refs):
                mid = ref["id"]
                if mid in known_msg_ids:
                    skipped_existing += 1
                    continue
                mr = await client.get(
                    f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{mid}",
                    headers=headers,
                    params={"format": "full"},
                )
                if mr.status_code != 200:
                    continue
                msg = mr.json()
                label_ids = set(msg.get("labelIds") or [])
                if "SENT" in label_ids and "INBOX" not in label_ids:
                    continue
                if "CATEGORY_PROMOTIONS" in label_ids or "CATEGORY_SOCIAL" in label_ids:
                    skipped_junk += 1
                    continue

                payload = msg.get("payload") or {}
                hmap = _header_map(payload)
                subject = hmap.get("subject", "(無主旨)")
                sender_name, sender_addr = resolve_real_gmail_sender(hmap, settings.gmail_cs_mailboxes)

                # HARD PRIVACY GUARD: Strictly drop ANY email not explicitly addressed to cs@ / hello@
                mailbox_tag = match_allowed_cs_mailbox(hmap, settings.gmail_cs_mailboxes)
                if not mailbox_tag:
                    skipped_junk += 1
                    continue

                body_text, attachments = _extract_body_and_attachments(payload, mid)
                if not body_text:
                    body_text = str(msg.get("snippet") or "")

                is_junk, _reason = is_likely_junk_or_automated(
                    hmap,
                    sender_addr,
                    subject,
                    body_text,
                    attachments,
                    cs_mailboxes=settings.gmail_cs_mailboxes,
                    blocked_patterns=blocked_patterns,
                    sender_name=sender_name,
                )
                if is_junk:
                    skipped_junk += 1
                    continue

                msg_iso = _gmail_internal_date_iso(msg.get("internalDate"))
                is_stale_or_archived = _is_older_than_days(msg_iso, days=90) or ("INBOX" not in label_ids)
                res = upsert_inbound_message(
                    channel="gmail",
                    external_thread_id=str(msg.get("threadId") or mid),
                    external_message_id=mid,
                    sender_name=sender_name or sender_addr,
                    sender_address=sender_addr,
                    body_text=body_text,
                    subject=subject,
                    mailbox_tag=mailbox_tag,
                    customer_email=sender_addr,
                    attachments=attachments,
                    created_at=msg_iso,
                    initial_status="resolved" if is_stale_or_archived else "open",
                    initial_unread=0 if is_stale_or_archived else 1,
                )
                if not res.get("duplicate"):
                    ingested += 1
                    known_msg_ids.add(mid)

            page_token = body_json.get("nextPageToken")
            if not page_token or ingested >= 25 or page_idx >= 1:
                break

        # Repair real Gmail dates for any legacy pre-v0.5.1 Gmail messages that were stamped with sync time
        with get_conn() as conn:
            legacy_msgs = conn.execute(
                """
                SELECT m.id, m.thread_id, m.external_message_id, m.created_at
                FROM inbox_messages m
                JOIN inbox_threads t ON t.id = m.thread_id
                WHERE t.channel = 'gmail' AND m.direction = 'in' AND m.external_message_id != ''
                ORDER BY m.id DESC LIMIT 40
                """
            ).fetchall()

        repaired_threads: set[int] = set()
        for lm in legacy_msgs:
            mid = str(lm["external_message_id"])
            mr = await client.get(
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{mid}",
                headers=headers,
                params={"format": "minimal"},
            )
            if mr.status_code != 200:
                continue
            real_iso = _gmail_internal_date_iso(mr.json().get("internalDate"))
            if real_iso and real_iso != str(lm["created_at"] or ""):
                with get_conn() as conn:
                    conn.execute(
                        "UPDATE inbox_messages SET created_at = ? WHERE id = ?",
                        (real_iso, int(lm["id"])),
                    )
                repaired_threads.add(int(lm["thread_id"]))

        if repaired_threads:
            with get_conn() as conn:
                for tid in repaired_threads:
                    conn.execute(
                        """
                        UPDATE inbox_threads
                        SET last_message_at = COALESCE(
                                (SELECT MAX(created_at) FROM inbox_messages WHERE thread_id = ?),
                                last_message_at
                            ),
                            last_inbound_at = COALESCE(
                                (SELECT MAX(created_at) FROM inbox_messages WHERE thread_id = ? AND direction = 'in'),
                                last_inbound_at
                            ),
                            created_at = COALESCE(
                                (SELECT MIN(created_at) FROM inbox_messages WHERE thread_id = ?),
                                created_at
                            )
                        WHERE id = ?
                        """,
                        (tid, tid, tid, tid),
                    )

        # Sync Gmail SENT replies & archive status -> move already-replied/archived threads to 已解決
        auto_resolved_gmail = await _sync_gmail_thread_replies_and_solved_state(client, headers, settings)

    stale_resolved = auto_resolve_stale_open_threads(max_age_days=90)
    total_auto_resolved = auto_resolved_gmail + stale_resolved
    purged_existing = int(purge_res.get("purged") or 0)
    with get_conn() as conn:
        log_sync(
            conn,
            "gmail_inbox_sync",
            "ok",
            ingested,
            f"Ingested {ingested} customer emails (filtered {skipped_junk} vendor/system, purged {purged_existing} old non-customer, auto-resolved {total_auto_resolved})",
        )

    return {
        "synced": ingested,
        "skipped_junk": skipped_junk,
        "skipped_existing": skipped_existing,
        "purged_existing": purged_existing,
        "auto_resolved": total_auto_resolved,
        "checked": total_checked,
        "status": "ok",
    }


async def fetch_gmail_attachment_bytes(
    settings: AppSettings,
    external_message_id: str,
    attachment_id: str,
) -> bytes:
    token = await _get_gmail_access_token(settings)
    headers = {"Authorization": f"Bearer {token}"}
    url = (
        f"https://gmail.googleapis.com/gmail/v1/users/me/messages/"
        f"{external_message_id}/attachments/{attachment_id}"
    )
    async with httpx.AsyncClient(timeout=25.0) as client:
        r = await client.get(url, headers=headers)
        r.raise_for_status()
        data = r.json().get("data") or ""
    return _b64url_decode(data)


async def send_direct_gmail(
    settings: AppSettings,
    *,
    to_email: str,
    subject: str,
    body_text: str,
    from_alias: str = "",
) -> dict[str, Any]:
    """Send a standalone outbound customer email via connected CS Gmail OAuth."""
    to_addr = (to_email or "").strip()
    if not to_addr:
        raise ValueError("缺少客人電郵地址，無法透過 Gmail 發送")
    if not gmail_connected(settings):
        raise RuntimeError("尚未連線 Gmail 客服帳號，請先於「AI 統一收件箱」完成 Gmail 連線")

    token = await _get_gmail_access_token(settings)
    clean_subject = (subject or "訂單跟進通知").strip()
    mime = MIMEText((body_text or "").strip(), "plain", "utf-8")
    mime["To"] = to_addr
    mime["Subject"] = str(Header(clean_subject, "utf-8"))
    alias = (from_alias or (settings.gmail_cs_mailboxes[0] if settings.gmail_cs_mailboxes else "")).strip()
    if alias:
        mime["From"] = alias

    raw_b64 = base64.urlsafe_b64encode(mime.as_bytes()).decode("ascii")
    async with httpx.AsyncClient(timeout=25.0) as client:
        r = await client.post(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json={"raw": raw_b64},
        )
        r.raise_for_status()
        sent = r.json()
    return {
        "sent": True,
        "to": to_addr,
        "external_message_id": str(sent.get("id") or ""),
        "thread_id": str(sent.get("threadId") or ""),
    }


async def send_gmail_reply(
    settings: AppSettings,
    thread: dict[str, Any],
    reply_body: str,
    from_alias: str = "",
) -> dict[str, Any]:
    """Send a threaded reply via Gmail API to the customer's email address."""
    to_addr = str(thread.get("customer_email") or "").strip()
    if not to_addr:
        raise ValueError("此對話沒有客人電郵地址，無法透過 Gmail 回覆")

    token = await _get_gmail_access_token(settings)
    subject = str(thread.get("subject") or "查詢回覆").strip()
    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}"

    mime = MIMEText(reply_body, "plain", "utf-8")
    mime["To"] = to_addr
    mime["Subject"] = str(Header(subject, "utf-8"))
    if from_alias.strip():
        mime["From"] = from_alias.strip()

    raw_b64 = base64.urlsafe_b64encode(mime.as_bytes()).decode("ascii")
    payload: dict[str, Any] = {"raw": raw_b64}
    if thread.get("external_thread_id") and not str(thread["external_thread_id"]).startswith("manual_"):
        payload["threadId"] = str(thread["external_thread_id"])

    async with httpx.AsyncClient(timeout=25.0) as client:
        r = await client.post(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json=payload,
        )
        r.raise_for_status()
        sent = r.json()
    return {"sent": True, "external_message_id": str(sent.get("id") or "")}


async def learn_style_from_sent_gmail(
    settings: AppSettings,
    max_samples: int = 35,
    years_back: int = 3,
    sender_filter: str = "",
    reset_existing: bool = True,
) -> dict[str, Any]:
    """Learn authentic Gmail CS tone strictly from OUTBOUND replies sent by company CS staff
    inside cs@/hello@ group threads (never customer inbound emails, never internal-only staff mail).

    Supports `sender_filter` (e.g. a specific CS colleague's name or email) and searches across
    all cs@/hello@ group threads (not just the OAuth owner's `in:sent`), so replies sent by
    CS colleagues into the shared Google Group are captured accurately via `resolve_real_gmail_sender`.
    """
    if not gmail_connected(settings):
        return {"learned": 0, "status": "not_connected"}
    if not settings.gmail_cs_mailboxes:
        return {"learned": 0, "status": "missing_mailbox_config"}

    token = await _get_gmail_access_token(settings)
    headers = {"Authorization": f"Bearer {token}"}

    mb_clauses: list[str] = []
    own_domains: set[str] = set()
    cs_set = {m.strip().lower() for m in settings.gmail_cs_mailboxes if m.strip()}
    for addr in settings.gmail_cs_mailboxes:
        mb_clauses.append(f"from:{addr}")
        mb_clauses.append(f"to:{addr}")
        mb_clauses.append(f"cc:{addr}")
        if "@" in addr:
            local, dom = addr.split("@", 1)
            mb_clauses.append(f"list:{local}.{dom}")
            own_domains.add(dom.lower())
    for u_email in settings.users.keys():
        if "@" in u_email:
            own_domains.add(u_email.split("@", 1)[1].strip().lower())

    clean_filter = (sender_filter or "").strip()
    filter_tokens = [t.strip().lower() for t in re.split(r"[,;]+", clean_filter) if t.strip()]

    # If filtering by a specific CS colleague (name or email), search across ALL cs@/hello@ group mail
    # (because a colleague's replies land in the shared group, NOT in the OAuth owner's `in:sent`!)
    if clean_filter:
        # Match colleague in From: or group headers (strict Python sender check runs right after)
        f_clauses = [f'(from:"{t}" OR "{t}")' for t in filter_tokens]
        f_q = f"({' OR '.join(f_clauses)})"
        query = f"-in:draft -in:spam -in:trash newer_than:{years_back}y ({' OR '.join(mb_clauses)}) {f_q}"
    else:
        query = f"in:sent -in:draft newer_than:{years_back}y ({' OR '.join(mb_clauses)})"

    candidates: list[dict[str, str]] = []
    seen_keys: set[str] = set()
    scanned = 0
    skipped_non_staff = 0

    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.get(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages",
            headers=headers,
            params={"q": query, "maxResults": min(max_samples * 4, 150)},
        )
        r.raise_for_status()
        refs = r.json().get("messages") or []
        for ref in refs:
            if len(candidates) >= max_samples:
                break
            scanned += 1
            mr = await client.get(
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{ref['id']}",
                headers=headers,
                params={"format": "full"},
            )
            if mr.status_code != 200:
                continue
            msg = mr.json()
            labels = set(msg.get("labelIds") or [])
            if "DRAFT" in labels or "TRASH" in labels or "SPAM" in labels:
                continue

            payload = msg.get("payload") or {}
            hmap = _header_map(payload)
            # HARD PRIVACY GUARD: Only learn from emails belonging to cs@ / hello@
            if not match_allowed_cs_mailbox(hmap, settings.gmail_cs_mailboxes):
                continue

            real_name, real_addr = resolve_real_gmail_sender(hmap, settings.gmail_cs_mailboxes)
            from_low = (real_addr or "").strip().lower()
            name_low = (real_name or "").strip().lower()
            raw_from_low = (hmap.get("from") or "").lower()

            # STRICT OUTBOUND STAFF CHECK: Sender MUST be our own company domain (never an external customer!)
            if not from_low or not any(from_low.endswith(f"@{d}") for d in own_domains):
                skipped_non_staff += 1
                continue

            # If a specific CS colleague filter was provided, strictly match their name or email
            if filter_tokens:
                hay = f"{name_low} {from_low} {raw_from_low}"
                if not any(tok in hay for tok in filter_tokens):
                    skipped_non_staff += 1
                    continue

            # Skip automated store notifications (Order #... confirmed, etc.)
            subj = hmap.get("subject", "")
            clean_subj = strip_group_subject_prefix(subj)
            if AUTOMATED_STORE_SUBJECT_RE.match(clean_subj):
                continue

            # Skip internal staff-only emails (require at least one external recipient OR a reply to a customer)
            recips_raw = [hmap.get("to", ""), hmap.get("cc", "")]
            all_recips = [a.strip().lower() for _, a in email.utils.getaddresses(recips_raw) if a]
            external_recips = [
                a for a in all_recips if not any(a.endswith(f"@{d}") for d in own_domains)
            ]
            # If recipients exist and ALL of them are internal non-CS staff, skip
            non_cs_internal = [
                a for a in all_recips if any(a.endswith(f"@{d}") for d in own_domains) and a not in cs_set
            ]
            if all_recips and not external_recips and non_cs_internal:
                skipped_non_staff += 1
                continue

            body, _ = _extract_body_and_attachments(payload, ref["id"])
            # Strip quoted customer text ('>', 'On ... wrote:', '在 ... 寫道：', 'From:', '-----Original Message')
            clean_lines: list[str] = []
            for line in body.splitlines():
                s = line.strip()
                if (
                    s.startswith(">")
                    or re.match(r"^On .+ wrote:$", s)
                    or re.match(r"^在 .+ 寫道[：:]$", s)
                    or re.match(r"^-{3,}\s*Original Message", s, re.I)
                    or (clean_lines and re.match(r"^(?:From|寄件者)\s*[:：]", s, re.I))
                ):
                    break
                clean_lines.append(line)
            staff_reply = "\n".join(clean_lines).strip()
            if len(staff_reply) < 25:
                continue

            dedup_key = re.sub(r"\s+", "", staff_reply[:70]).lower()
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            has_cjk = bool(re.search(r"[\u4e00-\u9fff]", staff_reply))
            candidates.append(
                {
                    "customer_snippet": clean_subj[:200],
                    "staff_reply": staff_reply[:800],
                    "staff_name": real_name or from_low.split("@")[0] or "CS Team",
                    "language": "zh" if has_cjk else "en",
                }
            )

    if reset_existing and candidates:
        with get_conn() as conn:
            conn.execute("DELETE FROM inbox_style_samples WHERE LOWER(channel) IN ('gmail', 'email')")

    learned = 0
    for item in candidates:
        add_style_sample(
            channel="gmail",
            customer_snippet=item["customer_snippet"],
            staff_reply=item["staff_reply"],
            staff_name=item["staff_name"],
            language=item["language"],
        )
        learned += 1

    return {
        "learned": learned,
        "scanned": scanned,
        "skipped_non_staff": skipped_non_staff,
        "sender_filter": clean_filter,
        "years_back": years_back,
        "status": "ok",
    }
