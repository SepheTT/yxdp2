import fcntl, hashlib, json, os, re, signal, socket, subprocess, sys, threading, time, uuid
from pathlib import Path
from urllib.parse import quote
import httpx, psycopg
from psycopg.rows import dict_row
from psycopg.conninfo import conninfo_to_dict
from app.core.config import get_settings
ROOT = Path(__file__).resolve().parents[3]
PHASE = sys.argv[1] if len(sys.argv)>1 else 'before'
OUT = ROOT / '.codex-out/pastefollow' / PHASE
OUT.mkdir(parents=True, exist_ok=True)
NODE = '/Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node'
API = 'http://127.0.0.1:8036/api/v1'
SCHEMA = 'agent_runtime_pastefollow_' + PHASE + ''
if 'PASTEMATRIX_SHARED_LOCK_FD' in os.environ:
    inherited_fd = int(os.environ['PASTEMATRIX_SHARED_LOCK_FD'])
    assert os.fstat(inherited_fd).st_ino == os.stat('/tmp/yxdp2-test-all.lock').st_ino
    lock = os.fdopen(inherited_fd, 'w', closefd=False)
else:
    lock = open('/tmp/yxdp2-test-all.lock', 'w')
    fcntl.flock(lock, fcntl.LOCK_EX)
build = subprocess.run([NODE, 'node_modules/typescript/bin/tsc', '-p', 'tsconfig.json'], cwd=ROOT / 'agent-runtime', capture_output=True, text=True)
(OUT / 'pre-live-build.log').write_text(build.stdout + build.stderr)
assert build.returncode == 0, 'Node build must pass before real validation'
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
ports = [8036, 8136, 6436]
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
env = dict(os.environ)
env.update(STORAGE_ROOT='/tmp/pastefollow-live-storage-20261011', REDIS_URL='redis://127.0.0.1:6436/13', AGENT_RUNTIME_ENABLED='true', AGENT_RUNTIME_NODE_URL='http://127.0.0.1:8136', AGENT_RUNTIME_PYTHON_GATEWAY_URL='http://127.0.0.1:8036', AGENT_RUNTIME_SERVICE_TOKEN=service_secret, AGENT_RUNTIME_PG_SCHEMA=SCHEMA, PYTHONPATH=str(ROOT / 'backend') + ':' + str(OUT.parent), PYTHONPYCACHEPREFIX='/tmp/skillselect-live-pycache', AGENT_MODEL_EVALUATION_CAPTURE_DIR=str(OUT / 'captures'), BACKEND_SERVICE='1', AGENT_RUNTIME_PYTHON_SERVICE_TOKEN=service_secret, AGENT_RUNTIME_NODE_SERVICE_TOKEN=service_secret)
node_env = {key: os.environ[key] for key in ['HOME', 'PATH'] if key in os.environ}
node_env.update(NODE_ENV='development', AGENT_RUNTIME_ENABLED='true', AGENT_RUNTIME_HOST='127.0.0.1', AGENT_RUNTIME_PORT='8136', AGENT_RUNTIME_SERVICE_TOKEN=service_secret, AGENT_RUNTIME_PYTHON_GATEWAY_URL='http://127.0.0.1:8036', AGENT_RUNTIME_PG_SCHEMA=SCHEMA, AGENT_RUNTIME_PG_POOL_MAX='2', AGENT_RUNTIME_PYTHON_SERVICE_TOKEN=service_secret)
env['PYTHONPATH'] = str(ROOT / 'backend') + ':' + str(Path(__file__).resolve().parent) + ':' + str(ROOT)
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
    start('private-redis', ['/opt/homebrew/bin/redis-server', '--bind', '127.0.0.1', '--port', '6436', '--save', '', '--appendonly', 'no'], env)
    start('isolated-backend', [sys.executable, '-m', 'uvicorn', 'live_backend:app', '--lifespan', 'off', '--host', '127.0.0.1', '--port', '8036'], env)
    ready('http://127.0.0.1:8036/health')
    start('isolated-runtime', [NODE, 'dist/server.js'], node_env, ROOT / 'agent-runtime')
    ready('http://127.0.0.1:8136/readyz')
    start('isolated-worker', [sys.executable, '-m', 'arq', 'live_worker.IsolatedWorkerSettings'], env)
    (OUT / 'live-isolation.json').write_text(json.dumps({'ports': ports, 'schema': SCHEMA, 'synthetic_chars': 0, 'synthetic_sha256': '', 'processes': [{'name': name, 'pid': p.pid} for (name, p) in procs], 'source_hashes': {str(path): hashlib.sha256((ROOT / path).read_bytes()).hexdigest() for path in [Path('backend/app/services/general_task_service.py'), Path('agent-runtime/src/providers/yxdp-python-tool-gateway.ts'), Path('agent-runtime/dist/providers/yxdp-python-tool-gateway.js'), Path('agent-runtime/src/runtime/isolated-review-context.ts'), Path('agent-runtime/dist/runtime/isolated-review-context.js'), Path('backend/app/contracts/agent-runtime/v1/default-agent-assets/system-prompt.md'), Path('backend/app/contracts/agent-runtime/v1/runtime-constants.json'), Path('backend/app/services/agent_controlled_excerpt_tool_service.py'), Path('agent-runtime/src/runtime/tool-argument-recovery.ts'), Path('agent-runtime/dist/runtime/tool-argument-recovery.js'), Path('backend/app/api/internal/agent_runtime.py'), Path('backend/app/services/agent_default_finalizer_service.py')]}, 'worktree_head': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()}, indent=2))
    with httpx.Client(timeout=60) as client:
        response = client.post(API + '/auth/login', json={'username': os.environ['STUDIO_USER'], 'password': os.environ['STUDIO_PASS']})
        response.raise_for_status()
        body = response.json().get('data') or response.json()
        auth = body['token']
        sensitive.append(auth)
        client.headers['Authorization'] = 'Bearer ' + auth

        def obj(value):
            return json.loads(value) if isinstance(value,str) else (value or {})
        exec(compile((Path(__file__).resolve().parent / "matrix-body.py").read_text(), "matrix-body.py", "exec"))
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
