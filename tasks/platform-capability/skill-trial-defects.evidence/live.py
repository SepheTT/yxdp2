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
SCHEMA='agent_runtime_skilltrial_20261012_g'; PORTS=[8027,8127,6427]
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
 if (OUT/'live-submitted.json').exists():raise RuntimeError('already submitted; collect existing turn rather than repeat')
 for port in PORTS:
  with socket.socket() as sock:
   if sock.connect_ex(('127.0.0.1',port))==0:raise RuntimeError('temporary port occupied')
 candidates=read('''SELECT s.skill_id,s.skill_name,v.skill_version_id,v.input_schema_json
  FROM skills s JOIN skill_versions v USING(skill_id)
  WHERE s.status='published' AND v.is_published=1 AND s.execution_profile='general_flexible'
    AND v.runtime_mode='deep_agent' AND NOT EXISTS
    (SELECT 1 FROM content_managed_assets a WHERE a.target_refs_json::jsonb->>'skill_id'=s.skill_id)
    AND COALESCE(v.authoring_meta_json::jsonb #>> '{content_release,schema_version}','')<>'content_release_general_install/v1'
  ORDER BY s.created_at DESC''')
 target=next((r for r in candidates if not any(f.get('required') for f in json.loads(r['input_schema_json'] or '{}').get('fields',[]) if isinstance(f,dict))),None)
 if not target:raise RuntimeError('no published ordinary skill with text-only inputs available')
 target.pop('input_schema_json')
 (OUT/'live-target.json').write_text(json.dumps(target,ensure_ascii=False,indent=2))
 with db() as conn:
  if conn.execute('SELECT 1 FROM information_schema.schemata WHERE schema_name=%s',(SCHEMA,)).fetchone():raise RuntimeError('do not reuse runtime schema')
  conn.execute('CREATE SCHEMA '+SCHEMA);conn.commit()
 env=dict(os.environ)
 env.update(AGENT_RUNTIME_ENABLED='true',FEATURE_DEFAULT_AGENT_CHAT='true',AGENT_RUNTIME_NODE_URL='http://127.0.0.1:8127',
  AGENT_RUNTIME_PYTHON_GATEWAY_URL='http://127.0.0.1:8027',AGENT_RUNTIME_PG_SCHEMA=SCHEMA,
  PYTHONPATH=str(ROOT/'backend')+':'+str(OUT),PYTHONPYCACHEPREFIX='/tmp/skillfix-live-pycache',REDIS_URL='redis://127.0.0.1:6427/0',
  STORAGE_ROOT='/private/tmp/skilltrial-live-storage',EXTERNAL_ARTIFACT_ROOT='/private/tmp/skilltrial-live-storage/artifacts',LLM_MOCK_MODE='false',LLM_EVALUATION_CAPTURE_DIR='',AGENT_MODEL_EVALUATION_CAPTURE_DIR='',QC_LLM_TRACE_DIR=str(OUT/'llm-traces'))
 runtime_auth=os.urandom(32).hex()
 env.update(AGENT_RUNTIME_SERVICE_TOKEN=runtime_auth,AGENT_RUNTIME_NODE_SERVICE_TOKEN=runtime_auth,
            AGENT_RUNTIME_PYTHON_SERVICE_TOKEN=runtime_auth,AGENT_RUNTIME_PYTHON_GATEWAY_TOKEN=runtime_auth)
 parts=conninfo_to_dict(get_settings().pg_dsn)
 config_source=(ROOT/'agent-runtime/src/config.ts').read_text()
 allowed=set(re.findall(r'"([A-Z_]+)"',config_source.split('const allowedEnvironmentKeys = new Set([')[1].split(']);')[0]))
 node_env={k:v for k,v in env.items() if k in allowed}

 node_env.update(NODE_ENV='development',AGENT_RUNTIME_HOST='127.0.0.1',AGENT_RUNTIME_PORT='8127',AGENT_RUNTIME_PG_POOL_MAX='2')
 node_env['AGENT_RUNTIME_PG_DSN']='postgresql://'+quote(parts.get('user',''),safe='')+':'+quote(parts.get('password',''),safe='')+'@'+parts['host']+':'+parts.get('port','5432')+'/'+parts['dbname']
 start('live-private-redis',['/opt/homebrew/bin/redis-server','--bind','127.0.0.1','--port','6427','--save','','--appendonly','no'],env)
 start('live-backend',[sys.executable,'-m','uvicorn','temp_backend:app','--lifespan','off','--host','127.0.0.1','--port','8027'],env)
 ready('http://127.0.0.1:8027/health')
 start('live-runtime',[NODE,'dist/server.js'],node_env,ROOT/'agent-runtime')
 ready('http://127.0.0.1:8127/readyz')
 API='http://127.0.0.1:8027/api/v1'
 with httpx.Client(timeout=600) as client:
  r=client.post(API+'/auth/login',json={'username':os.environ['STUDIO_USER'],'password':os.environ['STUDIO_PASS']})
  if not r.is_success:raise RuntimeError('login failed, status '+str(r.status_code))
  body=r.json().get('data') or r.json();client.headers['Authorization']='Bearer '+body['token']
  r=client.post(API+'/chat/sessions',json={'session_type':'chat','title':'平台指定能力优先级验证'})
  if not r.is_success:raise RuntimeError('session create failed, status '+str(r.status_code))
  sid=(r.json().get('data') or r.json())['session_id']
  payload={'source_qa_mode':'source_qa','requested_skill_id':target['skill_id'], 'requested_skill_version_id':target['skill_version_id'],
   'client_message_id':str(uuid4()),'content':'请直接调用 run_skill 执行本次 requested_skill_id 指定且已冻结的能力，不必搜索或重选能力。处理下面的合成说明书文本，只提取其中的禁忌要点，不补充外部事实：合成制剂甲说明书【禁忌】对本品成分过敏者禁用。【注意事项】使用前核对包装。请按所选能力要求输出。'}
  (OUT/'live-submitted.json').write_text(json.dumps({'session_id':sid,'requested_skill_id':target['skill_id'],'requested_skill_version_id':target['skill_version_id'],'source_qa_mode':'source_qa','client_message_id':payload['client_message_id']},indent=2))
  print('isolated instance ready; one source_qa + selected capability turn submitted',flush=True)
  with client.stream('POST',API+'/chat/sessions/'+sid+'/messages',json=payload) as r:
   status=r.status_code;lines=sum(1 for _ in r.iter_lines())
  for _ in range(180):
   turns=read('SELECT turn_id,state,runtime_run_id,error_code,dispatch_context_json FROM chat_agent_turns WHERE chat_session_id=%s ORDER BY created_at DESC LIMIT 1',(sid,))
   if turns and turns[0]['state']=='terminal':break
   time.sleep(1)
  turn=turns[0] if turns else {};context=turn.pop('dispatch_context_json',{}) or {}
  if isinstance(context,str):context=json.loads(context)
  run=turn.get('runtime_run_id')
  tools=read('''SELECT i.tool_name,r.status,r.effect_committed,
      i.args_json->>'skill_id' AS skill_id, i.args_json->>'action' AS action
      FROM domain_tool_invocations i JOIN domain_tool_receipts r USING(invocation_id)
      WHERE i.run_id=%s ORDER BY i.created_at''',(run,)) if run else []
  children=read('''SELECT DISTINCT g.run_id,g.skill_id,g.skill_version_id,g.status FROM general_runs g
      JOIN domain_tool_receipts r ON r.result_json::text LIKE '%%' || g.run_id || '%%'
      JOIN domain_tool_invocations i USING(invocation_id) WHERE i.run_id=%s''',(run,)) if run else []
  completion=read('SELECT completion_kind,qualified,failure_codes FROM completion_receipts WHERE run_id=%s',(run,)) if run else []
  proof={'http_status':status,'stream_lines':lines,'target':target,'turn':turn,'answer_mode':context.get('answer_mode'),
   'structured_skill_target':context.get('structured_skill_target'),'source_qa_dispatch_present':'source_qa' in context,
   'tools':tools,'general_runs':children,'completion_receipts':completion,'runtime_schema':SCHEMA}
  success=bool(status==200 and context.get('structured_skill_target',{}).get('skill_version_id')==target['skill_version_id']
   and context.get('answer_mode')=='enhanced' and 'source_qa' not in context
   and any(c['skill_id']==target['skill_id'] and c['skill_version_id']==target['skill_version_id'] for c in children))
  proof['actual_selected_skill_executed']=success
  (OUT/'live-proof.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2,default=str))
  print('actual selected skill executed:',success,flush=True)
  if not success:raise RuntimeError('live capability execution proof incomplete')
finally:
 for name,p in reversed(procs):
  if p.poll() is None:
   os.killpg(p.pid,signal.SIGTERM)
   try:p.wait(timeout=10)
   except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
 for t in threads:t.join(timeout=2)
 (OUT/'live-cleanup.json').write_text(json.dumps({'processes':[{'name':n,'pid':p.pid,'exit_code':p.returncode} for n,p in procs]},indent=2))
