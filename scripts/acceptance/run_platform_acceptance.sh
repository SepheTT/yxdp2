#!/usr/bin/env bash
# Usage: TEST_PG_DSN=postgresql://.../new_test PYTHON_BIN=/path/to/python bash scripts/acceptance/run_platform_acceptance.sh
# ACCEPTANCE_WORKERS=N (default 4; 1 = single process) runs the manifest in N processes,
# each on its own <TEST_PG_DSN db>_wK_test database created and dropped by the runner.
# ACCEPTANCE_INCLUDE_PERF_GATES=1 also runs scripts/acceptance/perf_gates_manifest.json.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
: "${TEST_PG_DSN:?必须显式指定本机新的 *_test 数据库}"
PYTHON_BIN="${PYTHON_BIN:-$ROOT/backend/.venv/bin/python}"
export YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false
export PYTHONPATH="$ROOT/backend:$ROOT"
export PYTHONPYCACHEPREFIX="${PYTHONPYCACHEPREFIX:-/tmp/platform-acceptance-pycache}"
exec "$PYTHON_BIN" "$ROOT/scripts/acceptance/platform_acceptance.py"
