#!/usr/bin/env python3
"""Collect existing local-business admin previews. GET API + READ ONLY SQL only.

This command cannot launch, retry, cancel, author, publish or approve a run.
Reuse the existing collector's request/manifest/seal/report verification.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import getpass
import importlib.util
import json
import logging
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import urllib.request
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
WORK = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(WORK / 'backend'), str(WORK / 'tasks/b2-accept')]
import admin_evidence as legacy
from common import digest, save

spec = importlib.util.spec_from_file_location('business_c_acceptance', WORK / 'tasks/b2-runtime/offline/prepare_c_acceptance.py')
prepare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(prepare)
require = legacy.require
j = legacy.json_value
DOMAIN_TYPES = {'medication': {'MEDICATION', 'V_MEDICATION'}, 'laboratory': {'LAB_ITEM'}}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise legacy.Stop('api_redirect_forbidden')


class ReadAPI:
    def __init__(self, base, token):
        parsed = urlsplit(base)
        require(parsed.scheme == 'http' and parsed.hostname == '127.0.0.1'
            and parsed.path == '/api/v1' and not parsed.query and not parsed.fragment
            and not parsed.username and not parsed.password, 'loopback_api_required')
        self.base, self.token = base, token
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        self.transcript = []

    def get(self, path):
        require(bool(re.fullmatch(r'/auth/me|/skill-editor/previews/[A-Za-z0-9-]+|/skills/[A-Za-z0-9-]+/versions|/patient-records/versions/[A-Za-z0-9-]+(?:/documents)?', path)),
            'read_api_path_forbidden')
        req = urllib.request.Request(self.base + path, method='GET',
            headers={'Authorization': 'Bearer ' + self.token, 'X-Forwarded-Proto': 'https'})
        with self.opener.open(req, timeout=30) as response:
            value = json.load(response)
        if isinstance(value, dict) and 'success' in value:
            require(value['success'] is True, 'api_read_failed')
            value = value['data']
        self.transcript.append(dict(method='GET', path=path, response_hash=digest(value)))
        return value


def read_token(path):
    if not path:
        require(sys.stdin.isatty(), 'token_file_or_interactive_terminal_required')
        return getpass.getpass('现有管理员会话 token（不回显）: ').strip()
    target = Path(path)
    info = target.stat()
    require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) & 0o077 == 0,
        'token_file_must_be_owner_only')
    require(not target.resolve().is_relative_to(WORK), 'token_file_must_stay_outside_repository')
    return target.read_text().strip()


def assert_listener(base):
    port = urlsplit(base).port or 80
    lines = subprocess.check_output(['lsof', '-nP', '-iTCP:' + str(port), '-sTCP:LISTEN', '-Fp'], text=True, timeout=5).splitlines()
    pids = {line[1:] for line in lines if line.startswith('p')}
    require(len(pids) == 1, 'unique_api_listener_required')
    cwd = subprocess.check_output(['lsof', '-a', '-p', next(iter(pids)), '-d', 'cwd', '-Fn'], text=True, timeout=5)
    # The local restart scripts start uvicorn from the repository root; both are the main worktree.
    require(bool({'n' + str(WORK), 'n' + str(WORK / 'backend')} & set(cwd.splitlines())), 'api_main_worktree_mismatch')


def connection_factory(settings, scope):
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    from psycopg.rows import dict_row
    pg = conninfo_to_dict(settings.pg_dsn)
    require(pg.get('host') == scope['pg_host'] and pg.get('dbname') == scope['pg_database']
        and int(pg.get('port', 5432)) == scope['pg_port']
        and not pg.get('service') and pg.get('hostaddr', scope['pg_host']) == scope['pg_host']
        and str(Path(settings.storage_root).resolve()) == scope['storage_root'], 'effective_database_or_storage_scope_mismatch')
    # libpq opens sockets in C, outside Python's socket audit hook. Pin hostaddr
    # explicitly so PGHOSTADDR or a service file cannot redirect this read.
    dsn = make_conninfo(**{**pg, 'hostaddr': scope['pg_host']})

    @contextmanager
    def readonly():
        with psycopg.connect(dsn, row_factory=dict_row,
                options='-c default_transaction_read_only=on -c statement_timeout=30000 -c application_name=b2_business_evidence_readonly') as conn:
            identity = conn.execute("SELECT current_database() AS db,current_setting('transaction_read_only') AS ro").fetchone()
            require(identity == dict(db=scope['pg_database'], ro='on'), 'readonly_business_database_required')
            try:
                yield conn
            finally:
                conn.rollback()
    return readonly


def run_identity(run, actor, domain=None):
    options = j(run.get('options_json'), {})
    require(run.get('run_purpose') == 'studio_eval' and options.get('_source') == 'skill_studio_preview',
        'existing_real_preview_required')
    require(run.get('user_id') == actor['user_id'] and run.get('caller_is_admin') == 1
        and actor['role'] == 'admin', 'original_admin_session_required')
    require(run.get('runtime_mode') == 'deep_agent' and run.get('execution_protocol') == 'tool_runtime_v1'
        and options.get('_packet_execution', {}).get('mode') == 'per_check_packet/v2', 'packet_v2_run_required')
    if domain is not None:
        types = {t for selection in options['_packet_execution'].get('source_rows', {}).get('selections', [])
                 for t in selection.get('data_types', [])}
        require(bool(types) and types <= DOMAIN_TYPES[domain], 'run_author_domain_mismatch')
    return options


class BusinessCollector(legacy.Collector):
    def __init__(self, domain, run_id, actor, api, connection, output):
        self.domain, self.actor, self.reader = domain, actor, api
        self.connection = connection
        self.repository_root, self.output_root = WORK, output
        self.state = dict(domain=domain, sample='existing:' + run_id, run_id=run_id)
        self.private = None
        self.bootstrap()

    def persist(self, **updates):
        # Raw API payloads, patient content and tokens never reach state files.
        self.state.update(updates)

    def call(self, method, path, body=None):
        require(method == 'GET' and body is None, 'collector_get_only')
        return self.reader.get(path)

    def bootstrap(self):
        from app.services.patient_record_publish_service import version_fingerprint
        from app.services.patient_record_runtime_source import snapshot_material
        from app.services.patient_record_snapshots import enumerate_source_rows
        from app.services.authoring_form_assembler import form_candidate_hash
        from app.core.forbidden_models import assert_model_allowed, assert_api_base_allowed
        with self.connection() as conn:
            run = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (self.state['run_id'],)).fetchone()
            require(run is not None, 'run_id_not_found')
            options = run_identity(run, self.actor, self.domain)
            frozen = options['_packet_execution']
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (run['skill_version_id'],)).fetchone()
            require(version is not None, 'saved_version_missing')
            content_hash = version_fingerprint(version)
            require(content_hash == frozen['content_hash'], 'saved_version_changed_since_run')
            inputs = j(run['inputs_json'], {}).get('general_input') or {}
            self.seed = inputs.get('encounter') or {}
            require(set(('encounter_id', 'version_id')) <= self.seed.keys(), 'bound_encounter_missing')
            source = conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s', (self.seed['version_id'],)).fetchone()
            require(source and source['encounter_id'] == self.seed['encounter_id'], 'source_identity_mismatch')
            snap, directory = snapshot_material(conn, source)
            rows = enumerate_source_rows(snap, directory, frozen['source_rows'])
            expected = len(rows['objects']) * len(frozen['checks'])
            meta = j(version.get('authoring_meta_json'), {})
            form_source = meta.get('form_source') or {}
            form = conn.execute('SELECT revision,generation_json FROM authoring_form_drafts WHERE form_draft_id=%s',
                (form_source['form_draft_id'],)).fetchone() if form_source.get('form_draft_id') else None
            generations = j(form['generation_json'], {}).get('generations', []) if form else []
            matches = [g for g in generations if (g.get('apply_result') or {}).get('version_id') == run['skill_version_id']]
            compiled_hash = None
            if len(matches) == 1:
                candidate_hash = form_candidate_hash(matches[0]['candidate'])
                if candidate_hash == form_source.get('candidate_hash'):
                    compiled_hash = candidate_hash
            descendants = conn.execute('''WITH RECURSIVE selected AS (
                SELECT run_id FROM general_runs WHERE run_id=%s UNION
                SELECT r.run_id FROM general_runs r JOIN selected s ON r.parent_run_id=s.run_id)
                SELECT run_id FROM selected''', (run['run_id'],)).fetchall()
            self.run_ids = [r['run_id'] for r in descendants]
            routes = conn.execute('''SELECT DISTINCT a.model_name,p.api_base FROM llm_call_audit a
                JOIN llm_provider p ON p.provider_id=a.provider_id WHERE a.run_id=ANY(%s)''', (self.run_ids,)).fetchall()
            for route in routes:
                assert_model_allowed(route['model_name'], where='business_evidence')
                assert_api_base_allowed(route['api_base'], where='business_evidence')
            require(bool(routes), 'persisted_provider_audit_required')
            self.persist(skill_id=run['skill_id'], skill_version_id=run['skill_version_id'],
                form_draft_id=form_source.get('form_draft_id'), revision=form['revision'] if form else None,
                generation_key=(form_source.get('runtime_bridge') or {}).get('generation_key'),
                checkpoint_id=(form_source.get('runtime_bridge') or {}).get('checkpoint_id'),
                checkpoint_hash=(form_source.get('runtime_bridge') or {}).get('checkpoint_hash'),
                confirmed_author_choices=dict(source_data_types=sorted({t for s in frozen['source_rows']['selections']
                    for t in s['data_types']}), source_selection_hash=digest(frozen['source_rows'])),
                source_preview=dict(identity=rows['identity'], object_count=len(rows['objects']),
                    check_count=len(frozen['checks']), item_count=expected),
                authoring_complete=compiled_hash is not None,
                preflight=dict(compiled_candidate_hash=compiled_hash, frozen_skill_hash=content_hash,
                    source_snapshot_hash=digest(snap['manifest']), source_parse_run_id=snap['parse_run_id'],
                    source_file_sha256=source['file_sha256'], **{k:frozen[k] for k in
                        ('route_identity', 'runtime_config', 'capacity_contract', 'extract_profile', 'references')}))
        self.call('GET', '/patient-records/versions/' + self.seed['version_id'])
        self.call('GET', '/patient-records/versions/' + self.seed['version_id'] + '/documents')
        versions = self.call('GET', '/skills/' + self.state['skill_id'] + '/versions')
        entries = versions if isinstance(versions, list) else versions['items']
        saved = next((v for v in entries if (v.get('skill_version_id') or v.get('version_id')) == self.state['skill_version_id']), None)
        require(saved is not None, 'saved_version_api_readback_missing')
        self.persist(saved_api_version_hash=digest(saved))

    def publish(self):
        # The inherited publisher expects only a hashed transcript on disk.
        # Keep it outside the repository and discard it immediately afterwards.
        import tempfile
        with tempfile.TemporaryDirectory(prefix='b2-business-transcript-') as directory:
            self.private = Path(directory)
            (self.private / 'api-transcript.jsonl').write_text(json.dumps(self.reader.transcript))
            return super().publish()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scope', required=True, help='repository-relative local_business scope JSON')
    parser.add_argument('--run-id', action='append', required=True, metavar='DOMAIN=RUN_ID',
        help='repeat for medication and laboratory; existing runs only')
    parser.add_argument('--api-base', default='http://127.0.0.1:8000/api/v1')
    parser.add_argument('--token-file', help='existing owner-only token file outside the repository; otherwise hidden prompt')
    parser.add_argument('--output-dir', default='tasks/b2-bizacc/evidence')
    args = parser.parse_args()
    scope = prepare.validate_scope(prepare.read(WORK, args.scope), root=WORK, branch=prepare.git('symbolic-ref', '--short', 'HEAD'))
    require(scope['environment'] == 'local_business', 'local_business_scope_required')
    output = prepare.safe_path(WORK, args.output_dir)
    require(output.is_relative_to(WORK / 'tasks/b2-bizacc'), 'business_evidence_output_required')
    require(not output.exists() or not any(output.iterdir()), 'fresh_evidence_output_required')
    selected = []
    for value in args.run_id:
        domain, sep, run_id = value.partition('=')
        require(sep and domain in ('medication', 'laboratory') and bool(re.fullmatch(r'[A-Za-z0-9-]+', run_id)), 'domain_run_id_required')
        selected.append((domain, run_id))
    require(len({d for d, _ in selected}) == len(selected) and len({r for _, r in selected}) == len(selected), 'duplicate_domain_or_run_id')
    logging.disable(logging.CRITICAL)
    os.environ['LLM_ENABLED'] = 'false'
    from app.core.config import get_settings
    get_settings.cache_clear()
    settings = get_settings()
    connection = connection_factory(settings, scope)
    # The collector may reach only this local API and PostgreSQL, never a model,
    # Redis, Qdrant or a remote machine. No DNS/proxy/redirect escape.
    allowed = {('127.0.0.1', urlsplit(args.api_base).port or 80), (scope['pg_host'], scope['pg_port'])}
    def local_only(event, values):
        if event == 'socket.connect':
            address = values[1]
            if not (isinstance(address, tuple) and address[:2] in allowed):
                raise PermissionError('business_collector_network_forbidden')
    sys.addaudithook(local_only)
    assert_listener(args.api_base)
    token = read_token(args.token_file)
    require(bool(token), 'admin_token_required')
    api = ReadAPI(args.api_base, token)
    actor = api.get('/auth/me')
    require(actor['role'] == 'admin', 'real_admin_required')
    snapshot = prepare.collect_snapshot()
    runs = []
    for domain, run_id in selected:
        collector = BusinessCollector(domain, run_id, actor, api, connection, output)
        collector.collect(connection=connection, run_ids=collector.run_ids)
        runs.append(collector.publish())
    authorization = prepare.AUTHORIZATIONS['local_business']
    save(output / 'binding-snapshot.json', snapshot)
    save(output / 'dataset.json', dict(phase='admin', approval_scope=scope, authorization_ref=authorization,
        run_ids=[r for _, r in selected], source='existing local-business admin preview runs; no new executions'))
    manifest = dict(phase='admin', approval_scope=scope, authorization_ref=authorization,
        **{k:snapshot[k] for k in ('code_revision', 'dependencies', 'bindings', 'snapshot_hash')},
        dataset_ref=str((output / 'dataset.json').relative_to(WORK)), runs=runs,
        collector_ref='tasks/b2-bizacc/collect_admin_evidence.py', collector_sha256=digest(Path(__file__).read_bytes()))
    errors = prepare.validate_evidence(manifest, snapshot, root=WORK, scope=scope)
    if prepare.collect_snapshot()['snapshot_hash'] != snapshot['snapshot_hash']:
        errors.append('current_binding_snapshot_drift_during_collection')
    manifest['completeness_errors'] = errors
    save(output / 'admin-evidence.json', manifest)
    print(json.dumps(dict(manifest=str((output / 'admin-evidence.json').relative_to(WORK)),
        completeness_errors=errors, new_model_calls=0, database_writes=0), ensure_ascii=False))
    return 1 if errors else 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        # HTTP/SQL/validation exceptions may contain patient text or credentials.
        print('business evidence failed: ' + (str(exc) if isinstance(exc, legacy.Stop) else type(exc).__name__), file=sys.stderr)
        raise SystemExit(2)
