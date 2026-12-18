"""Phase 3/4 YCloud API v2 WhatsApp Business App Coexistence Connector.

Supports:
  - YCloud-Signature HMAC-SHA256 verification (t=<unix>,s=<hex> over "{t}.{raw_body}")
  - whatsapp.inbound_message.received (customer messages + inline image/document payment proofs)
  - whatsapp.smb.message.echoes (2-way sync when staff reply from the physical WhatsApp Business phone app)
  - whatsapp.smb.history (6-month 1:1 onboarding chat backfill + automatic AI tone harvesting)
  - Outbound free-form reply via POST https://api.ycloud.com/v2/whatsapp/messages/sendDirectly
"""

from __future__ import annotations

import hashlib
import hmac
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from backend.config import AppSettings
from backend.db import get_conn, utc_now_iso
from backend.services.inbox_service import record_outbound_message, upsert_inbound_message
from backend.services.kb_service import add_style_sample
from backend.services.zapiet_parser import normalize_hk_phone

YCLOUD_SEND_URL = "https://api.ycloud.com/v2/whatsapp/messages/sendDirectly"


def ycloud_is_configured(settings: AppSettings) -> bool:
    return bool(settings.ycloud_api_key and settings.ycloud_whatsapp_from)


def _normalize_e164(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if not digits:
        return ""
    if len(digits) == 8 and digits[0] in {"4", "5", "6", "7", "8", "9"}:
        digits = "852" + digits
    return f"+{digits}"


def _normalize_iso_ts(raw: Any) -> str | None:
    """Normalize YCloud ISO/epoch timestamps (e.g. '2026-12-18T05:34:42.000Z') to UTC '+00:00' format."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        ts = float(raw)
        if ts > 1e12:
            ts /= 1000.0
        if ts <= 0:
            return None
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")
    s = str(raw).strip()
    if not s:
        return None
    if s.isdigit():
        return _normalize_iso_ts(int(s))
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat(timespec="seconds")
    except ValueError:
        return None


def verify_ycloud_signature(
    raw_body: bytes,
    signature_header: str | None,
    signing_secret: str,
    tolerance_seconds: int = 300,
) -> bool:
    """Verify YCloud-Signature header: 't=<timestamp>,s=<hex_hmac_sha256>'."""
    if not signing_secret or not signature_header:
        return False
    parts = dict(
        item.strip().split("=", 1)
        for item in signature_header.split(",")
        if "=" in item
    )
    ts_str = parts.get("t", "").strip()
    sig_hex = parts.get("s", "").strip().lower()
    if not ts_str or not sig_hex:
        return False
    if tolerance_seconds > 0:
        try:
            if abs(time.time() - int(ts_str)) > tolerance_seconds:
                return False
        except ValueError:
            return False

    signed_payload = f"{ts_str}.".encode("utf-8") + raw_body
    expected = hmac.new(signing_secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig_hex)


def _extract_ycloud_msg_body_and_attachments(msg: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    mtype = str(msg.get("type") or "text").lower()
    atts: list[dict[str, Any]] = []

    if mtype == "text":
        body = str((msg.get("text") or {}).get("body") or "").strip()
        return body, atts

    if mtype == "button":
        return str((msg.get("button") or {}).get("text") or "[按鈕回覆]"), atts

    if mtype == "interactive":
        inter = msg.get("interactive") or {}
        reply = inter.get("button_reply") or inter.get("list_reply") or {}
        return str(reply.get("title") or "[互動選項]"), atts

    if mtype in {"image", "document", "video", "audio", "sticker"}:
        media = msg.get(mtype) or {}
        caption = str(media.get("caption") or "").strip()
        link = str(media.get("link") or "").strip()
        mime = str(media.get("mime_type") or media.get("mimeType") or f"{mtype}/jpeg")
        fname = str(media.get("filename") or f"whatsapp_{mtype}")
        if link or media.get("id"):
            atts.append(
                {
                    "url": link,
                    "media_id": str(media.get("id") or ""),
                    "mime_type": mime,
                    "filename": fname,
                }
            )
        if mtype == "audio":
            return "[語音訊息 — 請於 WhatsApp 手機 App 收聽]", atts
        label = {"image": "[圖片]", "document": f"[檔案: {fname}]", "video": "[影片]", "sticker": "[貼圖]"}.get(
            mtype, f"[{mtype}]"
        )
        return (f"{label} {caption}".strip()), atts

    return f"[{mtype} 訊息]", atts


def _is_older_than_days(iso_ts: str | None, days: int = 7) -> bool:
    if not iso_ts:
        return False
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt) > timedelta(days=days)
    except ValueError:
        return False


def _whatsapp_style_sample_count() -> int:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS c FROM inbox_style_samples WHERE channel = 'whatsapp'"
        ).fetchone()
    return int(row["c"] or 0) if row else 0


def _record_phone_echo(
    *,
    customer_wa_id: str,
    customer_name: str,
    external_message_id: str,
    body_text: str,
    created_at: str | None = None,
    learn_style: bool = False,
    resolve_if_old: bool = False,
) -> dict[str, Any]:
    """Ensure thread exists for customer_wa_id and append a phone-sent outbound echo idempotently."""
    clean_digits = re.sub(r"\D", "", customer_wa_id or "")
    if not clean_digits or not body_text.strip():
        return {"recorded": False}
    ext_thread = f"wa_{clean_digits}"
    phone_disp = normalize_hk_phone(clean_digits)
    now = created_at or utc_now_iso()
    is_old = resolve_if_old and _is_older_than_days(now, days=7)

    with get_conn() as conn:
        row = conn.execute(
            "SELECT id FROM inbox_threads WHERE channel = 'whatsapp' AND external_thread_id = ?",
            (ext_thread,),
        ).fetchone()
        if not row:
            cur = conn.execute(
                """
                INSERT INTO inbox_threads (
                    channel, external_thread_id, mailbox_tag, subject,
                    customer_name, customer_email, customer_phone, customer_handle,
                    status, is_payment_proof, matched_order_id, unread_count,
                    last_message_preview, last_message_at, last_inbound_at, created_at, updated_at
                ) VALUES ('whatsapp', ?, 'WhatsApp', '', ?, '', ?, ?, ?, 0, '', 0, ?, ?, '', ?, ?)
                """,
                (
                    ext_thread,
                    customer_name or phone_disp,
                    phone_disp,
                    _normalize_e164(clean_digits),
                    "resolved" if is_old else "pending",
                    f"手機回覆：{body_text[:120]}",
                    now,
                    now,
                    now,
                ),
            )
            thread_id = int(cur.lastrowid)
        else:
            thread_id = int(row["id"])
            if external_message_id:
                dup = conn.execute(
                    "SELECT id FROM inbox_messages WHERE thread_id = ? AND external_message_id = ?",
                    (thread_id, external_message_id),
                ).fetchone()
                if dup:
                    return {"recorded": False, "duplicate": True, "thread_id": thread_id}

    record_outbound_message(
        thread_id=thread_id,
        body_text=body_text,
        actor_email="whatsapp-app@coexistence",
        actor_name="WhatsApp 手機 App",
        external_message_id=external_message_id,
        ai_draft_used=False,
        resolve_thread=is_old,
        created_at=now,
    )

    if learn_style and len(body_text.strip()) >= 25:
        has_cjk = bool(re.search(r"[\u4e00-\u9fff]", body_text))
        add_style_sample(
            channel="whatsapp",
            customer_snippet="WhatsApp 歷史回覆",
            staff_reply=body_text.strip()[:800],
            staff_name="WhatsApp CS",
            language="zh" if has_cjk else "en",
        )

    return {"recorded": True, "thread_id": thread_id}


def ingest_ycloud_webhook_payload(payload: dict[str, Any], settings: AppSettings) -> dict[str, Any]:
    """Process YCloud API v2 webhook event (inbound, smb.message.echoes, smb.history)."""
    ev_type = str(payload.get("type") or "").strip().lower()
    ingested = 0
    echoes = 0
    history_learned = 0

    if ev_type == "whatsapp.inbound_message.received":
        msg = payload.get("whatsappInboundMessage") or {}
        raw_from = str(msg.get("from") or "").strip()
        digits = re.sub(r"\D", "", raw_from)
        if digits:
            profile_name = str((msg.get("customerProfile") or {}).get("name") or "").strip()
            body, atts = _extract_ycloud_msg_body_and_attachments(msg)
            res = upsert_inbound_message(
                channel="whatsapp",
                external_thread_id=f"wa_{digits}",
                external_message_id=str(msg.get("wamid") or msg.get("id") or ""),
                sender_name=profile_name or normalize_hk_phone(digits),
                sender_address=_normalize_e164(digits),
                body_text=body,
                mailbox_tag="WhatsApp",
                customer_phone=normalize_hk_phone(digits),
                customer_handle=_normalize_e164(digits),
                attachments=atts,
                created_at=_normalize_iso_ts(msg.get("sendTime") or payload.get("createTime")),
            )
            if not res.get("duplicate"):
                ingested += 1

    elif ev_type in {"whatsapp.smb.message.echoes", "smb_message_echoes", "whatsapp.smb.message.created"}:
        # Handle either single whatsappMessage or list of message_echoes
        items: list[dict[str, Any]] = []
        if isinstance(payload.get("whatsappMessage"), dict):
            items.append(payload["whatsappMessage"])
        if isinstance(payload.get("whatsappSmbMessageEchoes"), list):
            items.extend(payload["whatsappSmbMessageEchoes"])
        if isinstance(payload.get("message_echoes"), list):
            items.extend(payload["message_echoes"])

        for msg in items:
            to_num = str(msg.get("to") or "").strip()
            body, _ = _extract_ycloud_msg_body_and_attachments(msg)
            r = _record_phone_echo(
                customer_wa_id=to_num,
                customer_name="",
                external_message_id=str(msg.get("wamid") or msg.get("id") or ""),
                body_text=body,
                created_at=_normalize_iso_ts(msg.get("sendTime") or msg.get("createTime") or payload.get("createTime")),
                learn_style=False,
            )
            if r.get("recorded"):
                echoes += 1

    elif ev_type == "whatsapp.smb.history":
        own_digits = re.sub(r"\D", "", settings.ycloud_whatsapp_from or "")
        existing_wa_samples = _whatsapp_style_sample_count()

        # Variant A: YCloud v2 per-message history event (whatsappInboundMessage / whatsappMessage)
        if isinstance(payload.get("whatsappInboundMessage"), dict):
            in_msg = payload["whatsappInboundMessage"]
            digits = re.sub(r"\D", "", str(in_msg.get("from") or ""))
            if digits:
                profile_name = str((in_msg.get("customerProfile") or {}).get("name") or "").strip()
                body, atts = _extract_ycloud_msg_body_and_attachments(in_msg)
                msg_ts = _normalize_iso_ts(in_msg.get("sendTime") or in_msg.get("createTime"))
                is_old = _is_older_than_days(msg_ts, days=7)
                if body:
                    res = upsert_inbound_message(
                        channel="whatsapp",
                        external_thread_id=f"wa_{digits}",
                        external_message_id=str(in_msg.get("wamid") or in_msg.get("id") or ""),
                        sender_name=profile_name or normalize_hk_phone(digits),
                        sender_address=_normalize_e164(digits),
                        body_text=body,
                        mailbox_tag="WhatsApp",
                        customer_phone=normalize_hk_phone(digits),
                        customer_handle=_normalize_e164(digits),
                        attachments=atts,
                        created_at=msg_ts,
                        initial_status="resolved" if is_old else "open",
                        initial_unread=0 if is_old else 1,
                    )
                    if not res.get("duplicate"):
                        ingested += 1

        if isinstance(payload.get("whatsappMessage"), dict):
            out_msg = payload["whatsappMessage"]
            to_digits = re.sub(r"\D", "", str(out_msg.get("to") or ""))
            body, _ = _extract_ycloud_msg_body_and_attachments(out_msg)
            msg_ts = _normalize_iso_ts(out_msg.get("sendTime") or out_msg.get("createTime"))
            if to_digits and body:
                can_learn = (existing_wa_samples + history_learned) < 35
                r = _record_phone_echo(
                    customer_wa_id=to_digits,
                    customer_name="",
                    external_message_id=str(out_msg.get("wamid") or out_msg.get("id") or ""),
                    body_text=body,
                    created_at=msg_ts,
                    learn_style=can_learn,
                    resolve_if_old=True,
                )
                if r.get("recorded"):
                    echoes += 1
                    if can_learn and len(body) >= 25:
                        history_learned += 1

        # Variant B: Grouped threads payload (whatsappSmbHistory.threads)
        hist = payload.get("whatsappSmbHistory") or payload.get("history") or {}
        threads = hist.get("threads") or (hist if isinstance(hist, list) else [])
        for th in threads:
            if not isinstance(th, dict):
                continue
            peer_id = str(th.get("id") or th.get("phone") or "").strip()
            for msg in th.get("messages") or []:
                m_from = re.sub(r"\D", "", str(msg.get("from") or ""))
                m_to = re.sub(r"\D", "", str(msg.get("to") or peer_id))
                body, atts = _extract_ycloud_msg_body_and_attachments(msg)
                if not body:
                    continue
                msg_ts = _normalize_iso_ts(msg.get("sendTime") or msg.get("timestamp") or msg.get("createTime"))
                is_old = _is_older_than_days(msg_ts, days=7)
                is_outbound = bool(own_digits and m_from == own_digits) or str(msg.get("direction") or "").lower() == "outbound"
                if is_outbound:
                    target_peer = m_to or re.sub(r"\D", "", peer_id)
                    can_learn = (existing_wa_samples + history_learned) < 35
                    r = _record_phone_echo(
                        customer_wa_id=target_peer,
                        customer_name="",
                        external_message_id=str(msg.get("id") or msg.get("wamid") or ""),
                        body_text=body,
                        created_at=msg_ts,
                        learn_style=can_learn,
                        resolve_if_old=True,
                    )
                    if r.get("recorded"):
                        echoes += 1
                        if can_learn and len(body) >= 25:
                            history_learned += 1
                else:
                    sender_digits = m_from or re.sub(r"\D", "", peer_id)
                    if sender_digits:
                        res = upsert_inbound_message(
                            channel="whatsapp",
                            external_thread_id=f"wa_{sender_digits}",
                            external_message_id=str(msg.get("id") or msg.get("wamid") or ""),
                            sender_name=normalize_hk_phone(sender_digits),
                            sender_address=_normalize_e164(sender_digits),
                            body_text=body,
                            mailbox_tag="WhatsApp",
                            customer_phone=normalize_hk_phone(sender_digits),
                            customer_handle=_normalize_e164(sender_digits),
                            attachments=atts,
                            created_at=msg_ts,
                            initial_status="resolved" if is_old else "open",
                            initial_unread=0 if is_old else 1,
                        )
                        if not res.get("duplicate"):
                            ingested += 1

    return {
        "event_type": ev_type,
        "ingested": ingested,
        "echoes": echoes,
        "history_learned": history_learned,
    }


async def send_ycloud_whatsapp_reply(
    settings: AppSettings,
    thread: dict[str, Any],
    reply_body: str,
) -> dict[str, Any]:
    """Send a free-form WhatsApp text reply via YCloud API v2 (within active 24h customer window)."""
    if not ycloud_is_configured(settings):
        raise RuntimeError("尚未設定 YCLOUD_API_KEY 或 YCLOUD_WHATSAPP_FROM")
    to_e164 = _normalize_e164(str(thread.get("customer_handle") or thread.get("customer_phone") or ""))
    from_e164 = _normalize_e164(settings.ycloud_whatsapp_from)
    if not to_e164:
        raise ValueError("缺少客人 WhatsApp 電話號碼")

    headers = {
        "X-API-Key": settings.ycloud_api_key,
        "Content-Type": "application/json",
    }
    payload = {
        "from": from_e164,
        "to": to_e164,
        "type": "text",
        "text": {
            "body": reply_body,
            "preview_url": True,
        },
    }
    async with httpx.AsyncClient(timeout=20.0) as client:
        r = await client.post(YCLOUD_SEND_URL, headers=headers, json=payload)
        r.raise_for_status()
        data = r.json()
    return {
        "sent": True,
        "external_message_id": str(data.get("wamid") or data.get("id") or ""),
        "ycloud_id": str(data.get("id") or ""),
    }
