"""Persisted final evidence: strict metadata/code/count/hash whitelist only."""
import sys,json,hashlib,os,logging
from pathlib import Path
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'backend'))
logging.disable(logging.CRITICAL)
from app.core.database import get_conn,fetch_one,fetch_all,loads_json
from app.services.per_check_packet_service import messages,submission_tool,parse,PacketSubmissionError
from app.core.forbidden_models import is_forbidden_model
OUT=Path(__file__).resolve().parent
RUN=json.loads((OUT/'real-identity.json').read_text())['run_id']
BASES=('4de5b178-263a-4f8d-9beb-a7181208b330','509b0de7-8b1c-4927-ab16-60e39a6e367f','c599c20e-ffb4-422d-9e4c-38bd9b53558b','dfa7174b-d264-49ca-b880-cf3e3141abd2',RUN)
def obj(v):return loads_json(v,{})
try:
 with get_conn() as conn:
  conn.execute('SET TRANSACTION READ ONLY')
  records=[];form_hashes=[];models=[]
  for run in BASES:
   parent=fetch_one(conn,'SELECT skill_version_id,status,inputs_json,output_object_json,duration_ms FROM general_runs WHERE run_id=%s',(run,))
   if parent['status'] in ('running','queued'):raise RuntimeError('run_not_terminal')
   report=obj(parent['output_object_json']);objects=report['coverage_snapshot']['objects']
   field_keys={f['key'] for f in obj(fetch_one(conn,'SELECT input_schema_json FROM skill_versions WHERE skill_version_id=%s',(parent['skill_version_id'],))['input_schema_json'])['fields']}
   def forms(v,depth=0):
    if not isinstance(v,dict) or depth>5:return []
    found=[{k:v[k] for k in field_keys}] if field_keys<=set(v) else []
    for x in v.values():
     if isinstance(x,dict):found.extend(forms(x,depth+1))
    return found
   form=forms(obj(parent['inputs_json']))
   if len(form)!=1:raise RuntimeError('form_ambiguous')
   form_hashes.append(hashlib.sha256(json.dumps(form[0],sort_keys=True,ensure_ascii=False).encode()).hexdigest())
   audits=fetch_all(conn,'SELECT logical_call_id,model_name,prompt_tokens,cached_prompt_tokens,generation_params_json FROM llm_call_audit WHERE run_id=%s ORDER BY created_at,audit_call_id',(run,))
   models.append(sorted(set(a['model_name'] for a in audits)))
   stages={};seen_batches=set();cache_rounds={}
   for a in audits:
    stage=obj(a['generation_params_json']).get('audit_metadata',{}).get('stage')
    stage=stage if stage in ('check_packet','object_scope') else 'other'
    bucket=stages.setdefault(stage,dict(calls=0,input_tokens=0,cached_prompt_tokens=0,unknown_cached_usage=0))
    if stage=='check_packet':
     batch=obj(a['generation_params_json']).get('audit_metadata',{}).get('batch_id')
     round_kind='first_packet_request' if batch not in seen_batches else 'correction_or_retry'
     seen_batches.add(batch)
     rb=cache_rounds.setdefault(round_kind,dict(calls=0,cached_prompt_tokens=0,positive_cache_calls=0))
     rb['calls']+=1;rb['cached_prompt_tokens']+=a['cached_prompt_tokens'] or 0;rb['positive_cache_calls']+=bool(a['cached_prompt_tokens'])
    bucket['calls']+=1;bucket['input_tokens']+=a['prompt_tokens'] or 0;bucket['cached_prompt_tokens']+=a['cached_prompt_tokens'] or 0;bucket['unknown_cached_usage']+=a['cached_prompt_tokens'] is None
   packets=fetch_all(conn,"SELECT frozen_input_json,result_json,attempts_json,error_code,status FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND profile='per_check_packet/v1' ORDER BY item_index",(run,))
   rejected=[b for i in report['items'] for b in i.get('rejected_citations',[])]
   records.append(dict(run_id=run,status=parent['status'],seconds=parent['duration_ms']/1000,http_calls=len(audits),logical_calls=len(set(a['logical_call_id'] for a in audits)),input_tokens=sum(a['prompt_tokens'] or 0 for a in audits),unknown_input_usage=sum(a['prompt_tokens'] is None for a in audits),cached_prompt_tokens=sum(a['cached_prompt_tokens'] or 0 for a in audits),cached_usage_unknown=sum(a['cached_prompt_tokens'] is None for a in audits),format_failures=sum(r['error_code']=='packet_submission_shape' for r in packets),citation_rejected_items=sum('citation_rejected' in i['gap_reasons'] for i in report['items']),source_page_mismatch_count=sum(b.get('code')=='source_page_mismatch' for b in rejected),rejection_codes=dict(Counter(b['code'] for b in rejected)),conclusion_codes=dict(Counter(i['conclusion_code'] for i in report['items'])),per_object_codes=[dict(object_no=n,codes=dict(Counter(i['conclusion_code'] for i in report['items'] if i['object_id']==o['object_id']))) for n,o in enumerate(objects,1)],forbidden_model_used=any(is_forbidden_model(a['model_name']) for a in audits),stages=stages,packet_cache_rounds=cache_rounds))
   if run==RUN:
    resources=[obj(p['frozen_input_json']) for p in packets]
    # Provider sees a fixed tool definition + common system text before packet data.
    prefix_parts=[json.dumps(dict(tools=[submission_tool(r)],system=messages(r)[0]),ensure_ascii=False,separators=(',',':')).encode() for r in resources]
    wire=[json.dumps(dict(tools=[submission_tool(r)],messages=messages(r)),ensure_ascii=False,separators=(',',':')).encode() for r in resources]
    prefix=os.path.commonprefix(wire)
    system_bytes=[messages(r)[0]['content'].encode() for r in resources]
    prefix_summary=dict(packet_count=len(resources),tools_equal=all(submission_tool(r)==submission_tool(resources[0]) for r in resources),system_equal=len(set(system_bytes))==1,common_system_utf8_bytes=len(system_bytes[0]),common_tool_and_system_utf8_bytes=len(prefix_parts[0]),all_common_parts_identical=len(set(prefix_parts))==1,common_serialized_prefix_bytes=len(prefix),common_prefix_hash=hashlib.sha256(prefix).hexdigest())
    replay=[]
    for r in packets:
     resource=obj(r['frozen_input_json'])
     for h in obj(r['attempts_json']):
      for a in h.get('packet_responses',[]):
       try:parse(a['response'],resource);code='accepted'
       except PacketSubmissionError:code='packet_submission_shape'
       replay.append(code)
    records[-1]['persisted_submission_parse_codes']=dict(Counter(replay))
  result=dict(metrics=records,form_inputs_identical=len(set(form_hashes))==1,form_input_hashes=form_hashes,models_identical=all(m==models[0] for m in models),prefix=prefix_summary)
 (OUT/'comparison.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
 print('comparison_saved runs',len(records),'forms_identical',result['form_inputs_identical'])
except Exception as exc:print('comparison_stopped',type(exc).__name__);sys.exit(1)
