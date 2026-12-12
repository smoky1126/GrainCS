"""Webhook endpoints (Cloudflare Access bypassed on /webhooks/* — strictly HMAC verified)."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request, status

from backend.config import get_settings
from backend.db import get_conn, get_sku_map, log_sync, upsert_order, utc_now_iso
from backend.services.google_sync import upsert_order_to_appsheet_google_sheet, upsert_order_to_gcal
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
