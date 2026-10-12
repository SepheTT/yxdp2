"""One source_qa + published ordinary skill turn, persisted proof only; no raw output."""
import os,sys,json,time,socket,subprocess,signal,threading,re
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4
import httpx,psycopg
from psycopg.rows import dict_row
from psycopg.conninfo import conninfo_to_dict
from app.core.config import get_settings
ROOT=Path(__file__).resolve().parents[3]; OUT=Path(__file__).resolve().parent
SCHEMA='agent_runtime_selectrun_20261012_d'; PORTS=[8037,8137,6437]
NODE='/Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node'
procs=[];threads=[]
def db():return psycopg.connect(get_settings().pg_dsn,row_factory=dict_row)
def read(query,params=()):
 with db() as conn:
  conn.execute('SET TRANSACTION READ ONLY')
  return conn.execute(query,params).fetchall()
def start(name,cmd,env,cwd=ROOT):
 p=subprocess.Popen(cmd,cwd=cwd,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,start_new_session=True)
 procs.append((name,p))
 def capture():
  # No request bodies, bindings, signatures or connection values are captured.
  with (OUT/(name+'.log')).open('w') as log:
   for line in p.stdout:
    if re.search(r'(secret|password|token|dsn|postgres(?:ql)?://|signature|binding|capability_grant)',line,re.I):continue
    if len(line)>1000:continue
    log.write(line);log.flush()
 t=threading.Thread(target=capture,daemon=True);t.start();threads.append(t)
 return p

def ready(url):
 with httpx.Client(timeout=2) as c:
  for _ in range(90):
   try:
    if c.get(url).is_success:return
   except httpx.TransportError:pass
   if any(p.poll() is not None for _,p in procs):raise RuntimeError('temporary service exited')
   time.sleep(1)
 raise RuntimeError('temporary readiness timeout')

try:
 if (OUT/'live-results.json').exists():raise RuntimeError('already completed')
 for port in PORTS:
  with socket.socket() as sock:
   if sock.connect_ex(('127.0.0.1',port))==0:raise RuntimeError('temporary port occupied')
 while True:
  activity=read('SELECT count(*) n FROM pg_stat_activity')[0]['n']
  print('live startup pg_stat_activity',activity,flush=True)
  if activity<45:break
  time.sleep(60)
 target=read("SELECT s.skill_id,s.skill_name,v.skill_version_id FROM skills s JOIN skill_versions v USING(skill_id) WHERE s.status='published' AND v.is_published=1 AND s.skill_name=%s",('走查：说明书禁忌要点摘录',))[0]
 (OUT/'live-target.json').write_text(json.dumps(target,ensure_ascii=False,indent=2))
 with db() as conn:
  if conn.execute('SELECT 1 FROM information_schema.schemata WHERE schema_name=%s',(SCHEMA,)).fetchone():raise RuntimeError('do not reuse runtime schema')
  conn.execute('CREATE SCHEMA '+SCHEMA);conn.commit()
 env=dict(os.environ)
 env.update(AGENT_RUNTIME_ENABLED='true',FEATURE_DEFAULT_AGENT_CHAT='true',AGENT_RUNTIME_NODE_URL='http://127.0.0.1:8137',
  AGENT_RUNTIME_PYTHON_GATEWAY_URL='http://127.0.0.1:8037',AGENT_RUNTIME_PG_SCHEMA=SCHEMA,
  PYTHONPATH=str(ROOT/'backend')+':'+str(OUT),PYTHONPYCACHEPREFIX='/tmp/skillfix-live-pycache',REDIS_URL='redis://127.0.0.1:6437/0',
  STORAGE_ROOT='/private/tmp/selectrun-live-storage',EXTERNAL_ARTIFACT_ROOT='/private/tmp/selectrun-live-storage/artifacts',LLM_MOCK_MODE='false',LLM_EVALUATION_CAPTURE_DIR='',AGENT_MODEL_EVALUATION_CAPTURE_DIR='',QC_LLM_TRACE_DIR=str(OUT/'llm-traces'))
 runtime_auth=os.urandom(32).hex()
 env.update(AGENT_RUNTIME_SERVICE_TOKEN=runtime_auth,AGENT_RUNTIME_NODE_SERVICE_TOKEN=runtime_auth,
            AGENT_RUNTIME_PYTHON_SERVICE_TOKEN=runtime_auth,AGENT_RUNTIME_PYTHON_GATEWAY_TOKEN=runtime_auth)
 parts=conninfo_to_dict(get_settings().pg_dsn)
 config_source=(ROOT/'agent-runtime/src/config.ts').read_text()
 allowed=set(re.findall(r'"([A-Z_]+)"',config_source.split('const allowedEnvironmentKeys = new Set([')[1].split(']);')[0]))
 node_env={k:v for k,v in env.items() if k in allowed}

 node_env.update(NODE_ENV='development',AGENT_RUNTIME_HOST='127.0.0.1',AGENT_RUNTIME_PORT='8137',AGENT_RUNTIME_PG_POOL_MAX='2')
 node_env['AGENT_RUNTIME_PG_DSN']='postgresql://'+quote(parts.get('user',''),safe='')+':'+quote(parts.get('password',''),safe='')+'@'+parts['host']+':'+parts.get('port','5432')+'/'+parts['dbname']
 start('live-private-redis',['/opt/homebrew/bin/redis-server','--bind','127.0.0.1','--port','6437','--save','','--appendonly','no'],env)
 start('live-backend',[sys.executable,'-m','uvicorn','temp_backend:app','--lifespan','off','--host','127.0.0.1','--port','8037'],env)
 ready('http://127.0.0.1:8037/health')
 start('live-runtime',[NODE,'dist/server.js'],node_env,ROOT/'agent-runtime')
 ready('http://127.0.0.1:8137/readyz')
 API='http://127.0.0.1:8037/api/v1'
 with httpx.Client(timeout=600) as client:
  r=client.post(API+'/auth/login',json={'username':os.environ['STUDIO_USER'],'password':os.environ['STUDIO_PASS']})
  if not r.is_success:raise RuntimeError('login failed, status '+str(r.status_code))
  body=r.json().get('data') or r.json();client.headers['Authorization']='Bearer '+body['token']
  from live_cases import run_cases
  run_cases(client, API, read, OUT, target)

finally:
 for name,p in reversed(procs):
  if p.poll() is None:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
 for t in threads:t.join(timeout=2)
 (OUT/'live-cleanup.json').write_text(json.dumps({'processes':[{'name':n,'pid':p.pid,'exit_code':p.returncode} for n,p in procs]},indent=2))
