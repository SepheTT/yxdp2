"""One isolated suite at a time; never reads environment files or prints credentials."""
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid
import tempfile
import shutil
import fcntl
from sqlalchemy.engine import URL
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo, conninfo_to_dict

ROOT=Path(__file__).resolve().parents[3]
PY='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python'
mode=sys.argv[1]
suite_lock=(ROOT/'tasks/platform-capability/scope2a-evidence/.suite.lock').open('w')
fcntl.flock(suite_lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
name='scope2a_'+uuid.uuid4().hex[:10]+'_test'
scratch=Path(tempfile.mkdtemp(prefix='scope2a-offline-'))
with psycopg.connect(dbname='postgres',user='postgres',autocommit=True) as conn:
    while True:
        n=conn.execute('SELECT count(*) FROM pg_stat_activity').fetchone()[0]
        print('pg_stat_activity',n,flush=True)
        if n<45:break
        time.sleep(60)
    conn.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
try:
    parts=conninfo_to_dict(os.environ.get('PG_DSN',''))
    test_url=URL.create('postgresql',username='postgres',password=parts.get('password'),host='127.0.0.1',port=5432,database=name).render_as_string(hide_password=False)
    # The loader supplies database authentication only. Production feature flags
    # and recording paths must not select another QA engine in offline tests.
    env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','TMPDIR','LANG','LC_ALL')}
    env.update(PYTHON_BIN=PY,TEST_PG_DSN=test_url,
        PYTHONPATH=str(ROOT/'backend')+':'+str(ROOT),YXDP2_TEST_MODE='1',PYTHONPYCACHEPREFIX='/tmp/scope2a-pycache',
        DOCUMENT_IR_STORAGE_ROOT=str(scratch/'document-ir'))
    if mode=='all':cmd=['bash','scripts/test-all.sh']
    elif mode=='platform':cmd=['bash','scripts/acceptance/run_platform_acceptance.sh']
    else:cmd=[PY,'-m','unittest',*sys.argv[2:],'-q']
    with (ROOT/'tasks/platform-capability/scope2a-evidence'/f'{mode}-tests.log').open('w') as log:
        done=subprocess.run(cmd,cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
    print('suite',mode,'exit',done.returncode,flush=True)
finally:
    with psycopg.connect(dbname='postgres',user='postgres',autocommit=True) as conn:
        conn.execute('SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s AND pid<>pg_backend_pid()',(name,))
        conn.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))
    print('isolated_test_database_deleted',flush=True)
    shutil.rmtree(scratch)
sys.exit(done.returncode)
