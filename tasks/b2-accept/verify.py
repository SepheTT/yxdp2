#!/usr/bin/env python3
"""Read-only isolation checks, with separate E1 and post-configuration J2 gates."""
from __future__ import annotations

import argparse
import collections
import json
from pathlib import Path
import re
import stat
import subprocess
import time
import traceback
import urllib.error
import urllib.request

import psycopg
from psycopg.rows import dict_row
import redis

from common import API, DB, HERE, PATCH, PRIVATE, REPO, ROLE, ROOT, api, config, digest, install_env, login, save, source_conn


def check_registry(registry, phase):
    from app.core.forbidden_models import is_forbidden_api_base, is_forbidden_model
    assert registry['phase0_runtime_check_passed']
    assert not any(is_forbidden_model(m.get('model_name'), m.get('display_name')) for m in registry['models'])
    assert not any(is_forbidden_api_base(p.get('api_base')) for p in registry.get('providers', []))
    assert len(registry['models']) == 1
    model = registry['models'][0]
    assert model['model_name'] == 'qwen3.6-35b-a3b' and model['status'] == 'enabled'
    if phase == 'e1':
        assert model['model_capacity'] is None and registry['task_routing'] == []
    else:
        assert model['model_capacity'] == json.loads(PATCH.read_text())['model_capacity']
        routes = registry['task_routing']
        assert len(routes) == 1
        assert all(routes[0][k] == v for k, v in dict(task_name='patient_record_skill_run',
            capability='chat', model_id=model['model_id']).items())
    return {'model_name': model['model_name'], 'model_id': model['model_id'],
        'provider_id': model['provider_id'], 'config_version': registry['global_config_version'],
        'routes': len(registry['task_routing']), 'capacity_sha256': digest(model['model_capacity'])}


def get(url):
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.status, response.read()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase', choices=('e1', 'j2'), default='e1')
    parser.add_argument('--expect-models', choices=('disabled', 'enabled'), default='disabled')
    args = parser.parse_args()
    assert args.phase == 'j2' or args.expect_models == 'disabled'
    settings = install_env()
    receipt = {'checked_at': time.time(), 'phase': args.phase, 'checks': {}}
    checks = receipt['checks']
    assert not settings.auth_debug_mode and not settings.llm_mock_mode
    assert not settings.llm_enabled
    assert settings.qdrant_url == 'http://127.0.0.1:1' and settings.qdrant_collection == 'yxdp2_b2_accept_chunks'
    checks['verifier_nonmock_with_models_disabled'] = True
    checks['all_runtime_directories_private'] = all(Path(v).resolve().is_relative_to(ROOT) for k, v in config().items() if k in ('STORAGE_ROOT', 'EXTERNAL_ARTIFACT_ROOT', 'SKILL_ASSET_REPO_ROOT', 'SANDBOX_STAGED_DIR', 'SANDBOX_HOST_STORAGE_ROOT'))
    assert checks['all_runtime_directories_private']
    accounts = json.loads((PRIVATE / 'accounts.json').read_text())
    assert stat.S_IMODE(PRIVATE.stat().st_mode) == 0o700
    assert stat.S_IMODE((PRIVATE / 'accounts.json').stat().st_mode) == 0o600
    assert subprocess.run(['git', 'check-ignore', '-q', str(PRIVATE / 'accounts.json')], cwd=REPO).returncode == 0
    checks['private_credentials_ignored_and_owner_only'] = True
    admin = login('admin')
    member = login('member')
    assert api('GET', '/auth/me', token=admin)['role'] == 'admin'
    assert api('GET', '/auth/me', token=member)['role'] == 'member'
    try:
        api('GET', '/users', token=member)
        raise AssertionError('Member accessed admin users API')
    except urllib.error.HTTPError as exc:
        assert exc.code == 403
    checks['real_admin_member_auth_and_negative_role_check'] = True
    registry = api('GET', '/admin/llm/registry', token=admin)
    receipt['registry'] = check_registry(registry, args.phase)
    checks['e1_empty_configuration' if args.phase == 'e1' else 'j2_approved_35b_capacity_and_exact_route'] = True
    assert get('http://127.0.0.1:8111/health')[0] == 200
    routes = json.loads(get('http://127.0.0.1:8111/openapi.json')[1])['paths']
    checks['full_fastapi_bridge_and_health'] = any(path.startswith('/api/v1/general-authoring/forms/') and path.endswith('/bridge') for path in routes)
    assert get('http://127.0.0.1:3111/login')[0] == 200
    # Exercise the actual Next rewrite using a real member login. Token remains in memory.
    request = urllib.request.Request('http://127.0.0.1:3111/api/v1/auth/login', method='POST', data=json.dumps({k: accounts['member'][k] for k in ('username', 'password')}).encode(), headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=30) as response:
        proxied = json.load(response)['data']
    assert proxied['user_id'] == accounts['member']['user_id'] and proxied['role'] == 'member'
    # Confirm Next baked the explicit backend target into an executable client bundle.
    chunks = list((ROOT / 'frontend/.next-dev-3111/static/chunks').rglob('*.js'))
    compiled_target = any('_process_env_NEXT_PUBLIC_API_BASE_URL = "http://127.0.0.1:8111/api/v1"' in path.read_text(errors='replace').replace('\\"', '"') for path in chunks)
    assert compiled_target
    checks['frontend_login_proxy_and_compiled_api_target_8111'] = True
    client = redis.Redis(host='127.0.0.1', port=6391, db=0)
    assert client.ping()
    receipt['redis'] = {'port': 6391, 'db': 0, 'process_id': client.info('server')['process_id'], 'clients': len(client.client_list())}
    checks['independent_redis'] = True
    seeds = json.loads((PRIVATE / 'seed-receipts.json').read_text())
    receipt['seeds'] = []
    from app.services.patient_record_snapshots import load_snapshot, snapshot_directory
    from app.services.document_ir_repository_service import load_document_ir
    from app.services.library_access_service import resolve_readable_doc_ids
    with psycopg.connect(config()['PG_DSN'], row_factory=dict_row) as conn:
        conn.execute('BEGIN READ ONLY')
        assert conn.execute('SELECT current_database() AS db,current_user AS role').fetchone() == {'db': DB, 'role': ROLE}
        role = conn.execute('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication FROM pg_roles WHERE rolname=%s', (ROLE,)).fetchone()
        assert not any(role.values())
        receipt['db_role_flags'] = role
        seeded_provider = json.loads((PRIVATE / 'registry-seed.json').read_text())
        cipher = conn.execute('SELECT api_key_cipher FROM llm_provider WHERE provider_id=%s', (seeded_provider['provider_id'],)).fetchone()['api_key_cipher']
        assert digest(cipher.encode()) == seeded_provider['cipher_sha256']
        checks['provider_cipher_preserved_without_plaintext_export'] = True
        receipt['model_audits'] = conn.execute('SELECT count(*) AS n FROM llm_call_audit').fetchone()['n']
        receipt['skill_runs'] = conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
        if args.phase == 'e1':
            assert receipt['model_audits'] == receipt['skill_runs'] == 0
        for item in seeds:
            version_id = item['version_id']
            api('GET', '/patient-records/versions/' + version_id, token=member)
            api('GET', '/patient-records/versions/' + version_id + '/documents', token=member)
            version = conn.execute('SELECT v.*,f.stored_path,f.storage_backend,f.storage_key FROM encounter_versions v JOIN files f ON f.file_id=v.file_id WHERE v.version_id=%s', (version_id,)).fetchone()
            assert version['uploaded_by'] == accounts['member']['user_id']
            snapshot = load_snapshot(conn, version)
            directory = snapshot_directory(conn, version, snapshot)
            assert directory['document_structure']['status'] == 'complete'
            payload = json.loads((PRIVATE / (item['sample'] + '-source.json')).read_text())
            assert digest(payload) == item['source_sha256']
            labs, meds = [], []
            for raw in payload['data']:
                value = raw.get('data_json')
                while isinstance(value, str):
                    try:
                        value = json.loads(value)
                    except json.JSONDecodeError:
                        value = {}
                        break
                if not isinstance(value, dict):
                    continue
                if raw['data_type'] == 'LAB_ITEM':
                    labs.append(value)
                elif raw['data_type'] in ('MEDICATION', 'V_MEDICATION'):
                    meds.append(value)
            groups = collections.defaultdict(set)
            for row in labs:
                groups[row.get('item_code') or row.get('item_name')].add(row.get('test_time') or row.get('report_time'))
            ppi_names = ('奥美拉唑','泮托拉唑','兰索拉唑','雷贝拉唑','埃索美拉唑','艾司奥美拉唑')
            ppi = sum(any(name in json.dumps(row, ensure_ascii=False) for name in ppi_names) for row in meds)
            summary = {'sample': item['sample'], 'source_rows': item['source_rows'], 'lab_rows': len(labs), 'lab_rows_with_reference_range': sum(bool(row.get('reference_range')) for row in labs), 'repeated_lab_names_across_times': sum(len(times)>1 for times in groups.values()), 'medication_rows': len(meds), 'ppi_rows': ppi, 'other_medication_rows': len(meds)-ppi, 'snapshot_file_sha256': version['file_sha256'], 'member_acl': True, 'structure': 'complete'}
            receipt['seeds'].append(summary)
        assert any(s['ppi_rows'] and s['other_medication_rows'] for s in receipt['seeds'])
        assert any(s['repeated_lab_names_across_times'] and s['lab_rows_with_reference_range'] for s in receipt['seeds'])
        reference = json.loads((PRIVATE / 'reference-receipt.json').read_text())
        ir = load_document_ir(conn, reference['parse_run_id'])
        assert ir['document_ir']['ir_hash'] == reference['document_ir_hash']
        scope_receipt = PRIVATE / 'e4-reference-scope-receipt.json'
        if scope_receipt.exists():
            source_scope = json.loads(scope_receipt.read_text())
            assert source_scope['doc_id'] == reference['doc_id']
            assert source_scope['source_read_only'] is True
            for table, id_column, row_id in (
                ('files', 'file_id', source_scope['file_id']),
                ('kb_documents', 'doc_id', reference['doc_id']),
            ):
                row = conn.execute(f'SELECT * FROM {table} WHERE {id_column}=%s', (row_id,)).fetchone()
                assert all(row[key] == value for key, value in source_scope['expected_scope'][table].items())
            reference_acl = {role: resolve_readable_doc_ids(conn, user_id=accounts[role]['user_id'],
                is_admin=role == 'admin', requested_doc_ids=[reference['doc_id']]) == [reference['doc_id']]
                for role in ('admin', 'member')}
            assert reference_acl == source_scope['expected_readability']
            receipt['reference_acl'] = dict(basis='source scope; original admin mapped to isolated admin',
                actual=reference_acl, expected=source_scope['expected_readability'])
        else:
            assert resolve_readable_doc_ids(conn, user_id=accounts['member']['user_id'], requested_doc_ids=[reference['doc_id']]) == [reference['doc_id']]
        for row in conn.execute('SELECT stored_path FROM files WHERE storage_backend=%s', ('local',)):
            assert Path(row['stored_path']).resolve().is_relative_to(ROOT)
        activity = conn.execute('SELECT application_name,client_port,datname,usename FROM pg_stat_activity WHERE usename=%s', (ROLE,)).fetchall()
        assert all(r['datname'] == DB for r in activity)
        receipt['db_activity'] = activity
        conn.rollback()
    checks['snapshots_hashes_identity_and_member_acl'] = True
    checks['medication_background_and_repeated_lab_samples'] = True
    checks['exact_reference_ir_and_source_acl' if scope_receipt.exists() else 'exact_reference_ir_and_member_acl'] = True
    checks['e1_zero_model_audits_and_zero_skill_runs' if args.phase == 'e1' else 'j2_usage_counts_read_without_reset'] = True
    identities = {name: json.loads((ROOT / 'pids' / ('effective-' + name + '.json')).read_text()) for name in ('backend','snapshot-worker')}
    assert all(v['sandbox_janitor'] == 'disabled; zero Docker scans' and v['models_enabled'] is (args.expect_models == 'enabled') and v['mock'] is False for v in identities.values())
    checks['sandbox_janitor_disabled_and_expected_model_mode'] = True
    listener_output = subprocess.check_output(['lsof','-nP','-iTCP:8111','-iTCP:3111','-iTCP:6391','-sTCP:LISTEN'], text=True)
    assert '*:' not in listener_output and '127.0.0.1:8111' in listener_output and '127.0.0.1:3111' in listener_output and '127.0.0.1:6391' in listener_output
    receipt['listeners'] = listener_output
    checks['all_acceptance_listeners_loopback_only'] = True
    # Correlate the backend's established socket ports with server-side DB identity.
    backend_pid = identities['backend']['pid']
    sockets = subprocess.check_output(['lsof','-nP','-a','-p',str(backend_pid),'-iTCP:5432','-sTCP:ESTABLISHED'], text=True)
    client_ports = [int(p) for p in re.findall(r'127\.0\.0\.1:(\d+)->127\.0\.0\.1:5432', sockets)]
    assert client_ports
    # E1 originally audited source-table grants. J2 needs no business-database
    # connection: pg_stat_activity exposes this role's own isolated sessions.
    activity_connection = (source_conn() if args.phase == 'e1' else
        psycopg.connect(config()['PG_DSN'], row_factory=dict_row,
            options='-c default_transaction_read_only=on -c application_name=b2_j2_verify_readonly'))
    with activity_connection as source:
        source.execute('BEGIN READ ONLY')
        actual = source.execute('SELECT client_port,datname,usename FROM pg_stat_activity WHERE client_port=ANY(%s)', (client_ports,)).fetchall()
        assert len(actual) == len(client_ports) and all(r['datname'] == DB and r['usename'] == ROLE for r in actual)
        if args.phase == 'e1':
            business_permissions = source.execute("SELECT has_table_privilege(%s,'public.mda_medcase_info','SELECT') AS his_select,has_table_privilege(%s,'public.llm_model_registry','UPDATE') AS registry_update", (ROLE, ROLE)).fetchone()
            assert not any(business_permissions.values())
        source.rollback()
    receipt['backend_db_socket_mapping'] = actual
    checks['live_backend_db_connections_correlated'] = True
    checks['restricted_role_has_no_business_his_or_registry_privileges' if args.phase == 'e1'
        else 'restricted_private_role_has_no_elevated_cluster_privileges'] = True
    # Check credential values in logs without ever returning the values or matched text.
    secret_values = [config()['SETTINGS_ENCRYPTION_KEY'], config()['JWT_SECRET']] + [v['password'] for v in accounts.values()]
    matches = sum(secret in p.read_text(errors='replace') for p in (ROOT/'logs').glob('*.log') for secret in secret_values)
    assert matches == 0
    checks['no_credentials_in_process_logs'] = True
    save(PRIVATE / ('verification-' + args.phase + '.json'), receipt)
    prefix = 'E1' if args.phase == 'e1' else 'J2_CONFIG'
    verdict = prefix + ('_READY' if all(checks.values()) else '_BLOCKED')
    public = {'checked_at': receipt['checked_at'], 'phase': args.phase, 'checks': checks, 'registry': receipt['registry'], 'seeds': receipt['seeds'], 'redis': receipt['redis'], 'listeners': listener_output, 'backend_db_socket_mapping': actual, 'model_audits': receipt['model_audits'], 'skill_runs': receipt['skill_runs'], 'verdict': verdict}
    if 'reference_acl' in receipt:
        public['reference_acl'] = receipt['reference_acl']
    save(HERE / ('evidence.json' if args.phase == 'e1' else 'evidence-j2-config.json'), public)
    print(json.dumps(public, ensure_ascii=False, indent=2))
    if verdict.endswith('_BLOCKED'):
        raise SystemExit(2)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        save(PRIVATE / 'verification-error.json', {'exception_type': type(exc).__name__, 'frames': [{'file': f.filename, 'line': f.lineno, 'name': f.name} for f in traceback.extract_tb(exc.__traceback__)]})
        print('FAILED: ' + type(exc).__name__ + '; inspect private verification-error.json')
        raise SystemExit(1)
