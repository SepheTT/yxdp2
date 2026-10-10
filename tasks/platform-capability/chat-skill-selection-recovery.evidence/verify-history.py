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
    start('history-redis', ['/opt/homebrew/bin/redis-server', '--bind', '127.0.0.1', '--port', '6418', '--save', '', '--appendonly', 'no'], env)
    start('history-backend', [sys.executable, '-m', 'uvicorn', 'live_backend:app', '--lifespan', 'off', '--host', '127.0.0.1', '--port', '8018'], env)
    ready('http://127.0.0.1:8018/health')
    start('history-runtime', [NODE, 'dist/server.js'], node_env, ROOT / 'agent-runtime')
    ready('http://127.0.0.1:8118/readyz')
    start('history-worker', [sys.executable, '-m', 'arq', 'live_worker.IsolatedWorkerSettings'], env)
    with httpx.Client(timeout=60) as client:
        response = client.post(API + '/auth/login', json={'username': os.environ['STUDIO_USER'], 'password': os.environ['STUDIO_PASS']})
        response.raise_for_status()
        body = response.json().get('data') or response.json()
        auth = body['token']
        sensitive.append(auth)
        client.headers['Authorization'] = 'Bearer ' + auth
        sid = json.loads((OUT / 'live-2-submitted.json').read_text())['session_id']
        r = client.get(API + '/chat/sessions/' + sid)
        r.raise_for_status()
        events = []

        def find(v):
            if isinstance(v, dict):
                if v.get('event_type') == 'capability_selection_required':
                    events.append(v)
                for item in v.values():
                    find(item)
            elif isinstance(v, list):
                for item in v:
                    find(item)
        find(r.json())
        (OUT / 'history-verification.json').write_text(json.dumps({'session_id': sid, 'http_status': r.status_code, 'selection_event_count': len(events), 'events': events}, ensure_ascii=False, indent=2))
        print('history_selection_events', len(events), flush=True)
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
    (OUT / 'history-cleanup.json').write_text(json.dumps({'processes': [{'name': n, 'pid': p.pid, 'exit_code': p.returncode} for (n, p) in procs], 'schema_retained_for_audit': SCHEMA, 'completed_cases': len(results)}, indent=2))
