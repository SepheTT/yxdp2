import json,httpx,subprocess
from pathlib import Path
from app.core.database import get_conn,fetch_all,fetch_one
out=Path(__file__).parent
proof={'runtime_schemas_retained':[], 'owned_jobs_nonterminal':0,'canonical_health':{},'temporary_listeners':{}}
with get_conn() as conn:
 conn.execute('SET TRANSACTION READ ONLY')
 runs=[]
 for suffix in ('a','b','c','d'):
  schema='agent_runtime_selectrun_20261012_'+suffix
  if not fetch_one(conn,'SELECT 1 FROM information_schema.schemata WHERE schema_name=%s',(schema,)):continue
  ops=fetch_all(conn,f'SELECT run_id,engine_state,terminal_outcome FROM "{schema}".agent_operation_index')
  runs.extend(row['run_id'] for row in ops if row['run_id'])
  proof['runtime_schemas_retained'].append({'schema':schema,'operation_count':len(ops),'engine_states':[row['engine_state'] for row in ops]})
 if runs:
  proof['owned_jobs_nonterminal']=fetch_one(conn,"SELECT count(*) n FROM domain_tool_jobs job JOIN domain_tool_invocations invocation USING(invocation_id) WHERE invocation.run_id=ANY(%s) AND job.state<>'terminal'",(runs,))['n']
 proof['pg_stat_activity']=fetch_one(conn,'SELECT count(*) n FROM pg_stat_activity')['n']
for port in (8037,8137,6437):
 r=subprocess.run(['lsof','-tiTCP:'+str(port),'-sTCP:LISTEN'],capture_output=True,text=True)
 proof['temporary_listeners'][str(port)]=bool(r.stdout.strip())
with httpx.Client(timeout=5) as client:
 for port,path in ((8000,'/health'),(3000,'/')):
  try:proof['canonical_health'][str(port)]=client.get('http://127.0.0.1:'+str(port)+path).status_code
  except Exception:proof['canonical_health'][str(port)]='unavailable'
(out/'final-isolation.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2))
print('isolation checks',{'owned_jobs_nonterminal':proof['owned_jobs_nonterminal'],'temporary_listeners':proof['temporary_listeners'],'canonical_health':proof['canonical_health']})
