#!/usr/bin/env bash
set -euo pipefail

# Tag-only release deploy & first-time installer (mirrors GrainHR deploy/update.sh)
# Usage (public repo):
#   curl -fsSL https://raw.githubusercontent.com/smoky1126/GrainCS/main/deploy/update.sh -o /tmp/update.sh
#   GRAINCS_REF=v0.1.3 bash /tmp/update.sh
# Usage (private repo):
#   GITHUB_TOKEN=ghp_xxx GRAINCS_REF=v0.1.3 bash /tmp/update.sh

GRAINCS_REPO="${GRAINCS_REPO:-smoky1126/GrainCS}"
: "${GRAINCS_REF:?Set GRAINCS_REF=vX.Y.Z}"

APP_DIR="${GRAINCS_DIR:-$HOME/GrainCS}"
DATA_DIR="$HOME/.local/share/graincs"
CFG_DIR="$HOME/.config/graincs"
UNIT_DIR="$HOME/.config/systemd/user"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

mkdir -p "$APP_DIR/local_data" "$DATA_DIR" "$CFG_DIR" "$UNIT_DIR"

echo "==> Downloading ${GRAINCS_REPO}@${GRAINCS_REF}..."
CURL_ARGS=(-fsSL)
if [ -n "${GITHUB_TOKEN:-}" ]; then
  CURL_ARGS+=(-H "Authorization: Bearer ${GITHUB_TOKEN}")
fi
curl "${CURL_ARGS[@]}" "https://github.com/${GRAINCS_REPO}/archive/refs/tags/${GRAINCS_REF}.tar.gz" -o "$TMP_DIR/release.tar.gz"
tar -xzf "$TMP_DIR/release.tar.gz" -C "$TMP_DIR"
SRC_DIR="$(find "$TMP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"

systemctl --user stop graincs-sync.timer graincs.service 2>/dev/null || true

for dir in backend deploy tools tests; do
  if [ -d "$SRC_DIR/$dir" ]; then
    rm -rf "$APP_DIR/$dir"
    cp -a "$SRC_DIR/$dir" "$APP_DIR/$dir"
  fi
done

if [ -d "$SRC_DIR/frontend/dist" ]; then
  mkdir -p "$APP_DIR/frontend"
  rm -rf "$APP_DIR/frontend/dist"
  cp -a "$SRC_DIR/frontend/dist" "$APP_DIR/frontend/dist"
fi

cp -a "$SRC_DIR/requirements.txt" "$APP_DIR/requirements.txt"
cp -a "$SRC_DIR/pyproject.toml" "$APP_DIR/pyproject.toml"
cp -a "$SRC_DIR/company.example.toml" "$APP_DIR/company.example.toml"

if [ ! -d "$APP_DIR/.venv" ]; then
  echo "==> Creating Python venv..."
  python3 -m venv "$APP_DIR/.venv"
fi
echo "==> Installing Python requirements..."
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

# Reuse private logo already on VM if present and not yet copied
if [ ! -f "$APP_DIR/local_data/logo.jpg" ] && [ -f "$HOME/GrainHR/app/assets/logo.jpg" ]; then
  cp -f "$HOME/GrainHR/app/assets/logo.jpg" "$APP_DIR/local_data/logo.jpg"
fi

# Install/refresh systemd user units
cp -f "$APP_DIR/deploy/graincs.service" "$UNIT_DIR/graincs.service"
cp -f "$APP_DIR/deploy/graincs-sync.service" "$UNIT_DIR/graincs-sync.service"
cp -f "$APP_DIR/deploy/graincs-sync.timer" "$UNIT_DIR/graincs-sync.timer"

systemctl --user daemon-reload
loginctl enable-linger "${USER:-$(whoami)}" 2>/dev/null || sudo -n loginctl enable-linger "${USER:-$(whoami)}" 2>/dev/null || true
systemctl --user enable --now graincs.service graincs-sync.timer

echo "==> Health check (waiting up to 10s)..."
for i in $(seq 1 10); do
  if curl -fsS http://127.0.0.1:8081/healthz; then
    echo ""
    echo "Deployed ${GRAINCS_REF} cleanly!"
    exit 0
  fi
  sleep 1
done
echo "WARNING: healthz did not respond within 10s. Check: journalctl --user -u graincs.service -n 30"
exit 1
