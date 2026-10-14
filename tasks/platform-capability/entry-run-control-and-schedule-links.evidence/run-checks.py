"""Reproduce checks with TEST_PG_DSN pointing to a dedicated *_test database.

Run with the project's dependency Python from the worktree root. No dotenv,
models, application servers, or git writes. Full checks use a fresh process per
module to avoid existing test-fixture configuration leaking across modules.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]
os.chdir(ROOT)
os.environ['YXDP2_TEST_MODE'] = '1'
os.environ.setdefault('PG_POOL_MIN_SIZE', '1')
os.environ.setdefault('PG_POOL_MAX_SIZE', '2')
if not os.environ.get('TEST_PG_DSN'):
    raise SystemExit('TEST_PG_DSN must name an isolated test database')
sys.path.insert(0, str(ROOT / 'backend'))
from tests.support import test_env  # noqa: E402,F401

FOCUSED = ['tests.unit.test_skill_run_controls', 'tests.unit.test_skill_run_controls_pg',
           'tests.unit.test_skill_runs_routing_diagnostic', 'tests.unit.test_scheduled_tasks',
           'tests.unit.test_general_run_snapshot']
mode = sys.argv[1] if len(sys.argv) > 1 else 'focused'
if mode in ('focused', 'module'):
    modules = FOCUSED if mode == 'focused' else sys.argv[2:]
    suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    print(json.dumps(dict(tests=result.testsRun, failures=len(result.failures),
                         errors=len(result.errors), skipped=len(result.skipped))))
    raise SystemExit(0 if result.wasSuccessful() and not result.skipped else 1)
if mode == 'offline':
    manifest = json.loads((ROOT / 'scripts/acceptance/offline_manifest.json').read_text())
    modules = [m for group in manifest.values() for m in group]
elif mode == 'related':
    paths = subprocess.check_output(['rg', '-l',
        'general_task_service|scheduled_task_service|skill_run_router_service|app.api.v1.skill_runs|from app.api.v1 import skill_runs|skill_run_control_service',
        'backend/tests/unit', '-g', 'test_*.py'], text=True).splitlines()
    modules = sorted({p.removeprefix('backend/').removesuffix('.py').replace('/', '.') for p in paths})
else:
    raise SystemExit('choose focused, related, or offline')
failed = 0
for module in modules:
    result = subprocess.run([sys.executable, __file__, 'module', module], check=False)
    failed += result.returncode != 0
print(json.dumps(dict(modules=len(modules), failed_modules=failed)))
raise SystemExit(bool(failed))
