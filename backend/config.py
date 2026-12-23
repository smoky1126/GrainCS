"""Configuration loader for GrainCS (reads uncommitted company.toml + env)."""

from __future__ import annotations

import os
import platform
import tomllib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env", override=False)


@dataclass(frozen=True)
class ShopConfig:
    code: str
    label: str
    color: str
    gcal_color_id: str = "1"
    aliases: tuple[str, ...] = ()


@dataclass(frozen=True)
class UserConfig:
    email: str
    name: str
    role: str


@dataclass(frozen=True)
class AppSettings:
    company_name: str
    short_name: str
    instruction_source_label: str
    logo_path: str
    timezone: str
    shopify_store_domain: str
    is_server: bool
    db_path: Path
    dev_user_email: str
    access_team: str
    access_aud: str
    large_order_total_qty: int
    large_order_single_sku_qty: int
    mooncake_keywords: tuple[str, ...]
    cake_and_bakery_keywords: tuple[str, ...]
    shops: dict[str, ShopConfig] = field(default_factory=dict)
    users: dict[str, UserConfig] = field(default_factory=dict)
    shopify_admin_token: str = ""
    shopify_client_id: str = ""
    shopify_client_secret: str = ""
    shopify_webhook_secret: str = ""
    zapiet_api_key: str = ""
    google_service_account_file: str = ""
    order_summary_sheet_id: str = ""
    order_summary_tab: str = "Zapiet Sync"
    auto_mirror_sheet: bool = False
    production_qty_sheet_id: str = ""
    shipping_root_folder_id: str = ""
    prediction_output_folder_id: str = ""
    calendar_id: str = ""
    m18_portal_url: str = ""
    ai_provider: str = "auto"
    vertex_enabled: bool = False
    vertex_project_id: str = ""
    vertex_location: str = "global"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-hydrogen"
    watchdog_gemini_model: str = ""
    cs_quick_reply_sheet_id: str = ""
    gmail_cs_mailboxes: tuple[str, ...] = ()
    gmail_oauth_client_file: str = ""
    gmail_token_file: str = ""
    meta_verify_token: str = ""
    meta_app_secret: str = ""
    meta_page_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_access_token: str = ""
    ycloud_api_key: str = ""
    ycloud_webhook_secret: str = ""
    ycloud_whatsapp_from: str = ""

    def resolve_shop(self, raw_value: str | None) -> ShopConfig:
        text = str(raw_value or "").strip()
        lower = text.lower()
        for shop in self.shops.values():
            if lower == shop.code.lower() or lower == shop.label.lower():
                return shop
            for alias in shop.aliases:
                if lower == alias.lower():
                    return shop
        for shop in self.shops.values():
            for alias in shop.aliases:
                if alias and alias.lower() in lower:
                    return shop
        if text:
            return ShopConfig(code=text.upper()[:12], label=text, color="stone")
        return ShopConfig(code="UNASSIGNED", label="未分配", color="stone")


def _load_toml() -> dict[str, Any]:
    explicit = os.environ.get("GRAINCS_CONFIG", "").strip()
    candidates = []
    if explicit:
        p = Path(explicit)
        candidates.append(p if p.is_absolute() else ROOT / p)
    candidates.extend([ROOT / "company.toml", ROOT / "company.example.toml"])
    for path in candidates:
        if path.is_file():
            return tomllib.loads(path.read_text(encoding="utf-8"))
    return {}


def _resolve_db_path(server_cfg: dict[str, Any]) -> Path:
    override = os.environ.get("GRAINCS_DB", "").strip()
    if override:
        return Path(override).expanduser()
    is_win = platform.system() == "Windows"
    raw = str(server_cfg.get("db_path_windows" if is_win else "db_path_linux") or "").strip()
    if not raw:
        raw = "local_data/graincs.db" if is_win else "~/.local/share/graincs/graincs.db"
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = ROOT / path
    return path


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    data = _load_toml()
    company = data.get("company") or {}
    server = data.get("server") or {}
    access = data.get("access") or {}
    orders = data.get("orders") or {}
    google = data.get("google") or {}
    inbox = data.get("inbox") or {}

    shops: dict[str, ShopConfig] = {}
    for code, raw in (data.get("shops") or {}).items():
        if not isinstance(raw, dict):
            continue
        code_up = str(code).strip().upper()
        shops[code_up] = ShopConfig(
            code=code_up,
            label=str(raw.get("label") or code_up),
            color=str(raw.get("color") or "stone"),
            gcal_color_id=str(raw.get("gcal_color_id") or "1"),
            aliases=tuple(str(a) for a in (raw.get("aliases") or [])),
        )

    users: dict[str, UserConfig] = {}
    for email, raw in (data.get("users") or {}).items():
        if not isinstance(raw, dict):
            continue
        clean = str(email).strip().lower()
        users[clean] = UserConfig(
            email=clean,
            name=str(raw.get("name") or clean.split("@")[0]),
            role=str(raw.get("role") or "none").strip().lower(),
        )

    is_server = os.environ.get("GRAINCS_SERVER") == "1"
    access_team = os.environ.get("GRAINCS_ACCESS_TEAM") or str(access.get("team") or "")
    access_aud = os.environ.get("GRAINCS_ACCESS_AUD") or str(access.get("aud") or "")
    if access_aud.startswith("REPLACE_"):
        access_aud = ""

    shopify_domain = os.environ.get("SHOPIFY_STORE_DOMAIN") or str(company.get("shopify_store_domain") or "")

    return AppSettings(
        company_name=str(company.get("name") or "CS Portal"),
        short_name=str(company.get("short_name") or "CS Portal"),
        instruction_source_label=str(company.get("instruction_source_label") or "管理層").strip(),
        logo_path=str(company.get("logo_path") or "").strip(),
        timezone=str(company.get("timezone") or "Asia/Hong_Kong"),
        shopify_store_domain=shopify_domain.strip(),
        is_server=is_server,
        db_path=_resolve_db_path(server),
        dev_user_email=str(server.get("dev_user_email") or "admin@example.com").strip().lower(),
        access_team=access_team.strip(),
        access_aud=access_aud.strip(),
        large_order_total_qty=int(orders.get("large_order_total_qty") or 30),
        large_order_single_sku_qty=int(orders.get("large_order_single_sku_qty") or 15),
        mooncake_keywords=tuple(orders.get("mooncake_keywords") or ["Mooncake"]),
        cake_and_bakery_keywords=tuple(
            orders.get("cake_and_bakery_keywords")
            or [
                "Tart", "2-3lbs", "1lb", "Milk", "Cookie", "Paris", "Opera",
                "Fig", "Rum", "Walnut", "Canelé", "Scone", "Cookies",
                "10 pieces", "Sourdough", "Wheat", "20", "Cheesecake",
            ]
        ),
        shops=shops,
        users=users,
        shopify_admin_token=os.environ.get("SHOPIFY_ADMIN_TOKEN", "").strip(),
        shopify_client_id=os.environ.get("SHOPIFY_CLIENT_ID", "").strip(),
        shopify_client_secret=os.environ.get("SHOPIFY_CLIENT_SECRET", "").strip(),
        shopify_webhook_secret=(
            os.environ.get("SHOPIFY_WEBHOOK_SECRET", "").strip()
            or os.environ.get("SHOPIFY_CLIENT_SECRET", "").strip()
        ),
        zapiet_api_key=os.environ.get("ZAPIET_API_KEY", "").strip(),
        google_service_account_file=(
            os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE", "").strip()
            or str(google.get("service_account_json") or "").strip()
        ),
        order_summary_sheet_id=str(google.get("order_summary_sheet_id") or "").strip(),
        order_summary_tab=str(google.get("order_summary_tab") or "Zapiet Sync").strip(),
        auto_mirror_sheet=os.environ.get("AUTO_MIRROR_SHEET", "0").strip() == "1",
        production_qty_sheet_id=str(google.get("production_qty_sheet_id") or "").strip(),
        shipping_root_folder_id=str(google.get("shipping_root_folder_id") or "").strip(),
        prediction_output_folder_id=str(google.get("prediction_output_folder_id") or "").strip(),
        calendar_id=str(google.get("calendar_id") or "").strip(),
        m18_portal_url=str((data.get("m18") or {}).get("portal_url") or "").strip(),
        ai_provider=(
            os.environ.get("AI_PROVIDER", "").strip()
            or str((data.get("ai") or {}).get("provider") or "auto").strip()
        ),
        vertex_enabled=(
            os.environ.get("VERTEX_AI_ENABLED", "").strip() == "1"
            or bool((data.get("ai") or {}).get("vertex_enabled", False))
        ),
        vertex_project_id=(
            os.environ.get("VERTEX_PROJECT_ID", "").strip()
            or str((data.get("ai") or {}).get("vertex_project_id") or "").strip()
        ),
        vertex_location=(
            os.environ.get("VERTEX_LOCATION", "").strip()
            or str((data.get("ai") or {}).get("vertex_location") or "global").strip()
        ),
        gemini_api_key=os.environ.get("GEMINI_API_KEY", "").strip(),
        gemini_model=(
            os.environ.get("GEMINI_MODEL", "").strip()
            or str((data.get("ai") or {}).get("gemini_model") or "gemini-4-hydrogen").strip()
        ),
        watchdog_gemini_model=(
            os.environ.get("WATCHDOG_GEMINI_MODEL", "").strip()
            or str((data.get("ai") or {}).get("watchdog_gemini_model") or "").strip()
        ),
        cs_quick_reply_sheet_id=str(google.get("cs_quick_reply_sheet_id") or "").strip(),
        gmail_cs_mailboxes=tuple(
            str(m).strip().lower() for m in (inbox.get("gmail_cs_mailboxes") or []) if str(m).strip()
        ),
        gmail_oauth_client_file=(
            os.environ.get("GMAIL_OAUTH_CLIENT_FILE", "").strip()
            or str(inbox.get("gmail_oauth_client_file") or "").strip()
        ),
        gmail_token_file=(
            os.environ.get("GMAIL_TOKEN_FILE", "").strip()
            or str(inbox.get("gmail_token_file") or "local_data/gmail_token.json").strip()
        ),
        meta_verify_token=os.environ.get("META_VERIFY_TOKEN", "").strip(),
        meta_app_secret=os.environ.get("META_APP_SECRET", "").strip(),
        meta_page_access_token=os.environ.get("META_PAGE_ACCESS_TOKEN", "").strip(),
        whatsapp_phone_number_id=os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "").strip(),
        whatsapp_access_token=os.environ.get("WHATSAPP_ACCESS_TOKEN", "").strip(),
        ycloud_api_key=os.environ.get("YCLOUD_API_KEY", "").strip(),
        ycloud_webhook_secret=os.environ.get("YCLOUD_WEBHOOK_SECRET", "").strip(),
        ycloud_whatsapp_from=(
            os.environ.get("YCLOUD_WHATSAPP_FROM", "").strip()
            or str(inbox.get("ycloud_whatsapp_from") or "").strip()
        ),
    )


def clear_settings_cache() -> None:
    get_settings.cache_clear()
