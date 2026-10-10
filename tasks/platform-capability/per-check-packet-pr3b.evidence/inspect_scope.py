"""Read-only scope codes and source hashes; no reasons/quotes/identifiers."""
import sys,json,hashlib
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'backend'))
from app.core.database import get_conn,fetch_all,fetch_one,loads_json
from app.services.per_object_scope_service import parse
OUT=Path(__file__).resolve().parent
RUN=json.loads((OUT/'real-identity.json').read_text())['run_id']
def obj(v):return loads_json(v,{})
def digest(v):return hashlib.sha256(json.dumps(v,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
try:
 result=[]
 with get_conn() as c:
  c.execute('SET TRANSACTION READ ONLY')
  for run in ('c599c20e-ffb4-422d-9e4c-38bd9b53558b',RUN):
   parent=fetch_one(c,'SELECT output_object_json FROM general_runs WHERE run_id=%s',(run,))
   objects=obj(parent['output_object_json'])['coverage_snapshot']['objects'];nos={o['object_id']:n for n,o in enumerate(objects,1)}
   batches=[]
   for row in fetch_all(c,"SELECT frozen_input_json,result_json,attempts_json FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND profile='object_scope/v1' ORDER BY item_index",(run,)):
    frozen=obj(row['frozen_input_json']);saved=obj(row['result_json']);group=frozen['objects']
    if not group:continue
    body=saved['submission']['output_object'];raw=body['decisions'];qualified=body['qualified_decisions']
    texts=[dict(object_no=nos[o['object_id']],text_hashes=[hashlib.sha256(r['text'].encode()).hexdigest() for r in o['rows']]) for o in group]
    batches.append(dict(scope_text_hash=digest(frozen['scope']['declaration']['text']),original_rows_hash=digest(texts),decisions=[dict(object_no=nos[d['object_id']],raw_decision=d['decision'],qualified_decision=qualified[d['object_id']]['decision'],gap_code=qualified[d['object_id']].get('gap')) for d in raw]))
   result.append(dict(run_id=run,batches=batches))
 (OUT/'scope-comparison.json').write_text(json.dumps(dict(runs=result,scope_text_identical=result[0]['batches'][0]['scope_text_hash']==result[1]['batches'][0]['scope_text_hash'],original_rows_identical=result[0]['batches'][0]['original_rows_hash']==result[1]['batches'][0]['original_rows_hash']),indent=2))
 print('scope_comparison_saved')
except Exception as exc:print('scope_comparison_stopped',type(exc).__name__);sys.exit(1)
