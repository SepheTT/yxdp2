"""Real section questions through private Redis workers; no immediate claiming."""
import ast
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import secrets
import socket
import subprocess
import sys
import threading
import tempfile
import shutil
import time
import uuid
from urllib.parse import urlsplit, urlunsplit, quote

import httpx
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
import redis
from app.core.config import get_settings

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
NODE = '/Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node'
settings = get_settings()
parts = conninfo_to_dict(settings.pg_dsn)
BUDGET = OUT / 'real-request-budget.json'
if not BUDGET.exists():
    BUDGET.write_text(json.dumps({'requests': 0, 'chat': 0, 'other_model_http': 0}))
procs, threads, instances, results = [], [], {}, []
sensitive = [v for k, v in os.environ.items() if any(w in k.upper() for w in ('KEY', 'TOKEN', 'SECRET', 'PASSWORD', 'DSN', 'PASS')) and v]
sensitive += [settings.pg_dsn, settings.agent_runtime_node_service_token, settings.agent_runtime_python_service_token, settings.agent_runtime_grant_derivation_key]

def clean(line):
    for value in sensitive:
        if value: line = line.replace(value, '[redacted]')
    if re.search(r'(?i)(binding_id|signature|authorization)', line): return '[redacted internal identity line]\n'
    return re.sub(r'(?:postgres(?:ql)?|redis)://[^\s]+', '[redacted connection]', line)

def start(name, command, env, cwd=ROOT):
    p = subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    procs.append((name, p))
    def capture():
        with (OUT / (name + '.log')).open('w') as log:
            for line in p.stdout:
                log.write(clean(line)); log.flush()
    t = threading.Thread(target=capture, daemon=True); t.start(); threads.append(t)
    return p

def gate(label):
    with psycopg.connect(settings.pg_dsn) as conn:
        while True:
            count = conn.execute('SELECT count(*) FROM pg_stat_activity').fetchone()[0]
            with (OUT / 'resource-gates.jsonl').open('a') as log:
                log.write(json.dumps({'mode': 'live-' + label, 'pg_stat_activity': count, 'at': time.time()}) + '\n')
            print('live startup gate', label, count, flush=True)
            if count < 45: return
            time.sleep(60)

def ready(port, path):
    with httpx.Client(timeout=2) as client:
        for _ in range(120):
            try:
                if client.get(f'http://127.0.0.1:{port}/{path}').is_success: return
            except httpx.TransportError: pass
            if any(p.poll() is not None for _, p in procs): raise RuntimeError('isolated service exited before ready')
            time.sleep(1)
    raise RuntimeError('isolated readiness timed out')

def main_services():
    data = {}
    for port in (8000, 3000):
        data[str(port)] = {'listeners': subprocess.check_output(['lsof', '-nP', f'-iTCP:{port}', '-sTCP:LISTEN', '-t'], text=True).split(),
                          'http_status': httpx.get(f'http://127.0.0.1:{port}/health' if port == 8000 else 'http://127.0.0.1:3000', timeout=10).status_code}
    return data

def launch(label, api_port, node_port, redis_db):
    gate(label)
    for port in (api_port, node_port):
        with socket.socket() as sock:
            if sock.connect_ex(('127.0.0.1', port)) == 0: raise RuntimeError('temporary port occupied')
    schema = 'agent_runtime_rti_20261013_' + label.lower() + '_' + uuid.uuid4().hex[:8]
    redis_parts = urlsplit(settings.redis_url)
    transport = None
    occupied = {instance['redis_db'] for instance in instances.values()}
    for candidate in dict.fromkeys([redis_db, *range(9, 16), *range(1, 9)]):
        if candidate in occupied: continue
        candidate_url = urlunsplit(redis_parts._replace(path='/' + str(candidate)))
        probe = redis.Redis.from_url(candidate_url)
        if probe.dbsize() == 0:
            redis_db, redis_url, transport = candidate, candidate_url, probe
            break
        probe.close()
    if transport is None: raise RuntimeError('no empty private Redis DB available')
    with psycopg.connect(settings.pg_dsn) as conn:
        conn.execute(sql.SQL('CREATE SCHEMA {}').format(sql.Identifier(schema)))
    temporary_storage = tempfile.mkdtemp(prefix='rti-live-' + label + '-', dir='/private/tmp')
    env = dict(os.environ)
    private_node_auth, private_python_auth = secrets.token_urlsafe(48), secrets.token_urlsafe(48)
    sensitive.extend([private_node_auth, private_python_auth])
    env.update(AGENT_RUNTIME_NODE_SERVICE_TOKEN=private_node_auth, AGENT_RUNTIME_PYTHON_SERVICE_TOKEN=private_python_auth,
               REDIS_URL=redis_url, ARQ_REDIS_URL=redis_url, PG_POOL_MIN_SIZE='1', PG_POOL_MAX_SIZE='2',
               AGENT_RUNTIME_ENABLED='true', AGENT_RUNTIME_NODE_URL=f'http://127.0.0.1:{node_port}',
               AGENT_RUNTIME_PYTHON_GATEWAY_URL=f'http://127.0.0.1:{api_port}', AGENT_RUNTIME_PG_SCHEMA=schema,
               LLM_EVALUATION_CAPTURE_DIR='', AGENT_MODEL_EVALUATION_CAPTURE_DIR='', RTI_BUDGET_FILE=str(BUDGET), RTI_INSTANCE=label,
               RTI_WORKER_EVIDENCE=str(OUT / ('worker-' + label + '-outcomes.jsonl')),
               PYTHONPATH=str(ROOT / 'backend') + ':' + str(OUT), PYTHONPYCACHEPREFIX='/tmp/runtime-ownership-live-pycache',
               STORAGE_ROOT=temporary_storage)
    instances[label] = {'schema': schema, 'api_port': api_port, 'node_port': node_port, 'transport': transport, 'redis_db': redis_db, 'storage_root': temporary_storage}
    # Reuse the established isolated launcher's Node-only credential aliases.
    # Execute only its environment assignments; never its launch/claim logic.
    tree = ast.parse((ROOT / 'tasks/platform-capability/deep-retrieval-tool-deadline-closeout.evidence/live.py').read_text())
    namespace = dict(globals(), env=env, SCHEMA=schema)
    for statement in sorted(ast.walk(tree), key=lambda n: getattr(n, 'lineno', 0)):
        selected = isinstance(statement, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == 'node_env' or
            isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name) and target.value.id == 'node_env'
            for target in statement.targets)
        if selected:
            exec(compile(ast.Module(body=[statement], type_ignores=[]), '<isolated-node-config>', 'exec'), namespace)
    node_env = namespace['node_env']
    for field in json.loads((OUT / 'node-config-check.json').read_text())['allowed_fields']:
        node_env[field] = private_python_auth if 'PYTHON' in field else private_node_auth
    node_env.update(AGENT_RUNTIME_ENABLED='true', AGENT_RUNTIME_PG_SCHEMA=schema,
                    AGENT_RUNTIME_PYTHON_GATEWAY_URL=f'http://127.0.0.1:{api_port}',
                    NODE_ENV='development', AGENT_RUNTIME_HOST='127.0.0.1', AGENT_RUNTIME_PORT=str(node_port), AGENT_RUNTIME_PG_POOL_MAX='2')
    # Node initialization requires the Python gateway to be ready first.
    # The temporary recovery loop waits for Node's schema tables meanwhile.
    start('backend-' + label, [sys.executable, '-m', 'uvicorn', 'temp_backend:app', '--host', '127.0.0.1', '--port', str(api_port)], env)
    ready(api_port, 'health')
    start('runtime-' + label, [NODE, 'dist/server.js'], node_env, ROOT / 'agent-runtime')
    ready(node_port, 'readyz')
    start('worker-' + label, [sys.executable, '-m', 'arq', 'temp_worker.TempWorker'], env)
    print('isolated instance ready', label, flush=True)

def read(query, params=()):
    with psycopg.connect(settings.pg_dsn, row_factory=dict_row) as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        return conn.execute(query, params).fetchall()

def collect(label, case, sid):
    turn = read('SELECT state,runtime_run_id,error_code,created_at,terminal_at FROM chat_agent_turns WHERE chat_session_id=%s ORDER BY created_at DESC LIMIT 1', (sid,))[0]
    run = turn['runtime_run_id']
    tools = read('''SELECT i.invocation_id,i.tool_name,i.args_json->>'action' AS action,
                         j.state,j.started_at,j.terminal_at,j.error_code,r.status,r.effect_committed
                   FROM domain_tool_invocations i JOIN domain_tool_jobs j USING(invocation_id)
                   LEFT JOIN domain_tool_receipts r USING(invocation_id)
                   WHERE i.run_id=%s ORDER BY i.created_at''', (run,))
    calls = read('SELECT model_name,status_code,elapsed_ms FROM llm_call_audit WHERE source_id=%s ORDER BY created_at', (run,))
    receipts = read('SELECT qualified,failure_codes,completion_kind FROM completion_receipts WHERE run_id=%s ORDER BY created_at', (run,))
    final = read("SELECT length(content) AS answer_characters FROM chat_messages WHERE session_id=%s AND role='assistant' AND message_type='text' ORDER BY seq DESC LIMIT 1", (sid,))
    local = read(sql.SQL('SELECT count(*) AS count FROM {}.agent_operation_index WHERE run_id=%s').format(sql.Identifier(instances[label]['schema'])), (run,))[0]['count']
    evidence = OUT / ('worker-' + label + '-outcomes.jsonl')
    outcomes = [json.loads(line) for line in evidence.read_text().splitlines()] if evidence.exists() else []
    tool_ids = {str(t['invocation_id']) for t in tools}
    own = [o for o in outcomes if o['invocation_id'] in tool_ids]
    return {'case': case, 'instance': label, 'session_id': sid, 'run_id': run, 'state': turn['state'], 'error_code': turn['error_code'],
            'seconds': (turn['terminal_at'] - turn['created_at']).total_seconds() if turn['terminal_at'] else None,
            'tools': tools, 'calls': calls, 'completion_receipts': receipts, 'final_message': final,
            'local_runtime_run_count': local, 'own_worker_outcomes': own}

def run_case(label, case, question):
    base = f"http://127.0.0.1:{instances[label]['api_port']}/api/v1"
    with httpx.Client(timeout=60) as client:
        response = client.post(base + '/auth/login', json={'username': os.environ['STUDIO_USER'], 'password': os.environ['STUDIO_PASS']})
        response.raise_for_status()
        body = response.json().get('data') or response.json()
        client.headers['Authorization'] = 'Bearer ' + body['token']
        response = client.post(base + '/chat/sessions', json={'session_type': 'chat', 'title': '运行实例任务归属验证 ' + case})
        response.raise_for_status()
        body = response.json().get('data') or response.json(); sid = body['session_id']
        (OUT / (case + '-submitted.json')).write_text(json.dumps({'instance': label, 'case': case, 'session_id': sid}))
        print('real question started', case, label, flush=True)
        message = {'content': question, 'client_message_id': str(uuid.uuid4())}
        message['source_qa_mode'] = 'enhanced'
        with client.stream('POST', base + '/chat/sessions/' + sid + '/messages', json=message, timeout=600) as response:
            response.raise_for_status()
            for _ in response.iter_lines(): pass
        for _ in range(30):
            result = collect(label, case, sid)
            if result['state'] == 'terminal': break
            time.sleep(1)
        # ARQ records its outcome just after the durable receipt transaction.
        time.sleep(1)
        result = collect(label, case, sid)
        result['all_tools_owned'] = bool(result['tools']) and len(result['own_worker_outcomes']) == len(result['tools']) and all(o['receipt_written'] for o in result['own_worker_outcomes'])
        result['all_tools_owned_and_succeeded'] = bool(result['tools']) and all(t['state'] == 'terminal' and t['status'] == 'succeeded' for t in result['tools']) and len(result['own_worker_outcomes']) == len(result['tools'])
        result['qualified'] = any(r['qualified'] for r in result['completion_receipts'])
        (OUT / (case + '-result.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + '\n')
        results.append(result)
        print('real question completed', case, 'tools', len(result['tools']), 'own_success', result['all_tools_owned_and_succeeded'], 'qualified', result['qualified'], flush=True)
        return result

before = main_services()
(OUT / 'main-services-before.json').write_text(json.dumps(before, indent=2))
try:
    with open('/tmp/yxdp2-test-all.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        launch('B', 8019, 8119, 13)
        run_case('B', 'I_B_exact', '执行一次 list_skills，keyword 参数为“能力”，limit 为20。按工具实际返回列出能力名称。')

finally:
    for name, proc in reversed(procs):
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGTERM)
            try: proc.wait(timeout=15)
            except subprocess.TimeoutExpired: os.killpg(proc.pid, signal.SIGKILL); proc.wait()
    for thread in threads: thread.join(timeout=2)
    cleanup = []
    for label, instance in instances.items():
        exists = read('SELECT to_regclass(%s) IS NOT NULL AS exists', (instance['schema'] + '.agent_operation_index',))[0]['exists']
        runtime_runs = read(sql.SQL('SELECT run_id FROM {}.agent_operation_index WHERE run_id IS NOT NULL').format(sql.Identifier(instance['schema']))) if exists else []
        runs = [r['run_id'] for r in runtime_runs]
        jobs = read('SELECT i.invocation_id,j.state FROM domain_tool_invocations i JOIN domain_tool_jobs j USING(invocation_id) WHERE i.run_id=ANY(%s)', (runs,)) if runs else []
        nonterminal = [j for j in jobs if j['state'] not in ('terminal', 'suspended_manual')]
        if not nonterminal:
            with psycopg.connect(settings.pg_dsn) as conn:
                conn.execute(sql.SQL('DROP SCHEMA {} CASCADE').format(sql.Identifier(instance['schema'])))
            ids = [str(j['invocation_id']) for j in jobs]
            for invocation_id in ids:
                job_id = 'agent-tool:' + invocation_id
                instance['transport'].delete('arq:result:' + job_id, 'arq:job:' + job_id, 'arq:in-progress:' + job_id)
                instance['transport'].zrem('arq:queue', job_id)
        storage = Path(instance['storage_root'])
        if not nonterminal and storage.parent == Path('/private/tmp') and storage.name.startswith('rti-live-'):
            shutil.rmtree(storage)
        cleanup.append({'temporary_storage_removed': not storage.exists(), 'instance': label, 'schema_dropped': not nonterminal, 'domain_jobs': len(jobs), 'nonterminal_jobs': len(nonterminal), 'redis_remaining_keys': instance['transport'].dbsize()})
        instance['transport'].close()
    after = main_services()
    (OUT / 'cleanup.json').write_text(json.dumps({'instances': cleanup, 'processes': [{'name': n, 'pid': p.pid, 'exit_code': p.returncode} for n, p in procs], 'main_services_after': after, 'main_listeners_unchanged': all(before[k]['listeners'] == after[k]['listeners'] for k in before)}, indent=2))
    (OUT / 'live-summary.json').write_text(json.dumps({'cases': [{'case': r['case'], 'instance': r['instance'], 'tools': len(r['tools']), 'all_tools_owned': r['all_tools_owned'], 'own_success': r['all_tools_owned_and_succeeded'], 'qualified': r['qualified'], 'seconds': r['seconds'], 'model_audit_calls': len(r['calls'])} for r in results], 'request_budget': json.loads(BUDGET.read_text())}, indent=2))
    print('live cleanup complete', flush=True)
