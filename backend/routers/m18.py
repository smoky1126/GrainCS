"""Module 3 API router: M18 Daily Single-Tab CSV Exporter & Upload Checklist."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel

from backend.auth import AuthenticatedUser, get_current_user, require_roles
from backend.config import get_settings
from backend.services.m18_service import (
    build_m18_matrix,
    export_batch_m18_zip,
    export_single_m18_file,
    set_m18_status,
)

router = APIRouter(prefix="/api/m18", tags=["m18"])


def _today_hk_str() -> str:
    tz = ZoneInfo(get_settings().timezone)
    return datetime.now(tz).strftime("%Y-%m-%d")


@router.get("/matrix")
async def get_m18_matrix(
    target_date: str = Query(default=""),
    refresh: bool = Query(default=False),
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    date_str = target_date.strip() or _today_hk_str()
    try:
        return await build_m18_matrix(get_settings(), date_str, refresh=refresh)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"日期格式錯誤：{exc}") from exc


@router.get("/export-csv")
async def download_m18_file(
    target_date: str = Query(...),
    shop: str = Query(...),
    category: str = Query(...),
    fmt: str = Query(default="xlsx"),
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> Response:
    try:
        filename, content, media_type = await export_single_m18_file(
            get_settings(),
            target_date.strip(),
            shop.strip().upper(),
            category.strip().upper(),
            user.email,
            fmt=fmt,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"匯出檔案失敗：{exc}") from exc

    encoded = quote(filename)
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


@router.get("/export-zip")
async def download_m18_zip(
    target_date: str = Query(...),
    shops: str = Query(default=""),
    categories: str = Query(default=""),
    fmt: str = Query(default="xlsx"),
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> Response:
    shop_list = [s.strip().upper() for s in shops.split(",") if s.strip()] or None
    cat_list = [c.strip().upper() for c in categories.split(",") if c.strip()] or None
    zip_name, zip_bytes, count = await export_batch_m18_zip(
        get_settings(),
        target_date.strip(),
        user.email,
        shops=shop_list,
        categories=cat_list,
        fmt=fmt,
    )
    if count == 0:
        raise HTTPException(status_code=404, detail="找不到可匯出的出貨分頁，請先確認 Google Drive 權限或日期")
    encoded = quote(zip_name)
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded}"},
    )


class M18StatusUpdate(BaseModel):
    target_date: str
    shop_code: str
    category: str
    status: str  # pending | downloaded | uploaded


@router.patch("/status")
def patch_m18_status(
    body: M18StatusUpdate,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    clean_status = body.status.strip().lower()
    if clean_status not in {"pending", "downloaded", "uploaded"}:
        raise HTTPException(status_code=400, detail="無效的狀態（僅限 pending / downloaded / uploaded）")
    return set_m18_status(
        body.target_date.strip(),
        body.shop_code.strip().upper(),
        body.category.strip().upper(),
        clean_status,
        user.email,
    )
