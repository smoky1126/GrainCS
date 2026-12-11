#!/usr/bin/env bash
set -euo pipefail

# Daily safe SQLite WAL snapshot with 30-day retention
DB_PATH="${GRAINCS_DB:-$HOME/.local/share/graincs/graincs.db}"
BACKUP_ROOT="${GRAINCS_BACKUP_DIR:-$HOME/.local/share/graincs/backups}"
STAMP="$(date +%Y-%m-%d)"
DEST_DIR="${BACKUP_ROOT}/${STAMP}"

mkdir -p "$DEST_DIR"
if [ -f "$DB_PATH" ]; then
  python3 -c "import sqlite3, sys; src=sqlite3.connect(sys.argv[1]); dst=sqlite3.connect(sys.argv[2]); src.backup(dst); dst.close(); src.close()" \
    "$DB_PATH" "${DEST_DIR}/graincs.db"
fi

find "$BACKUP_ROOT" -mindepth 1 -maxdepth 1 -type d -mtime +30 -exec rm -rf {} +
echo "Backup complete: ${DEST_DIR}/graincs.db"
