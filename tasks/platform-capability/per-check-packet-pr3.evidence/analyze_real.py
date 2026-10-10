"""Read-only, explicit code/count/hash whitelist; never emits clinical values."""
from pathlib import Path
import sys
sys.path[:0]=[str(Path(__file__).resolve().parents[3]/'backend')]
import json
import hashlib
from collections import Counter
from datetime import datetime
from app.core.database import get_conn, fetch_all, fetch_one, loads_json
from app.services.per_check_packet_service import messages,submission_tool,parse,PacketSubmissionError
from app.services.material_blocks.run_budget import estimate_tokens
ROOT=Path(__file__).resolve().parents[3]
OUT=Path(__file__).resolve().parent
RUN='c599c20e-ffb4-422d-9e4c-38bd9b53558b'
BASE='4de5b178-263a-4f8d-9beb-a7181208b330'
def obj(value):return loads_json(value,{})
with get_conn() as conn:
 conn.execute('SET TRANSACTION READ ONLY')
 parent=fetch_one(conn,'SELECT * FROM general_runs WHERE run_id=%s',(RUN,))
 baseline=fetch_one(conn,'SELECT * FROM general_runs WHERE run_id=%s',(BASE,))
 version=fetch_one(conn,'SELECT input_schema_json FROM skill_versions WHERE skill_version_id=%s',(parent['skill_version_id'],))
 field_keys={f['key'] for f in obj(version['input_schema_json'])['fields']}
 def form_hash(record):
  def find(value,depth=0):
   if not isinstance(value,dict) or depth>5:return []
   found=[value] if field_keys<=set(value) else []
   for item in value.values():
    if isinstance(item,dict):found.extend(find(item,depth+1))
   return found
  found=find(obj(record['inputs_json']))
  if len(found)!=1:raise RuntimeError('form_shape_unavailable')
  form={k:found[0][k] for k in field_keys}
  return hashlib.sha256(json.dumps(form,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
 current_form_hash,baseline_form_hash=form_hash(parent),form_hash(baseline)
 report=obj(parent['output_object_json']);objects=report['coverage_snapshot']['objects']
 object_nos={o['object_id']:n for n,o in enumerate(objects,1)}
 rows=fetch_all(conn,'SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s',(RUN,))
 metrics=[]
 for row in rows:
  if row['profile']!='per_check_packet/v1':continue
  r=obj(row['frozen_input_json']);data=r['input'];stored=obj(row['result_json'])
  references=[o for o in data['originals'] if o['source'].get('source_role')=='reference']
  metrics.append(dict(object_no=object_nos[r['object']['object_id']],check_id=r['check']['check_id'],status=row['status'],error_code=row.get('error_code'),
      original_count=len(data['originals']),object_chars=sum(len(o['text']) for o in data['originals'] if o['source'].get('source_role')=='object'),
      reference_chars=sum(len(o['text']) for o in references),reference_count=len(references),
      estimated_payload_tokens=estimate_tokens(dict(messages=messages(r),tools=[submission_tool(r)])),
      preparation=data.get('reference_preparation'),
      reference_topic_counts=[dict(page_no=o['source'].get('page_no'),matches={term:o['text'].count(term) for term in ('手术','预防','疗程','24小时','结核','肺炎')}) for o in references]))
 calls=fetch_all(conn,'SELECT model_name,prompt_tokens FROM llm_call_audit WHERE run_id=%s ORDER BY created_at',(RUN,))
 old_calls=fetch_all(conn,'SELECT model_name FROM llm_call_audit WHERE run_id=%s',(BASE,))
 paths=['backend/app/services/'+f for f in ('per_check_packet_retrieval.py','per_check_packet_service.py','per_check_packet_input.py','per_check_packet_contract.py','general_task_service.py','skill_run_service.py','tool_runtime/search_skill_kb_tool.py','tool_runtime/read_skill_kb_section_tool.py')]
 started=datetime.fromisoformat(str(parent['started_at'] or obj(parent['options_json']).get('_packet_parent_started_at') or parent['created_at']).replace('Z','+00:00')).timestamp()
 hashes={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in paths}
 summary=dict(packet_metrics=metrics,form_inputs_identical=current_form_hash==baseline_form_hash,form_input_hash=current_form_hash,baseline_form_input_hash=baseline_form_hash,model_names_match=sorted({r['model_name'] for r in calls})==sorted({r['model_name'] for r in old_calls}),
   encounter_binding_match=hashlib.sha256(json.dumps(obj(parent['inputs_json']).get('input_files'),sort_keys=True).encode()).hexdigest()==hashlib.sha256(json.dumps(obj(baseline['inputs_json']).get('input_files'),sort_keys=True).encode()).hexdigest(),
   production_files_unchanged_since_run_started=all((ROOT/p).stat().st_mtime<=started for p in paths),production_hashes=hashes)
 (OUT/'real-analysis.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
 print('real_analysis_saved','packets',len(metrics),'models_match',summary['model_names_match'])
