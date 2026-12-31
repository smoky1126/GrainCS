"""Phase 3 Meta Connector (Instagram DM, Facebook Messenger & WhatsApp Business Cloud API).

Supports:
- HMAC-SHA256 verified live webhooks (/webhooks/meta) for FB Messenger & Instagram DM
- Inbound messages + outbound staff echoes (is_echo from Meta Business Suite / IG mobile app)
- Automatic sender profile enrichment (real FB full names & IG @usernames)
- 1-click historical conversation sync from Meta Graph API (Messenger + Instagram)
- Outbound replies with clean error reporting (e.g. 24-hour messaging window guidance)
"""

from __future__ import annotations

import hashlib
import hmac
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from backend.config import AppSettings
from backend.db import get_conn, log_sync, utc_now_iso
from backend.services.inbox_service import (
    auto_resolve_stale_open_threads,
    record_outbound_message,
    upsert_inbound_message,
)
from backend.services.zapiet_parser import normalize_hk_phone

META_GRAPH_VERSION = "v22.0"
_PROFILE_CACHE: dict[str, str] = {}


def verify_meta_signature(raw_body: bytes, signature_header: str | None, app_secret: str) -> bool:
    """Verify Meta X-Hub-Signature-256 ('sha256=<hex>')."""
    if not app_secret or not signature_header:
        return False
    parts = signature_header.split("=", 1)
    if len(parts) != 2 or parts[0].lower() != "sha256":
        return False
    expected = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, parts[1].strip().lower())


def _normalize_meta_timestamp(raw: Any) -> str:
    """Convert Meta webhook Unix-ms integer or Graph API ISO string to UTC ISO-8601."""
    if raw is None or raw == "":
        return utc_now_iso()
    if isinstance(raw, (int, float)) or (isinstance(raw, str) and raw.strip().isdigit()):
        try:
            num = float(raw)
            if num > 1e12:
                num = num / 1000.0
            return datetime.fromtimestamp(num, tz=timezone.utc).isoformat(timespec="seconds")
        except Exception:
            return utc_now_iso()
    text = str(raw).strip()
    try:
        # Graph API often returns '+0000' without colon
        if re.search(r"[+-]\d{4}$", text):
            text = text[:-2] + ":" + text[-2:]
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat(timespec="seconds")
    except Exception:
        return utc_now_iso()


def _is_generic_meta_name(val: str) -> bool:
    s = (val or "").strip()
    if not s:
        return True
    return bool(re.match(r"^(?:IG|FB)\s*客人\s*\S*$", s, flags=re.I))


def _extract_meta_error(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict):
            code = err.get("code")
            sub = err.get("error_subcode")
            msg = str(err.get("message") or "").strip()
            if code == 10 or sub == 2018278 or "outside of allowed window" in msg.lower():
                return "Meta 24 小時回覆時限已過，請直接於 Meta Business Suite 或手機 IG App 回覆此客人"
            if msg:
                return f"Meta API 錯誤 ({code}): {msg}"
    except Exception:
        pass
    return (resp.text or f"HTTP {resp.status_code}").strip()[:240]


def _extract_meta_message_body_and_atts(msg: dict[str, Any], channel: str) -> tuple[str, list[dict[str, Any]]]:
    body = str(msg.get("text") or msg.get("message") or "").strip()
    atts: list[dict[str, Any]] = []
    raw_atts = msg.get("attachments")
    if isinstance(raw_atts, dict):
        att_list = raw_atts.get("data") or []
    elif isinstance(raw_atts, list):
        att_list = raw_atts
    else:
        att_list = []

    for a in att_list:
        if not isinstance(a, dict):
            continue
        a_type = str(a.get("type") or a.get("mime_type") or "file")
        payload_obj = a.get("payload") or {}
        img_data = a.get("image_data") or {}
        vid_data = a.get("video_data") or {}
        a_url = str(
            payload_obj.get("url")
            or img_data.get("url")
            or vid_data.get("url")
            or a.get("file_url")
            or ""
        )
        mime = str(a.get("mime_type") or f"{a_type}/*")
        fname = str(a.get("name") or f"{channel}_{a_type}")
        atts.append({"mime_type": mime, "url": a_url, "filename": fname})
        if not body:
            label = "圖片" if ("image" in mime.lower() or a_type == "image") else f"{a_type} 附件"
            body = f"[{label}]"
    return body, atts


def ingest_meta_webhook_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Ingest inbound messages and staff echoes from Facebook Messenger, Instagram DM, or WhatsApp Cloud API."""
    obj = str(payload.get("object") or "").lower()
    ingested = 0
    echoes = 0
    live_thread_ids: list[int] = []
    sender_lookups: list[tuple[int, str, str]] = []
    media_message_ids: list[int] = []

    if obj == "whatsapp_business_account":
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                val = change.get("value") or {}
                contacts = {
                    str(c.get("wa_id") or ""): str((c.get("profile") or {}).get("name") or "")
                    for c in (val.get("contacts") or [])
                }
                for msg in val.get("messages") or []:
                    wa_from = str(msg.get("from") or "").strip()
                    msg_id = str(msg.get("id") or "")
                    msg_type = str(msg.get("type") or "text")
                    if msg_type == "text":
                        body = str((msg.get("text") or {}).get("body") or "")
                    elif msg_type == "image":
                        cap = str((msg.get("image") or {}).get("caption") or "")
                        body = f"[圖片] {cap}".strip()
                    elif msg_type == "audio":
                        body = "[語音訊息 — 請於 WhatsApp 手機 App 收聽]"
                    else:
                        body = f"[{msg_type} 訊息]"

                    attachments = []
                    if msg_type in {"image", "document"}:
                        media = msg.get(msg_type) or {}
                        attachments.append(
                            {
                                "media_id": str(media.get("id") or ""),
                                "mime_type": str(media.get("mime_type") or "image/jpeg"),
                                "filename": str(media.get("filename") or f"whatsapp_{msg_type}"),
                            }
                        )

                    res = upsert_inbound_message(
                        channel="whatsapp",
                        external_thread_id=f"wa_{wa_from}",
                        external_message_id=msg_id,
                        sender_name=contacts.get(wa_from) or normalize_hk_phone(wa_from),
                        sender_address=wa_from,
                        body_text=body,
                        customer_phone=normalize_hk_phone(wa_from),
                        customer_handle=wa_from,
                        attachments=attachments,
                        created_at=_normalize_meta_timestamp(msg.get("timestamp")),
                    )
                    if not res.get("duplicate"):
                        ingested += 1
                        live_thread_ids.append(int(res["thread_id"]))

    elif obj in {"page", "instagram"}:
        channel = "instagram" if obj == "instagram" else "messenger"
        for entry in payload.get("entry") or []:
            events: list[dict[str, Any]] = [
                ev for ev in (entry.get("messaging") or []) if isinstance(ev, dict)
            ]
            # Graph API v21–v27 Instagram webhooks (and Meta's Test button) can deliver
            # messages inside entry[].changes[] instead of entry[].messaging[]
            for ch in entry.get("changes") or []:
                if not isinstance(ch, dict):
                    continue
                field = str(ch.get("field") or "").lower()
                val = ch.get("value")
                if field in {"messages", "messaging_postbacks", "message_edit"} and isinstance(val, dict):
                    events.append(val)

            for ev in events:
                msg = ev.get("message") or {}
                postback = ev.get("postback") or {}
                if not msg and not postback:
                    continue

                ts_iso = _normalize_meta_timestamp(ev.get("timestamp") or entry.get("time"))
                sender_id = str((ev.get("sender") or {}).get("id") or "").strip()
                recipient_id = str((ev.get("recipient") or {}).get("id") or "").strip()

                # Outbound staff reply echoed from Meta Business Suite or IG mobile app
                if msg.get("is_echo"):
                    customer_id = recipient_id
                    if not customer_id:
                        continue
                    body, echo_atts = _extract_meta_message_body_and_atts(msg, channel)
                    if not body and not echo_atts:
                        continue
                    ext_tid = f"{channel}_{customer_id}"
                    with get_conn() as conn:
                        existing = conn.execute(
                            "SELECT id FROM inbox_threads WHERE channel = ? AND external_thread_id = ?",
                            (channel, ext_tid),
                        ).fetchone()
                        if existing:
                            tid = int(existing["id"])
                        else:
                            cur = conn.execute(
                                """
                                INSERT INTO inbox_threads (
                                    channel, external_thread_id, subject, mailbox_tag,
                                    customer_name, customer_email, customer_phone, customer_handle,
                                    status, is_payment_proof, matched_order_id, unread_count,
                                    last_message_preview, last_message_at, last_inbound_at, created_at, updated_at
                                ) VALUES (?, ?, '', '', ?, '', '', ?, 'pending', 0, '', 0, ?, ?, '', ?, ?)
                                """,
                                (
                                    channel,
                                    ext_tid,
                                    f"{'IG' if channel == 'instagram' else 'FB'} 客人 {customer_id[-4:]}",
                                    customer_id,
                                    f"你：{body[:120]}",
                                    ts_iso,
                                    ts_iso,
                                    utc_now_iso(),
                                ),
                            )
                            tid = int(cur.lastrowid)
                            sender_lookups.append((tid, customer_id, channel))

                    saved_echo = record_outbound_message(
                        thread_id=tid,
                        body_text=body,
                        actor_email="meta@app",
                        actor_name="IG / Meta App" if channel == "instagram" else "FB / Meta Suite",
                        external_message_id=str(msg.get("mid") or ""),
                        attachments=echo_atts,
                        resolve_thread=False,
                        created_at=ts_iso,
                        log_audit_entry=False,
                    )
                    if echo_atts and saved_echo.get("id"):
                        media_message_ids.append(int(saved_echo["id"]))
                    echoes += 1
                    continue

                if not sender_id:
                    continue

                if postback and not msg:
                    body = str(postback.get("title") or postback.get("payload") or "[按鈕互動]").strip()
                    atts: list[dict[str, Any]] = []
                    mid = str(postback.get("mid") or f"pb_{sender_id}_{ev.get('timestamp') or ''}")
                else:
                    body, atts = _extract_meta_message_body_and_atts(msg, channel)
                    mid = str(msg.get("mid") or "")

                if not body and not atts:
                    continue

                cached_name = _PROFILE_CACHE.get(f"{channel}:{sender_id}") or ""
                fallback_name = f"{'IG' if channel == 'instagram' else 'FB'} 客人 {sender_id[-4:]}"
                res = upsert_inbound_message(
                    channel=channel,
                    external_thread_id=f"{channel}_{sender_id}",
                    external_message_id=mid,
                    sender_name=cached_name or fallback_name,
                    sender_address=sender_id,
                    body_text=body,
                    customer_handle=sender_id,
                    attachments=atts,
                    created_at=ts_iso,
                )
                if not res.get("duplicate"):
                    ingested += 1
                    tid = int(res["thread_id"])
                    if tid not in live_thread_ids:
                        live_thread_ids.append(tid)
                    if not cached_name:
                        sender_lookups.append((tid, sender_id, channel))
                    if atts and res.get("message_id"):
                        media_message_ids.append(int(res["message_id"]))

    return {
        "object": obj,
        "ingested": ingested,
        "echoes": echoes,
        "live_thread_ids": live_thread_ids,
        "sender_lookups": sender_lookups,
        "media_message_ids": media_message_ids,
    }


async def fetch_meta_sender_name(
    settings: AppSettings,
    sender_id: str,
    channel: str,
    client: httpx.AsyncClient | None = None,
) -> str:
    """Resolve real customer display name (FB full name or IG Name / @username) via Meta Graph API."""
    if not settings.meta_page_access_token or not sender_id:
        return ""
    cache_key = f"{channel}:{sender_id}"
    if cache_key in _PROFILE_CACHE:
        return _PROFILE_CACHE[cache_key]

    fields = "name,username" if channel == "instagram" else "name,first_name,last_name"
    url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{sender_id}"
    params = {"fields": fields, "access_token": settings.meta_page_access_token}
    try:
        if client is not None:
            r = await client.get(url, params=params)
        else:
            async with httpx.AsyncClient(timeout=10.0) as tmp:
                r = await tmp.get(url, params=params)
        if not r.is_success:
            return ""
        data = r.json() or {}
        name = str(data.get("name") or "").strip()
        if not name:
            first = str(data.get("first_name") or "").strip()
            last = str(data.get("last_name") or "").strip()
            name = f"{first} {last}".strip()
        username = str(data.get("username") or "").strip().lstrip("@")
        if channel == "instagram" and username:
            resolved = f"{name} (@{username})" if (name and name.lower() != username.lower()) else f"@{username}"
        else:
            resolved = name
        if resolved:
            _PROFILE_CACHE[cache_key] = resolved
        return resolved
    except Exception:
        return ""


async def enrich_meta_thread_names(
    settings: AppSettings,
    lookups: list[tuple[int, str, str]],
) -> int:
    """Update generic 'IG 客人 1234' / 'FB 客人 1234' thread names with real Meta profiles."""
    if not lookups or not settings.meta_page_access_token:
        return 0
    updated = 0
    async with httpx.AsyncClient(timeout=12.0) as client:
        for thread_id, sender_id, channel in lookups[:15]:
            real_name = await fetch_meta_sender_name(settings, sender_id, channel, client=client)
            if not real_name:
                continue
            with get_conn() as conn:
                row = conn.execute(
                    "SELECT customer_name FROM inbox_threads WHERE id = ?",
                    (thread_id,),
                ).fetchone()
                if row and _is_generic_meta_name(str(row["customer_name"] or "")):
                    conn.execute(
                        "UPDATE inbox_threads SET customer_name = ?, updated_at = ? WHERE id = ?",
                        (real_name, utc_now_iso(), thread_id),
                    )
                    updated += 1
    return updated


async def sync_meta_conversations(
    settings: AppSettings,
    limit_per_platform: int = 20,
) -> dict[str, Any]:
    """Pull recent FB Messenger and Instagram DM conversations & message history from Meta Graph API."""
    if not settings.meta_page_access_token:
        return {"status": "not_configured", "detail": "尚未設定 META_PAGE_ACCESS_TOKEN"}

    token = settings.meta_page_access_token
    summary: dict[str, Any] = {
        "status": "ok",
        "page_name": "",
        "ig_username": "",
        "messenger_threads": 0,
        "instagram_threads": 0,
        "messages_synced": 0,
        "warnings": [],
    }

    async with httpx.AsyncClient(timeout=35.0) as client:
        me_resp = await client.get(
            f"https://graph.facebook.com/{META_GRAPH_VERSION}/me",
            params={"fields": "id,name,instagram_business_account{id,username}", "access_token": token},
        )
        if not me_resp.is_success:
            raise RuntimeError(_extract_meta_error(me_resp))
        me_data = me_resp.json() or {}
        own_page_id = str(me_data.get("id") or "").strip()
        summary["page_name"] = str(me_data.get("name") or "").strip()
        ig_acct = me_data.get("instagram_business_account") or {}
        own_ig_id = str(ig_acct.get("id") or "").strip()
        own_ig_username = str(ig_acct.get("username") or "").strip().lower()
        summary["ig_username"] = own_ig_username

        own_ids = {x for x in (own_page_id, own_ig_id) if x}

        for platform, channel in (("messenger", "messenger"), ("instagram", "instagram")):
            if platform == "instagram" and not own_ig_id:
                summary["warnings"].append("Facebook 專頁尚未連結 Instagram 商業帳號")
                continue

            try:
                # Use explicit lightweight fields so Instagram conversations respond much faster
                conv_fields = "id,updated_time,participants,messages.limit(10){id,message,from,created_time,attachments}"
                conv_resp = await client.get(
                    f"https://graph.facebook.com/{META_GRAPH_VERSION}/{own_page_id}/conversations",
                    params={
                        "platform": platform,
                        "fields": conv_fields,
                        "limit": limit_per_platform if platform == "messenger" else min(limit_per_platform, 12),
                        "access_token": token,
                    },
                    timeout=45.0,
                )
                if not conv_resp.is_success:
                    summary["warnings"].append(f"{channel}: {_extract_meta_error(conv_resp)}")
                    continue
                convs = (conv_resp.json() or {}).get("data") or []
            except httpx.TimeoutException:
                # Fallback for slow IG conversations endpoint: fetch smaller batch without nested attachments
                if platform == "instagram":
                    try:
                        conv_resp = await client.get(
                            f"https://graph.facebook.com/{META_GRAPH_VERSION}/{own_page_id}/conversations",
                            params={
                                "platform": "instagram",
                                "fields": "id,updated_time,participants,messages.limit(6){id,message,from,created_time}",
                                "limit": 6,
                                "access_token": token,
                            },
                            timeout=45.0,
                        )
                        convs = (conv_resp.json() or {}).get("data") or [] if conv_resp.is_success else []
                        if not conv_resp.is_success:
                            summary["warnings"].append(f"instagram: {_extract_meta_error(conv_resp)}")
                    except Exception:
                        summary["warnings"].append("Instagram 過往對話 API 逾時（新 IG DM 仍會即時經 Webhook 自動進入）")
                        convs = []
                else:
                    summary["warnings"].append(f"{channel}: Meta API 連線逾時")
                    convs = []
            except Exception as exc:
                summary["warnings"].append(f"{channel}: {str(exc)[:140]}")
                convs = []

            for conv in convs:
                participants = ((conv.get("participants") or {}).get("data")) or []
                cust_part = None
                for p in participants:
                    pid = str(p.get("id") or "").strip()
                    puname = str(p.get("username") or "").strip().lower()
                    if pid and pid not in own_ids and (not own_ig_username or puname != own_ig_username):
                        cust_part = p
                        break
                if not cust_part:
                    continue

                cust_id = str(cust_part.get("id") or "").strip()
                raw_name = str(cust_part.get("name") or "").strip()
                raw_uname = str(cust_part.get("username") or "").strip().lstrip("@")
                if channel == "instagram" and raw_uname:
                    cust_name = f"{raw_name} (@{raw_uname})" if (raw_name and raw_name.lower() != raw_uname.lower()) else f"@{raw_uname}"
                else:
                    cust_name = raw_name or f"{'IG' if channel == 'instagram' else 'FB'} 客人 {cust_id[-4:]}"
                if cust_name and not _is_generic_meta_name(cust_name):
                    _PROFILE_CACHE[f"{channel}:{cust_id}"] = cust_name

                raw_msgs = list(((conv.get("messages") or {}).get("data")) or [])
                if not raw_msgs:
                    continue
                # Graph API returns newest-first -> reverse to chronological (oldest -> newest)
                raw_msgs.reverse()

                ext_tid = f"{channel}_{cust_id}"
                thread_id: int | None = None
                had_new = False

                for m in raw_msgs:
                    mid = str(m.get("id") or "").strip()
                    ts_iso = _normalize_meta_timestamp(m.get("created_time"))
                    from_obj = m.get("from") or {}
                    from_id = str(from_obj.get("id") or "").strip()
                    from_uname = str(from_obj.get("username") or "").strip().lower()
                    is_own = (from_id in own_ids) or (bool(own_ig_username) and from_uname == own_ig_username)
                    body, atts = _extract_meta_message_body_and_atts(m, channel)
                    if not body and not atts:
                        continue

                    if is_own:
                        if thread_id is None:
                            with get_conn() as conn:
                                ex = conn.execute(
                                    "SELECT id FROM inbox_threads WHERE channel = ? AND external_thread_id = ?",
                                    (channel, ext_tid),
                                ).fetchone()
                                if ex:
                                    thread_id = int(ex["id"])
                                else:
                                    cur = conn.execute(
                                        """
                                        INSERT INTO inbox_threads (
                                            channel, external_thread_id, subject, mailbox_tag,
                                            customer_name, customer_email, customer_phone, customer_handle,
                                            status, is_payment_proof, matched_order_id, unread_count,
                                            last_message_preview, last_message_at, last_inbound_at, created_at, updated_at
                                        ) VALUES (?, ?, '', '', ?, '', '', ?, 'pending', 0, '', 0, ?, ?, '', ?, ?)
                                        """,
                                        (channel, ext_tid, cust_name, cust_id, f"你：{body[:120]}", ts_iso, ts_iso, utc_now_iso()),
                                    )
                                    thread_id = int(cur.lastrowid)
                        record_outbound_message(
                            thread_id=thread_id,
                            body_text=body,
                            actor_email="meta@app",
                            actor_name="IG / Meta App" if channel == "instagram" else "FB / Meta Suite",
                            external_message_id=mid,
                            resolve_thread=False,
                            created_at=ts_iso,
                            log_audit_entry=False,
                        )
                    else:
                        res = upsert_inbound_message(
                            channel=channel,
                            external_thread_id=ext_tid,
                            external_message_id=mid,
                            sender_name=cust_name,
                            sender_address=cust_id,
                            body_text=body,
                            customer_handle=cust_id,
                            attachments=atts,
                            created_at=ts_iso,
                        )
                        thread_id = int(res["thread_id"])
                        if not res.get("duplicate"):
                            summary["messages_synced"] += 1
                            had_new = True

                # Upgrade generic thread name if we now have a real name from participants
                if thread_id and cust_name and not _is_generic_meta_name(cust_name):
                    with get_conn() as conn:
                        row = conn.execute(
                            "SELECT customer_name FROM inbox_threads WHERE id = ?",
                            (thread_id,),
                        ).fetchone()
                        if row and _is_generic_meta_name(str(row["customer_name"] or "")):
                            conn.execute(
                                "UPDATE inbox_threads SET customer_name = ?, updated_at = ? WHERE id = ?",
                                (cust_name, utc_now_iso(), thread_id),
                            )

                if had_new:
                    if channel == "messenger":
                        summary["messenger_threads"] += 1
                    else:
                        summary["instagram_threads"] += 1

    summary["auto_resolved"] = auto_resolve_stale_open_threads(90)
    with get_conn() as conn:
        log_sync(
            conn,
            "meta_sync",
            "ok" if not summary["warnings"] else "warn",
            int(summary["messages_synced"]),
            f"fb={summary['messenger_threads']} ig={summary['instagram_threads']} msgs={summary['messages_synced']}",
        )
    return summary


async def send_meta_reply(
    settings: AppSettings,
    thread: dict[str, Any],
    reply_body: str,
) -> dict[str, Any]:
    """Send outbound reply to WhatsApp Cloud API, Instagram DM, or Facebook Messenger."""
    channel = str(thread.get("channel") or "").lower()
    recipient = str(thread.get("customer_handle") or "").strip()
    if not recipient:
        raise ValueError("缺少客人通訊 ID，無法透過 API 傳送")

    if channel == "whatsapp":
        if not (settings.whatsapp_phone_number_id and settings.whatsapp_access_token):
            raise RuntimeError("尚未設定 WhatsApp Cloud API Token")
        url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/{settings.whatsapp_phone_number_id}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "to": recipient,
            "type": "text",
            "text": {"body": reply_body},
        }
        headers = {"Authorization": f"Bearer {settings.whatsapp_access_token}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.post(url, headers=headers, json=payload)
            if not r.is_success:
                raise RuntimeError(_extract_meta_error(r))
            data = r.json()
        msgs = data.get("messages") or []
        return {"sent": True, "external_message_id": str(msgs[0].get("id") if msgs else "")}

    if channel in {"instagram", "messenger"}:
        if not settings.meta_page_access_token:
            raise RuntimeError("尚未設定 Meta Page Access Token")
        url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/me/messages"
        payload: dict[str, Any] = {
            "recipient": {"id": recipient},
            "message": {"text": reply_body},
        }
        if channel == "messenger":
            payload["messaging_type"] = "RESPONSE"
        headers = {"Authorization": f"Bearer {settings.meta_page_access_token}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.post(url, headers=headers, json=payload)
            if not r.is_success:
                raise RuntimeError(_extract_meta_error(r))
            data = r.json()
        return {"sent": True, "external_message_id": str(data.get("message_id") or "")}

    raise ValueError(f"不支援的外部通道：{channel}")
