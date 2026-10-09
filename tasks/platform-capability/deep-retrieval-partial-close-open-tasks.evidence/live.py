import os, sys, time, json, subprocess, threading, hashlib, socket, re
from pathlib import Path
import httpx, psycopg
from psycopg.rows import dict_row
ROOT=Path(__file__).resolve().parents[3]
OUT=Path(__file__).resolve().parent
NODE='/Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node'
API='http://127.0.0.1:8014/api/v1'
procs=[]
private_ports=[8014,8114,6414]
secret_values=[v for k,v in os.environ.items() if any(x in k.upper() for x in ['KEY','TOKEN','SECRET','PASSWORD','DSN','STUDIO_PASS']) and v]
def clean(line):
 for v in secret_values:line=line.replace(v,'[redacted]')
 return re.sub(r'postgres(?:ql)?://[^\s]+','[redacted connection]',line)
def start(name,cmd,env,cwd=ROOT):
 p=subprocess.Popen(cmd,env=env,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,start_new_session=True)
 procs.append((name,p))
 def capture():
  with (OUT/(name+'.log')).open('w') as log:
   for line in p.stdout:log.write(clean(line));log.flush()
 t=threading.Thread(target=capture,daemon=True);t.start()
 return p
def read(sql,params=()):
 with psycopg.connect(os.environ['PG_DSN'],row_factory=dict_row) as c:
  c.execute('SET TRANSACTION READ ONLY')
  return c.execute(sql,params).fetchall()
def collect(sid):
 turn=read('SELECT state,runtime_run_id,error_code,created_at,terminal_at FROM chat_agent_turns WHERE chat_session_id=%s ORDER BY created_at DESC LIMIT 1',(sid,))[0]
 run=turn['runtime_run_id']
 calls=read("SELECT audit_call_id,logical_call_id,retry_index,source_kind,source_id,task_name,capability,model_name,config_version,api_base_fingerprint,elapsed_ms,prompt_tokens,completion_tokens,error_kind FROM llm_call_audit WHERE run_id=%s OR (source_kind='agent_runtime_run' AND source_id=%s) OR source_id=%s ORDER BY created_at",(run,run,sid))
 rows=read('SELECT i.invocation_id,i.args_json,r.status,r.effect_committed,r.termination_eligible,r.result_json FROM domain_tool_invocations i JOIN domain_tool_receipts r USING(invocation_id) WHERE i.run_id=%s ORDER BY i.created_at',(run,))
 tools=[]
 for row in rows:
  j=row.pop('result_json'); args=row.pop('args_json')
  b=j.get('parent_boundary') or {}; d=j.get('parent_decision')
  tools.append({**row,'args':{k:v for k,v in args.items() if not k.startswith('_host') and 'token' not in k.lower()},'phase':j.get('phase'),'tool_status':j.get('status'),'terminal':j.get('terminal'),'parent_decision':{k:v for k,v in (d or {}).items() if 'token' not in k.lower()},'parent_unfinished_status':j.get('parent_unfinished_status'),'publication':(j.get('publication_result') or {}).get('publication'),'host_execution':j.get('_host_execution'),'request_scope':(j.get('_host_state') or {}).get('request_scope'),'boundary_completed_scopes':[r.get('request_scope') for r in b.get('completed_results',[])]})
 messages=read("SELECT seq,role,message_type,content,artifact_json FROM chat_messages WHERE session_id=%s ORDER BY seq",(sid,))
 final=[m for m in messages if m['role']=='assistant' and m['message_type']=='text']
 runtime=read('SELECT runtime_session_id,state,current_round FROM agent_host_runs WHERE runtime_run_id=%s',(run,))
 completion=read('SELECT completion_receipt_id,completion_kind,qualified,failure_codes FROM completion_receipts WHERE run_id=%s ORDER BY created_at',(run,))
 finalization=read('SELECT receipt_id,finalization_kind,final_text_hash FROM assistant_finalization_receipts WHERE run_id=%s ORDER BY created_at',(run,))
 return {'completion_receipts':completion,'finalization_receipts':finalization,'session_id':sid,'run_id':run,'state':turn['state'],'error_code':turn['error_code'],'turn_seconds':(turn['terminal_at']-turn['created_at']).total_seconds() if turn['terminal_at'] else None,'calls':calls,'call_count':len(calls),'tools':tools,'answer':final[-1]['content'] if final else None,'artifact':final[-1]['artifact_json'] if final else None,'host':runtime}
def main():
    try:
     if (OUT/'Q11-submitted.json').exists(): raise RuntimeError('Q11 already submitted; collect only')
     if read('SELECT 1 FROM pg_namespace WHERE nspname=%s',('drtasks_live_20261010',)): raise RuntimeError('isolated live schema already exists; do not reuse')
     for port in private_ports:
      with socket.socket() as sock:
       if sock.connect_ex(('127.0.0.1',port))==0:raise RuntimeError('temporary port occupied: '+str(port))
     env=dict(os.environ)
     env['AGENT_RUNTIME_PG_SCHEMA']='drtasks_live_20261010'
     import secrets
     for key in ['AGENT_RUNTIME_SERVICE_TOKEN','AGENT_RUNTIME_PYTHON_SERVICE_TOKEN']:
      env[key]=secrets.token_urlsafe(32)
      secret_values.append(env[key])
     env['AGENT_RUNTIME_NODE_SERVICE_TOKEN']=env['AGENT_RUNTIME_SERVICE_TOKEN']
     env.update(PYTHONPATH=str(ROOT/'backend')+':'+str(OUT),PYTHONPYCACHEPREFIX='/tmp/drtasks-live-pycache',AGENT_RUNTIME_ENABLED='true',AGENT_RUNTIME_NODE_URL='http://127.0.0.1:8114',AGENT_RUNTIME_PYTHON_GATEWAY_URL='http://127.0.0.1:8014',REDIS_URL='redis://127.0.0.1:6414/0',QC_LLM_TRACE_DIR=str(OUT/'llm-traces'),LLM_EVALUATION_CAPTURE_DIR=str(OUT/'capture'),AGENT_MODEL_EVALUATION_CAPTURE_DIR=str(OUT/'model-capture'))
     start('private-redis',['/opt/homebrew/bin/redis-server','--bind','127.0.0.1','--port','6414','--save','','--appendonly','no'],env)
     start('temporary-worker',[sys.executable,'-m','arq','temp_worker.TempWorker'],env)
     start('temporary-backend',[sys.executable,'-m','uvicorn','temp_backend:app','--lifespan','off','--host','127.0.0.1','--port','8014'],env)
     node_env={k:v for k,v in env.items() if k in ['HOME','PATH'] or k.startswith('AGENT_RUNTIME_')}
     # Python-owned model/config environment never enters Node.
     allowed=['HOME','PATH','AGENT_RUNTIME_SERVICE_TOKEN','AGENT_RUNTIME_PYTHON_SERVICE_TOKEN','AGENT_RUNTIME_PG_DSN','AGENT_RUNTIME_PG_DSN_FILE','AGENT_RUNTIME_PG_SCHEMA','AGENT_RUNTIME_LEASE_TTL_MS','AGENT_RUNTIME_LEASE_HEARTBEAT_MS']
     allowed.append('AGENT_RUNTIME_PG_SCHEMA')
     node_env={k:v for k,v in env.items() if k in allowed}
     node_env.update(NODE_ENV='development',AGENT_RUNTIME_ENABLED='true',AGENT_RUNTIME_HOST='127.0.0.1',AGENT_RUNTIME_PORT='8114',AGENT_RUNTIME_PYTHON_GATEWAY_URL='http://127.0.0.1:8014',AGENT_RUNTIME_PG_POOL_MAX='2')
     node_env.pop('AGENT_RUNTIME_PG_DSN_FILE',None)
     node_env['AGENT_RUNTIME_PG_DSN']=env.get('AGENT_RUNTIME_PG_DSN') or env['PG_DSN']
     node_env['AGENT_RUNTIME_PYTHON_SERVICE_TOKEN']=env.get('AGENT_RUNTIME_PYTHON_SERVICE_TOKEN') or env['AGENT_RUNTIME_SERVICE_TOKEN']
     with httpx.Client(timeout=2) as check:
      for _ in range(120):
       try:
        if check.get('http://127.0.0.1:8014/health').is_success:break
       except httpx.TransportError:pass
       if any(p.poll() is not None for n,p in procs):raise RuntimeError('temporary service exited before backend readiness')
       time.sleep(1)
      else:raise RuntimeError('temporary backend readiness timed out')
     start('temporary-runtime',[NODE,'dist/server.js'],node_env,ROOT/'agent-runtime')
     with httpx.Client(timeout=60) as client:
      for i in range(120):
       try:
        if client.get('http://127.0.0.1:8014/health').is_success and client.get('http://127.0.0.1:8114/readyz').is_success:break
       except httpx.TransportError:pass
       if any(p.poll() is not None for n,p in procs):raise RuntimeError('temporary service exited; see sanitized logs')
       time.sleep(1)
      else:raise RuntimeError('temporary readiness timed out')
      print('temporary backend/runtime ready',flush=True)
      from run_baseline import login, ask
      login(client)
      path=Path.home()/'.yxdp2/deep-retrieval-experiment/frozen-cases.json'
      cases=json.loads(path.read_text()); cases=cases.get('cases') if isinstance(cases,dict) else cases
      case=next(c for c in cases if c['id']=='Q11')
      files=['backend/app/services/agent_completion_service.py','agent-runtime/src/runtime/manual-drive-adapter.ts','agent-runtime/dist/runtime/manual-drive-adapter.js']
      (OUT/'live-freeze.json').write_text(json.dumps({'case_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'head':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),'ports':private_ports,'pg_schema':'drtasks_live_20261010','baseline_script_sha256':hashlib.sha256((Path.home()/'.yxdp2/deep-retrieval-experiment/run_baseline.py').read_bytes()).hexdigest(),'source_hashes':{f:hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in files},'processes':[{'name':n,'pid':p.pid} for n,p in procs]},indent=2))
      sid,seconds,lines=ask(client,case['question'])
      public=client.get(API+'/chat/sessions/'+sid)
      public.raise_for_status()
      public_body=public.json(); public_body=public_body.get('data') or public_body
      result=collect(sid)
      result['public_session_http_status']=public.status_code
      result['public_assistant_messages']=[m for m in public_body.get('messages',[]) if m.get('role')=='assistant']
      result.update(id='Q11',question=case['question'],stream_seconds=seconds,stream_lines=lines)
      schema='drtasks_live_20261010'
      runtime_sid=result['host'][0]['runtime_session_id']
      result['tasks']=read(f"SELECT value FROM {schema}.agent_registers WHERE session_id=%s AND namespace='fact.custom' AND register_key=%s",(runtime_sid,'yxdp.tasks/'+result['run_id']))
      result['runtime_terminal']=read(f"SELECT payload->'data' AS data FROM {schema}.agent_entries WHERE session_id=%s AND custom_type='yxdp.run-terminal.v1' ORDER BY seq DESC LIMIT 1",(runtime_sid,))
      result['finalizers_full']=read('SELECT receipt_id,finalization_kind,final_text,final_text_hash,artifact_projection_json FROM assistant_finalization_receipts WHERE run_id=%s',(result['run_id'],))
      result['completion_full']=read('SELECT qualified,failure_codes,validation_refs FROM completion_receipts WHERE run_id=%s',(result['run_id'],))
      (OUT/'Q11-live.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str))
      print('Q11', 'error',result['error_code'],'seconds',result['turn_seconds'],'calls',result['call_count'],flush=True)
    
    finally:
     import signal
     for name,p in reversed(procs):
      if p.poll() is None:
       os.killpg(p.pid,signal.SIGTERM)
       try:p.wait(timeout=15)
       except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
     (OUT/'temporary-cleanup.json').write_text(json.dumps([{'name':n,'pid':p.pid,'exit_code':p.returncode} for n,p in procs],indent=2))

if __name__ == "__main__":
    main()
