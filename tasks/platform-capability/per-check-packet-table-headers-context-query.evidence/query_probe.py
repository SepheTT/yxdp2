"""Same guide/scope/budget, old/new selection query. No raw record output."""
import sys,json,logging,hashlib
from copy import deepcopy
from pathlib import Path
logging.disable(logging.CRITICAL)
ROOT=Path(__file__).resolve().parents[3];sys.path[:0]=[str(ROOT/'backend'),str(ROOT)]
from app.core.database import get_conn,fetch_one,fetch_all,loads_json
from app.services.document_retrieval_gateway import AuthorizationContext,RequestedScope,search
from app.services.per_check_packet_retrieval import build_packet_query
HERE=Path(__file__).resolve().parent;RUN='0695866a-0103-4442-a3c4-e903da33b424';DOC='3c5ba92b-8d35-4fab-a53c-bfec1e42d687'
with get_conn() as c:
 c.execute('SET TRANSACTION READ ONLY')
 parent=fetch_one(c,'SELECT user_id,options_json,output_object_json FROM general_runs WHERE run_id=%s',(RUN,))
 frozen=loads_json(parent['options_json'],{})['_packet_execution']
 report=loads_json(parent['output_object_json'],{});objects=report['coverage_snapshot']['objects']
 ledger=fetch_all(c,"SELECT frozen_input_json FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND profile='per_check_packet/v1' ORDER BY item_index",(RUN,))
 result=[]
 for item in ledger:
  r=loads_json(item['frozen_input_json'],{});check=r['check']
  if check['check_id']!='selection':continue
  no=next(n for n,o in enumerate(objects,1) if o['object_id']==r['object']['object_id']);data=r['input'];fields=[]
  for selector in check['input_scope'].get('fields',[]):
   meta=next((m for m in data.get('record_context',[]) if m['field_key']==selector['field_key']),None)
   if not meta or meta['gap']:continue
   originals=[x['text'] for ref in meta['source_refs'] for x in data['originals'] if x['source']['source_ref']==ref]
   if originals:fields.append(dict(selector=selector,values=[dict(originals=originals)]))
  old=deepcopy(check);old['input_scope']['fields']=[s for s in old['input_scope'].get('fields',[]) if s['scope']!='context']
  queries={'before':build_packet_query(old,data['fields'],[],object_scope=frozen.get('object_scope')),'after':build_packet_query(check,[*data['fields'],*fields],[],object_scope=frozen.get('object_scope'),object_name=r['object'].get('name'))}
  for mode,built in queries.items():
   bundle=search(c,query=built['query'],authorization_context=AuthorizationContext(kind='admin_diagnostic',actor_user_id=parent['user_id']),requested_scope=RequestedScope(requested_doc_ids=(DOC,)),candidate_budget=12,context_token_budget=0,allow_linearrag=False,query_title_context=True)
   hits=[]
   for h in list(bundle.candidates):
    text=h.get('content') or h.get('chunk_text') or h.get('text') or ''
    hits.append(dict(page_no=h.get('page_no'),recommendation_table_hit=bool(h.get('page_no') in (73,74) and '切口' in text and '头孢唑林' in text)))
   result.append(dict(object_no=no,mode=mode,query_chars=len(built['query']),query_hash=built['query_hash'],prepared_context_fields=len(fields) if mode=='after' else 0,top3_pages=[h['page_no'] for h in hits[:3]],top6_pages=[h['page_no'] for h in hits[:6]],top3_appendix_hits=sum(h['recommendation_table_hit'] for h in hits[:3]),top6_appendix_hits=sum(h['recommendation_table_hit'] for h in hits[:6]),candidate_appendix_hits=sum(h['recommendation_table_hit'] for h in hits)))
 HERE.joinpath('query-probe.json').write_text(json.dumps(dict(baseline_run_id=RUN,guide_doc_id=DOC,candidate_budget=12,context_token_budget=0,model_supplement=False,rows=result),indent=2))
 print('query_probe_saved')
