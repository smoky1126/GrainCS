"""Import SKU List and Zapiet Sync rows from an exported Shopify Order Summary .xlsx into SQLite."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import openpyxl

from backend.config import AppSettings
from backend.db import get_sku_map, log_sync, upsert_order, upsert_sku
from backend.services.zapiet_parser import parse_zapiet_sync_row


def import_order_summary_xlsx(
    conn: sqlite3.Connection,
    xlsx_path: Path,
    settings: AppSettings,
    max_rows: int | None = None,
) -> dict[str, int]:
    """Load SKU List + Zapiet Sync orders into SQLite. Returns counts."""
    wb = openpyxl.load_workbook(str(xlsx_path), read_only=True, data_only=True)
    sku_count = 0
    order_count = 0
    try:
        if "SKU List" in wb.sheetnames:
            ws_sku = wb["SKU List"]
            rows_iter = ws_sku.iter_rows(values_only=True)
            next(rows_iter, None)  # skip header
            for row in rows_iter:
                if not row or not row[0]:
                    continue
                sku = str(row[0]).strip().upper()
                name_en = str(row[1] or "").strip() if len(row) > 1 else ""
                name_zh = str(row[2] or "").strip() if len(row) > 2 else ""
                if sku:
                    upsert_sku(conn, sku, name_en, name_zh)
                    sku_count += 1

        sku_map = get_sku_map(conn)

        if "Zapiet Sync" in wb.sheetnames:
            ws = wb["Zapiet Sync"]
            rows_iter = ws.iter_rows(values_only=True)
            header = [str(c or "").strip() for c in (next(rows_iter, None) or [])]
            for row in rows_iter:
                if not row or not any(row):
                    continue
                row_dict: dict[str, Any] = {}
                for idx, col_name in enumerate(header):
                    if col_name and idx < len(row):
                        row_dict[col_name] = row[idx]
                parsed = parse_zapiet_sync_row(row_dict, settings, sku_map)
                if not parsed:
                    continue
                order_rec, items = parsed
                upsert_order(conn, order_rec, items)
                order_count += 1
                if max_rows and order_count >= max_rows:
                    break
    finally:
        wb.close()

    log_sync(conn, "xlsx_seed_import", "ok", order_count, f"skus={sku_count}, file={xlsx_path.name}")
    return {"skus": sku_count, "orders": order_count}
