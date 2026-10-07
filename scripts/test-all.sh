#!/usr/bin/env bash
# Unified test runner — runs backend unit tests + proxy runtime tests.
# Usage: bash scripts/test-all.sh
set -euo pipefail

echo "=== 1) Backend unit tests ==="
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PYTHON_BIN="${PYTHON_BIN:-$ROOT/backend/.venv/bin/python}"
# Bootstrap before discovery: no local .env or real model/provider access.
export YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true
export PYTHONPATH="$ROOT/backend:$ROOT"
export PYTHONPYCACHEPREFIX="${PYTHONPYCACHEPREFIX:-/tmp/pycache}"
"$PYTHON_BIN" -m unittest discover -s backend/tests -t backend -p 'test_*.py' -v

echo ""
echo "=== 2) HMAC proxy runtime tests ==="
cd "$ROOT/infra/hmac-proxy"
if "$PYTHON_BIN" -c "import aiohttp,pytest" 2>/dev/null; then
  MCP_UPSTREAM_URL=http://localhost:8000/mcp MCP_HMAC_SECRET=test \
    "$PYTHON_BIN" -m pytest test_proxy.py -v
elif command -v docker compose &>/dev/null && docker compose ps hmac-proxy --format json 2>/dev/null | grep -q running; then
  echo "  aiohttp not in local env, running via dedicated test image..."
  cd "$ROOT"
  docker build -t yxdp2-hmac-proxy-test -f infra/hmac-proxy/Dockerfile.test infra/hmac-proxy
  docker run --rm yxdp2-hmac-proxy-test
else
  echo "  SKIP: aiohttp not installed and hmac-proxy container not running"
  echo "  To run: docker build -t yxdp2-hmac-proxy-test -f infra/hmac-proxy/Dockerfile.test infra/hmac-proxy && docker run --rm yxdp2-hmac-proxy-test"
fi

echo ""
echo "=== All test suites complete ==="
