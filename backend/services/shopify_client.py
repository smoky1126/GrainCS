"""Shopify Admin API client supporting both 2026 Dev Dashboard (client_credentials auto-refresh)
and legacy static Admin API tokens.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from backend.config import AppSettings

SHOPIFY_API_VERSION = "2025-01"
_TOKEN_CACHE: dict[str, Any] = {"token": "", "exp": 0.0, "domain": ""}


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

    async def fetch_active_products(self, limit: int = 250) -> list[dict[str, Any]]:
        if not self.is_configured:
            return []
        headers = await self._headers()
        params = {"status": "active", "limit": min(limit, 250)}
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.get(f"{self._base_url()}/products.json", headers=headers, params=params)
            resp.raise_for_status()
            return list(resp.json().get("products") or [])

    def admin_order_url(self, shopify_order_id: str) -> str:
        if not self.domain or not shopify_order_id:
            return ""
        return f"https://{self.domain}/admin/orders/{shopify_order_id}"
