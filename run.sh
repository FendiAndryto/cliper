#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

BIND_HOST="${CLIPER_HOST:-127.0.0.1}"
PORT="${CLIPER_PORT:-8000}"
REBUILD_FRONTEND=0
SKIP_REMOTION=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host) BIND_HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --rebuild-frontend) REBUILD_FRONTEND=1; shift ;;
    --skip-remotion-setup) SKIP_REMOTION=1; shift ;;
    *) echo "Unknown argument: $1" >&2; exit 1 ;;
  esac
done

require_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "[Cliper] '$1' tidak ditemukan di PATH. $2" >&2
    exit 1
  fi
}

require_cmd uv "Install uv: https://docs.astral.sh/uv/getting-started/installation/"
require_cmd npm "Install Node.js LTS terlebih dahulu."

FFMPEG_BIN="${CLIPER_FFMPEG:-ffmpeg}"
FFPROBE_BIN="${CLIPER_FFPROBE:-ffprobe}"
require_cmd "$FFMPEG_BIN" "Install FFmpeg (dengan libass) atau set CLIPER_FFMPEG."
require_cmd "$FFPROBE_BIN" "Install FFmpeg/ffprobe atau set CLIPER_FFPROBE."

if [[ "$REBUILD_FRONTEND" -eq 1 || ! -f "$ROOT/frontend/dist/index.html" ]]; then
  echo "[Cliper] Building frontend..."
  if [[ ! -d "$ROOT/frontend/node_modules" ]]; then
    npm --prefix frontend ci
  fi
  npm --prefix frontend run build
fi

if [[ "$SKIP_REMOTION" -eq 0 && -f "$ROOT/renderer-remotion/package.json" && ! -d "$ROOT/renderer-remotion/node_modules/@remotion/renderer" ]]; then
  echo "[Cliper] Installing Remotion renderer dependencies..."
  npm --prefix renderer-remotion ci
fi

echo "[Cliper] Syncing Python dependencies..."
uv sync --project backend

echo "[Cliper] Starting server at http://${BIND_HOST}:${PORT}"
exec uv run --project backend uvicorn app.main:app --app-dir backend --host "$BIND_HOST" --port "$PORT"
