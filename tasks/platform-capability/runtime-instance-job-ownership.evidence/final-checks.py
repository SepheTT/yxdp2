import sys, json, hashlib, subprocess, socket, shutil
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / 'backend'))
from urllib.parse import urlsplit, urlunsplit
import psycopg
from psycopg.rows import dict_row
import redis
from app.core.config import get_settings
from app.services.agent_runtime_contracts import canonical_sha256

ROOT=Path.cwd()
OUT=ROOT/'tasks/platform-capability/runtime-instance-job-ownership.evidence'
settings=get_settings()
records=[]
for path in OUT.glob('*-result.json'):
    value=json.loads(path.read_text())
    if value.get('run_id'): records.append(value)
runs=sorted({r['run_id'] for r in records})
with psycopg.connect(settings.pg_dsn,row_factory=dict_row) as conn:
    conn.execute('SET TRANSACTION READ ONLY')
    jobs=conn.execute('''SELECT invocation.invocation_id,job.state FROM domain_tool_invocations invocation
        JOIN domain_tool_jobs job USING(invocation_id) WHERE invocation.run_id=ANY(%s)''',(runs,)).fetchall()
    remaining_schemas=conn.execute("SELECT count(*) AS count FROM pg_namespace WHERE nspname LIKE 'agent_runtime_rti_20261013_%'").fetchone()['count']
    db_exists=conn.execute("SELECT count(*) AS count FROM pg_database WHERE datname='runtime_ownership_20261013_test'").fetchone()['count']
assert all(j['state'] in ('terminal','suspended_manual') for j in jobs)
# Exact keys only in non-default Redis DBs. Do not touch the main queue/DB0.
parts=urlsplit(settings.redis_url)
removed=0
for db in range(1,16):
    transport=redis.Redis.from_url(urlunsplit(parts._replace(path='/'+str(db))))
    for job in jobs:
        job_id='agent-tool:'+str(job['invocation_id'])
        removed+=transport.delete('arq:result:'+job_id,'arq:job:'+job_id,'arq:in-progress:'+job_id,'arq:retry:'+job_id)
        transport.zrem('arq:queue',job_id)
    transport.close()
# A failed old-main claim kept one task-owned temporary storage directory.
# Identify it by this task's exact workspace hashes, not by prefix alone.
workspace_ids={canonical_sha256({'runtime_run_id': run})[:32] for run in runs}
removed_storage=0
for directory in Path('/private/tmp').glob('rti-live-*'):
    workspace=directory/'agent-runtime-workspaces'
    if workspace.is_dir() and any((workspace/name).exists() for name in workspace_ids):
        shutil.rmtree(directory);removed_storage+=1
freeze=json.loads((OUT/'source-freeze.json').read_text())
file_hashes={f:hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in freeze['files']}
head=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
assert file_hashes==freeze['files'] and head==freeze['head']
ports={}
for port in (8018,8118,8019,8119):
    with socket.socket() as s: ports[str(port)]=s.connect_ex(('127.0.0.1',port))==0
before=json.loads((OUT/'main-services-before.json').read_text())
import httpx
main={}
for port in (8000,3000):
    listeners=subprocess.check_output(['lsof','-nP',f'-iTCP:{port}','-sTCP:LISTEN','-t'],text=True).split()
    status=httpx.get(f'http://127.0.0.1:{port}/health' if port==8000 else 'http://127.0.0.1:3000',timeout=10).status_code
    main[str(port)]={'http_status':status,'listeners_unchanged':listeners==before[str(port)]['listeners']}
old_log=Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/storage/dev-processes/review-worker.err.log').read_text(errors='replace')
proof=[]
for record in records:
    own={o['invocation_id'] for o in record.get('own_worker_outcomes',[]) if o['receipt_written']}
    for i,tool in enumerate(record.get('tools',[]),1):
        proof.append({'case':record['case'],'tool_index':i,'tool_name':tool['tool_name'],
          'old_main_worker_observed':str(tool['invocation_id']) in old_log,
          'own_worker_receipt':str(tool['invocation_id']) in own,'status':tool['status']})
(OUT/'all-real-worker-proof.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2)+'\n')
result={'task_domain_jobs':len(jobs),'nonterminal_jobs':sum(j['state'] not in ('terminal','suspended_manual') for j in jobs),
        'remaining_task_runtime_schemas':remaining_schemas,'test_database_exists':bool(db_exists),
        'exact_private_redis_keys_removed':removed,'old_task_storage_directories_removed':removed_storage,
        'temporary_port_listeners':ports,'main_services':main,'head_and_scope_hashes_unchanged':True,
        'budget':json.loads((OUT/'real-request-budget.json').read_text())}
(OUT/'final-checks.json').write_text(json.dumps(result,indent=2)+'\n')
print('final checks:',result)
