"""Refuse a git commit that contains private words or private files."""

import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

BLOCKED_SUFFIXES = {
    ".xlsx", ".xls", ".csv", ".docx", ".pdf", ".db", ".sqlite",
    ".jpg", ".jpeg", ".png", ".webp", ".ico", ".gsheet",
}

BLOCKED_EXACT = {
    "company.toml",
    ".env",
    ".env.local",
    "rclone.conf",
    "secrets.toml",
}

SKIP_CONTENT_SCAN = {
    "company.example.toml",
    ".env.example",
    "tools/check_private.py",
    "frontend/package-lock.json",
}


def load_privacy_words() -> list[str]:
    cfg_path = ROOT / "company.toml"
    if not cfg_path.is_file():
        return []
    try:
        data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    words: set[str] = set()
    company = data.get("company") or {}
    for key in ("name", "shopify_store_domain"):
        val = str(company.get(key) or "").strip()
        if len(val) >= 3:
            words.add(val)
    for w in company.get("privacy_words") or []:
        w = str(w or "").strip()
        if len(w) >= 3:
            words.add(w)
    access = data.get("access") or {}
    for key in ("team", "aud"):
        val = str(access.get(key) or "").strip()
        if len(val) >= 8 and not val.startswith("REPLACE_"):
            words.add(val)
    for email in (data.get("users") or {}).keys():
        if "@" in str(email):
            words.add(str(email).strip())
    return sorted(words)


def staged_files() -> list[str] | None:
    res = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        print(res.stderr.strip() or "git diff failed")
        return None
    return [line.strip().replace("\\", "/") for line in res.stdout.splitlines() if line.strip()]


def main() -> int:
    files = staged_files()
    if files is None:
        return 1
    words = load_privacy_words()
    failed = False

    for rel in files:
        if rel in BLOCKED_EXACT or rel.endswith(".env") or "service-account" in rel.lower():
            print(f"[BLOCKED] private config file staged: {rel}")
            failed = True
            continue
        path = ROOT / rel
        if not path.is_file():
            continue
        if path.suffix.lower() in BLOCKED_SUFFIXES:
            print(f"[BLOCKED] private file type staged: {rel}")
            failed = True
            continue
        if rel in SKIP_CONTENT_SCAN:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        lower_text = text.lower()
        for word in words:
            if word.lower() in lower_text:
                print(f"[BLOCKED] {rel} contains a private word from company.toml")
                failed = True
                break

    if failed:
        print("Commit blocked by tools/check_private.py. Keep company data in company.toml / .env.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
