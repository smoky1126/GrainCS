"""Module 5 API router: 分店熟包落貨表_v3 Live Editor, Dough Impact & Mom AI Parser."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from backend.auth import AuthenticatedUser, get_current_user, require_roles
from backend.config import get_settings
from backend.services.gemini_client import gemini_display_label, gemini_is_configured
from backend.services.production_qty_service import (
    apply_production_edits,
    list_qty_audit_batches,
    load_production_workbook,
    parse_mom_instruction,
    undo_production_batch,
    validate_and_preview_edits,
)

router = APIRouter(prefix="/api/production-qty", tags=["production-qty"])


@router.get("/sheet")
async def get_production_sheet(
    refresh: bool = Query(default=False),
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    settings = get_settings()
    try:
        wb = await load_production_workbook(settings, force_refresh=refresh)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"讀取分店熟包落貨表失敗：{exc}") from exc
    return {
        **wb,
        "gemini_ready": gemini_is_configured(settings),
        "gemini_model": gemini_display_label(settings) or settings.gemini_model,
    }


class ProposedCellEdit(BaseModel):
    sheet_tab: str
    cell_a1: str
    new_value: float | int | str | None = None
    reason: str = ""


class PreviewEditsPayload(BaseModel):
    edits: list[ProposedCellEdit]


@router.post("/preview")
async def preview_production_edits(
    body: PreviewEditsPayload,
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    settings = get_settings()
    wb = await load_production_workbook(settings)
    return validate_and_preview_edits(wb, [e.model_dump() for e in body.edits])


class ParseInstructionPayload(BaseModel):
    instruction: str
    default_shop: str | None = None


@router.post("/parse-instruction")
async def parse_instruction_endpoint(
    body: ParseInstructionPayload,
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    settings = get_settings()
    try:
        wb = await load_production_workbook(settings)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"讀取分店熟包落貨表失敗：{exc}") from exc
    return await parse_mom_instruction(
        settings,
        wb,
        body.instruction,
        default_shop=body.default_shop,
    )


class ApplyEditsPayload(BaseModel):
    edits: list[ProposedCellEdit]
    instruction_note: str = ""


@router.post("/apply")
async def apply_production_edits_endpoint(
    body: ApplyEditsPayload,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    settings = get_settings()
    try:
        return await apply_production_edits(
            settings,
            [e.model_dump() for e in body.edits],
            actor_email=user.email,
            instruction_note=body.instruction_note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"寫入 Google Sheet 失敗：{exc}") from exc


@router.post("/undo/{batch_id}")
async def undo_production_batch_endpoint(
    batch_id: str,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    settings = get_settings()
    try:
        return await undo_production_batch(settings, batch_id.strip(), actor_email=user.email)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"還原失敗：{exc}") from exc


@router.get("/audit")
def get_qty_audit_history(
    limit: int = Query(default=30, ge=1, le=100),
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    return {"batches": list_qty_audit_batches(limit=limit)}
