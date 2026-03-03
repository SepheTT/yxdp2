#!/usr/bin/env bash
# Unified test runner — runs backend unit tests + proxy runtime tests.
# Usage: bash scripts/test-all.sh
set -euo pipefail

echo "=== 1) Backend unit tests ==="
cd "$(dirname "$0")/../backend"
PYTHONPYCACHEPREFIX=/tmp/pycache .venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v

echo ""
echo "=== 2) HMAC proxy runtime tests ==="
cd "$(dirname "$0")/../infra/hmac-proxy"
if python3 -c "import aiohttp" 2>/dev/null; then
  MCP_UPSTREAM_URL=http://localhost:8000/mcp MCP_HMAC_SECRET=test \
    python3 -m pytest test_proxy.py -v
elif command -v docker compose &>/dev/null && docker compose ps hmac-proxy --format json 2>/dev/null | grep -q running; then
  echo "  aiohttp not in local env, running via dedicated test image..."
  cd "$(dirname "$0")/.."
  docker build -t yxdp2-hmac-proxy-test -f infra/hmac-proxy/Dockerfile.test infra/hmac-proxy
  docker run --rm yxdp2-hmac-proxy-test
else
  echo "  SKIP: aiohttp not installed and hmac-proxy container not running"
  echo "  To run: docker build -t yxdp2-hmac-proxy-test -f infra/hmac-proxy/Dockerfile.test infra/hmac-proxy && docker run --rm yxdp2-hmac-proxy-test"
fi

echo ""
echo "=== All test suites complete ==="
