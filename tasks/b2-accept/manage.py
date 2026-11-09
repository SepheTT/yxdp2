#!/usr/bin/env python3
"""Bounded lifecycle for the B2 acceptance database and loopback processes."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time

from common import API, DB, HERE, PATCH, PRIVATE, PYTHON, REDIS_PORT, REPO, ROLE, ROOT, config, digest, install_env, save, source_conn, source_env


def init():
    from psycopg import sql
    from urllib.parse import quote
    os.umask(0o077)
    PRIVATE.mkdir(parents=True, exist_ok=True, mode=0o700)
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    PRIVATE.chmod(0o700)
    ROOT.chmod(0o700)
    assert not (PRIVATE / 'env.json').exists(), 'Already initialized; do not replace existing credentials'
    password = secrets.token_urlsafe(32)
    accounts = {kind: {'username': 'b2_accept_' + kind, 'password': secrets.token_urlsafe(24)} for kind in ('admin', 'member')}
    env = source_env()
    key = env.get('SETTINGS_ENCRYPTION_KEY')
    assert key, 'Missing source encryption key; encrypted provider must remain compatible'
    values = {
        'PG_DSN': f'postgresql://{ROLE}:{quote(password, safe="")}@127.0.0.1:5432/{DB}?application_name=b2_accept',
        'STORAGE_ROOT': str(ROOT / 'storage'),
        'EXTERNAL_ARTIFACT_ROOT': str(ROOT / 'external'),
        'SKILL_ASSET_REPO_ROOT': str(ROOT / 'skill-assets'),
        'SANDBOX_STAGED_DIR': str(ROOT / 'staged'),
        'SANDBOX_HOST_STORAGE_ROOT': str(ROOT / 'storage'),
        'DOCKER_HOST': 'unix://' + str(ROOT / 'disabled-docker.sock'),
        'REDIS_URL': f'redis://127.0.0.1:{REDIS_PORT}/0',
        'QDRANT_URL': 'http://127.0.0.1:1',
        'QDRANT_COLLECTION': 'yxdp2_b2_accept_chunks',
        'VECTOR_BACKEND': 'local', 'RERANKER_ENABLED': 'false',
        'KNOWLEDGE_DOCUMENT_VISUAL_POLICY': 'disabled', 'KNOWLEDGE_DOCUMENT_VISUAL_MODE': 'off',
        'LLM_MOCK_MODE': 'false', 'LLM_ENABLED': 'false', 'MODEL_REGISTRY_ENABLED': 'true',
        'LLM_API_BASE': 'http://127.0.0.1:1/v1', 'LLM_API_KEY': '', 'LLM_MODEL_NAME': 'qwen3.6-35b-a3b',
        'LLM_ENABLE_THINKING': 'true', 'LLM_REASONING_SPLIT': 'true',
        'SETTINGS_ENCRYPTION_KEY': key, 'JWT_SECRET': secrets.token_urlsafe(48),
        'AUTH_DEBUG_MODE': 'false', 'AUTH_USER_TOKENS': '',
        'INITIAL_ADMIN_USERNAME': accounts['admin']['username'], 'INITIAL_ADMIN_PASSWORD': accounts['admin']['password'],
        'PATIENT_RECORD_FACTS_ENABLED': 'false', 'PATIENT_RECORD_QA_COMPARISON_ENABLED': 'false',
        'AGENT_RUNTIME_ENABLED': 'false', 'MINERU_ENABLED': 'false', 'VLM_OCR_ENABLED': 'false',
        'FEATURE_SKILL_STUDIO': 'true', 'FEATURE_GENERAL_ENGINE': 'true',
        'FEATURE_GENERAL_WORKFLOW_V2': 'true', 'FEATURE_CHAT': 'false', 'FEATURE_MCP': 'false',
        'FEATURE_SCHEDULER': 'false', 'STUDIO_TOKEN_SECRET': secrets.token_urlsafe(48),
        'CORS_ALLOW_ORIGINS': 'http://127.0.0.1:3111', 'CORS_ALLOW_ORIGIN_REGEX': '^http://127\\.0\\.0\\.1:3111$',
        'PG_POOL_MIN_SIZE': '1', 'PG_POOL_MAX_SIZE': '8',
    }
    for directory in ('storage/uploads', 'storage/parsed', 'storage/reports', 'external', 'skill-assets', 'staged', 'redis', 'logs', 'pids'):
        (ROOT / directory).mkdir(parents=True, exist_ok=True, mode=0o700)
    # All administrative DDL is issued against the maintenance DB, never the source DB.
    with source_conn(maintenance=True) as conn:
        assert not conn.execute('SELECT 1 FROM pg_database WHERE datname=%s', (DB,)).fetchone(), 'Database already exists'
        assert not conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (ROLE,)).fetchone(), 'Role already exists'
        conn.execute(sql.SQL('CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION').format(sql.Identifier(ROLE), sql.Literal(password)))
        conn.execute(sql.SQL('CREATE DATABASE {} OWNER {}').format(sql.Identifier(DB), sql.Identifier(ROLE)))
        conn.execute(sql.SQL('REVOKE CONNECT ON DATABASE {} FROM PUBLIC').format(sql.Identifier(DB)))
    save(PRIVATE / 'accounts.json', accounts)
    save(PRIVATE / 'env.json', values)
    save(PRIVATE / 'ownership.json', {'database': DB, 'role': ROLE, 'root': str(ROOT), 'repo': str(REPO), 'created_at': time.time()})
    print('Initialized private database, restricted role, directories and credentials')


def initialize_schema():
    install_env()
    from app.core.database import init_db, close_pool
    init_db()
    close_pool()
    print('Initialized standard production database schema in private DB')


def registry_seed():
    import psycopg
    from psycopg.rows import dict_row
    from psycopg import sql
    from psycopg.types.json import Jsonb
    # Only the approved SKU and its provider; never copy a provider key in plaintext.
    with source_conn() as source:
        source.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
        assert source.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'] == 'on'
        models = source.execute('SELECT * FROM llm_model_registry WHERE model_name=%s', ('qwen3.6-35b-a3b',)).fetchall()
        assert len(models) == 1
        model = dict(models[0])
        provider = dict(source.execute('SELECT * FROM llm_provider WHERE provider_id=%s', (model['provider_id'],)).fetchone())
        assert 'minimax' not in provider['api_base'].lower() and 'minimax' not in model['model_name'].lower()
        source.rollback()
    with psycopg.connect(config()['PG_DSN'], row_factory=dict_row) as dest:
        for table, row, excluded in [('llm_provider', provider, set()), ('llm_model_registry', model, {'model_capacity'})]:
            data = {k: v for k, v in row.items() if k not in excluded}
            # A sole enabled model must be the initial default to satisfy the existing startup invariant.
            if table == 'llm_model_registry':
                data['is_default_chat'] = True
                data['is_bootstrap'] = False
            columns = list(data)
            dest.execute(sql.SQL('INSERT INTO {} ({}) VALUES ({})').format(sql.Identifier(table), sql.SQL(',').join(map(sql.Identifier, columns)), sql.SQL(',').join(sql.Placeholder() for _ in columns)), [Jsonb(v) if isinstance(v, (dict, list)) else v for v in data.values()])
    save(PRIVATE / 'registry-seed.json', {'model_id': model['model_id'], 'model_name': model['model_name'], 'provider_id': provider['provider_id'], 'endpoint_sha256': digest(provider['api_base'].encode()), 'cipher_sha256': digest(provider['api_key_cipher'].encode()), 'model_capacity': None, 'routes_copied': 0})
    print('Copied one approved model and encrypted provider; capacity omitted; no routes copied')


def spawn(name, args, cwd, env):
    logfile = ROOT / 'logs' / (name + '.log')
    with logfile.open('ab') as log:
        child = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    save(ROOT / 'pids' / (name + '.json'), {'pid': child.pid, 'args': args, 'cwd': str(cwd), 'created_at': time.time()})
    return child.pid


def start(allow_models=False):
    for port in (8111, 3111, REDIS_PORT):
        with socket.socket() as sock:
            assert sock.connect_ex(('127.0.0.1', port)), f'Port {port} is occupied; refusing to replace listener'
    source_hashes = {}
    for source_root in (REPO / 'backend/app', REPO / 'frontend/src'):
        for path in source_root.rglob('*'):
            if path.is_file() and '__pycache__' not in path.parts:
                source_hashes[str(path.relative_to(REPO))] = digest(path.read_bytes())
    dependencies = {}
    for relative in ('backend/pyproject.toml', 'backend/uv.lock', 'frontend/package-lock.json', 'frontend/package.json'):
        path = REPO / relative
        if path.is_file():
            dependencies[relative] = digest(path.read_bytes())
    save(ROOT / 'runtime-source-manifest.json', {'source_hashes': source_hashes, 'source_tree_sha256': digest(source_hashes), 'dependencies': dependencies, 'python': str(PYTHON)})
    env = {k: os.environ[k] for k in ('PATH', 'HOME', 'USER', 'TMPDIR', 'LANG') if k in os.environ}
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    env['B2_ACCEPT_ALLOW_MODELS'] = '1' if allow_models else '0'
    (ROOT / 'redis/redis.conf').write_text(f'bind 127.0.0.1\nprotected-mode yes\nport {REDIS_PORT}\ndir {ROOT / "redis"}\nsave ""\nappendonly no\n')
    pids = {'redis': spawn('redis', [shutil.which('redis-server') or '/opt/homebrew/bin/redis-server', str(ROOT / 'redis/redis.conf')], ROOT, env)}
    pids['backend'] = spawn('backend', [str(PYTHON), str(HERE / 'runtime.py'), 'backend'], REPO / 'backend', env)
    for _ in range(120):
        try:
            import urllib.request
            with urllib.request.urlopen('http://127.0.0.1:8111/health', timeout=1) as response:
                if response.status == 200:
                    break
        except Exception:
            time.sleep(1)
    else:
        raise RuntimeError('Backend health timeout; inspect private backend.log; own processes retained for diagnosis')
    pids['snapshot-worker'] = spawn('snapshot-worker', [str(PYTHON), str(HERE / 'runtime.py'), 'snapshot-worker'], REPO / 'backend', env)
    frontend_root = ROOT / 'frontend'
    frontend_root.mkdir(exist_ok=True)
    for name in ('node_modules',):
        target = frontend_root / name
        if not target.exists():
            target.symlink_to(REPO / 'frontend' / name, target_is_directory=True)
    # Next's route scanner does not recurse a symlinked src tree reliably.
    # Copy the small source/static trees; keep dependencies read-only and shared.
    for name in ('src', 'public'):
        target = frontend_root / name
        if target.is_symlink():
            target.unlink()
        elif target.exists():
            shutil.rmtree(target)
        shutil.copytree(REPO / 'frontend' / name, target)
    for name in ('package.json', 'next.config.js', 'tsconfig.json', 'next-env.d.ts', 'postcss.config.js', 'tailwind.config.ts'):
        source = REPO / 'frontend' / name
        if source.exists():
            shutil.copyfile(source, frontend_root / name)
    frontend_env = {**env, 'NEXT_DIST_DIR': '.next-dev-3111', 'NEXT_PUBLIC_API_BASE_URL': API, 'API_INTERNAL_URL': API, 'API_PROXY_TARGET': 'http://127.0.0.1:8111', 'NEXT_TELEMETRY_DISABLED': '1', 'WATCHPACK_POLLING': '1000'}
    # Invoke Next directly: the repo wrapper deletes .next unconditionally.
    pids['frontend'] = spawn('frontend', [shutil.which('node'), str(REPO / 'frontend/node_modules/next/dist/bin/next'), 'dev', '--hostname', '127.0.0.1', '--port', '3111'], frontend_root, frontend_env)
    identity = {'pids': pids, 'allow_models': allow_models, 'env_sha256': digest(config()), 'source_tree_sha256': digest(source_hashes), 'dependency_hashes': dependencies, 'head': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=REPO, text=True).strip(), 'config_paths': {k: v for k, v in config().items() if k in ('STORAGE_ROOT', 'EXTERNAL_ARTIFACT_ROOT', 'SKILL_ASSET_REPO_ROOT', 'SANDBOX_STAGED_DIR', 'REDIS_URL', 'QDRANT_URL', 'QDRANT_COLLECTION', 'DOCKER_HOST')}, 'frontend_api': API, 'dist': str(frontend_root / frontend_env['NEXT_DIST_DIR']), 'started_at': time.time()}
    save(ROOT / 'runtime-identity.json', identity)
    print(json.dumps(identity, ensure_ascii=False, indent=2))


def stop():
    for name in ('frontend', 'snapshot-worker', 'backend', 'redis'):
        path = ROOT / 'pids' / (name + '.json')
        if not path.exists():
            continue
        record = json.loads(path.read_text())
        pid = int(record['pid'])
        result = subprocess.run(['lsof', '-t', str(ROOT / 'logs' / (name + '.log'))], text=True, capture_output=True)
        if result.returncode == 1 and not result.stdout.strip():
            continue  # Already stopped.
        result.check_returncode()
        for holder in set(int(v) for v in result.stdout.split()):
            cwd = subprocess.check_output(['lsof', '-a', '-p', str(holder), '-d', 'cwd', '-Fn'], text=True)
            expected_cwds = {record['cwd']}
            if name == 'redis':
                expected_cwds.add(str(ROOT / 'redis'))
            assert any('n' + expected in cwd.splitlines() for expected in expected_cwds), 'Log holder cwd changed'
            killed = subprocess.run(['/bin/kill', '-TERM', str(holder)], capture_output=True)
            if killed.returncode:
                still_present = subprocess.run(['lsof', '-a', '-p', str(holder), '-d', 'cwd', '-Fn'], capture_output=True)
                if still_present.returncode == 0:
                    killed.check_returncode()
    for _ in range(15):
        occupied = []
        for port in (8111, 3111, REDIS_PORT):
            with socket.socket() as sock:
                if not sock.connect_ex(('127.0.0.1', port)):
                    occupied.append(port)
        if not occupied:
            print('Acceptance listeners stopped; private DB/files retained')
            return
        time.sleep(1)
    raise RuntimeError('Acceptance ports still occupied; no automatic force kill')


def destroy():
    from psycopg import sql
    ownership = json.loads((PRIVATE / 'ownership.json').read_text())
    assert ownership['database'] == DB and ownership['root'] == str(ROOT)
    for port in (8111, 3111, REDIS_PORT):
        with socket.socket() as sock:
            assert sock.connect_ex(('127.0.0.1', port)), 'Stop acceptance processes and verify ports before destroy'
    assert ROOT.resolve() == Path.home() / '.yxdp2/b2-accept' and not ROOT.is_symlink()
    with source_conn(maintenance=True) as conn:
        # Do not terminate other sessions implicitly; DROP fails if any remain.
        conn.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(DB)))
        conn.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(ROLE)))
    shutil.rmtree(ROOT)
    shutil.rmtree(PRIVATE)
    print('Destroyed only acceptance DB, role, runtime directory and private evidence')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['init', 'schema', 'registry-seed', 'start', 'stop', 'destroy'])
    parser.add_argument('--allow-models', action='store_true', help='Only Claude may use after the route fix and approval gates; never in E1')
    args = parser.parse_args()
    try:
        if args.action == 'start':
            start(args.allow_models)
        else:
            globals()[{'schema': 'initialize_schema', 'registry-seed': 'registry_seed'}.get(args.action, args.action)]()
    except Exception as exc:
        # Exception text from libpq/HTTP may contain a DSN or patient text.
        import traceback
        save(PRIVATE / 'last-error.json', {'action': args.action, 'exception_type': type(exc).__name__, 'frames': [{'file': f.filename, 'line': f.lineno, 'name': f.name} for f in traceback.extract_tb(exc.__traceback__)]})
        print('FAILED: ' + type(exc).__name__ + '; no secret-bearing exception text printed', file=sys.stderr)
        sys.exit(1)
