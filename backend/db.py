"""Local SQLite WAL + FTS5 database engine for GrainCS."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from backend.config import get_settings

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS skus (
    sku TEXT PRIMARY KEY,
    name_en TEXT NOT NULL DEFAULT '',
    name_zh TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    shopify_order_id TEXT PRIMARY KEY,
    order_name TEXT NOT NULL,
    order_number_int INTEGER NOT NULL DEFAULT 0,
    pickup_date TEXT NOT NULL DEFAULT '',
    time_slot TEXT NOT NULL DEFAULT '',
    fulfillment_method TEXT NOT NULL DEFAULT 'pickup',
    shop_code TEXT NOT NULL DEFAULT 'UNASSIGNED',
    shop_label TEXT NOT NULL DEFAULT '',
    raw_shop TEXT NOT NULL DEFAULT '',
    sku_csv TEXT NOT NULL DEFAULT '',
    item_csv TEXT NOT NULL DEFAULT '',
    qty_csv TEXT NOT NULL DEFAULT '',
    item_count INTEGER NOT NULL DEFAULT 0,
    total_units INTEGER NOT NULL DEFAULT 0,
    display_items TEXT NOT NULL DEFAULT '',
    birthday_plate TEXT NOT NULL DEFAULT '',
    customer_note TEXT NOT NULL DEFAULT '',
    internal_note TEXT NOT NULL DEFAULT '',
    dispatch_shop TEXT NOT NULL DEFAULT '',
    payment_status TEXT NOT NULL DEFAULT 'PENDING',
    fulfillment_status TEXT NOT NULL DEFAULT 'unfulfilled',
    kitchen_checked INTEGER NOT NULL DEFAULT 0,
    kitchen_checked_by TEXT NOT NULL DEFAULT '',
    kitchen_checked_at TEXT NOT NULL DEFAULT '',
    is_large_order INTEGER NOT NULL DEFAULT 0,
    has_mooncake INTEGER NOT NULL DEFAULT 0,
    has_mooncake_and_cake INTEGER NOT NULL DEFAULT 0,
    customer_name TEXT NOT NULL DEFAULT '',
    customer_phone TEXT NOT NULL DEFAULT '',
    customer_email TEXT NOT NULL DEFAULT '',
    delivery_address TEXT NOT NULL DEFAULT '',
    zapiet_raw_tag TEXT NOT NULL DEFAULT '',
    gcal_event_id TEXT NOT NULL DEFAULT '',
    manual_overrides_json TEXT NOT NULL DEFAULT '{}',
    shopify_conflict_json TEXT NOT NULL DEFAULT '{}',
    post_prep_change_alert INTEGER NOT NULL DEFAULT 0,
    needs_check_reasons TEXT NOT NULL DEFAULT '',
    sheet_synced_at TEXT NOT NULL DEFAULT '',
    order_channel TEXT NOT NULL DEFAULT '',
    created_by_staff TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'shopify',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_orders_pickup_date ON orders(pickup_date);
CREATE INDEX IF NOT EXISTS idx_orders_shop_date ON orders(shop_label, pickup_date);
CREATE INDEX IF NOT EXISTS idx_orders_payment ON orders(payment_status, pickup_date);
CREATE INDEX IF NOT EXISTS idx_orders_num ON orders(order_number_int DESC);

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    shopify_order_id TEXT NOT NULL REFERENCES orders(shopify_order_id) ON DELETE CASCADE,
    sku TEXT NOT NULL DEFAULT '',
    title_en TEXT NOT NULL DEFAULT '',
    title_zh TEXT NOT NULL DEFAULT '',
    quantity INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_order_items_order ON order_items(shopify_order_id);
CREATE INDEX IF NOT EXISTS idx_order_items_sku ON order_items(sku);

CREATE VIRTUAL TABLE IF NOT EXISTS orders_fts USING fts5(
    shopify_order_id UNINDEXED,
    order_name,
    shop_label,
    sku_csv,
    display_items,
    birthday_plate,
    customer_note,
    internal_note,
    customer_name,
    customer_phone
);

CREATE TABLE IF NOT EXISTS sync_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_name TEXT NOT NULL,
    status TEXT NOT NULL,
    records_processed INTEGER NOT NULL DEFAULT 0,
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_email TEXT NOT NULL,
    action TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    before_json TEXT NOT NULL DEFAULT '{}',
    after_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

-- Phase 2: Module 3 (M18 Daily Single-Tab CSV Exporter)
CREATE TABLE IF NOT EXISTS m18_export_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    target_date TEXT NOT NULL,
    shop_code TEXT NOT NULL,
    category TEXT NOT NULL,
    sheet_id TEXT NOT NULL DEFAULT '',
    sheet_gid TEXT NOT NULL DEFAULT '',
    tab_name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    total_sales REAL NOT NULL DEFAULT 0,
    row_count INTEGER NOT NULL DEFAULT 0,
    updated_by TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    UNIQUE(target_date, shop_code, category)
);

-- Phase 2: Module 4 (Local SQLite Sales Cache for sub-0.3s 5-Shop Production Forecast)
CREATE TABLE IF NOT EXISTS daily_sales_cache (
    shop_code TEXT NOT NULL,
    category TEXT NOT NULL,
    sale_date TEXT NOT NULL,
    weekday INTEGER NOT NULL,
    product_id TEXT NOT NULL,
    product_name TEXT NOT NULL,
    leftover REAL NOT NULL DEFAULT 0,
    incoming REAL NOT NULL DEFAULT 0,
    produced REAL NOT NULL DEFAULT 0,
    sold REAL NOT NULL DEFAULT 0,
    total_available REAL NOT NULL DEFAULT 0,
    damaged REAL NOT NULL DEFAULT 0,
    locked REAL NOT NULL DEFAULT 0,
    tasting REAL NOT NULL DEFAULT 0,
    unit_price REAL NOT NULL DEFAULT 0,
    sales_amount REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (shop_code, category, sale_date, product_id, product_name)
);
CREATE INDEX IF NOT EXISTS idx_daily_sales_lookup ON daily_sales_cache(shop_code, category, sale_date);

CREATE TABLE IF NOT EXISTS sales_month_sync (
    shop_code TEXT NOT NULL,
    category TEXT NOT NULL,
    year INTEGER NOT NULL,
    month INTEGER NOT NULL,
    sheet_id TEXT NOT NULL DEFAULT '',
    sheet_name TEXT NOT NULL DEFAULT '',
    days_cached INTEGER NOT NULL DEFAULT 0,
    synced_at TEXT NOT NULL,
    PRIMARY KEY (shop_code, category, year, month)
);

CREATE TABLE IF NOT EXISTS forecast_rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_type TEXT NOT NULL,
    source_match TEXT NOT NULL,
    target_skus_json TEXT NOT NULL DEFAULT '[]',
    multiplier REAL NOT NULL DEFAULT 1.0,
    enabled INTEGER NOT NULL DEFAULT 1,
    note TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    UNIQUE(rule_type, source_match)
);

-- Phase 2: Module 5 (Production Qty Cell-Level Audit & 1-Click Undo)
CREATE TABLE IF NOT EXISTS qty_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    actor_email TEXT NOT NULL,
    sheet_tab TEXT NOT NULL,
    cell_a1 TEXT NOT NULL,
    sku TEXT NOT NULL DEFAULT '',
    product_name TEXT NOT NULL DEFAULT '',
    day_label TEXT NOT NULL DEFAULT '',
    old_value TEXT NOT NULL DEFAULT '',
    new_value TEXT NOT NULL DEFAULT '',
    instruction_note TEXT NOT NULL DEFAULT '',
    rolled_back INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_qty_audit_batch ON qty_audit_log(batch_id);

CREATE TABLE IF NOT EXISTS special_production_plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    overrides_json TEXT NOT NULL DEFAULT '{}',
    day_templates_json TEXT NOT NULL DEFAULT '{}',
    note TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_special_plans_dates ON special_production_plans(start_date DESC, id DESC);

-- Phase 3: Omnichannel AI Unified Inbox, Knowledge Base & Shopify Product Catalog
CREATE TABLE IF NOT EXISTS kb_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL DEFAULT 'general',
    title TEXT NOT NULL,
    shortcut TEXT NOT NULL DEFAULT '',
    content_zh TEXT NOT NULL DEFAULT '',
    content_en TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    enabled INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kb_source ON kb_entries(source, enabled);

CREATE TABLE IF NOT EXISTS shopify_products (
    shopify_product_id TEXT PRIMARY KEY,
    handle TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    product_type TEXT NOT NULL DEFAULT '',
    tags TEXT NOT NULL DEFAULT '',
    body_text TEXT NOT NULL DEFAULT '',
    variants_json TEXT NOT NULL DEFAULT '[]',
    price_range TEXT NOT NULL DEFAULT '',
    image_url TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inbox_style_samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel TEXT NOT NULL DEFAULT 'gmail',
    customer_snippet TEXT NOT NULL DEFAULT '',
    staff_reply TEXT NOT NULL,
    staff_name TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT 'zh',
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inbox_threads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel TEXT NOT NULL,
    external_thread_id TEXT NOT NULL,
    mailbox_tag TEXT NOT NULL DEFAULT '',
    subject TEXT NOT NULL DEFAULT '',
    customer_name TEXT NOT NULL DEFAULT '',
    customer_email TEXT NOT NULL DEFAULT '',
    customer_phone TEXT NOT NULL DEFAULT '',
    customer_handle TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open',
    is_payment_proof INTEGER NOT NULL DEFAULT 0,
    matched_order_id TEXT NOT NULL DEFAULT '',
    assigned_to TEXT NOT NULL DEFAULT '',
    unread_count INTEGER NOT NULL DEFAULT 1,
    last_message_preview TEXT NOT NULL DEFAULT '',
    last_message_at TEXT NOT NULL,
    last_inbound_at TEXT NOT NULL DEFAULT '',
    ai_draft TEXT NOT NULL DEFAULT '',
    ai_draft_at TEXT NOT NULL DEFAULT '',
    ai_draft_meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(channel, external_thread_id)
);
CREATE INDEX IF NOT EXISTS idx_inbox_threads_list ON inbox_threads(status, last_message_at DESC);
CREATE INDEX IF NOT EXISTS idx_inbox_threads_channel ON inbox_threads(channel, last_message_at DESC);

CREATE TABLE IF NOT EXISTS inbox_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id INTEGER NOT NULL REFERENCES inbox_threads(id) ON DELETE CASCADE,
    external_message_id TEXT NOT NULL DEFAULT '',
    direction TEXT NOT NULL,
    sender_name TEXT NOT NULL DEFAULT '',
    sender_address TEXT NOT NULL DEFAULT '',
    body_text TEXT NOT NULL DEFAULT '',
    attachments_json TEXT NOT NULL DEFAULT '[]',
    ai_draft_used INTEGER NOT NULL DEFAULT 0,
    sent_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inbox_messages_thread ON inbox_messages(thread_id, id ASC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_inbox_messages_ext ON inbox_messages(thread_id, external_message_id) WHERE external_message_id != '';

CREATE TABLE IF NOT EXISTS inbox_blocked_senders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern TEXT NOT NULL UNIQUE,
    pattern_type TEXT NOT NULL DEFAULT 'email',
    reason TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inbox_contacts (
    phone_digits TEXT PRIMARY KEY,
    phone_tail TEXT NOT NULL DEFAULT '',
    display_name TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'vcard',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_inbox_contacts_tail ON inbox_contacts(phone_tail);

CREATE TABLE IF NOT EXISTS watchdog_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trigger_source TEXT NOT NULL DEFAULT 'manual',
    health_score INTEGER NOT NULL DEFAULT 100,
    summary_zh TEXT NOT NULL DEFAULT '',
    metrics_json TEXT NOT NULL DEFAULT '{}',
    ai_engine TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS watchdog_findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL DEFAULT 0,
    fingerprint TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'warning',
    title TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    order_id TEXT NOT NULL DEFAULT '',
    order_name TEXT NOT NULL DEFAULT '',
    thread_id INTEGER,
    can_auto_heal INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'open',
    dismissed_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_watchdog_findings_status ON watchdog_findings(status, severity, id DESC);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or get_settings().db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA cache_size = -16000;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path | None = None) -> None:
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        # Safe additive migrations for existing local SQLite databases
        existing_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(orders)").fetchall()
        }
        for col_name, ddl in (
            ("manual_overrides_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("shopify_conflict_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("post_prep_change_alert", "INTEGER NOT NULL DEFAULT 0"),
            ("needs_check_reasons", "TEXT NOT NULL DEFAULT ''"),
            ("sheet_synced_at", "TEXT NOT NULL DEFAULT ''"),
            ("order_channel", "TEXT NOT NULL DEFAULT ''"),
            ("created_by_staff", "TEXT NOT NULL DEFAULT ''"),
        ):
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE orders ADD COLUMN {col_name} {ddl}")
        inbox_cols = {
            r["name"] for r in conn.execute("PRAGMA table_info(inbox_threads)").fetchall()
        }
        for col_name, ddl in (
            ("ai_draft", "TEXT NOT NULL DEFAULT ''"),
            ("ai_draft_at", "TEXT NOT NULL DEFAULT ''"),
            ("ai_draft_meta_json", "TEXT NOT NULL DEFAULT '{}'"),
        ):
            if col_name not in inbox_cols:
                conn.execute(f"ALTER TABLE inbox_threads ADD COLUMN {col_name} {ddl}")

        # Refresh needs_check_reasons on active unfulfilled orders so newly added triggers
        # (e.g. Trigger #7 birthday-plate bypass detection) surface immediately after upgrades.
        active_rows = conn.execute(
            """
            SELECT * FROM orders
            WHERE LOWER(fulfillment_status) != 'fulfilled'
              AND (pickup_date = '' OR pickup_date >= date('now', '-7 days'))
            """
        ).fetchall()
        for row in active_rows:
            rd = dict(row)
            items = [
                dict(ir)
                for ir in conn.execute(
                    "SELECT sku, title_en, title_zh, quantity FROM order_items WHERE shopify_order_id = ?",
                    (rd["shopify_order_id"],),
                ).fetchall()
            ]
            new_reasons = compute_needs_check_reasons_db(rd, items)
            if new_reasons != str(rd.get("needs_check_reasons") or ""):
                conn.execute(
                    "UPDATE orders SET needs_check_reasons = ? WHERE shopify_order_id = ?",
                    (new_reasons, rd["shopify_order_id"]),
                )
        conn.commit()
    finally:
        conn.close()


@contextmanager
def get_conn(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_sku_map(conn: sqlite3.Connection) -> dict[str, dict[str, str]]:
    rows = conn.execute("SELECT sku, name_en, name_zh, category FROM skus").fetchall()
    return {
        row["sku"].upper(): {
            "sku": row["sku"],
            "name_en": row["name_en"],
            "name_zh": row["name_zh"],
            "category": row["category"],
        }
        for row in rows
    }


def upsert_sku(conn: sqlite3.Connection, sku: str, name_en: str, name_zh: str, category: str = "") -> None:
    clean_sku = sku.strip().upper()
    if not clean_sku:
        return
    conn.execute(
        """
        INSERT INTO skus (sku, name_en, name_zh, category, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(sku) DO UPDATE SET
            name_en = excluded.name_en,
            name_zh = excluded.name_zh,
            category = CASE WHEN excluded.category != '' THEN excluded.category ELSE skus.category END,
            updated_at = excluded.updated_at
        """,
        (clean_sku, name_en.strip(), name_zh.strip(), category.strip(), utc_now_iso()),
    )


def upsert_order(conn: sqlite3.Connection, order: dict[str, Any], items: list[dict[str, Any]]) -> None:
    now = utc_now_iso()
    order_id = str(order["shopify_order_id"])

    existing = conn.execute(
        """
        SELECT pickup_date, time_slot, fulfillment_method, shop_code, shop_label, raw_shop,
               sku_csv, qty_csv, birthday_plate, customer_note, payment_status, fulfillment_status,
               internal_note, dispatch_shop, kitchen_checked, kitchen_checked_by,
               kitchen_checked_at, gcal_event_id, manual_overrides_json,
               shopify_conflict_json, post_prep_change_alert, sheet_synced_at,
               order_channel, created_by_staff, created_at
        FROM orders WHERE shopify_order_id = ?
        """,
        (order_id,),
    ).fetchone()

    # Preserve CS manual overrides AND detect conflicts when Shopify sends a different value!
    overrides: dict[str, Any] = {}
    if existing and existing["manual_overrides_json"]:
        try:
            overrides = json.loads(existing["manual_overrides_json"]) or {}
        except json.JSONDecodeError:
            overrides = {}

    conflicts: dict[str, Any] = {}
    if existing and existing["shopify_conflict_json"]:
        try:
            conflicts = json.loads(existing["shopify_conflict_json"]) or {}
        except json.JSONDecodeError:
            conflicts = {}

    merged = dict(order)
    is_live_shopify = str(order.get("source") or "").startswith("shopify")
    for field_name in (
        "pickup_date",
        "time_slot",
        "fulfillment_method",
        "shop_code",
        "shop_label",
        "raw_shop",
        "birthday_plate",
        "customer_note",
        "payment_status",
        "fulfillment_status",
    ):
        if field_name in overrides and existing is not None:
            cs_val = str(existing[field_name] or "").strip()
            incoming_val = str(order.get(field_name) or "").strip()
            # Ignore generic Zapiet "Delivery" (1.SPK送貨) when CS already assigned a delivery branch (e.g. 3.WC送貨),
            # and ignore original Shopify checkout values when staff deliberately overrode the cell in Working File.
            is_generic_delivery_shop = (
                field_name in {"shop_label", "shop_code"}
                and str(order.get("fulfillment_method") or "").lower() == "delivery"
                and str(existing["fulfillment_method"] or "").lower() == "delivery"
                and str(order.get("shop_code") or "").upper() == "DELIVERY"
            )
            is_working_file_override = overrides.get(field_name) == "working_file_sheet"
            # Trigger #4: Detect non-empty incoming Shopify diff on a CS-locked field
            if (
                is_live_shopify
                and incoming_val
                and incoming_val != cs_val
                and field_name != "raw_shop"
                and not is_generic_delivery_shop
                and not is_working_file_override
            ):
                conflicts[field_name] = {"cs": cs_val, "shopify": incoming_val}
            merged[field_name] = existing[field_name]

    internal_note = merged.get("internal_note") if merged.get("internal_note") is not None else (existing["internal_note"] if existing else "")
    dispatch_shop = merged.get("dispatch_shop") if merged.get("dispatch_shop") is not None else (existing["dispatch_shop"] if existing else "")
    kitchen_checked = int(merged["kitchen_checked"]) if "kitchen_checked" in merged else (int(existing["kitchen_checked"]) if existing else 0)
    kitchen_checked_by = merged.get("kitchen_checked_by", existing["kitchen_checked_by"] if existing else "")
    kitchen_checked_at = merged.get("kitchen_checked_at", existing["kitchen_checked_at"] if existing else "")
    post_prep_alert = int(existing["post_prep_change_alert"]) if existing else 0

    # Trigger #5: If order was already kitchen-checked and Shopify changed items/qty/pickup_date -> alert & uncheck!
    if existing is not None and int(existing["kitchen_checked"]) == 1 and is_live_shopify:
        items_changed = (
            str(existing["sku_csv"] or "") != str(merged.get("sku_csv") or "")
            or str(existing["qty_csv"] or "") != str(merged.get("qty_csv") or "")
            or str(existing["pickup_date"] or "") != str(merged.get("pickup_date") or "")
        )
        if items_changed:
            kitchen_checked = 0
            kitchen_checked_by = ""
            kitchen_checked_at = ""
            post_prep_alert = 1

    gcal_event_id = merged.get("gcal_event_id") or (existing["gcal_event_id"] if existing else "")
    sheet_synced_at = merged.get("sheet_synced_at") or (existing["sheet_synced_at"] if existing else "")
    order_channel = str(merged.get("order_channel") or "").strip() or (
        str(existing["order_channel"] or "").strip() if existing else ""
    )
    created_by_staff = str(merged.get("created_by_staff") or "").strip() or (
        str(existing["created_by_staff"] or "").strip() if existing else ""
    )
    created_at = merged.get("created_at") or (existing["created_at"] if existing else now)

    merged["dispatch_shop"] = dispatch_shop
    merged["order_channel"] = order_channel
    merged["created_by_staff"] = created_by_staff
    merged["manual_overrides_json"] = json.dumps(overrides, ensure_ascii=False)
    merged["shopify_conflict_json"] = json.dumps(conflicts, ensure_ascii=False)
    merged["post_prep_change_alert"] = post_prep_alert
    reasons = compute_needs_check_reasons_db(merged, items)
    overrides_json = merged["manual_overrides_json"]
    conflicts_json = merged["shopify_conflict_json"]

    conn.execute(
        """
        INSERT INTO orders (
            shopify_order_id, order_name, order_number_int, pickup_date, time_slot,
            fulfillment_method, shop_code, shop_label, raw_shop,
            sku_csv, item_csv, qty_csv, item_count, total_units, display_items,
            birthday_plate, customer_note, internal_note, dispatch_shop,
            payment_status, fulfillment_status,
            kitchen_checked, kitchen_checked_by, kitchen_checked_at,
            is_large_order, has_mooncake, has_mooncake_and_cake,
            customer_name, customer_phone, customer_email, delivery_address,
            zapiet_raw_tag, gcal_event_id, manual_overrides_json, shopify_conflict_json,
            post_prep_change_alert, needs_check_reasons, sheet_synced_at,
            order_channel, created_by_staff,
            source, created_at, updated_at
        ) VALUES (
            ?, ?, ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?,
            ?, ?, ?,
            ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?, ?, ?,
            ?, ?, ?,
            ?, ?,
            ?, ?, ?
        )
        ON CONFLICT(shopify_order_id) DO UPDATE SET
            order_name = excluded.order_name,
            order_number_int = excluded.order_number_int,
            pickup_date = excluded.pickup_date,
            time_slot = excluded.time_slot,
            fulfillment_method = excluded.fulfillment_method,
            shop_code = excluded.shop_code,
            shop_label = excluded.shop_label,
            raw_shop = excluded.raw_shop,
            sku_csv = excluded.sku_csv,
            item_csv = excluded.item_csv,
            qty_csv = excluded.qty_csv,
            item_count = excluded.item_count,
            total_units = excluded.total_units,
            display_items = excluded.display_items,
            birthday_plate = excluded.birthday_plate,
            customer_note = excluded.customer_note,
            internal_note = excluded.internal_note,
            dispatch_shop = excluded.dispatch_shop,
            payment_status = excluded.payment_status,
            fulfillment_status = excluded.fulfillment_status,
            kitchen_checked = excluded.kitchen_checked,
            kitchen_checked_by = excluded.kitchen_checked_by,
            kitchen_checked_at = excluded.kitchen_checked_at,
            is_large_order = excluded.is_large_order,
            has_mooncake = excluded.has_mooncake,
            has_mooncake_and_cake = excluded.has_mooncake_and_cake,
            customer_name = excluded.customer_name,
            customer_phone = excluded.customer_phone,
            customer_email = excluded.customer_email,
            delivery_address = excluded.delivery_address,
            zapiet_raw_tag = excluded.zapiet_raw_tag,
            gcal_event_id = excluded.gcal_event_id,
            manual_overrides_json = excluded.manual_overrides_json,
            shopify_conflict_json = excluded.shopify_conflict_json,
            post_prep_change_alert = excluded.post_prep_change_alert,
            needs_check_reasons = excluded.needs_check_reasons,
            sheet_synced_at = excluded.sheet_synced_at,
            order_channel = excluded.order_channel,
            created_by_staff = excluded.created_by_staff,
            source = excluded.source,
            updated_at = excluded.updated_at
        """,
        (
            order_id,
            merged["order_name"],
            int(merged.get("order_number_int") or 0),
            merged.get("pickup_date") or "",
            merged.get("time_slot") or "",
            merged.get("fulfillment_method") or "pickup",
            merged.get("shop_code") or "UNASSIGNED",
            merged.get("shop_label") or "",
            merged.get("raw_shop") or "",
            merged.get("sku_csv") or "",
            merged.get("item_csv") or "",
            merged.get("qty_csv") or "",
            int(merged.get("item_count") or 0),
            int(merged.get("total_units") or 0),
            merged.get("display_items") or "",
            merged.get("birthday_plate") or "",
            merged.get("customer_note") or "",
            internal_note,
            dispatch_shop,
            merged.get("payment_status") or "PENDING",
            merged.get("fulfillment_status") or "unfulfilled",
            kitchen_checked,
            kitchen_checked_by,
            kitchen_checked_at,
            int(bool(merged.get("is_large_order"))),
            int(bool(merged.get("has_mooncake"))),
            int(bool(merged.get("has_mooncake_and_cake"))),
            merged.get("customer_name") or "",
            merged.get("customer_phone") or "",
            merged.get("customer_email") or "",
            merged.get("delivery_address") or "",
            merged.get("zapiet_raw_tag") or "",
            gcal_event_id,
            overrides_json,
            conflicts_json,
            post_prep_alert,
            reasons,
            sheet_synced_at,
            order_channel,
            created_by_staff,
            merged.get("source") or "shopify",
            created_at,
            now,
        ),
    )

    # Record Shopify / Zapiet field-level change history in audit_log when an existing order changes
    if existing is not None and is_live_shopify:
        sh_before: dict[str, Any] = {}
        sh_after: dict[str, Any] = {}
        for tracked in (
            "pickup_date",
            "time_slot",
            "shop_label",
            "birthday_plate",
            "customer_note",
            "payment_status",
            "fulfillment_status",
            "sku_csv",
            "qty_csv",
        ):
            old_v = str(existing[tracked] or "").strip()
            new_v = str(merged.get(tracked) or "").strip()
            if old_v != new_v:
                sh_before[tracked] = old_v
                sh_after[tracked] = new_v
        if sh_after:
            log_audit(
                conn,
                actor_email="shopify@webhook",
                action="shopify_zapiet_update",
                target_type="order",
                target_id=order_id,
                before=sh_before,
                after=sh_after,
            )

    conn.execute("DELETE FROM order_items WHERE shopify_order_id = ?", (order_id,))
    for it in items:
        conn.execute(
            """
            INSERT INTO order_items (shopify_order_id, sku, title_en, title_zh, quantity)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                order_id,
                str(it.get("sku") or "").strip().upper(),
                str(it.get("title_en") or "").strip(),
                str(it.get("title_zh") or "").strip(),
                int(it.get("quantity") or 0),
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
            merged["order_name"],
            merged.get("shop_label") or "",
            merged.get("sku_csv") or "",
            merged.get("display_items") or "",
            merged.get("birthday_plate") or "",
            merged.get("customer_note") or "",
            internal_note,
            merged.get("customer_name") or "",
            merged.get("customer_phone") or "",
        ),
    )


def compute_needs_check_reasons_db(order: dict[str, Any], items: list[dict[str, Any]]) -> str:
    """Detect all 6 CS verification triggers:
    1. Missing pickup_date
    2. Unrecognized shop
    3. Birthday plate SKU (P013) present with blank text
    4. Shopify conflict on a CS-locked field
    5. Shopify changed order items/date AFTER kitchen already checked it
    6. Unfulfilled paid delivery order without CS-confirmed dispatch branch
    """
    if int(order.get("item_count") or len(items)) <= 0:
        return ""
    reasons: list[str] = []

    if not str(order.get("pickup_date") or "").strip():
        reasons.append("缺少取貨日期")
    if str(order.get("shop_code") or "").upper() in {"", "UNASSIGNED"}:
        reasons.append("未識別分店")

    has_plate_item = any(
        str(it.get("sku") or "").upper() == "P013"
        or "greeting plate" in str(it.get("title_en") or "").lower()
        or "生日牌" in str(it.get("title_zh") or "")
        or "生日牌" in str(it.get("title_en") or "")
        for it in items
    )
    has_plate_text = bool(str(order.get("birthday_plate") or "").strip())
    if has_plate_item and not has_plate_text:
        reasons.append("已訂生日牌但漏填字句")
    elif has_plate_text and not has_plate_item:
        reasons.append("寫了生日牌字但未加購牌 (+$20)")

    # Trigger #4: Shopify conflict on locked field
    try:
        conflicts = json.loads(order.get("shopify_conflict_json") or "{}") or {}
    except (TypeError, json.JSONDecodeError):
        conflicts = {}
    if conflicts:
        reasons.append("Shopify 有新修改（與 CS 鎖定不同）")

    # Trigger #5: Post-prep item/date change
    if int(order.get("post_prep_change_alert") or 0) == 1:
        reasons.append("Shopify 已修改項目（請重新確認備貨）")

    # Trigger #6: Unassigned active delivery order awaiting Lalamove branch selection
    try:
        overrides = json.loads(order.get("manual_overrides_json") or "{}") or {}
    except (TypeError, json.JSONDecodeError):
        overrides = {}
    is_active_delivery = (
        str(order.get("fulfillment_method") or "").lower() == "delivery"
        and str(order.get("payment_status") or "").upper() == "PAID"
        and str(order.get("fulfillment_status") or "").lower() != "fulfilled"
    )
    if is_active_delivery and not str(order.get("dispatch_shop") or "").strip() and "shop_label" not in overrides:
        reasons.append("送貨單未分配出車分店")

    return " · ".join(reasons)


def log_audit(
    conn: sqlite3.Connection,
    *,
    actor_email: str,
    action: str,
    target_type: str,
    target_id: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO audit_log (actor_email, action, target_type, target_id, before_json, after_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            actor_email,
            action,
            target_type,
            target_id,
            json.dumps(before or {}, ensure_ascii=False),
            json.dumps(after or {}, ensure_ascii=False),
            utc_now_iso(),
        ),
    )


def log_sync(conn: sqlite3.Connection, job_name: str, status: str, records: int, detail: str = "") -> None:
    conn.execute(
        """
        INSERT INTO sync_log (job_name, status, records_processed, detail, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (job_name, status, records, detail, utc_now_iso()),
    )
