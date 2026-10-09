import ast,json,os,pathlib,subprocess,time,sys
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict,make_conninfo
root=pathlib.Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-deepfail')
out=root/'tasks/platform-capability/deep-retrieval-post-explain-failure.evidence'
source=ast.parse((root/'backend/tests/support/test_env.py').read_text())
base=next(ast.literal_eval(n.value) for n in source.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='DEFAULT_TEST_PG_DSN' for t in n.targets))
parts=conninfo_to_dict(base); parts['dbname']='postgres';admin=make_conninfo(**parts)
name='deepfail_20261009_'+str(os.getpid())+'_test'
parts['dbname']=name;dsn=make_conninfo(**parts)
# Node consumes URI syntax; derive it in memory, never log credentials.
from urllib.parse import quote
uri='postgresql://'+quote(parts['user'])+':'+quote(parts.get('password',''))+'@'+parts['host']+':'+parts.get('port','5432')+'/'+name
node='/Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node'
python='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python'
env=dict(os.environ,TEST_PG_DSN=uri,PG_DSN=uri,AGENT_RUNTIME_TEST_PG_DSN=uri,PYTHON_BIN=python,AGENT_RUNTIME_TEST_NODE_BIN=node,YXDP2_TEST_MODE='1',LLM_MOCK_MODE='true',MODEL_REGISTRY_ENABLED='false',PYTHONPATH=str(root/'backend')+':'+str(root),FRONTEND_TEST_NODE_MODULES='/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules')
env['PATH']=str(pathlib.Path(node).parent)+':'+env['PATH']
checks=[];results=[]
def idle(label):
 while True:
  with psycopg.connect(admin) as c: count=c.execute('select count(*) from pg_stat_activity').fetchone()[0]
  checks.append({'suite':label,'at':time.time(),'pg_stat_activity':count})
  print(label,'pg_stat_activity',count,flush=True)
  if count<60:return
  print('threshold >=60; waiting one minute',flush=True);time.sleep(60)
try:
 idle('create_database')
 with psycopg.connect(admin,autocommit=True) as c:c.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
 for label,cmd,cwd in [
  ('node',['/bin/bash','-c', '"$AGENT_RUNTIME_TEST_NODE_BIN" node_modules/typescript/bin/tsc -p tsconfig.json && "$AGENT_RUNTIME_TEST_NODE_BIN" --test --test-concurrency=1 dist/test/*.test.js'],root/'agent-runtime'),
  ('acceptance',['/bin/bash','scripts/acceptance/run_platform_acceptance.sh'],root),
  ('test-all',['/bin/bash','scripts/test-all.sh'],root),
 ]:
  
  if label != 'node': continue
  label='node-retry'
  idle(label);started=time.time();print('START',label,flush=True)
  with (out/(label+'.log')).open('w') as f:r=subprocess.run(cmd,cwd=cwd,env=env,stdout=f,stderr=subprocess.STDOUT)
  results.append({'suite':label,'exit_code':r.returncode,'seconds':time.time()-started});print('DONE',results[-1],flush=True)
finally:
 with psycopg.connect(admin,autocommit=True) as c:
  c.execute('select pg_terminate_backend(pid) from pg_stat_activity where datname=%s',(name,))
  c.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(name)))
  absent=c.execute('select count(*) from pg_database where datname=%s',(name,)).fetchone()[0]==0
 (out/'node-retry-summary.json').write_text(json.dumps({'database':name,'database_deleted':absent,'idle_checks':checks,'results':results},indent=2))
 print('database_deleted',absent,flush=True)
