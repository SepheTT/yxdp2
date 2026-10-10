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
API = 'http://127.0.0.1:8018/api/v1'
SCHEMA = 'agent_runtime_skillselect_20261011e'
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
ports = [8018, 8118, 6418]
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
parts = ['【合成住院病历：仅用于系统验证，无真实患者信息】', '入院记录：成年模拟病例，因上腹不适、进食减少入院。仅作为能力路由验证，不用于治疗决策。既往病史为合成描述，无真实身份字段。']
for day in range(1, 15):
    parts.append(f'第{day}日病程：模拟病例神志清楚，饮食逐渐恢复，腹部轻度不适。今日记录强调评估抑酸治疗指征、给药途径、疗程及重复用药；消化道出血风险因素需要结合全部记录核对。未作出任何诊断性结论。')
    parts.append('护理记录与检查摘要：一般状态平稳，生命体征为模拟描述；血常规、肝肾功能及凝血项目均为示例，记录未提供可用于真实治疗的数值。无机械通气或重症监护场景。模拟入院前短期服用抑酸药，病历未完整记录既往疗程，点评时应标识信息不足。')
    parts.append('药师交接：核对住院期间所有抑酸相关医嘱，明确是否存在药物重复、静脉给药转口服时机和停药评价；抗栓用药风险及消化性溃疡病史信息不完整。点评应按所选能力执行，必要时提示补充资料。复核不能将缺少原文证据等同于事实不存在。')
    parts.append('医嘱表：奥美拉唑注射剂 40mg 静脉滴注 每日一次（模拟第1至第4日）；泮托拉唑注射剂 40mg 静脉滴注 每日一次（模拟第3日新增，停药时点待核对）；埃索美拉唑肠溶片 20mg 口服 每日一次（模拟第5至第8日）；生理盐水为静脉配液。以上医嘱用于软件验证。')
    parts.append('当日补充病程：复核入院适应证记录并不完整，预防用药与治疗用药需区分。记录未报告明确消化道出血症状，未提供内镜结果，不可依据缺失推断不存在相关疾病。点评输出应能追踪本次完整文本，不能只处理最后一句短指令。')
parts.extend(['出院小结：模拟病例一般情况稳定，能够口服进食；出院带药为合成示例，需评估是否仍需抑酸治疗与复诊安排。请结合入院记录、连续病程及医嘱表进行完整药学点评。', '点评PPI'])
text = '\n\n'.join(parts)
assert 5000 <= len(text) <= 10000
(OUT / 'synthetic-case.txt').write_text(text)
env = dict(os.environ)
env.update(STORAGE_ROOT='/tmp/skillselect-live-storage-20261011', REDIS_URL='redis://127.0.0.1:6418/13', AGENT_RUNTIME_ENABLED='true', AGENT_RUNTIME_NODE_URL='http://127.0.0.1:8118', AGENT_RUNTIME_PYTHON_GATEWAY_URL='http://127.0.0.1:8018', AGENT_RUNTIME_SERVICE_TOKEN=service_secret, AGENT_RUNTIME_PG_SCHEMA=SCHEMA, PYTHONPATH=str(ROOT / 'backend') + ':' + str(OUT), PYTHONPYCACHEPREFIX='/tmp/skillselect-live-pycache', AGENT_MODEL_EVALUATION_CAPTURE_DIR=str(OUT / 'captures'), BACKEND_SERVICE='1', AGENT_RUNTIME_PYTHON_SERVICE_TOKEN=service_secret, AGENT_RUNTIME_NODE_SERVICE_TOKEN=service_secret)
node_env = {key: os.environ[key] for key in ['HOME', 'PATH'] if key in os.environ}
node_env.update(NODE_ENV='development', AGENT_RUNTIME_ENABLED='true', AGENT_RUNTIME_HOST='127.0.0.1', AGENT_RUNTIME_PORT='8118', AGENT_RUNTIME_SERVICE_TOKEN=service_secret, AGENT_RUNTIME_PYTHON_GATEWAY_URL='http://127.0.0.1:8018', AGENT_RUNTIME_PG_SCHEMA=SCHEMA, AGENT_RUNTIME_PG_POOL_MAX='2', AGENT_RUNTIME_PYTHON_SERVICE_TOKEN=service_secret)
db = conninfo_to_dict(settings.pg_dsn)
node_env['AGENT_RUNTIME_PG_DSN'] = 'postgresql://' + quote(db.get('user', 'postgres'), safe='') + ':' + quote(db.get('password', ''), safe='') + '@' + db.get('host', '127.0.0.1') + ':' + db.get('port', '5432') + '/' + db['dbname']
sensitive.append(node_env['AGENT_RUNTIME_PG_DSN'])
preflight = subprocess.run([NODE, '--input-type=module', '-e', "import {loadRuntimeConfig} from './dist/config.js';loadRuntimeConfig();"], env=node_env, cwd=ROOT / 'agent-runtime', capture_output=True, text=True)
assert preflight.returncode == 0, 'isolated Node config preflight failed'
print('isolated Node config preflight passed', flush=True)
try:
    with psycopg.connect(settings.pg_dsn, autocommit=True) as conn:
        if conn.execute('SELECT 1 FROM information_schema.schemata WHERE schema_name=%s', (SCHEMA,)).fetchone():
            raise RuntimeError('isolated schema already exists; refusing reuse')
        conn.execute('CREATE SCHEMA ' + SCHEMA)
    start('private-redis', ['/opt/homebrew/bin/redis-server', '--bind', '127.0.0.1', '--port', '6418', '--save', '', '--appendonly', 'no'], env)
    start('isolated-backend', [sys.executable, '-m', 'uvicorn', 'live_backend:app', '--lifespan', 'off', '--host', '127.0.0.1', '--port', '8018'], env)
    ready('http://127.0.0.1:8018/health')
    start('isolated-runtime', [NODE, 'dist/server.js'], node_env, ROOT / 'agent-runtime')
    ready('http://127.0.0.1:8118/readyz')
    start('isolated-worker', [sys.executable, '-m', 'arq', 'live_worker.IsolatedWorkerSettings'], env)
    (OUT / 'live-isolation.json').write_text(json.dumps({'ports': ports, 'schema': SCHEMA, 'synthetic_chars': len(text), 'synthetic_sha256': hashlib.sha256(text.encode()).hexdigest(), 'processes': [{'name': name, 'pid': p.pid} for (name, p) in procs], 'source_hashes': {str(path): hashlib.sha256((ROOT / path).read_bytes()).hexdigest() for path in [Path('agent-runtime/src/runtime/tool-argument-recovery.ts'), Path('agent-runtime/dist/runtime/tool-argument-recovery.js'), Path('backend/app/api/internal/agent_runtime.py'), Path('backend/app/services/agent_default_finalizer_service.py')]}, 'worktree_head': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()}, indent=2))
    with httpx.Client(timeout=60) as client:
        response = client.post(API + '/auth/login', json={'username': os.environ['STUDIO_USER'], 'password': os.environ['STUDIO_PASS']})
        response.raise_for_status()
        body = response.json().get('data') or response.json()
        auth = body['token']
        sensitive.append(auth)
        client.headers['Authorization'] = 'Bearer ' + auth
        for index in range(2, 3):
            response = client.post(API + '/chat/sessions', json={'session_type': 'chat', 'title': '合成病历能力选用验证 ' + str(index)})
            response.raise_for_status()
            body = response.json().get('data') or response.json()
            sid = body['session_id']
            assert body['runtime_kind'] == 'pi_v1'
            (OUT / ('live-' + str(index) + '-submitted.json')).write_text(json.dumps({'session_id': sid, 'source_qa_mode': 'enhanced'}))
            begin = time.monotonic()
            events = []
            with client.stream('POST', API + '/chat/sessions/' + sid + '/messages', json={'content': text, 'source_qa_mode': 'enhanced', 'client_message_id': str(uuid.uuid4())}, timeout=600) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if line.startswith('data: '):
                        try:
                            payload = json.loads(line[6:])
                        except ValueError:
                            continue
                        events.append(payload)
            turns = read("SELECT state,runtime_run_id,error_code,dispatch_context_json->>'answer_mode' AS answer_mode FROM chat_agent_turns WHERE chat_session_id=%s ORDER BY created_at DESC LIMIT 1", (sid,))
            turn = turns[0]
            run = turn['runtime_run_id']
            host = read('SELECT state,current_round,runtime_session_id FROM agent_host_runs WHERE runtime_run_id=%s', (run,))
            tools = read('SELECT i.tool_name,i.args_json,r.status,r.result_json FROM domain_tool_invocations i LEFT JOIN domain_tool_receipts r USING(invocation_id) WHERE i.run_id=%s ORDER BY i.created_at', (run,))
            messages = read("SELECT content,artifact_json FROM chat_messages WHERE session_id=%s AND role='assistant' AND message_type='text' ORDER BY seq", (sid,))
            receipts = read('SELECT completion_kind,qualified,failure_codes FROM completion_receipts WHERE run_id=%s ORDER BY created_at', (run,))
            node_entries = read('SELECT payload FROM ' + SCHEMA + ".agent_entries WHERE session_id=%s AND entry_type='message' ORDER BY seq", (host[0]['runtime_session_id'],)) if host else []
            sequence = []
            local_errors = []
            for row in node_entries:
                message = row['payload'].get('message') or row['payload']
                if message.get('role') == 'assistant':
                    for part in message.get('content') or []:
                        if part.get('type') == 'toolCall':
                            sequence.append({'name': part.get('name'), 'arguments': part.get('arguments')})
                if message.get('role') == 'toolResult' and message.get('isError'):
                    local_errors.append({'tool': message.get('toolName'), 'content': message.get('content')})
            audits = read('SELECT task_name,model_name,status_code,error_kind,elapsed_ms FROM llm_call_audit WHERE run_id=%s ORDER BY created_at', (run,))
            hydration = client.get(API + '/chat/sessions/' + sid + '/messages')
            hydration.raise_for_status()
            picker_events = []

            def find_pickers(value):
                if isinstance(value, dict):
                    if value.get('event_type') == 'capability_selection_required':
                        picker_events.append(value)
                    for item in value.values():
                        find_pickers(item)
                elif isinstance(value, list):
                    for item in value:
                        find_pickers(item)
            find_pickers(events)
            find_pickers(hydration.json())
            candidates = []
            for row in tools:
                result = row.get('result_json') or {}
                if isinstance(result.get('selection'), dict):
                    candidates.extend(result['selection'].get('candidates') or [])
            answer = messages[-1]['content'] if messages else ''
            result = {'case': index, 'session_id': sid, 'run_id': run, 'state': turn['state'], 'error_code': turn['error_code'], 'answer_mode': turn['answer_mode'], 'seconds': round(time.monotonic() - begin, 3), 'host': host, 'tool_sequence': sequence, 'local_validation_errors': local_errors, 'domain_tools': [{'name': row['tool_name'], 'status': row['status'], 'content_source_type': type((row.get('args_json') or {}).get('content_source')).__name__} for row in tools], 'selection_candidates': [{'skill_id': c.get('skill_id'), 'skill_version_id': c.get('skill_version_id'), 'action': c.get('action'), 'content_source': c.get('content_source'), 'original_request_chars': len((c.get('handoff_context') or {}).get('original_request') or '')} for c in candidates], 'picker_event_count': len(picker_events), 'selection_prompt': bool(candidates) or '请选择' in answer, 'capability_run': any((row['tool_name'] == 'run_skill' for row in tools)), 'source_quote_called': any((row['tool_name'] == 'document_source_quote' for row in tools)), 'empty_source_reply': '未取得合格原文片段' in answer, 'answer': answer, 'completion_receipts': receipts, 'stream_event_count': len(events), 'model_calls': len(audits), 'model_audit': audits}
            (OUT / ('live-' + str(index) + '.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str))
            results.append(result)
            print('live result', json.dumps({key: result[key] for key in ['case', 'state', 'seconds', 'selection_prompt', 'capability_run', 'source_quote_called', 'empty_source_reply']}, ensure_ascii=False), flush=True)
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
