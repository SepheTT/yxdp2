#!/usr/bin/env bash
# Unified test runner — runs backend unit tests.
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
echo "=== All test suites complete ==="
