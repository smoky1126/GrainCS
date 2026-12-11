# GrainCS — Customer Service & Bakery Operations Portal

FastAPI + SQLite (WAL + FTS5) + React/Vite PWA operations portal designed for single-VM deployment behind Cloudflare Tunnel & Cloudflare Access.

## Public Code / Private Config
- All company names, emails, shop mappings, Google Sheet IDs, and API credentials live in uncommitted `company.toml` and `.env` (see `company.example.toml` and `.env.example`).
- `tools/check_private.py` runs as a pre-commit check to prevent private words or operational files from entering Git.

## Local Development (Windows)
```powershell
.\.venv\Scripts\uvicorn backend.main:app --reload --port 8081
```
Frontend dev server (optional HMR):
```powershell
cd frontend
npm.cmd run dev
```
Production build served by FastAPI:
```powershell
cd frontend
npm.cmd run build
```
