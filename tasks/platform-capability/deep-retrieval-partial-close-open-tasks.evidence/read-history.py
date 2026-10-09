import json, os
from pathlib import Path
import psycopg
from psycopg.rows import dict_row

out = Path(__file__).resolve().parent
run = 'agent_run_22ffe8e91e5c3400abf96518021d110e0163840e48efa026'
with psycopg.connect(os.environ['PG_DSN'], row_factory=dict_row) as c:
    c.execute('SET TRANSACTION READ ONLY')
    host = c.execute('SELECT runtime_session_id,state,current_round FROM agent_host_runs WHERE runtime_run_id=%s', (run,)).fetchone()
    finals = c.execute('SELECT receipt_id,finalization_kind,final_text,final_text_hash,artifact_projection_json,tool_receipt_refs,model_receipt_refs FROM assistant_finalization_receipts WHERE run_id=%s', (run,)).fetchall()
    completion = c.execute('SELECT qualified,failure_codes,validation_refs FROM completion_receipts WHERE run_id=%s', (run,)).fetchall()
    tasks = c.execute("SELECT value FROM agent_runtime.agent_registers WHERE session_id=%s AND namespace='fact.custom' AND register_key=%s", (host['runtime_session_id'], 'yxdp.tasks/'+run)).fetchone()
    rows = c.execute('SELECT i.invocation_id,i.tool_name,r.receipt_id,r.status,r.effect_committed,r.termination_eligible,r.result_json FROM domain_tool_invocations i JOIN domain_tool_receipts r USING(invocation_id) WHERE i.run_id=%s ORDER BY i.created_at', (run,)).fetchall()
    # Only Host terminal results, without model dispatch tokens or full source contexts.
    terminals = []
    tools = []
    for row in rows:
        result = row.pop('result_json')
        row['job_state'] = 'terminal'
        if result.get('terminal') is not True:
            tools.append({**row, 'result_json': {}})
            continue
        row['result_json'] = {k:result[k] for k in ['phase','status','terminal','control','terminal_reason','parent_unfinished_status','parent_decision'] if k in result}
        if isinstance(row['result_json'].get('parent_decision'),dict):
            row['result_json']['parent_decision'] = {k:v for k,v in row['result_json']['parent_decision'].items() if k not in ['completion_token']}
        terminals.append(row)
        tools.append(row)
    messages = c.execute("SELECT seq,entry_type,payload->'message'->>'role' AS role,payload->'message'->>'stopReason' AS stop_reason,custom_type FROM agent_runtime.agent_entries WHERE session_id=%s AND seq IN (420,431,446,448) ORDER BY seq", (host['runtime_session_id'],)).fetchall()
data = {'run_id':run,'host':host,'finalizers':finals,'completions':completion,'task_state':tasks,'terminal_tools':terminals,'tools':tools,'sequences':messages}
(out/'Q11-history.json').write_text(json.dumps(data,ensure_ascii=False,indent=2,default=str))
print(json.dumps({'run_id':run,'host':host,'completion':completion,'tasks':tasks,'finalization_kind':finals[0]['finalization_kind'],'response_parts':finals[0]['artifact_projection_json'].get('composable_response_parts'),'terminal_statuses':[r['result_json']['status'] for r in terminals]},ensure_ascii=False))
