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
from backend.services.inbox_service import (
    _is_phone_like_name,
    find_matching_orders,
    lookup_saved_contact,
    record_outbound_message,
    upsert_inbound_message,
)
from backend.services.kb_service import add_style_sample
from backend.services.zapiet_parser import normalize_hk_phone

YCLOUD_SEND_URL = "https://api.ycloud.com/v2/whatsapp/messages/sendDirectly"
YCLOUD_CONTACTS_URL = "https://api.ycloud.com/v2/contact/contacts"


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
        default_mime = {
            "image": "image/jpeg",
            "sticker": "image/webp",
            "audio": "audio/ogg",
            "video": "video/mp4",
            "document": "application/pdf",
        }.get(mtype, "application/octet-stream")
        mime = str(media.get("mime_type") or media.get("mimeType") or default_mime)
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
            return ("[語音訊息]" if atts else "[語音訊息 — 請於 WhatsApp 手機 App 收聽]"), atts
        label = {"image": "[圖片]", "document": f"[檔案: {fname}]", "video": "[影片]", "sticker": "[貼圖]"}.get(
            mtype, f"[{mtype}]"
        )
        return (f"{label} {caption}".strip()), atts

    if mtype == "location":
        loc = msg.get("location") or {}
        loc_name = str(loc.get("name") or "").strip()
        loc_addr = str(loc.get("address") or "").strip()
        lat = loc.get("latitude")
        lng = loc.get("longitude")
        parts = [p for p in (loc_name, loc_addr) if p]
        if lat is not None and lng is not None:
            parts.append(f"https://maps.google.com/?q={lat},{lng}")
        return ("[位置] " + " · ".join(parts)).strip(), atts

    if mtype == "contacts":
        contacts_list = msg.get("contacts") or []
        names: list[str] = []
        for c in contacts_list[:3]:
            if not isinstance(c, dict):
                continue
            cname = str((c.get("name") or {}).get("formatted_name") or "").strip()
            phones = [str(p.get("phone") or "").strip() for p in (c.get("phones") or []) if isinstance(p, dict) and p.get("phone")]
            if cname and phones:
                names.append(f"{cname} ({phones[0]})")
            elif cname:
                names.append(cname)
            elif phones:
                names.append(phones[0])
        return ("[聯絡人名片] " + "、".join(names)).strip() if names else "[聯絡人名片]", atts

    if mtype == "order":
        order_obj = msg.get("order") or {}
        items = order_obj.get("product_items") or []
        summary = ", ".join(
            f"{it.get('product_retailer_id') or '項目'} x{it.get('quantity') or 1}"
            for it in items[:5]
            if isinstance(it, dict)
        )
        text_note = str(order_obj.get("text") or "").strip()
        label = f"[WhatsApp 購物車] {summary}" if summary else "[WhatsApp 購物車]"
        return (f"{label} {text_note}".strip()), atts

    if mtype == "reaction":
        emoji = str((msg.get("reaction") or {}).get("emoji") or "").strip()
        return (f"[表情回應 {emoji}]" if emoji else "[表情回應]"), atts

    if mtype == "unsupported":
        return "[暫不支援預覽的訊息，請於手機查看]", atts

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
    attachments: list[dict[str, Any]] | None = None,
    created_at: str | None = None,
    learn_style: bool = False,
    resolve_if_old: bool = False,
) -> dict[str, Any]:
    """Ensure thread exists for customer_wa_id and append a phone-sent outbound echo idempotently."""
    clean_digits = re.sub(r"\D", "", customer_wa_id or "")
    if not clean_digits or (not body_text.strip() and not attachments):
        return {"recorded": False}
    ext_thread = f"wa_{clean_digits}"
    phone_disp = normalize_hk_phone(clean_digits)
    now = created_at or utc_now_iso()
    is_old = resolve_if_old and _is_older_than_days(now, days=7)
    saved_contact = lookup_saved_contact(clean_digits)
    matched = find_matching_orders(customer_phone=phone_disp, text=body_text, limit=1)
    matched_oid = matched[0]["shopify_order_id"] if matched else ""
    resolved_cust_name = (
        (saved_contact["display_name"] if saved_contact else "")
        or customer_name
        or (str(matched[0].get("customer_name") or "").strip() if matched else "")
        or phone_disp
    )

    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, matched_order_id FROM inbox_threads WHERE channel = 'whatsapp' AND external_thread_id = ?",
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
                ) VALUES ('whatsapp', ?, 'WhatsApp', '', ?, '', ?, ?, ?, 0, ?, 0, ?, ?, '', ?, ?)
                """,
                (
                    ext_thread,
                    resolved_cust_name,
                    phone_disp,
                    _normalize_e164(clean_digits),
                    "resolved" if is_old else "pending",
                    matched_oid,
                    f"手機回覆：{body_text[:120]}",
                    now,
                    now,
                    now,
                ),
            )
            thread_id = int(cur.lastrowid)
        else:
            thread_id = int(row["id"])
            if matched_oid and not str(row["matched_order_id"] or "").strip():
                conn.execute(
                    "UPDATE inbox_threads SET matched_order_id = ? WHERE id = ?",
                    (matched_oid, thread_id),
                )
            if external_message_id:
                dup = conn.execute(
                    "SELECT id FROM inbox_messages WHERE thread_id = ? AND external_message_id = ?",
                    (thread_id, external_message_id),
                ).fetchone()
                if dup:
                    return {"recorded": False, "duplicate": True, "thread_id": thread_id}

    saved_msg = record_outbound_message(
        thread_id=thread_id,
        body_text=body_text,
        actor_email="whatsapp-app@coexistence",
        actor_name="WhatsApp 手機 App",
        external_message_id=external_message_id,
        attachments=attachments,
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

    return {"recorded": True, "thread_id": thread_id, "message_id": int(saved_msg["id"])}


def ingest_ycloud_webhook_payload(payload: dict[str, Any], settings: AppSettings) -> dict[str, Any]:
    """Process YCloud API v2 webhook event (inbound, smb.message.echoes, smb.history)."""
    ev_type = str(payload.get("type") or "").strip().lower()
    ingested = 0
    echoes = 0
    history_learned = 0
    live_thread_ids: list[int] = []
    media_message_ids: list[int] = []

    if ev_type == "whatsapp.inbound_message.received":
        msg = payload.get("whatsappInboundMessage") or {}
        raw_from = str(msg.get("from") or "").strip()
        digits = re.sub(r"\D", "", raw_from)
        if digits:
            profile_name = str((msg.get("customerProfile") or {}).get("name") or "").strip()
            mtype = str(msg.get("type") or "text").lower()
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
                is_stub=(mtype in {"unsupported", "reaction", "system"}),
            )
            if not res.get("duplicate"):
                ingested += 1
                if res.get("thread_id"):
                    live_thread_ids.append(int(res["thread_id"]))
                if atts and res.get("message_id"):
                    media_message_ids.append(int(res["message_id"]))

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
            body, atts = _extract_ycloud_msg_body_and_attachments(msg)
            r = _record_phone_echo(
                customer_wa_id=to_num,
                customer_name="",
                external_message_id=str(msg.get("wamid") or msg.get("id") or ""),
                body_text=body,
                attachments=atts,
                created_at=_normalize_iso_ts(msg.get("sendTime") or msg.get("createTime") or payload.get("createTime")),
                learn_style=False,
            )
            if r.get("recorded"):
                echoes += 1
                if atts and r.get("message_id"):
                    media_message_ids.append(int(r["message_id"]))

    elif ev_type == "whatsapp.smb.history":
        own_digits = re.sub(r"\D", "", settings.ycloud_whatsapp_from or "")
        existing_wa_samples = _whatsapp_style_sample_count()

        # Variant A: YCloud v2 per-message history event (whatsappInboundMessage / whatsappMessage)
        if isinstance(payload.get("whatsappInboundMessage"), dict):
            in_msg = payload["whatsappInboundMessage"]
            mtype = str(in_msg.get("type") or "text").lower()
            digits = re.sub(r"\D", "", str(in_msg.get("from") or ""))
            # Skip pure unsupported/call-log stubs during historical backfill so they don't create noise threads
            if digits and mtype != "unsupported":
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
                        is_stub=(mtype in {"reaction", "system"}),
                    )
                    if not res.get("duplicate"):
                        ingested += 1

        if isinstance(payload.get("whatsappMessage"), dict):
            out_msg = payload["whatsappMessage"]
            mtype = str(out_msg.get("type") or "text").lower()
            to_digits = re.sub(r"\D", "", str(out_msg.get("to") or ""))
            body, out_atts = _extract_ycloud_msg_body_and_attachments(out_msg)
            msg_ts = _normalize_iso_ts(out_msg.get("sendTime") or out_msg.get("createTime"))
            if to_digits and to_digits != own_digits and (body or out_atts) and mtype != "unsupported":
                r = _record_phone_echo(
                    customer_wa_id=to_digits,
                    customer_name="",
                    external_message_id=str(out_msg.get("wamid") or out_msg.get("id") or ""),
                    body_text=body,
                    attachments=out_atts,
                    created_at=msg_ts,
                    learn_style=False,
                    resolve_if_old=True,
                )
                if r.get("recorded"):
                    echoes += 1
                    if out_atts and not _is_older_than_days(msg_ts, days=7) and r.get("message_id"):
                        media_message_ids.append(int(r["message_id"]))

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
                    if target_peer and target_peer != own_digits:
                        can_learn = (existing_wa_samples + history_learned) < 35
                        r = _record_phone_echo(
                            customer_wa_id=target_peer,
                            customer_name="",
                            external_message_id=str(msg.get("id") or msg.get("wamid") or ""),
                            body_text=body,
                            attachments=atts,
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

    elif ev_type == "whatsapp.smb.app_state_sync":
        # Live WhatsApp Business App phone-contact name sync
        contacts = (
            payload.get("contacts")
            or (payload.get("whatsappSmbAppStateSync") or {}).get("contacts")
            or []
        )
        if isinstance(contacts, list) and contacts:
            with get_conn() as conn:
                for c in contacts:
                    if not isinstance(c, dict):
                        continue
                    phone = re.sub(r"\D", "", str(c.get("phoneNumber") or c.get("phone") or ""))
                    name = str(
                        c.get("fullName")
                        or c.get("nickname")
                        or c.get("name")
                        or c.get("firstName")
                        or ""
                    ).strip()
                    if phone and name and not _is_phone_like_name(name):
                        conn.execute(
                            """
                            UPDATE inbox_threads
                            SET customer_name = ?, updated_at = ?
                            WHERE channel = 'whatsapp' AND external_thread_id = ?
                            """,
                            (name, utc_now_iso(), f"wa_{phone}"),
                        )

    return {
        "event_type": ev_type,
        "ingested": ingested,
        "echoes": echoes,
        "history_learned": history_learned,
        "live_thread_ids": live_thread_ids,
        "media_message_ids": media_message_ids,
    }


def _phone_lookup_keys(raw_phone: str) -> list[str]:
    digits = re.sub(r"\D", "", raw_phone or "")
    if not digits:
        return []
    keys = [digits]
    if len(digits) >= 8:
        keys.append(digits[-8:])
    return keys


async def sync_ycloud_contact_names(settings: AppSettings, max_pages: int = 30) -> dict[str, Any]:
    """Backfill real contact names onto WhatsApp threads and clean up '[unsupported]' backfill ghosts:
    1) Remove pure '[unsupported]' ghost threads and noise stub messages from history backfill
    2) Pull real names from YCloud Contacts directory (GET /v2/contact/contacts)
    3) Fallback to local Shopify orders DB & previously stored inbound message names
    """
    ycloud_map: dict[str, dict[str, str]] = {}
    ycloud_fetched = 0
    ycloud_error = ""

    if settings.ycloud_api_key:
        headers = {"X-API-Key": settings.ycloud_api_key}
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                for page in range(1, max_pages + 1):
                    r = await client.get(
                        YCLOUD_CONTACTS_URL,
                        headers=headers,
                        params={"page": page, "limit": 100},
                    )
                    if r.status_code != 200:
                        ycloud_error = f"HTTP {r.status_code}"
                        break
                    data = r.json()
                    items = data.get("items") or []
                    if not items:
                        break
                    ycloud_fetched += len(items)
                    for item in items:
                        phone = str(item.get("phoneNumber") or "").strip()
                        first_n = str(item.get("firstName") or "").strip()
                        last_n = str(item.get("lastName") or "").strip()
                        full_n = " ".join(p for p in (first_n, last_n) if p).strip()
                        nick = (
                            str(item.get("nickname") or "").strip()
                            or full_n
                            or str(item.get("name") or "").strip()
                        )
                        email_val = str(item.get("email") or "").strip().lower()
                        if not phone:
                            continue
                        for k in _phone_lookup_keys(phone):
                            prev = ycloud_map.get(k) or {}
                            if nick and not _is_phone_like_name(nick):
                                prev["name"] = nick
                            if email_val and "@" in email_val:
                                prev["email"] = email_val
                            if prev:
                                ycloud_map[k] = prev
                    if len(items) < 100:
                        break
        except Exception as exc:
            ycloud_error = str(exc)[:160]

    updated = 0
    from_ycloud = 0
    from_shopify = 0
    from_messages = 0
    purged_unsupported_threads = 0
    purged_unsupported_msgs = 0

    with get_conn() as conn:
        # Step A: Purge pure-[unsupported] ghost threads from history backfill
        del_th = conn.execute(
            """
            DELETE FROM inbox_threads
            WHERE channel = 'whatsapp'
              AND NOT EXISTS (
                  SELECT 1 FROM inbox_messages m
                  WHERE m.thread_id = inbox_threads.id
                    AND m.body_text NOT LIKE '%unsupported%'
                    AND m.body_text NOT LIKE '%暫不支援預覽%'
              )
            """
        )
        purged_unsupported_threads = int(del_th.rowcount or 0)

        # Step B: Remove '[unsupported]' noise messages inside threads that have real messages
        affected_rows = conn.execute(
            """
            SELECT DISTINCT m.thread_id
            FROM inbox_messages m
            JOIN inbox_threads t ON t.id = m.thread_id
            WHERE t.channel = 'whatsapp'
              AND (m.body_text LIKE '%unsupported%' OR m.body_text LIKE '%暫不支援預覽%')
            """
        ).fetchall()
        affected_tids = [int(r["thread_id"]) for r in affected_rows]
        if affected_tids:
            del_m = conn.execute(
                """
                DELETE FROM inbox_messages
                WHERE thread_id IN (SELECT id FROM inbox_threads WHERE channel = 'whatsapp')
                  AND (body_text LIKE '%unsupported%' OR body_text LIKE '%暫不支援預覽%')
                """
            )
            purged_unsupported_msgs = int(del_m.rowcount or 0)
            for tid in affected_tids:
                latest = conn.execute(
                    """
                    SELECT direction, body_text, created_at
                    FROM inbox_messages
                    WHERE thread_id = ?
                    ORDER BY created_at DESC, id DESC LIMIT 1
                    """,
                    (tid,),
                ).fetchone()
                if latest:
                    body_clean = re.sub(r"\s+", " ", str(latest["body_text"] or "").strip())[:140]
                    prefix = "你：" if latest["direction"] == "out" else ""
                    conn.execute(
                        """
                        UPDATE inbox_threads
                        SET last_message_preview = ?,
                            last_message_at = ?,
                            last_inbound_at = COALESCE(
                                (SELECT MAX(created_at) FROM inbox_messages WHERE thread_id = ? AND direction = 'in'),
                                last_inbound_at
                            ),
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (f"{prefix}{body_clean}", str(latest["created_at"]), tid, utc_now_iso(), tid),
                    )

        # Step C: Sync real contact names across all remaining WhatsApp threads
        wa_threads = conn.execute(
            "SELECT id, external_thread_id, customer_name, customer_phone, customer_handle, customer_email "
            "FROM inbox_threads WHERE channel = 'whatsapp'"
        ).fetchall()

        for th in wa_threads:
            tid = int(th["id"])
            cur_name = str(th["customer_name"] or "").strip()
            cur_email = str(th["customer_email"] or "").strip().lower()
            raw_phone = (
                str(th["customer_handle"] or "")
                or str(th["customer_phone"] or "")
                or str(th["external_thread_id"] or "").replace("wa_", "")
            )
            keys = _phone_lookup_keys(raw_phone)
            new_name = ""
            new_email = cur_email
            source = ""

            # Priority 0: Locally imported phone address book (exact iPhone/Android contact name!)
            saved_c = lookup_saved_contact(raw_phone)
            if saved_c and saved_c.get("display_name"):
                new_name = saved_c["display_name"]
                source = "phone_book"
                if not new_email and saved_c.get("email"):
                    new_email = saved_c["email"]

            # Priority 1: YCloud Contacts directory (includes WhatsApp profile & synced phone address book names)
            if not new_name:
                for k in keys:
                    hit = ycloud_map.get(k)
                    if hit:
                        if hit.get("name") and not _is_phone_like_name(hit["name"]):
                            new_name = hit["name"]
                            source = "ycloud"
                        if not new_email and hit.get("email"):
                            new_email = hit["email"]
                        if new_name:
                            break

            # Priority 2: Previously received non-phone sender_name inside inbox_messages (e.g. 'Drew')
            if not new_name and _is_phone_like_name(cur_name):
                msg_rows = conn.execute(
                    "SELECT sender_name FROM inbox_messages WHERE thread_id = ? AND direction = 'in' ORDER BY id ASC",
                    (tid,),
                ).fetchall()
                for mr in msg_rows:
                    sn = str(mr["sender_name"] or "").strip()
                    if sn and not _is_phone_like_name(sn):
                        new_name = sn
                        source = "messages"
                        break

            # Priority 3: Local Shopify orders DB matched by phone
            if not new_name and _is_phone_like_name(cur_name):
                matched = find_matching_orders(customer_phone=raw_phone, limit=1)
                if matched:
                    cand = str(matched[0].get("customer_name") or "").strip()
                    if cand and not _is_phone_like_name(cand):
                        new_name = cand
                        source = "shopify"
                    if not new_email and matched[0].get("customer_email"):
                        new_email = str(matched[0]["customer_email"]).strip().lower()

            # Only update if we found a real name (and either current name is phone-like or phone_book/YCloud has a real name)
            should_update_name = bool(
                new_name
                and new_name != cur_name
                and (_is_phone_like_name(cur_name) or source in {"phone_book", "ycloud"})
            )
            should_update_email = bool(new_email and new_email != cur_email)

            if should_update_name or should_update_email:
                conn.execute(
                    """
                    UPDATE inbox_threads
                    SET customer_name = CASE WHEN ? != '' THEN ? ELSE customer_name END,
                        customer_email = CASE WHEN ? != '' THEN ? ELSE customer_email END,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        new_name if should_update_name else "",
                        new_name if should_update_name else "",
                        new_email if should_update_email else "",
                        new_email if should_update_email else "",
                        utc_now_iso(),
                        tid,
                    ),
                )
                updated += 1
                if source == "ycloud":
                    from_ycloud += 1
                elif source == "shopify":
                    from_shopify += 1
                elif source == "messages":
                    from_messages += 1

    return {
        "updated": updated,
        "checked": len(wa_threads),
        "ycloud_contacts_fetched": ycloud_fetched,
        "from_ycloud": from_ycloud,
        "from_shopify": from_shopify,
        "from_messages": from_messages,
        "purged_unsupported_threads": purged_unsupported_threads,
        "purged_unsupported_msgs": purged_unsupported_msgs,
        "ycloud_error": ycloud_error,
        "status": "ok",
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
