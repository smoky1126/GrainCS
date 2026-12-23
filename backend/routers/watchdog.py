"""API Router for AI Ops Watchdog & Anomaly Scanner."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.auth import AuthenticatedUser, get_current_user, require_roles
from backend.config import get_settings
from backend.services.ops_watchdog import (
    dismiss_watchdog_finding,
    get_latest_watchdog_report,
    heal_watchdog_finding,
    run_ops_watchdog,
)

router = APIRouter(prefix="/api/watchdog", tags=["watchdog"])


@router.get("/latest")
def get_watchdog_latest(
    _user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    return get_latest_watchdog_report(get_settings())


@router.post("/run")
async def trigger_watchdog_run(
    include_ai: bool = Query(default=True),
    _user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    return await run_ops_watchdog(
        get_settings(),
        trigger_source="manual",
        include_ai=include_ai,
    )


@router.post("/findings/{finding_id}/heal")
async def heal_finding_endpoint(
    finding_id: int,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    try:
        return await heal_watchdog_finding(finding_id, get_settings(), user.email)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"自動修復同步失敗：{exc}") from exc


@router.post("/findings/{finding_id}/dismiss")
def dismiss_finding_endpoint(
    finding_id: int,
    user: AuthenticatedUser = Depends(require_roles("admin", "cs")),
) -> dict[str, Any]:
    try:
        return dismiss_watchdog_finding(finding_id, user.email)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
