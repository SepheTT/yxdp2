#!/usr/bin/env bash
# Reproducible local acceptance runner for Case Platform V1/V1.5 sample skills.
# Local-dev only:
# - backend runs with AUTH_DEBUG_MODE=true
# - general path is enabled with FEATURE_GENERAL_ENGINE=true
# - frontend proxies to the backend started by this script
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
BACKEND_PORT="${CASE_PLATFORM_BACKEND_PORT:-18000}"
FRONTEND_PORT="${CASE_PLATFORM_FRONTEND_PORT:-3100}"
BACKEND_HOST="${CASE_PLATFORM_BACKEND_HOST:-127.0.0.1}"
FRONTEND_HOST="${CASE_PLATFORM_FRONTEND_HOST:-127.0.0.1}"
PLAYWRIGHT_GREP="${CASE_PLATFORM_PLAYWRIGHT_GREP:-case platform sample skills acceptance}"
BACKEND_LOG="${CASE_PLATFORM_BACKEND_LOG:-/tmp/case-platform-v15-backend.log}"
FRONTEND_LOG="${CASE_PLATFORM_FRONTEND_LOG:-/tmp/case-platform-v15-frontend.log}"
WORKER_LOG="${CASE_PLATFORM_WORKER_LOG:-/tmp/case-platform-v15-worker.log}"
PYTHON_BIN="${CASE_PLATFORM_PYTHON_BIN:-}"
ARQ_BIN="${CASE_PLATFORM_ARQ_BIN:-}"
NEXT_BIN="${CASE_PLATFORM_NEXT_BIN:-$ROOT_DIR/frontend/node_modules/.bin/next}"

backend_pid=""
frontend_pid=""
worker_pid=""

cleanup() {
  if [[ -n "${frontend_pid}" ]] && kill -0 "${frontend_pid}" 2>/dev/null; then
    kill "${frontend_pid}" 2>/dev/null || true
    wait "${frontend_pid}" 2>/dev/null || true
  fi
  if [[ -n "${worker_pid}" ]] && kill -0 "${worker_pid}" 2>/dev/null; then
    kill "${worker_pid}" 2>/dev/null || true
    wait "${worker_pid}" 2>/dev/null || true
  fi
  if [[ -n "${backend_pid}" ]] && kill -0 "${backend_pid}" 2>/dev/null; then
    kill "${backend_pid}" 2>/dev/null || true
    wait "${backend_pid}" 2>/dev/null || true
  fi
}
trap cleanup EXIT

pick_python_bin() {
  if [[ -n "${PYTHON_BIN}" ]]; then
    echo "${PYTHON_BIN}"
    return
  fi
  if [[ -x "${ROOT_DIR}/backend/.venv/bin/python" ]]; then
    echo "${ROOT_DIR}/backend/.venv/bin/python"
    return
  fi
  if command -v python3 >/dev/null 2>&1; then
    echo "python3"
    return
  fi
  echo "python"
}

pick_arq_bin() {
  if [[ -n "${ARQ_BIN}" ]]; then
    echo "${ARQ_BIN}"
    return
  fi
  if [[ -x "${ROOT_DIR}/backend/.venv/bin/arq" ]]; then
    echo "${ROOT_DIR}/backend/.venv/bin/arq"
    return
  fi
  if command -v arq >/dev/null 2>&1; then
    command -v arq
    return
  fi
  echo ""
}

require_file() {
  local path="$1"
  local label="$2"
  if [[ ! -e "${path}" ]]; then
    echo "FAIL: missing ${label}: ${path}" >&2
    exit 1
  fi
}

require_port_free() {
  local host="$1"
  local port="$2"
  local label="$3"
  if lsof -nP -iTCP:"${port}" -sTCP:LISTEN 2>/dev/null | grep -q LISTEN; then
    echo "FAIL: ${label} port ${host}:${port} is already in use." >&2
    echo "Set CASE_PLATFORM_${label^^}_PORT to a different port and retry." >&2
    exit 1
  fi
}

wait_for_http() {
  local url="$1"
  local label="$2"
  local attempts="${3:-60}"
  local delay="${4:-1}"
  local i
  for ((i=1; i<=attempts; i++)); do
    if curl -fsS "${url}" >/dev/null 2>&1; then
      return 0
    fi
    sleep "${delay}"
  done
  echo "FAIL: ${label} did not become ready: ${url}" >&2
  return 1
}

PYTHON_CMD="$(pick_python_bin)"
ARQ_CMD="$(pick_arq_bin)"

require_file "${NEXT_BIN}" "Next.js binary"
require_file "${ROOT_DIR}/frontend/package.json" "frontend package.json"
if [[ -z "${ARQ_CMD}" ]]; then
  echo "FAIL: missing arq executable. Install backend dependencies or set CASE_PLATFORM_ARQ_BIN." >&2
  exit 1
fi
require_port_free "${BACKEND_HOST}" "${BACKEND_PORT}" "backend"
require_port_free "${FRONTEND_HOST}" "${FRONTEND_PORT}" "frontend"

echo "=== Case Platform V1.5 acceptance ==="
echo "backend:  http://${BACKEND_HOST}:${BACKEND_PORT}"
echo "frontend: http://${FRONTEND_HOST}:${FRONTEND_PORT}"
echo "grep:     ${PLAYWRIGHT_GREP}"
echo "logs:"
echo "  backend  -> ${BACKEND_LOG}"
echo "  worker   -> ${WORKER_LOG}"
echo "  frontend -> ${FRONTEND_LOG}"

cd "${ROOT_DIR}"
AUTH_DEBUG_MODE=true \
FEATURE_GENERAL_ENGINE=true \
PDF_ENGINE_ROUTER_ENABLED=false \
"${PYTHON_CMD}" -m uvicorn app.main:app \
  --host "${BACKEND_HOST}" \
  --port "${BACKEND_PORT}" \
  --app-dir backend >"${BACKEND_LOG}" 2>&1 &
backend_pid="$!"

wait_for_http "http://${BACKEND_HOST}:${BACKEND_PORT}/health" "backend"

cd "${ROOT_DIR}/backend"
AUTH_DEBUG_MODE=true \
FEATURE_GENERAL_ENGINE=true \
PDF_ENGINE_ROUTER_ENABLED=false \
"${ARQ_CMD}" app.worker.WorkerSettings >"${WORKER_LOG}" 2>&1 &
worker_pid="$!"

sleep 2
if ! kill -0 "${worker_pid}" 2>/dev/null; then
  echo "FAIL: review worker exited during startup. Log follows:" >&2
  sed -n '1,200p' "${WORKER_LOG}" >&2 || true
  exit 1
fi

cd "${ROOT_DIR}/frontend"
NEXT_PUBLIC_API_BASE_URL=/api/v1 \
API_PROXY_TARGET="http://${BACKEND_HOST}:${BACKEND_PORT}" \
NEXT_DIST_DIR=.next-dev \
"${NEXT_BIN}" dev --hostname "${FRONTEND_HOST}" --port "${FRONTEND_PORT}" >"${FRONTEND_LOG}" 2>&1 &
frontend_pid="$!"

wait_for_http "http://${FRONTEND_HOST}:${FRONTEND_PORT}" "frontend"

echo "=== Running sample-skill Playwright acceptance ==="
PLAYWRIGHT_BASE_URL="http://${FRONTEND_HOST}:${FRONTEND_PORT}" \
PLAYWRIGHT_API_BASE_URL="http://${BACKEND_HOST}:${BACKEND_PORT}/api/v1" \
AUTH_DEBUG_MODE=true \
npm run test:e2e:case-platform-samples -- --grep "${PLAYWRIGHT_GREP}"

echo ""
echo "=== Acceptance passed ==="
