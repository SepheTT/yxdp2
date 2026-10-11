"""Serial isolated tests. Outputs only counts, enum codes and hashes."""
import fcntl, json, os, subprocess, sys, time, uuid, tempfile, shutil
from pathlib import Path
import psycopg
from psycopg import sql
from sqlalchemy.engine import URL
ROOT=Path(__file__).resolve().parents[3]
HERE=Path(__file__).resolve().parent
PY='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python'
mode=sys.argv[1]
lock=Path('/tmp/yxdp2-offline-suite.lock').open('a')
fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
name='local_rules_'+uuid.uuid4().hex[:10]+'_test'
scratch=Path(tempfile.mkdtemp(prefix='local-rules-offline-'))
capacity=[]
with psycopg.connect(dbname='postgres',user='postgres',autocommit=True) as c:
    while True:
        n=c.execute('SELECT count(*) FROM pg_stat_activity').fetchone()[0]
        capacity.append(n);print('pg_stat_activity',n,flush=True)
        if n<45:break
        time.sleep(60)
    c.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
(HERE/(mode+'-capacity.json')).write_text(json.dumps(dict(counts=capacity,threshold=45)))
try:
    env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','TMPDIR','LANG','LC_ALL')}
    env.update(PYTHON_BIN=PY,TEST_PG_DSN=URL.create('postgresql',username='postgres',password='postgres',host='127.0.0.1',port=5432,database=name).render_as_string(hide_password=False),
        PYTHONPATH=str(ROOT/'backend')+':'+str(ROOT),YXDP2_TEST_MODE='1',PYTHONPYCACHEPREFIX='/tmp/local-rules-pycache',DOCUMENT_IR_STORAGE_ROOT=str(scratch/'document-ir'))
    cmd=['bash','scripts/acceptance/run_platform_acceptance.sh'] if mode.startswith('platform') else [PY,str(HERE/'verify_legacy_bytes.py')] if mode=='legacy' else [PY,'-m','unittest',*sys.argv[2:],'-v']
    started=time.monotonic()
    with (HERE/(mode+'-tests.log')).open('w') as log:
        done=subprocess.run(cmd,cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
    print(json.dumps(dict(suite=mode,exit=done.returncode,seconds=round(time.monotonic()-started,2))),flush=True)
finally:
    with psycopg.connect(dbname='postgres',user='postgres',autocommit=True) as c:
        while c.execute('SELECT count(*) FROM pg_stat_activity WHERE datname=%s',(name,)).fetchone()[0]:
            time.sleep(2)
        c.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))
        deleted=c.execute('SELECT 1 FROM pg_database WHERE datname=%s',(name,)).fetchone() is None
    (HERE/(mode+'-cleanup.json')).write_text(json.dumps(dict(database=name,deleted=deleted)))
    shutil.rmtree(scratch)
sys.exit(done.returncode)
