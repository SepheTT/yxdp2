import fcntl, hashlib, json, os, re, signal, socket, subprocess, sys, threading, time, uuid
from pathlib import Path
from urllib.parse import quote
import httpx, psycopg
from psycopg.rows import dict_row
from psycopg.conninfo import conninfo_to_dict
from app.core.config import get_settings
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
NODE = '/Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node'
API = 'http://127.0.0.1:8019/api/v1'
SCHEMA = 'agent_runtime_reqbind_20261011'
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
ports = [8019, 8119, 6419]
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
text = (OUT / 'synthetic-case.txt').read_text()
env = dict(os.environ)
env.update(STORAGE_ROOT='/tmp/reqbind-live-storage-20261011', REDIS_URL='redis://127.0.0.1:6419/13', AGENT_RUNTIME_ENABLED='true', AGENT_RUNTIME_NODE_URL='http://127.0.0.1:8119', AGENT_RUNTIME_PYTHON_GATEWAY_URL='http://127.0.0.1:8019', AGENT_RUNTIME_SERVICE_TOKEN=service_secret, AGENT_RUNTIME_PG_SCHEMA=SCHEMA, PYTHONPATH=str(ROOT / 'backend') + ':' + str(OUT), PYTHONPYCACHEPREFIX='/tmp/skillselect-live-pycache', AGENT_MODEL_EVALUATION_CAPTURE_DIR=str(OUT / 'captures'), BACKEND_SERVICE='1', AGENT_RUNTIME_PYTHON_SERVICE_TOKEN=service_secret, AGENT_RUNTIME_NODE_SERVICE_TOKEN=service_secret)
node_env = {key: os.environ[key] for key in ['HOME', 'PATH'] if key in os.environ}
node_env.update(NODE_ENV='development', AGENT_RUNTIME_ENABLED='true', AGENT_RUNTIME_HOST='127.0.0.1', AGENT_RUNTIME_PORT='8119', AGENT_RUNTIME_SERVICE_TOKEN=service_secret, AGENT_RUNTIME_PYTHON_GATEWAY_URL='http://127.0.0.1:8019', AGENT_RUNTIME_PG_SCHEMA=SCHEMA, AGENT_RUNTIME_PG_POOL_MAX='2', AGENT_RUNTIME_PYTHON_SERVICE_TOKEN=service_secret)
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
    start('private-redis', ['/opt/homebrew/bin/redis-server', '--bind', '127.0.0.1', '--port', '6419', '--save', '', '--appendonly', 'no'], env)
    start('isolated-backend', [sys.executable, '-m', 'uvicorn', 'live_backend:app', '--lifespan', 'off', '--host', '127.0.0.1', '--port', '8019'], env)
    ready('http://127.0.0.1:8019/health')
    start('isolated-runtime', [NODE, 'dist/server.js'], node_env, ROOT / 'agent-runtime')
    ready('http://127.0.0.1:8119/readyz')
    start('isolated-worker', [sys.executable, '-m', 'arq', 'live_worker.IsolatedWorkerSettings'], env)
    (OUT / 'live-isolation.json').write_text(json.dumps({'ports': ports, 'schema': SCHEMA, 'synthetic_chars': len(text), 'synthetic_sha256': hashlib.sha256(text.encode()).hexdigest(), 'processes': [{'name': name, 'pid': p.pid} for (name, p) in procs], 'source_hashes': {str(path): hashlib.sha256((ROOT / path).read_bytes()).hexdigest() for path in [Path('agent-runtime/src/runtime/tool-argument-recovery.ts'), Path('agent-runtime/dist/runtime/tool-argument-recovery.js'), Path('backend/app/api/internal/agent_runtime.py'), Path('backend/app/services/agent_default_finalizer_service.py')]}, 'worktree_head': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()}, indent=2))
    with httpx.Client(timeout=60) as client:
        response = client.post(API + '/auth/login', json={'username': os.environ['STUDIO_USER'], 'password': os.environ['STUDIO_PASS']})
        response.raise_for_status()
        body = response.json().get('data') or response.json()
        auth = body['token']
        sensitive.append(auth)
        client.headers['Authorization'] = 'Bearer ' + auth

        def obj(value):
            return json.loads(value) if isinstance(value, str) else (value or {})
        def send(payload):
            count = 0
            with client.stream('POST', API + '/chat/sessions/' + sid + '/messages', json={**payload, 'source_qa_mode': 'enhanced', 'client_message_id': payload.get('client_message_id') or str(uuid.uuid4())}, timeout=900) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if line.startswith('data: '): count += 1
            return count
        response = client.post(API + '/chat/sessions', json={'session_type': 'chat', 'title': '合成病历原文绑定验证'})
        response.raise_for_status()
        body = response.json().get('data') or response.json()
        sid = body['session_id']
        assert body['runtime_kind'] == 'pi_v1'
        (OUT / 'live-submitted.json').write_text(json.dumps({'session_id': sid, 'synthetic_chars': len(text), 'sha256': hashlib.sha256(text.encode()).hexdigest()}))
        begin = time.monotonic()
        send({'content': text})
        turns = read('SELECT turn_id,state,runtime_run_id,error_code FROM chat_agent_turns WHERE chat_session_id=%s ORDER BY created_at', (sid,))
        first = turns[0]
        tools = read('SELECT i.tool_name,r.result_json FROM domain_tool_invocations i LEFT JOIN domain_tool_receipts r USING(invocation_id) WHERE i.run_id=%s ORDER BY i.created_at', (first['runtime_run_id'],))
        candidates = []
        for row in tools:
            result = obj(row.get('result_json'))
            if isinstance(result.get('selection'), dict): candidates.extend(result['selection'].get('candidates') or [])
        hydration = client.get(API + '/chat/sessions/' + sid)
        hydration.raise_for_status()
        def picker_count(value):
            if isinstance(value, dict): return int(value.get('event_type') == 'capability_selection_required') + sum(picker_count(v) for v in value.values())
            if isinstance(value, list): return sum(picker_count(v) for v in value)
            return 0
        shown = picker_count(hydration.json())
        (OUT / 'live-selection.json').write_text(json.dumps({'session_id': sid, 'first_turn': first, 'picker_events': shown, 'candidates': [{'skill_id': c.get('skill_id'), 'skill_version_id': c.get('skill_version_id'), 'skill_name': c.get('skill_name'), 'action': c.get('action'), 'source': c.get('content_source')} for c in candidates]}, ensure_ascii=False, indent=2, default=str))
        assert shown > 0 and candidates, 'selection prompt missing; do not retry chain'
        ppi = [c for c in candidates if ('PPI' in str(c.get('skill_name') or '').upper() or 'PPI' in str(c.get('skill_id') or '').upper()) and ('处方' in str(c.get('skill_name') or '') or '点评' in str(c.get('skill_name') or ''))]
        assert ppi, 'published PPI candidate missing; do not retry'
        preferred = [c for c in ppi if c.get('skill_name') == 'PPI处方点评（通用逐项版）']
        ppi = preferred or sorted(ppi, key=lambda c: str(c.get('skill_name'))) 
        candidate = ppi[0]
        if candidate.get('action') == 'inline':
            origin = (candidate.get('handoff_context') or {}).get('selection_source_turn_id') or first['turn_id']
            send({'content': '使用能力：' + str(candidate.get('skill_name')), 'requested_skill_id': candidate['skill_id'], 'requested_skill_version_id': candidate['skill_version_id'], 'selection_source_turn_id': origin})
        else:
            handoff = candidate.get('handoff_context') or {}
            response = client.post(API + '/chat/pinned-sessions/fresh', json={'skill_id': candidate['skill_id'], 'skill_version_id': candidate['skill_version_id'], 'client_request_id': 'capability-' + first['runtime_run_id'] + ':' + candidate['skill_id'], 'original_request': text, 'file_ids': handoff.get('file_ids') or [], 'referenced_file_ids': handoff.get('referenced_file_ids') or [], 'selected_document_ids': handoff.get('selected_document_ids') or [], 'selected_collection_ids': handoff.get('selected_collection_ids') or [], 'parent_run_id': first['runtime_run_id'], 'parent_session_id': sid, 'validated_target': candidate['validated_target'], 'archive_existing_active': False})
            response.raise_for_status()
            fresh = response.json().get('data') or response.json()
            (OUT / 'live-dedicated.json').write_text(json.dumps({'parent_session_id': sid, 'session_id': fresh['session_id'], 'skill_id': candidate['skill_id'], 'skill_version_id': candidate['skill_version_id'], 'transport': 'pinned-sessions/fresh'}, indent=2))
            sid = fresh['session_id']
            first_turn = fresh['first_turn']
            send({'content': first_turn['content'], 'client_message_id': first_turn['submissionId'], 'requested_skill_id': first_turn['requestedSkillId'], 'requested_skill_version_id': first_turn['requestedSkillVersionId'], 'selected_document_ids': first_turn.get('selectedDocumentIds') or [], 'selected_collection_ids': first_turn.get('selectedCollectionIds') or []})
        turns = read('SELECT turn_id,state,runtime_run_id,error_code FROM chat_agent_turns WHERE chat_session_id=%s ORDER BY created_at', (sid,))
        runs = [first['runtime_run_id']] + [r['runtime_run_id'] for r in turns]
        children = read("SELECT run_id,status,input_text,inputs_json,options_json,parent_run_id,created_at,started_at,ended_at FROM general_runs WHERE parent_run_id=ANY(%s) OR options_json::jsonb->>'parent_agent_run_id'=ANY(%s) ORDER BY created_at", (runs,runs))
        audits = read('SELECT run_id,task_name,model_name,status_code,error_kind,elapsed_ms FROM llm_call_audit WHERE run_id=ANY(%s) ORDER BY created_at', (runs+[r['run_id'] for r in children],))
        all_tools = read('SELECT run_id,tool_name,args_json FROM domain_tool_invocations WHERE run_id=ANY(%s) ORDER BY created_at', (runs,))
        receipts = read('SELECT run_id,qualified,failure_codes FROM completion_receipts WHERE run_id=ANY(%s) ORDER BY created_at', (runs,))
        summaries = []
        for row in children:
            actual = obj(row['inputs_json'])['input_text']
            audit = obj(row['options_json']).get('content_work_context') or {}
            summaries.append({k: row[k] for k in ['run_id','status','parent_run_id','created_at','started_at','ended_at']} | {'input_text_chars': len(actual), 'input_text_sha256': hashlib.sha256(actual.encode()).hexdigest(), 'equals_original': actual == text, 'contains_full_original': text in actual, 'original_body_sha256': hashlib.sha256(text.encode()).hexdigest() if text in actual else None, 'input_source': audit.get('input_source'), 'recorded_chars': audit.get('input_text_chars'), 'model_input_text_mismatch': audit.get('model_input_text_mismatch')})
        result = {'session_id': sid, 'turns': turns, 'synthetic_chars': len(text), 'synthetic_sha256': hashlib.sha256(text.encode()).hexdigest(), 'children': summaries, 'model_calls': len(audits), 'model_audits': audits, 'seconds': round(time.monotonic()-begin,3), 'completion_receipts': receipts, 'tools': [{'run_id': r['run_id'], 'name': r['tool_name'], 'model_input_chars': len(str(obj(r['args_json']).get('input_text') or ''))} for r in all_tools]}
        (OUT / 'live-result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        results.append(result)
        print(json.dumps({'children': summaries, 'model_calls': len(audits), 'seconds': result['seconds']}, default=str), flush=True)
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
