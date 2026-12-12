"""Module 4 API router: Production Forecast Studio."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel

from backend.auth import AuthenticatedUser, get_current_user, require_roles
from backend.config import get_settings
from backend.services.forecast_service import (
    build_forecast_workbook_bytes,
    compute_shop_forecast,
    delete_forecast_rule,
    ingest_xlsx_bytes_to_cache,
    list_cached_months,
    list_forecast_rules,
    save_forecast_to_drive,
    sync_selected_months,
    upsert_forecast_rule,
)
from backend.services.m18_service import M18_CATEGORIES, M18_SHOPS
from backend.services.production_qty_service import get_shop_current_targets_map

router = APIRouter(prefix="/api/forecast", tags=["forecast"])


class MonthSpec(BaseModel):
    year: int
    month: int


class ForecastRunPayload(BaseModel):
    shops: list[str]
    category: str = "BREAD"
    months: list[MonthSpec]
    exclude_dates: list[str] = []
    buffer_pct: float = 0.10
    sell_out_buffer: float = 0.15
    sync_from_drive: bool = True
    force_refresh: bool = False
    compare_production_sheet: bool = True


class ForecastRulePayload(BaseModel):
    rule_type: str
    source_match: str
    target_skus: list[str] = []
    multiplier: float = 1.0
    enabled: bool = True
    note: str = ""


@router.get("/meta")
def get_forecast_meta(_user: AuthenticatedUser = Depends(get_current_user)) -> dict[str, Any]:
    settings = get_settings()
    now_hk = datetime.now(ZoneInfo(settings.timezone))
    return {
        "shops": [{"code": s["code"], "label": s["label"]} for s in M18_SHOPS],
        "categories": [{"code": c["code"], "label": c["label"]} for c in M18_CATEGORIES],
        "cached_months": list_cached_months(),
        "rules": list_forecast_rules(),
        "default_year": now_hk.year,
        "default_month": now_hk.month,
        "drive_upload_ready": bool(settings.prediction_output_folder_id),
    }


@router.post("/run")
async def run_forecast(
    body: ForecastRunPayload,
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    settings = get_settings()
    shops = [s.strip().upper() for s in body.shops if s.strip()]
    if not shops:
        raise HTTPException(status_code=400, detail="請至少選擇一間分店")
    if not body.months:
        raise HTTPException(status_code=400, detail="請至少選擇一個月份")
    months = [(m.year, m.month) for m in body.months]
    category = body.category.strip().upper()

    sync_results: list[dict[str, Any]] = []
    if body.sync_from_drive:
        sync_results = await sync_selected_months(
            settings, shops, category, months, force=body.force_refresh
        )

    # Optionally fetch current 分店熟包落貨表_v3 quantities for side-by-side comparison
    targets_by_shop: dict[str, dict[str, dict[str, float]]] = {}
    if body.compare_production_sheet and category == "BREAD":
        try:
            targets_by_shop = await get_shop_current_targets_map(settings)
        except Exception:
            targets_by_shop = {}

    cutoff = datetime.now(ZoneInfo(settings.timezone)).date()
    rules = list_forecast_rules()
    results: list[dict[str, Any]] = []
    for shop_code in shops:
        results.append(
            compute_shop_forecast(
                shop_code=shop_code,
                category=category,
                months=months,
                exclude_dates=body.exclude_dates,
                buffer_pct=body.buffer_pct,
                sell_out_buffer=body.sell_out_buffer,
                cutoff_date=cutoff,
                rules=rules,
                current_targets_by_sku=targets_by_shop.get(shop_code),
            )
        )

    return {
        "category": category,
        "sync_results": sync_results,
        "results": results,
        "cached_months": list_cached_months(),
    }


class ForecastExportPayload(BaseModel):
    shop_code: str
    category: str = "BREAD"
    months: list[MonthSpec]
    exclude_dates: list[str] = []
    buffer_pct: float = 0.10
    sell_out_buffer: float = 0.15
    save_to_drive: bool = False


@router.post("/export-xlsx")
async def export_forecast_xlsx(
    body: ForecastExportPayload,
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
):
    settings = get_settings()
    months = [(m.year, m.month) for m in body.months]
    cutoff = datetime.now(ZoneInfo(settings.timezone)).date()
    res = compute_shop_forecast(
        shop_code=body.shop_code,
        category=body.category,
        months=months,
        exclude_dates=body.exclude_dates,
        buffer_pct=body.buffer_pct,
        sell_out_buffer=body.sell_out_buffer,
        cutoff_date=cutoff,
    )
    if res["days_count"] == 0:
        raise HTTPException(status_code=400, detail="找不到可供匯出的快取銷售資料，請先執行計算或匯入月報")

    xlsx_bytes = build_forecast_workbook_bytes(res)
    if body.save_to_drive:
        try:
            uploaded = await save_forecast_to_drive(settings, body.shop_code, body.category, xlsx_bytes)
            return {"uploaded": True, "file": uploaded}
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"上傳至 Google Drive 失敗：{exc}") from exc

    today_str = cutoff.strftime("%Y-%m-%d")
    filename = f"{body.shop_code.upper()}_Weekly_{body.category.upper()}_Production_Guide_{today_str}.xlsx"
    encoded = quote(filename)
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@router.post("/import-xlsx")
async def import_forecast_xlsx(
    shop_code: str = Form(...),
    category: str = Form("BREAD"),
    year: int = Form(...),
    month: int = Form(...),
    file: UploadFile = File(...),
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="檔案內容為空")
    try:
        res = ingest_xlsx_bytes_to_cache(
            shop_code=shop_code,
            category=category,
            year=year,
            month=month,
            xlsx_bytes=content,
            source_name=file.filename or "upload.xlsx",
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"解析 Excel 失敗：{exc}") from exc
    return {"imported": res, "cached_months": list_cached_months()}


@router.get("/rules")
def get_rules(_user: AuthenticatedUser = Depends(get_current_user)) -> dict[str, Any]:
    return {"rules": list_forecast_rules()}


@router.put("/rules")
def save_rule(
    body: ForecastRulePayload,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    try:
        rule = upsert_forecast_rule(
            rule_type=body.rule_type,
            source_match=body.source_match,
            target_skus=body.target_skus,
            multiplier=body.multiplier,
            enabled=body.enabled,
            note=body.note,
            actor_email=user.email,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"rule": rule, "rules": list_forecast_rules()}


@router.delete("/rules/{rule_id}")
def remove_rule(
    rule_id: int,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    try:
        delete_forecast_rule(rule_id, user.email)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"deleted": rule_id, "rules": list_forecast_rules()}
