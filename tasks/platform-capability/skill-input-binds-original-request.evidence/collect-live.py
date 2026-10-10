import hashlib,json,subprocess
from pathlib import Path
import psycopg
from psycopg.rows import dict_row
from app.core.config import get_settings

OUT=Path(__file__).resolve().parent
raw=json.loads((OUT/'live-result.json').read_text())
text=(OUT/'synthetic-case.txt').read_text()
settings=get_settings()
def obj(value): return json.loads(value) if isinstance(value,str) else (value or {})
with psycopg.connect(settings.pg_dsn,row_factory=dict_row) as conn:
    for child in raw['children']:
        row=conn.execute('SELECT input_text,inputs_json,options_json,status,duration_ms,started_at,ended_at,trace_json FROM general_runs WHERE run_id=%s',(child['run_id'],)).fetchone()
        actual=obj(row['inputs_json'])['input_text']
        child['legacy_input_text_preview_chars']=len(row['input_text'])
        child['input_text_chars']=len(actual)
        child['input_text_sha256']=hashlib.sha256(actual.encode()).hexdigest()
        child['equals_original']=actual==text
        child['contains_full_original']=text in actual
        child['original_body_sha256']=hashlib.sha256(text.encode()).hexdigest() if text in actual else None
        child['input_evidence']='general_runs.inputs_json.input_text (canonical snapshot)'
        child['status']=row['status']
        child['duration_ms']=row['duration_ms']
        child['original_user_request_chars']=len(obj(row['options_json']).get('original_user_request') or '')
        child['original_user_request_equals_original']=obj(row['options_json']).get('original_user_request')==text
    parent=json.loads((OUT/'live-selection.json').read_text())['first_turn']['runtime_run_id']
    ids=[parent]+[r['run_id'] for r in raw['children']]
    audits=conn.execute('SELECT run_id,task_name,model_name,status_code,error_kind,elapsed_ms FROM llm_call_audit WHERE run_id=ANY(%s) ORDER BY created_at',(ids,)).fetchall()
    raw['model_calls']=len(audits)
    raw['model_audits']=audits
    raw['parent_host']=conn.execute('SELECT state,created_at,terminal_at,current_round FROM agent_host_runs WHERE runtime_run_id=%s',(parent,)).fetchone()
raw['collection_note']='Original live-result used the 2000-character legacy preview column; this read-only collection replaces that metric with the full canonical input snapshot. No additional user turn or model call.'
(OUT/'live-verified.json').write_text(json.dumps(raw,ensure_ascii=False,indent=2,default=str))
print(json.dumps({'children':raw['children'],'model_calls':raw['model_calls'],'seconds':raw['seconds'],'models':sorted(set(r['model_name'] for r in audits))},default=str))
