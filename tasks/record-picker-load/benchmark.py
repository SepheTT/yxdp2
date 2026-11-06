"""Read-only comparison against 2548c2472; no server, model, or environment-file reads.

Run from repository root with the existing backend venv:
  PYTHONPATH=backend <python> tasks/record-picker-load/benchmark.py
Only numeric aggregates are printed; no patient identifiers or source text.
"""
import os
os.environ['YXDP2_TEST_MODE'] = '1'
os.environ['LLM_MOCK_MODE'] = 'true'
os.environ['MODEL_REGISTRY_ENABLED'] = 'false'
os.environ['PATIENT_RECORD_FACTS_ENABLED'] = 'true'

import json
import statistics
import subprocess
import sys
import time
import types
from unittest.mock import patch
import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.v1 import patient_records as current
from app.api.deps import get_db
from app.core import config
from app.schemas.auth import CurrentUser
from app.services import patient_record_run_access as run_access


def baseline_module(name, path):
    source = subprocess.check_output(['git', 'show', f'2548c2472:{path}'], text=True)
    module = types.ModuleType(name)
    module.__file__ = path
    sys.modules[name] = module
    exec(compile(source, path, 'exec'), module.__dict__)
    return module


# Fail if any application import/request attempts to load an environment file.
config._load_env_file = lambda _path: (_ for _ in ()).throw(AssertionError('environment-file read'))
old = baseline_module('record_picker_baseline_api', 'backend/app/api/v1/patient_records.py')
old_runs = baseline_module('record_picker_baseline_runs', 'backend/app/services/patient_record_run_access.py')
user = CurrentUser(user_id='local-debug-admin', role='admin', display_name='debug', auth_method='test')
metrics = {}
with psycopg.connect('postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review', row_factory=dict_row,
                      options='-c default_transaction_read_only=on -c statement_timeout=15000') as conn:
    assert conn.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'] == 'on'
    # Use an existing administrator for the real history ACL. Never print its ID.
    admin = conn.execute("SELECT user_id FROM users WHERE role='admin' AND is_active IS TRUE LIMIT 1").fetchone()
    if admin:
        user = CurrentUser(user_id=admin['user_id'], role='admin', display_name='debug', auth_method='test')
    skill = conn.execute('SELECT gr.skill_id,count(*) AS n FROM encounter_run_bindings b JOIN general_runs gr ON gr.run_id=b.run_id GROUP BY gr.skill_id ORDER BY n DESC LIMIT 1').fetchone()
    skill_id = skill['skill_id'] if skill else 'picker-read-only-probe'
    def db():
        yield conn
    def client(module):
        app = FastAPI()
        app.include_router(module.router, prefix='/api/v1')
        app.dependency_overrides[get_db] = db
        app.dependency_overrides[module._reader] = lambda: user
        return TestClient(app)
    before, after = client(old), client(current)
    def get(client, **params):
        start = time.perf_counter()
        response = client.get('/api/v1/patient-records/encounters', params={'status': 'active', **params})
        response.raise_for_status()
        return response.json()['data'], round((time.perf_counter() - start) * 1000, 2)
    with patch.object(run_access, 'latest_encounter_runs', old_runs.latest_encounter_runs):
        first, first_ms = get(before, limit=200, offset=0)
        tail, tail_ms = get(before, limit=200, offset=200)
        run_before, run_before_ms = get(before, limit=50, offset=0, ready_only='true', skill_id=skill_id)
    baseline = {r['encounter_id']: r['default_run_ready'] for r in first['items'] + tail['items']}
    metrics['baseline'] = {'active': first['total'], 'chat_requests': 2, 'chat_page_ms': [first_ms, tail_ms],
                           'chat_total_ms': round(first_ms + tail_ms, 2), 'run_main_page_ms': run_before_ms}
    chat_ms, run_ms = [], []
    for _ in range(3):
        page, ms = get(after, limit=50, offset=0)
        chat_ms.append(ms)
        run_page, ms = get(after, limit=50, offset=0, ready_only='true', skill_id=skill_id)
        run_ms.append(ms)
    # Full comparison is an explicit audit, never the new first-screen behavior.
    audit_first, _ = get(after, limit=200, offset=0)
    audit_tail, _ = get(after, limit=200, offset=200)
    observed = {r['encounter_id']: r['default_run_ready'] for r in audit_first['items'] + audit_tail['items']}
    assert baseline == observed, 'readiness changed'
    assert [r['encounter_id'] for r in run_before['items']] == [r['encounter_id'] for r in run_page['items']]
    assert run_before['total'] == run_page['total']
    assert [r.get('latest_skill_run') for r in run_before['items']] == [r.get('latest_skill_run') for r in run_page['items']]
    for ran in ('yes', 'no'):
        filtered, elapsed = get(after, limit=50, offset=0, ready_only='true', skill_id=skill_id, ran=ran)
        assert all(bool(r.get('latest_skill_run')) == (ran == 'yes') for r in filtered['items'])
        metrics[f'ran_{ran}'] = {'total': filtered['total'], 'items': len(filtered['items']), 'ms': elapsed}
    metrics['after'] = {'chat_requests': 1, 'page_size': len(page['items']), 'chat_ms': chat_ms,
                        'chat_median_ms': statistics.median(chat_ms), 'run_ms': run_ms,
                        'run_median_ms': statistics.median(run_ms), 'run_selectable_total': run_page['total'],
                        'readiness_rows_equal': len(observed), 'latest_run_rows_equal': len(run_page['items'])}
    conn.rollback()
print(json.dumps(metrics, indent=2))
