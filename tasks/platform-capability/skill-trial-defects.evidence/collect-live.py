"""Recover evidence for the already submitted single turn; read-only, no model calls."""
import json
from pathlib import Path
import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings
OUT=Path(__file__).resolve().parent
submitted=json.loads((OUT/'live-submitted.json').read_text());target=json.loads((OUT/'live-target.json').read_text())
def read(query,params=()):
 with psycopg.connect(get_settings().pg_dsn,row_factory=dict_row) as conn:
  conn.execute('SET TRANSACTION READ ONLY')
  return conn.execute(query,params).fetchall()
turn=read('SELECT turn_id,state,runtime_run_id,error_code,dispatch_context_json FROM chat_agent_turns WHERE chat_session_id=%s ORDER BY created_at DESC LIMIT 1',(submitted['session_id'],))[0]
context=turn.pop('dispatch_context_json',{}) or {}
if isinstance(context,str):context=json.loads(context)
run=turn['runtime_run_id']
tools=read('''SELECT i.tool_name,r.status,r.effect_committed,
 i.args_json->>'skill_id' AS skill_id, i.args_json->>'action' AS action
 FROM domain_tool_invocations i JOIN domain_tool_receipts r USING(invocation_id)
 WHERE i.run_id=%s ORDER BY i.created_at''',(run,))
children=read('''SELECT DISTINCT g.run_id,g.skill_id,g.skill_version_id,g.status
 FROM general_runs g JOIN domain_tool_receipts r ON r.result_json::text LIKE '%%' || g.run_id || '%%'
 JOIN domain_tool_invocations i USING(invocation_id) WHERE i.run_id=%s''',(run,))
completion=read('SELECT completion_kind,qualified,failure_codes FROM completion_receipts WHERE run_id=%s',(run,))
host=read('SELECT state,current_round FROM agent_host_runs WHERE runtime_run_id=%s',(run,))
success=bool(context.get('structured_skill_target',{}).get('skill_version_id')==target['skill_version_id']
 and context.get('answer_mode')=='enhanced' and 'source_qa' not in context
 and any(c['skill_id']==target['skill_id'] and c['skill_version_id']==target['skill_version_id'] and c['status']=='success' for c in children))
proof={'request':submitted,'target':target,'turn':turn,'host':host,'answer_mode':context.get('answer_mode'),
 'structured_skill_target':context.get('structured_skill_target'),'source_qa_dispatch_present':'source_qa' in context,
 'tools':tools,'general_runs':children,'completion_receipts':completion,'runtime_schema':'agent_runtime_skilltrial_20261012_d',
 'actual_selected_skill_executed':success,'evidence_recovery':'read-only recovery after collection SQL placeholder error; no retry of request'}
(OUT/'live-proof.json').write_text(json.dumps(proof,ensure_ascii=False,indent=2,default=str))
print('actual selected capability executed successfully:',success)
print('turn state:',turn['state'],'tool count:',len(tools),'qualified completion:',any(c['qualified'] for c in completion))
