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
from email.header import Header
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx

from backend.config import ROOT, AppSettings
from backend.db import get_conn, log_sync
from backend.services.inbox_service import (
    detect_payment_proof,
    find_matching_orders,
    parse_shopify_contact_form,
    upsert_inbound_message,
)
from backend.services.kb_service import add_style_sample

NOISE_SENDER_PREFIXES = (
    "noreply@",
    "no-reply@",
    "no_reply@",
    "donotreply@",
    "do-not-reply@",
    "newsletter@",
    "news@",
    "marketing@",
    "promo@",
    "promotions@",
    "notifications@",
    "notification@",
    "mailer-daemon@",
    "postmaster@",
    "bounce@",
    "updates@",
    "digest@",
    "automated@",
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
    "退訂",
    "電子報",
    "廣告合作",
    "推廣優惠",
    "安全快訊",
    "驗證碼",
)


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
) -> tuple[bool, str]:
    """Filter out marketing blasts, newsletters, cold spam, and automated system alerts,
    while NEVER dropping Shopify contact forms, payment proofs, known Shopify customers,
    or legitimate emails routed through Google Workspace Groups (which add own List-ID / Precedence: list).
    """
    addr_low = (sender_addr or "").strip().lower()
    subj_low = (subject or "").strip().lower()

    # Whitelist 1: Shopify store contact form emails to hello@
    form = parse_shopify_contact_form(subject, body_text, addr_low)
    if form["is_contact_form"]:
        return False, ""

    # Whitelist 2: Payment proof emails (FPS / PayMe / bank transfer)
    if detect_payment_proof(subject, body_text, attachments):
        return False, ""

    # Whitelist 3: Sender matches a real customer in local Shopify orders DB
    if addr_low and find_matching_orders(customer_email=addr_low, limit=1):
        return False, ""

    # Detect whether List-ID / List-Unsubscribe came from our OWN Google Workspace Group (e.g. cs.domain.com)
    own_group_tokens: set[str] = set()
    for mb in cs_mailboxes:
        clean_mb = mb.strip().lower()
        if "@" in clean_mb:
            local, dom = clean_mb.split("@", 1)
            own_group_tokens.add(f"{local}.{dom}")
            own_group_tokens.add(f"{local}+unsubscribe@{dom}")
            own_group_tokens.add(dom)

    list_id = headers_map.get("list-id", "").lower()
    list_unsub = headers_map.get("list-unsubscribe", "").lower()
    is_own_google_group = bool(
        own_group_tokens
        and (
            any(tok in list_id for tok in own_group_tokens)
            or any(tok in list_unsub for tok in own_group_tokens)
        )
    )

    # Filter 1: External bulk / mailing-list / automated headers (never reject our own Google Group headers!)
    if not is_own_google_group:
        if list_unsub or list_id:
            return True, "list-unsubscribe"
        prec = headers_map.get("precedence", "").lower()
        if any(p in prec for p in ("bulk", "list", "junk")):
            return True, f"precedence:{prec}"
    else:
        # Even inside a Google Group, reject explicit bulk marketing precedence if present
        prec = headers_map.get("precedence", "").lower()
        if "bulk" in prec or "junk" in prec:
            return True, f"precedence:{prec}"

    auto_sub = headers_map.get("auto-submitted", "").lower()
    if auto_sub and auto_sub != "no":
        return True, f"auto-submitted:{auto_sub}"

    # Filter 2: Automated / marketing sender prefixes
    if any(addr_low.startswith(pref) for pref in NOISE_SENDER_PREFIXES):
        return True, "noise-sender"

    # Filter 3: Obvious marketing / spam / system alert subjects
    if any(kw in subj_low for kw in JUNK_SUBJECT_KEYWORDS):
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


async def sync_gmail_inbox(settings: AppSettings, max_results: int = 60) -> dict[str, Any]:
    """Pull recent CS emails delivered to configured group mailboxes (e.g. cs@ / hello@) into SQLite."""
    if not gmail_connected(settings):
        return {"synced": 0, "status": "not_connected", "detail": "尚未連線 Gmail"}
    if not settings.gmail_cs_mailboxes:
        return {
            "synced": 0,
            "status": "missing_mailbox_config",
            "detail": "尚未在 company.toml [inbox] 設定 gmail_cs_mailboxes（已暫停同步，以免匯入個人信箱）",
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
    query = f"({or_q}) -category:promotions -category:social -category:forums -in:spam -in:trash"

    ingested = 0
    skipped_junk = 0
    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.get(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages",
            headers=headers,
            params={"q": query, "maxResults": min(max_results, 150)},
        )
        r.raise_for_status()
        msg_refs = r.json().get("messages") or []

        for ref in msg_refs:
            mid = ref["id"]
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
            from_raw = hmap.get("from", "")
            subject = hmap.get("subject", "(無主旨)")
            sender_name, sender_addr = email.utils.parseaddr(from_raw)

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
            )
            if is_junk:
                skipped_junk += 1
                continue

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
            )
            if not res.get("duplicate"):
                ingested += 1

    with get_conn() as conn:
        log_sync(
            conn,
            "gmail_inbox_sync",
            "ok",
            ingested,
            f"Ingested {ingested} customer emails (filtered {skipped_junk} junk/marketing)",
        )

    return {"synced": ingested, "skipped_junk": skipped_junk, "checked": len(msg_refs), "status": "ok"}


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
    max_samples: int = 20,
    years_back: int = 3,
) -> dict[str, Any]:
    """Sample real CS replies from Gmail Sent over the last 2-3 years (STRICTLY filtered to cs@/hello@ replies,
    never personal or external-vendor emails) to teach Gemini the team's authentic HK tone.
    """
    if not gmail_connected(settings):
        return {"learned": 0, "status": "not_connected"}
    if not settings.gmail_cs_mailboxes:
        return {"learned": 0, "status": "missing_mailbox_config"}

    token = await _get_gmail_access_token(settings)
    headers = {"Authorization": f"Bearer {token}"}

    # Match sent emails sent AS cs@/hello@ OR replying inside cs@/hello@ group threads over the last N years
    mb_clauses: list[str] = []
    own_domains: set[str] = set()
    for addr in settings.gmail_cs_mailboxes:
        mb_clauses.append(f"from:{addr}")
        mb_clauses.append(f"to:{addr}")
        mb_clauses.append(f"cc:{addr}")
        if "@" in addr:
            local, dom = addr.split("@", 1)
            mb_clauses.append(f"list:{local}.{dom}")
            own_domains.add(dom.lower())
    query = f"in:sent -in:draft newer_than:{years_back}y ({' OR '.join(mb_clauses)})"

    learned = 0
    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.get(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages",
            headers=headers,
            params={"q": query, "maxResults": min(max_samples * 2, 50)},
        )
        r.raise_for_status()
        refs = r.json().get("messages") or []
        for ref in refs:
            if learned >= max_samples:
                break
            mr = await client.get(
                f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{ref['id']}",
                headers=headers,
                params={"format": "full"},
            )
            if mr.status_code != 200:
                continue
            msg = mr.json()
            payload = msg.get("payload") or {}
            hmap = _header_map(payload)
            # HARD PRIVACY GUARD: Only learn from sent replies that belong to cs@ / hello@
            if not match_allowed_cs_mailbox(hmap, settings.gmail_cs_mailboxes):
                continue
            from_name, _from_addr = email.utils.parseaddr(hmap.get("from", ""))
            to_raw = hmap.get("to", "").lower()

            # Skip internal staff-only emails (where recipient is ONLY our own company domain)
            _, to_addr = email.utils.parseaddr(to_raw)
            if to_addr and any(to_addr.endswith(f"@{d}") for d in own_domains) and to_addr not in settings.gmail_cs_mailboxes:
                continue

            body, _ = _extract_body_and_attachments(payload, ref["id"])
            # Strip quoted reply lines starting with '>' or 'On ... wrote:'
            clean_lines = []
            for line in body.splitlines():
                if line.strip().startswith(">") or re.match(r"^On .+ wrote:$", line.strip()):
                    break
                clean_lines.append(line)
            staff_reply = "\n".join(clean_lines).strip()
            if len(staff_reply) < 25:
                continue
            has_cjk = bool(re.search(r"[\u4e00-\u9fff]", staff_reply))
            add_style_sample(
                channel="gmail",
                customer_snippet=hmap.get("subject", ""),
                staff_reply=staff_reply[:800],
                staff_name=from_name or "CS Team",
                language="zh" if has_cjk else "en",
            )
            learned += 1
    return {"learned": learned, "years_back": years_back, "status": "ok"}
