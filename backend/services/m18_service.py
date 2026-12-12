"""Module 3: M18 Daily Single-Tab CSV Exporter & Pre-Flight Validator.

Discovers each shop's monthly shipping spreadsheets in Google Drive:
  <shipping_root>/<shop_folder>/<YYYY年_M月>/<sheet containing 麵包|甜品|雜貨>
Validates the target day's numeric tab ("1".."31") without altering the sheet,
and exports verbatim single-day CSV files (or a full 15-file ZIP) ready for M18 import.
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import re
import time
import zipfile
from datetime import date
from typing import Any

import openpyxl

from backend.config import AppSettings
from backend.db import get_conn, get_sku_map, log_audit, utc_now_iso
from backend.services.google_sync import (
    export_sheet_tab,
    export_sheet_tab_csv,
    get_spreadsheet_metadata,
    google_service_account_ready,
    list_drive_children,
    read_sheet_values,
)

FOLDER_MIME = "application/vnd.google-apps.folder"
SHEET_MIME = "application/vnd.google-apps.spreadsheet"

M18_SHOPS: list[dict[str, Any]] = [
    {"code": "TKS", "label": "太古 TKS", "folder_aliases": ("太古", "tks", "taikoo")},
    {"code": "JD", "label": "佐敦 JD", "folder_aliases": ("佐敦", "jd", "jordan")},
    {"code": "TW", "label": "荃灣 TW", "folder_aliases": ("荃灣", "tw", "tsuen")},
    {"code": "HKU", "label": "西環 HKU", "folder_aliases": ("西環", "hku", "sai wan", "west")},
    {"code": "WC", "label": "灣仔 WC", "folder_aliases": ("灣仔", "wc", "wan chai")},
]

M18_CATEGORIES: list[dict[str, Any]] = [
    {"code": "BREAD", "label": "麵包", "keywords": ("麵包", "bread")},
    {"code": "PASTRY", "label": "甜品", "keywords": ("甜品", "西餅", "pastry", "cake")},
    {"code": "GROCERY", "label": "雜貨", "keywords": ("雜貨", "grocery", "retail")},
]

CATEGORY_LABEL = {c["code"]: c["label"] for c in M18_CATEGORIES}
SHOP_LABEL = {s["code"]: s["label"] for s in M18_SHOPS}

# In-memory Drive discovery cache: (folder_id, year, month) -> (timestamp, mapping)
_DISCOVERY_CACHE: dict[tuple[str, int, int], tuple[float, dict[tuple[str, str], dict[str, Any]]]] = {}
_DISCOVERY_TTL_SEC = 600.0


def clear_discovery_cache() -> None:
    _DISCOVERY_CACHE.clear()


def _to_float(val: Any) -> float:
    if val is None or val == "":
        return 0.0
    if isinstance(val, (int, float)):
        return float(val)
    text = str(val).strip().replace(",", "").replace("$", "").replace("HK$", "")
    if not text:
        return 0.0
    try:
        return float(text)
    except ValueError:
        return 0.0


def match_shop_code_from_folder(folder_name: str) -> str | None:
    low = folder_name.strip().lower()
    for shop in M18_SHOPS:
        for alias in shop["folder_aliases"]:
            if alias in low:
                return str(shop["code"])
    return None


def match_month_folder(folder_name: str, year: int, month: int) -> bool:
    """Match flexible month folder names like '2026年_11月', '2026_4月', '2026年04月', '2026-11'."""
    name = folder_name.strip()
    m = re.search(r"(20\d{2})\D+0?(\d{1,2})(?!\d)", name)
    if not m:
        return False
    return int(m.group(1)) == year and int(m.group(2)) == month


def match_category_from_sheet_name(sheet_name: str) -> str | None:
    low = sheet_name.strip().lower()
    for cat in M18_CATEGORIES:
        for kw in cat["keywords"]:
            if kw in low:
                return str(cat["code"])
    return None


def parse_shipping_tab_rows(
    rows: list[list[Any]],
    sku_map: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Parse a single day's shipping sheet tab (Row 3 header, Row 4+ data) and run pre-flight validation.

    Columns expected (0-indexed):
      0: 產品編號, 1: 項目, 2: 昨天剩貨, 3: 入貨, 4: 生產, 5: 銷售,
      6: 壞貨, 7: 鎖貨, 8: 試食, 9: 單價, 10: 銷售金額
    """
    warnings: list[dict[str, Any]] = []
    parsed_items: list[dict[str, Any]] = []

    if not rows or len(rows) < 4:
        warnings.append({"severity": "warning", "code": "empty_tab", "message": "分頁沒有銷售資料列"})
        return {
            "row_count": 0,
            "total_sold": 0.0,
            "total_sales_amount": 0.0,
            "warnings": warnings,
            "items": [],
        }

    # Locate header row (normally index 2 = row 3, but scan rows 0..5 defensively)
    header_idx = 2
    for idx in range(min(6, len(rows))):
        joined = " ".join(str(c or "") for c in rows[idx])
        if "產品編號" in joined or ("項目" in joined and "銷售" in joined):
            header_idx = idx
            break

    # Map optional columns dynamically by header name (BREAD/PASTRY include an extra '預訂' col before '鎖貨')
    hdr_cells = [str(c or "").strip() for c in rows[header_idx]]

    # Pre-flight M18 header check (e.g. catches accidental typos like '產品編號4' in A3)
    first_hdr = hdr_cells[0] if hdr_cells else ""
    if first_hdr and first_hdr != "產品編號":
        warnings.append(
            {
                "severity": "warning",
                "code": "header_typo",
                "message": f"標題列 A{header_idx + 1} 異常：「{first_hdr}」（匯出時將自動修正為「產品編號」）",
            }
        )

    def _find_col(keywords: tuple[str, ...], fallback: int) -> int:
        for i, h in enumerate(hdr_cells):
            if any(k in h for k in keywords):
                return i
        return fallback

    idx_damaged = _find_col(("壞貨",), 6)
    idx_locked = _find_col(("鎖貨",), 7)
    idx_tasting = _find_col(("試食",), 8)
    idx_unit_price = _find_col(("單價",), 9)
    idx_sales_amt = _find_col(("銷售金額",), 10)

    data_rows = rows[header_idx + 1 :]
    unknown_skus: list[str] = []
    negative_rows: list[str] = []
    price_mismatch_rows: list[str] = []
    total_sold = 0.0
    total_sales_amount = 0.0

    for offset, row in enumerate(data_rows, start=header_idx + 2):
        if not row:
            continue
        raw_id = str(row[0]).strip() if len(row) > 0 and row[0] is not None else ""
        raw_name = str(row[1]).strip() if len(row) > 1 and row[1] is not None else ""
        if not raw_id:
            continue
        clean_id = raw_id.upper()
        if clean_id in {"產品編號", "ID", "TOTAL", "合計", "總計", "SUBTOTAL"} or raw_name in {"合計", "總計"}:
            continue

        def col(i: int) -> float:
            return _to_float(row[i]) if len(row) > i else 0.0

        leftover = col(2)
        incoming = col(3)
        produced = col(4)
        sold = col(5)
        damaged = col(idx_damaged)
        locked = col(idx_locked)
        tasting = col(idx_tasting)
        unit_price = col(idx_unit_price)
        sales_amount = col(idx_sales_amt)
        total_avail = leftover + incoming + produced

        total_sold += sold
        total_sales_amount += sales_amount if sales_amount != 0 else (sold * unit_price)

        if any(v < 0 for v in (leftover, incoming, produced, sold, damaged, tasting)):
            negative_rows.append(f"第{offset}行 {clean_id}")
        elif total_avail > 0 and (sold + damaged + tasting) > (total_avail + 0.01):
            negative_rows.append(f"第{offset}行 {clean_id} (銷+壞+試={sold + damaged + tasting:g} > 總貨量={total_avail:g})")

        if sku_map and clean_id not in sku_map and (sold > 0 or total_avail > 0):
            unknown_skus.append(f"{clean_id} ({raw_name})" if raw_name else clean_id)

        if sold > 0 and unit_price > 0 and sales_amount > 0:
            expected_amt = sold * unit_price
            if abs(sales_amount - expected_amt) > 50.0:
                price_mismatch_rows.append(
                    f"{clean_id}: 金額 ${sales_amount:,.0f} vs 單價×銷售 ${expected_amt:,.0f}"
                )

        parsed_items.append(
            {
                "row_num": offset,
                "product_id": clean_id,
                "product_name": raw_name,
                "leftover": leftover,
                "incoming": incoming,
                "produced": produced,
                "sold": sold,
                "total_available": total_avail,
                "damaged": damaged,
                "locked": locked,
                "tasting": tasting,
                "unit_price": unit_price,
                "sales_amount": sales_amount,
            }
        )

    if total_sold <= 0:
        warnings.append(
            {
                "severity": "warning",
                "code": "zero_sales",
                "message": "全日總銷售量為 0（分店可能尚未填寫本日出貨表）",
            }
        )
    if negative_rows:
        sample = "、".join(negative_rows[:4])
        extra = f" 等 {len(negative_rows)} 項" if len(negative_rows) > 4 else ""
        warnings.append(
            {
                "severity": "warning",
                "code": "stock_anomaly",
                "message": f"庫存/負數異常：{sample}{extra}",
            }
        )
    if unknown_skus:
        sample = "、".join(unknown_skus[:4])
        extra = f" 等 {len(unknown_skus)} 個" if len(unknown_skus) > 4 else ""
        warnings.append(
            {
                "severity": "info",
                "code": "unknown_sku",
                "message": f"未在 SKU 字典內：{sample}{extra}",
            }
        )
    if price_mismatch_rows:
        sample = "；".join(price_mismatch_rows[:3])
        warnings.append(
            {
                "severity": "warning",
                "code": "amount_mismatch",
                "message": f"銷售金額與單價差異：{sample}",
            }
        )

    return {
        "row_count": len(parsed_items),
        "total_sold": round(total_sold, 2),
        "total_sales_amount": round(total_sales_amount, 2),
        "warnings": warnings,
        "items": parsed_items,
    }


async def discover_month_sheets(
    settings: AppSettings,
    year: int,
    month: int,
    force_refresh: bool = False,
) -> dict[tuple[str, str], dict[str, Any]]:
    """Discover the 5×3 monthly shipping spreadsheets in Google Drive for (year, month)."""
    root_id = settings.shipping_root_folder_id
    if not google_service_account_ready(settings) or not root_id:
        return {}

    cache_key = (root_id, year, month)
    now = time.time()
    if not force_refresh and cache_key in _DISCOVERY_CACHE:
        ts, cached = _DISCOVERY_CACHE[cache_key]
        if now - ts < _DISCOVERY_TTL_SEC:
            return cached

    shop_folders = await list_drive_children(settings, root_id, mime_type=FOLDER_MIME)
    matched_shops: list[tuple[str, dict[str, Any]]] = []
    for fld in shop_folders:
        code = match_shop_code_from_folder(str(fld.get("name") or ""))
        if code:
            matched_shops.append((code, fld))

    async def _scan_shop(shop_code: str, folder: dict[str, Any]) -> list[tuple[tuple[str, str], dict[str, Any]]]:
        month_folders = await list_drive_children(settings, folder["id"], mime_type=FOLDER_MIME)
        target_month_folder = None
        for mf in month_folders:
            if match_month_folder(str(mf.get("name") or ""), year, month):
                target_month_folder = mf
                break
        if not target_month_folder:
            return []
        files = await list_drive_children(settings, target_month_folder["id"], mime_type=SHEET_MIME)
        found: list[tuple[tuple[str, str], dict[str, Any]]] = []
        for f in files:
            cat = match_category_from_sheet_name(str(f.get("name") or ""))
            if not cat:
                continue
            found.append(
                (
                    (shop_code, cat),
                    {
                        "shop_code": shop_code,
                        "category": cat,
                        "sheet_id": f["id"],
                        "sheet_name": f.get("name") or "",
                        "modified_time": f.get("modifiedTime") or "",
                        "web_view_link": f.get("webViewLink") or f"https://docs.google.com/spreadsheets/d/{f['id']}/edit",
                    },
                )
            )
        return found

    results = await asyncio.gather(
        *[_scan_shop(code, fld) for code, fld in matched_shops],
        return_exceptions=True,
    )
    mapping: dict[tuple[str, str], dict[str, Any]] = {}
    for res in results:
        if isinstance(res, Exception):
            continue
        for key, info in res:
            mapping[key] = info

    _DISCOVERY_CACHE[cache_key] = (now, mapping)
    return mapping


async def build_m18_matrix(
    settings: AppSettings,
    target_date_str: str,
    refresh: bool = False,
) -> dict[str, Any]:
    """Scan the 5×3 shipping sheets for target_date, validate each day tab, and merge persisted checklist status."""
    dt = date.fromisoformat(target_date_str)
    day_tab = str(dt.day)

    with get_conn() as conn:
        sku_map = get_sku_map(conn)
        existing_rows = conn.execute(
            "SELECT * FROM m18_export_log WHERE target_date = ?",
            (target_date_str,),
        ).fetchall()
    status_by_key: dict[tuple[str, str], dict[str, Any]] = {
        (r["shop_code"], r["category"]): dict(r) for r in existing_rows
    }

    drive_ready = bool(google_service_account_ready(settings) and settings.shipping_root_folder_id)
    drive_error = ""
    discovered: dict[tuple[str, str], dict[str, Any]] = {}
    if drive_ready:
        try:
            discovered = await discover_month_sheets(settings, dt.year, dt.month, force_refresh=refresh)
        except Exception as exc:
            drive_error = f"無法讀取 Google Drive 出貨資料夾：{exc}"

    async def _inspect_cell(shop_code: str, category: str) -> dict[str, Any]:
        prev = status_by_key.get((shop_code, category)) or {}
        sheet_info = discovered.get((shop_code, category))
        base: dict[str, Any] = {
            "shop_code": shop_code,
            "shop_label": SHOP_LABEL[shop_code],
            "category": category,
            "category_label": CATEGORY_LABEL[category],
            "target_date": target_date_str,
            "tab_name": day_tab,
            "status": prev.get("status") or "pending",
            "updated_by": prev.get("updated_by") or "",
            "updated_at": prev.get("updated_at") or "",
            "sheet_id": sheet_info["sheet_id"] if sheet_info else (prev.get("sheet_id") or ""),
            "sheet_name": sheet_info["sheet_name"] if sheet_info else "",
            "sheet_gid": prev.get("sheet_gid") or "",
            "web_view_link": sheet_info["web_view_link"] if sheet_info else "",
            "available": False,
            "row_count": int(prev.get("row_count") or 0),
            "total_sold": 0.0,
            "total_sales": float(prev.get("total_sales") or 0.0),
            "warnings": [],
            "health": "missing",
        }

        if not drive_ready:
            base["warnings"] = [
                {
                    "severity": "info",
                    "code": "drive_not_configured",
                    "message": "尚未設定或分享「出貨 Google Sheet」資料夾給 Service Account",
                }
            ]
            return base

        if not sheet_info:
            base["warnings"] = [
                {
                    "severity": "error",
                    "code": "sheet_not_found",
                    "message": f"找不到 {dt.year}年{dt.month}月「{SHOP_LABEL[shop_code]} {CATEGORY_LABEL[category]}」試算表",
                }
            ]
            return base

        try:
            meta = await get_spreadsheet_metadata(settings, sheet_info["sheet_id"])
            matched_tab = None
            for t in meta["tabs"]:
                if t["title"].strip() == day_tab:
                    matched_tab = t
                    break
            if not matched_tab:
                base["warnings"] = [
                    {
                        "severity": "error",
                        "code": "tab_not_found",
                        "message": f"試算表缺少「{day_tab}」號分頁",
                    }
                ]
                return base

            base["sheet_gid"] = matched_tab["sheet_id"]
            base["available"] = True
            values = await read_sheet_values(settings, sheet_info["sheet_id"], f"'{day_tab}'!A1:P160")
            parsed = parse_shipping_tab_rows(values, sku_map=sku_map)
            base["row_count"] = parsed["row_count"]
            base["total_sold"] = parsed["total_sold"]
            base["total_sales"] = parsed["total_sales_amount"]
            base["warnings"] = parsed["warnings"]

            has_error = any(w["severity"] == "error" for w in parsed["warnings"])
            has_warn = any(w["severity"] == "warning" for w in parsed["warnings"])
            base["health"] = "error" if has_error else ("warning" if has_warn else "ok")
            return base
        except Exception as exc:
            base["warnings"] = [
                {"severity": "error", "code": "read_failed", "message": f"讀取失敗：{exc}"}
            ]
            base["health"] = "error"
            return base

    tasks = [
        _inspect_cell(shop["code"], cat["code"])
        for shop in M18_SHOPS
        for cat in M18_CATEGORIES
    ]
    cells = await asyncio.gather(*tasks)

    # Persist scan metadata into m18_export_log (without reverting already-uploaded status)
    now = utc_now_iso()
    with get_conn() as conn:
        for cell in cells:
            if not cell["sheet_id"]:
                continue
            conn.execute(
                """
                INSERT INTO m18_export_log (
                    target_date, shop_code, category, sheet_id, sheet_gid, tab_name,
                    status, warnings_json, total_sales, row_count, updated_by, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(target_date, shop_code, category) DO UPDATE SET
                    sheet_id = excluded.sheet_id,
                    sheet_gid = CASE WHEN excluded.sheet_gid != '' THEN excluded.sheet_gid ELSE m18_export_log.sheet_gid END,
                    tab_name = excluded.tab_name,
                    warnings_json = excluded.warnings_json,
                    total_sales = excluded.total_sales,
                    row_count = excluded.row_count
                """,
                (
                    target_date_str,
                    cell["shop_code"],
                    cell["category"],
                    cell["sheet_id"],
                    cell["sheet_gid"],
                    cell["tab_name"],
                    cell["status"],
                    json.dumps(cell["warnings"], ensure_ascii=False),
                    cell["total_sales"],
                    cell["row_count"],
                    cell["updated_by"],
                    cell["updated_at"] or now,
                ),
            )

    summary = {
        "total": len(cells),
        "available": sum(1 for c in cells if c["available"]),
        "healthy": sum(1 for c in cells if c["health"] == "ok"),
        "warnings": sum(1 for c in cells if c["health"] == "warning"),
        "errors": sum(1 for c in cells if c["health"] in {"error", "missing"}),
        "downloaded": sum(1 for c in cells if c["status"] == "downloaded"),
        "uploaded": sum(1 for c in cells if c["status"] == "uploaded"),
        "total_sales": round(sum(float(c["total_sales"] or 0) for c in cells), 2),
    }

    return {
        "target_date": target_date_str,
        "day_tab": day_tab,
        "drive_ready": drive_ready,
        "drive_error": drive_error,
        "m18_portal_url": settings.m18_portal_url,
        "shops": [{"code": s["code"], "label": s["label"]} for s in M18_SHOPS],
        "categories": [{"code": c["code"], "label": c["label"]} for c in M18_CATEGORIES],
        "summary": summary,
        "cells": cells,
    }


async def _resolve_sheet_and_gid(
    settings: AppSettings,
    target_date_str: str,
    shop_code: str,
    category: str,
) -> tuple[str, str]:
    """Lookup (sheet_id, gid) from DB cache or live Drive discovery."""
    dt = date.fromisoformat(target_date_str)
    day_tab = str(dt.day)

    with get_conn() as conn:
        row = conn.execute(
            "SELECT sheet_id, sheet_gid FROM m18_export_log WHERE target_date=? AND shop_code=? AND category=?",
            (target_date_str, shop_code, category),
        ).fetchone()
    if row and row["sheet_id"] and row["sheet_gid"]:
        return str(row["sheet_id"]), str(row["sheet_gid"])

    discovered = await discover_month_sheets(settings, dt.year, dt.month)
    info = discovered.get((shop_code, category))
    if not info:
        raise FileNotFoundError(f"找不到 {target_date_str} {shop_code} {CATEGORY_LABEL.get(category, category)} 出貨表")

    meta = await get_spreadsheet_metadata(settings, info["sheet_id"])
    for tab in meta["tabs"]:
        if tab["title"].strip() == day_tab:
            return str(info["sheet_id"]), str(tab["sheet_id"])
    raise FileNotFoundError(f"試算表缺少「{day_tab}」號分頁")


def set_m18_status(
    target_date_str: str,
    shop_code: str,
    category: str,
    status: str,
    actor_email: str,
    only_if_pending: bool = False,
) -> dict[str, Any]:
    now = utc_now_iso()
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT status FROM m18_export_log WHERE target_date=? AND shop_code=? AND category=?",
            (target_date_str, shop_code, category),
        ).fetchone()
        old_status = existing["status"] if existing else "pending"
        if only_if_pending and old_status == "uploaded":
            return {"status": old_status}

        conn.execute(
            """
            INSERT INTO m18_export_log (
                target_date, shop_code, category, status, updated_by, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(target_date, shop_code, category) DO UPDATE SET
                status = excluded.status,
                updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
            """,
            (target_date_str, shop_code, category, status, actor_email, now),
        )
        if not only_if_pending:
            log_audit(
                conn,
                actor_email=actor_email,
                action="m18_status_update",
                target_type="m18_export",
                target_id=f"{target_date_str}:{shop_code}:{category}",
                before={"status": old_status},
                after={"status": status},
            )
    return {
        "target_date": target_date_str,
        "shop_code": shop_code,
        "category": category,
        "status": status,
        "updated_by": actor_email,
        "updated_at": now,
    }


def sanitize_m18_export_bytes(content: bytes, fmt: str) -> bytes:
    """Fix stray typos in the A3 '產品編號' header (e.g. '產品編號4') on export without altering valid files."""
    if fmt == "csv":
        has_bom = content.startswith(b"\xef\xbb\xbf")
        text = content.decode("utf-8-sig", errors="replace")
        # Only touch if a header cell has '產品編號' followed by accidental chars (e.g. 產品編號4)
        fixed = re.sub(r"(?m)^(產品編號)[^\r\n,]+(,)", r"\1\2", text, count=1)
        if fixed == text:
            return content
        return (b"\xef\xbb\xbf" if has_bom else b"") + fixed.encode("utf-8")

    # For XLSX: only re-save via openpyxl if cell A3 actually contains a stray typo like '產品編號4'
    wb = openpyxl.load_workbook(io.BytesIO(content))
    try:
        ws = wb.active
        dirty = False
        for r in range(1, 6):
            val = ws.cell(r, 1).value
            if isinstance(val, str):
                stripped = val.strip()
                if stripped.startswith("產品編號") and stripped != "產品編號":
                    ws.cell(r, 1).value = "產品編號"
                    dirty = True
                    break
        if not dirty:
            return content
        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()
    finally:
        wb.close()


async def export_single_m18_file(
    settings: AppSettings,
    target_date_str: str,
    shop_code: str,
    category: str,
    actor_email: str,
    fmt: str = "csv",
) -> tuple[str, bytes, str]:
    clean_fmt = "xlsx" if fmt.strip().lower() == "xlsx" else "csv"
    sheet_id, gid = await _resolve_sheet_and_gid(settings, target_date_str, shop_code, category)
    content = await export_sheet_tab(settings, sheet_id, gid, fmt=clean_fmt)
    content = sanitize_m18_export_bytes(content, clean_fmt)
    set_m18_status(target_date_str, shop_code, category, "downloaded", actor_email, only_if_pending=True)
    cat_zh = CATEGORY_LABEL.get(category, category)
    filename = f"{target_date_str}_{shop_code}_{cat_zh}.{clean_fmt}"
    media_type = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if clean_fmt == "xlsx"
        else "text/csv; charset=utf-8"
    )
    return filename, content, media_type


async def export_single_m18_csv(
    settings: AppSettings,
    target_date_str: str,
    shop_code: str,
    category: str,
    actor_email: str,
) -> tuple[str, bytes]:
    filename, content, _ = await export_single_m18_file(
        settings, target_date_str, shop_code, category, actor_email, fmt="csv"
    )
    return filename, content


async def export_batch_m18_zip(
    settings: AppSettings,
    target_date_str: str,
    actor_email: str,
    shops: list[str] | None = None,
    categories: list[str] | None = None,
    fmt: str = "csv",
) -> tuple[str, bytes, int]:
    clean_fmt = "xlsx" if fmt.strip().lower() == "xlsx" else "csv"
    target_shops = [s.upper() for s in shops] if shops else [s["code"] for s in M18_SHOPS]
    target_cats = [c.upper() for c in categories] if categories else [c["code"] for c in M18_CATEGORIES]

    pairs = [(s, c) for s in target_shops for c in target_cats]

    async def _fetch(shop_code: str, category: str) -> tuple[str, bytes] | None:
        try:
            fname, data, _ = await export_single_m18_file(
                settings, target_date_str, shop_code, category, actor_email, fmt=clean_fmt
            )
            return fname, data
        except Exception:
            return None

    results = await asyncio.gather(*[_fetch(s, c) for s, c in pairs])
    buf = io.BytesIO()
    count = 0
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for res in results:
            if not res:
                continue
            fname, content = res
            zf.writestr(fname, content)
            count += 1

    zip_name = f"M18_{target_date_str}_{clean_fmt.upper()}_Export.zip"
    return zip_name, buf.getvalue(), count


def get_m18_day_summary_from_db(target_date_str: str) -> dict[str, int]:
    """Fast local SQLite lookup for the Dashboard morning briefing widget."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT status FROM m18_export_log WHERE target_date = ?",
            (target_date_str,),
        ).fetchall()
    return {
        "total": len(M18_SHOPS) * len(M18_CATEGORIES),
        "downloaded": sum(1 for r in rows if r["status"] in {"downloaded", "uploaded"}),
        "uploaded": sum(1 for r in rows if r["status"] == "uploaded"),
    }
