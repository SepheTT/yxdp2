import fcntl, hashlib, json, os, re, signal, socket, subprocess, sys, threading, time, uuid
from pathlib import Path
from urllib.parse import quote
import httpx, psycopg
from psycopg.rows import dict_row
from psycopg.conninfo import conninfo_to_dict
from app.core.config import get_settings
ROOT = Path(__file__).resolve().parents[3]
PHASE = sys.argv[1] if len(sys.argv)>1 else 'before'
OUT = Path(__file__).resolve().parent / PHASE
OUT.mkdir(exist_ok=True)
NODE = '/Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node'
API = 'http://127.0.0.1:8020/api/v1'
SCHEMA = 'agent_runtime_pasteqa_' + PHASE + ''
if 'PASTEQA_SHARED_LOCK_FD' in os.environ:
    inherited_fd = int(os.environ['PASTEQA_SHARED_LOCK_FD'])
    assert os.fstat(inherited_fd).st_ino == os.stat('/tmp/yxdp2-test-all.lock').st_ino
    lock = os.fdopen(inherited_fd, 'w', closefd=False)
else:
    lock = open('/tmp/yxdp2-test-all.lock', 'w')
    fcntl.flock(lock, fcntl.LOCK_EX)
settings = get_settings()
assert not settings.llm_mock_mode, 'real validation requires a non-mock route'
assert settings.default_agent_composable_qfo_enabled, 'composable default agent disabled'
while True:
    with psycopg.connect(settings.pg_dsn) as conn:
        count = conn.execute('SELECT count(*) FROM pg_stat_activity').fetchone()[0]
    with (OUT / 'live-gates.jsonl').open('a') as log:
        log.write(json.dumps({'at': time.time(), 'pg_stat_activity': count}) + '\n')
    print('live pg_stat_activity', count, flush=True)
    if count < 45:
        break
    time.sleep(60)
ports = [8020, 8120, 6420]
for port in ports:
    with socket.socket() as sock:
        if sock.connect_ex(('127.0.0.1', port)) == 0:
            raise RuntimeError('isolated port occupied')
procs = []
threads = []
results = []
service_secret = uuid.uuid4().hex + uuid.uuid4().hex
sensitive = [v for (k, v) in os.environ.items() if re.search('(?i)(key|token|secret|password|dsn|studio_pass)', k) and v] + [service_secret]

def clean(line):
    for value in sorted(sensitive, key=len, reverse=True):
        line = line.replace(value, '[redacted]')
    return re.sub('(?:postgres(?:ql)?|redis)://[^\\s]+', '[redacted connection]', line)

def start(name, cmd, env, cwd=ROOT):
    proc = subprocess.Popen(cmd, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    procs.append((name, proc))

    def capture():
        with (OUT / (name + '.log')).open('w') as log:
            for line in proc.stdout:
                log.write(clean(line))
                log.flush()
    thread = threading.Thread(target=capture, daemon=True)
    thread.start()
    threads.append(thread)
    return proc

def ready(url):
    with httpx.Client(timeout=2) as client:
        for _ in range(120):
            try:
                if client.get(url).is_success:
                    return
            except httpx.TransportError:
                pass
            if any((proc.poll() is not None for (_, proc) in procs)):
                raise RuntimeError('isolated service exited before readiness')
            time.sleep(1)
    raise RuntimeError('isolated readiness timed out')

def read(query, params=()):
    with psycopg.connect(settings.pg_dsn, row_factory=dict_row, options='-c default_transaction_read_only=on -c statement_timeout=20000') as conn:
        return conn.execute(query, params).fetchall()
original = (ROOT / '.codex-out/synthetic-case.txt').read_text()
assert len(original)==7820
assert original.rstrip().endswith('点评PPI')
text = original.rstrip()[:-len('点评PPI')].rstrip()
(OUT / 'input-metadata.json').write_text(json.dumps({'original_chars':len(original),'body_chars':len(text),'removed_suffix':'点评PPI','body_sha256':hashlib.sha256(text.encode()).hexdigest()}))
env = dict(os.environ)
env.update(STORAGE_ROOT='/tmp/pasteqa-live-storage-20261011', REDIS_URL='redis://127.0.0.1:6420/13', AGENT_RUNTIME_ENABLED='true', AGENT_RUNTIME_NODE_URL='http://127.0.0.1:8120', AGENT_RUNTIME_PYTHON_GATEWAY_URL='http://127.0.0.1:8020', AGENT_RUNTIME_SERVICE_TOKEN=service_secret, AGENT_RUNTIME_PG_SCHEMA=SCHEMA, PYTHONPATH=str(ROOT / 'backend') + ':' + str(OUT.parent), PYTHONPYCACHEPREFIX='/tmp/skillselect-live-pycache', AGENT_MODEL_EVALUATION_CAPTURE_DIR=str(OUT / 'captures'), BACKEND_SERVICE='1', AGENT_RUNTIME_PYTHON_SERVICE_TOKEN=service_secret, AGENT_RUNTIME_NODE_SERVICE_TOKEN=service_secret)
node_env = {key: os.environ[key] for key in ['HOME', 'PATH'] if key in os.environ}
node_env.update(NODE_ENV='development', AGENT_RUNTIME_ENABLED='true', AGENT_RUNTIME_HOST='127.0.0.1', AGENT_RUNTIME_PORT='8120', AGENT_RUNTIME_SERVICE_TOKEN=service_secret, AGENT_RUNTIME_PYTHON_GATEWAY_URL='http://127.0.0.1:8020', AGENT_RUNTIME_PG_SCHEMA=SCHEMA, AGENT_RUNTIME_PG_POOL_MAX='2', AGENT_RUNTIME_PYTHON_SERVICE_TOKEN=service_secret)
db = conninfo_to_dict(settings.pg_dsn)
node_env['AGENT_RUNTIME_PG_DSN'] = 'postgresql://' + quote(db.get('user', 'postgres'), safe='') + ':' + quote(db.get('password', ''), safe='') + '@' + db.get('host', '127.0.0.1') + ':' + db.get('port', '5432') + '/' + db['dbname']
sensitive.append(node_env['AGENT_RUNTIME_PG_DSN'])
# Read published assets from the existing repository; outputs remain isolated.
env['SKILL_ASSET_REPO_ROOT'] = str(settings.skill_asset_repo_root)
preflight = subprocess.run([NODE, '--input-type=module', '-e', "import {loadRuntimeConfig} from './dist/config.js';loadRuntimeConfig();"], env=node_env, cwd=ROOT / 'agent-runtime', capture_output=True, text=True)
assert preflight.returncode == 0, 'isolated Node config preflight failed'
print('isolated Node config preflight passed', flush=True)
try:
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        if conn.execute('SELECT 1 FROM information_schema.schemata WHERE schema_name=%s', (SCHEMA,)).fetchone():
            raise RuntimeError('isolated schema already exists; refusing reuse')
        conn.execute('CREATE SCHEMA ' + SCHEMA)
    start('private-redis', ['/opt/homebrew/bin/redis-server', '--bind', '127.0.0.1', '--port', '6420', '--save', '', '--appendonly', 'no'], env)
    start('isolated-backend', [sys.executable, '-m', 'uvicorn', 'live_backend:app', '--lifespan', 'off', '--host', '127.0.0.1', '--port', '8020'], env)
    ready('http://127.0.0.1:8020/health')
    start('isolated-runtime', [NODE, 'dist/server.js'], node_env, ROOT / 'agent-runtime')
    ready('http://127.0.0.1:8120/readyz')
    start('isolated-worker', [sys.executable, '-m', 'arq', 'live_worker.IsolatedWorkerSettings'], env)
    (OUT / 'live-isolation.json').write_text(json.dumps({'ports': ports, 'schema': SCHEMA, 'synthetic_chars': len(text), 'synthetic_sha256': hashlib.sha256(text.encode()).hexdigest(), 'processes': [{'name': name, 'pid': p.pid} for (name, p) in procs], 'source_hashes': {str(path): hashlib.sha256((ROOT / path).read_bytes()).hexdigest() for path in [Path('agent-runtime/src/runtime/isolated-review-context.ts'), Path('agent-runtime/dist/runtime/isolated-review-context.js'), Path('backend/app/contracts/agent-runtime/v1/default-agent-assets/system-prompt.md'), Path('backend/app/contracts/agent-runtime/v1/runtime-constants.json'), Path('backend/app/services/agent_controlled_excerpt_tool_service.py'), Path('agent-runtime/src/runtime/tool-argument-recovery.ts'), Path('agent-runtime/dist/runtime/tool-argument-recovery.js'), Path('backend/app/api/internal/agent_runtime.py'), Path('backend/app/services/agent_default_finalizer_service.py')]}, 'worktree_head': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()}, indent=2))
    with httpx.Client(timeout=60) as client:
        response = client.post(API + '/auth/login', json={'username': os.environ['STUDIO_USER'], 'password': os.environ['STUDIO_PASS']})
        response.raise_for_status()
        body = response.json().get('data') or response.json()
        auth = body['token']
        sensitive.append(auth)
        client.headers['Authorization'] = 'Bearer ' + auth

        def obj(value):
            return json.loads(value) if isinstance(value,str) else (value or {})
        questions=['这位患者出院带药有哪些？','住院期间用过哪些PPI，各用了几天？','入院诊断是什么？']
        for mode in ['same_message','next_message']:
            for qi,q in enumerate(questions):
                existing=read("SELECT count(*) AS n FROM llm_call_audit WHERE run_id IN (SELECT runtime_run_id FROM chat_agent_turns WHERE chat_session_id=ANY(%s))", ([r['session_id'] for r in results],)) if results else [{'n':0}]
                prior_calls = sum(json.loads(p.read_text())['model_calls'] for folder in ['before','after'] if folder!=PHASE for p in (OUT.parent/folder).glob('*message-*.json') if 'submitted' not in p.name) if PHASE!='before' else 0
                assert prior_calls+existing[0]['n']<70, 'model budget reserve exhausted'
                response=client.post(API+'/chat/sessions',json={'session_type':'chat','title':'合成贴文问答验证'})
                response.raise_for_status(); sid=obj(response.json().get('data') or response.json())['session_id']
                case=mode+'-'+str(qi+1)
                (OUT/(case+'-submitted.json')).write_text(json.dumps({'session_id':sid,'question':q}))
                begin=time.monotonic()
                payloads=[text+'\n'+q] if mode=='same_message' else [text,q]
                turn_times=[]
                for ti,payload in enumerate(payloads):
                    started=time.monotonic()
                    with (OUT/(case+'-sse-'+str(ti)+'.jsonl')).open('w') as log:
                        with client.stream('POST',API+'/chat/sessions/'+sid+'/messages',json={'content':payload,'source_qa_mode':'enhanced','client_message_id':str(uuid.uuid4())},timeout=900) as response:
                            response.raise_for_status()
                            for line in response.iter_lines():
                                log.write(clean(line)+'\n')
                                assert sum(len(list((OUT.parent/folder/'captures').glob('*.json'))) for folder in ['before','after','final'])<76, 'real-call safety budget stop'
                    turn_times.append(round(time.monotonic()-started,3))
                turns=read("SELECT turn_id,state,runtime_run_id,error_code,dispatch_context_json->>'answer_mode' AS answer_mode FROM chat_agent_turns WHERE chat_session_id=%s ORDER BY created_at",(sid,))
                runids=[t['runtime_run_id'] for t in turns]
                tools=read('SELECT i.run_id,i.tool_name,i.args_json,r.status,r.result_json FROM domain_tool_invocations i LEFT JOIN domain_tool_receipts r USING(invocation_id) WHERE i.run_id=ANY(%s) ORDER BY i.created_at',(runids,))
                messages=read("SELECT content,artifact_json FROM chat_messages WHERE session_id=%s AND role='assistant' AND message_type='text' ORDER BY seq",(sid,))
                audits=read('SELECT run_id,task_name,model_name,status_code,error_kind,elapsed_ms FROM llm_call_audit WHERE run_id=ANY(%s) ORDER BY created_at',(runids,))
                extra=read("SELECT count(*) AS n FROM llm_call_audit WHERE source_kind='chat_session' AND source_id=%s AND (run_id IS NULL OR NOT(run_id=ANY(%s)))",(sid,runids))[0]['n']
                receipts=read('SELECT run_id,qualified,failure_codes FROM completion_receipts WHERE run_id=ANY(%s) ORDER BY created_at',(runids,))
                hosts=read('SELECT runtime_run_id,runtime_session_id,created_at,terminal_at FROM agent_host_runs WHERE runtime_run_id=ANY(%s) ORDER BY created_at',(runids,))
                entries=read('SELECT payload FROM '+SCHEMA+".agent_entries WHERE session_id=ANY(%s) AND entry_type='message' ORDER BY seq",([h['runtime_session_id'] for h in hosts],))
                sequence=[]; errors=[]
                for row in entries:
                    msg=row['payload'].get('message') or row['payload']
                    if msg.get('role')=='assistant': sequence.extend({'name':v.get('name'),'arguments':v.get('arguments')} for v in msg.get('content') or [] if v.get('type')=='toolCall')
                    if msg.get('role')=='toolResult' and msg.get('isError'): errors.append({'tool':msg.get('toolName'),'content':msg.get('content')})
                result={'case':case,'question':q,'session_id':sid,'turns':turns,'tool_sequence':sequence,'local_errors':errors,'domain_tools':tools,'answer':messages[-1]['content'] if messages else '', 'model_calls':len(audits)+extra,'model_audits':audits,'additional_model_calls':extra,'seconds':round(time.monotonic()-begin,3),'turn_client_seconds':turn_times,'hosts':hosts,'completion_receipts':receipts}
                (OUT/(case+'.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2,default=str))
                results.append(result)
                print(json.dumps({k:result[k] for k in ['case','model_calls','seconds']} | {'tools':[v['name'] for v in sequence],'states':[t['state'] for t in turns]},ensure_ascii=False),flush=True)
finally:
    for (name, proc) in reversed(procs):
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
    for thread in threads:
        thread.join(timeout=2)
    (OUT / 'live-cleanup.json').write_text(json.dumps({'processes': [{'name': n, 'pid': p.pid, 'exit_code': p.returncode} for (n, p) in procs], 'schema_retained_for_audit': SCHEMA, 'completed_cases': len(results)}, indent=2))
