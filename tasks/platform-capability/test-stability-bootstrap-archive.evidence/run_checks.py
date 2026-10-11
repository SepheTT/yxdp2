"""Task-local serial runner: fresh DB, activity gate, redacted logs, cleanup."""
import ast
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid
from urllib.parse import urlsplit, urlunsplit

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent

# Use the existing local-only test fixture defaults without importing its
# bootstrap or putting connection credentials into the delivered helper.
_tree = ast.parse((ROOT / 'backend/tests/support/test_env.py').read_text())
_default = next(ast.literal_eval(node.value) for node in _tree.body
                if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name)
                and target.id == 'DEFAULT_TEST_PG_DSN' for target in node.targets))
_connection_parts = conninfo_to_dict(_default)
_connection_url = urlsplit(_default)


def admin():
    return psycopg.connect(make_conninfo(**{**_connection_parts, 'dbname': 'postgres'}),
                           autocommit=True, connect_timeout=5)


def redact(line):
    line = re.sub(r"(?:postgres(?:ql)?|redis|rediss)://[^\s'\"<>]+", "[connection-redacted]", line)
    return re.sub(r"(?i)((?:api[_-]?key|authorization|password|secret|token)['\"]?\s*[=:]\s*)[^\s,}]+",
                  r"\1[redacted]", line)


def main():
    label, *command = sys.argv[1:]
    with open('/tmp/yxdp2-test-stability-bootstrap-archive.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            with admin() as conn:
                count = conn.execute('SELECT count(*) FROM pg_stat_activity').fetchone()[0]
            print(f'pg_stat_activity={count}', flush=True)
            with (OUT / 'activity-gate.jsonl').open('a') as report:
                report.write(json.dumps(dict(label=label, count=count, time=time.time())) + '\n')
            if count < 45:
                break
            time.sleep(60)
        name = f'teststab_{uuid.uuid4().hex[:12]}_test'
        test_dsn = urlunsplit((_connection_url.scheme, _connection_url.netloc,
                              '/' + name, _connection_url.query, _connection_url.fragment))
        env = dict(os.environ, TEST_PG_DSN=test_dsn,
                   YXDP2_TEST_MODE='1', LLM_MOCK_MODE='true', MODEL_REGISTRY_ENABLED='false',
                   PYTHONPATH=f'{ROOT}/backend:{ROOT}', PYTHONPYCACHEPREFIX='/tmp/teststab-pycache',
                   TEST_ISOLATION_REPORT_DIR=str(OUT / ('isolation-' + label)),
                   PYTHON_BIN=sys.executable,
                   FRONTEND_TEST_NODE_MODULES='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules')
        start = time.monotonic()
        code = None
        try:
            with admin() as conn:
                conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
            with (OUT / (label + '.log')).open('w') as log:
                process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                           stderr=subprocess.STDOUT, text=True)
                for line in process.stdout:
                    log.write(redact(line))
                    log.flush()
                code = process.wait()
        finally:
            with admin() as conn:
                conn.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(name)))
                gone = conn.execute('SELECT count(*) FROM pg_database WHERE datname=%s', (name,)).fetchone()[0] == 0
            result = dict(label=label, exit_code=code, seconds=round(time.monotonic()-start, 3),
                          database=name, database_deleted=gone)
            (OUT / (label + '-result.json')).write_text(json.dumps(result, indent=2) + '\n')
            print(json.dumps(result), flush=True)
        return code


if __name__ == '__main__':
    raise SystemExit(main())
