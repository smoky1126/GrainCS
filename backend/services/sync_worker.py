"""Background sync worker invoked by graincs-sync.timer every 5 minutes."""

from __future__ import annotations

import asyncio

from backend.config import get_settings
from backend.db import get_conn, get_sku_map, init_db, log_sync, upsert_order
from backend.services.google_sync import sync_working_file_overrides_from_sheet
from backend.services.shopify_client import ShopifyClient
from backend.services.zapiet_parser import parse_shopify_webhook_order


async def run_sync() -> dict[str, int]:
    settings = get_settings()
    init_db()
    client = ShopifyClient(settings)
    count = 0
    if not client.is_configured:
        with get_conn() as conn:
            log_sync(conn, "shopify_reconcile", "skipped", 0, "Shopify Admin token not configured")
    else:
        raw_orders = await client.fetch_recent_orders(minutes_back=60, limit=100)
        with get_conn() as conn:
            sku_map = get_sku_map(conn)
            for raw in raw_orders:
                order_rec, items = parse_shopify_webhook_order(raw, settings, sku_map)
                upsert_order(conn, order_rec, items)
                count += 1
            log_sync(conn, "shopify_reconcile", "ok", count, "Reconciled last 60m via Shopify Admin API")

    wf_synced = 0
    try:
        wf_res = await sync_working_file_overrides_from_sheet(settings, tail_rows=250)
        wf_synced = int(wf_res.get("synced") or 0)
    except Exception as exc:
        with get_conn() as conn:
            log_sync(conn, "working_file_override_sync", "error", 0, str(exc)[:200])

    return {"reconciled": count, "working_file_overrides": wf_synced}


if __name__ == "__main__":
    result = asyncio.run(run_sync())
    print(result, flush=True)
