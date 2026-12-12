"""Module 5: 分店熟包落貨表_v3 Live Editor, Dough Impact Engine & Mom AI Instruction Parser.

Guarantees 100% formula safety:
  - Reads live sheets with valueRenderOption=FORMULA so every formula cell is detected & locked.
  - Only allows numeric writes to plain input cells inside WC, HKU, JD, TW, TKS, and 熟包落貨表.
  - Never modifies 麵團數量表, 明太子蒜球, Note, or any Total/SUM column.
  - Computes live 麵團數量表 dough impact before applying.
  - Logs every batch to SQLite qty_audit_log with 1-click Undo.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import openpyxl

from backend.config import AppSettings
from backend.db import get_conn, log_audit, utc_now_iso
from backend.services.google_sync import (
    batch_read_sheet_values,
    batch_update_sheet_values,
    get_spreadsheet_metadata,
    google_service_account_ready,
)

SHOP_TABS = ["WC", "HKU", "JD", "TW", "TKS"]
SHOP_META = {
    "WC": {"code": "WC", "label": "灣仔 WC", "aliases": ("灣仔", "wc", "wanchai", "wan chai")},
    "HKU": {"code": "HKU", "label": "西環 HKU", "aliases": ("西環", "港大", "香港大學", "hku", "sai wan")},
    "JD": {"code": "JD", "label": "佐敦 JD", "aliases": ("佐敦", "jd", "jordan")},
    "TW": {"code": "TW", "label": "荃灣 TW", "aliases": ("荃灣", "tw", "tsuen wan")},
    "TKS": {"code": "TKS", "label": "太古 TKS", "aliases": ("太古", "太古城", "tks", "taikoo")},
}

# Canonical day columns D(4) .. M(13) in each shop tab
DAY_COLUMN_SPECS: list[dict[str, Any]] = [
    {"key": "mon", "col_idx": 4, "col_letter": "D", "default_label": "星期一", "is_rain": False},
    {"key": "tue", "col_idx": 5, "col_letter": "E", "default_label": "星期二", "is_rain": False},
    {"key": "wed", "col_idx": 6, "col_letter": "F", "default_label": "星期三", "is_rain": False},
    {"key": "thu", "col_idx": 7, "col_letter": "G", "default_label": "星期四", "is_rain": False},
    {"key": "fri", "col_idx": 8, "col_letter": "H", "default_label": "星期五", "is_rain": False},
    {"key": "rain_wkday", "col_idx": 9, "col_letter": "I", "default_label": "平日大雨", "is_rain": True},
    {"key": "sat", "col_idx": 10, "col_letter": "J", "default_label": "星期六", "is_rain": False},
    {"key": "rain_sat", "col_idx": 11, "col_letter": "K", "default_label": "週六大雨", "is_rain": True},
    {"key": "sun", "col_idx": 12, "col_letter": "L", "default_label": "星期日/假", "is_rain": False},
    {"key": "rain_sun", "col_idx": 13, "col_letter": "M", "default_label": "週日大雨", "is_rain": True},
]

EDITABLE_TABS = set(SHOP_TABS) | {"熟包落貨表"}
WRITABLE_SHOP_COLS = {spec["col_letter"] for spec in DAY_COLUMN_SPECS}

# Short in-memory cache so UI tab switches & Forecast comparisons are instant
_WORKBOOK_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SEC = 60.0


def invalidate_production_cache() -> None:
    _WORKBOOK_CACHE.clear()


def _col_num_to_letter(n: int) -> str:
    out = ""
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def _is_formula(val: Any) -> bool:
    return isinstance(val, str) and val.strip().startswith("=")


def _parse_num(val: Any) -> float | None:
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    text = str(val).strip()
    if not text or text.startswith("=") or text.lower() == "no input":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_shop_tab_matrix(
    shop_code: str,
    formula_rows: list[list[Any]],
    value_rows: list[list[Any]] | None = None,
) -> dict[str, Any]:
    """Parse one shop tab (WC/HKU/JD/TW/TKS) into structured products, columns, and live dough totals."""
    val_rows = value_rows if value_rows is not None else formula_rows
    header_row = formula_rows[3] if len(formula_rows) > 3 else []

    # Map day columns dynamically (detect disabled/blank rain columns like HKU cols I & K)
    columns: list[dict[str, Any]] = []
    for spec in DAY_COLUMN_SPECS:
        idx0 = spec["col_idx"] - 1
        raw_hdr = str(header_row[idx0]).strip() if len(header_row) > idx0 and header_row[idx0] is not None else ""
        active = bool(raw_hdr) or not spec["is_rain"]
        label = raw_hdr if raw_hdr else spec["default_label"]
        if spec["is_rain"] and raw_hdr == "大雨":
            label = spec["default_label"]
        columns.append(
            {
                "key": spec["key"],
                "col_letter": spec["col_letter"],
                "col_idx": spec["col_idx"],
                "header": raw_hdr,
                "label": label,
                "is_rain": spec["is_rain"],
                "active": active,
            }
        )

    eff_date = ""
    if len(val_rows) > 0 and len(val_rows[0]) > 3 and val_rows[0][3] is not None:
        eff_date = str(val_rows[0][3])

    products: list[dict[str, Any]] = []
    formula_locked_cells: set[str] = set()

    for r_idx in range(4, min(len(formula_rows), 150)):
        row_num = r_idx + 1  # 1-based sheet row
        frow = formula_rows[r_idx]
        vrow = val_rows[r_idx] if r_idx < len(val_rows) else frow

        sku = str(frow[0]).strip().upper() if len(frow) > 0 and frow[0] is not None else ""
        name = str(frow[1]).strip() if len(frow) > 1 and frow[1] is not None else ""
        dough = str(frow[2]).strip() if len(frow) > 2 and frow[2] is not None else ""
        if not sku and not name:
            continue

        values: dict[str, float | None] = {}
        cells: dict[str, dict[str, Any]] = {}
        weekly_sum = 0.0

        for col in columns:
            c0 = col["col_idx"] - 1
            raw_f = frow[c0] if len(frow) > c0 else None
            raw_v = vrow[c0] if len(vrow) > c0 else raw_f
            cell_a1 = f"{col['col_letter']}{row_num}"
            locked = _is_formula(raw_f) or not col["active"]
            if _is_formula(raw_f):
                formula_locked_cells.add(cell_a1)
            num_val = _parse_num(raw_v)
            values[col["key"]] = num_val
            cells[col["key"]] = {
                "a1": cell_a1,
                "value": num_val,
                "raw": "" if raw_v is None else str(raw_v),
                "locked": locked,
            }
            if not col["is_rain"] and num_val is not None:
                weekly_sum += num_val

        products.append(
            {
                "row_num": row_num,
                "sku": sku,
                "name": name,
                "dough_name": dough,
                "values": values,
                "cells": cells,
                "weekly_total": round(weekly_sum, 2),
            }
        )

    dough_totals = compute_dough_totals_for_shop(products, columns)

    return {
        "shop_code": shop_code,
        "shop_label": SHOP_META[shop_code]["label"],
        "effective_date": eff_date,
        "columns": columns,
        "products": products,
        "dough_totals": dough_totals,
        "formula_locked_cells": sorted(formula_locked_cells),
    }


def compute_dough_totals_for_shop(
    products: list[dict[str, Any]],
    columns: list[dict[str, Any]],
    pending_overrides: dict[str, float | None] | None = None,
) -> list[dict[str, Any]]:
    """Mirror each shop's 麵團數量表 SUMIF(Dough Name, day_col) in pure Python."""
    overrides = pending_overrides or {}
    dough_order: list[str] = []
    dough_acc: dict[str, dict[str, float]] = {}

    for prod in products:
        dough = str(prod.get("dough_name") or "").strip()
        if not dough:
            continue
        if dough not in dough_acc:
            dough_order.append(dough)
            dough_acc[dough] = {c["key"]: 0.0 for c in columns}
        for c in columns:
            if not c["active"]:
                continue
            cell = prod["cells"][c["key"]]
            a1 = cell["a1"]
            val = overrides[a1] if a1 in overrides else cell["value"]
            if val is not None:
                dough_acc[dough][c["key"]] += float(val)

    return [
        {
            "dough_name": d,
            "totals": {k: round(v, 2) for k, v in dough_acc[d].items()},
            "weekly_total": round(
                sum(dough_acc[d].get(k, 0.0) for k in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")),
                2,
            ),
        }
        for d in dough_order
    ]


def _parse_baked_dispatch_tab(
    formula_rows: list[list[Any]],
    value_rows: list[list[Any]],
) -> list[dict[str, Any]]:
    """Parse 熟包落貨表 into daily blocks (Wed..Tue), preserving formula locks."""
    blocks: list[dict[str, Any]] = []
    current_block: dict[str, Any] | None = None
    shop_cols: list[tuple[int, str]] = []

    for r_idx in range(len(formula_rows)):
        row_num = r_idx + 1
        frow = formula_rows[r_idx]
        vrow = value_rows[r_idx] if r_idx < len(value_rows) else frow
        c0 = str(vrow[0]).strip() if len(vrow) > 0 and vrow[0] is not None else ""
        c1 = str(vrow[1]).strip() if len(vrow) > 1 and vrow[1] is not None else ""

        if "出貨:" in c1 or "出貨：" in c1:
            current_block = {"title": c1, "start_row": row_num, "shops": [], "items": []}
            blocks.append(current_block)
            shop_cols = []
            continue

        if current_block is not None and not c0 and any(str(x or "").strip() in SHOP_TABS for x in vrow[1:7]):
            shop_cols = [
                (ci, str(vrow[ci]).strip().upper())
                for ci in range(1, min(len(vrow), 8))
                if str(vrow[ci] or "").strip().upper() in SHOP_TABS
            ]
            current_block["shops"] = [sc[1] for sc in shop_cols]
            continue

        if current_block is not None and c0 and shop_cols:
            if c0 in {"項目", "今天日期：", "分店熟包落貨表"}:
                continue
            item_cells: dict[str, Any] = {}
            for ci, sc in shop_cols:
                raw_f = frow[ci] if len(frow) > ci else None
                raw_v = vrow[ci] if len(vrow) > ci else raw_f
                a1 = f"{_col_num_to_letter(ci + 1)}{row_num}"
                item_cells[sc] = {
                    "a1": a1,
                    "value": _parse_num(raw_v),
                    "raw": "" if raw_v is None else str(raw_v),
                    "locked": _is_formula(raw_f),
                }
            current_block["items"].append({"row_num": row_num, "name": c0, "cells": item_cells})

    return blocks


def _parse_mentaiko_tab(value_rows: list[list[Any]]) -> list[dict[str, Any]]:
    """Parse 明太子蒜球 (100% formula-driven read-only dispatch preview)."""
    blocks: list[dict[str, Any]] = []
    current_block: dict[str, Any] | None = None
    shop_cols: list[tuple[int, str]] = []

    for r_idx, vrow in enumerate(value_rows):
        c0 = str(vrow[0]).strip() if len(vrow) > 0 and vrow[0] is not None else ""
        c1 = str(vrow[1]).strip() if len(vrow) > 1 and vrow[1] is not None else ""
        if "出貨:" in c1 or "出貨：" in c1:
            current_block = {"title": c1, "shops": [], "items": []}
            blocks.append(current_block)
            shop_cols = []
            continue
        if current_block is not None and not c0 and any(str(x or "").strip().upper() in SHOP_TABS for x in vrow[1:8]):
            shop_cols = [
                (ci, str(vrow[ci]).strip().upper())
                for ci in range(1, min(len(vrow), 8))
                if str(vrow[ci] or "").strip().upper() in SHOP_TABS
            ]
            current_block["shops"] = [sc[1] for sc in shop_cols]
            continue
        if current_block is not None and c0 and shop_cols and c0 not in {"項目", "開始日期："}:
            vals = {sc: ("" if len(vrow) <= ci or vrow[ci] is None else str(vrow[ci])) for ci, sc in shop_cols}
            current_block["items"].append({"name": c0, "values": vals})
    return blocks


def load_production_workbook_from_xlsx(xlsx_path: Path) -> dict[str, Any]:
    """Load and parse a local .xlsx copy of 分店熟包落貨表_v3 (for testing & offline parity)."""
    wb_f = openpyxl.load_workbook(str(xlsx_path), data_only=False)
    wb_v = openpyxl.load_workbook(str(xlsx_path), data_only=True)
    try:
        shops: dict[str, Any] = {}
        for tab in SHOP_TABS:
            if tab not in wb_f.sheetnames:
                continue
            ws_f = wb_f[tab]
            ws_v = wb_v[tab]
            f_rows = [list(r[:15]) for r in ws_f.iter_rows(max_row=120, values_only=True)]
            v_rows = [list(r[:15]) for r in ws_v.iter_rows(max_row=120, values_only=True)]
            shops[tab] = _parse_shop_tab_matrix(tab, f_rows, v_rows)

        baked_blocks = []
        if "熟包落貨表" in wb_f.sheetnames:
            f_rows = [list(r[:8]) for r in wb_f["熟包落貨表"].iter_rows(max_row=140, values_only=True)]
            v_rows = [list(r[:8]) for r in wb_v["熟包落貨表"].iter_rows(max_row=140, values_only=True)]
            baked_blocks = _parse_baked_dispatch_tab(f_rows, v_rows)

        mentaiko_blocks = []
        if "明太子蒜球" in wb_v.sheetnames:
            v_rows = [list(r[:10]) for r in wb_v["明太子蒜球"].iter_rows(max_row=60, values_only=True)]
            mentaiko_blocks = _parse_mentaiko_tab(v_rows)

        return {
            "source": "local_xlsx",
            "sheet_id": "",
            "shops": shops,
            "shop_order": [s for s in SHOP_TABS if s in shops],
            "baked_dispatch": baked_blocks,
            "mentaiko": mentaiko_blocks,
            "loaded_at": utc_now_iso(),
        }
    finally:
        wb_f.close()
        wb_v.close()


async def load_production_workbook(
    settings: AppSettings,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Fetch live 分店熟包落貨表_v3 in two fast batchGet calls (FORMULA + FORMATTED_VALUE)."""
    sheet_id = settings.production_qty_sheet_id
    if not google_service_account_ready(settings) or not sheet_id:
        raise RuntimeError("尚未設定「分店熟包落貨表_v3」Google Sheet ID 或 Service Account")

    now = time.time()
    if not force_refresh and sheet_id in _WORKBOOK_CACHE:
        ts, cached = _WORKBOOK_CACHE[sheet_id]
        if now - ts < _CACHE_TTL_SEC:
            return cached

    meta = await get_spreadsheet_metadata(settings, sheet_id)
    tab_titles = [t["title"] for t in meta["tabs"]]
    baked_tab = next((t for t in tab_titles if "熟包落貨" in t), None)
    mentaiko_tab = next((t for t in tab_titles if "明太子" in t), None)

    present_shops = [sc for sc in SHOP_TABS if sc in tab_titles]
    ranges = [f"'{tab}'!A1:N120" for tab in present_shops]
    if baked_tab:
        ranges.append(f"'{baked_tab}'!A1:G140")
    if mentaiko_tab:
        ranges.append(f"'{mentaiko_tab}'!A1:H60")

    formula_vr = await batch_read_sheet_values(settings, sheet_id, ranges, value_render_option="FORMULA")
    value_vr = await batch_read_sheet_values(settings, sheet_id, ranges, value_render_option="UNFORMATTED_VALUE")

    shops: dict[str, Any] = {}
    for idx, tab in enumerate(present_shops):
        f_rows = formula_vr[idx].get("values") or [] if idx < len(formula_vr) else []
        v_rows = value_vr[idx].get("values") or [] if idx < len(value_vr) else []
        shops[tab] = _parse_shop_tab_matrix(tab, f_rows, v_rows)

    cursor = len(present_shops)
    baked_blocks = []
    if baked_tab:
        baked_f = formula_vr[cursor].get("values") or [] if cursor < len(formula_vr) else []
        baked_v = value_vr[cursor].get("values") or [] if cursor < len(value_vr) else []
        baked_blocks = _parse_baked_dispatch_tab(baked_f, baked_v)
        cursor += 1

    mentaiko_blocks = []
    if mentaiko_tab:
        ment_v = value_vr[cursor].get("values") or [] if cursor < len(value_vr) else []
        mentaiko_blocks = _parse_mentaiko_tab(ment_v)

    data = {
        "source": "google_sheets",
        "sheet_id": sheet_id,
        "sheet_url": f"https://docs.google.com/spreadsheets/d/{sheet_id}/edit",
        "shops": shops,
        "shop_order": present_shops,
        "baked_dispatch": baked_blocks,
        "mentaiko": mentaiko_blocks,
        "loaded_at": utc_now_iso(),
    }
    _WORKBOOK_CACHE[sheet_id] = (now, data)
    return data


async def get_shop_current_targets_map(settings: AppSettings) -> dict[str, dict[str, dict[str, float]]]:
    """Return {shop_code: {sku: {mon..sun: qty}}} for Module 4 Forecast Studio comparison."""
    wb = await load_production_workbook(settings)
    out: dict[str, dict[str, dict[str, float]]] = {}
    for shop_code, shop_data in wb["shops"].items():
        sku_map: dict[str, dict[str, float]] = {}
        for prod in shop_data["products"]:
            sku = prod["sku"]
            if not sku:
                continue
            sku_map[sku] = {
                k: prod["values"][k]
                for k in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
                if prod["values"].get(k) is not None
            }
        out[shop_code] = sku_map
    return out


def validate_and_preview_edits(
    workbook: dict[str, Any],
    proposed_edits: list[dict[str, Any]],
) -> dict[str, Any]:
    """Validate proposed cell edits against formula locks and compute live 麵團數量表 impact."""
    validated: list[dict[str, Any]] = []
    errors: list[str] = []

    # Build quick lookup for cell metadata & formula locks
    cell_index: dict[tuple[str, str], dict[str, Any]] = {}
    for shop_code, shop_data in workbook["shops"].items():
        col_label_map = {c["key"]: c["label"] for c in shop_data["columns"]}
        for prod in shop_data["products"]:
            for day_key, cell in prod["cells"].items():
                cell_index[(shop_code, cell["a1"].upper())] = {
                    "sheet_tab": shop_code,
                    "cell_a1": cell["a1"].upper(),
                    "sku": prod["sku"],
                    "product_name": prod["name"],
                    "dough_name": prod["dough_name"],
                    "day_key": day_key,
                    "day_label": col_label_map.get(day_key, day_key),
                    "old_value": cell["value"],
                    "locked": cell["locked"],
                }

    for block in workbook.get("baked_dispatch") or []:
        for item in block.get("items") or []:
            for sc, cell in item["cells"].items():
                cell_index[("熟包落貨表", cell["a1"].upper())] = {
                    "sheet_tab": "熟包落貨表",
                    "cell_a1": cell["a1"].upper(),
                    "sku": "",
                    "product_name": f"{item['name']} ({sc})",
                    "dough_name": "",
                    "day_key": block["title"],
                    "day_label": block["title"],
                    "old_value": cell["value"],
                    "locked": cell["locked"],
                }

    # Deduplicate by (sheet_tab, cell_a1) — last edit wins
    deduped: dict[tuple[str, str], dict[str, Any]] = {}
    for ed in proposed_edits:
        tab = str(ed.get("sheet_tab") or "").strip()
        a1 = str(ed.get("cell_a1") or "").strip().upper()
        if tab not in EDITABLE_TABS:
            errors.append(f"安全攔截：分頁「{tab}」為唯讀/公式表，不可寫入")
            continue
        if not re.match(r"^[A-Z]+[0-9]+$", a1):
            errors.append(f"無效儲存格座標：{tab}!{a1}")
            continue
        col_match = re.match(r"^([A-Z]+)", a1)
        col_letter = col_match.group(1) if col_match else ""
        if tab in SHOP_TABS and col_letter not in WRITABLE_SHOP_COLS:
            errors.append(f"安全攔截：{tab}!{a1} 位於非落貨欄位（受公式保護）")
            continue

        meta = cell_index.get((tab, a1))
        if not meta:
            errors.append(f"找不到可編輯儲存格：{tab}!{a1}")
            continue
        if meta["locked"]:
            errors.append(f"安全攔截：{tab}!{a1} ({meta['product_name']}) 包含公式或為停用欄位，已自動保護")
            continue

        raw_new = ed.get("new_value")
        if raw_new is None or str(raw_new).strip() == "":
            new_num: float | None = None
        else:
            parsed_new = _parse_num(raw_new)
            if parsed_new is None or parsed_new < 0:
                errors.append(f"無效數值：{tab}!{a1} = {raw_new}（須為大於等於 0 的數字）")
                continue
            new_num = round(parsed_new, 2)
            if new_num.is_integer():
                new_num = int(new_num)

        old_num = meta["old_value"]
        if old_num is not None and float(old_num).is_integer():
            old_num = int(old_num)
        if old_num == new_num:
            continue

        deduped[(tab, a1)] = {
            **meta,
            "old_value": old_num,
            "new_value": new_num,
            "delta": (
                round((new_num or 0) - (old_num or 0), 2)
                if (new_num is not None or old_num is not None)
                else 0
            ),
            "reason": str(ed.get("reason") or ""),
        }

    validated = list(deduped.values())

    # Compute live 麵團數量表 impact per affected shop
    dough_impacts: list[dict[str, Any]] = []
    affected_shops = sorted({e["sheet_tab"] for e in validated if e["sheet_tab"] in SHOP_TABS})
    for sc in affected_shops:
        shop_data = workbook["shops"][sc]
        col_label_map = {c["key"]: c["label"] for c in shop_data["columns"]}
        overrides = {
            e["cell_a1"]: e["new_value"]
            for e in validated
            if e["sheet_tab"] == sc
        }
        before_list = shop_data["dough_totals"]
        after_list = compute_dough_totals_for_shop(shop_data["products"], shop_data["columns"], overrides)
        before_map = {d["dough_name"]: d["totals"] for d in before_list}
        for after_d in after_list:
            dname = after_d["dough_name"]
            b_totals = before_map.get(dname, {})
            for day_key, after_val in after_d["totals"].items():
                before_val = b_totals.get(day_key, 0.0)
                if abs(after_val - before_val) > 1e-6:
                    dough_impacts.append(
                        {
                            "shop_code": sc,
                            "shop_label": SHOP_META[sc]["label"],
                            "dough_name": dname,
                            "day_key": day_key,
                            "day_label": col_label_map.get(day_key, day_key),
                            "before": int(before_val) if float(before_val).is_integer() else round(before_val, 2),
                            "after": int(after_val) if float(after_val).is_integer() else round(after_val, 2),
                            "delta": round(after_val - before_val, 2),
                        }
                    )

    return {
        "edits": validated,
        "errors": errors,
        "dough_impacts": dough_impacts,
    }


async def apply_production_edits(
    settings: AppSettings,
    proposed_edits: list[dict[str, Any]],
    actor_email: str,
    instruction_note: str = "",
    dry_run_workbook: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Formula-safely write edits to Google Sheets via values.batchUpdate & log batch for 1-click Undo."""
    workbook = dry_run_workbook if dry_run_workbook is not None else await load_production_workbook(settings, force_refresh=True)
    preview = validate_and_preview_edits(workbook, proposed_edits)
    if preview["errors"]:
        raise ValueError("；".join(preview["errors"]))
    edits = preview["edits"]
    if not edits:
        return {"batch_id": "", "updated_cells": 0, "edits": [], "dough_impacts": []}

    sheet_updates = [
        {
            "range": f"'{ed['sheet_tab']}'!{ed['cell_a1']}",
            "values": [["" if ed["new_value"] is None else ed["new_value"]]],
        }
        for ed in edits
    ]

    if dry_run_workbook is None:
        await batch_update_sheet_values(settings, settings.production_qty_sheet_id, sheet_updates)
        invalidate_production_cache()

    batch_id = uuid.uuid4().hex[:12]
    now = utc_now_iso()
    with get_conn() as conn:
        for ed in edits:
            conn.execute(
                """
                INSERT INTO qty_audit_log (
                    batch_id, actor_email, sheet_tab, cell_a1, sku, product_name,
                    day_label, old_value, new_value, instruction_note, rolled_back, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    batch_id,
                    actor_email,
                    ed["sheet_tab"],
                    ed["cell_a1"],
                    ed["sku"],
                    ed["product_name"],
                    ed["day_label"],
                    "" if ed["old_value"] is None else str(ed["old_value"]),
                    "" if ed["new_value"] is None else str(ed["new_value"]),
                    instruction_note.strip(),
                    now,
                ),
            )
        log_audit(
            conn,
            actor_email=actor_email,
            action="production_qty_apply",
            target_type="production_qty_batch",
            target_id=batch_id,
            after={"cells": len(edits), "note": instruction_note.strip()},
        )

    return {
        "batch_id": batch_id,
        "updated_cells": len(edits),
        "edits": edits,
        "dough_impacts": preview["dough_impacts"],
    }


async def undo_production_batch(
    settings: AppSettings,
    batch_id: str,
    actor_email: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    """1-click Undo: restore every cell in batch_id back to its exact old_value."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM qty_audit_log WHERE batch_id = ? AND rolled_back = 0 ORDER BY id ASC",
            (batch_id,),
        ).fetchall()
    if not rows:
        raise KeyError("找不到可還原的修改紀錄（可能已經還原過）")

    updates = []
    for r in rows:
        old_raw = r["old_value"]
        val: Any = ""
        if old_raw != "":
            parsed = _parse_num(old_raw)
            val = (int(parsed) if parsed is not None and parsed.is_integer() else parsed) if parsed is not None else old_raw
        updates.append({"range": f"'{r['sheet_tab']}'!{r['cell_a1']}", "values": [[val]]})

    if not dry_run:
        await batch_update_sheet_values(settings, settings.production_qty_sheet_id, updates)
        invalidate_production_cache()

    with get_conn() as conn:
        conn.execute("UPDATE qty_audit_log SET rolled_back = 1 WHERE batch_id = ?", (batch_id,))
        log_audit(
            conn,
            actor_email=actor_email,
            action="production_qty_undo",
            target_type="production_qty_batch",
            target_id=batch_id,
            after={"restored_cells": len(rows)},
        )

    return {"batch_id": batch_id, "restored_cells": len(rows)}


def list_qty_audit_batches(limit: int = 30) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT batch_id, actor_email, instruction_note, rolled_back, created_at,
                   COUNT(*) AS cell_count
            FROM qty_audit_log
            GROUP BY batch_id
            ORDER BY MAX(id) DESC
            LIMIT ?
            """,
            (min(limit, 100),),
        ).fetchall()
        batches: list[dict[str, Any]] = []
        for r in rows:
            details = conn.execute(
                """
                SELECT sheet_tab, cell_a1, sku, product_name, day_label, old_value, new_value
                FROM qty_audit_log
                WHERE batch_id = ?
                ORDER BY id ASC
                """,
                (r["batch_id"],),
            ).fetchall()
            batches.append(
                {
                    "batch_id": r["batch_id"],
                    "actor_email": r["actor_email"],
                    "instruction_note": r["instruction_note"],
                    "rolled_back": bool(r["rolled_back"]),
                    "created_at": r["created_at"],
                    "cell_count": int(r["cell_count"]),
                    "changes": [dict(d) for d in details],
                }
            )
    return batches


# =============================================================================
# "Paste Mom's Instruction" Parser (Gemini 2.5 Flash + Deterministic Fallback)
# =============================================================================

_DAY_TOKEN_MAP = [
    ("星期一至五", ["mon", "tue", "wed", "thu", "fri"]),
    ("週一至五", ["mon", "tue", "wed", "thu", "fri"]),
    ("禮拜一至五", ["mon", "tue", "wed", "thu", "fri"]),
    ("一至五", ["mon", "tue", "wed", "thu", "fri"]),
    ("平日", ["mon", "tue", "wed", "thu", "fri"]),
    ("weekdays", ["mon", "tue", "wed", "thu", "fri"]),
    ("星期一至日", ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]),
    ("一至日", ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]),
    ("每日", ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]),
    ("每天", ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]),
    ("全星期", ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]),
    ("全部", ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]),
    ("星期六日", ["sat", "sun"]),
    ("週六日", ["sat", "sun"]),
    ("禮拜六日", ["sat", "sun"]),
    ("六日", ["sat", "sun"]),
    ("週末", ["sat", "sun"]),
    ("周末", ["sat", "sun"]),
    ("weekend", ["sat", "sun"]),
    ("平日大雨", ["rain_wkday"]),
    ("週六大雨", ["rain_sat"]),
    ("星期六大雨", ["rain_sat"]),
    ("週日大雨", ["rain_sun"]),
    ("星期日大雨", ["rain_sun"]),
    ("大雨", ["rain_wkday", "rain_sat", "rain_sun"]),
    ("星期一", ["mon"]),
    ("週一", ["mon"]),
    ("禮拜一", ["mon"]),
    ("mon", ["mon"]),
    ("星期二", ["tue"]),
    ("週二", ["tue"]),
    ("禮拜二", ["tue"]),
    ("tue", ["tue"]),
    ("星期三", ["wed"]),
    ("週三", ["wed"]),
    ("禮拜三", ["wed"]),
    ("wed", ["wed"]),
    ("星期四", ["thu"]),
    ("週四", ["thu"]),
    ("禮拜四", ["thu"]),
    ("thu", ["thu"]),
    ("星期五", ["fri"]),
    ("週五", ["fri"]),
    ("禮拜五", ["fri"]),
    ("fri", ["fri"]),
    ("星期六", ["sat"]),
    ("週六", ["sat"]),
    ("禮拜六", ["sat"]),
    ("sat", ["sat"]),
    ("星期日", ["sun"]),
    ("週日", ["sun"]),
    ("禮拜日", ["sun"]),
    ("公眾假期", ["sun"]),
    ("紅日", ["sun"]),
    ("sun", ["sun"]),
]


def _extract_shops(clause: str) -> list[str]:
    low = clause.lower()
    if any(k in low for k in ("全線", "各分店", "全部店", "所有分店", "5間", "五間", "all shops")):
        return list(SHOP_TABS)
    found: list[str] = []
    for code in SHOP_TABS:
        for alias in SHOP_META[code]["aliases"]:
            if re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])" if alias.isascii() else re.escape(alias), low):
                if code not in found:
                    found.append(code)
                break
    return found


def _extract_days(clause: str) -> list[str]:
    low = clause.lower()
    days: list[str] = []
    consumed = low
    for token, mapped in _DAY_TOKEN_MAP:
        if token.isascii():
            pat = rf"(?<![a-z]){re.escape(token)}(?![a-z])"
            if re.search(pat, consumed):
                for d in mapped:
                    if d not in days:
                        days.append(d)
                consumed = re.sub(pat, " ", consumed)
        else:
            if token in consumed:
                for d in mapped:
                    if d not in days:
                        days.append(d)
                consumed = consumed.replace(token, " ")
    return days


def _extract_operation(clause: str) -> tuple[str, float] | None:
    """Parse (op, amount) from Chinese/English instruction clause."""
    # Explicit set: 加到25 / 減到10 / 改做15 / 改到15 / 改為15 / 轉做15 / 設為15 / 做15 / =15 / to 15
    m_set = re.search(r"(?:加到|減到|改到|改做|改為|改成|轉做|轉為|設為|落|做|to|=)\s*(\d+(?:\.\d+)?)", clause, re.I)
    if m_set:
        return ("set", float(m_set.group(1)))

    # Explicit add: 加多3 / 增加3 / 加3 / +3
    m_add = re.search(r"(?:加多|增加|加|\+)\s*(\d+(?:\.\d+)?)", clause)
    if m_add:
        return ("add", float(m_add.group(1)))

    # Explicit sub: 減少2 / 減去2 / 減2 / 少2 / -2
    m_sub = re.search(r"(?:減少|減去|減|少|-)\s*(\d+(?:\.\d+)?)", clause)
    if m_sub:
        return ("sub", float(m_sub.group(1)))

    # Fallback: trailing standalone number ("WC A001 Sat 22")
    m_num = re.search(r"(?<!\d)(\d+(?:\.\d+)?)\s*(?:個|件|條|包)?\s*$", clause.strip())
    if m_num:
        return ("set", float(m_num.group(1)))
    return None


def _match_product_in_shop(clause: str, products: list[dict[str, Any]]) -> dict[str, Any] | None:
    up = clause.upper()
    # 1. Exact SKU match
    for prod in products:
        sku = prod["sku"]
        if sku and re.search(rf"(?<![A-Z0-9]){re.escape(sku)}(?![A-Z0-9])", up):
            return prod

    # 2. Exact full product name match (longest name first)
    by_len = sorted(products, key=lambda p: len(p["name"]), reverse=True)
    for prod in by_len:
        name = prod["name"]
        if name and name in clause:
            return prod

    # 3. Clean short-name / dough-name match (e.g. "牛角" -> "經典牛角", "朱酥" -> "朱古力酥")
    best_prod = None
    best_score = 0
    for prod in products:
        name = prod["name"]
        clean_name = re.sub(r"\(.*?\)|（.*?）", "", name).strip()
        dough = prod.get("dough_name") or ""
        score = 0
        if clean_name and clean_name in clause:
            score = len(clean_name) * 10
        elif dough and len(dough) >= 2 and dough in clause:
            score = len(dough) * 8
        else:
            # Check >=2-char Chinese substring overlap
            for length in range(min(len(clean_name), 6), 1, -1):
                found_sub = False
                for start in range(0, len(clean_name) - length + 1):
                    sub = clean_name[start : start + length]
                    if sub in clause:
                        score = length * 5
                        found_sub = True
                        break
                if found_sub:
                    break
        if score > best_score:
            best_score = score
            best_prod = prod

    return best_prod if best_score >= 10 else None


def _resolve_actions_to_edits(
    workbook: dict[str, Any],
    actions: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    proposed: list[dict[str, Any]] = []
    warnings: list[str] = []

    for act in actions:
        shops = [s.upper() for s in (act.get("shops") or []) if s.upper() in workbook["shops"]]
        days = act.get("days") or []
        op = str(act.get("op") or "set").lower()
        val = float(act.get("value") or 0)
        sku_or_name = str(act.get("sku") or act.get("product") or "").strip()
        reason = str(act.get("reason") or "")

        for sc in shops:
            shop_data = workbook["shops"][sc]
            prod = _match_product_in_shop(sku_or_name, shop_data["products"])
            if not prod:
                warnings.append(f"{sc} 找不到產品「{sku_or_name}」")
                continue
            for d_key in days:
                cell = prod["cells"].get(d_key)
                if not cell or cell["locked"]:
                    continue
                cur = float(cell["value"] or 0.0)
                if op == "add":
                    nxt = max(0.0, cur + val)
                elif op == "sub":
                    nxt = max(0.0, cur - val)
                else:
                    nxt = max(0.0, val)
                proposed.append(
                    {
                        "sheet_tab": sc,
                        "cell_a1": cell["a1"],
                        "new_value": int(nxt) if nxt.is_integer() else round(nxt, 2),
                        "reason": reason,
                    }
                )
    return proposed, warnings


def parse_mom_instruction_deterministic(
    workbook: dict[str, Any],
    instruction_text: str,
    default_shop: str | None = None,
) -> dict[str, Any]:
    """Deterministic HK Traditional Chinese / English parser (zero external API required)."""
    clauses = [c.strip() for c in re.split(r"[，,。；;\n]+", instruction_text) if c.strip()]
    actions: list[dict[str, Any]] = []
    unmatched: list[str] = []

    last_shops: list[str] = [default_shop.upper()] if default_shop and default_shop.upper() in workbook["shops"] else []
    last_product_hint = ""
    sample_shop = workbook["shops"][SHOP_TABS[0]]["products"] if SHOP_TABS[0] in workbook["shops"] else []

    for clause in clauses:
        shops = _extract_shops(clause)
        if shops:
            last_shops = shops
        else:
            shops = list(last_shops)

        op_parsed = _extract_operation(clause)
        days = _extract_days(clause)
        if not days and op_parsed:
            days = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

        # Find product in first matched shop (or WC fallback)
        ref_prods = workbook["shops"][shops[0]]["products"] if shops and shops[0] in workbook["shops"] else sample_shop
        matched_prod = _match_product_in_shop(clause, ref_prods)
        if matched_prod:
            last_product_hint = matched_prod["sku"] or matched_prod["name"]

        if not shops or not op_parsed or not (matched_prod or last_product_hint):
            unmatched.append(clause)
            continue

        op, amount = op_parsed
        actions.append(
            {
                "shops": shops,
                "sku": matched_prod["sku"] if matched_prod else last_product_hint,
                "days": days,
                "op": op,
                "value": amount,
                "reason": clause,
            }
        )

    proposed, resolve_warnings = _resolve_actions_to_edits(workbook, actions)
    preview = validate_and_preview_edits(workbook, proposed)
    return {
        "engine": "deterministic",
        "edits": preview["edits"],
        "dough_impacts": preview["dough_impacts"],
        "warnings": resolve_warnings + ([f"未能解析以下語句：{' / '.join(unmatched)}"] if unmatched else []) + preview["errors"],
    }


async def parse_mom_instruction(
    settings: AppSettings,
    workbook: dict[str, Any],
    instruction_text: str,
    default_shop: str | None = None,
) -> dict[str, Any]:
    """Parse Mom's natural-language production instruction using Gemini 2.5 Flash (with deterministic fallback)."""
    text = instruction_text.strip()
    if not text:
        return {"engine": "none", "edits": [], "dough_impacts": [], "warnings": ["請輸入修改指示"]}

    if not settings.gemini_api_key:
        return parse_mom_instruction_deterministic(workbook, text, default_shop=default_shop)

    # Build compact product catalog from WC (union all shops) for grounded Gemini parsing
    catalog_map: dict[str, str] = {}
    for sc in SHOP_TABS:
        for p in workbook["shops"].get(sc, {}).get("products", []):
            if p["sku"] and p["sku"] not in catalog_map:
                catalog_map[p["sku"]] = p["name"]
    catalog_lines = "\n".join(f"- {sku}: {name}" for sku, name in catalog_map.items())

    prompt = (
        "你是香港手工麵包店的營運助理。請把以下老闆娘/管理層的落貨修改指示轉成嚴格的 JSON 格式。\n"
        "可用分店代碼: WC(灣仔), HKU(西環/港大), JD(佐敦), TW(荃灣), TKS(太古)。若未指明分店，預設為 "
        f"{default_shop or 'WC'}。\n"
        "可用星期代碼: mon, tue, wed, thu, fri, sat, sun, rain_wkday, rain_sat, rain_sun。\n"
        "產品目錄 (SKU: 名稱):\n"
        f"{catalog_lines}\n\n"
        "請只回傳 JSON 陣列，每個元素為:\n"
        '{"shops":["WC"],"sku":"A001","days":["sat","sun"],"op":"set|add|sub","value":25,"reason":"原文摘要"}\n'
        "op 定義: set=改為指定數目, add=增加, sub=減少。\n\n"
        f"指示內容:\n{text}"
    )

    model_id = settings.gemini_model or "gemini-4-hydrogen"
    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent?key={settings.gemini_api_key}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"},
        }
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.post(url, json=payload)
            r.raise_for_status()
            data = r.json()
        raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
        actions = json.loads(raw_text)
        if not isinstance(actions, list):
            raise ValueError("Gemini output was not a JSON array")
        proposed, resolve_warnings = _resolve_actions_to_edits(workbook, actions)
        preview = validate_and_preview_edits(workbook, proposed)
        if preview["edits"]:
            return {
                "engine": model_id,
                "edits": preview["edits"],
                "dough_impacts": preview["dough_impacts"],
                "warnings": resolve_warnings + preview["errors"],
            }
    except Exception:
        pass

    # Fallback cleanly to deterministic parser if Gemini fails or returns empty
    return parse_mom_instruction_deterministic(workbook, text, default_shop=default_shop)
