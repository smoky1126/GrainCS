"""Local persistent media cache for WhatsApp (YCloud) & Meta (IG/FB) attachments.

YCloud / Meta CDN signed media URLs expire after a few days (returning 404/403).
This module downloads incoming and echoed media files once to `<data_dir>/media/`,
updates `inbox_messages.attachments_json` to point to `/api/inbox/media/<filename>`,
and safely prunes very old files to protect disk space.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import time
from pathlib import Path
from typing import Any

import httpx

from backend.config import AppSettings
from backend.db import get_conn

SAFE_MEDIA_FILENAME_RE = re.compile(r"^[a-f0-9]{16,64}\.[a-z0-9]{2,6}$")
MAX_MEDIA_BYTES = 25 * 1024 * 1024  # 25 MB safety cap per attachment

_MIME_TO_EXT: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/heic": ".heic",
    "audio/ogg": ".ogg",
    "audio/opus": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/wav": ".wav",
    "audio/webm": ".webm",
    "video/mp4": ".mp4",
    "video/3gpp": ".3gp",
    "video/quicktime": ".mov",
    "video/webm": ".webm",
    "application/pdf": ".pdf",
}


def get_media_dir(settings: AppSettings) -> Path:
    media_dir = settings.db_path.parent / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    return media_dir


def _clean_mime(mime_raw: str) -> str:
    return (mime_raw or "").split(";", 1)[0].strip().lower()


def _pick_extension(mime_raw: str, filename: str = "") -> str:
    base_mime = _clean_mime(mime_raw)
    if base_mime in _MIME_TO_EXT:
        return _MIME_TO_EXT[base_mime]
    if filename and "." in filename:
        ext = "." + filename.rsplit(".", 1)[-1].lower()
        if re.match(r"^\.[a-z0-9]{2,6}$", ext):
            return ext
    guessed = mimetypes.guess_extension(base_mime) if base_mime else None
    if guessed and re.match(r"^\.[a-z0-9]{2,6}$", guessed.lower()):
        return guessed.lower()
    return ".bin"


def resolve_cached_media_path(settings: AppSettings, filename: str) -> Path | None:
    """Validate and resolve a cached media filename inside `<data_dir>/media/`."""
    clean = (filename or "").strip()
    if not SAFE_MEDIA_FILENAME_RE.match(clean):
        return None
    media_dir = get_media_dir(settings).resolve()
    target = (media_dir / clean).resolve()
    if target.parent != media_dir or not target.is_file():
        return None
    return target


def guess_mime_from_filename(filename: str, fallback: str = "application/octet-stream") -> str:
    ext = ("." + filename.rsplit(".", 1)[-1].lower()) if "." in filename else ""
    for m, e in _MIME_TO_EXT.items():
        if e == ext:
            return m
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or fallback


def _is_error_payload(content_type: str, data: bytes) -> bool:
    """Reject XML/HTML error pages accidentally returned with 200 or broken payloads."""
    if not data:
        return True
    ct = _clean_mime(content_type)
    if ct in {"application/xml", "text/xml", "text/html"}:
        return True
    head = data[:64].lstrip()
    if head.startswith((b"<?xml", b"<!DOCTYPE html", b"<html", b"<Error>")):
        return True
    return False


async def _download_remote_media(
    url: str,
    settings: AppSettings,
    client: httpx.AsyncClient,
) -> tuple[bytes | None, str, bool]:
    """Download media bytes. Returns (bytes_or_none, detected_content_type, is_permanently_expired)."""
    headers: dict[str, str] = {}
    if "api.ycloud.com" in url and settings.ycloud_api_key:
        headers["X-API-Key"] = settings.ycloud_api_key
    elif "graph.facebook.com" in url and settings.meta_page_access_token:
        headers["Authorization"] = f"Bearer {settings.meta_page_access_token}"

    try:
        resp = await client.get(url, headers=headers)
    except Exception:
        return None, "", False

    if resp.status_code in {403, 404, 410}:
        # YCloud/Meta permanently returns 404/410 when signed media URL has expired
        return None, "", True
    if resp.status_code != 200:
        return None, "", False

    data = resp.content
    ct = str(resp.headers.get("content-type") or "").strip()
    if len(data) > MAX_MEDIA_BYTES or _is_error_payload(ct, data):
        return None, "", False
    return data, ct, False


async def cache_message_attachments(
    message_id: int,
    settings: AppSettings,
    client: httpx.AsyncClient | None = None,
) -> dict[str, int]:
    """Download and locally cache any remote attachments on `inbox_messages.id = message_id`."""
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT m.id, m.attachments_json, t.channel
            FROM inbox_messages m
            JOIN inbox_threads t ON t.id = m.thread_id
            WHERE m.id = ?
            """,
            (message_id,),
        ).fetchone()
    if not row:
        return {"cached": 0, "expired": 0, "skipped": 0}

    try:
        atts = json.loads(row["attachments_json"] or "[]")
    except Exception:
        return {"cached": 0, "expired": 0, "skipped": 0}
    if not isinstance(atts, list) or not atts:
        return {"cached": 0, "expired": 0, "skipped": 0}

    channel = str(row["channel"] or "whatsapp")
    media_dir = get_media_dir(settings)
    changed = False
    cached_n = 0
    expired_n = 0
    skipped_n = 0

    own_client = client is None
    http = client or httpx.AsyncClient(timeout=20.0, follow_redirects=True)
    try:
        for att in atts:
            if not isinstance(att, dict):
                continue
            # Already cached locally and file exists on disk?
            existing_cf = str(att.get("cached_file") or "").strip()
            if existing_cf and resolve_cached_media_path(settings, existing_cf):
                expected_url = f"/api/inbox/media/{existing_cf}"
                if att.get("url") != expected_url:
                    att["url"] = expected_url
                    changed = True
                skipped_n += 1
                continue

            if att.get("expired"):
                skipped_n += 1
                continue

            remote_url = str(att.get("source_url") or att.get("url") or "").strip()
            if not remote_url.startswith(("http://", "https://")):
                skipped_n += 1
                continue

            data, resp_ct, is_expired = await _download_remote_media(remote_url, settings, http)
            if is_expired:
                att["expired"] = True
                changed = True
                expired_n += 1
                continue
            if not data:
                skipped_n += 1
                continue

            best_mime = str(att.get("mime_type") or "").strip()
            if resp_ct and (
                not best_mime
                or best_mime.endswith("/jpeg") and _clean_mime(resp_ct) != "image/jpeg"
                or _clean_mime(best_mime) in {"application/octet-stream", "file/*", "audio/jpeg", "video/jpeg", "document/jpeg"}
            ):
                best_mime = resp_ct
            elif not best_mime:
                best_mime = "application/octet-stream"

            ext = _pick_extension(best_mime, str(att.get("filename") or ""))
            key_seed = f"{channel}:{att.get('media_id') or remote_url}"
            digest = hashlib.sha256(key_seed.encode("utf-8")).hexdigest()[:32]
            fname = f"{digest}{ext}"
            target = media_dir / fname
            tmp_target = media_dir / f".{fname}.{os.getpid()}.tmp"
            tmp_target.write_bytes(data)
            os.replace(tmp_target, target)

            att["source_url"] = remote_url
            att["cached_file"] = fname
            att["url"] = f"/api/inbox/media/{fname}"
            att["mime_type"] = best_mime
            att["size"] = len(data)
            att["expired"] = False
            # Clean generic filename extension for clearer UI display
            fn = str(att.get("filename") or "").strip()
            if not fn or "." not in fn:
                att["filename"] = f"{fn or f'{channel}_media'}{ext}"
            changed = True
            cached_n += 1
    finally:
        if own_client:
            await http.aclose()

    if changed:
        with get_conn() as conn:
            conn.execute(
                "UPDATE inbox_messages SET attachments_json = ? WHERE id = ?",
                (json.dumps(atts, ensure_ascii=False), message_id),
            )
    return {"cached": cached_n, "expired": expired_n, "skipped": skipped_n}


async def backfill_recent_remote_media(
    settings: AppSettings,
    limit: int = 120,
) -> dict[str, int]:
    """Download and cache all still-valid remote attachment URLs in recent messages."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id
            FROM inbox_messages
            WHERE attachments_json LIKE '%http%'
              AND attachments_json NOT LIKE '%"cached_file":%'
              AND attachments_json NOT LIKE '%"expired": true%'
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    totals = {"checked": len(rows), "cached": 0, "expired": 0, "skipped": 0}
    if not rows:
        return totals

    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
        for r in rows:
            res = await cache_message_attachments(int(r["id"]), settings, client=client)
            totals["cached"] += res["cached"]
            totals["expired"] += res["expired"]
            totals["skipped"] += res["skipped"]
    return totals


def prune_old_media(
    settings: AppSettings,
    *,
    max_age_days: int = 120,
    max_total_mb: int = 600,
) -> int:
    """Prune cached media files older than max_age_days or beyond max_total_mb (oldest first)."""
    media_dir = get_media_dir(settings)
    now = time.time()
    cutoff = now - (max_age_days * 86400)
    deleted = 0
    files: list[tuple[float, int, Path]] = []

    for p in media_dir.iterdir():
        if not p.is_file() or not SAFE_MEDIA_FILENAME_RE.match(p.name):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        if st.st_mtime < cutoff:
            try:
                p.unlink()
                deleted += 1
            except OSError:
                pass
        else:
            files.append((st.st_mtime, st.st_size, p))

    max_bytes = max_total_mb * 1024 * 1024
    total_bytes = sum(sz for _, sz, _ in files)
    if total_bytes > max_bytes:
        files.sort(key=lambda x: x[0])  # oldest first
        for _, sz, p in files:
            if total_bytes <= max_bytes:
                break
            try:
                p.unlink()
                total_bytes -= sz
                deleted += 1
            except OSError:
                pass
    return deleted
