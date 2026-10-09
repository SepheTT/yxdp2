import os, sys, subprocess, time, json, fcntl, re
from pathlib import Path
import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg import sql
from app.core.config import get_settings
ROOT=Path(__file__).resolve().parents[3]
OUT=Path(__file__).resolve().parent
parts=conninfo_to_dict(get_settings().pg_dsn)
parts['dbname']='postgres'
name='drdeadline_20261010_test'
mode=sys.argv[1]
with psycopg.connect(make_conninfo(**parts),autocommit=True) as admin:
 if mode=='cleanup':
  admin.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(name)))
  exists=admin.execute('SELECT count(*) FROM pg_database WHERE datname=%s',(name,)).fetchone()[0]
  (OUT/'database-cleanup.json').write_text(json.dumps({'database':name,'exists':bool(exists)}))
  print('test database removed:',not exists);sys.exit()
 with open('/tmp/yxdp2-test-all.lock','w') as lock:
  fcntl.flock(lock,fcntl.LOCK_EX)
  while True:
   count=admin.execute('SELECT count(*) FROM pg_stat_activity').fetchone()[0]
   with (OUT/'test-gate.jsonl').open('a') as log:log.write(json.dumps({'at':time.time(),'mode':mode,'pg_stat_activity':count})+'\n')
   print('pg_stat_activity',count,flush=True)
   if count<45:break
   time.sleep(60)
  if not admin.execute('SELECT 1 FROM pg_database WHERE datname=%s',(name,)).fetchone():admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
  parts['dbname']=name
  env={k:v for k,v in os.environ.items() if k in ['PATH','HOME','TMPDIR','LANG','LC_ALL']}
  from urllib.parse import quote
  test_dsn='postgresql://'+quote(parts.get('user',''),safe='')+':'+quote(parts.get('password',''),safe='')+'@'+parts['host']+':'+parts.get('port','5432')+'/'+name
  env.update(TEST_PG_DSN=test_dsn,PG_DSN=test_dsn,PYTHON_BIN=sys.executable,PYTHONPATH=str(ROOT/'backend')+':'+str(ROOT),YXDP2_TEST_MODE='1',LLM_MOCK_MODE='true',TEST_ISOLATION_REPORT_DIR=str(OUT/('isolation-'+mode)))
  env['AGENT_RUNTIME_TEST_NODE_BIN']=str(OUT/'node-spec.sh')
  env['AGENT_RUNTIME_TEST_PG_DSN']=test_dsn
  if mode in ('before','focused'):
   modules=['backend.tests.unit.test_deep_retrieval_tool_deadline_closeout']
   if mode=='focused': modules += ['backend.tests.unit.'+m for m in ['test_composable_tool_execution_failure','test_agent_composable_completion_loop','test_deep_retrieval_completion_continue','test_agent_composable_qfo_integration','test_agent_input_measurement','test_composable_parent_boundary']]
   cmd= [sys.executable,str(OUT/'before.py')] if mode=='before' else [sys.executable,'-m','unittest',*modules,'-v']
  elif mode=='node':cmd=[env['AGENT_RUNTIME_TEST_NODE_BIN'],'--test','dist/test/deep-retrieval-deadline-closeout.test.js','dist/test/tool-deadline-reconciliation.test.js','dist/test/manual-drive-adapter.test.js','dist/test/gateway-provider.test.js','dist/test/isolated-review-context.test.js']
  elif mode=='platform':cmd=['bash','scripts/acceptance/run_platform_acceptance.sh']
  elif mode=='all':cmd=['bash','scripts/test-all.sh']
  else:raise ValueError('unknown mode')
  env['AGENT_RUNTIME_TEST_NODE_BIN']=str(OUT/'node-spec.sh')
  env['AGENT_RUNTIME_TEST_PG_DSN']=test_dsn
  sensitive=[v for k,v in os.environ.items() if any(x in k for x in ['KEY','TOKEN','SECRET','PASSWORD','DSN']) and v]
  sensitive += [env['TEST_PG_DSN'],env['PG_DSN']]
  started=time.time()
  with (OUT/(mode+'.log')).open('w') as log:
   proc=subprocess.Popen(cmd,cwd=ROOT/'agent-runtime' if mode=='node' else ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
   for line in proc.stdout:
    for value in sensitive:line=line.replace(value,'[redacted]')
    line=re.sub(r'postgres(?:ql)?://[^\s]+','[redacted connection]',line)
    log.write(line);log.flush()
   rc=proc.wait()
  (OUT/(mode+'-exit.json')).write_text(json.dumps({'exit_code':rc,'seconds':time.time()-started}))
  print(mode,'exit',rc,flush=True);sys.exit(rc)
