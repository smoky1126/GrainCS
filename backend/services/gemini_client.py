"""Unified Gemini 4 Hydrogen client supporting BOTH:
1. Google Cloud Vertex AI (global endpoint) via GCP Service Account — works natively from Hong Kong
   with zero VPN and zero separate API key!
2. Google AI Studio via GEMINI_API_KEY (optional fallback for non-HK regions).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx

from backend.config import ROOT, AppSettings
from backend.services.google_sync import google_service_account_ready

_VERTEX_TOKEN_CACHE: dict[str, Any] = {"token": "", "exp": 0.0, "sa_path": "", "project_id": ""}


def _resolve_sa_path(raw: str) -> Path:
    p = Path(raw).expanduser()
    return p if p.is_absolute() else ROOT / p


def _get_vertex_sa_info(settings: AppSettings) -> tuple[str, str]:
    """Return (access_token, project_id) for Vertex AI using the configured GCP Service Account."""
    now = time.time()
    sa_path = _resolve_sa_path(settings.google_service_account_file)
    sa_str = str(sa_path)
    if (
        _VERTEX_TOKEN_CACHE["token"]
        and _VERTEX_TOKEN_CACHE["sa_path"] == sa_str
        and now < float(_VERTEX_TOKEN_CACHE["exp"]) - 60
    ):
        proj = settings.vertex_project_id or str(_VERTEX_TOKEN_CACHE["project_id"])
        return str(_VERTEX_TOKEN_CACHE["token"]), proj

    sa_data = json.loads(sa_path.read_text(encoding="utf-8"))
    project_id = settings.vertex_project_id or str(sa_data.get("project_id") or "").strip()
    if not project_id:
        raise RuntimeError("Service Account JSON 缺少 project_id，請設定 VERTEX_PROJECT_ID")

    from google.auth.transport.requests import Request as GoogleAuthRequest  # type: ignore
    from google.oauth2 import service_account  # type: ignore

    creds = service_account.Credentials.from_service_account_file(
        sa_str,
        scopes=["https://www.googleapis.com/auth/cloud-platform"],
    )
    creds.refresh(GoogleAuthRequest())
    _VERTEX_TOKEN_CACHE.update(token=creds.token, exp=now + 3300, sa_path=sa_str, project_id=project_id)
    return str(creds.token), project_id


def active_gemini_provider(settings: AppSettings) -> str:
    """Resolve active AI backend: 'vertex', 'aistudio', or 'none'."""
    pref = (settings.ai_provider or "auto").strip().lower()
    has_vertex = bool(settings.vertex_enabled and google_service_account_ready(settings))
    has_key = bool(settings.gemini_api_key)

    if pref == "vertex":
        return "vertex" if google_service_account_ready(settings) else "none"
    if pref == "aistudio":
        return "aistudio" if has_key else "none"
    # Auto: prefer Vertex AI when explicitly enabled, else AI Studio if key is set
    if has_vertex:
        return "vertex"
    if has_key:
        return "aistudio"
    return "none"


def gemini_is_configured(settings: AppSettings) -> bool:
    return active_gemini_provider(settings) != "none"


def gemini_display_label(settings: AppSettings) -> str:
    prov = active_gemini_provider(settings)
    model = settings.gemini_model or "gemini-4-hydrogen"
    if prov == "vertex":
        return f"{model} (Vertex AI)"
    if prov == "aistudio":
        return f"{model} (AI Studio)"
    return ""


async def generate_gemini_content(
    settings: AppSettings,
    *,
    parts: list[dict[str, Any]],
    response_mime_type: str | None = None,
    temperature: float | None = None,
    timeout: float = 30.0,
    model_override: str = "",
) -> tuple[str, str]:
    """Call Gemini 4 Hydrogen (or an explicit model override) via Vertex AI or AI Studio.

    Returns (text_output, engine_label).
    """
    provider = active_gemini_provider(settings)
    if provider == "none":
        raise RuntimeError("尚未啟用 Vertex AI 或設定 GEMINI_API_KEY")

    model_id = (model_override or settings.gemini_model or "gemini-4-hydrogen").strip()
    gen_cfg: dict[str, Any] = {}
    if response_mime_type:
        gen_cfg["responseMimeType"] = response_mime_type
    if temperature is not None:
        gen_cfg["temperature"] = temperature

    body: dict[str, Any] = {
        "contents": [{"role": "user", "parts": parts}],
    }
    if gen_cfg:
        body["generationConfig"] = gen_cfg

    if provider == "vertex":
        token, project_id = _get_vertex_sa_info(settings)
        loc = (settings.vertex_location or "global").strip()
        host = "aiplatform.googleapis.com" if loc == "global" else f"{loc}-aiplatform.googleapis.com"
        url = f"https://{host}/v1/projects/{project_id}/locations/{loc}/publishers/google/models/{model_id}:generateContent"
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.post(url, headers=headers, json=body)
            r.raise_for_status()
            data = r.json()
        text = str(data["candidates"][0]["content"]["parts"][0]["text"]).strip()
        return text, f"{model_id} (Vertex AI)"

    # Google AI Studio fallback
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent?key={settings.gemini_api_key}"
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(url, json=body)
        r.raise_for_status()
        data = r.json()
    text = str(data["candidates"][0]["content"]["parts"][0]["text"]).strip()
    return text, model_id
