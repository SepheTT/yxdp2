import os, sys, subprocess, time, json, fcntl
from pathlib import Path
import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg import sql
ROOT=Path(__file__).resolve().parents[3]
OUT=Path(__file__).resolve().parent
parts=conninfo_to_dict(os.environ['PG_DSN'])
parts['dbname']='postgres'
admin=psycopg.connect(make_conninfo(**parts),autocommit=True)
name='drtasks_20261010_test'
mode=sys.argv[1]
if mode=='cleanup':
 admin.execute(sql.SQL('DROP DATABASE IF EXISTS {} WITH (FORCE)').format(sql.Identifier(name)))
 print('task test database removed')
 sys.exit()
with open('/tmp/yxdp2-test-all.lock','w') as lock:
 fcntl.flock(lock,fcntl.LOCK_EX)
 while True:
  count=admin.execute('SELECT count(*) FROM pg_stat_activity').fetchone()[0]
  with (OUT/'test-gate.jsonl').open('a') as log: log.write(json.dumps({'at':time.time(),'mode':mode,'pg_stat_activity':count})+'\n')
  print('pg_stat_activity',count,flush=True)
  if count<45: break
  time.sleep(60)
 if not admin.execute('SELECT 1 FROM pg_database WHERE datname=%s',(name,)).fetchone():
  admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
 parts['dbname']=name
 env={k:v for k,v in os.environ.items() if k in ['PATH','HOME','TMPDIR','LANG','LC_ALL']}
 from urllib.parse import quote
 test_url='postgresql://'+quote(parts.get('user',''))+(':'+quote(parts['password']) if parts.get('password') else '')+'@'+parts.get('host','127.0.0.1')+':'+parts.get('port','5432')+'/'+name
 env.update(TEST_PG_DSN=test_url,YXDP2_TEST_MODE='1',LLM_MOCK_MODE='true',MODEL_REGISTRY_ENABLED='false',PYTHONPATH=str(ROOT/'backend')+':'+str(ROOT),PYTHONPYCACHEPREFIX='/tmp/drtasks-pycache',PYTHON_BIN=sys.executable)
 env['TEST_ISOLATION_REPORT_DIR']=str(OUT/('isolation-'+mode))
 if mode in {'node','diagnose'}:env['PG_DSN']=test_url
 if mode=='before':cmd=[sys.executable,'-m','unittest','backend.tests.unit.test_deep_retrieval_partial_tasks','-v']
 elif mode=='python':cmd=[sys.executable,'-m','unittest',*[ 'backend.tests.unit.'+x for x in ['test_deep_retrieval_partial_tasks','test_deep_retrieval_completion_continue','test_composable_parent_boundary','test_composable_review_fix_scope','test_composable_delivery_boundary','test_agent_composable_completion_loop','test_agent_composable_qfo_integration','test_deep_retrieval_post_explain_failure'] ],'-v']
 elif mode=='platform':cmd=['bash','scripts/acceptance/run_platform_acceptance.sh']
 elif mode=='all':cmd=['bash','scripts/test-all.sh']
 elif mode=='diagnose':
  env['AGENT_RUNTIME_TEST_PG_DSN']=test_url
  cmd=[sys.executable,str(OUT/'diagnose-node-env.py')]
 elif mode=='node':
  env['PHASE6_CAPACITY_PYTHON_EXECUTABLE']=str(ROOT/'backend/.venv/bin/python')
  env['PATH']=str(ROOT/'backend/.venv/bin')+':'+env['PATH']
  from urllib.parse import urlencode,quote
  env['AGENT_RUNTIME_TEST_PG_DSN']='postgresql://'+quote(parts.get('user',''))+(':'+quote(parts['password']) if parts.get('password') else '')+'@'+parts.get('host','127.0.0.1')+':'+parts.get('port','5432')+'/'+name
  cmd=['/Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node','--test','--test-concurrency=1',*map(str,sorted((ROOT/'agent-runtime/dist/test').glob('*.test.js')))]
 else:raise ValueError('unknown mode')
 secrets=[parts.get('password','')]+[v for k,v in os.environ.items() if any(t in k.upper() for t in ['KEY','TOKEN','SECRET','PASSWORD','DSN','STUDIO_PASS']) and v]
 import re
 started=time.time()
 with (OUT/(mode+'.log')).open('w') as log:
  proc=subprocess.Popen(cmd,cwd=(ROOT/'agent-runtime' if mode=='node' else ROOT),env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
  for line in proc.stdout:
   for value in secrets:
    if value:line=line.replace(value,'[redacted]')
   line=re.sub(r'postgres(?:ql)?://[^\s\\"\']+','[redacted connection]',line)
   log.write(line); log.flush()
  rc=proc.wait()
 (OUT/(mode+'-exit.json')).write_text(json.dumps({'exit_code':rc,'seconds':time.time()-started}))
 print(mode,'exit',rc,flush=True)
 sys.exit(rc)
