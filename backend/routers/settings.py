"""Settings, user profile, SKU dictionary, and audit log endpoints."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from backend.auth import AuthenticatedUser, get_current_user, require_roles
from backend.config import ROOT, AppSettings, get_settings
from backend.db import get_conn, log_audit, upsert_sku
from backend.services.gemini_client import gemini_is_configured
from backend.services.gmail_service import gmail_connected
from backend.services.google_sync import google_service_account_ready
from backend.services.shopify_client import ShopifyClient
from backend.services.ycloud_service import ycloud_is_configured

router = APIRouter(prefix="/api", tags=["settings"])


def _resolve_logo_file(settings: AppSettings) -> Path | None:
    candidates: list[Path] = []
    if settings.logo_path:
        p = Path(settings.logo_path).expanduser()
        candidates.append(p if p.is_absolute() else ROOT / p)
    for ext in ("png", "jpg", "jpeg", "webp", "svg"):
        candidates.append(ROOT / "local_data" / f"logo.{ext}")
    for c in candidates:
        if c.is_file():
            return c
    return None


@router.get("/brand/logo")
def get_brand_logo(_user: AuthenticatedUser = Depends(get_current_user)):
    logo_file = _resolve_logo_file(get_settings())
    if not logo_file:
        raise HTTPException(status_code=404, detail="未設定公司標誌")
    return FileResponse(str(logo_file), headers={"Cache-Control": "private, no-cache"})


@router.get("/me")
def get_me(user: AuthenticatedUser = Depends(get_current_user)) -> dict[str, Any]:
    settings = get_settings()
    shopify = ShopifyClient(settings)
    google_ready = google_service_account_ready(settings)
    logo_file = _resolve_logo_file(settings)
    has_logo = logo_file is not None
    logo_version = str(int(logo_file.stat().st_mtime)) if logo_file else ""
    return {
        "user": {
            "email": user.email,
            "name": user.name,
            "role": user.role,
            "is_dev_mode": user.is_dev_mode,
        },
        "company": {
            "name": settings.company_name,
            "short_name": settings.short_name,
            "instruction_source_label": settings.instruction_source_label,
            "timezone": settings.timezone,
            "shopify_store_domain": settings.shopify_store_domain,
            "has_logo": has_logo,
            "logo_version": logo_version,
        },
        "shops": [
            {
                "code": s.code,
                "label": s.label,
                "color": s.color,
            }
            for s in settings.shops.values()
        ],
        "integrations": {
            "shopify_admin": shopify.is_configured,
            "shopify_webhook": bool(settings.shopify_webhook_secret),
            "appsheet_sheet_mirror": bool(google_ready and settings.order_summary_sheet_id),
            "google_calendar": bool(google_ready and settings.calendar_id),
            "zapiet_api": bool(settings.zapiet_api_key),
            "shipping_drive": bool(google_ready and settings.shipping_root_folder_id),
            "production_qty_sheet": bool(google_ready and settings.production_qty_sheet_id),
            "gemini_ai": gemini_is_configured(settings),
            "gmail_inbox": gmail_connected(settings),
            "meta_inbox": bool(settings.meta_page_access_token),
            "whatsapp_inbox": bool(
                ycloud_is_configured(settings)
                or (settings.whatsapp_phone_number_id and settings.whatsapp_access_token)
            ),
        },
    }


@router.get("/settings/skus")
def list_skus(_user: AuthenticatedUser = Depends(get_current_user)) -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT sku, name_en, name_zh, category, updated_at FROM skus ORDER BY sku ASC"
        ).fetchall()
    return {"skus": [dict(r) for r in rows]}


class SkuUpsertPayload(BaseModel):
    sku: str
    name_en: str = ""
    name_zh: str = ""
    category: str = ""


@router.put("/settings/skus")
def save_sku(
    body: SkuUpsertPayload,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    sku = body.sku.strip().upper()
    if not sku:
        raise HTTPException(status_code=400, detail="SKU 不能為空")
    with get_conn() as conn:
        old = conn.execute("SELECT sku, name_en, name_zh, category FROM skus WHERE sku = ?", (sku,)).fetchone()
        upsert_sku(conn, sku, body.name_en, body.name_zh, body.category)
        log_audit(
            conn,
            actor_email=user.email,
            action="sku_upsert",
            target_type="sku",
            target_id=sku,
            before=dict(old) if old else {},
            after=body.model_dump(),
        )
        saved = conn.execute(
            "SELECT sku, name_en, name_zh, category, updated_at FROM skus WHERE sku = ?", (sku,)
        ).fetchone()
    return {"sku": dict(saved)}


@router.delete("/settings/skus/{sku}")
def delete_sku(
    sku: str,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    clean = sku.strip().upper()
    with get_conn() as conn:
        old = conn.execute("SELECT sku, name_en, name_zh, category FROM skus WHERE sku = ?", (clean,)).fetchone()
        if not old:
            raise HTTPException(status_code=404, detail="找不到此 SKU")
        conn.execute("DELETE FROM skus WHERE sku = ?", (clean,))
        log_audit(
            conn,
            actor_email=user.email,
            action="sku_delete",
            target_type="sku",
            target_id=clean,
            before=dict(old),
            after={},
        )
    return {"deleted": clean}


@router.get("/settings/audit")
def list_audit_logs(
    limit: int = 50,
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, actor_email, action, target_type, target_id, before_json, after_json, created_at FROM audit_log ORDER BY id DESC LIMIT ?",
            (min(limit, 200),),
        ).fetchall()
    return {"logs": [dict(r) for r in rows]}


@router.get("/settings/sync-logs")
def list_sync_logs(
    limit: int = 30,
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, job_name, status, records_processed, detail, created_at FROM sync_log ORDER BY id DESC LIMIT ?",
            (min(limit, 100),),
        ).fetchall()
    return {"logs": [dict(r) for r in rows]}
