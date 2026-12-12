"""Module 4: Production Forecast Studio (Pure Python + SQLite, zero pandas).

Maintains 100% mathematical parity with the bakery's legacy prod_cal_v4.py script:
  - Excludes specified single dates or ranges ("YYYY-MM-DD ~ YYYY-MM-DD") and future dates
  - Skips days where SUM(sold) == 0
  - Applies DB-managed combo/pack/suffix rules (曲奇蛋撻(6件)×6, -BC/-S, CB03..CB06)
  - Groups by weekday (Mon=0..Sun=6) mean(total_available) and mean(sold)
  - Recommendation: ceil(avg_sold * (1 + sell_out_buffer)) if avg_avail > 0 and avg_sold >= avg_avail
                    else ceil(avg_sold * (1 + buffer_pct))
  - Exports exact multi-tab .xlsx matching prod_cal_v4.py
"""

from __future__ import annotations

import asyncio
import io
import json
import math
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import openpyxl
from openpyxl.styles import Font

from backend.config import AppSettings
from backend.db import get_conn, log_audit, log_sync, utc_now_iso
from backend.services.google_sync import (
    batch_read_sheet_values,
    get_spreadsheet_metadata,
    google_service_account_ready,
    upload_file_to_drive,
)
from backend.services.m18_service import (
    CATEGORY_LABEL,
    M18_SHOPS,
    SHOP_LABEL,
    discover_month_sheets,
    parse_shipping_tab_rows,
)

WEEKDAY_NAMES = [
    "Mon (星期一)",
    "Tue (星期二)",
    "Wed (星期三)",
    "Thu (星期四)",
    "Fri (星期五)",
    "Sat (星期六)",
    "Sun (星期日)",
]

WEEKDAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

DEFAULT_FORECAST_RULES: list[dict[str, Any]] = [
    {
        "rule_type": "name_merge",
        "source_match": "曲奇蛋撻(6件)",
        "target_skus": ["曲奇蛋撻"],
        "multiplier": 6.0,
        "note": "6件盒裝曲奇蛋撻折算為單件（×6）",
    },
    {
        "rule_type": "suffix_merge",
        "source_match": "-BC",
        "target_skus": [],
        "multiplier": 1.0,
        "note": "所有 -BC 後綴 SKU 自動合併回原味主 SKU",
    },
    {
        "rule_type": "suffix_merge",
        "source_match": "-S",
        "target_skus": [],
        "multiplier": 1.0,
        "note": "所有 -S 後綴 SKU 自動合併回原味主 SKU",
    },
    {
        "rule_type": "combo_split",
        "source_match": "CB03",
        "target_skus": ["H013", "H014"],
        "multiplier": 1.0,
        "note": "套裝 CB03 同時拆入 H013 與 H014",
    },
    {
        "rule_type": "combo_split",
        "source_match": "CB04",
        "target_skus": ["C021", "C032"],
        "multiplier": 1.0,
        "note": "套裝 CB04 同時拆入 C021 與 C032",
    },
    {
        "rule_type": "combo_split",
        "source_match": "CB05",
        "target_skus": ["C021", "C033"],
        "multiplier": 1.0,
        "note": "套裝 CB05 同時拆入 C021 (松露塩) 與 C033 (味噌)",
    },
    {
        "rule_type": "combo_split",
        "source_match": "CB06",
        "target_skus": ["C032", "C033"],
        "multiplier": 1.0,
        "note": "套裝 CB06 同時拆入 C032 (蝦籽) 與 C033 (味噌)",
    },
]


def ensure_default_forecast_rules() -> None:
    """Seed default prod_cal_v4 rules if forecast_rules table is empty."""
    now = utc_now_iso()
    with get_conn() as conn:
        count = conn.execute("SELECT COUNT(*) FROM forecast_rules").fetchone()[0]
        if count > 0:
            return
        for rule in DEFAULT_FORECAST_RULES:
            conn.execute(
                """
                INSERT OR IGNORE INTO forecast_rules (
                    rule_type, source_match, target_skus_json, multiplier, enabled, note, updated_at
                ) VALUES (?, ?, ?, ?, 1, ?, ?)
                """,
                (
                    rule["rule_type"],
                    rule["source_match"],
                    json.dumps(rule["target_skus"], ensure_ascii=False),
                    float(rule["multiplier"]),
                    rule["note"],
                    now,
                ),
            )


def list_forecast_rules() -> list[dict[str, Any]]:
    ensure_default_forecast_rules()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, rule_type, source_match, target_skus_json, multiplier, enabled, note, updated_at "
            "FROM forecast_rules ORDER BY id ASC"
        ).fetchall()
    out = []
    for r in rows:
        try:
            targets = json.loads(r["target_skus_json"] or "[]")
        except json.JSONDecodeError:
            targets = []
        out.append(
            {
                "id": r["id"],
                "rule_type": r["rule_type"],
                "source_match": r["source_match"],
                "target_skus": targets,
                "multiplier": float(r["multiplier"]),
                "enabled": bool(r["enabled"]),
                "note": r["note"],
                "updated_at": r["updated_at"],
            }
        )
    return out


def upsert_forecast_rule(
    *,
    rule_type: str,
    source_match: str,
    target_skus: list[str],
    multiplier: float,
    enabled: bool,
    note: str,
    actor_email: str,
) -> dict[str, Any]:
    clean_type = rule_type.strip().lower()
    if clean_type not in {"name_merge", "suffix_merge", "combo_split"}:
        raise ValueError("規則類型僅支援 name_merge / suffix_merge / combo_split")
    clean_source = source_match.strip()
    if not clean_source:
        raise ValueError("來源比對字詞不能為空")
    if clean_type in {"suffix_merge", "combo_split"}:
        clean_source = clean_source.upper()
    clean_targets = [
        (t.strip().upper() if clean_type == "combo_split" else t.strip())
        for t in target_skus
        if t.strip()
    ]
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO forecast_rules (
                rule_type, source_match, target_skus_json, multiplier, enabled, note, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(rule_type, source_match) DO UPDATE SET
                target_skus_json = excluded.target_skus_json,
                multiplier = excluded.multiplier,
                enabled = excluded.enabled,
                note = excluded.note,
                updated_at = excluded.updated_at
            """,
            (
                clean_type,
                clean_source,
                json.dumps(clean_targets, ensure_ascii=False),
                float(multiplier),
                1 if enabled else 0,
                note.strip(),
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM forecast_rules WHERE rule_type=? AND source_match=?",
            (clean_type, clean_source),
        ).fetchone()
        log_audit(
            conn,
            actor_email=actor_email,
            action="forecast_rule_upsert",
            target_type="forecast_rule",
            target_id=f"{clean_type}:{clean_source}",
            after={"target_skus": clean_targets, "multiplier": multiplier, "enabled": enabled},
        )
    return {
        "id": row["id"],
        "rule_type": row["rule_type"],
        "source_match": row["source_match"],
        "target_skus": json.loads(row["target_skus_json"] or "[]"),
        "multiplier": float(row["multiplier"]),
        "enabled": bool(row["enabled"]),
        "note": row["note"],
        "updated_at": row["updated_at"],
    }


def delete_forecast_rule(rule_id: int, actor_email: str) -> None:
    with get_conn() as conn:
        old = conn.execute("SELECT * FROM forecast_rules WHERE id=?", (rule_id,)).fetchone()
        if not old:
            raise KeyError("找不到該預測規則")
        conn.execute("DELETE FROM forecast_rules WHERE id=?", (rule_id,))
        log_audit(
            conn,
            actor_email=actor_email,
            action="forecast_rule_delete",
            target_type="forecast_rule",
            target_id=str(rule_id),
            before=dict(old),
        )


def parse_excluded_dates(exclude_configs: list[str]) -> set[date]:
    """Parse single dates ('YYYY-MM-DD') and ranges ('YYYY-MM-DD ~ YYYY-MM-DD')."""
    excluded: set[date] = set()
    for raw in exclude_configs:
        item = str(raw or "").strip()
        if not item:
            continue
        try:
            if "~" in item:
                s_str, e_str = item.split("~", 1)
                start_d = date.fromisoformat(s_str.strip())
                end_d = date.fromisoformat(e_str.strip())
                if end_d < start_d:
                    start_d, end_d = end_d, start_d
                cur = start_d
                while cur <= end_d:
                    excluded.add(cur)
                    cur += timedelta(days=1)
            else:
                excluded.add(date.fromisoformat(item))
        except ValueError:
            continue
    return excluded


def _store_day_rows(
    conn,
    shop_code: str,
    category: str,
    sale_date: date,
    parsed_items: list[dict[str, Any]],
) -> None:
    date_str = sale_date.isoformat()
    wd = sale_date.weekday()
    conn.execute(
        "DELETE FROM daily_sales_cache WHERE shop_code=? AND category=? AND sale_date=?",
        (shop_code, category, date_str),
    )
    # Deduplicate same (product_id, product_name) on the same day if present by summing
    agg: dict[tuple[str, str], dict[str, float]] = {}
    for it in parsed_items:
        key = (str(it["product_id"]).strip().upper(), str(it["product_name"]).strip())
        if key not in agg:
            agg[key] = {
                "leftover": 0.0,
                "incoming": 0.0,
                "produced": 0.0,
                "sold": 0.0,
                "total_available": 0.0,
                "damaged": 0.0,
                "locked": 0.0,
                "tasting": 0.0,
                "unit_price": float(it.get("unit_price") or 0.0),
                "sales_amount": 0.0,
            }
        rec = agg[key]
        rec["leftover"] += float(it.get("leftover") or 0.0)
        rec["incoming"] += float(it.get("incoming") or 0.0)
        rec["produced"] += float(it.get("produced") or 0.0)
        rec["sold"] += float(it.get("sold") or 0.0)
        rec["total_available"] += float(it.get("total_available") or 0.0)
        rec["damaged"] += float(it.get("damaged") or 0.0)
        rec["locked"] += float(it.get("locked") or 0.0)
        rec["tasting"] += float(it.get("tasting") or 0.0)
        rec["sales_amount"] += float(it.get("sales_amount") or 0.0)

    for (pid, pname), rec in agg.items():
        conn.execute(
            """
            INSERT INTO daily_sales_cache (
                shop_code, category, sale_date, weekday, product_id, product_name,
                leftover, incoming, produced, sold, total_available,
                damaged, locked, tasting, unit_price, sales_amount
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                shop_code,
                category,
                date_str,
                wd,
                pid,
                pname,
                rec["leftover"],
                rec["incoming"],
                rec["produced"],
                rec["sold"],
                rec["total_available"],
                rec["damaged"],
                rec["locked"],
                rec["tasting"],
                rec["unit_price"],
                rec["sales_amount"],
            ),
        )


def ingest_xlsx_bytes_to_cache(
    shop_code: str,
    category: str,
    year: int,
    month: int,
    xlsx_bytes: bytes,
    source_name: str = "uploaded.xlsx",
) -> dict[str, Any]:
    """Ingest a monthly shipping .xlsx workbook directly into daily_sales_cache (zero pandas)."""
    shop_up = shop_code.strip().upper()
    cat_up = category.strip().upper()
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=True, read_only=True)
    days_cached = 0
    try:
        with get_conn() as conn:
            for sheet_name in wb.sheetnames:
                clean_tab = sheet_name.strip()
                if not clean_tab.isdigit():
                    continue
                day_num = int(clean_tab)
                try:
                    sale_date = date(year, month, day_num)
                except ValueError:
                    continue
                ws = wb[sheet_name]
                rows = [list(r[:16]) for r in ws.iter_rows(max_row=160, values_only=True)]
                parsed = parse_shipping_tab_rows(rows)
                if parsed["items"]:
                    _store_day_rows(conn, shop_up, cat_up, sale_date, parsed["items"])
                    days_cached += 1
            conn.execute(
                """
                INSERT INTO sales_month_sync (
                    shop_code, category, year, month, sheet_id, sheet_name, days_cached, synced_at
                ) VALUES (?, ?, ?, ?, '', ?, ?, ?)
                ON CONFLICT(shop_code, category, year, month) DO UPDATE SET
                    sheet_name = excluded.sheet_name,
                    days_cached = excluded.days_cached,
                    synced_at = excluded.synced_at
                """,
                (shop_up, cat_up, year, month, source_name, days_cached, utc_now_iso()),
            )
    finally:
        wb.close()
    return {
        "shop_code": shop_up,
        "category": cat_up,
        "year": year,
        "month": month,
        "days_cached": days_cached,
    }


async def sync_month_from_drive(
    settings: AppSettings,
    shop_code: str,
    category: str,
    year: int,
    month: int,
    force: bool = False,
) -> dict[str, Any]:
    """Fetch all numeric day tabs from a Google Drive monthly shipping sheet in ONE batchGet call."""
    shop_up = shop_code.strip().upper()
    cat_up = category.strip().upper()

    if not force:
        with get_conn() as conn:
            row = conn.execute(
                "SELECT days_cached, synced_at, sheet_name FROM sales_month_sync "
                "WHERE shop_code=? AND category=? AND year=? AND month=?",
                (shop_up, cat_up, year, month),
            ).fetchone()
        if row and int(row["days_cached"]) > 0:
            return {
                "shop_code": shop_up,
                "category": cat_up,
                "year": year,
                "month": month,
                "days_cached": int(row["days_cached"]),
                "sheet_name": row["sheet_name"],
                "from_cache": True,
            }

    if not google_service_account_ready(settings) or not settings.shipping_root_folder_id:
        return {
            "shop_code": shop_up,
            "category": cat_up,
            "year": year,
            "month": month,
            "days_cached": 0,
            "error": "尚未設定 Google Drive 出貨資料夾權限",
        }

    discovered = await discover_month_sheets(settings, year, month, force_refresh=force)
    info = discovered.get((shop_up, cat_up))
    if not info:
        return {
            "shop_code": shop_up,
            "category": cat_up,
            "year": year,
            "month": month,
            "days_cached": 0,
            "error": f"找不到 {year}年{month}月 {shop_up} {CATEGORY_LABEL.get(cat_up, cat_up)} 出貨表",
        }

    meta = await get_spreadsheet_metadata(settings, info["sheet_id"])
    day_tabs: list[tuple[int, str]] = []
    for t in meta["tabs"]:
        title = t["title"].strip()
        if title.isdigit():
            d_int = int(title)
            try:
                date(year, month, d_int)
                day_tabs.append((d_int, t["title"]))
            except ValueError:
                continue

    if not day_tabs:
        return {
            "shop_code": shop_up,
            "category": cat_up,
            "year": year,
            "month": month,
            "days_cached": 0,
            "sheet_name": info["sheet_name"],
        }

    ranges = [f"'{title}'!A1:L160" for _, title in day_tabs]
    value_ranges = await batch_read_sheet_values(settings, info["sheet_id"], ranges)

    days_cached = 0
    with get_conn() as conn:
        for (day_num, _), vr in zip(day_tabs, value_ranges):
            rows = vr.get("values") or []
            parsed = parse_shipping_tab_rows(rows)
            if parsed["items"]:
                _store_day_rows(conn, shop_up, cat_up, date(year, month, day_num), parsed["items"])
                days_cached += 1
        conn.execute(
            """
            INSERT INTO sales_month_sync (
                shop_code, category, year, month, sheet_id, sheet_name, days_cached, synced_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(shop_code, category, year, month) DO UPDATE SET
                sheet_id = excluded.sheet_id,
                sheet_name = excluded.sheet_name,
                days_cached = excluded.days_cached,
                synced_at = excluded.synced_at
            """,
            (shop_up, cat_up, year, month, info["sheet_id"], info["sheet_name"], days_cached, utc_now_iso()),
        )
        log_sync(
            conn,
            "forecast_month_sync",
            "ok",
            days_cached,
            f"{shop_up} {cat_up} {year}-{month:02d} ({days_cached} days)",
        )

    return {
        "shop_code": shop_up,
        "category": cat_up,
        "year": year,
        "month": month,
        "days_cached": days_cached,
        "sheet_name": info["sheet_name"],
        "from_cache": False,
    }


def apply_daily_rules(
    day_items: list[dict[str, Any]],
    rules: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Apply enabled name_merge, suffix_merge, and combo_split rules identically to prod_cal_v4.py."""
    items = [
        {
            "product_id": str(r["product_id"]).strip().upper(),
            "product_name": str(r["product_name"]).strip(),
            "total_available": float(r["total_available"]),
            "sold": float(r["sold"]),
        }
        for r in day_items
    ]

    enabled_rules = [r for r in rules if r.get("enabled", True)]

    # 1. Name merge rules (e.g., 曲奇蛋撻(6件) × 6 -> 曲奇蛋撻)
    for rule in enabled_rules:
        if rule["rule_type"] != "name_merge":
            continue
        src_name = rule["source_match"]
        targets = rule.get("target_skus") or []
        if not targets:
            continue
        target_name = targets[0]
        mult = float(rule.get("multiplier") or 1.0)
        target_idx = next((i for i, it in enumerate(items) if it["product_name"] == target_name), None)
        if target_idx is None:
            continue
        src_indices = [i for i, it in enumerate(items) if it["product_name"] == src_name]
        if not src_indices:
            continue
        for idx in src_indices:
            items[target_idx]["total_available"] += items[idx]["total_available"] * mult
            items[target_idx]["sold"] += items[idx]["sold"] * mult
        items = [it for i, it in enumerate(items) if i not in set(src_indices)]

    # 2. Suffix merge rules (e.g., -BC, -S -> base SKU)
    suffixes = tuple(r["source_match"] for r in enabled_rules if r["rule_type"] == "suffix_merge")
    if suffixes:
        to_drop: set[int] = set()
        for idx, it in enumerate(items):
            pid = it["product_id"]
            if not pid.endswith(suffixes):
                continue
            base_id = pid
            for suf in suffixes:
                base_id = base_id.replace(suf, "")
            base_idx = next(
                (j for j, cand in enumerate(items) if cand["product_id"] == base_id and j not in to_drop),
                None,
            )
            if base_idx is not None:
                items[base_idx]["total_available"] += it["total_available"]
                items[base_idx]["sold"] += it["sold"]
                to_drop.add(idx)
        if to_drop:
            items = [it for i, it in enumerate(items) if i not in to_drop]

    # 3. Combo split rules (e.g., CB03 -> H013 + H014)
    for rule in enabled_rules:
        if rule["rule_type"] != "combo_split":
            continue
        src_sku = rule["source_match"].upper()
        targets = [t.upper() for t in (rule.get("target_skus") or [])]
        mult = float(rule.get("multiplier") or 1.0)
        src_idx = next((i for i, it in enumerate(items) if it["product_id"] == src_sku), None)
        if src_idx is None:
            continue
        src_avail = items[src_idx]["total_available"] * mult
        src_sold = items[src_idx]["sold"] * mult
        for target_sku in targets:
            t_idx = next((i for i, it in enumerate(items) if it["product_id"] == target_sku), None)
            if t_idx is not None:
                items[t_idx]["total_available"] += src_avail
                items[t_idx]["sold"] += src_sold
        items = [it for i, it in enumerate(items) if it["product_id"] != src_sku]

    return items


def compute_shop_forecast(
    *,
    shop_code: str,
    category: str,
    months: list[tuple[int, int]],
    exclude_dates: list[str],
    buffer_pct: float = 0.10,
    sell_out_buffer: float = 0.15,
    cutoff_date: date | None = None,
    rules: list[dict[str, Any]] | None = None,
    current_targets_by_sku: dict[str, dict[str, float]] | None = None,
) -> dict[str, Any]:
    """Compute exact prod_cal_v4 weekly & weekday forecast for one shop + category from local SQLite cache."""
    shop_up = shop_code.strip().upper()
    cat_up = category.strip().upper()
    active_rules = rules if rules is not None else list_forecast_rules()
    excluded_set = parse_excluded_dates(exclude_dates)
    effective_cutoff = cutoff_date or date.today()

    # Build SQL date filter covering selected (year, month) pairs
    month_prefixes = sorted({f"{y:04d}-{m:02d}" for y, m in months})
    if not month_prefixes:
        return {
            "shop_code": shop_up,
            "shop_label": SHOP_LABEL.get(shop_up, shop_up),
            "category": cat_up,
            "processed_dates": [],
            "days_count": 0,
            "weekly_summary": [],
            "weekdays": {},
        }

    placeholders = " OR ".join("sale_date LIKE ?" for _ in month_prefixes)
    params: list[Any] = [shop_up, cat_up] + [f"{p}-%" for p in month_prefixes]

    with get_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT sale_date, weekday, product_id, product_name, total_available, sold
            FROM daily_sales_cache
            WHERE shop_code = ? AND category = ? AND ({placeholders})
            ORDER BY sale_date ASC, rowid ASC
            """,
            params,
        ).fetchall()

    # Group raw rows by sale_date
    by_date: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_date.setdefault(r["sale_date"], []).append(dict(r))

    # weekday -> list of adjusted day item lists
    weekday_buckets: dict[int, list[list[dict[str, Any]]]] = {i: [] for i in range(7)}
    processed_dates: list[str] = []

    for date_str in sorted(by_date.keys()):
        d_obj = date.fromisoformat(date_str)
        if d_obj in excluded_set or d_obj > effective_cutoff:
            continue
        day_rows = by_date[date_str]
        if sum(float(r["sold"]) for r in day_rows) == 0.0:
            continue
        adjusted = apply_daily_rules(day_rows, active_rules)
        weekday_buckets[d_obj.weekday()].append(adjusted)
        processed_dates.append(date_str)

    # Aggregate per weekday preserving first-seen (product_id, product_name) order
    weekdays_output: dict[str, list[dict[str, Any]]] = {}
    master_order: list[tuple[str, str]] = []
    master_seen: set[tuple[str, str]] = set()
    rec_lookup: dict[tuple[str, str], dict[str, Any]] = {}

    for day_idx in range(7):
        day_lists = weekday_buckets[day_idx]
        if not day_lists:
            continue
        wd_key = WEEKDAY_KEYS[day_idx]
        wd_name = WEEKDAY_NAMES[day_idx]

        # Insertion-ordered accumulator matching pandas groupby(sort=False).mean()
        acc: dict[tuple[str, str], dict[str, Any]] = {}
        for day_items in day_lists:
            for it in day_items:
                k = (it["product_id"], it["product_name"])
                if k not in acc:
                    acc[k] = {"avail_sum": 0.0, "sold_sum": 0.0, "count": 0, "sellout_days": 0}
                acc[k]["avail_sum"] += it["total_available"]
                acc[k]["sold_sum"] += it["sold"]
                acc[k]["count"] += 1
                if it["total_available"] > 0 and it["sold"] >= it["total_available"]:
                    acc[k]["sellout_days"] += 1

        day_table: list[dict[str, Any]] = []
        for (pid, pname), stats in acc.items():
            cnt = stats["count"]
            avg_avail = stats["avail_sum"] / cnt
            avg_sold = stats["sold_sum"] / cnt
            is_sellout = bool(avg_avail > 0 and avg_sold >= avg_avail)
            rec = (
                math.ceil(avg_sold * (1.0 + sell_out_buffer))
                if is_sellout
                else math.ceil(avg_sold * (1.0 + buffer_pct))
            )
            sellout_rate = round((stats["sellout_days"] / cnt) * 100) if cnt > 0 else 0

            entry = {
                "product_id": pid,
                "product_name": pname,
                "avg_available_raw": round(avg_avail, 2),
                "avg_sold_raw": round(avg_sold, 2),
                "avg_available": math.ceil(avg_avail),
                "avg_sold": math.ceil(avg_sold),
                "recommended": rec,
                "is_sell_out": is_sellout,
                "sell_out_rate": sellout_rate,
                "sample_days": cnt,
            }
            day_table.append(entry)

            if (pid, pname) not in master_seen:
                master_seen.add((pid, pname))
                master_order.append((pid, pname))
            rec_lookup.setdefault((pid, pname), {})[wd_key] = entry

        weekdays_output[wd_name] = day_table

    # Build Weekly Summary table (plus optional current 落貨表 comparison)
    weekly_summary: list[dict[str, Any]] = []
    for pid, pname in master_order:
        per_day = rec_lookup.get((pid, pname), {})
        current_row = (current_targets_by_sku or {}).get(pid) or {}
        row_obj: dict[str, Any] = {
            "product_id": pid,
            "product_name": pname,
            "sell_out_days_count": sum(1 for k in WEEKDAY_KEYS if per_day.get(k, {}).get("is_sell_out")),
            "days": {},
            "current": {},
            "deltas": {},
        }
        weekly_total = 0
        current_total = 0
        has_current = False
        for wd_key in WEEKDAY_KEYS:
            val = int(per_day.get(wd_key, {}).get("recommended", 0))
            row_obj["days"][wd_key] = val
            weekly_total += val
            if wd_key in current_row and current_row[wd_key] is not None:
                cur_val = int(round(float(current_row[wd_key])))
                row_obj["current"][wd_key] = cur_val
                row_obj["deltas"][wd_key] = val - cur_val
                current_total += cur_val
                has_current = True
            else:
                row_obj["current"][wd_key] = None
                row_obj["deltas"][wd_key] = None
        row_obj["weekly_total"] = weekly_total
        row_obj["current_weekly_total"] = current_total if has_current else None
        weekly_summary.append(row_obj)

    return {
        "shop_code": shop_up,
        "shop_label": SHOP_LABEL.get(shop_up, shop_up),
        "category": cat_up,
        "category_label": CATEGORY_LABEL.get(cat_up, cat_up),
        "buffer_pct": buffer_pct,
        "sell_out_buffer": sell_out_buffer,
        "exclude_dates": exclude_dates,
        "processed_dates": processed_dates,
        "date_min": min(processed_dates) if processed_dates else "",
        "date_max": max(processed_dates) if processed_dates else "",
        "days_count": len(processed_dates),
        "weekly_summary": weekly_summary,
        "weekdays": weekdays_output,
    }


def build_forecast_workbook_bytes(forecast_result: dict[str, Any]) -> bytes:
    """Generate an openpyxl .xlsx workbook matching prod_cal_v4.py layout verbatim."""
    wb = openpyxl.Workbook()
    ws_sum = wb.active
    ws_sum.title = "Weekly Summary (每週總表)"

    ws_sum["A1"] = "【報表分析結果】"
    ws_sum["A1"].font = Font(bold=True, size=12, color="0000FF")

    if forecast_result.get("days_count", 0) > 0:
        ws_sum["A2"] = f"實際納入計算的日期範圍：{forecast_result['date_min']} 到 {forecast_result['date_max']}"
        ws_sum["A3"] = f"實際成功計算的總天數：共 {forecast_result['days_count']} 天"
    else:
        ws_sum["A2"] = "實際納入計算的日期範圍：無"
        ws_sum["A3"] = "實際成功計算的總天數：0 天"

    exc_list = [e for e in (forecast_result.get("exclude_dates") or []) if str(e).strip()]
    ws_sum["A4"] = f"設定的排除日期：{', '.join(exc_list) if exc_list else '無'}"

    present_weekdays = [
        (WEEKDAY_KEYS[i], WEEKDAY_NAMES[i])
        for i in range(7)
        if WEEKDAY_NAMES[i] in (forecast_result.get("weekdays") or {})
    ]

    # Row 6 headers
    headers = ["產品編號 (ID)", "項目 (Name)"] + [name for _, name in present_weekdays]
    for col_idx, h in enumerate(headers, start=1):
        cell = ws_sum.cell(row=6, column=col_idx, value=h)
        cell.font = Font(bold=True)
        ws_sum.column_dimensions[cell.column_letter].width = 19

    for row_idx, item in enumerate(forecast_result.get("weekly_summary") or [], start=7):
        ws_sum.cell(row=row_idx, column=1, value=item["product_id"])
        ws_sum.cell(row=row_idx, column=2, value=item["product_name"])
        for col_offset, (wd_key, _) in enumerate(present_weekdays, start=3):
            ws_sum.cell(row=row_idx, column=col_offset, value=int(item["days"].get(wd_key, 0)))

    # Individual weekday tabs
    day_headers = [
        "產品編號 (ID)",
        "項目 (Name)",
        "每日總生產值 (剩貨+入貨+生產)",
        "每日銷售均值 (Sold)",
        "建議生產量 (To Bake)",
    ]
    for _, wd_name in present_weekdays:
        ws = wb.create_sheet(title=wd_name)
        for col_idx, h in enumerate(day_headers, start=1):
            cell = ws.cell(row=1, column=col_idx, value=h)
            cell.font = Font(bold=True)
            ws.column_dimensions[cell.column_letter].width = 25
        for r_idx, row_item in enumerate(forecast_result["weekdays"][wd_name], start=2):
            ws.cell(row=r_idx, column=1, value=row_item["product_id"])
            ws.cell(row=r_idx, column=2, value=row_item["product_name"])
            ws.cell(row=r_idx, column=3, value=int(row_item["avg_available"]))
            ws.cell(row=r_idx, column=4, value=int(row_item["avg_sold"]))
            ws.cell(row=r_idx, column=5, value=int(row_item["recommended"]))

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def list_cached_months() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT shop_code, category, year, month, sheet_name, days_cached, synced_at
            FROM sales_month_sync
            ORDER BY year DESC, month DESC, shop_code ASC, category ASC
            """
        ).fetchall()
    return [dict(r) for r in rows]


async def sync_selected_months(
    settings: AppSettings,
    shops: list[str],
    category: str,
    months: list[tuple[int, int]],
    force: bool = False,
) -> list[dict[str, Any]]:
    tasks = [
        sync_month_from_drive(settings, shop, category, y, m, force=force)
        for shop in shops
        for (y, m) in months
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    out: list[dict[str, Any]] = []
    for res in results:
        if isinstance(res, Exception):
            out.append({"error": str(res)})
        else:
            out.append(res)
    return out


async def save_forecast_to_drive(
    settings: AppSettings,
    shop_code: str,
    category: str,
    xlsx_bytes: bytes,
) -> dict[str, Any]:
    if not google_service_account_ready(settings) or not settings.prediction_output_folder_id:
        raise ValueError("尚未設定 Production_Prediction Google Drive 資料夾 ID")
    today_str = datetime.now(ZoneInfo(settings.timezone)).strftime("%Y-%m-%d")
    filename = f"{shop_code.upper()}_Weekly_{category.upper()}_Production_Guide_{today_str}.xlsx"
    return await upload_file_to_drive(
        settings,
        settings.prediction_output_folder_id,
        filename,
        xlsx_bytes,
    )
