"""Same guide, production gateway/readers, no generative model; code/count/hash only."""
import sys,json,hashlib,logging
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'backend'))
logging.disable(logging.CRITICAL)
from app.core.database import get_conn,fetch_one,fetch_all,loads_json
from app.services.per_check_packet_retrieval import build_packet_query,select_references
from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_payload_executor
from app.services.tool_runtime.read_skill_kb_section_tool import build_read_skill_kb_section_tool
from app.services.deep_agent_tool_runtime_service import _build_generic_kb_receipt_minter
from app.services.knowledge_source_projection_service import HostReceiptRegistry,SCOPE_SKILL_KB
from app.services.patient_record_run_context import load_user
OUT=Path(__file__).resolve().parent
RUN='c599c20e-ffb4-422d-9e4c-38bd9b53558b'
DOC='3c5ba92b-8d35-4fab-a53c-bfec1e42d687'
TERMS=('手术','围手术期','预防','头孢','切口','24小时','疗程')
def obj(v):return loads_json(v,{})
try:
 with get_conn() as conn:
  conn.execute('SET TRANSACTION READ ONLY')
  parent=fetch_one(conn,'SELECT options_json,user_id,output_object_json FROM general_runs WHERE run_id=%s',(RUN,))
  options=obj(parent['options_json']);frozen=options['_packet_execution'];scope=options.get('_object_scope',{}).get('declaration')
  objects=obj(parent['output_object_json'])['coverage_snapshot']['objects']
  actor=load_user(conn,parent['user_id'])
  executor=build_search_skill_kb_payload_executor(conn,skill_id=frozen['skill_id'],bound_doc_ids=[DOC],linearrag_trace=[],actor_user_id=parent['user_id'],query_title_context=True)
  records=[]
  for row in fetch_all(conn,"SELECT frozen_input_json FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND profile='per_check_packet/v1' ORDER BY item_index",(RUN,)):
   r=obj(row['frozen_input_json']);no=next(n for n,o in enumerate(objects,1) if o['object_id']==r['object']['object_id'])
   if no not in (2,7) or r['check']['check_id'] not in ('selection','duration'):continue
   refs,_=select_references(r['check'],frozen['references'])
   new=build_packet_query(r['check'],r['input']['fields'],refs,frozen['field_catalog'],object_scope=scope)['query']
   old_data=json.loads(new);old_data.pop('source_quote');old_data.pop('object_scope_text',None)
   old=json.dumps(old_data,ensure_ascii=False,separators=(',',':'))
   for label,query in [('before',old),('after',new)]:
    result=executor(dict(query=query,top_k=3,_runtime_general_run_id=RUN))
    registry=HostReceiptRegistry(request_id=RUN,scope=SCOPE_SKILL_KB,run_id=RUN);registry.windowed_delivery=True
    minter=_build_generic_kb_receipt_minter(registry,channel='packet_reference')
    run_ctx=SimpleNamespace(run_id=RUN,user_id=parent['user_id'],is_admin=actor.role=='admin',kb_scope=dict(doc_ids=[DOC]))
    dispatch=SimpleNamespace(version_meta=dict(skill_id=frozen['skill_id']),evidence_ledger=None,kb_search_audit=[],kb_read_progress={})
    units=[]
    for rank,hit in enumerate(result.get('results',[])[:3],1):
     reader=build_read_skill_kb_section_tool(conn,receipt_minter=minter,bound_document_id=DOC,max_units=1)
     delivered=reader.build_executor(run_ctx,dispatch)(dict(source_chunk_id=hit['source_chunk_id'],max_chars=12000)).payload
     for u in delivered.get('results',[]):
      text=u['content'];source=registry.delivery_windows[u['source_ref']]['source']
      units.append(dict(rank=rank,page_no=source.get('page_no'),chars=len(text),text_hash=hashlib.sha256(text.encode()).hexdigest(),term_counts={term:text.count(term) for term in TERMS},incomplete_section=not delivered.get('complete',True)))
    records.append(dict(object_no=no,check_id=r['check']['check_id'],variant=label,query_hash=hashlib.sha256(query.encode()).hexdigest(),query_chars=len(query),units=units,search_error=bool(result.get('error') or result.get('ok') is False)))
 (OUT/'retrieval-comparison.json').write_text(json.dumps(dict(generative_calls=0,scope_text_present=scope is not None,records=records),ensure_ascii=False,indent=2))
 print('retrieval_comparison_saved queries',len(records))
except Exception as exc:print('retrieval_comparison_stopped',type(exc).__name__);sys.exit(1)
