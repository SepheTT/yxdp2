import os, sys, time, json, subprocess, threading, hashlib, socket, re, secrets, signal
from pathlib import Path
import httpx, psycopg
from app.core.config import get_settings
from psycopg.conninfo import conninfo_to_dict
ROOT=Path(__file__).resolve().parents[3]
OUT=Path(__file__).resolve().parent
NODE='/Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node'
SCHEMA='agent_runtime_drfind_cost_20261010'
ports=[8016,8116,6416];procs=[];threads=[]
sensitive=[v for k,v in os.environ.items() if any(x in k for x in ('KEY','TOKEN','SECRET','PASSWORD','DSN','STUDIO_PASS')) and v]
def clean(line):
    for v in sensitive:line=line.replace(v,'[redacted]')
    return re.sub(r'postgres(?:ql)?://[^\s]+','[redacted connection]',line)
def start(name,cmd,env,cwd=ROOT):
    p=subprocess.Popen(cmd,env=env,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,start_new_session=True)
    procs.append((name,p))
    def capture():
        with (OUT/(name+'.log')).open('w') as log:
            for line in p.stdout:log.write(clean(line));log.flush()
    t=threading.Thread(target=capture,daemon=True);t.start();threads.append(t)
    return p
try:
    for port in ports:
        with socket.socket() as sock:
            if sock.connect_ex(('127.0.0.1',port))==0:raise RuntimeError('temporary port occupied '+str(port))
    env=dict(os.environ)
    auth=secrets.token_hex(32);sensitive.append(auth)
    env.update(AGENT_RUNTIME_SERVICE_TOKEN=auth,AGENT_RUNTIME_NODE_SERVICE_TOKEN=auth,AGENT_RUNTIME_PYTHON_SERVICE_TOKEN=auth,AGENT_RUNTIME_PYTHON_GATEWAY_TOKEN=auth,
               AGENT_RUNTIME_ENABLED='true',AGENT_RUNTIME_NODE_URL='http://127.0.0.1:8116',AGENT_RUNTIME_PYTHON_GATEWAY_URL='http://127.0.0.1:8016',
               AGENT_RUNTIME_PG_SCHEMA=SCHEMA,PYTHONPATH=str(ROOT/'backend')+':'+str(OUT),PYTHONPYCACHEPREFIX='/tmp/drfind-live-pycache',
               REDIS_URL='redis://127.0.0.1:6416/0',QC_LLM_TRACE_DIR=str(OUT/'llm-traces'),LLM_EVALUATION_CAPTURE_DIR='',AGENT_MODEL_EVALUATION_CAPTURE_DIR='')
    settings=get_settings();parts=conninfo_to_dict(settings.pg_dsn)
    with psycopg.connect(settings.pg_dsn,autocommit=True) as conn:
        if conn.execute('SELECT 1 FROM information_schema.schemata WHERE schema_name=%s',(SCHEMA,)).fetchone():
            counts=conn.execute('SELECT (SELECT count(*) FROM '+SCHEMA+'.agent_sessions),(SELECT count(*) FROM '+SCHEMA+'.agent_entries)').fetchone()
            if counts!=(0,0):raise RuntimeError('isolated schema contains prior work; do not reuse')
        else:
            conn.execute('CREATE SCHEMA '+SCHEMA)
    node_env={k:env[k] for k in ('HOME','PATH','AGENT_RUNTIME_ENABLED','AGENT_RUNTIME_SERVICE_TOKEN','AGENT_RUNTIME_PYTHON_SERVICE_TOKEN','AGENT_RUNTIME_PYTHON_GATEWAY_URL','AGENT_RUNTIME_PG_SCHEMA') if k in env}
    # Node only receives storage and loopback gateway settings, never provider configuration.
    from urllib.parse import quote
    node_env['AGENT_RUNTIME_PG_DSN']='postgresql://'+quote(parts.get('user',''),safe='')+':'+quote(parts.get('password',''),safe='')+'@'+parts['host']+':'+parts.get('port','5432')+'/'+parts['dbname']
    sensitive.append(node_env['AGENT_RUNTIME_PG_DSN'])
    node_env.update(NODE_ENV='development',AGENT_RUNTIME_HOST='127.0.0.1',AGENT_RUNTIME_PORT='8116',AGENT_RUNTIME_PG_POOL_MAX='2')
    start('private-redis',['/opt/homebrew/bin/redis-server','--bind','127.0.0.1','--port','6416','--save','','--appendonly','no'],env)
    start('temporary-worker',[sys.executable,'-m','arq','temp_worker.TempWorker'],env)
    start('temporary-backend',[sys.executable,'-m','uvicorn','temp_backend:app','--lifespan','off','--host','127.0.0.1','--port','8016'],env)
    with httpx.Client(timeout=2) as check:
        for _ in range(120):
            try:
                if check.get('http://127.0.0.1:8016/health').is_success:break
            except httpx.TransportError:pass
            if any(p.poll() is not None for n,p in procs):raise RuntimeError('temporary service exited before readiness')
            time.sleep(1)
        else:raise RuntimeError('backend readiness timed out')
    start('temporary-runtime',[NODE,'dist-drfind-cost/server.js'],node_env,ROOT/'agent-runtime')
    with httpx.Client(timeout=2) as check:
        for _ in range(120):
            try:
                if check.get('http://127.0.0.1:8116/readyz').is_success:break
            except httpx.TransportError:pass
            if any(p.poll() is not None for n,p in procs):raise RuntimeError('temporary service exited before readiness')
            time.sleep(1)
        else:raise RuntimeError('runtime readiness timed out')
    files=['backend/app/services/document_retrieval_gateway.py','backend/app/services/agent_controlled_excerpt_tool_service.py','agent-runtime/dist-drfind-cost/server.js']
    (OUT/'live-freeze.json').write_text(json.dumps({'head':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
        'ports':ports,'runtime_schema':SCHEMA,'model_capture':'disabled','source_hashes':{f:hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in files},
        'processes':[{'name':n,'pid':p.pid} for n,p in procs]},indent=2))
    print('isolated backend/runtime ready',flush=True)
    p=start('live-cases',[sys.executable,str(OUT/'run_baseline.py'),'Q05'],env)
    code=p.wait();print('live cases exit',code,flush=True)
    if code:raise RuntimeError('live case runner failed; see sanitized log')
finally:
    for name,p in reversed(procs):
        if p.poll() is None:
            os.killpg(p.pid,signal.SIGTERM)
            try:p.wait(timeout=15)
            except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()
    for t in threads:t.join(timeout=2)
    (OUT/'temporary-cleanup.json').write_text(json.dumps([{'name':n,'pid':p.pid,'exit_code':p.returncode} for n,p in procs],indent=2))
