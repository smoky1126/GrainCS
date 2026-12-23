"""Shopify + Zapiet order parser, AppSheet parity rules, and webhook HMAC verification."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs

from backend.config import AppSettings

HK_TZ = timezone(timedelta(hours=8))
_ZAPIET_TAG_RE = re.compile(r"M=[A-Za-z]&[^\s,]+")


def verify_shopify_hmac(raw_body: bytes, hmac_header: str, secret: str) -> bool:
    """Verify Shopify X-Shopify-Hmac-Sha256 header against raw request body."""
    if not secret or not hmac_header:
        return False
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, hmac_header.strip())


def parse_order_number_int(order_name: str) -> int:
    m = re.search(r"(\d+)", str(order_name or ""))
    return int(m.group(1)) if m else 0


def normalize_hk_phone(raw: str | None) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    digits = re.sub(r"\D", "", text)
    if len(digits) == 8:
        return f"+852 {digits[:4]} {digits[4:]}"
    if len(digits) == 11 and digits.startswith("852"):
        return f"+852 {digits[3:7]} {digits[7:]}"
    return text


def parse_zapiet_tag(tags_raw: str | None) -> dict[str, str]:
    """Parse Zapiet structured tag (e.g. 'M=D&L=231647&D=2025-12-03T13:30:00Z&E=14:30')."""
    text = str(tags_raw or "")
    out = {
        "method": "",
        "location_id": "",
        "date": "",
        "time_slot": "",
        "birthday_plate": "",
        "raw_tag": "",
    }
    if not text.strip():
        return out

    # Match the exact spreadsheet rule: text before "M=" in tags holds online birthday plate
    m_pos = text.find("M=")
    if m_pos > 0:
        before = text[:m_pos].rstrip(" ,")
        if before:
            out["birthday_plate"] = before.strip()

    match = _ZAPIET_TAG_RE.search(text)
    if not match:
        return out

    raw_tag = match.group(0)
    out["raw_tag"] = raw_tag
    parsed = parse_qs(raw_tag, keep_blank_values=False)

    method_code = (parsed.get("M") or [""])[0].upper()
    if method_code == "D":
        out["method"] = "delivery"
    elif method_code == "P":
        out["method"] = "pickup"
    elif method_code == "S":
        out["method"] = "shipping"

    out["location_id"] = (parsed.get("L") or [""])[0]
    d_val = (parsed.get("D") or [""])[0]
    e_val = (parsed.get("E") or [""])[0]

    if d_val:
        try:
            iso = d_val.replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso)
            # Zapiet often stores local clock time with Z suffix; preserve calendar date
            out["date"] = dt.strftime("%Y-%m-%d")
            start_hm = dt.strftime("%H:%M")
            if start_hm != "00:00":
                out["time_slot"] = f"{start_hm}-{e_val}" if e_val else start_hm
        except ValueError:
            m_date = re.search(r"(\d{4}-\d{2}-\d{2})", d_val)
            if m_date:
                out["date"] = m_date.group(1)
    return out


def compute_flags(
    items: list[dict[str, Any]],
    raw_item_text: str,
    settings: AppSettings,
) -> tuple[bool, bool, bool, int]:
    """Compute AppSheet parity flags: is_large_order, has_mooncake, has_mooncake_and_cake, total_units."""
    qtys = [int(it.get("quantity") or 0) for it in items]
    total_units = sum(qtys)
    is_large = (
        total_units >= settings.large_order_total_qty
        or any(q >= settings.large_order_single_sku_qty for q in qtys)
    )

    haystack = (
        raw_item_text
        + " "
        + " ".join(f"{it.get('title_en', '')} {it.get('title_zh', '')}" for it in items)
    ).lower()

    has_mooncake = any(kw.lower() in haystack for kw in settings.mooncake_keywords)
    has_other_bakery = any(kw.lower() in haystack for kw in settings.cake_and_bakery_keywords)
    has_mooncake_and_cake = bool(has_mooncake and has_other_bakery)

    return is_large, has_mooncake, has_mooncake_and_cake, total_units


def compute_order_group(pickup_date: str, item_count: int, today_hk: date | None = None) -> str:
    """Exact AppSheet Order Group formula parity."""
    today = today_hk or datetime.now(HK_TZ).date()
    if item_count <= 0:
        return "PENDING"
    if not pickup_date:
        return "PENDING"
    try:
        d = date.fromisoformat(pickup_date[:10])
    except ValueError:
        return "PENDING"
    if d == today:
        return "TODAY"
    if d == today + timedelta(days=1):
        return "TOMORROW"
    if d > today + timedelta(days=1):
        return "PENDING"
    return "FINISHED"


def normalize_payment_status(raw: str | None) -> str:
    text = str(raw or "").strip().upper()
    if text in {"PAID", "PARTIALLY_REFUNDED"}:
        return "PAID"
    if text in {"PENDING", "AUTHORIZED", "PARTIALLY_PAID"}:
        return "PENDING"
    if text in {"REFUNDED", "VOIDED"}:
        return text
    return text or "PENDING"


def normalize_fulfillment_status(raw: str | None, pickup_date: str, today_hk: date | None = None) -> str:
    """Exact AppSheet Fulfillment Status fallback formula parity."""
    text = str(raw or "").strip()
    if text:
        if text.lower() == "on hold" or text.lower() == "on_hold":
            return "On Hold"
        return text.lower()
    today = today_hk or datetime.now(HK_TZ).date()
    if pickup_date:
        try:
            d = date.fromisoformat(pickup_date[:10])
            if d < today:
                return "fulfilled"
        except ValueError:
            pass
    return "unfulfilled"


def normalize_date_str(raw: str | None) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    m = re.search(r"(\d{4})[/-](\d{1,2})[/-](\d{1,2})", text)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return ""


def parse_shopify_webhook_order(
    payload: dict[str, Any],
    settings: AppSettings,
    sku_map: dict[str, dict[str, str]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Parse a live Shopify REST/Webhook order JSON payload into normalized DB records."""
    order_id = str(payload.get("id") or "")
    order_name = str(payload.get("name") or f"#{order_id}")

    # 1. Extract Zapiet note_attributes
    attrs: dict[str, str] = {}
    for pair in payload.get("note_attributes") or []:
        if isinstance(pair, dict) and pair.get("name"):
            attrs[str(pair["name"]).strip()] = str(pair.get("value") or "").strip()

    # 2. Extract Zapiet structured tag (check order tags AND line_item _ZapietId property)
    tag_info = parse_zapiet_tag(payload.get("tags"))
    zapiet_id_from_props = ""
    prop_plates: list[str] = []
    for li in payload.get("line_items") or []:
        for prop in li.get("properties") or []:
            if not isinstance(prop, dict):
                continue
            pname = str(prop.get("name") or "").strip()
            pval = str(prop.get("value") or "").strip()
            if not pname or not pval:
                continue
            if pname == "_ZapietId" and not zapiet_id_from_props:
                zapiet_id_from_props = pval
            elif not pname.startswith("_") and any(
                kw in pname.lower()
                for kw in ("朱古力牌", "賀詞", "生日牌", "greeting", "plate", "message", "card")
            ):
                if pval not in prop_plates:
                    prop_plates.append(pval)

    if not tag_info["raw_tag"] and zapiet_id_from_props:
        prop_zapiet = parse_zapiet_tag(zapiet_id_from_props)
        tag_info["raw_tag"] = prop_zapiet["raw_tag"] or zapiet_id_from_props
        tag_info["method"] = tag_info["method"] or prop_zapiet["method"]
        tag_info["location_id"] = tag_info["location_id"] or prop_zapiet["location_id"]
        tag_info["date"] = tag_info["date"] or prop_zapiet["date"]
        tag_info["time_slot"] = tag_info["time_slot"] or prop_zapiet["time_slot"]

    method = (attrs.get("Checkout-Method") or tag_info["method"] or "pickup").lower()
    if method not in {"pickup", "delivery", "shipping"}:
        method = "delivery" if "delivery" in method else "pickup"

    pickup_date = (
        normalize_date_str(attrs.get("Pickup-Date"))
        or normalize_date_str(attrs.get("Delivery-Date"))
        or normalize_date_str(tag_info["date"])
        or ""
    )

    time_slot = (
        attrs.get("Pickup-Time")
        or attrs.get("Delivery-Time")
        or tag_info["time_slot"]
        or ""
    )

    raw_shop = (
        "Delivery"
        if method == "delivery"
        else (
            attrs.get("Pickup-Location-Company")
            or attrs.get("Pickup-Location-City")
            or attrs.get("Pickup-Location-Id")
            or tag_info["location_id"]
            or ""
        )
    )
    shop = settings.resolve_shop(raw_shop)

    # 3. Line items mapped via SKU table (with fallback lookup by English title)
    en_title_map = {
        v["name_en"].strip().lower(): v["name_zh"]
        for v in sku_map.values()
        if v.get("name_en") and v.get("name_zh")
    }
    items: list[dict[str, Any]] = []
    sku_list: list[str] = []
    item_list: list[str] = []
    qty_list: list[str] = []
    display_lines: list[str] = []

    for li in payload.get("line_items") or []:
        qty = int(li.get("quantity") or 0)
        if qty <= 0:
            continue
        sku = str(li.get("sku") or "").strip().upper()
        title_en = str(li.get("title") or li.get("name") or "").strip()
        mapped = sku_map.get(sku) if sku else None
        title_zh = (
            mapped["name_zh"]
            if mapped and mapped.get("name_zh")
            else en_title_map.get(title_en.lower(), title_en)
        )
        items.append({"sku": sku, "title_en": title_en, "title_zh": title_zh, "quantity": qty})
        sku_list.append(sku)
        item_list.append(title_en)
        qty_list.append(str(qty))
        display_lines.append(f"{title_zh} {qty}")

    # 4. Clean Birthday Plate extraction:
    #    Priority 1: line_item properties ('朱古力牌賀詞 + HK$20.00' etc.)
    #    Priority 2: manual staff order Note (when P013 / Greeting Plate ordered)
    #    Priority 3: clean tag before M= (only when NOT Shopify Flow time/index noise like '15:30 - 16:30, 1:')
    customer_note = str(payload.get("note") or "").strip()
    has_plate_sku = any(it["sku"] == "P013" or "greeting plate" in it["title_en"].lower() for it in items)
    if prop_plates:
        birthday_plate = "\n".join(prop_plates)
    elif has_plate_sku and customer_note:
        birthday_plate = customer_note
    else:
        raw_tag_plate = tag_info["birthday_plate"]
        # Reject Shopify Flow time/slot prefix noise such as "15:30 - 16:30, 1:" or "12:30, 1:"
        if raw_tag_plate and not re.search(r"(^\d{1,2}:\d{2}|\b\d+:)", raw_tag_plate):
            birthday_plate = raw_tag_plate
        else:
            birthday_plate = ""

    raw_item_text = ",".join(item_list)
    is_large, has_mooncake, has_mooncake_and_cake, total_units = compute_flags(items, raw_item_text, settings)

    # 5. Customer & delivery address
    cust = payload.get("customer") or {}
    customer_name = " ".join(
        p for p in [str(cust.get("first_name") or "").strip(), str(cust.get("last_name") or "").strip()] if p
    )
    shipping = payload.get("shipping_address") or {}
    if not customer_name:
        customer_name = str(shipping.get("name") or "").strip()
    customer_phone = normalize_hk_phone(
        payload.get("phone") or cust.get("phone") or shipping.get("phone")
    )
    customer_email = str(payload.get("email") or cust.get("email") or "").strip().lower()
    addr_parts = [
        str(shipping.get(k) or "").strip()
        for k in ("address1", "address2", "city", "province")
        if str(shipping.get(k) or "").strip()
    ]
    delivery_address = ", ".join(addr_parts)

    payment_status = normalize_payment_status(payload.get("financial_status"))
    fulfillment_status = normalize_fulfillment_status(payload.get("fulfillment_status"), pickup_date)
    order_channel = normalize_order_channel(payload.get("source_name"))

    order_record = {
        "shopify_order_id": order_id,
        "order_name": order_name,
        "order_number_int": parse_order_number_int(order_name),
        "pickup_date": pickup_date,
        "time_slot": time_slot,
        "fulfillment_method": method,
        "shop_code": shop.code,
        "shop_label": shop.label,
        "raw_shop": raw_shop,
        "sku_csv": ",".join(sku_list),
        "item_csv": raw_item_text,
        "qty_csv": ",".join(qty_list),
        "item_count": len(items),
        "total_units": total_units,
        "display_items": "\n".join(display_lines),
        "birthday_plate": birthday_plate,
        "customer_note": customer_note,
        "payment_status": payment_status,
        "fulfillment_status": fulfillment_status,
        "is_large_order": is_large,
        "has_mooncake": has_mooncake,
        "has_mooncake_and_cake": has_mooncake_and_cake,
        "customer_name": customer_name,
        "customer_phone": customer_phone,
        "customer_email": customer_email,
        "delivery_address": delivery_address,
        "zapiet_raw_tag": tag_info["raw_tag"],
        "order_channel": order_channel,
        "created_by_staff": "",
        "source": "shopify_webhook",
        "created_at": str(payload.get("created_at") or ""),
    }
    return order_record, items


def normalize_order_channel(source_name: Any) -> str:
    """Normalize Shopify order source_name into canonical channel codes."""
    raw = str(source_name or "").strip().lower()
    if not raw:
        return ""
    if raw in {"web", "online_store", "shopify_online_store", "checkout"}:
        return "online_store"
    if raw == "shopify_draft_order" or "draft" in raw:
        return "draft_order"
    if raw == "pos" or "pos" in raw:
        return "pos"
    return raw[:40]


def parse_zapiet_sync_row(
    row: dict[str, Any],
    settings: AppSettings,
    sku_map: dict[str, dict[str, str]],
) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    """Parse a row from Shopify Order Summary ('Zapiet Sync' tab) into normalized DB records."""
    raw_id = row.get("ID")
    order_name = str(row.get("Order Name") or "").strip()
    if not raw_id and not order_name:
        return None
    order_id = str(int(float(raw_id))) if isinstance(raw_id, (int, float)) else str(raw_id or order_name).strip()

    # Date cell
    raw_date = row.get("Pick-up Date")
    pickup_date = ""
    if isinstance(raw_date, datetime):
        pickup_date = raw_date.strftime("%Y-%m-%d")
    elif isinstance(raw_date, date):
        pickup_date = raw_date.strftime("%Y-%m-%d")
    elif raw_date:
        m = re.search(r"(\d{4}-\d{2}-\d{2})", str(raw_date))
        if m:
            pickup_date = m.group(1)

    tag_info = parse_zapiet_tag(row.get("Tag"))
    if not pickup_date and tag_info["date"]:
        pickup_date = tag_info["date"]

    raw_shop = str(row.get("Shop") or "").strip()
    shop = settings.resolve_shop(raw_shop or tag_info["location_id"])
    method = "delivery" if ("delivery" in raw_shop.lower() or "送貨" in shop.label or tag_info["method"] == "delivery") else "pickup"

    skus = [s.strip().upper() for s in str(row.get("SKU") or "").split(",")]
    titles = [t.strip() for t in str(row.get("Item") or "").split(",")]
    qtys_raw = [q.strip() for q in str(row.get("Quantity") or "").split(",")]

    max_len = max(len(skus), len(titles), len(qtys_raw)) if any([row.get("SKU"), row.get("Item")]) else 0
    items: list[dict[str, Any]] = []
    display_lines: list[str] = []

    for i in range(max_len):
        sku = skus[i] if i < len(skus) else ""
        title_en = titles[i] if i < len(titles) else ""
        q_str = qtys_raw[i] if i < len(qtys_raw) else "0"
        if not sku and not title_en:
            continue
        try:
            qty = int(float(q_str))
        except ValueError:
            qty = 1
        mapped = sku_map.get(sku)
        title_zh = mapped["name_zh"] if mapped and mapped.get("name_zh") else title_en or sku
        items.append({"sku": sku, "title_en": title_en, "title_zh": title_zh, "quantity": qty})
        display_lines.append(f"{title_zh} {qty}")

    customer_note = str(row.get("Note") or "").strip()
    birthday_plate = tag_info["birthday_plate"]
    has_plate_sku = any(it["sku"] == "P013" or "greeting plate" in it["title_en"].lower() for it in items)
    if not birthday_plate and has_plate_sku and customer_note:
        birthday_plate = customer_note

    raw_item_text = str(row.get("Item") or "")
    is_large, has_mooncake, has_mooncake_and_cake, total_units = compute_flags(items, raw_item_text, settings)

    order_record = {
        "shopify_order_id": order_id,
        "order_name": order_name or f"#{order_id}",
        "order_number_int": parse_order_number_int(order_name or order_id),
        "pickup_date": pickup_date,
        "time_slot": tag_info["time_slot"],
        "fulfillment_method": method,
        "shop_code": shop.code,
        "shop_label": shop.label,
        "raw_shop": raw_shop,
        "sku_csv": ",".join(it["sku"] for it in items),
        "item_csv": ",".join(it["title_en"] for it in items),
        "qty_csv": ",".join(str(it["quantity"]) for it in items),
        "item_count": len(items),
        "total_units": total_units,
        "display_items": "\n".join(display_lines),
        "birthday_plate": birthday_plate,
        "customer_note": customer_note,
        "payment_status": normalize_payment_status(row.get("Payment Status")),
        "fulfillment_status": normalize_fulfillment_status(row.get("Fulfillment Status"), pickup_date),
        "is_large_order": is_large,
        "has_mooncake": has_mooncake,
        "has_mooncake_and_cake": has_mooncake_and_cake,
        "customer_name": "",
        "customer_phone": "",
        "customer_email": "",
        "delivery_address": "",
        "zapiet_raw_tag": tag_info["raw_tag"],
        "source": "zapiet_sync_import",
    }
    return order_record, items
