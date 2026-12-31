"""Orders API — AppSheet-matched slices, CS correction + override lock, FTS5 search & PDF export."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel

from backend.auth import AuthenticatedUser, get_current_user, require_roles
from backend.config import get_settings
from backend.db import compute_needs_check_reasons_db, get_conn, get_sku_map, log_audit, log_sync, upsert_order, utc_now_iso
from backend.services.gmail_service import send_direct_gmail
from backend.services.inbox_service import record_outbound_message
from backend.services.ycloud_service import send_ycloud_whatsapp_reply, ycloud_is_configured
from backend.services.zapiet_parser import normalize_hk_phone
from backend.services.google_sync import (
    build_gcal_event_payload,
    build_zapiet_sync_row,
    sync_working_file_overrides_from_sheet,
    upsert_order_to_appsheet_google_sheet,
    upsert_order_to_gcal,
)
from backend.services.pdf_export import build_daily_kitchen_pdf
from backend.services.shopify_client import (
    ShopifyClient,
    enrich_missing_order_creators,
    extract_order_creator_from_events,
)
from backend.services.zapiet_parser import compute_order_group, parse_shopify_webhook_order

HK_TZ = timezone(timedelta(hours=8))
router = APIRouter(prefix="/api", tags=["orders"])


def _hk_today() -> date:
    return datetime.now(HK_TZ).date()


def _attach_inbox_contact_flags(conn: Any, orders: list[dict[str, Any]]) -> None:
    """Annotate orders with has_inbox_contact & inbox_channels in a single fast query (last 45 days)."""
    if not orders:
        return
    cutoff = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat(timespec="seconds")
    threads = conn.execute(
        """
        SELECT channel, matched_order_id, customer_phone, customer_handle, customer_email
        FROM inbox_threads
        WHERE last_message_at >= ?
        """,
        (cutoff,),
    ).fetchall()

    by_oid: dict[str, set[str]] = {}
    by_tail: dict[str, set[str]] = {}
    by_email: dict[str, set[str]] = {}
    for t in threads:
        ch = str(t["channel"] or "").strip().lower()
        if not ch:
            continue
        moid = str(t["matched_order_id"] or "").strip()
        if moid:
            by_oid.setdefault(moid, set()).add(ch)
        for raw_p in (t["customer_phone"], t["customer_handle"]):
            digits = "".join(c for c in str(raw_p or "") if c.isdigit())
            if len(digits) >= 8:
                by_tail.setdefault(digits[-8:], set()).add(ch)
        em = str(t["customer_email"] or "").strip().lower()
        if em:
            by_email.setdefault(em, set()).add(ch)

    for o in orders:
        found: set[str] = set()
        oid = str(o.get("shopify_order_id") or "").strip()
        if oid in by_oid:
            found.update(by_oid[oid])
        p_digits = "".join(c for c in str(o.get("customer_phone") or "") if c.isdigit())
        if len(p_digits) >= 8 and p_digits[-8:] in by_tail:
            found.update(by_tail[p_digits[-8:]])
        em = str(o.get("customer_email") or "").strip().lower()
        if em and em in by_email:
            found.update(by_email[em])
        o["has_inbox_contact"] = bool(found)
        o["inbox_channels"] = sorted(found)


def _get_linked_inbox_threads_for_order(conn: Any, row: Any) -> list[dict[str, Any]]:
    """Return recent linked Inbox conversations (with latest 5 messages) for an order."""
    oid = str(row["shopify_order_id"] or "").strip()
    oname = str(row["order_name"] or "").strip()
    em = str(row["customer_email"] or "").strip().lower()
    digits = "".join(c for c in str(row["customer_phone"] or "") if c.isdigit())
    tail = digits[-8:] if len(digits) >= 8 else ""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat(timespec="seconds")

    seen_ids: list[int] = []
    threads_by_id: dict[int, dict[str, Any]] = {}

    def _collect(rows_found: list[Any]) -> None:
        for r in rows_found:
            tid = int(r["id"])
            if tid not in threads_by_id:
                seen_ids.append(tid)
                threads_by_id[tid] = dict(r)

    _collect(
        conn.execute(
            "SELECT id, channel, status, customer_name, last_message_at, last_message_preview FROM inbox_threads WHERE matched_order_id = ? AND last_message_at >= ? ORDER BY last_message_at DESC LIMIT 3",
            (oid, cutoff),
        ).fetchall()
    )
    if tail:
        _collect(
            conn.execute(
                """
                SELECT id, channel, status, customer_name, last_message_at, last_message_preview
                FROM inbox_threads
                WHERE last_message_at >= ?
                  AND (
                    REPLACE(REPLACE(REPLACE(customer_phone, ' ', ''), '-', ''), '+', '') LIKE ?
                    OR REPLACE(REPLACE(REPLACE(customer_handle, ' ', ''), '-', ''), '+', '') LIKE ?
                  )
                ORDER BY last_message_at DESC LIMIT 3
                """,
                (cutoff, f"%{tail}", f"%{tail}"),
            ).fetchall()
        )
    if em:
        _collect(
            conn.execute(
                "SELECT id, channel, status, customer_name, last_message_at, last_message_preview FROM inbox_threads WHERE LOWER(customer_email) = ? AND last_message_at >= ? ORDER BY last_message_at DESC LIMIT 2",
                (em, cutoff),
            ).fetchall()
        )
    if oname and len(seen_ids) < 2:
        msg_hits = conn.execute(
            """
            SELECT DISTINCT t.id, t.channel, t.status, t.customer_name, t.last_message_at, t.last_message_preview
            FROM inbox_messages m
            JOIN inbox_threads t ON t.id = m.thread_id
            WHERE m.body_text LIKE ? AND m.created_at >= ?
            ORDER BY t.last_message_at DESC LIMIT 2
            """,
            (f"%{oname}%", cutoff),
        ).fetchall()
        _collect(msg_hits)

    out: list[dict[str, Any]] = []
    for tid in seen_ids[:2]:
        t = threads_by_id[tid]
        msgs = conn.execute(
            """
            SELECT id, direction, sender_name, body_text, attachments_json, created_at
            FROM inbox_messages
            WHERE thread_id = ?
            ORDER BY id DESC
            LIMIT 8
            """,
            (tid,),
        ).fetchall()
        parsed_msgs: list[dict[str, Any]] = []
        media_count = 0
        for m in reversed(msgs):
            try:
                atts = json.loads(m["attachments_json"] or "[]")
                if not isinstance(atts, list):
                    atts = []
            except Exception:
                atts = []
            media_count += len(atts)
            parsed_msgs.append(
                {
                    "id": int(m["id"]),
                    "direction": m["direction"],
                    "sender_name": m["sender_name"],
                    "body_text": m["body_text"],
                    "attachments": atts,
                    "created_at": m["created_at"],
                }
            )
        out.append(
            {
                "id": tid,
                "channel": t["channel"],
                "status": t["status"],
                "customer_name": t["customer_name"],
                "last_message_at": t["last_message_at"],
                "last_message_preview": t["last_message_preview"],
                "media_count": media_count,
                "messages": parsed_msgs,
            }
        )
    return out


def _serialize_order(row: Any, today: date) -> dict[str, Any]:
    d = dict(row)
    d["is_large_order"] = bool(d["is_large_order"])
    d["has_mooncake"] = bool(d["has_mooncake"])
    d["has_mooncake_and_cake"] = bool(d["has_mooncake_and_cake"])
    d["kitchen_checked"] = bool(d["kitchen_checked"])
    d["order_group"] = compute_order_group(d["pickup_date"], d["item_count"], today)
    try:
        overrides = json.loads(d.get("manual_overrides_json") or "{}") or {}
    except json.JSONDecodeError:
        overrides = {}
    d["manual_overrides"] = sorted(overrides.keys())
    d["has_manual_override"] = bool(overrides)
    try:
        conflicts = json.loads(d.get("shopify_conflict_json") or "{}") or {}
    except json.JSONDecodeError:
        conflicts = {}
    d["shopify_conflicts"] = conflicts
    d["post_prep_change_alert"] = bool(d.get("post_prep_change_alert"))
    d["needs_check_reasons"] = str(d.get("needs_check_reasons") or "")
    d["sheet_synced_at"] = str(d.get("sheet_synced_at") or "")
    d["order_channel"] = str(d.get("order_channel") or "")
    d["created_by_staff"] = str(d.get("created_by_staff") or "")
    return d


def _build_slice_where(slice_name: str, today: date) -> tuple[str, list[Any], str]:
    today_s = today.isoformat()
    tomorrow_s = (today + timedelta(days=1)).isoformat()

    if slice_name == "today":
        return (
            "o.item_count > 0 AND o.pickup_date = ? AND UPPER(o.payment_status) = 'PAID' AND LOWER(o.fulfillment_status) != 'on hold'",
            [today_s],
            "o.shop_label ASC, o.order_number_int ASC",
        )
    if slice_name == "tomorrow":
        return (
            "o.item_count > 0 AND o.pickup_date = ? AND UPPER(o.payment_status) = 'PAID' AND LOWER(o.fulfillment_status) != 'on hold'",
            [tomorrow_s],
            "o.shop_label ASC, o.order_number_int ASC",
        )
    if slice_name == "upcoming":
        return (
            "o.item_count > 0 AND o.pickup_date >= ? AND UPPER(o.payment_status) = 'PAID' AND LOWER(o.fulfillment_status) != 'on hold'",
            [today_s],
            "o.shop_label ASC, o.pickup_date ASC, o.order_number_int ASC",
        )
    if slice_name == "unpaid":
        return (
            "o.item_count > 0 AND UPPER(o.payment_status) = 'PENDING'",
            [],
            "o.shop_label ASC, o.pickup_date ASC, o.order_number_int ASC",
        )
    return (
        "o.item_count > 0",
        [],
        "o.order_number_int DESC",
    )


def _fts_query(raw: str) -> str:
    tokens = [t.strip().replace('"', "") for t in raw.split() if t.strip()]
    if not tokens:
        return ""
    return " AND ".join(f'"{t}"*' for t in tokens)


@router.get("/dashboard/summary")
def dashboard_summary(
    ref_date: str | None = Query(default=None, description="Optional YYYY-MM-DD reference date"),
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    today = date.fromisoformat(ref_date) if ref_date else _hk_today()
    today_s = today.isoformat()
    tomorrow_s = (today + timedelta(days=1)).isoformat()
    week_end_s = (today + timedelta(days=6)).isoformat()

    with get_conn() as conn:
        def _count(where_sql: str, params: list[Any]) -> int:
            return int(conn.execute(f"SELECT COUNT(*) FROM orders o WHERE {where_sql}", params).fetchone()[0])

        today_where, today_p, _ = _build_slice_where("today", today)
        tom_where, tom_p, _ = _build_slice_where("tomorrow", today)
        up_where, up_p, _ = _build_slice_where("upcoming", today)
        unpaid_where, unpaid_p, _ = _build_slice_where("unpaid", today)

        counts = {
            "today": _count(today_where, today_p),
            "tomorrow": _count(tom_where, tom_p),
            "upcoming": _count(up_where, up_p),
            "unpaid": _count(unpaid_where, unpaid_p),
            "all": _count("o.item_count > 0", []),
            "today_checked": _count(f"{today_where} AND o.kitchen_checked = 1", today_p),
            "upcoming_large": _count(f"{up_where} AND o.is_large_order = 1", up_p),
            "upcoming_mooncake_cake": _count(f"{up_where} AND o.has_mooncake_and_cake = 1", up_p),
            "needs_check": _count(
                "o.item_count > 0 AND o.needs_check_reasons != '' AND (o.pickup_date = '' OR o.pickup_date >= ?)",
                [today_s],
            ),
            "needs_check_all": _count("o.item_count > 0 AND o.needs_check_reasons != ''", []),
        }

        vol_rows = conn.execute(
            """
            SELECT pickup_date, COUNT(*) AS order_count, SUM(total_units) AS unit_count
            FROM orders
            WHERE item_count > 0 AND pickup_date BETWEEN ? AND ? AND UPPER(payment_status) = 'PAID'
            GROUP BY pickup_date
            ORDER BY pickup_date ASC
            """,
            (today_s, week_end_s),
        ).fetchall()
        vol_map = {r["pickup_date"]: {"orders": r["order_count"], "units": r["unit_count"] or 0} for r in vol_rows}
        next_7_days = []
        for i in range(7):
            d_str = (today + timedelta(days=i)).isoformat()
            entry = vol_map.get(d_str, {"orders": 0, "units": 0})
            next_7_days.append({"date": d_str, "orders": entry["orders"], "units": entry["units"]})

        shop_rows = conn.execute(
            f"""
            SELECT o.shop_code, o.shop_label, COUNT(*) AS order_count
            FROM orders o
            WHERE {up_where}
            GROUP BY o.shop_code, o.shop_label
            ORDER BY o.shop_label ASC
            """,
            up_p,
        ).fetchall()

        sync_rows = conn.execute(
            "SELECT job_name, status, records_processed, detail, created_at FROM sync_log ORDER BY id DESC LIMIT 5"
        ).fetchall()

        max_date_row = conn.execute("SELECT MAX(pickup_date) AS max_d FROM orders WHERE pickup_date != ''").fetchone()

        m18_rows = conn.execute(
            "SELECT status FROM m18_export_log WHERE target_date = ?",
            (today_s,),
        ).fetchall()
        m18_today = {
            "total": 15,
            "downloaded": sum(1 for r in m18_rows if r["status"] in {"downloaded", "uploaded"}),
            "uploaded": sum(1 for r in m18_rows if r["status"] == "uploaded"),
        }
        qty_batches = conn.execute(
            """
            SELECT batch_id, actor_email, instruction_note, rolled_back, created_at, COUNT(*) AS cell_count
            FROM qty_audit_log
            GROUP BY batch_id
            ORDER BY MAX(id) DESC
            LIMIT 3
            """
        ).fetchall()

    return {
        "reference_date": today_s,
        "tomorrow_date": tomorrow_s,
        "latest_order_date": max_date_row["max_d"] if max_date_row else "",
        "counts": counts,
        "next_7_days": next_7_days,
        "upcoming_by_shop": [dict(r) for r in shop_rows],
        "recent_syncs": [dict(r) for r in sync_rows],
        "m18_today": m18_today,
        "recent_qty_edits": [dict(r) for r in qty_batches],
    }


@router.get("/orders")
def list_orders(
    slice: str = Query(default="today", pattern="^(today|tomorrow|upcoming|unpaid|all)$"),
    shop: str = Query(default=""),
    channel: str = Query(default=""),
    q: str = Query(default=""),
    date_from: str = Query(default=""),
    date_to: str = Query(default=""),
    large_only: bool = Query(default=False),
    mooncake_only: bool = Query(default=False),
    needs_check_only: bool = Query(default=False),
    ref_date: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    today = date.fromisoformat(ref_date) if ref_date else _hk_today()
    where_clause, params, order_by = _build_slice_where(slice, today)
    clauses = [where_clause]

    if shop:
        clauses.append("(o.shop_code = ? OR o.shop_label = ?)")
        params.extend([shop, shop])
    if channel:
        clauses.append("o.order_channel = ?")
        params.append(channel.strip().lower())
    if date_from:
        clauses.append("o.pickup_date >= ?")
        params.append(date_from[:10])
    if date_to:
        clauses.append("o.pickup_date <= ?")
        params.append(date_to[:10])
    if large_only:
        clauses.append("o.is_large_order = 1")
    if mooncake_only:
        clauses.append("o.has_mooncake = 1")
    if needs_check_only:
        clauses.append("o.needs_check_reasons != ''")

    join_sql = ""
    if q.strip():
        fts = _fts_query(q.strip())
        if fts:
            join_sql = "JOIN orders_fts f ON f.shopify_order_id = o.shopify_order_id"
            clauses.append("orders_fts MATCH ?")
            params.append(fts)

    full_where = " AND ".join(clauses)

    with get_conn() as conn:
        total = int(
            conn.execute(f"SELECT COUNT(*) FROM orders o {join_sql} WHERE {full_where}", params).fetchone()[0]
        )
        rows = conn.execute(
            f"""
            SELECT o.*
            FROM orders o
            {join_sql}
            WHERE {full_where}
            ORDER BY {order_by}
            LIMIT ? OFFSET ?
            """,
            [*params, limit, offset],
        ).fetchall()

        sku_rows = conn.execute(
            f"""
            SELECT oi.sku, MAX(oi.title_en) AS title_en, MAX(oi.title_zh) AS title_zh, SUM(oi.quantity) AS total_qty, COUNT(DISTINCT oi.shopify_order_id) AS order_count
            FROM order_items oi
            JOIN orders o ON o.shopify_order_id = oi.shopify_order_id
            {join_sql}
            WHERE {full_where}
            GROUP BY oi.sku, oi.title_zh
            ORDER BY total_qty DESC, oi.sku ASC
            LIMIT 60
            """,
            params,
        ).fetchall()

    orders = [_serialize_order(r, today) for r in rows]
    with get_conn() as conn:
        _attach_inbox_contact_flags(conn, orders)
    return {
        "slice": slice,
        "reference_date": today.isoformat(),
        "total": total,
        "orders": orders,
        "sku_totals": [dict(r) for r in sku_rows],
    }


@router.get("/orders/export/kitchen-pdf")
def export_kitchen_pdf(
    target_date: str = Query(default="today"),
    _user: AuthenticatedUser = Depends(get_current_user),
) -> Response:
    today = _hk_today()
    if target_date == "today":
        day_str = today.isoformat()
    elif target_date == "tomorrow":
        day_str = (today + timedelta(days=1)).isoformat()
    else:
        day_str = date.fromisoformat(target_date).isoformat()

    settings = get_settings()
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM orders
            WHERE item_count > 0 AND pickup_date = ? AND UPPER(payment_status) = 'PAID' AND LOWER(fulfillment_status) != 'on hold'
            ORDER BY shop_label ASC, order_number_int ASC
            """,
            (day_str,),
        ).fetchall()
        sku_rows = conn.execute(
            """
            SELECT oi.sku, MAX(oi.title_en) AS title_en, MAX(oi.title_zh) AS title_zh, SUM(oi.quantity) AS total_qty
            FROM order_items oi
            JOIN orders o ON o.shopify_order_id = oi.shopify_order_id
            WHERE o.item_count > 0 AND o.pickup_date = ? AND UPPER(o.payment_status) = 'PAID' AND LOWER(o.fulfillment_status) != 'on hold'
            GROUP BY oi.sku, oi.title_zh
            ORDER BY total_qty DESC, oi.sku ASC
            """,
            (day_str,),
        ).fetchall()

    pdf_bytes = build_daily_kitchen_pdf(
        company_name=settings.company_name,
        target_date=day_str,
        orders=[_serialize_order(r, today) for r in rows],
        sku_totals=[dict(r) for r in sku_rows],
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="kitchen-orders-{day_str}.pdf"'},
    )


def _find_whatsapp_thread_for_phone(conn: Any, raw_phone: str) -> Any | None:
    digits = "".join(ch for ch in (raw_phone or "") if ch.isdigit())
    if len(digits) < 8:
        return None
    tail = digits[-8:]
    return conn.execute(
        """
        SELECT * FROM inbox_threads
        WHERE channel = 'whatsapp'
          AND (
            REPLACE(REPLACE(REPLACE(customer_phone, ' ', ''), '-', ''), '+', '') LIKE ?
            OR REPLACE(REPLACE(REPLACE(customer_handle, ' ', ''), '-', ''), '+', '') LIKE ?
          )
        ORDER BY last_message_at DESC
        LIMIT 1
        """,
        (f"%{tail}", f"%{tail}"),
    ).fetchone()


def _is_within_24h_iso(iso_ts: str) -> bool:
    if not iso_ts:
        return False
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt) <= timedelta(hours=24)
    except Exception:
        return False


_HISTORY_FIELD_LABELS = {
    "pickup_date": "取貨 / 送貨日期",
    "time_slot": "時段",
    "shop_label": "分店 / 方式",
    "shop_code": "分店代碼",
    "fulfillment_method": "取貨方式",
    "birthday_plate": "生日牌",
    "customer_note": "客人備註",
    "internal_note": "內部備註",
    "dispatch_shop": "出車分店",
    "payment_status": "付款狀態",
    "fulfillment_status": "出貨狀態",
    "kitchen_checked": "廚房備貨",
    "sku_csv": "產品 SKU",
    "qty_csv": "數量",
}

_HISTORY_ACTION_LABELS = {
    "order_cs_correction": "修正訂單資料",
    "order_update": "更新訂單狀態",
    "shopify_zapiet_update": "Shopify / Zapiet 資料更新",
    "working_file_sheet_edit": "Google Sheet (Working File) 手動修改",
    "conflict_accept_shopify": "衝突處理：套用 Shopify 最新資料",
    "conflict_keep_cs": "衝突處理：保留 CS 人工修正",
    "order_contact_email": "發送 Gmail 聯絡客人",
    "order_contact_whatsapp": "透過 WhatsApp 聯絡客人",
    "watchdog_auto_heal": "Watchdog 一鍵修復試算表同步",
}


@router.get("/orders/{order_id}/history")
async def get_order_change_history(
    order_id: str,
    include_shopify_events: bool = Query(default=True),
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Return unified change history for an order: GrainCS staff edits + Google Sheet edits
    + Shopify/Zapiet webhook diffs + live Shopify native Order Timeline events.
    """
    settings = get_settings()
    with get_conn() as conn:
        exists = conn.execute(
            "SELECT shopify_order_id, order_name, order_channel, created_by_staff, created_at FROM orders WHERE shopify_order_id = ?",
            (order_id,),
        ).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="找不到此訂單")
        audit_rows = conn.execute(
            """
            SELECT id, actor_email, action, before_json, after_json, created_at
            FROM audit_log
            WHERE target_type = 'order' AND target_id = ?
            ORDER BY id DESC
            LIMIT 60
            """,
            (order_id,),
        ).fetchall()

    entries: list[dict[str, Any]] = []
    for r in audit_rows:
        actor_raw = str(r["actor_email"] or "").strip()
        action = str(r["action"] or "")
        try:
            before_d = json.loads(r["before_json"] or "{}") or {}
        except Exception:
            before_d = {}
        try:
            after_d = json.loads(r["after_json"] or "{}") or {}
        except Exception:
            after_d = {}

        if action == "shopify_zapiet_update" or actor_raw == "shopify@webhook":
            source = "shopify_webhook"
            actor_label = "Shopify / Zapiet"
        elif action == "working_file_sheet_edit" or actor_raw == "sheet@working_file":
            source = "sheet"
            actor_label = "Google Sheet (Working File)"
        else:
            source = "graincs"
            u_cfg = settings.users.get(actor_raw.lower())
            actor_label = u_cfg.name if u_cfg else (actor_raw.split("@")[0] if "@" in actor_raw else actor_raw or "CS")

        changes: list[dict[str, str]] = []
        if isinstance(after_d, dict):
            for k, new_val in after_d.items():
                if k in _HISTORY_FIELD_LABELS:
                    old_val = before_d.get(k) if isinstance(before_d, dict) else ""
                    changes.append(
                        {
                            "field": k,
                            "label": _HISTORY_FIELD_LABELS[k],
                            "before": "" if old_val is None else str(old_val),
                            "after": "" if new_val is None else str(new_val),
                        }
                    )

        summary = _HISTORY_ACTION_LABELS.get(action, action)
        if action in {"order_contact_email", "order_contact_whatsapp"} and isinstance(after_d, dict):
            prev = str(after_d.get("preview") or after_d.get("subject") or "").strip()
            if prev:
                summary = f"{summary}：{prev[:80]}"

        entries.append(
            {
                "id": f"audit_{r['id']}",
                "source": source,
                "actor": actor_label,
                "actor_email": actor_raw if source == "graincs" else "",
                "action": action,
                "summary": summary,
                "changes": changes,
                "created_at": str(r["created_at"] or ""),
            }
        )

    shopify_events_loaded = False
    if include_shopify_events:
        shopify = ShopifyClient(settings)
        if shopify.is_configured:
            sh_events = await shopify.fetch_order_events(order_id, limit=25)
            shopify_events_loaded = True
            # Opportunistically cache creator staff name for Draft/POS orders when events are fetched
            if (
                str(exists["order_channel"] or "") in {"draft_order", "pos"}
                and not str(exists["created_by_staff"] or "").strip()
                and sh_events
            ):
                inferred_creator = extract_order_creator_from_events(sh_events)
                if inferred_creator:
                    with get_conn() as conn:
                        conn.execute(
                            "UPDATE orders SET created_by_staff = ? WHERE shopify_order_id = ? AND created_by_staff = ''",
                            (inferred_creator, order_id),
                        )
            for ev in sh_events:
                author = ev["author"] or "Shopify"
                is_zapiet = "zapiet" in author.lower() or "zapiet" in ev["message"].lower()
                entries.append(
                    {
                        "id": ev["id"],
                        "source": "zapiet" if is_zapiet else "shopify_event",
                        "actor": author,
                        "actor_email": "",
                        "action": ev["verb"] or "shopify_event",
                        "summary": ev["message"] or ev["verb"] or "Shopify 事件",
                        "changes": [],
                        "created_at": ev["created_at"],
                    }
                )

    def _sort_key(item: dict[str, Any]) -> str:
        ts = str(item.get("created_at") or "")
        if not ts:
            return ""
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc).isoformat(timespec="seconds")
        except Exception:
            return ts

    entries.sort(key=_sort_key, reverse=True)
    return {
        "order_id": order_id,
        "order_name": str(exists["order_name"] or ""),
        "shopify_events_loaded": shopify_events_loaded,
        "entries": entries[:60],
    }


@router.get("/orders/{order_id}")
def get_order_detail(
    order_id: str,
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    today = _hk_today()
    settings = get_settings()
    shopify = ShopifyClient(settings)
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM orders WHERE shopify_order_id = ?", (order_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="找不到此訂單")
        item_rows = conn.execute(
            "SELECT id, sku, title_en, title_zh, quantity FROM order_items WHERE shopify_order_id = ? ORDER BY id ASC",
            (order_id,),
        ).fetchall()
        contact_rows = conn.execute(
            """
            SELECT actor_email, action, after_json, created_at
            FROM audit_log
            WHERE target_type = 'order' AND target_id = ?
              AND action IN ('order_contact_email', 'order_contact_whatsapp')
            ORDER BY id DESC
            LIMIT 5
            """,
            (order_id,),
        ).fetchall()
        wa_thread = _find_whatsapp_thread_for_phone(conn, str(row["customer_phone"] or ""))
        linked_threads = _get_linked_inbox_threads_for_order(conn, row)

    contact_history: list[dict[str, Any]] = []
    for cr in contact_rows:
        try:
            meta = json.loads(cr["after_json"] or "{}") or {}
        except Exception:
            meta = {}
        contact_history.append(
            {
                "channel": "gmail" if cr["action"] == "order_contact_email" else "whatsapp",
                "actor_email": str(cr["actor_email"] or ""),
                "created_at": str(cr["created_at"] or ""),
                "via": str(meta.get("via") or ("gmail" if cr["action"] == "order_contact_email" else "wa_me")),
                "preview": str(meta.get("preview") or meta.get("subject") or "")[:90],
            }
        )

    wa_direct_ready = bool(
        wa_thread
        and ycloud_is_configured(settings)
        and _is_within_24h_iso(str(wa_thread["last_inbound_at"] or ""))
    )

    order = _serialize_order(row, today)
    return {
        "order": order,
        "items": [dict(r) for r in item_rows],
        "shopify_admin_url": shopify.admin_order_url(order_id),
        "gcal_preview": build_gcal_event_payload(order, settings),
        "zapiet_sync_row_preview": build_zapiet_sync_row(order),
        "contact_history": contact_history,
        "whatsapp_direct_ready": wa_direct_ready,
        "whatsapp_thread_id": int(wa_thread["id"]) if wa_thread else None,
        "linked_inbox_threads": linked_threads,
    }


class OrderUpdatePayload(BaseModel):
    # Kitchen check-off
    kitchen_checked: bool | None = None
    # CS internal tracking
    internal_note: str | None = None
    dispatch_shop: str | None = None
    # CS direct correction fields (locked via manual_overrides_json & synced to AppSheet Google Sheet)
    pickup_date: str | None = None
    time_slot: str | None = None
    shop_code: str | None = None
    shop_label: str | None = None
    fulfillment_method: str | None = None
    birthday_plate: str | None = None
    customer_note: str | None = None
    payment_status: str | None = None
    fulfillment_status: str | None = None
    clear_overrides: bool = False
    sync_to_sheet: bool = False
    sync_to_shopify: bool = False


_CS_ONLY_FIELDS = (
    "internal_note",
    "dispatch_shop",
    "pickup_date",
    "time_slot",
    "shop_code",
    "shop_label",
    "fulfillment_method",
    "birthday_plate",
    "customer_note",
    "payment_status",
    "fulfillment_status",
)

_LOCKABLE_FIELDS = (
    "pickup_date",
    "time_slot",
    "fulfillment_method",
    "shop_code",
    "shop_label",
    "birthday_plate",
    "customer_note",
    "payment_status",
    "fulfillment_status",
)


async def _safe_sync_order_to_sheet(
    serialized: dict[str, Any],
    settings: Any,
    order_id: str,
    context_label: str,
) -> dict[str, Any]:
    """Never let a Google Sheets error turn a saved SQLite order update into a 500."""
    try:
        sheet_sync = await upsert_order_to_appsheet_google_sheet(serialized, settings)
    except Exception as exc:
        err_detail = f"本地已儲存，但同步 Google Sheets 失敗：{str(exc)[:240]}"
        with get_conn() as conn:
            log_sync(conn, "appsheet_sheet_sync", "error", 0, f"{context_label} order={serialized['order_name']} err={str(exc)[:200]}")
        return {"synced": False, "status": "error", "detail": err_detail}

    if sheet_sync.get("synced"):
        synced_at = utc_now_iso()
        status_tag = "ok" if sheet_sync.get("status") in {"updated", "appended"} else "warn"
        with get_conn() as conn:
            conn.execute(
                "UPDATE orders SET sheet_synced_at = ? WHERE shopify_order_id = ?",
                (synced_at, order_id),
            )
            log_sync(
                conn,
                "appsheet_sheet_sync",
                status_tag,
                1,
                f"{context_label} order={serialized['order_name']} ({sheet_sync.get('status')})",
            )
        serialized["sheet_synced_at"] = synced_at
        sheet_sync["sheet_synced_at"] = synced_at
    elif sheet_sync.get("status") in {"sheet_protected", "error"}:
        with get_conn() as conn:
            log_sync(
                conn,
                "appsheet_sheet_sync",
                "error",
                0,
                f"{context_label} order={serialized['order_name']} ({sheet_sync.get('status')}): {str(sheet_sync.get('detail') or '')[:180]}",
            )
    return sheet_sync


async def _safe_sync_order_to_shopify(
    serialized: dict[str, Any],
    settings: Any,
    context_label: str,
) -> dict[str, Any]:
    """Best-effort write-back of CS edits (note, Zapiet tags, note_attributes) to Shopify Admin API."""
    client = ShopifyClient(settings)
    if not client.is_configured:
        return {"synced": False, "status": "not_configured"}
    try:
        res = await client.sync_order_edits_to_shopify(serialized)
    except Exception as exc:
        err_msg = f"Shopify 反向寫入失敗：{str(exc)[:200]}"
        with get_conn() as conn:
            log_sync(conn, "shopify_writeback", "error", 0, f"{context_label} order={serialized['order_name']} {err_msg}")
        return {"synced": False, "status": "error", "detail": err_msg}

    with get_conn() as conn:
        log_sync(
            conn,
            "shopify_writeback",
            "ok" if res.get("synced") else "warn",
            1 if res.get("synced") else 0,
            f"{context_label} order={serialized['order_name']} ({res.get('status')}): {str(res.get('detail') or '')[:140]}",
        )
    return res


@router.patch("/orders/{order_id}")
async def update_order_local(
    order_id: str,
    body: OrderUpdatePayload,
    user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    today = _hk_today()
    settings = get_settings()

    if user.role in {"production", "shop"}:
        if body.clear_overrides or body.sync_to_sheet or body.sync_to_shopify or any(
            getattr(body, f) is not None for f in _CS_ONLY_FIELDS
        ):
            raise HTTPException(status_code=403, detail="廚房/分店權限只可更新備貨狀態")

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM orders WHERE shopify_order_id = ?", (order_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="找不到此訂單")
        item_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT sku, title_en, title_zh, quantity FROM order_items WHERE shopify_order_id = ?",
                (order_id,),
            ).fetchall()
        ]

        current = dict(row)
        try:
            overrides: dict[str, Any] = json.loads(current.get("manual_overrides_json") or "{}") or {}
        except json.JSONDecodeError:
            overrides = {}

        if body.clear_overrides:
            overrides = {}

        before: dict[str, Any] = {}
        after: dict[str, Any] = {}
        updated_vals = dict(current)

        # Resolve shop_code -> shop_label cleanly when CS changes shop without explicit custom label
        if body.shop_code is not None and body.shop_label is None:
            resolved = settings.resolve_shop(body.shop_code)
            updated_vals["shop_code"] = resolved.code
            updated_vals["shop_label"] = resolved.label
            updated_vals["raw_shop"] = resolved.label
            overrides["shop_code"] = True
            overrides["shop_label"] = True
            overrides["raw_shop"] = True

        for f in _LOCKABLE_FIELDS:
            val = getattr(body, f)
            if val is not None:
                clean_val = val.strip() if isinstance(val, str) else val
                if f == "payment_status":
                    clean_val = clean_val.upper()
                if str(current.get(f) or "") != str(clean_val):
                    before[f] = current.get(f)
                    after[f] = clean_val
                    updated_vals[f] = clean_val
                    overrides[f] = True
                    if f == "shop_label":
                        updated_vals["raw_shop"] = clean_val
                        overrides["raw_shop"] = True

        for f in ("internal_note", "dispatch_shop"):
            val = getattr(body, f)
            if val is not None and str(current.get(f) or "") != str(val):
                before[f] = current.get(f)
                after[f] = val
                updated_vals[f] = val

        if body.kitchen_checked is not None:
            new_checked = int(body.kitchen_checked)
            if new_checked != int(current["kitchen_checked"]):
                before["kitchen_checked"] = bool(current["kitchen_checked"])
                after["kitchen_checked"] = bool(new_checked)
                updated_vals["kitchen_checked"] = new_checked
                updated_vals["kitchen_checked_by"] = user.name if body.kitchen_checked else ""
                updated_vals["kitchen_checked_at"] = utc_now_iso() if body.kitchen_checked else ""
            if body.kitchen_checked:
                updated_vals["post_prep_change_alert"] = 0

        # If CS explicitly confirmed the current shop_label during a save, lock it to clear unassigned-delivery warning
        if body.shop_label is not None and body.shop_label.strip():
            overrides["shop_label"] = True

        updated_vals["manual_overrides_json"] = json.dumps(overrides, ensure_ascii=False)
        reasons = compute_needs_check_reasons_db(updated_vals, item_rows)
        now = utc_now_iso()

        conn.execute(
            """
            UPDATE orders
            SET pickup_date = ?, time_slot = ?, fulfillment_method = ?,
                shop_code = ?, shop_label = ?, raw_shop = ?,
                birthday_plate = ?, customer_note = ?,
                payment_status = ?, fulfillment_status = ?,
                internal_note = ?, dispatch_shop = ?,
                kitchen_checked = ?, kitchen_checked_by = ?, kitchen_checked_at = ?,
                manual_overrides_json = ?, post_prep_change_alert = ?, needs_check_reasons = ?, updated_at = ?
            WHERE shopify_order_id = ?
            """,
            (
                updated_vals["pickup_date"],
                updated_vals["time_slot"],
                updated_vals["fulfillment_method"],
                updated_vals["shop_code"],
                updated_vals["shop_label"],
                updated_vals["raw_shop"],
                updated_vals["birthday_plate"],
                updated_vals["customer_note"],
                updated_vals["payment_status"],
                updated_vals["fulfillment_status"],
                updated_vals["internal_note"],
                updated_vals["dispatch_shop"],
                int(updated_vals["kitchen_checked"]),
                updated_vals["kitchen_checked_by"],
                updated_vals["kitchen_checked_at"],
                updated_vals["manual_overrides_json"],
                int(updated_vals.get("post_prep_change_alert") or 0),
                reasons,
                now,
                order_id,
            ),
        )

        # Keep FTS5 index completely up to date
        conn.execute("DELETE FROM orders_fts WHERE shopify_order_id = ?", (order_id,))
        conn.execute(
            """
            INSERT INTO orders_fts (
                shopify_order_id, order_name, shop_label, sku_csv, display_items,
                birthday_plate, customer_note, internal_note, customer_name, customer_phone
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id,
                updated_vals["order_name"],
                updated_vals["shop_label"],
                updated_vals["sku_csv"],
                updated_vals["display_items"],
                updated_vals["birthday_plate"],
                updated_vals["customer_note"],
                updated_vals["internal_note"],
                updated_vals["customer_name"],
                updated_vals["customer_phone"],
            ),
        )

        if before or after or body.clear_overrides:
            log_audit(
                conn,
                actor_email=user.email,
                action="order_cs_correction" if (set(after.keys()) & set(_LOCKABLE_FIELDS)) else "order_update",
                target_type="order",
                target_id=order_id,
                before=before,
                after=after,
            )

        updated_row = conn.execute("SELECT * FROM orders WHERE shopify_order_id = ?", (order_id,)).fetchone()
        serialized = _serialize_order(updated_row, today)

    sheet_sync: dict[str, Any] | None = None
    if body.sync_to_sheet:
        sheet_sync = await _safe_sync_order_to_sheet(serialized, settings, order_id, "patch")

    shopify_sync: dict[str, Any] | None = None
    if body.sync_to_shopify:
        shopify_sync = await _safe_sync_order_to_shopify(serialized, settings, "patch")

    return {"order": serialized, "sheet_sync": sheet_sync, "shopify_sync": shopify_sync}


class OrderContactEmailPayload(BaseModel):
    subject: str
    body_text: str
    from_alias: str = ""


@router.post("/orders/{order_id}/contact-email")
async def contact_order_customer_by_email(
    order_id: str,
    body: OrderContactEmailPayload,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """Send a quick 1-click reminder email (e.g. unpaid order or +$20 birthday plate) via connected CS Gmail."""
    if not body.body_text.strip():
        raise HTTPException(status_code=400, detail="郵件內容不能為空")
    settings = get_settings()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT order_name, customer_email, customer_name, customer_phone FROM orders WHERE shopify_order_id = ?",
            (order_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="找不到此訂單")
        to_email = str(row["customer_email"] or "").strip()
        order_name = str(row["order_name"] or order_id)
        cust_name = str(row["customer_name"] or "").strip() or to_email
        cust_phone = str(row["customer_phone"] or "").strip()
    if not to_email:
        raise HTTPException(status_code=400, detail="此訂單沒有客人電郵地址")

    final_subject = body.subject.strip() or f"{settings.short_name} 訂單 {order_name} 跟進通知"
    try:
        res = await send_direct_gmail(
            settings,
            to_email=to_email,
            subject=final_subject,
            body_text=body.body_text.strip(),
            from_alias=body.from_alias.strip(),
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"發送電郵失敗：{exc}") from exc

    # Record outbound reminder in Unified Inbox using Gmail's real threadId so customer replies thread cleanly
    inbox_thread_id: int | None = None
    gmail_tid = str(res.get("thread_id") or "").strip() or f"order_email_{order_id}"
    now = utc_now_iso()
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM inbox_threads WHERE channel = 'gmail' AND external_thread_id = ?",
            (gmail_tid,),
        ).fetchone()
        if existing:
            inbox_thread_id = int(existing["id"])
        else:
            cur = conn.execute(
                """
                INSERT INTO inbox_threads (
                    channel, external_thread_id, subject, mailbox_tag,
                    customer_name, customer_email, customer_phone, customer_handle,
                    status, is_payment_proof, matched_order_id, unread_count,
                    last_message_preview, last_message_at, last_inbound_at, created_at, updated_at
                ) VALUES ('gmail', ?, ?, ?, ?, ?, ?, ?, 'pending', 0, ?, 0, ?, ?, '', ?, ?)
                """,
                (
                    gmail_tid,
                    final_subject,
                    body.from_alias.strip() or (settings.gmail_cs_mailboxes[0] if settings.gmail_cs_mailboxes else "cs@"),
                    cust_name,
                    to_email.lower(),
                    cust_phone,
                    to_email.lower(),
                    order_id,
                    f"你：{body.body_text.strip()[:120]}",
                    now,
                    now,
                    now,
                ),
            )
            inbox_thread_id = int(cur.lastrowid)

        log_audit(
            conn,
            actor_email=user.email,
            action="order_contact_email",
            target_type="order",
            target_id=order_id,
            after={
                "to": to_email,
                "subject": final_subject[:120],
                "via": "gmail",
                "preview": body.body_text.strip()[:90],
                "inbox_thread_id": inbox_thread_id,
            },
        )

    if inbox_thread_id is not None:
        record_outbound_message(
            thread_id=inbox_thread_id,
            body_text=body.body_text.strip(),
            actor_email=user.email,
            actor_name=user.name or user.email,
            external_message_id=str(res.get("external_message_id") or ""),
            resolve_thread=False,
            created_at=now,
            log_audit_entry=False,
        )

    return {**res, "inbox_thread_id": inbox_thread_id}


class OrderContactWhatsappPayload(BaseModel):
    body_text: str
    mode: str = "auto"  # "auto" (direct via YCloud if within 24h else wa_me_fallback) | "log_only"


@router.post("/orders/{order_id}/contact-whatsapp")
async def contact_order_customer_by_whatsapp(
    order_id: str,
    body: OrderContactWhatsappPayload,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """Send a WhatsApp reminder directly via YCloud (when within 24h customer window) and record
    in Unified Inbox, or log a wa.me outbound reminder so staff never double-contact the customer.
    """
    text = body.body_text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="訊息內容不能為空")
    settings = get_settings()

    with get_conn() as conn:
        row = conn.execute(
            "SELECT order_name, customer_phone, customer_name FROM orders WHERE shopify_order_id = ?",
            (order_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="找不到此訂單")
        raw_phone = str(row["customer_phone"] or "").strip()
        wa_thread = _find_whatsapp_thread_for_phone(conn, raw_phone)

    if not raw_phone:
        raise HTTPException(status_code=400, detail="此訂單沒有客人電話號碼")

    wa_direct_ok = bool(
        body.mode != "log_only"
        and wa_thread
        and ycloud_is_configured(settings)
        and _is_within_24h_iso(str(wa_thread["last_inbound_at"] or ""))
    )

    if wa_direct_ok and wa_thread is not None:
        thread_dict = dict(wa_thread)
        try:
            send_res = await send_ycloud_whatsapp_reply(settings, thread_dict, text)
            tid = int(thread_dict["id"])
            record_outbound_message(
                thread_id=tid,
                body_text=text,
                actor_email=user.email,
                actor_name=user.name or user.email,
                external_message_id=str(send_res.get("external_message_id") or ""),
                resolve_thread=False,
                log_audit_entry=False,
            )
            with get_conn() as conn:
                conn.execute(
                    "UPDATE inbox_threads SET matched_order_id = CASE WHEN matched_order_id = '' THEN ? ELSE matched_order_id END WHERE id = ?",
                    (order_id, tid),
                )
                log_audit(
                    conn,
                    actor_email=user.email,
                    action="order_contact_whatsapp",
                    target_type="order",
                    target_id=order_id,
                    after={"phone": normalize_hk_phone(raw_phone), "via": "ycloud_api", "preview": text[:90], "inbox_thread_id": tid},
                )
            return {"sent": True, "sent_via": "ycloud_api", "inbox_thread_id": tid}
        except Exception as exc:
            # Fall back smoothly to wa.me if Meta rejects outside 24h window
            return {"sent": False, "sent_via": "wa_me_fallback", "detail": str(exc)[:180]}

    # Outside 24h window (or log_only right when staff clicks wa.me):
    # Log contact audit so other staff immediately see "already reminded"; YCloud echo will record the exact message once sent.
    with get_conn() as conn:
        log_audit(
            conn,
            actor_email=user.email,
            action="order_contact_whatsapp",
            target_type="order",
            target_id=order_id,
            after={
                "phone": normalize_hk_phone(raw_phone),
                "via": "wa_me",
                "preview": text[:90],
                "inbox_thread_id": int(wa_thread["id"]) if wa_thread else None,
            },
        )
    return {
        "sent": True,
        "sent_via": "wa_me_logged",
        "inbox_thread_id": int(wa_thread["id"]) if wa_thread else None,
    }


@router.post("/orders/{order_id}/sync-sheet")
async def force_sync_order_to_sheet(
    order_id: str,
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    today = _hk_today()
    settings = get_settings()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM orders WHERE shopify_order_id = ?", (order_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="找不到此訂單")
        serialized = _serialize_order(row, today)

    return await _safe_sync_order_to_sheet(serialized, settings, order_id, "manual_push")


class ResolveConflictPayload(BaseModel):
    decision: str  # "accept_shopify" | "keep_cs"
    sync_to_sheet: bool = True


@router.post("/orders/{order_id}/resolve-conflict")
async def resolve_shopify_conflict(
    order_id: str,
    body: ResolveConflictPayload,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    if body.decision not in {"accept_shopify", "keep_cs"}:
        raise HTTPException(status_code=400, detail="decision must be accept_shopify or keep_cs")

    today = _hk_today()
    settings = get_settings()

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM orders WHERE shopify_order_id = ?", (order_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="找不到此訂單")
        item_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT sku, title_en, title_zh, quantity FROM order_items WHERE shopify_order_id = ?",
                (order_id,),
            ).fetchall()
        ]
        current = dict(row)
        conflicts = json.loads(current.get("shopify_conflict_json") or "{}") or {}
        overrides = json.loads(current.get("manual_overrides_json") or "{}") or {}

        updated_vals = dict(current)
        before: dict[str, Any] = {}
        after: dict[str, Any] = {}

        if body.decision == "accept_shopify":
            for field_name, pair in conflicts.items():
                if field_name in _LOCKABLE_FIELDS:
                    before[field_name] = current.get(field_name)
                    updated_vals[field_name] = pair.get("shopify", "")
                    after[field_name] = updated_vals[field_name]
                    overrides.pop(field_name, None)
                    if field_name == "shop_label":
                        updated_vals["raw_shop"] = updated_vals[field_name]
                        overrides.pop("raw_shop", None)

        updated_vals["manual_overrides_json"] = json.dumps(overrides, ensure_ascii=False)
        updated_vals["shopify_conflict_json"] = "{}"
        reasons = compute_needs_check_reasons_db(updated_vals, item_rows)
        now = utc_now_iso()

        conn.execute(
            """
            UPDATE orders
            SET pickup_date = ?, time_slot = ?, fulfillment_method = ?,
                shop_code = ?, shop_label = ?, raw_shop = ?,
                birthday_plate = ?, customer_note = ?,
                payment_status = ?, fulfillment_status = ?,
                manual_overrides_json = ?, shopify_conflict_json = '{}',
                needs_check_reasons = ?, updated_at = ?
            WHERE shopify_order_id = ?
            """,
            (
                updated_vals["pickup_date"],
                updated_vals["time_slot"],
                updated_vals["fulfillment_method"],
                updated_vals["shop_code"],
                updated_vals["shop_label"],
                updated_vals["raw_shop"],
                updated_vals["birthday_plate"],
                updated_vals["customer_note"],
                updated_vals["payment_status"],
                updated_vals["fulfillment_status"],
                updated_vals["manual_overrides_json"],
                reasons,
                now,
                order_id,
            ),
        )
        conn.execute("DELETE FROM orders_fts WHERE shopify_order_id = ?", (order_id,))
        conn.execute(
            """
            INSERT INTO orders_fts (
                shopify_order_id, order_name, shop_label, sku_csv, display_items,
                birthday_plate, customer_note, internal_note, customer_name, customer_phone
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                order_id,
                updated_vals["order_name"],
                updated_vals["shop_label"],
                updated_vals["sku_csv"],
                updated_vals["display_items"],
                updated_vals["birthday_plate"],
                updated_vals["customer_note"],
                updated_vals["internal_note"],
                updated_vals["customer_name"],
                updated_vals["customer_phone"],
            ),
        )
        log_audit(
            conn,
            actor_email=user.email,
            action=f"conflict_{body.decision}",
            target_type="order",
            target_id=order_id,
            before=before or conflicts,
            after=after or {"kept_cs": True},
        )
        updated_row = conn.execute("SELECT * FROM orders WHERE shopify_order_id = ?", (order_id,)).fetchone()
        serialized = _serialize_order(updated_row, today)

    sheet_sync = None
    if body.sync_to_sheet:
        sheet_sync = await _safe_sync_order_to_sheet(serialized, settings, order_id, f"conflict_{body.decision}")
    return {"order": serialized, "sheet_sync": sheet_sync}


@router.post("/orders/sync-sheet")
async def trigger_working_file_sheet_sync(
    tail_rows: int = Query(default=300, ge=20, le=1000),
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """Pull manual staff edits from 'Working File' tab in Shopify Order Summary into GrainCS."""
    settings = get_settings()
    res = await sync_working_file_overrides_from_sheet(settings, tail_rows=tail_rows)
    return {"ok": True, **res}


@router.post("/orders/sync-shopify")
async def trigger_shopify_sync(
    minutes_back: int = Query(default=1440, ge=5, le=43200),
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    """Pull recent orders directly from Shopify Admin API into SQLite, then apply Working File overrides."""
    settings = get_settings()
    client = ShopifyClient(settings)
    if not client.is_configured:
        raise HTTPException(
            status_code=503,
            detail="尚未設定 SHOPIFY_ADMIN_TOKEN（請先完成 Shopify Custom App 設定）",
        )
    raw_orders = await client.fetch_recent_orders(minutes_back=minutes_back, limit=250)
    synced_names: list[str] = []
    with get_conn() as conn:
        sku_map = get_sku_map(conn)
        for raw in raw_orders:
            order_rec, items = parse_shopify_webhook_order(raw, settings, sku_map)
            upsert_order(conn, order_rec, items)
            synced_names.append(order_rec["order_name"])
        log_sync(
            conn,
            "shopify_manual_pull",
            "ok",
            len(synced_names),
            f"minutes_back={minutes_back}",
        )
    creators_enriched = 0
    try:
        creators_enriched = await enrich_missing_order_creators(settings, limit=25)
    except Exception:
        creators_enriched = 0
    wf_synced = 0
    try:
        wf_res = await sync_working_file_overrides_from_sheet(settings, tail_rows=300)
        wf_synced = int(wf_res.get("synced") or 0)
    except Exception:
        pass
    return {
        "ok": True,
        "synced_count": len(synced_names),
        "creators_enriched": creators_enriched,
        "working_file_overrides": wf_synced,
        "sample_orders": synced_names[:10],
    }


@router.post("/orders/{order_id}/sync-gcal")
async def force_sync_order_to_gcal(
    order_id: str,
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    today = _hk_today()
    settings = get_settings()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM orders WHERE shopify_order_id = ?", (order_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="找不到此訂單")
        serialized = _serialize_order(row, today)

    result = await upsert_order_to_gcal(serialized, settings)
    if result.get("synced") and result.get("event_id"):
        with get_conn() as conn:
            conn.execute(
                "UPDATE orders SET gcal_event_id = ? WHERE shopify_order_id = ?",
                (result["event_id"], order_id),
            )
            log_sync(conn, "gcal_sync", "ok", 1, f"order={serialized['order_name']} ({result['status']})")
    return result
