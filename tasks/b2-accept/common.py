"""Local acceptance harness; never prints connection strings or credentials."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PRIVATE = HERE / '.private'
ROOT = Path.home() / '.yxdp2/b2-accept'
PYTHON = Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python')
SOURCE_REPO = Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
PATCH = HERE / 'approval-patch-final.json'
DB = 'yxdp2_b2_accept'
ROLE = 'yxdp2_b2_accept'
REDIS_PORT = 6391
API = 'http://127.0.0.1:8111/api/v1'


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()
    return hashlib.sha256(value).hexdigest()


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + '\n')
    path.chmod(0o600)


def config():
    return json.loads((PRIVATE / 'env.json').read_text())


def install_env(*, allow_models=False):
    """Drop inherited app configuration and suppress both repository .env loaders."""
    import sys
    values = config()
    keep = {k: os.environ[k] for k in ('PATH', 'HOME', 'USER', 'TMPDIR', 'LANG') if k in os.environ}
    os.environ.clear()
    os.environ.update(keep)
    os.environ.update(values)
    os.environ['PYTHONDONTWRITEBYTECODE'] = '1'
    os.environ['B2_ACCEPT_ALLOW_MODELS'] = '1' if allow_models else '0'
    os.environ['LLM_ENABLED'] = 'true' if allow_models else 'false'
    sys.path.insert(0, str(REPO / 'backend'))
    from app.core import config as app_config
    app_config._load_env_file = lambda path: None
    settings = app_config.get_settings()
    from psycopg.conninfo import conninfo_to_dict
    info = conninfo_to_dict(settings.pg_dsn)
    assert info['dbname'] == DB and info['user'] == ROLE and info['host'] == '127.0.0.1'
    assert settings.storage_root.resolve() == ROOT / 'storage'
    assert settings.redis_url == f'redis://127.0.0.1:{REDIS_PORT}/0'
    return settings


def source_env():
    """Parse only to obtain the explicitly selected fields; do not load into os.environ."""
    from dotenv import dotenv_values
    result = {}
    for path in (SOURCE_REPO / 'backend/.env', SOURCE_REPO / '.env'):
        if path.exists():
            result.update({k: v for k, v in dotenv_values(path).items() if v is not None})
    return result


def source_conn(*, maintenance=False):
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    from psycopg.rows import dict_row
    values = source_env()
    info = conninfo_to_dict(values.get('PG_DSN', 'postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review'))
    assert info.get('host') in ('127.0.0.1', 'localhost') and info.get('dbname') == 'pharmacy_review'
    if maintenance:
        info['dbname'] = 'postgres'
        options = '-c application_name=b2_accept_maintenance'
    else:
        options = '-c default_transaction_read_only=on -c statement_timeout=10000 -c lock_timeout=1000 -c application_name=b2_accept_source_readonly'
    return psycopg.connect(make_conninfo(**info), options=options, row_factory=dict_row, autocommit=maintenance)


def api(method, path, *, token=None, body=None, version=None, idempotency_key=None):
    import urllib.request
    request = urllib.request.Request(API + path, method=method)
    request.add_header('Content-Type', 'application/json')
    # Existing admin API requires this header even on the loopback development origin.
    request.add_header('X-Forwarded-Proto', 'https')
    if token:
        request.add_header('Authorization', 'Bearer ' + token)
    if version is not None:
        request.add_header('If-Match', '"' + str(version) + '"')
    if idempotency_key is not None:
        request.add_header('Idempotency-Key', idempotency_key)
    if body is not None:
        request.data = json.dumps(body, ensure_ascii=False).encode()
    with urllib.request.urlopen(request, timeout=90) as response:
        data = json.load(response)
    # Most routes use the {success, data} envelope; saved-version preview
    # detail/cancel return the object directly.
    if not (isinstance(data, dict) and 'success' in data):
        return data
    if not data['success']:
        raise RuntimeError('API returned failure: ' + str(data.get('error', {}).get('code', 'unknown')))
    return data['data']


def login(which):
    account = json.loads((PRIVATE / 'accounts.json').read_text())[which]
    return api('POST', '/auth/login', body={k: account[k] for k in ('username', 'password')})['token']
