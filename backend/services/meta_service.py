"""Phase 3 Meta Connector (Instagram DM, Facebook Messenger & WhatsApp Business Cloud API Coexistence)."""

from __future__ import annotations

import hashlib
import hmac
from typing import Any

import httpx

from backend.config import AppSettings
from backend.services.inbox_service import upsert_inbound_message
from backend.services.zapiet_parser import normalize_hk_phone

META_GRAPH_VERSION = "v22.0"


def verify_meta_signature(raw_body: bytes, signature_header: str | None, app_secret: str) -> bool:
    """Verify Meta X-Hub-Signature-256 ('sha256=<hex>')."""
    if not app_secret or not signature_header:
        return False
    parts = signature_header.split("=", 1)
    if len(parts) != 2 or parts[0].lower() != "sha256":
        return False
    expected = hmac.new(app_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, parts[1].strip().lower())


def ingest_meta_webhook_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Ingest inbound messages from Facebook Messenger, Instagram DM, or WhatsApp Cloud API."""
    obj = str(payload.get("object") or "").lower()
    ingested = 0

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
                    )
                    if not res.get("duplicate"):
                        ingested += 1

    elif obj in {"page", "instagram"}:
        channel = "instagram" if obj == "instagram" else "messenger"
        for entry in payload.get("entry") or []:
            for ev in entry.get("messaging") or []:
                msg = ev.get("message") or {}
                if not msg or msg.get("is_echo"):
                    continue
                sender_id = str((ev.get("sender") or {}).get("id") or "").strip()
                if not sender_id:
                    continue
                body = str(msg.get("text") or "").strip()
                atts = []
                for a in msg.get("attachments") or []:
                    a_type = str(a.get("type") or "file")
                    a_url = str((a.get("payload") or {}).get("url") or "")
                    atts.append({"mime_type": f"{a_type}/*", "url": a_url, "filename": f"{channel}_{a_type}"})
                    if not body:
                        body = f"[{a_type} 附件]"
                res = upsert_inbound_message(
                    channel=channel,
                    external_thread_id=f"{channel}_{sender_id}",
                    external_message_id=str(msg.get("mid") or ""),
                    sender_name=f"{'IG' if channel == 'instagram' else 'FB'} 客人 {sender_id[-4:]}",
                    sender_address=sender_id,
                    body_text=body,
                    customer_handle=sender_id,
                    attachments=atts,
                )
                if not res.get("duplicate"):
                    ingested += 1

    return {"object": obj, "ingested": ingested}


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
            r.raise_for_status()
            data = r.json()
        msgs = data.get("messages") or []
        return {"sent": True, "external_message_id": str(msgs[0].get("id") if msgs else "")}

    if channel in {"instagram", "messenger"}:
        if not settings.meta_page_access_token:
            raise RuntimeError("尚未設定 Meta Page Access Token")
        url = f"https://graph.facebook.com/{META_GRAPH_VERSION}/me/messages"
        payload = {
            "recipient": {"id": recipient},
            "message": {"text": reply_body},
        }
        headers = {"Authorization": f"Bearer {settings.meta_page_access_token}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.post(url, headers=headers, json=payload)
            r.raise_for_status()
            data = r.json()
        return {"sent": True, "external_message_id": str(data.get("message_id") or "")}

    raise ValueError(f"不支援的外部通道：{channel}")
