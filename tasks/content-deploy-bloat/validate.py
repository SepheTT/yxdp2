"""Run only named suites, with read-only psql snapshots and exact fixture ownership."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
PYTHON = '/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python'
DSN = 'postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test'


def run_suite(module):
    from tests.support import test_env  # noqa: F401

    from app.services import content_deployment_service
    assert Path(content_deployment_service.__file__).resolve() == ROOT / 'backend/app/services/content_deployment_service.py'
    suite = unittest.defaultTestLoader.loadTestsFromName(module)

    def cases(node):
        if isinstance(node, unittest.TestSuite):
            return [case for child in node for case in cases(child)]
        return [node]

    retained = cases(suite)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    names = sorted({schema for case in retained
                    for schema in (getattr(case, 'schema', None), getattr(type(case), 'schema', None))
                    if isinstance(schema, str)})
    print('DEPLOYBLOAT_SCHEMAS=' + json.dumps(names), flush=True)
    return 0 if result.wasSuccessful() else 1


def validate(modules):
    env = os.environ.copy()
    env.update(PYTHONPATH=str(ROOT / 'backend'), YXDP2_TEST_MODE='1',
               PYTHONPYCACHEPREFIX='/private/tmp/deploybloat-pycache')
    target = Path(__file__).with_name('validation.json')
    report = json.loads(target.read_text()) if target.exists() else {'public_table_counts_before': None, 'runs': []}
    with tempfile.TemporaryDirectory(prefix='deploybloat-validation-') as directory:
        sql_path = Path(directory) / 'snapshot.sql'
        sql_path.write_text("""\\set ON_ERROR_STOP on
BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='30s';
SELECT format('SELECT %L,count(*) FROM %I.%I;', 'table:'||tablename, schemaname, tablename)
FROM pg_tables WHERE schemaname='public' ORDER BY tablename
\\gexec
SELECT 'schema:'||nspname,1 FROM pg_namespace
WHERE nspname NOT LIKE 'pg_%' AND nspname<>'information_schema' ORDER BY nspname;
COMMIT;
""")

        def snapshot():
            output = subprocess.run(['psql', DSN, '-X', '-qAt', '-F', '|', '-f', str(sql_path)],
                                    text=True, capture_output=True, check=True).stdout
            return dict((key, int(value)) for key, value in
                        (line.split('|') for line in output.splitlines()))

        for module in modules:
            before = snapshot()
            if report['public_table_counts_before'] is None:
                report['public_table_counts_before'] = {k[6:]: v for k, v in before.items() if k.startswith('table:')}
            command = [PYTHON, str(Path(__file__).resolve()), '--suite', module]
            started = time.monotonic()
            process = subprocess.run(command, cwd=ROOT, env=env, text=True, capture_output=True)
            after = snapshot()
            owned = json.loads(next(line.split('=', 1)[1] for line in process.stdout.splitlines()
                                    if line.startswith('DEPLOYBLOAT_SCHEMAS=')))
            deltas = {k[6:]: after.get(k, 0) - before.get(k, 0) for k in before.keys() | after.keys()
                      if k.startswith('table:') and before.get(k, 0) != after.get(k, 0)}
            schemas_before = {k[7:] for k in before if k.startswith('schema:')}
            schemas_after = {k[7:] for k in after if k.startswith('schema:')}
            item = dict(module=module, command='PYTHONPATH=' + str(ROOT / 'backend') + ' YXDP2_TEST_MODE=1 ' + ' '.join(command),
                        exit_code=process.returncode, seconds=round(time.monotonic() - started, 2),
                        tables_compared=sum(k.startswith('table:') for k in before), public_table_deltas=deltas,
                        owned_schema_names=owned, owned_schema_count_before=len(set(owned) & schemas_before),
                        owned_schema_count_after=len(set(owned) & schemas_after),
                        global_schema_count_before=len(schemas_before), global_schema_count_after=len(schemas_after),
                        other_schemas_added=sorted(schemas_after - schemas_before - set(owned)),
                        other_schemas_removed=sorted(schemas_before - schemas_after - set(owned)),
                        unittest_summary=process.stderr.splitlines()[-5:],
                        regression_metrics=[json.loads(line.split('=', 1)[1]) for line in process.stdout.splitlines()
                                            if line.startswith('DEPLOYBLOAT_SIZE=')])
            report['runs'].append(item)
            target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
            print(json.dumps({k: v for k, v in item.items() if k not in {'command', 'relevant_counts', 'owned_schema_names'}}, ensure_ascii=False), flush=True)
            if process.returncode or any(value > 0 for value in deltas.values()) or item['owned_schema_count_after']:
                print(process.stderr)
                # Keep later independent suites running; report every failed attempt.
                continue
    latest = {item['module']: item for item in report['runs']}
    return int(any(item['exit_code'] or item['owned_schema_count_after'] or
                   any(value > 0 for value in item['public_table_deltas'].values())
                   for item in latest.values()))


if __name__ == '__main__':
    if sys.argv[1:2] == ['--suite']:
        raise SystemExit(run_suite(sys.argv[2]))
    if not sys.argv[1:]:
        raise SystemExit('Pass explicit related unittest modules; no full discovery.')
    raise SystemExit(validate(sys.argv[1:]))
