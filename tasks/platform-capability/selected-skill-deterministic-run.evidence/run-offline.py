"""Load connection configuration via the authorized wrapper; never emit it."""
import os, sys, json, re, subprocess, time
from urllib.parse import quote
from pathlib import Path
import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg import sql
from app.core.config import get_settings
ROOT=Path(__file__).resolve().parents[3]
OUT=Path(__file__).resolve().parent
mode=sys.argv[1]
parts=conninfo_to_dict(get_settings().pg_dsn)
while True:
 with psycopg.connect(make_conninfo(**parts)) as gate:
  activity=gate.execute('SELECT count(*) FROM pg_stat_activity').fetchone()[0]
 print('offline startup pg_stat_activity',activity,flush=True)
 if activity<45:break
 time.sleep(60)
parts['dbname']='postgres'
name='selected_skill_20261012_'+('platform_release_final' if mode=='platform' else 'related_release_final' if mode=='related' else mode)+'_test'
with psycopg.connect(make_conninfo(**parts),autocommit=True) as admin:
 if mode=='cleanup':
  admin.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(name)))
  print('task test database removed'); sys.exit()
 if not admin.execute('SELECT 1 FROM pg_database WHERE datname=%s',(name,)).fetchone():
  admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
parts['dbname']=name
safe_env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','TMPDIR','LANG','LC_ALL')}
safe_env.update(TEST_PG_DSN='postgresql://'+quote(parts.get('user',''),safe='')+':'+quote(parts.get('password',''),safe='')+'@'+parts['host']+':'+parts.get('port','5432')+'/'+name,YXDP2_TEST_MODE='1',LLM_MOCK_MODE='true',MODEL_REGISTRY_ENABLED='false',
 PYTHONPATH=str(ROOT/'backend')+':'+str(ROOT),PYTHONPYCACHEPREFIX='/tmp/selectrun-pycache',
 PYTHON_BIN=sys.executable,AGENT_RUNTIME_TEST_NODE_BIN=str(OUT/'node-spec.sh'),
 TEST_ISOLATION_REPORT_DIR=str(OUT/('isolation-'+mode)))
safe_env['PG_DSN']=safe_env['TEST_PG_DSN']
if mode=='targeted': cmd=[sys.executable,'-m','unittest','tests.unit.test_selected_skill_deterministic_run','tests.unit.test_skill_trial_defects','tests.unit.test_agent_runtime_phase6_host_policy','-v']
elif mode=='extra': cmd=[sys.executable,'-m','unittest','tests.unit.test_agent_capability_composable_finalization','tests.unit.test_agent_input_measurement_gateway','tests.unit.test_chat_skill_selection_recovery','-v']
elif mode=='reporter': cmd=[sys.executable,'-m','unittest','tests.unit.test_deep_retrieval_post_explain_failure','-v']
elif mode=='node_refs': cmd=[sys.executable,'-m','unittest','tests.unit.test_agent_model_gateway','tests.unit.test_deep_retrieval_post_explain_failure','-v']
elif mode=='platform': cmd=['bash','scripts/acceptance/run_platform_acceptance.sh']
elif mode=='node':
 safe_env['AGENT_RUNTIME_ALLOW_PG_TESTS']='1'
 safe_env['AGENT_RUNTIME_TEST_PG_DSN']=safe_env['TEST_PG_DSN']
 cmd=['bash','-c','cd agent-runtime && /Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node --test --test-concurrency=1 dist/test/*.test.js']
elif mode=='related':
 modules=json.loads((OUT/'related-modules.json').read_text())['modules']
 cmd=[sys.executable,str(OUT/'run-related.py')]
else: raise ValueError('unsupported mode')
start=time.monotonic()
with (OUT/(mode+'.log')).open('w') as log:
 p=subprocess.Popen(cmd,cwd=ROOT,env=safe_env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
 for line in p.stdout:
  # Drop sensitive lines altogether. Do not retain runtime binding/signature values.
  if re.search(r'(password|secret|api[_ -]?key|\btoken\b|\bdsn\b|postgres(?:ql)?://|signature|binding|capability_grant)',line,re.I): continue
  log.write(line); log.flush()
 rc=p.wait()
(OUT/(mode+'-exit.json')).write_text(json.dumps({'exit_code':rc,'seconds':round(time.monotonic()-start,2)}))
print(mode,'exit',rc);sys.exit(rc)
