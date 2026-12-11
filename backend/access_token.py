"""Cloudflare Access RS256 JWT verification (zero external JWT library)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import threading
import time
import urllib.request
from typing import Any, Callable
from urllib.parse import urlsplit

_SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")
_LOCK = threading.Lock()
_KEYS: dict[str, Any] = {"url": "", "at": 0.0, "keys": {}, "forced": 0.0}
_WARNED = {"certs": False}


def clean_team(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    for prefix in ("https://", "http://"):
        if text.startswith(prefix):
            text = text[len(prefix):]
    text = text.strip("/")
    if re.fullmatch(r"[a-z0-9-]+\.cloudflareaccess\.com", text):
        return text
    return ""


def clean_aud(raw: Any) -> str:
    text = str(raw or "").strip()
    if re.fullmatch(r"[A-Za-z0-9]{32,128}", text):
        return text
    return ""


def clear_key_cache() -> None:
    with _LOCK:
        _KEYS.update(url="", at=0.0, keys={}, forced=0.0)
        _WARNED["certs"] = False


def token_from(headers: Any, cookies: Any) -> str:
    """Extract Cloudflare Access JWT from header or cookie."""
    for name in ("cf-access-jwt-assertion", "Cf-Access-Jwt-Assertion"):
        found = _one(headers, name)
        if found.count(".") == 2:
            return found
    for name in ("CF_Authorization", "cf_authorization"):
        found = _one(cookies, name)
        if found.count(".") == 2:
            return found
    return ""


def email_from_token(
    token: str,
    *,
    team: str,
    aud: str,
    now: float | None = None,
    fetch: Callable[[str], dict[str, Any]] | None = None,
) -> str:
    """Return verified email from a Cloudflare Access RS256 JWT, or empty string."""
    team = clean_team(team)
    aud = clean_aud(aud)
    if not team or not aud:
        return ""
    parts = _parts(token)
    if parts is None:
        return ""
    header, payload_raw, signature = parts
    if header.get("alg") != "RS256" or header.get("crit"):
        return ""
    kid = str(header.get("kid") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", kid):
        return ""
    url = f"https://{team}/cdn-cgi/access/certs"
    moment = time.time() if now is None else float(now)
    keys = _keys_for(url, fetch or _fetch_certs, moment, force=False)
    if kid not in keys:
        keys = _keys_for(url, fetch or _fetch_certs, moment, force=True)
    if kid not in keys:
        return ""
    signing = token.strip().rsplit(".", 1)[0].encode("ascii")
    modulus, exponent = keys[kid]
    if not _signature_ok(signing, signature, modulus, exponent):
        return ""
    if not isinstance(payload_raw, dict):
        return ""
    if not _claims_ok(payload_raw, team, aud, moment):
        return ""
    email = str(payload_raw.get("email") or "").strip().lower()
    if not re.fullmatch(r"[^@\s]{1,64}@[^@\s]{1,190}", email):
        return ""
    return email


def _one(source: Any, name: str) -> str:
    if source is None:
        return ""
    try:
        value = source.get(name, "")
    except Exception:
        try:
            value = source[name]
        except Exception:
            return ""
    return str(value or "").strip().strip('"')


def _parts(token: str):
    text = str(token or "").strip()
    if not text.isascii() or text.count(".") != 2 or len(text) > 12000:
        return None
    try:
        header = json.loads(_b64(text.split(".", 1)[0]))
        payload = json.loads(_b64(text.split(".")[1]))
        signature = _b64(text.rsplit(".", 1)[1])
    except (ValueError, json.JSONDecodeError, UnicodeError):
        return None
    if not isinstance(header, dict):
        return None
    return header, payload, signature


def _b64(segment: str) -> bytes:
    padded = segment + "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _claims_ok(payload: dict[str, Any], team: str, aud: str, now: float) -> bool:
    if payload.get("iss") != f"https://{team}":
        return False
    audience = payload.get("aud")
    if isinstance(audience, str):
        audience = [audience]
    if not isinstance(audience, list) or aud not in audience:
        return False
    exp = payload.get("exp")
    nbf = payload.get("nbf", payload.get("iat", now))
    if isinstance(exp, bool) or isinstance(nbf, bool):
        return False
    if not isinstance(exp, (int, float)) or not isinstance(nbf, (int, float)):
        return False
    if now > float(exp) + 60 or now + 60 < float(nbf):
        return False
    return True


def _keys_for(url: str, fetch: Callable[[str], dict[str, Any]], now: float, force: bool) -> dict[str, tuple[int, int]]:
    with _LOCK:
        same = _KEYS["url"] == url
        fresh = same and _KEYS["keys"] and now - _KEYS["at"] < 3600
        if fresh and not force:
            return dict(_KEYS["keys"])
        if same and now - _KEYS["at"] < 30 and not force:
            return dict(_KEYS["keys"])
        if force and same and _KEYS["keys"] and now - _KEYS.get("forced", 0.0) < 30:
            return dict(_KEYS["keys"])
    payload = None
    try:
        payload = fetch(url)
    except Exception:
        if not _WARNED["certs"]:
            _WARNED["certs"] = True
            print("GRAINCS_ACCESS certs unavailable", flush=True)
    parsed = _parse_keys(payload) if isinstance(payload, dict) else {}
    with _LOCK:
        if parsed:
            update: dict[str, Any] = {"url": url, "at": now, "keys": parsed}
            if force:
                update["forced"] = now
            _KEYS.update(update)
            return dict(parsed)
        if _KEYS["url"] == url and _KEYS["keys"]:
            _KEYS["at"] = now
            return dict(_KEYS["keys"])
        _KEYS.update(url=url, at=now, keys={})
        return {}


def _parse_keys(payload: dict[str, Any]) -> dict[str, tuple[int, int]]:
    found: dict[str, tuple[int, int]] = {}
    for item in payload.get("keys") or []:
        if not isinstance(item, dict) or item.get("kty") != "RSA":
            continue
        kid = str(item.get("kid") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", kid):
            continue
        try:
            modulus = int.from_bytes(_b64(str(item.get("n") or "")), "big")
            exponent = int.from_bytes(_b64(str(item.get("e") or "")), "big")
        except (ValueError, UnicodeError):
            continue
        if modulus.bit_length() < 2048 or exponent < 3 or exponent.bit_length() > 32:
            continue
        found[kid] = (modulus, exponent)
    return found


def _fetch_certs(url: str) -> dict[str, Any]:
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or parts.path != "/cdn-cgi/access/certs":
        raise ValueError("unexpected certs address")
    if not re.fullmatch(r"[a-z0-9-]+\.cloudflareaccess\.com", host):
        raise ValueError("unexpected certs address")
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "GrainCS"})
    with urllib.request.urlopen(request, timeout=5) as response:
        body = response.read(1_000_001)
    if len(body) > 1_000_000:
        raise ValueError("certs response is too large")
    return json.loads(body.decode("utf-8"))


def _signature_ok(signing: bytes, signature: bytes, modulus: int, exponent: int) -> bool:
    size = (modulus.bit_length() + 7) // 8
    if len(signature) != size or exponent < 3 or exponent % 2 == 0:
        return False
    value = int.from_bytes(signature, "big")
    if value <= 0 or value >= modulus:
        return False
    encoded = pow(value, exponent, modulus).to_bytes(size, "big")
    if len(encoded) < 11 or not encoded.startswith(b"\x00\x01"):
        return False
    rest = encoded[2:]
    marker = rest.find(b"\x00")
    if marker < 8 or rest[:marker] != b"\xff" * marker:
        return False
    digest_info = rest[marker + 1:]
    if not digest_info.startswith(_SHA256_PREFIX) or len(digest_info) != len(_SHA256_PREFIX) + 32:
        return False
    signed = digest_info[len(_SHA256_PREFIX):]
    return hmac.compare_digest(signed, hashlib.sha256(signing).digest())
