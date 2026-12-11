"""FastAPI authentication & RBAC dependencies (Cloudflare Access + local dev fallback)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from fastapi import Depends, HTTPException, Request, status

from backend.access_token import clean_aud, clean_team, email_from_token, token_from
from backend.config import get_settings

VALID_ROLES = {"admin", "cs", "production", "shop"}


@dataclass(frozen=True)
class AuthenticatedUser:
    email: str
    name: str
    role: str
    is_dev_mode: bool = False


def get_current_user(request: Request) -> AuthenticatedUser:
    settings = get_settings()

    if settings.is_server:
        team = clean_team(settings.access_team)
        aud = clean_aud(settings.access_aud)
        if not team or not aud:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Cloudflare Access is not configured on server.",
            )
        token = token_from(request.headers, request.cookies)
        email = email_from_token(token, team=team, aud=aud)
        if not email:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="未登入或授權已過期 (Cloudflare Access)",
            )
        user_cfg = settings.users.get(email)
        if not user_cfg or user_cfg.role not in VALID_ROLES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="沒有權限",
            )
        return AuthenticatedUser(email=user_cfg.email, name=user_cfg.name, role=user_cfg.role, is_dev_mode=False)

    # Local dev mode (GRAINCS_SERVER != 1)
    dev_email = settings.dev_user_email
    user_cfg = settings.users.get(dev_email)
    role = user_cfg.role if user_cfg and user_cfg.role in VALID_ROLES else "admin"
    name = user_cfg.name if user_cfg else "Local Admin"

    # Allow role preview switching in local dev mode ONLY
    preview_role = request.headers.get("X-Dev-Role", "").strip().lower()
    if preview_role in VALID_ROLES:
        role = preview_role

    return AuthenticatedUser(email=dev_email, name=name, role=role, is_dev_mode=True)


def require_roles(*allowed: str) -> Callable[..., AuthenticatedUser]:
    allowed_set = {r.lower() for r in allowed}

    def _checker(user: AuthenticatedUser = Depends(get_current_user)) -> AuthenticatedUser:
        if user.role not in allowed_set:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="沒有權限執行此操作",
            )
        return user

    return _checker
