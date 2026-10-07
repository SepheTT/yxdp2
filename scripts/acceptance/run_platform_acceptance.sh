#!/usr/bin/env bash
# Usage: TEST_PG_DSN=postgresql://.../new_test PYTHON_BIN=/path/to/python bash scripts/acceptance/run_platform_acceptance.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
: "${TEST_PG_DSN:?必须显式指定本机新的 *_test 数据库}"
PYTHON_BIN="${PYTHON_BIN:-$ROOT/backend/.venv/bin/python}"
export YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false
export PYTHONPATH="$ROOT/backend:$ROOT"
export PYTHONPYCACHEPREFIX="${PYTHONPYCACHEPREFIX:-/tmp/platform-acceptance-pycache}"
"$PYTHON_BIN" - <<'PY'
import json
from pathlib import Path
import unittest
from tests.support import test_env  # network/DB isolation before app imports
manifest = json.loads(Path('scripts/acceptance/offline_manifest.json').read_text())
loader = unittest.TestLoader()
suite = unittest.TestSuite()
for label, modules in manifest.items():
    group = loader.loadTestsFromNames(modules)
    print(f'{label}：{group.countTestCases()} 项', flush=True)
    suite.addTests(group)
result = unittest.TextTestRunner(verbosity=2).run(suite)
print(f'平台离线验收：{"通过" if result.wasSuccessful() else "失败"}；执行 {result.testsRun}，失败 {len(result.failures)}，错误 {len(result.errors)}，跳过 {len(result.skipped)}')
raise SystemExit(0 if result.wasSuccessful() and not result.skipped else 1)
PY
