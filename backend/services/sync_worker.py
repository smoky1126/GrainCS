"""Background sync worker invoked by graincs-sync.timer every 5 minutes.

Runs:
  1. Shopify 60-minute reconciliation (+ auto-mirror any unsynced orders when AUTO_MIRROR_SHEET=1)
  2. Working File manual override sync (tail 250 rows)
  3. Automatic Gmail CS inbox sync (every 15 minutes when Gmail is connected)
  4. Automatic AI Ops Watchdog scan (every 30 minutes during HK hours 07:00-23:00)
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from backend.config import get_settings
from backend.db import get_conn, get_sku_map, init_db, log_sync, upsert_order, utc_now_iso
from backend.services.gmail_service import gmail_connected, sync_gmail_inbox
from backend.services.google_sync import (
    sync_working_file_overrides_from_sheet,
    upsert_order_to_appsheet_google_sheet,
)
from backend.services.media_cache import backfill_recent_remote_media, prune_old_media
from backend.services.ops_watchdog import run_ops_watchdog
from backend.services.shopify_client import ShopifyClient, enrich_missing_order_creators
from backend.services.zapiet_parser import parse_shopify_webhook_order

HK_TZ = timezone(timedelta(hours=8))


def _minutes_since_last_job(job_name: str) -> float | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT created_at FROM sync_log WHERE job_name = ? ORDER BY id DESC LIMIT 1",
            (job_name,),
        ).fetchone()
    if not row or not row["created_at"]:
        return None
    try:
        dt = datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt).total_seconds() / 60.0
    except Exception:
        return None


async def run_sync() -> dict[str, int]:
    settings = get_settings()
    init_db()
    client = ShopifyClient(settings)
    count = 0
    mirrored = 0
    unsynced_ids: list[str] = []

    if not client.is_configured:
        with get_conn() as conn:
            log_sync(conn, "shopify_reconcile", "skipped", 0, "Shopify Admin token not configured")
    else:
        # Dynamic lookback: at least 6 hours, and automatically expands up to 48 hours
        # if the worker was offline longer, so no downtime gap can ever miss an order.
        last_rec_age = _minutes_since_last_job("shopify_reconcile")
        lookback_min = max(360, min(2880, int((last_rec_age or 360.0) + 60.0)))
        raw_orders = await client.fetch_recent_orders(minutes_back=lookback_min, limit=100)
        with get_conn() as conn:
            sku_map = get_sku_map(conn)
            for raw in raw_orders:
                order_rec, items = parse_shopify_webhook_order(raw, settings, sku_map)
                oid = str(order_rec["shopify_order_id"])
                prev = conn.execute(
                    "SELECT pickup_date, shop_label, raw_shop, payment_status, fulfillment_status, birthday_plate, customer_note, sheet_synced_at FROM orders WHERE shopify_order_id = ?",
                    (oid,),
                ).fetchone()
                prev_sig = (
                    (
                        str(prev["pickup_date"] or ""),
                        str(prev["shop_label"] or ""),
                        str(prev["raw_shop"] or ""),
                        str(prev["payment_status"] or ""),
                        str(prev["fulfillment_status"] or ""),
                        str(prev["birthday_plate"] or ""),
                        str(prev["customer_note"] or ""),
                    )
                    if prev
                    else None
                )
                upsert_order(conn, order_rec, items)
                count += 1
                if settings.auto_mirror_sheet and int(order_rec.get("item_count") or 0) > 0:
                    after = conn.execute(
                        "SELECT pickup_date, shop_label, raw_shop, payment_status, fulfillment_status, birthday_plate, customer_note, sheet_synced_at FROM orders WHERE shopify_order_id = ?",
                        (oid,),
                    ).fetchone()
                    if after:
                        after_sig = (
                            str(after["pickup_date"] or ""),
                            str(after["shop_label"] or ""),
                            str(after["raw_shop"] or ""),
                            str(after["payment_status"] or ""),
                            str(after["fulfillment_status"] or ""),
                            str(after["birthday_plate"] or ""),
                            str(after["customer_note"] or ""),
                        )
                        needs_mirror = (
                            prev_sig is None
                            or (not str(after["sheet_synced_at"] or "").strip())
                            or (after_sig != prev_sig)
                        )
                        if needs_mirror and oid not in unsynced_ids:
                            unsynced_ids.append(oid)
            log_sync(
                conn,
                "shopify_reconcile",
                "ok",
                count,
                f"Reconciled last {lookback_min}m via Shopify Admin API",
            )

    # Resolve creating staff name for any Draft / POS orders missing created_by_staff
    creators_enriched = 0
    if client.is_configured:
        try:
            creators_enriched = await enrich_missing_order_creators(settings, limit=10)
        except Exception:
            creators_enriched = 0

    # Safety net: mirror any reconciled order whose webhook was missed when AUTO_MIRROR_SHEET=1
    if settings.auto_mirror_sheet and unsynced_ids:
        for oid in unsynced_ids[:10]:
            try:
                with get_conn() as conn:
                    row = conn.execute("SELECT * FROM orders WHERE shopify_order_id = ?", (oid,)).fetchone()
                if not row:
                    continue
                res = await upsert_order_to_appsheet_google_sheet(dict(row), settings)
                if res.get("synced"):
                    mirrored += 1
                    with get_conn() as conn:
                        conn.execute(
                            "UPDATE orders SET sheet_synced_at = ? WHERE shopify_order_id = ?",
                            (utc_now_iso(), oid),
                        )
            except Exception:
                pass

    wf_synced = 0
    try:
        wf_res = await sync_working_file_overrides_from_sheet(settings, tail_rows=250)
        wf_synced = int(wf_res.get("synced") or 0)
    except Exception as exc:
        with get_conn() as conn:
            log_sync(conn, "working_file_override_sync", "error", 0, str(exc)[:200])

    # Auto-sync Gmail inbox every 15 minutes so AI Watchdog & CS always have fresh email threads
    gmail_synced = 0
    if gmail_connected(settings):
        gm_age = _minutes_since_last_job("gmail_inbox_sync")
        if gm_age is None or gm_age >= 15.0:
            try:
                gm_res = await sync_gmail_inbox(settings, max_messages=30)
                gmail_synced = int(gm_res.get("synced") or 0)
            except Exception as exc:
                with get_conn() as conn:
                    log_sync(conn, "gmail_inbox_sync", "error", 0, f"scheduled: {str(exc)[:180]}")

    # Auto-run AI Ops Watchdog every 30 minutes during HK operating hours (07:00-23:00)
    watchdog_ran = 0
    now_hk = datetime.now(HK_TZ)
    if 7 <= now_hk.hour < 23:
        wd_age = _minutes_since_last_job("ops_watchdog")
        if wd_age is None or wd_age >= 30.0:
            try:
                await run_ops_watchdog(settings, trigger_source="scheduled", include_ai=True)
                watchdog_ran = 1
            except Exception as exc:
                with get_conn() as conn:
                    log_sync(conn, "ops_watchdog", "error", 0, f"scheduled: {str(exc)[:180]}")

    # Safety net: cache any uncached recent WhatsApp/Meta media links before they expire
    media_cached = 0
    try:
        mc_res = await backfill_recent_remote_media(settings, limit=25)
        media_cached = int(mc_res.get("cached") or 0)
        prune_old_media(settings)
    except Exception:
        media_cached = 0

    return {
        "reconciled": count,
        "creators_enriched": creators_enriched,
        "mirrored": mirrored,
        "working_file_overrides": wf_synced,
        "gmail_synced": gmail_synced,
        "media_cached": media_cached,
        "watchdog_ran": watchdog_ran,
    }


if __name__ == "__main__":
    result = asyncio.run(run_sync())
    print(result, flush=True)
