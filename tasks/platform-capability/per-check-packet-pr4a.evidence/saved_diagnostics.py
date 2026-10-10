"""Read-only code and provenance diagnostics; no record values leave memory."""
import json,logging,sys,hashlib
from pathlib import Path
logging.disable(logging.CRITICAL)
HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE.parents[2]/'backend')]
from app.core.database import get_conn,fetch_one,fetch_all
from app.services.check_items_contract import CODES,CITATION_CORRECTION_REASONS,LOCAL_RECORD_ERRORS
identity=json.loads((HERE/'real-identity.json').read_text())
def obj(v):return json.loads(v) if isinstance(v,str) else v or {}
allowed=set(CITATION_CORRECTION_REASONS)|set(LOCAL_RECORD_ERRORS)|{'object_original_not_for_object','quote_not_in_original','evidence_policy_rejected'}
def code(v):return v if v in allowed else 'other_code_hash_'+hashlib.sha256(str(v).encode()).hexdigest()
with get_conn() as conn:
 conn.execute('SET TRANSACTION READ ONLY')
 parent=fetch_one(conn,'SELECT output_object_json FROM general_runs WHERE run_id=%s',(identity['run_id'],))
 baseline=fetch_one(conn,'SELECT output_object_json,duration_ms FROM general_runs WHERE run_id=%s',('79f4c88f-6623-4c02-b733-f20563870776',))
 report=obj(parent['output_object_json']);old=obj(baseline['output_object_json'])
 objects=report['coverage_snapshot']['objects'];previous=old['coverage_snapshot']['objects']
 rows=fetch_all(conn,"SELECT frozen_input_json,result_json FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND profile='per_check_packet/v1' ORDER BY item_index",(identity['run_id'],))
 output=[]
 for row in rows:
  frozen=obj(row['frozen_input_json']);saved=obj(row['result_json'])
  no=next(n for n,o in enumerate(objects,1) if o['object_id']==frozen['object']['object_id'])
  item=next(i for i in report['items'] if i['object_id']==frozen['object']['object_id'] and i['check_id']==frozen['check']['check_id'])
  output.append(dict(object_no=no,check_id=frozen['check']['check_id'],conclusion_code=item['conclusion_code'],
   proposed_conclusion_code=item.get('proposed_conclusion_code') if item.get('proposed_conclusion_code') in CODES else None,
   input_gap_codes=frozen['input']['gaps'],context_gap_count=sum(bool(m.get('gap')) for m in frozen['input'].get('record_context',[])),
   rejected_citations=[dict(code=code(r.get('code')),role=r.get('role') if r.get('role') in ('object_original','reference_original','local_rule_original') else None,page_no=r.get('page_no') if type(r.get('page_no')) is int else None) for r in item.get('rejected_citations',[])],
   reference_preparation={k:frozen['input'].get('reference_preparation',{}).get(k) for k in ('logical_preparations','searches','reads','seconds','delivered_chars','incomplete_section','stop_reason')}))
 audits=fetch_all(conn,'SELECT logical_call_id,prompt_tokens FROM llm_call_audit WHERE run_id=%s',('79f4c88f-6623-4c02-b733-f20563870776',))
 result=dict(baseline_metrics=dict(http_attempts=len(audits),logical_calls=len({a['logical_call_id'] for a in audits}),prompt_tokens=sum(a['prompt_tokens'] or 0 for a in audits),seconds=baseline['duration_ms']/1000),objects_same_as_plain_query=[o['object_id'] for o in objects]==[o['object_id'] for o in previous],
  packets=output,baseline_input_gap_pairs=sum('input_gap' in i.get('gap_reasons',[]) for i in old['items']))
 (HERE/'saved-diagnostics.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
print('saved_diagnostics_saved')
