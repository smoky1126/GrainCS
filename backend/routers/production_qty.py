"""Module 5 API router: 分店熟包落貨表_v3 Live Editor, Dough Impact & Mom AI Parser."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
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
from backend.services.special_plan_service import (
    build_special_plan_pdf,
    build_special_plan_xlsx,
    compute_special_plan_matrix,
    delete_special_plan,
    list_special_plans,
    save_special_plan,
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


# ---------- Special-Day / Holiday Temporary Production Plans ----------
class SpecialPlanSavePayload(BaseModel):
    id: int | None = None
    title: str = ""
    start_date: str
    end_date: str
    overrides: dict[str, Any] = {}
    day_templates: dict[str, str] = {}
    note: str = ""


class SpecialPlanExportPayload(BaseModel):
    title: str = ""
    start_date: str
    end_date: str
    overrides: dict[str, Any] = {}
    day_templates: dict[str, str] = {}
    note: str = ""
    scope: str = "all"  # "all" | "3f" | shop code (e.g. "WC")


@router.get("/special-plans")
def list_special_plans_endpoint(
    limit: int = Query(default=30, ge=1, le=100),
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    return {"plans": list_special_plans(limit=limit)}


@router.post("/special-plans")
def save_special_plan_endpoint(
    body: SpecialPlanSavePayload,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    try:
        plan = save_special_plan(
            plan_id=body.id,
            title=body.title,
            start_date=body.start_date,
            end_date=body.end_date,
            overrides=body.overrides,
            day_templates=body.day_templates,
            note=body.note,
            actor_email=user.email,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"plan": plan}


@router.delete("/special-plans/{plan_id}")
def delete_special_plan_endpoint(
    plan_id: int,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    try:
        delete_special_plan(plan_id, actor_email=user.email)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True, "deleted_id": plan_id}


@router.post("/special-plans/export-pdf")
async def export_special_plan_pdf_endpoint(
    body: SpecialPlanExportPayload,
    _user: AuthenticatedUser = Depends(get_current_user),
) -> Response:
    settings = get_settings()
    try:
        wb = await load_production_workbook(settings)
        matrix = compute_special_plan_matrix(
            wb,
            start_date=body.start_date,
            end_date=body.end_date,
            overrides=body.overrides,
            day_templates=body.day_templates,
        )
        pdf_bytes = build_special_plan_pdf(
            matrix,
            company_name=settings.company_name,
            title=body.title,
            note=body.note,
            scope=body.scope,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"產生特別日 PDF 失敗：{exc}") from exc

    safe_scope = (body.scope or "all").strip().lower()
    fname = f"special-production-{body.start_date[:10]}-{safe_scope}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{fname}"'},
    )


@router.post("/special-plans/export-xlsx")
async def export_special_plan_xlsx_endpoint(
    body: SpecialPlanExportPayload,
    _user: AuthenticatedUser = Depends(get_current_user),
) -> Response:
    settings = get_settings()
    try:
        wb = await load_production_workbook(settings)
        matrix = compute_special_plan_matrix(
            wb,
            start_date=body.start_date,
            end_date=body.end_date,
            overrides=body.overrides,
            day_templates=body.day_templates,
        )
        xlsx_bytes = build_special_plan_xlsx(
            matrix,
            company_name=settings.company_name,
            title=body.title,
            note=body.note,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"產生特別日 Excel 失敗：{exc}") from exc

    fname = f"special-production-{body.start_date[:10]}-to-{body.end_date[:10]}.xlsx"
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )
