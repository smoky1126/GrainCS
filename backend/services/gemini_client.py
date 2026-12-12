"""Unified Gemini 4 client supporting BOTH:
1. Google Cloud Vertex AI (global endpoint via existing GCP Service Account — works natively from Hong Kong with ZERO VPN!)
2. Google AI Studio (GEMINI_API_KEY fallback)
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx

from backend.config import ROOT, AppSettings

_VERTEX_TOKEN_CACHE: dict[str, Any] = {"token": "", "exp": 0.0, "sa_path": "", "project_id": ""}


def _resolve_sa_path(raw: str) -> Path:
    p = Path(raw).expanduser()
    return p if p.is_absolute() else ROOT / p


def _read_sa_project_id(settings: AppSettings) -> tuple[Path | None, str]:
    raw = settings.google_service_account_file
    if not raw:
        return None, ""
    p = _resolve_sa_path(raw)
    if not p.is_file():
        return None, ""
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if data.get("client_email") and data.get("private_key") and data.get("project_id"):
            return p, str(data["project_id"]).strip()
    except Exception:
        pass
    return None, ""


def gemini_backend_status(settings: AppSettings) -> dict[str, Any]:
    """Return active Gemini backend ('vertex_ai' | 'ai_studio' | 'none') and readiness."""
    model = settings.gemini_model or "gemini-4-hydrogen"
    if settings.gemini_api_key:
        return {"ready": True, "provider": "ai_studio", "model": model}
    sa_path, project_id = _read_sa_project_id(settings)
    if sa_path and project_id:
        return {"ready": True, "provider": "vertex_ai", "model": model, "project_id": project_id}
    return {"ready": False, "provider": "none", "model": model}


def _get_vertex_access_token(sa_path: Path, project_id: str) -> str:
    now = time.time()
    key = str(sa_path)
    if (
        _VERTEX_TOKEN_CACHE["token"]
        and _VERTEX_TOKEN_CACHE["sa_path"] == key
        and now < float(_VERTEX_TOKEN_CACHE["exp"]) - 60
    ):
        return str(_VERTEX_TOKEN_CACHE["token"])

    from google.auth.transport.requests import Request as GoogleAuthRequest  # type: ignore
    from google.oauth2 import service_account  # type: ignore

    creds = service_account.Credentials.from_service_account_file(
        key,
        scopes=["https://www.googleapis.com/auth/cloud-platform"],
    )
    creds.refresh(GoogleAuthRequest())
    _VERTEX_TOKEN_CACHE.update(token=creds.token, exp=now + 3300, sa_path=key, project_id=project_id)
    return str(creds.token)


async def generate_content(
    settings: AppSettings,
    *,
    parts: list[dict[str, Any]],
    temperature: float = 0.2,
    response_mime_type: str | None = None,
    timeout_sec: float = 25.0,
) -> tuple[str, str]:
    """Call Gemini 4 via Vertex AI (global endpoint) or AI Studio, returning (text, engine_label)."""
    model_id = settings.gemini_model or "gemini-4-hydrogen"
    gen_cfg: dict[str, Any] = {"temperature": temperature}
    if response_mime_type:
        gen_cfg["responseMimeType"] = response_mime_type

    # Normalize parts for Vertex AI / AI Studio compatibility
    payload = {
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": gen_cfg,
    }

    # 1. Prefer Google AI Studio if an explicit GEMINI_API_KEY was provided
    if settings.gemini_api_key:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent?key={settings.gemini_api_key}"
        async with httpx.AsyncClient(timeout=timeout_sec) as client:
            r = await client.post(url, json=payload)
            r.raise_for_status()
            data = r.json()
        text = str(data["candidates"][0]["content"]["parts"][0]["text"]).strip()
        return text, f"{model_id} (AI Studio)"

    # 2. Otherwise use Vertex AI Global endpoint via existing GCP Service Account (works natively in HK!)
    sa_path, project_id = _read_sa_project_id(settings)
    if not sa_path or not project_id:
        raise RuntimeError("尚未設定 Vertex AI Service Account 或 GEMINI_API_KEY")

    token = _get_vertex_access_token(sa_path, project_id)
    # Vertex AI expects camelCase inlineData when sending images
    vertex_parts = []
    for part in parts:
        if "inline_data" in part:
            id_obj = part["inline_data"]
            vertex_parts.append(
                {
                    "inlineData": {
                        "mimeType": id_obj.get("mime_type") or id_obj.get("mimeType"),
                        "data": id_obj.get("data"),
                    }
                }
            )
        else:
            vertex_parts.append(part)
    vertex_payload = {
        "contents": [{"role": "user", "parts": vertex_parts}],
        "generationConfig": gen_cfg,
    }
    url = (
        f"https://aiplatform.googleapis.com/v1/projects/{project_id}"
        f"/locations/global/publishers/google/models/{model_id}:generateContent"
    )
    async with httpx.AsyncClient(timeout=timeout_sec) as client:
        r = await client.post(
            url,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
            json=vertex_payload,
        )
        r.raise_for_status()
        data = r.json()
    text = str(data["candidates"][0]["content"]["parts"][0]["text"]).strip()
    return text, f"{model_id} (Vertex AI)"
