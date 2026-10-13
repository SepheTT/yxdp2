"""Resource-gated offline checks; credentials stay in memory and out of logs."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from urllib.parse import quote
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from app.core.config import get_settings

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
MODE = sys.argv[1]
parts = conninfo_to_dict(get_settings().pg_dsn)
parts['dbname'] = 'postgres'
name = 'runtime_ownership_20261013_test'
with psycopg.connect(make_conninfo(**parts), autocommit=True) as admin:
    if MODE == 'cleanup':
        admin.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(name)))
        print('test database removed', flush=True)
        sys.exit()
    with open('/tmp/yxdp2-test-all.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        while True:
            count = admin.execute('SELECT count(*) FROM pg_stat_activity').fetchone()[0]
            with (OUT / 'resource-gates.jsonl').open('a') as log:
                log.write(json.dumps({'mode': MODE, 'pg_stat_activity': count, 'at': time.time()}) + '\n')
            print('pg_stat_activity', count, flush=True)
            if count < 45: break
            time.sleep(60)
        if not admin.execute('SELECT 1 FROM pg_database WHERE datname=%s', (name,)).fetchone():
            admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        parts['dbname'] = name
        env = {k: v for k, v in os.environ.items() if k in ('PATH', 'HOME', 'TMPDIR', 'LANG', 'LC_ALL')}
        test_connection = 'postgresql://' + quote(parts.get('user', ''), safe='') + ':' + quote(parts.get('password', ''), safe='') + '@' + parts.get('host', '127.0.0.1') + ':' + parts.get('port', '5432') + '/' + name
        env.update(TEST_PG_DSN=test_connection, YXDP2_TEST_MODE='1', LLM_MOCK_MODE='true',
                   MODEL_REGISTRY_ENABLED='false', PYTHON_BIN=sys.executable,
                   PYTHONPATH=str(ROOT / 'backend') + ':' + str(ROOT),
                   PYTHONPYCACHEPREFIX='/tmp/runtime-ownership-test-pycache',
                   TEST_ISOLATION_REPORT_DIR=str(OUT / ('isolation-' + MODE)),
                   AGENT_RUNTIME_TEST_NODE_BIN=str(OUT / 'node-spec.sh'))
        if MODE == 'red':
            code = '''from tests.support import test_env
import subprocess, unittest
from app.services import agent_runtime_async_tool_service as async_tools
from app.services import agent_default_tool_executor_service as executor
for module in (async_tools, executor):
    path = 'backend/app/services/' + module.__name__.split('.')[-1] + '.py'
    source = subprocess.check_output(['git','show','HEAD:' + path], text=True)
    exec(compile(source, path, 'exec'), module.__dict__)
suite=unittest.defaultTestLoader.loadTestsFromName('tests.unit.test_runtime_instance_job_ownership')
r=unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(0 if r.wasSuccessful() and not r.skipped else 1)
'''
            cmd = [sys.executable, '-c', code]
        elif MODE == 'focused':
            modules = ['tests.unit.' + p.stem for p in sorted((ROOT / 'backend/tests/unit').glob('test_*.py'))
                       if any(name in p.read_text() for name in ('agent_runtime_async_tool_service', 'agent_default_tool_executor_service', 'agent_runtime_job_ownership_service'))]
            modules += ['tests.unit.test_agent_runtime_reconciler']
            (OUT / 'focused-modules.json').write_text(json.dumps(modules, indent=2) + '\n')
            cmd = [sys.executable, '-m', 'unittest', *modules, '-v']
        elif MODE == 'dom-recheck':
            cmd = [sys.executable, '-m', 'unittest', 'tests.unit.test_library_batch_doc_type_dom', '-v']
        elif MODE == 'platform':
            cmd = ['bash', 'scripts/acceptance/run_platform_acceptance.sh']
        else: raise ValueError('unknown offline mode')
        sensitive = [v for k, v in os.environ.items() if any(word in k.upper() for word in ('KEY', 'TOKEN', 'SECRET', 'PASSWORD', 'DSN', 'PASS')) and v]
        sensitive.append(env['TEST_PG_DSN'])
        started = time.time()
        with (OUT / (MODE + '.log')).open('w') as log:
            proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            for line in proc.stdout:
                for value in sensitive: line = line.replace(value, '[redacted]')
                line = re.sub(r'(?:postgres(?:ql)?|redis)://[^\s]+', '[redacted connection]', line)
                log.write(line)
                log.flush()
            rc = proc.wait()
        summary = {'exit_code': rc, 'seconds': round(time.time() - started, 3)}
        (OUT / (MODE + '-exit.json')).write_text(json.dumps(summary, indent=2) + '\n')
        print(MODE, summary, flush=True)
        sys.exit(rc)
