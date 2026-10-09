"""Final read-only DB checks and locally persisted verification evidence."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

import psycopg

root = Path(__file__).resolve().parents[3]
out = Path(__file__).resolve().parent
summary = {}
for mode in ['python', 'node', 'platform', 'all']:
    exit_data = json.loads((out / (mode + '-exit.json')).read_text())
    log = (out / (mode + '.log')).read_text()
    if mode == 'node':
        totals = {k: int(v) for k, v in re.findall(r'^# (tests|pass|fail|skipped) (\d+)$', log, re.M)}
    else:
        totals = {'tests': int(re.findall(r'Ran (\d+) tests', log)[-1])}
    summary[mode] = {**exit_data, **totals}
skips = [line for line in (out / 'all.log').read_text().splitlines() if ' ... skipped ' in line]
(out / 'all-skips.json').write_text(json.dumps({'count': len(skips), 'reasons': skips}, ensure_ascii=False, indent=2))
summary['all']['skipped'] = len(skips)
(out / 'verification-summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2))

with psycopg.connect(os.environ['PG_DSN']) as conn:
    conn.execute('SET TRANSACTION READ ONLY')
    exists = bool(conn.execute('SELECT 1 FROM pg_database WHERE datname=%s', ('drtasks_20261010_test',)).fetchone())
    cleanup = {'test_database_exists': exists}
    if (out / 'Q11-live.json').exists():
        live = json.loads((out / 'Q11-live.json').read_text())
        cleanup['live_binding_state'] = conn.execute('SELECT state FROM agent_run_bindings WHERE run_id=%s', (live['run_id'],)).fetchone()[0]
        cleanup['live_initial_grant_revoked'] = conn.execute('SELECT g.revoked_at IS NOT NULL FROM capability_grants g JOIN agent_run_bindings b ON b.initial_grant_id=g.grant_id WHERE b.run_id=%s', (live['run_id'],)).fetchone()[0]
        cleanup['live_lane_owners'] = conn.execute("SELECT count(*) FROM drtasks_live_20261010.agent_registers WHERE namespace='lane.state' AND value->>'currentOperationId' IS NOT NULL").fetchone()[0]
    (out / 'database-cleanup.json').write_text(json.dumps(cleanup, ensure_ascii=False, indent=2))
    if exists:
        raise SystemExit('Test database cleanup required')

changed = subprocess.check_output(['git', 'diff', '--name-only'], cwd=root, text=True).splitlines()
files = changed + ['backend/tests/unit/test_deep_retrieval_partial_tasks.py', 'backend/tests/fixtures/deep_retrieval_partial_tasks.json']
(out / 'source-hashes.json').write_text(json.dumps({f: hashlib.sha256((root / f).read_bytes()).hexdigest() for f in files}, indent=2))
base = json.loads(subprocess.check_output(['git', 'show', 'HEAD:scripts/acceptance/offline_manifest.json'], cwd=root))
manifest = json.loads((root / 'scripts/acceptance/offline_manifest.json').read_text())
assert list(manifest)[:-1] == list(base) and all(manifest[k] == v for k, v in base.items())
checks = {'manifest_append_only': True, 'diff_check_exit': subprocess.run(['git', 'diff', '--check'], cwd=root, capture_output=True).returncode,
          'head': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip(),
          'origin_main': subprocess.check_output(['git', 'rev-parse', 'origin/main'], cwd=root, text=True).strip(),
          'primary_listeners_unchanged': (out / 'primary-listeners-before.txt').read_bytes() == (out / 'primary-listeners-after.txt').read_bytes()}
(out / 'final-checks.json').write_text(json.dumps(checks, indent=2))
print(json.dumps({'verification': summary, 'cleanup': cleanup, 'checks': checks}, ensure_ascii=False))
