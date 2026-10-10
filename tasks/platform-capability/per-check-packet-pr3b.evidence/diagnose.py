"""Read-only metadata whitelist, never submitted cell/quote values."""
import json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'backend'))
from app.core.database import get_conn,fetch_one,fetch_all,loads_json
from app.services.per_check_packet_service import parse,PacketSubmissionError
OUT=Path(__file__).resolve().parent
RUN='c599c20e-ffb4-422d-9e4c-38bd9b53558b'
def obj(v):return loads_json(v,{})
def shape(v,level=0):
 result={'type':type(v).__name__}
 if isinstance(v,str):
  result['chars']=len(v)
  if level<3:
   try:result['decoded']=shape(json.loads(v),level+1)
   except ValueError:result['json_valid']=False
 if isinstance(v,list):
  result['count']=len(v)
  if level<4:result['elements']=[shape(i,level+1) for i in v]
 if isinstance(v,dict) and level<5:
  allowed=('columns','start_row','rows','cells','basis','source_ref','quote','page_no')
  result['known_fields']={k:shape(v[k],level+1) for k in allowed if k in v}
  result['other_key_count']=sum(k not in allowed for k in v)
 return result
def feedback(response,resource):
 try:parse(response,resource);return {'accepted':True}
 except PacketSubmissionError as exc:return exc.feedback
try:
 with get_conn() as conn:
  conn.execute('SET TRANSACTION READ ONLY')
  version=fetch_one(conn,'SELECT is_published FROM skill_versions WHERE skill_version_id=%s',('ce28bd00-d308-4a8b-aad4-0b8bc275a260',))
  bindings=fetch_all(conn,'SELECT doc_id FROM skill_kb_bindings WHERE skill_id=%s',('2b37e769-dfcf-42e3-8e2c-32dddb510e1c',))
  parent=fetch_one(conn,'SELECT output_object_json FROM general_runs WHERE run_id=%s',(RUN,))
  report=obj(parent['output_object_json']);objects=report['coverage_snapshot']['objects']
  failed=fetch_all(conn,"SELECT frozen_input_json,attempts_json,error_code FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND error_code='packet_submission_shape'",(RUN,))
  records=[]
  for r in failed:
   resource=obj(r['frozen_input_json']);responses=[a['response'] for h in obj(r['attempts_json']) for a in h.get('packet_responses',[])]
   records.append({'object_no':next(n for n,o in enumerate(objects,1) if o['object_id']==resource['object']['object_id']), 'check_id':resource['check']['check_id'],'rounds':[dict(finish_reason=x.get('finish_reason'),call_count=len(x.get('tool_calls') or []),arguments=shape(json.loads(x['tool_calls'][0]['function']['arguments'])),parse_feedback=feedback(x,resource)) for x in responses]})
  result={'draft_exists':version is not None,'draft_unpublished':version is not None and not version['is_published'],'binding_count':len(bindings),'guide_bound':any(r['doc_id']=='3c5ba92b-8d35-4fab-a53c-bfec1e42d687' for r in bindings),'failed_count':len(failed),'failures':records}
 (OUT/'prior-shapes.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
 print('diagnosis_saved failed_count',len(failed))
except Exception as exc:print('diagnosis_stopped',type(exc).__name__);sys.exit(1)
