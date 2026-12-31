"""Webhook endpoints (Cloudflare Access bypassed on /webhooks/* — strictly HMAC verified)."""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response, status

from backend.config import get_settings
from backend.db import get_conn, get_sku_map, log_sync, upsert_order, utc_now_iso
from backend.services.ai_copilot import prepare_thread_ai_draft
from backend.services.gemini_client import gemini_is_configured
from backend.services.google_sync import upsert_order_to_appsheet_google_sheet, upsert_order_to_gcal
from backend.services.media_cache import cache_message_attachments
from backend.services.meta_service import (
    enrich_meta_thread_names,
    ingest_meta_webhook_payload,
    verify_meta_signature,
)
from backend.services.shopify_client import ShopifyClient, enrich_missing_order_creators
from backend.services.ycloud_service import ingest_ycloud_webhook_payload, verify_ycloud_signature
from backend.services.zapiet_parser import parse_shopify_webhook_order, verify_shopify_hmac

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/shopify")
async def shopify_order_webhook(
    request: Request,
    x_shopify_hmac_sha256: str = Header(default=""),
    x_shopify_topic: str = Header(default="orders/updated"),
) -> dict[str, Any]:
    settings = get_settings()
    raw_body = await request.body()

    if not settings.shopify_webhook_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SHOPIFY_WEBHOOK_SECRET is not configured.",
        )

    if not verify_shopify_hmac(raw_body, x_shopify_hmac_sha256, settings.shopify_webhook_secret):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Shopify webhook HMAC signature.",
        )

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Malformed JSON payload") from exc

    with get_conn() as conn:
        sku_map = get_sku_map(conn)
        order_rec, items = parse_shopify_webhook_order(payload, settings, sku_map)
        upsert_order(conn, order_rec, items)
        saved_row = conn.execute(
            "SELECT * FROM orders WHERE shopify_order_id = ?", (order_rec["shopify_order_id"],)
        ).fetchone()
        saved = dict(saved_row) if saved_row else order_rec
        log_sync(conn, f"webhook:{x_shopify_topic}", "ok", 1, f"order={saved['order_name']}")

    # Non-blocking creator staff resolution for Draft / POS orders
    if (
        str(saved.get("order_channel") or "") in {"draft_order", "pos"}
        and not str(saved.get("created_by_staff") or "").strip()
        and ShopifyClient(settings).is_configured
    ):
        asyncio.create_task(
            enrich_missing_order_creators(settings, [str(saved["shopify_order_id"])], limit=1)
        )

    # Non-blocking downstream mirror to AppSheet (Zapiet Sync) & CS BG Calendar when enabled
    sheet_status = "disabled_parallel_zapier"
    gcal_status = "skipped"
    if settings.auto_mirror_sheet:
        try:
            s_res = await upsert_order_to_appsheet_google_sheet(saved, settings)
            sheet_status = s_res.get("status", "skipped")
            if s_res.get("synced"):
                with get_conn() as conn:
                    conn.execute(
                        "UPDATE orders SET sheet_synced_at = ? WHERE shopify_order_id = ?",
                        (utc_now_iso(), saved["shopify_order_id"]),
                    )
        except Exception as exc:
            sheet_status = f"error:{exc}"

    try:
        g_res = await upsert_order_to_gcal(saved, settings)
        gcal_status = g_res.get("status", "skipped")
        if g_res.get("synced") and g_res.get("event_id"):
            with get_conn() as conn:
                conn.execute(
                    "UPDATE orders SET gcal_event_id = ? WHERE shopify_order_id = ?",
                    (g_res["event_id"], saved["shopify_order_id"]),
                )
    except Exception as exc:
        gcal_status = f"error:{exc}"

    return {
        "ok": True,
        "topic": x_shopify_topic,
        "order_name": saved["order_name"],
        "pickup_date": saved["pickup_date"],
        "shop_label": saved["shop_label"],
        "appsheet_mirror": sheet_status,
        "gcal_sync": gcal_status,
    }


@router.get("/meta")
def meta_webhook_verify(
    hub_mode: str = Query(default="", alias="hub.mode"),
    hub_verify_token: str = Query(default="", alias="hub.verify_token"),
    hub_challenge: str = Query(default="", alias="hub.challenge"),
) -> Response:
    """Meta webhook subscription verification for Instagram DM, Messenger & WhatsApp Cloud API."""
    settings = get_settings()
    if not settings.meta_verify_token:
        raise HTTPException(status_code=503, detail="META_VERIFY_TOKEN not configured")
    if hub_mode == "subscribe" and hub_verify_token == settings.meta_verify_token:
        return Response(content=hub_challenge, media_type="text/plain")
    raise HTTPException(status_code=403, detail="Invalid Meta verify token")


@router.post("/meta")
async def meta_webhook_ingest(
    request: Request,
    x_hub_signature_256: str = Header(default=""),
) -> dict[str, Any]:
    """Receive HMAC-SHA256 verified inbound messages from IG DM, FB Messenger & WhatsApp Cloud API."""
    settings = get_settings()
    raw_body = await request.body()
    if not settings.meta_app_secret:
        raise HTTPException(status_code=503, detail="META_APP_SECRET not configured")
    if not verify_meta_signature(raw_body, x_hub_signature_256, settings.meta_app_secret):
        raise HTTPException(status_code=401, detail="Invalid Meta webhook HMAC signature")
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Malformed JSON payload") from exc
    res = await asyncio.to_thread(ingest_meta_webhook_payload, payload)
    live_tids = res.pop("live_thread_ids", []) or []
    sender_lookups = res.pop("sender_lookups", []) or []
    media_mids = res.pop("media_message_ids", []) or []

    if live_tids or sender_lookups or media_mids:
        async def _post_meta_bg(
            tids: list[int],
            lookups: list[tuple[int, str, str]],
            mids: list[int],
        ) -> None:
            for mid in mids[:10]:
                try:
                    await cache_message_attachments(mid, settings)
                except Exception:
                    pass
            if lookups and settings.meta_page_access_token:
                try:
                    await enrich_meta_thread_names(settings, lookups)
                except Exception:
                    pass
            if tids and gemini_is_configured(settings):
                for tid in tids[:3]:
                    try:
                        await prepare_thread_ai_draft(settings, tid, tone="standard")
                    except Exception:
                        pass

        asyncio.create_task(_post_meta_bg(live_tids, sender_lookups, media_mids))

    with get_conn() as conn:
        log_sync(
            conn,
            f"webhook:meta:{res['object']}",
            "ok",
            res["ingested"] + res.get("echoes", 0),
            f"in={res['ingested']} echo={res.get('echoes', 0)}",
        )
    return {"ok": True, **res}


@router.post("/ycloud")
async def ycloud_whatsapp_webhook(
    request: Request,
    ycloud_signature: str = Header(default="", alias="YCloud-Signature"),
) -> dict[str, Any]:
    """Receive HMAC-SHA256 verified YCloud v2 WhatsApp Business App Coexistence webhooks
    (inbound customer messages, phone app smb.message.echoes, and 6-month smb.history backfill).
    """
    settings = get_settings()
    raw_body = await request.body()
    if not settings.ycloud_webhook_secret:
        raise HTTPException(status_code=503, detail="YCLOUD_WEBHOOK_SECRET not configured")
    if not verify_ycloud_signature(raw_body, ycloud_signature, settings.ycloud_webhook_secret):
        raise HTTPException(status_code=401, detail="Invalid YCloud-Signature HMAC signature")
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Malformed JSON payload") from exc

    res = await asyncio.to_thread(ingest_ycloud_webhook_payload, payload, settings)
    # Cache incoming/echoed WhatsApp media locally immediately so signed YCloud URLs never expire,
    # and pre-generate an AI reply draft in the background for live inbound messages.
    live_tids = res.pop("live_thread_ids", []) or []
    media_mids = res.pop("media_message_ids", []) or []
    should_draft = bool(
        live_tids and res["event_type"] == "whatsapp.inbound_message.received" and gemini_is_configured(settings)
    )
    if media_mids or should_draft:
        async def _post_ycloud_bg(mids: list[int], tids: list[int], run_draft: bool) -> None:
            for mid in mids[:15]:
                try:
                    await cache_message_attachments(mid, settings)
                except Exception:
                    pass
            if run_draft:
                for tid in tids[:3]:
                    try:
                        await prepare_thread_ai_draft(settings, tid, tone="standard")
                    except Exception:
                        pass

        asyncio.create_task(_post_ycloud_bg(media_mids, live_tids, should_draft))

    # Avoid flooding sync_log with hundreds of individual smb.history backfill events
    if res["event_type"] != "whatsapp.smb.history" or res["history_learned"] > 0:
        with get_conn() as conn:
            log_sync(
                conn,
                f"webhook:ycloud:{res['event_type']}",
                "ok",
                res["ingested"] + res["echoes"],
                f"in={res['ingested']} echo={res['echoes']} learned={res['history_learned']}",
            )
    return {"ok": True, **res}
