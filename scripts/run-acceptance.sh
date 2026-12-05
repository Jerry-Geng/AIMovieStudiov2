#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NODE_DIR="${NODE_DIR:-/mnt/v100-ssd/apps/ai-movie-studio-2/.runtime/node/bin}"

if [[ -z "${PYTHON_BIN:-}" ]]; then
  if [[ -x "$ROOT_DIR/.venv/bin/python" ]]; then
    PYTHON_BIN="$ROOT_DIR/.venv/bin/python"
  elif [[ -x "/mnt/v100-ssd/apps/ai-movie-studio-2/.venv/bin/python" ]]; then
    PYTHON_BIN="/mnt/v100-ssd/apps/ai-movie-studio-2/.venv/bin/python"
  else
    PYTHON_BIN="$(command -v python3)"
  fi
fi

if [[ -d "$NODE_DIR" ]]; then
  export PATH="$NODE_DIR:$PATH"
fi

if ! command -v npm >/dev/null 2>&1; then
  echo "acceptance failed: npm is not available" >&2
  exit 1
fi

TEMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/ai-movie-studio-acceptance.XXXXXX")"
BACKEND_LOG="$TEMP_DIR/backend.log"
FRONTEND_LOG="$TEMP_DIR/frontend.log"
BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
  local status=$?
  trap - EXIT INT TERM
  if [[ -n "$FRONTEND_PID" ]] && kill -0 "$FRONTEND_PID" 2>/dev/null; then
    kill "$FRONTEND_PID" 2>/dev/null || true
  fi
  if [[ -n "$BACKEND_PID" ]] && kill -0 "$BACKEND_PID" 2>/dev/null; then
    kill "$BACKEND_PID" 2>/dev/null || true
  fi
  wait "$FRONTEND_PID" 2>/dev/null || true
  wait "$BACKEND_PID" 2>/dev/null || true
  if [[ "$status" -ne 0 ]]; then
    echo "--- backend log ---" >&2
    sed -n '1,240p' "$BACKEND_LOG" >&2 || true
    echo "--- frontend log ---" >&2
    sed -n '1,240p' "$FRONTEND_LOG" >&2 || true
  fi
  rm -rf "$TEMP_DIR"
  exit "$status"
}
trap cleanup EXIT INT TERM

choose_port() {
  "$PYTHON_BIN" -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1]); s.close()'
}

wait_for_http() {
  local url="$1"
  local attempts="${2:-60}"
  local i
  for ((i = 1; i <= attempts; i++)); do
    if curl --silent --show-error --fail --max-time 3 "$url" >/dev/null 2>&1; then
      return 0
    fi
    sleep 0.5
  done
  echo "acceptance failed: timed out waiting for $url" >&2
  return 1
}

BACKEND_PORT="$(choose_port)"
FRONTEND_PORT="$(choose_port)"
BACKEND_URL="http://127.0.0.1:$BACKEND_PORT"
FRONTEND_URL="http://127.0.0.1:$FRONTEND_PORT"

echo "[1/5] backend regression"
(
  cd "$ROOT_DIR"
  PYTHONPATH=backend "$PYTHON_BIN" -m unittest discover -s backend/tests -p 'test_*.py' -q
)

echo "[2/5] frontend production build"
(
  cd "$ROOT_DIR/frontend"
  BACKEND_URL="$BACKEND_URL" NEXT_TELEMETRY_DISABLED=1 npm run build
)

echo "[3/5] OpenAPI contract"
(
  cd "$ROOT_DIR"
  PYTHONPATH=backend "$PYTHON_BIN" scripts/check_openapi_contract.py
)

echo "[4/5] start isolated loopback services"
(
  cd "$ROOT_DIR"
  AI_MOVIE_STUDIO_AUTH=0 PYTHONPATH=backend \
    "$PYTHON_BIN" -m uvicorn app:app --host 127.0.0.1 --port "$BACKEND_PORT" \
    >"$BACKEND_LOG" 2>&1
) &
BACKEND_PID=$!
wait_for_http "$BACKEND_URL/health"

(
  cd "$ROOT_DIR/frontend"
  BACKEND_URL="$BACKEND_URL" NEXT_TELEMETRY_DISABLED=1 \
    npm run start -- -H 127.0.0.1 -p "$FRONTEND_PORT" \
    >"$FRONTEND_LOG" 2>&1
) &
FRONTEND_PID=$!
wait_for_http "$FRONTEND_URL/"

echo "[5/5] browser entry and proxy smoke"
(
  cd "$ROOT_DIR"
  node scripts/browser_entry_smoke.mjs "$FRONTEND_URL"
)

echo "Acceptance OK: backend, frontend, OpenAPI, and browser entry proxy passed"
