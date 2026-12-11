#!/usr/bin/env bash
set -euo pipefail

# Tag-only release deploy (mirrors GrainHR deploy/update.sh)
# Usage: GRAINCS_REPO=owner/GrainCS GRAINCS_REF=v0.1.0 bash deploy/update.sh
: "${GRAINCS_REPO:?Set GRAINCS_REPO=owner/GrainCS}"
: "${GRAINCS_REF:?Set GRAINCS_REF=vX.Y.Z}"

APP_DIR="${GRAINCS_DIR:-$HOME/GrainCS}"
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

echo "Downloading release tarball ${GRAINCS_REPO}@${GRAINCS_REF}..."
CURL_ARGS=(-fsSL)
if [ -n "${GITHUB_TOKEN:-}" ]; then
  CURL_ARGS+=(-H "Authorization: Bearer ${GITHUB_TOKEN}")
fi
curl "${CURL_ARGS[@]}" "https://github.com/${GRAINCS_REPO}/archive/refs/tags/${GRAINCS_REF}.tar.gz" -o "$TMP_DIR/release.tar.gz"
tar -xzf "$TMP_DIR/release.tar.gz" -C "$TMP_DIR"
SRC_DIR="$(find "$TMP_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"

systemctl --user stop graincs-sync.timer graincs.service || true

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
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"

systemctl --user daemon-reload
systemctl --user start graincs.service graincs-sync.timer
echo "Deployed ${GRAINCS_REF} cleanly."
