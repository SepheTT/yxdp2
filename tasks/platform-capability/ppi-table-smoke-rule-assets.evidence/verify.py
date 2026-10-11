"""Run the isolated smoke and dependency suites; never read local secret files."""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import types
import unittest
import uuid
from urllib.parse import quote, urlencode, urlunsplit

ROOT = Path(__file__).resolve().parents[3]
EVIDENCE = Path(__file__).resolve().parent
BASE = '0d5e7088649f84312fec1330598b5999c2080f07'
TEST_FILE = 'backend/tests/unit/test_skill_platform_table_batch_run_smoke.py'
SMOKE = 'tests.unit.test_skill_platform_table_batch_run_smoke'
MODULES = {
    'app.api.v1.skill_platform', 'app.graph.profile_router',
    'app.services.ppi_rule_asset_bootstrap', 'app.services.report_export_service',
    'app.services.review_service', 'tests.support.pg_temp_schema',
}


def related_modules():
    found = []
    for path in sorted((ROOT / 'backend/tests/unit').glob('test_*.py')):
        imported = set()
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
                imported.update(node.module + '.' + alias.name for alias in node.names)
        if imported & MODULES:
            found.append('tests.unit.' + path.stem)
    return found


def deny_secret_files(event, args):
    if event != 'open' or not isinstance(args[0], (str, bytes, os.PathLike)):
        return
    path = Path(os.fsdecode(args[0]))
    if path.name == '.env' or path.name.startswith('.env.') or 'secrets' in path.parts:
        raise PermissionError('secret-file access forbidden by this validation')


def child(mode):
    sys.addaudithook(deny_secret_files)
    sys.path[:0] = [str(ROOT / 'backend'), str(ROOT)]
    from tests.support import test_env  # noqa: F401: isolation before app imports
    from app.core.database import close_pool, get_conn

    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    if mode.startswith('baseline'):
        source = subprocess.check_output(['git', 'show', BASE + ':' + TEST_FILE], cwd=ROOT, text=True)
        module = types.ModuleType('ppi_smoke_original')
        module.__file__ = str(ROOT / TEST_FILE)
        exec(compile(source, module.__file__, 'exec'), module.__dict__)
        if mode == 'baseline-after-profile':
            suite.addTests(loader.loadTestsFromName(
                'tests.unit.test_profile_router.TestProfileRouterIntegration.test_flag_off_always_medical'))
        suite.addTests(loader.loadTestsFromModule(module))
    else:
        names = [SMOKE] if mode == 'fixed-alone' else related_modules()
        (EVIDENCE / (mode + '-modules.json')).write_text(json.dumps(names, indent=2) + '\n')
        suite.addTests(loader.loadTestsFromNames(names))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    with get_conn() as conn:
        leftover = conn.execute(
            "SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'ppi_table_smoke_%'"
        ).fetchone()['count']
    close_pool()
    expected = (
        len(result.failures) == 1 and not result.errors and not result.skipped
        and 'missing_required_asset' in result.failures[0][1]
        and "'blocked' != 'success'" in result.failures[0][1]
    ) if mode == 'baseline-alone' else result.wasSuccessful()
    if mode != 'references':
        expected = expected and not result.skipped
    summary = dict(mode=mode, tests=result.testsRun, failures=len(result.failures),
                   errors=len(result.errors), skipped=len(result.skipped),
                   skip_reasons=[dict(test=test.id(), reason=reason) for test, reason in result.skipped],
                   leftover_smoke_schemas=leftover, expected_result=bool(expected and leftover == 0))
    (EVIDENCE / (mode + '-result.json')).write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({k: v for k, v in summary.items() if k != 'skip_reasons'}), flush=True)
    return 0 if summary['expected_result'] else 1


def parent():
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import conninfo_to_dict

    # Read only the public test default; never load application configuration.
    tree = ast.parse((ROOT / 'backend/tests/support/test_env.py').read_text())
    default = next(ast.literal_eval(node.value) for node in tree.body
                   if isinstance(node, ast.Assign)
                   and any(isinstance(t, ast.Name) and t.id == 'DEFAULT_TEST_PG_DSN' for t in node.targets))
    parts = conninfo_to_dict(os.environ.get('TEST_PG_DSN') or default)
    if parts.get('host') not in {'127.0.0.1', 'localhost', '::1'}:
        raise RuntimeError('validation requires a loopback PostgreSQL target')
    parts.pop('options', None)
    parts['dbname'] = 'postgres'
    outcomes = []
    for mode in ['baseline-alone', 'baseline-after-profile', 'fixed-alone', 'references']:
        while True:
            with psycopg.connect(**parts, autocommit=True, connect_timeout=3) as admin:
                activity = admin.execute('SELECT count(*) FROM pg_stat_activity').fetchone()[0]
                print(f'{mode}: pg_stat_activity={activity}', flush=True)
                if activity < 45:
                    dbname = 'ppi_smoke_' + uuid.uuid4().hex[:12] + '_test'
                    admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(dbname)))
                    break
            print('连接数达到 45，等待 60 秒后重新检查。', flush=True)
            time.sleep(60)
        env = os.environ.copy()
        auth = quote(parts.get('user', ''), safe='')
        if parts.get('password'):
            auth += ':' + quote(parts['password'], safe='')
        host = parts['host']
        if ':' in host:
            host = '[' + host + ']'
        netloc = (auth + '@' if auth else '') + host + ':' + parts.get('port', '5432')
        query = urlencode({k: v for k, v in parts.items() if k not in {'user', 'password', 'host', 'port', 'dbname'}})
        env.update(TEST_PG_DSN=urlunsplit(('postgresql', netloc, '/' + dbname, query, '')),
                   YXDP2_TEST_MODE='1', LLM_MOCK_MODE='true', MODEL_REGISTRY_ENABLED='false',
                   PYTHONPATH=str(ROOT / 'backend') + ':' + str(ROOT),
                   PYTHONPYCACHEPREFIX='/tmp/ppi-smoke-verify-pycache')
        env.pop('PG_SCHEMA', None)
        blocked = re.compile(r'(?i)(dsn|password|secret|token|api[_-]?key|postgres(?:ql)?://|redis://)')
        try:
            with (EVIDENCE / (mode + '.log')).open('w') as log:
                proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), '--child', mode],
                                        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                for line in proc.stdout:
                    if not blocked.search(line):
                        log.write(line)
                code = proc.wait()
                outcomes.append(dict(mode=mode, exit_code=code))
                print(f'{mode}: exit_code={code}', flush=True)
        finally:
            with psycopg.connect(**parts, autocommit=True, connect_timeout=3) as admin:
                admin.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(dbname)))
                absent = admin.execute('SELECT NOT EXISTS (SELECT 1 FROM pg_database WHERE datname=%s)', (dbname,)).fetchone()[0]
                print(f'{mode}: test_database_deleted={absent}', flush=True)
                (EVIDENCE / (mode + '-cleanup.json')).write_text(json.dumps(dict(deleted=absent)) + '\n')
    (EVIDENCE / 'execution.json').write_text(json.dumps(outcomes, indent=2) + '\n')
    return int(any(item['exit_code'] for item in outcomes))


if __name__ == '__main__':
    try:
        raise SystemExit(child(sys.argv[2]) if len(sys.argv) > 1 and sys.argv[1] == '--child' else parent())
    except Exception as exc:
        # Database errors can carry connection details: expose only the class.
        print('validation_blocked_error_type=' + type(exc).__name__, flush=True)
        raise SystemExit(2)
