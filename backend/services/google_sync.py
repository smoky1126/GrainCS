"""Google Workspace sync helpers:
1. Mirrors normalized & CS-corrected orders back to 'Zapiet Sync' tab in Shopify Order Summary
   so the existing AppSheet app updates automatically with zero manual spreadsheet hunting!
2. Auto-creates/updates 'CS BG' Google Calendar events with shop colors and standard title format.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from backend.config import ROOT, AppSettings

_TOKEN_CACHE: dict[str, Any] = {"token": "", "exp": 0.0, "sa_path": ""}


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

    # Prefer explicit shop_label / raw_shop so CS delivery branch overrides (e.g. 3.WC送貨) show up accurately
    shop_val = order.get("raw_shop") or order.get("shop_label") or ""
    if order.get("dispatch_shop"):
        shop_val = f"{order['dispatch_shop']}送貨"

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
        str(order.get("fulfillment_status") or ""),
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
    """
    if not google_service_account_ready(settings) or not settings.order_summary_sheet_id:
        return {
            "synced": False,
            "status": "pending_google_config",
            "detail": "尚未設定 GCP Service Account，更改已儲存至本地 SQLite（連線 Google 後將自動寫入 AppSheet 試算表）",
        }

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

        if target_row_idx is not None:
            upd_url = (
                f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/"
                f"{tab_enc}!A{target_row_idx}:K{target_row_idx}?valueInputOption=USER_ENTERED"
            )
            upd = await client.put(upd_url, headers=headers, json={"values": [row_values]})
            upd.raise_for_status()
            return {"synced": True, "status": "updated", "row": target_row_idx}

        app_url = (
            f"https://sheets.googleapis.com/v4/spreadsheets/{sheet_id}/values/"
            f"{tab_enc}!A:K:append?valueInputOption=USER_ENTERED&insertDataOption=INSERT_ROWS"
        )
        app_resp = await client.post(app_url, headers=headers, json={"values": [row_values]})
        app_resp.raise_for_status()
        return {"synced": True, "status": "appended", "row": len(existing_rows) + 1}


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
