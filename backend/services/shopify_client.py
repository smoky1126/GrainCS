"""Shopify Admin API client supporting both 2026 Dev Dashboard (client_credentials auto-refresh)
and legacy static Admin API tokens.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs

import httpx

from backend.config import AppSettings

SHOPIFY_API_VERSION = "2025-01"
_TOKEN_CACHE: dict[str, Any] = {"token": "", "exp": 0.0, "domain": ""}
_ZAPIET_TAG_RE = re.compile(r"M=[A-Za-z]&[^\s,]+")


class ShopifyClient:
    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self.domain = settings.shopify_store_domain
        self.static_token = settings.shopify_admin_token
        self.client_id = settings.shopify_client_id
        self.client_secret = settings.shopify_client_secret

    @property
    def is_configured(self) -> bool:
        has_oauth = bool(self.client_id and self.client_secret)
        return bool(self.domain and (self.static_token or has_oauth))

    def _base_url(self) -> str:
        return f"https://{self.domain}/admin/api/{SHOPIFY_API_VERSION}"

    async def get_access_token(self) -> str:
        if self.static_token:
            return self.static_token
        if not (self.client_id and self.client_secret and self.domain):
            raise RuntimeError("Shopify credentials not configured.")

        now = time.time()
        if (
            _TOKEN_CACHE["token"]
            and _TOKEN_CACHE["domain"] == self.domain
            and now < float(_TOKEN_CACHE["exp"]) - 300
        ):
            return str(_TOKEN_CACHE["token"])

        token_url = f"https://{self.domain}/admin/oauth/access_token"
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(
                token_url,
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "grant_type": "client_credentials",
                },
                headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
            )
            resp.raise_for_status()
            payload = resp.json()
            token = str(payload["access_token"])
            expires_in = int(payload.get("expires_in") or 86400)
            _TOKEN_CACHE.update(token=token, exp=now + expires_in, domain=self.domain)
            return token

    async def _headers(self) -> dict[str, str]:
        token = await self.get_access_token()
        return {
            "X-Shopify-Access-Token": token,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    async def fetch_recent_orders(self, minutes_back: int = 60, limit: int = 100) -> list[dict[str, Any]]:
        if not self.is_configured:
            return []
        since = (datetime.now(timezone.utc) - timedelta(minutes=minutes_back)).isoformat()
        params = {
            "status": "any",
            "updated_at_min": since,
            "limit": min(limit, 250),
        }
        headers = await self._headers()
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(f"{self._base_url()}/orders.json", headers=headers, params=params)
            resp.raise_for_status()
            return list(resp.json().get("orders") or [])

    async def update_order_note(self, shopify_order_id: str, note: str) -> dict[str, Any]:
        if not self.is_configured:
            raise RuntimeError("Shopify Admin API credentials are not configured yet.")
        payload = {"order": {"id": int(shopify_order_id), "note": note}}
        headers = await self._headers()
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.put(
                f"{self._base_url()}/orders/{shopify_order_id}.json",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            return dict(resp.json().get("order") or {})

    def _resolve_zapiet_location_for_order(self, order: dict[str, Any]) -> tuple[str, str]:
        """Resolve (zapiet_location_id, clean_company_name) for the order's target shop."""
        from backend.db import get_conn

        shop_code = str(order.get("shop_code") or "").strip().upper()
        shop_label = str(order.get("shop_label") or "").strip()
        raw_shop = str(order.get("raw_shop") or "").strip()
        shop_cfg = self.settings.resolve_shop(shop_code or shop_label or raw_shop)

        loc_id = ""
        clean_company = ""
        for alias in shop_cfg.aliases:
            a = str(alias or "").strip()
            if not a:
                continue
            if a.isdigit() and not loc_id:
                loc_id = a
            elif not a.isdigit() and not clean_company and len(a) >= 2:
                clean_company = a

        # Fallback: learn the exact Zapiet L=<id> for this shop_code from existing synced orders
        if not loc_id and shop_cfg.code and shop_cfg.code not in {"UNASSIGNED", "DELIVERY"}:
            try:
                with get_conn() as conn:
                    rows = conn.execute(
                        """
                        SELECT zapiet_raw_tag
                        FROM orders
                        WHERE shop_code = ? AND zapiet_raw_tag LIKE '%L=%'
                        ORDER BY order_number_int DESC
                        LIMIT 15
                        """,
                        (shop_cfg.code,),
                    ).fetchall()
                counts: dict[str, int] = {}
                for r in rows:
                    m = re.search(r"(?:^|&)L=(\d+)", str(r["zapiet_raw_tag"] or ""))
                    if m:
                        lid = m.group(1)
                        counts[lid] = counts.get(lid, 0) + 1
                if counts:
                    loc_id = max(counts.items(), key=lambda kv: kv[1])[0]
            except Exception:
                pass

        if not clean_company:
            # Strip numbered/Chinese prefix if raw_shop was set to e.g. "3.WC自取"
            clean_company = raw_shop if raw_shop and not re.match(r"^\d+\.", raw_shop) else (shop_cfg.code or shop_label)
        return loc_id, clean_company

    async def sync_order_edits_to_shopify(self, order: dict[str, Any]) -> dict[str, Any]:
        """Push CS order edits (note, Zapiet tags, note_attributes) back to Shopify Admin API
        so Shopify & Zapiet stay aligned with GrainCS as the master controller.
        Preserves unrelated existing tags and note_attributes.
        """
        oid = str(order.get("shopify_order_id") or "").strip()
        if not self.is_configured or not oid.isdigit():
            return {"synced": False, "status": "not_configured"}

        headers = await self._headers()
        url = f"{self._base_url()}/orders/{oid}.json"
        async with httpx.AsyncClient(timeout=20.0) as client:
            get_resp = await client.get(url, headers=headers, params={"fields": "id,note,tags,note_attributes"})
            if not get_resp.is_success:
                return {
                    "synced": False,
                    "status": "error",
                    "detail": f"讀取 Shopify 訂單失敗 (HTTP {get_resp.status_code})",
                }
            live = get_resp.json().get("order") or {}
            live_tags_str = str(live.get("tags") or "")
            live_attrs = list(live.get("note_attributes") or [])

            # 1. Rebuild tags: preserve unrelated non-Zapiet tags, update Zapiet tag + birthday plate
            pickup_date = str(order.get("pickup_date") or "").strip()[:10]
            time_slot = str(order.get("time_slot") or "").strip()
            method = str(order.get("fulfillment_method") or "pickup").strip().lower()
            m_code = "D" if method == "delivery" else "P"
            plate = str(order.get("birthday_plate") or "").strip()
            raw_z_tag = str(order.get("zapiet_raw_tag") or "").strip()

            # Resolve target shop's Zapiet Location ID & clean English company name
            target_loc_id, target_company = self._resolve_zapiet_location_for_order(order)

            # Update Zapiet tag (M=, L=, D=, E=) using the NEW shop's location ID when available
            existing_z_match = _ZAPIET_TAG_RE.search(live_tags_str) or _ZAPIET_TAG_RE.search(raw_z_tag)
            z_params: list[tuple[str, str]] = []
            if existing_z_match:
                parsed_z = parse_qs(existing_z_match.group(0), keep_blank_values=True)
                old_loc_id = (parsed_z.get("L") or [""])[0]
                loc_id = target_loc_id or old_loc_id
                old_d = (parsed_z.get("D") or [""])[0]
                old_e = (parsed_z.get("E") or [""])[0]
                start_hm = ""
                end_hm = ""
                if time_slot and "-" in time_slot:
                    p1, p2 = [x.strip() for x in time_slot.split("-", 1)]
                    if re.match(r"^\d{2}:\d{2}$", p1):
                        start_hm = p1
                    if re.match(r"^\d{2}:\d{2}$", p2):
                        end_hm = p2
                elif re.match(r"^\d{2}:\d{2}$", time_slot):
                    start_hm = time_slot
                if not start_hm and "T" in old_d:
                    m_hm = re.search(r"T(\d{2}:\d{2})", old_d)
                    start_hm = m_hm.group(1) if m_hm else "00:00"
                start_hm = start_hm or "00:00"
                end_hm = end_hm or old_e

                z_params.append(("M", m_code))
                if loc_id:
                    z_params.append(("L", loc_id))
                if pickup_date:
                    z_params.append(("D", f"{pickup_date}T{start_hm}:00Z"))
                if end_hm:
                    z_params.append(("E", end_hm))
            elif pickup_date:
                start_hm = "00:00"
                end_hm = ""
                if time_slot and "-" in time_slot:
                    p1, p2 = [x.strip() for x in time_slot.split("-", 1)]
                    if re.match(r"^\d{2}:\d{2}$", p1):
                        start_hm = p1
                    if re.match(r"^\d{2}:\d{2}$", p2):
                        end_hm = p2
                z_params = [("M", m_code)]
                if target_loc_id:
                    z_params.append(("L", target_loc_id))
                z_params.append(("D", f"{pickup_date}T{start_hm}:00Z"))
                if end_hm:
                    z_params.append(("E", end_hm))

            new_z_tag = "&".join(f"{k}={v}" for k, v in z_params) if z_params else ""

            # Filter out old Zapiet tag and old birthday-plate tag immediately preceding M=
            existing_tag_parts = [t.strip() for t in live_tags_str.split(",") if t.strip()]
            old_plate_tag = ""
            for idx, t in enumerate(existing_tag_parts):
                if _ZAPIET_TAG_RE.search(t) and idx > 0:
                    old_plate_tag = existing_tag_parts[idx - 1]
                    break

            kept_other_tags: list[str] = []
            for t in existing_tag_parts:
                if _ZAPIET_TAG_RE.search(t):
                    continue
                if old_plate_tag and t == old_plate_tag:
                    continue
                if plate and t == plate:
                    continue
                kept_other_tags.append(t)

            final_tag_parts: list[str] = []
            if plate:
                final_tag_parts.append(plate)
            if new_z_tag:
                final_tag_parts.append(new_z_tag)
            final_tag_parts.extend(kept_other_tags)
            final_tags = ",".join(final_tag_parts)

            # 2. Merge Zapiet note_attributes cleanly
            attr_map: dict[str, str] = {}
            attr_order: list[str] = []
            for a in live_attrs:
                if isinstance(a, dict) and a.get("name"):
                    k = str(a["name"])
                    if k not in attr_map:
                        attr_order.append(k)
                    attr_map[k] = str(a.get("value") or "")

            def _set_attr(k: str, v: str) -> None:
                if not v:
                    return
                if k not in attr_map:
                    attr_order.append(k)
                attr_map[k] = v

            _set_attr("Checkout-Method", method)
            if method == "delivery":
                _set_attr("Delivery-Date", pickup_date)
                if time_slot:
                    _set_attr("Delivery-Time", time_slot)
                for stale_k in ("Pickup-Date", "Pickup-Time", "Pickup-Location-Company", "Pickup-Location-Id"):
                    attr_map.pop(stale_k, None)
                    if stale_k in attr_order:
                        attr_order.remove(stale_k)
            else:
                _set_attr("Pickup-Date", pickup_date)
                if time_slot:
                    _set_attr("Pickup-Time", time_slot)
                if target_company:
                    _set_attr("Pickup-Location-Company", target_company)
                if target_loc_id:
                    _set_attr("Pickup-Location-Id", target_loc_id)
                for stale_k in ("Delivery-Date", "Delivery-Time"):
                    attr_map.pop(stale_k, None)
                    if stale_k in attr_order:
                        attr_order.remove(stale_k)

            merged_attrs = [{"name": k, "value": attr_map[k]} for k in attr_order]

            put_payload = {
                "order": {
                    "id": int(oid),
                    "note": str(order.get("customer_note") or ""),
                    "tags": final_tags,
                    "note_attributes": merged_attrs,
                }
            }
            put_resp = await client.put(url, headers=headers, json=put_payload)
            if put_resp.is_success:
                return {"synced": True, "status": "updated"}
            if put_resp.status_code in {401, 403}:
                return {
                    "synced": False,
                    "status": "missing_write_scope",
                    "detail": "Shopify App 缺少 write_orders 權限（Sheet 已同步，如需反向寫入 Shopify 請在 Shopify App 開啟 write_orders）",
                }
            return {
                "synced": False,
                "status": "error",
                "detail": f"Shopify 寫入失敗 (HTTP {put_resp.status_code}): {put_resp.text[:160]}",
            }

    async def fetch_active_products(self, limit: int = 250) -> list[dict[str, Any]]:
        if not self.is_configured:
            return []
        headers = await self._headers()
        params = {"status": "active", "limit": min(limit, 250)}
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.get(f"{self._base_url()}/products.json", headers=headers, params=params)
            resp.raise_for_status()
            return list(resp.json().get("products") or [])

    async def fetch_order_events(self, shopify_order_id: str, limit: int = 25) -> list[dict[str, Any]]:
        """Fetch Shopify's native Order Timeline events (includes staff names & Zapiet/app actions)."""
        oid = str(shopify_order_id or "").strip()
        if not self.is_configured or not oid.isdigit():
            return []
        try:
            headers = await self._headers()
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.get(
                    f"{self._base_url()}/orders/{oid}/events.json",
                    headers=headers,
                    params={"limit": min(limit, 50)},
                )
                if not resp.is_success:
                    return []
                raw_events = resp.json().get("events") or []
        except Exception:
            return []

        cleaned: list[dict[str, Any]] = []
        for ev in raw_events:
            if not isinstance(ev, dict):
                continue
            raw_msg = str(ev.get("message") or ev.get("description") or "").strip()
            plain_msg = re.sub(r"<[^>]+>", "", raw_msg).strip()
            author = str(ev.get("author") or "Shopify").strip()
            cleaned.append(
                {
                    "id": f"shopify_ev_{ev.get('id')}",
                    "created_at": str(ev.get("created_at") or ""),
                    "author": author,
                    "message": plain_msg,
                    "verb": str(ev.get("verb") or ""),
                }
            )
        return cleaned

    async def fetch_order_creator_name(self, shopify_order_id: str) -> str:
        """Resolve the Shopify staff member who created a Draft or POS order from its earliest timeline event."""
        events = await self.fetch_order_events(shopify_order_id, limit=25)
        return extract_order_creator_from_events(events)

    def admin_order_url(self, shopify_order_id: str) -> str:
        if not self.domain or not shopify_order_id:
            return ""
        return f"https://{self.domain}/admin/orders/{shopify_order_id}"


def _is_human_staff_author(author: str) -> bool:
    clean = str(author or "").strip()
    if not clean:
        return False
    low = clean.lower()
    if low in {"shopify", "system", "online store", "api", "zapiet", "shopify flow", "flow", "checkout"}:
        return False
    if any(tok in low for tok in ("zapiet", "shopify", "webhook", "flow", "zapier", "graincs")):
        return False
    return True


def extract_order_creator_from_events(events: list[dict[str, Any]]) -> str:
    """Pick the creating staff name from Shopify Order Timeline events (earliest creation event first)."""
    if not events:
        return ""
    ordered = sorted(events, key=lambda e: str(e.get("created_at") or ""))

    # Priority 1: Explicit creation / draft-conversion event
    for ev in ordered:
        author = str(ev.get("author") or "").strip()
        msg = str(ev.get("message") or "").strip()
        verb = str(ev.get("verb") or "").strip().lower()
        msg_low = msg.lower()
        is_creation_ev = (
            verb in {"placed", "created", "confirmed"}
            or "created this order" in msg_low
            or "from draft order" in msg_low
            or "placed this order" in msg_low
        )
        if not is_creation_ev:
            continue
        if _is_human_staff_author(author):
            return author[:60]
        m = re.match(r"^([^<>]{2,48}?)\s+(?:created|placed)\s+this\s+order", msg, flags=re.IGNORECASE)
        if m and _is_human_staff_author(m.group(1)):
            return m.group(1).strip()[:60]

    # Priority 2: Earliest human staff event on the order (e.g. Draft order creator who marked paid)
    for ev in ordered:
        author = str(ev.get("author") or "").strip()
        if _is_human_staff_author(author):
            return author[:60]
    return ""


async def enrich_missing_order_creators(
    settings: AppSettings,
    order_ids: list[str] | None = None,
    limit: int = 15,
) -> int:
    """Populate orders.created_by_staff for Draft/POS orders missing a creator name."""
    from backend.db import get_conn

    client = ShopifyClient(settings)
    if not client.is_configured:
        return 0

    with get_conn() as conn:
        if order_ids:
            clean_ids = [str(x).strip() for x in order_ids if str(x).strip()]
            if not clean_ids:
                return 0
            placeholders = ",".join("?" for _ in clean_ids)
            rows = conn.execute(
                f"""
                SELECT shopify_order_id
                FROM orders
                WHERE shopify_order_id IN ({placeholders})
                  AND order_channel IN ('draft_order', 'pos')
                  AND created_by_staff = ''
                LIMIT ?
                """,
                [*clean_ids, limit],
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT shopify_order_id
                FROM orders
                WHERE order_channel IN ('draft_order', 'pos')
                  AND created_by_staff = ''
                ORDER BY order_number_int DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

    target_ids = [str(r["shopify_order_id"]) for r in rows]
    updated = 0
    for oid in target_ids:
        try:
            creator = await client.fetch_order_creator_name(oid)
            if creator:
                with get_conn() as conn:
                    conn.execute(
                        "UPDATE orders SET created_by_staff = ? WHERE shopify_order_id = ? AND created_by_staff = ''",
                        (creator, oid),
                    )
                updated += 1
        except Exception:
            continue
    return updated
