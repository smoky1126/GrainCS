"""Google Workspace sync helpers:
1. Mirrors normalized & CS-corrected orders back to 'Zapiet Sync' tab in Shopify Order Summary
   so the existing AppSheet app updates automatically with zero manual spreadsheet hunting!
2. Auto-creates/updates 'CS BG' Google Calendar events with shop colors and standard title format.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import weakref
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from backend.config import ROOT, AppSettings
from backend.db import compute_needs_check_reasons_db, get_conn, log_audit, log_sync, utc_now_iso

_TOKEN_CACHE: dict[str, Any] = {"token": "", "exp": 0.0, "sa_path": ""}
_SHEET_WRITE_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = weakref.WeakKeyDictionary()


def _get_sheet_write_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _SHEET_WRITE_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _SHEET_WRITE_LOCKS[loop] = lock
    return lock


def _resolve_sa_path(raw: str) -> Path:
    p = Path(raw).expanduser()
    return p if p.is_absolute() else ROOT / p


def build_zapiet_sync_row(order: dict[str, Any]) -> list[Any]:
    """Build exact 11-column row matching 'Zapiet Sync' tab for AppSheet compatibility:
    [ID, Order Name, Pick-up Date, Shop, SKU, Item, Quantity, Tag, Note, Payment Status, Fulfillment Status]
    """
    tag_parts = []
    if order.get("birthday_plate"):
        tag_parts.append(order["birthday_plate"])
    if order.get("zapiet_raw_tag"):
        tag_parts.append(order["zapiet_raw_tag"])
    elif order.get("birthday_plate"):
        # Ensure Working File formula LEFT(..., FIND("M=", ...)-2) still extracts birthday_plate cleanly!
        d_part = order.get("pickup_date") or ""
        m_code = "D" if order.get("fulfillment_method") == "delivery" else "P"
        tag_parts.append(f"M={m_code}&D={d_part}T00:00:00Z")
    tag_value = ",".join(tag_parts)

    # Keep Zapiet Sync column D compatible with Working File's XLOOKUP ('SKU List'!$E:$E)
    # Delivery branch overrides (e.g. 3.WC送貨) are written directly to 'Working File'!D{row} below!
    if str(order.get("fulfillment_method") or "").lower() == "delivery":
        shop_val = "Delivery"
    else:
        shop_val = order.get("raw_shop") or order.get("shop_label") or ""

    raw_fulfill = str(order.get("fulfillment_status") or "").strip().lower()
    fulfill_val = {
        "fulfilled": "Fulfilled",
        "partial": "Partial",
        "restocked": "Restocked",
    }.get(raw_fulfill, "Unfulfilled")

    return [
        str(order["shopify_order_id"]),
        str(order["order_name"]),
        str(order.get("pickup_date") or ""),
        str(shop_val),
        str(order.get("sku_csv") or ""),
        str(order.get("item_csv") or ""),
        str(order.get("qty_csv") or ""),
        tag_value,
        str(order.get("customer_note") or ""),
        str(order.get("payment_status") or "pending").lower(),
        fulfill_val,
    ]


def build_gcal_event_payload(order: dict[str, Any], settings: AppSettings) -> dict[str, Any]:
    """Build Google Calendar event matching CS guideline naming & shop color conventions."""
    shop_cfg = settings.resolve_shop(order.get("dispatch_shop") or order.get("shop_code"))
    method_zh = "送貨" if order.get("fulfillment_method") == "delivery" else "自取"
    shop_tag = order.get("dispatch_shop") or shop_cfg.code
    prefix = "【大單】" if order.get("is_large_order") else ""
    summary = f"{prefix}{order['order_name']} {shop_tag} {method_zh}".strip()

    desc_lines = [
        f"店鋪/方式: {order.get('shop_label') or shop_tag} ({method_zh})",
        f"取貨日期: {order.get('pickup_date') or ''} {order.get('time_slot') or ''}".strip(),
        f"付款狀態: {order.get('payment_status') or ''}",
        "",
        "訂購項目:",
        order.get("display_items") or "",
    ]
    if order.get("birthday_plate"):
        desc_lines.extend(["", f"生日牌: {order['birthday_plate']}"])
    if order.get("customer_note"):
        desc_lines.extend(["", f"客人備註: {order['customer_note']}"])
    if order.get("internal_note"):
        desc_lines.extend(["", f"內部備註: {order['internal_note']}"])
    if order.get("customer_phone") or order.get("customer_name"):
        desc_lines.extend(
            ["", f"聯絡: {order.get('customer_name', '')} {order.get('customer_phone', '')}".strip()]
        )

    pickup_date = (order.get("pickup_date") or "")[:10]
    color_id = "8" if shop_cfg.code == "UNASSIGNED" else shop_cfg.gcal_color_id

    return {
        "summary": summary,
        "description": "\n".join(desc_lines),
        "colorId": color_id,
        "start": {"date": pickup_date} if pickup_date else {},
        "end": {"date": pickup_date} if pickup_date else {},
    }


def _get_service_account_email(settings: AppSettings) -> str:
    raw = settings.google_service_account_file
    if not raw:
        return ""
    path = _resolve_sa_path(raw)
    if not path.is_file():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return str(data.get("client_email") or "").strip()
    except Exception:
        return ""


def _extract_google_api_error(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"]).strip()
    except Exception:
        pass
    return (resp.text or f"HTTP {resp.status_code}").strip()[:240]


def _is_protected_cell_error(err_msg: str) -> bool:
    low = (err_msg or "").lower()
    return "protected cell" in low or "protected range" in low or "remove protection" in low


def google_service_account_ready(settings: AppSettings) -> bool:
    raw = settings.google_service_account_file
    if not raw:
        return False
    path = _resolve_sa_path(raw)
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return bool(data.get("client_email") and data.get("private_key"))
    except Exception:
        return False


def _get_google_access_token(settings: AppSettings) -> str:
    """Obtain an OAuth2 access token from the configured GCP Service Account JSON."""
    now = time.time()
    sa_path = str(_resolve_sa_path(settings.google_service_account_file))
    if _TOKEN_CACHE["token"] and _TOKEN_CACHE["sa_path"] == sa_path and now < _TOKEN_CACHE["exp"] - 60:
        return str(_TOKEN_CACHE["token"])

    from google.auth.transport.requests import Request as GoogleAuthRequest  # type: ignore
    from google.oauth2 import service_account  # type: ignore

    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive.readonly",
        "https://www.googleapis.com/auth/drive.file",
        "https://www.googleapis.com/auth/calendar",
    ]
    creds = service_account.Credentials.from_service_account_file(sa_path, scopes=scopes)
    creds.refresh(GoogleAuthRequest())
    _TOKEN_CACHE.update(token=creds.token, exp=now + 3300, sa_path=sa_path)
    return str(creds.token)


def clear_google_token_cache() -> None:
    _TOKEN_CACHE.update(token="", exp=0.0, sa_path="")


async def list_drive_children(
    settings: AppSettings,
    folder_id: str,
    mime_type: str | None = None,
) -> list[dict[str, Any]]:
    """List files/folders directly inside a Google Drive folder (supports My Drive & Shared Drives)."""
    if not google_service_account_ready(settings) or not folder_id:
        return []
    token = _get_google_access_token(settings)
    headers = {"Authorization": f"Bearer {token}"}
    q_parts = [f"'{folder_id}' in parents", "trashed = false"]
    if mime_type:
        q_parts.append(f"mimeType = '{mime_type}'")
    params: dict[str, Any] = {
        "q": " and ".join(q_parts),
        "fields": "nextPageToken,files(id,name,mimeType,modifiedTime,webViewLink)",
        "pageSize": 200,
        "supportsAllDrives": "true",
        "includeItemsFromAllDrives": "true",
    }
    items: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=25.0) as client:
        while True:
            r = await client.get("https://www.googleapis.com/drive/v3/files", headers=headers, params=params)
            r.raise_for_status()
            payload = r.json()
            items.extend(payload.get("files") or [])
            next_tok = payload.get("nextPageToken")
            if not next_tok:
                break
            params["pageToken"] = next_tok
    return items


async def get_spreadsheet_metadata(settings: AppSettings, sheet_id: str) -> dict[str, Any]:
    """Fetch spreadsheet title and tab list (including numeric sheetId/gid)."""
    token = _get_google_access_token(settings)
    headers = {"Authorization": f"Bearer {token}"}
    url = (
        f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}"
        "?fields=properties.title,sheets.properties(sheetId,title,index,gridProperties)"
    )
    async with httpx.AsyncClient(timeout=25.0) as client:
        r = await client.get(url, headers=headers)
        r.raise_for_status()
        data = r.json()
    tabs = []
    for sh in data.get("sheets") or []:
        props = sh.get("properties") or {}
        gp = props.get("gridProperties") or {}
        tabs.append(
            {
                "sheet_id": str(props.get("sheetId", "")),
                "title": str(props.get("title") or ""),
                "index": int(props.get("index") or 0),
                "row_count": int(gp.get("rowCount") or 0),
                "col_count": int(gp.get("columnCount") or 0),
            }
        )
    return {
        "spreadsheet_id": sheet_id,
        "title": str((data.get("properties") or {}).get("title") or ""),
        "tabs": tabs,
    }


async def read_sheet_values(
    settings: AppSettings,
    sheet_id: str,
    range_a1: str,
    value_render_option: str = "UNFORMATTED_VALUE",
) -> list[list[Any]]:
    """Read a single A1 range from a Google Sheet."""
    token = _get_google_access_token(settings)
    headers = {"Authorization": f"Bearer {token}"}
    url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/{quote(range_a1, safe='!:')}"
    params = {"valueRenderOption": value_render_option}
    async with httpx.AsyncClient(timeout=25.0) as client:
        r = await client.get(url, headers=headers, params=params)
        r.raise_for_status()
        return r.json().get("values") or []


async def batch_read_sheet_values(
    settings: AppSettings,
    sheet_id: str,
    ranges: list[str],
    value_render_option: str = "UNFORMATTED_VALUE",
) -> list[dict[str, Any]]:
    """Read multiple A1 ranges in a single Sheets API round-trip."""
    if not ranges:
        return []
    token = _get_google_access_token(settings)
    headers = {"Authorization": f"Bearer {token}"}
    url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values:batchGet"
    params: list[tuple[str, str]] = [("valueRenderOption", value_render_option)]
    for rng in ranges:
        params.append(("ranges", rng))
    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.get(url, headers=headers, params=params)
        r.raise_for_status()
        return r.json().get("valueRanges") or []


async def batch_update_sheet_values(
    settings: AppSettings,
    sheet_id: str,
    updates: list[dict[str, Any]],
    value_input_option: str = "USER_ENTERED",
) -> dict[str, Any]:
    """Formula-safe cell-by-cell batch update via spreadsheets.values.batchUpdate."""
    if not updates:
        return {"totalUpdatedCells": 0}
    token = _get_google_access_token(settings)
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values:batchUpdate"
    body = {
        "valueInputOption": value_input_option,
        "data": updates,
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.post(url, headers=headers, json=body)
        r.raise_for_status()
        return r.json()


async def export_sheet_tab_csv(settings: AppSettings, sheet_id: str, gid: str) -> bytes:
    """Export a single Google Sheet tab verbatim as UTF-8 BOM CSV bytes (Excel & M18 safe)."""
    raw = await export_sheet_tab(settings, sheet_id, gid, fmt="csv")
    if not raw.startswith(b"\xef\xbb\xbf"):
        return b"\xef\xbb\xbf" + raw
    return raw


async def export_sheet_tab(
    settings: AppSettings,
    sheet_id: str,
    gid: str,
    fmt: str = "csv",
) -> bytes:
    """Export a single Google Sheet tab verbatim as 'csv' or 'xlsx' (preserving grids & formatting)."""
    clean_fmt = "xlsx" if fmt.strip().lower() == "xlsx" else "csv"
    token = _get_google_access_token(settings)
    headers = {"Authorization": f"Bearer {token}"}
    url = f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format={clean_fmt}&gid={gid}"
    async with httpx.AsyncClient(timeout=35.0, follow_redirects=True) as client:
        r = await client.get(url, headers=headers)
        r.raise_for_status()
        content = r.content
    if clean_fmt == "csv" and not content.startswith(b"\xef\xbb\xbf"):
        content = b"\xef\xbb\xbf" + content
    return content


async def upload_file_to_drive(
    settings: AppSettings,
    folder_id: str,
    filename: str,
    content_bytes: bytes,
    mime_type: str = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
) -> dict[str, Any]:
    """Upload a binary file (e.g. forecast .xlsx) to a Google Drive folder."""
    token = _get_google_access_token(settings)
    boundary = "graincs_multipart_boundary_9f8a7b"
    metadata = json.dumps({"name": filename, "parents": [folder_id]}, ensure_ascii=False).encode("utf-8")
    body = (
        f"--{boundary}\r\n"
        f"Content-Type: application/json; charset=UTF-8\r\n\r\n"
    ).encode("utf-8") + metadata + (
        f"\r\n--{boundary}\r\n"
        f"Content-Type: {mime_type}\r\n\r\n"
    ).encode("utf-8") + content_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": f"multipart/related; boundary={boundary}",
    }
    url = "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&supportsAllDrives=true&fields=id,name,webViewLink"
    async with httpx.AsyncClient(timeout=40.0) as client:
        r = await client.post(url, headers=headers, content=body)
        r.raise_for_status()
        return r.json()


async def upsert_order_to_appsheet_google_sheet(
    order: dict[str, Any],
    settings: AppSettings,
) -> dict[str, Any]:
    """Upsert an order's 11-column row into 'Zapiet Sync' tab of Shopify Order Summary.gsheet.
    Matches by column A (Order ID) or column B (Order Name), updates in place, or appends if new.
    Serialized via an asyncio lock so simultaneous Shopify create/paid/update webhooks never double-append.
    """
    if not google_service_account_ready(settings) or not settings.order_summary_sheet_id:
        return {
            "synced": False,
            "status": "pending_google_config",
            "detail": "尚未設定 GCP Service Account，更改已儲存至本地 SQLite（連線 Google 後將自動寫入 AppSheet 試算表）",
        }

    async with _get_sheet_write_lock():
        return await _upsert_order_to_appsheet_google_sheet_unlocked(order, settings)


async def _upsert_order_to_appsheet_google_sheet_unlocked(
    order: dict[str, Any],
    settings: AppSettings,
) -> dict[str, Any]:
    token = _get_google_access_token(settings)
    sheet_id = settings.order_summary_sheet_id
    tab = settings.order_summary_tab or "Zapiet Sync"
    tab_enc = quote(f"'{tab}'", safe="")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    row_values = build_zapiet_sync_row(order)

    async with httpx.AsyncClient(timeout=20.0) as client:
        # 1. Read Columns A:B to locate existing row index
        lookup_url = f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/{tab_enc}!A:B"
        r = await client.get(lookup_url, headers=headers)
        r.raise_for_status()
        existing_rows = r.json().get("values") or []

        target_row_idx: int | None = None
        target_id = str(order["shopify_order_id"]).strip()
        target_name = str(order["order_name"]).strip()
        for idx, pair in enumerate(existing_rows, start=1):
            col_a = str(pair[0]).strip() if len(pair) > 0 else ""
            col_b = str(pair[1]).strip() if len(pair) > 1 else ""
            if (col_a and col_a == target_id) or (col_b and col_b == target_name):
                target_row_idx = idx
                break

        async def _maybe_write_working_file_shop(fallback_row_idx: int) -> dict[str, Any]:
            shop_label = str(order.get("shop_label") or "").strip()
            overrides_list = list(order.get("manual_overrides") or [])
            if not overrides_list and order.get("manual_overrides_json"):
                try:
                    overrides_list = list((json.loads(order["manual_overrides_json"]) or {}).keys())
                except Exception:
                    overrides_list = []
            should_write = bool(shop_label) and (
                ("送貨" in shop_label and shop_label != "1.SPK送貨")
                or ("shop_label" in overrides_list)
            )
            if not should_write:
                return {"attempted": False, "synced": False}
            wf_tab_enc = quote("'Working File'", safe="")
            wf_row_idx = fallback_row_idx
            try:
                wf_lookup = await client.get(
                    f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/{wf_tab_enc}!A:B",
                    headers=headers,
                )
                if wf_lookup.status_code == 200:
                    wf_rows = wf_lookup.json().get("values") or []
                    # Search from bottom so latest row wins if duplicates exist
                    for idx in range(len(wf_rows) - 1, 0, -1):
                        pair = wf_rows[idx]
                        ca = str(pair[0]).strip() if len(pair) > 0 else ""
                        cb = str(pair[1]).strip() if len(pair) > 1 else ""
                        if (ca and ca == target_id) or (cb and cb == target_name):
                            wf_row_idx = idx + 1
                            break
            except Exception:
                pass
            wf_url = (
                f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/"
                f"{wf_tab_enc}!D{wf_row_idx}?valueInputOption=USER_ENTERED"
            )
            wf_resp = await client.put(wf_url, headers=headers, json={"values": [[shop_label]]})
            if wf_resp.is_success:
                return {"attempted": True, "synced": True, "row": wf_row_idx, "shop_label": shop_label}
            return {
                "attempted": True,
                "synced": False,
                "row": wf_row_idx,
                "detail": _extract_google_api_error(wf_resp),
            }

        def _build_sheet_write_failure(
            resp: httpx.Response,
            row_idx: int,
            wf_res: dict[str, Any],
        ) -> dict[str, Any]:
            err_msg = _extract_google_api_error(resp)
            sa_email = _get_service_account_email(settings)
            sa_hint = f"（{sa_email}）" if sa_email else ""
            if _is_protected_cell_error(err_msg):
                if wf_res.get("synced"):
                    return {
                        "synced": True,
                        "status": "partial_working_file_only",
                        "row": wf_res["row"],
                        "working_file": wf_res,
                        "detail": (
                            f"已儲存本地並更新 Working File 分店（第 {wf_res['row']} 列）；"
                            f"但「{tab}」設有整頁保護未能同步備註/日期。"
                            f"如需完整同步，請在 Google Sheets「{tab}」保護範圍權限加入 Service Account{sa_hint}"
                        ),
                    }
                return {
                    "synced": False,
                    "status": "sheet_protected",
                    "row": row_idx,
                    "working_file": wf_res,
                    "detail": (
                        f"本地已儲存，但 Google Sheets「{tab}」設有保護範圍，未能寫入備註/日期。"
                        f"請在 Google Sheets「{tab}」保護範圍權限加入 Service Account{sa_hint}"
                    ),
                }
            if wf_res.get("synced"):
                return {
                    "synced": True,
                    "status": "partial_working_file_only",
                    "row": wf_res["row"],
                    "working_file": wf_res,
                    "detail": f"已更新 Working File 分店（第 {wf_res['row']} 列），但寫入「{tab}」失敗：{err_msg}",
                }
            return {
                "synced": False,
                "status": "error",
                "row": row_idx,
                "working_file": wf_res,
                "detail": f"本地已儲存，但寫入 Google Sheets「{tab}」失敗（HTTP {resp.status_code}）：{err_msg}",
            }

        if target_row_idx is not None:
            upd_url = (
                f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/"
                f"{tab_enc}!A{target_row_idx}:K{target_row_idx}?valueInputOption=USER_ENTERED"
            )
            upd = await client.put(upd_url, headers=headers, json={"values": [row_values]})
            wf_res = await _maybe_write_working_file_shop(target_row_idx)
            if upd.is_success:
                return {"synced": True, "status": "updated", "row": target_row_idx, "working_file": wf_res}
            return _build_sheet_write_failure(upd, target_row_idx, wf_res)

        app_url = (
            f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/"
            f"{tab_enc}!A:K:append?valueInputOption=USER_ENTERED&insertDataOption=INSERT_ROWS"
        )
        app_resp = await client.post(app_url, headers=headers, json={"values": [row_values]})
        new_row_idx = len(existing_rows) + 1
        wf_res = await _maybe_write_working_file_shop(new_row_idx)
        if app_resp.is_success:
            return {"synced": True, "status": "appended", "row": new_row_idx, "working_file": wf_res}
        return _build_sheet_write_failure(app_resp, new_row_idx, wf_res)


def _parse_sheet_date(raw: Any) -> str:
    if raw is None or raw == "":
        return ""
    if isinstance(raw, (int, float)) and raw > 40000:
        return (date(1899, 12, 30) + timedelta(days=int(raw))).isoformat()
    text = str(raw).strip()
    m = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})", text)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m2 = re.match(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})", text)
    if m2:
        # Handle MM/DD/YYYY or DD/MM/YYYY defensively
        a, b, y = int(m2.group(1)), int(m2.group(2)), int(m2.group(3))
        if a > 12:
            return f"{y:04d}-{b:02d}-{a:02d}"
        return f"{y:04d}-{a:02d}-{b:02d}"
    return ""


def _parse_working_file_shop(shop_label: str, settings: AppSettings) -> tuple[str, str, str]:
    """Map Working File shop label (e.g. '3.WC送貨', '6.TKS自取') -> (shop_code, dispatch_shop, method)."""
    clean = shop_label.strip()
    is_deliv = "送貨" in clean or "delivery" in clean.lower()
    method = "delivery" if is_deliv else "pickup"
    base_for_lookup = clean.replace("送貨", "自取") if is_deliv else clean
    shop_cfg = settings.resolve_shop(base_for_lookup)
    dispatch_shop = clean.replace("送貨", "").strip() if is_deliv else ""
    return shop_cfg.code, dispatch_shop, method


async def sync_working_file_overrides_from_sheet(
    settings: AppSettings,
    tail_rows: int = 250,
) -> dict[str, Any]:
    """Pull manual staff edits made directly in 'Working File' (e.g. changing 1.SPK送貨 -> 3.WC送貨,
    or manually editing pickup date / shop / birthday plate) into local SQLite so GrainCS always stays
    100% in sync with AppSheet & staff edits!
    """
    if not google_service_account_ready(settings) or not settings.order_summary_sheet_id:
        return {"synced": 0, "status": "not_configured"}

    sheet_id = settings.order_summary_sheet_id
    # Locate the last populated row in Working File via Column B (訂單編號)
    col_b = await read_sheet_values(settings, sheet_id, "'Working File'!B:B", value_render_option="FORMATTED_VALUE")
    last_row = 1
    for idx in range(len(col_b) - 1, 0, -1):
        if col_b[idx] and str(col_b[idx][0]).strip():
            last_row = idx + 1
            break
    if last_row <= 1:
        return {"synced": 0, "status": "empty"}

    start_row = max(2, last_row - tail_rows + 1)
    rng = f"'Working File'!A{start_row}:L{last_row}"
    val_rows = await read_sheet_values(settings, sheet_id, rng, value_render_option="UNFORMATTED_VALUE")
    frm_rows = await read_sheet_values(settings, sheet_id, rng, value_render_option="FORMULA")

    updated_count = 0
    now = utc_now_iso()

    with get_conn() as conn:
        for i, vrow in enumerate(val_rows):
            frow = frm_rows[i] if i < len(frm_rows) else []
            if len(vrow) < 4:
                continue
            oid_raw = str(vrow[0] or "").strip()
            oname = str(vrow[1] or "").strip()
            if not oname and not oid_raw:
                continue

            existing = None
            if oid_raw:
                existing = conn.execute("SELECT * FROM orders WHERE shopify_order_id = ?", (oid_raw,)).fetchone()
            if not existing and oname:
                existing = conn.execute("SELECT * FROM orders WHERE order_name = ?", (oname,)).fetchone()
            if not existing:
                continue

            wf_date = _parse_sheet_date(vrow[2] if len(vrow) > 2 else "")
            wf_shop = str(vrow[3] or "").strip() if len(vrow) > 3 else ""
            wf_plate = str(vrow[9] or "").strip() if len(vrow) > 9 else ""

            f_date = str(frow[2] or "").strip() if len(frow) > 2 else ""
            f_shop = str(frow[3] or "").strip() if len(frow) > 3 else ""
            f_plate = str(frow[9] or "").strip() if len(frow) > 9 else ""

            date_is_manual = bool(wf_date) and not f_date.startswith("=")
            shop_is_manual = bool(wf_shop) and not f_shop.startswith("=")
            plate_is_manual = bool(wf_plate) and not f_plate.startswith("=")

            if not (date_is_manual or shop_is_manual or plate_is_manual):
                continue

            ex = dict(existing)
            try:
                overrides = json.loads(ex.get("manual_overrides_json") or "{}") or {}
            except json.JSONDecodeError:
                overrides = {}
            try:
                conflicts = json.loads(ex.get("shopify_conflict_json") or "{}") or {}
            except json.JSONDecodeError:
                conflicts = {}

            changed = False
            new_date = ex["pickup_date"]
            new_shop_label = ex["shop_label"]
            new_shop_code = ex["shop_code"]
            new_dispatch = ex["dispatch_shop"]
            new_method = ex["fulfillment_method"]
            new_plate = ex["birthday_plate"]

            if shop_is_manual and (wf_shop != ex["shop_label"] or "shop_label" not in overrides):
                sc_code, disp, meth = _parse_working_file_shop(wf_shop, settings)
                new_shop_label = wf_shop
                new_shop_code = sc_code
                new_dispatch = disp
                new_method = meth
                overrides["shop_label"] = "working_file_sheet"
                overrides["shop_code"] = "working_file_sheet"
                overrides["fulfillment_method"] = "working_file_sheet"
                conflicts.pop("shop_label", None)
                conflicts.pop("shop_code", None)
                conflicts.pop("fulfillment_method", None)
                changed = True

            if date_is_manual and (wf_date != ex["pickup_date"] or "pickup_date" not in overrides):
                new_date = wf_date
                overrides["pickup_date"] = "working_file_sheet"
                conflicts.pop("pickup_date", None)
                changed = True

            if plate_is_manual and (wf_plate != ex["birthday_plate"] or "birthday_plate" not in overrides):
                new_plate = wf_plate
                overrides["birthday_plate"] = "working_file_sheet"
                conflicts.pop("birthday_plate", None)
                changed = True

            if not changed:
                continue

            items = [
                dict(r)
                for r in conn.execute(
                    "SELECT sku, title_en, title_zh, quantity FROM order_items WHERE shopify_order_id = ?",
                    (ex["shopify_order_id"],),
                ).fetchall()
            ]
            merged = {
                **ex,
                "pickup_date": new_date,
                "shop_label": new_shop_label,
                "shop_code": new_shop_code,
                "dispatch_shop": new_dispatch,
                "fulfillment_method": new_method,
                "birthday_plate": new_plate,
                "manual_overrides_json": json.dumps(overrides, ensure_ascii=False),
                "shopify_conflict_json": json.dumps(conflicts, ensure_ascii=False),
            }
            reasons = compute_needs_check_reasons_db(merged, items)

            wf_before: dict[str, Any] = {}
            wf_after: dict[str, Any] = {}
            if new_shop_label != ex["shop_label"]:
                wf_before["shop_label"] = ex["shop_label"]
                wf_after["shop_label"] = new_shop_label
            if new_date != ex["pickup_date"]:
                wf_before["pickup_date"] = ex["pickup_date"]
                wf_after["pickup_date"] = new_date
            if new_plate != ex["birthday_plate"]:
                wf_before["birthday_plate"] = ex["birthday_plate"]
                wf_after["birthday_plate"] = new_plate
            if wf_after:
                log_audit(
                    conn,
                    actor_email="sheet@working_file",
                    action="working_file_sheet_edit",
                    target_type="order",
                    target_id=str(ex["shopify_order_id"]),
                    before=wf_before,
                    after=wf_after,
                )

            conn.execute(
                """
                UPDATE orders SET
                    pickup_date = ?,
                    shop_label = ?,
                    shop_code = ?,
                    dispatch_shop = ?,
                    fulfillment_method = ?,
                    birthday_plate = ?,
                    manual_overrides_json = ?,
                    shopify_conflict_json = ?,
                    needs_check_reasons = ?,
                    updated_at = ?
                WHERE shopify_order_id = ?
                """,
                (
                    new_date,
                    new_shop_label,
                    new_shop_code,
                    new_dispatch,
                    new_method,
                    new_plate,
                    merged["manual_overrides_json"],
                    merged["shopify_conflict_json"],
                    reasons,
                    now,
                    ex["shopify_order_id"],
                ),
            )
            conn.execute("DELETE FROM orders_fts WHERE shopify_order_id = ?", (ex["shopify_order_id"],))
            conn.execute(
                """
                INSERT INTO orders_fts (
                    shopify_order_id, order_name, shop_label, sku_csv, display_items,
                    birthday_plate, customer_note, internal_note, customer_name, customer_phone
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ex["shopify_order_id"],
                    ex["order_name"],
                    new_shop_label,
                    ex["sku_csv"],
                    ex["display_items"],
                    new_plate,
                    ex["customer_note"],
                    ex["internal_note"],
                    ex["customer_name"],
                    ex["customer_phone"],
                ),
            )
            updated_count += 1

        log_sync(
            conn,
            "working_file_override_sync",
            "ok",
            updated_count,
            f"Synced {updated_count} manual Working File overrides (rows {start_row}-{last_row})",
        )

    return {"synced": updated_count, "checked_rows": len(val_rows), "status": "ok"}


async def upsert_order_to_gcal(
    order: dict[str, Any],
    settings: AppSettings,
) -> dict[str, Any]:
    """Create or update the matching event in 'CS BG' Google Calendar with shop color & title."""
    if not google_service_account_ready(settings) or not settings.calendar_id:
        return {"synced": False, "status": "pending_google_config"}

    pickup_date = (order.get("pickup_date") or "")[:10]
    if not pickup_date:
        return {"synced": False, "status": "skipped_no_date"}

    token = _get_google_access_token(settings)
    cal_id = quote(settings.calendar_id, safe="")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    event_body = build_gcal_event_payload(order, settings)
    existing_event_id = str(order.get("gcal_event_id") or "").strip()

    async with httpx.AsyncClient(timeout=20.0) as client:
        if existing_event_id:
            url = f"https://www.googleapis.com/calendar/v3/calendars/{cal_id}/events/{quote(existing_event_id, safe='')}"
            r = await client.patch(url, headers=headers, json=event_body)
            if r.status_code == 200:
                return {"synced": True, "status": "updated", "event_id": r.json().get("id", existing_event_id)}
        url = f"https://www.googleapis.com/calendar/v3/calendars/{cal_id}/events"
        r = await client.post(url, headers=headers, json=event_body)
        r.raise_for_status()
        return {"synced": True, "status": "created", "event_id": r.json().get("id", "")}
