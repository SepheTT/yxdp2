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
parts['dbname']='postgres'
name='skill_trial_defects_20261012_'+mode+'_test'
with psycopg.connect(make_conninfo(**parts),autocommit=True) as admin:
 if mode=='cleanup':
  admin.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(name)))
  print('task test database removed'); sys.exit()
 if not admin.execute('SELECT 1 FROM pg_database WHERE datname=%s',(name,)).fetchone():
  admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
parts['dbname']=name
safe_env={k:v for k,v in os.environ.items() if k in ('PATH','HOME','TMPDIR','LANG','LC_ALL')}
safe_env.update(TEST_PG_DSN='postgresql://'+quote(parts.get('user',''),safe='')+':'+quote(parts.get('password',''),safe='')+'@'+parts['host']+':'+parts.get('port','5432')+'/'+name,YXDP2_TEST_MODE='1',LLM_MOCK_MODE='true',MODEL_REGISTRY_ENABLED='false',
 PYTHONPATH=str(ROOT/'backend')+':'+str(ROOT),PYTHONPYCACHEPREFIX='/tmp/skillfix-pycache',
 PYTHON_BIN=sys.executable,AGENT_RUNTIME_TEST_NODE_BIN=str(OUT/'node-spec.sh'),
 TEST_ISOLATION_REPORT_DIR=str(OUT/('isolation-'+mode)))
if mode=='platform': cmd=['bash','scripts/acceptance/run_platform_acceptance.sh']
elif mode=='related':
 modules=json.loads((OUT/'related-modules.json').read_text())['modules']
 cmd=[sys.executable,'-m','unittest',*modules,'-v']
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
