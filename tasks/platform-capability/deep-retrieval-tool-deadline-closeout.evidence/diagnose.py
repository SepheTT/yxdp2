import json,sys,os
from pathlib import Path
import psycopg
from app.core.config import get_settings
OUT=Path(__file__).parent
run="agent_run_14b7e57bdb2dc42e3e751b01131cc1b1f0dc1359237b23ad"
with psycopg.connect(get_settings().pg_dsn, options="-c default_transaction_read_only=on -c statement_timeout=20000 -c lock_timeout=1000") as c:
 out={"read_only":c.execute("SHOW transaction_read_only").fetchone()[0]}
 def query(label,q,args=(run,)):
  cur=c.execute(q,args);out[label]=[dict(zip([d.name for d in cur.description],r)) for r in cur.fetchall()]
 query("invocations", "SELECT invocation_id,tool_name,args_json->>'action' AS action,created_at,deadline_at FROM domain_tool_invocations WHERE run_id=%s ORDER BY created_at")
 query("jobs", "SELECT j.* FROM domain_tool_jobs j JOIN domain_tool_invocations i USING(invocation_id) WHERE i.run_id=%s ORDER BY i.created_at")
 query("frozen", "SELECT frozen_target_json->'tool_specs' AS tool_specs, frozen_target_json->'composable_parent_runtime_contract' AS parent_contract, frozen_target_json->'composable_qfo_contract'->'limits' AS local_limits, frozen_target_json->'source_read_lifecycle' AS source_read_lifecycle FROM agent_host_runs WHERE runtime_run_id=%s")
 query("audits", "SELECT task_name,source_kind,source_id,elapsed_ms,created_at,prompt_tokens,completion_tokens,error_kind FROM llm_call_audit WHERE source_id=%s ORDER BY created_at")
 query("receipts", "SELECT r.receipt_id,r.invocation_id,r.status,r.error_code,r.created_at,r.result_json->'_host_execution' AS execution,r.result_json->'execution_failure' AS failure FROM domain_tool_receipts r JOIN domain_tool_invocations i USING(invocation_id) WHERE i.run_id=%s ORDER BY r.created_at")
 query("runtime_facts", "SELECT entry_type,custom_type,seq,payload FROM agent_runtime_drfind_20261010.agent_entries WHERE session_id=%s AND entry_type='custom' AND custom_type IN ('yxdp.tool-accepted.v1','yxdp.run-terminal.v1') ORDER BY seq", ('agent_chat_996f3abe3c305f019f74b3bba5349008',))
 c.rollback()
 # No provider/grant fields selected. Tool specifications carry schemas, no secrets.
 (OUT/'q07-database.json').write_text(json.dumps(out,ensure_ascii=False,indent=2,default=str))
 print('readonly evidence saved; counts:',{k:len(v) for k,v in out.items() if isinstance(v,list)})
