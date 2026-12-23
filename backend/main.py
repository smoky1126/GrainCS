"""GrainCS FastAPI entrypoint — serves API, HMAC webhooks, and compiled React PWA."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.config import ROOT, get_settings
from backend.db import init_db
from backend.routers import (
    forecast as forecast_router,
    inbox as inbox_router,
    m18 as m18_router,
    orders,
    production_qty as production_qty_router,
    settings as settings_router,
    watchdog as watchdog_router,
    webhooks,
)

DIST_DIR = ROOT / "frontend" / "dist"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="GrainCS Portal API",
    version="0.4.0",
    lifespan=lifespan,
)

# Allow local Vite HMR during development only
if not get_settings().is_server:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

app.include_router(webhooks.router)
app.include_router(orders.router)
app.include_router(inbox_router.router)
app.include_router(m18_router.router)
app.include_router(forecast_router.router)
app.include_router(production_qty_router.router)
app.include_router(settings_router.router)
app.include_router(watchdog_router.router)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


if (DIST_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=str(DIST_DIR / "assets")), name="assets")


@app.get("/{full_path:path}")
def serve_spa(full_path: str):
    if full_path.startswith(("api/", "webhooks/")):
        raise HTTPException(status_code=404, detail="Not found")
    if DIST_DIR.is_dir():
        candidate = (DIST_DIR / full_path).resolve()
        if full_path and candidate.is_file() and str(candidate).startswith(str(DIST_DIR.resolve())):
            return FileResponse(str(candidate))
        index_html = DIST_DIR / "index.html"
        if index_html.is_file():
            return FileResponse(str(index_html))
    return {"service": "GrainCS", "status": "Frontend not built yet. Run npm run build in frontend/."}
