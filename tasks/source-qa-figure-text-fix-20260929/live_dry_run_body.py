# Executed with python -B over stdin. No files installed or written remotely.
import base64,collections,hashlib,json,sys,urllib.request,httpx
from pathlib import Path
import app.services.document_structure_contract as structure
original_binding=structure.figure_text_binding
patched_source=base64.b64decode(PATCHED_SOURCE).decode()
exec(compile(patched_source,'<review-only-document_structure_contract>','exec'),structure.__dict__)
def deny(*args,**kwargs):raise RuntimeError('dry_run_http_forbidden')
httpx.post=httpx.get=httpx.request=httpx.Client.send=deny
urllib.request.urlopen=deny
from app.core.database import get_conn,fetch_one,fetch_all
from app.services import canonical_ingest_service as canonical,document_ir_repository_service as ir_repo
from app.services.document_structure_annotation_repository_service import load_structure_annotation
from app.services.document_retrieval_projection_repository_service import load_retrieval_projection
from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3,validate_document_retrieval_projection_v3
D='a3364a73-1b7c-4a7e-867d-213d1898b694';P='prun_bac3e661242aab0ba9a75f486432c261'
with get_conn() as c:
 c.execute('SET TRANSACTION READ ONLY')
 d=canonical._load_document(c,D);assert d['active_parse_run_id']==P
 loaded=ir_repo.load_document_ir(c,P);ir=loaded['document_ir']
 row=fetch_one(c,'SELECT * FROM document_retrieval_projections WHERE projection_id=%s',(d['active_retrieval_projection_id'],))
 arow=fetch_one(c,'SELECT * FROM document_structure_annotations WHERE annotation_id=%s',(row['structure_annotation_id'],))
 annotation=load_structure_annotation(arow,document_ir=ir);old=load_retrieval_projection(row,document_ir=ir,structure_annotation=annotation)
 figure=next(f for f in ir['figures'] if f['figure_id']=='dfigure_83216a18f2d0554d46e038a0');node=next(n for n in ir['figure_nodes'] if n['node_id']=='fnode_f7001d677a413a4b38716800')
 before=original_binding(ir,figure,node);after=structure.figure_text_binding(ir,figure,node)
 kwargs=dict(source_document_id=D,parse_run_id=P,projection_id=old['projection_id'],embedding_identity=old['embedding_identity'],file_id=d['source_file_id'],visibility_scope=d['visibility_scope'],owner_user_id=d['owner_user_id'],folder_id=d['folder_id'],doc_title=d['doc_title'],doc_version=d['doc_version'],table_page_safety=loaded.get('table_page_safety'))
 new=build_document_retrieval_projection_v3(ir,annotation,**kwargs,figure_text_policy=structure.FIGURE_TEXT_POLICY)
 validate_document_retrieval_projection_v3(new,document_ir=ir,structure_annotation=annotation)
 figure_chunks=[v for v in new['chunks'] if v['source_ref'].get('unit_kind')=='figure_node_text'];target=[v for v in figure_chunks if v['source_ref'].get('node_id')==node['node_id']]
 nonfigure=[v for v in new['chunks'] if v not in figure_chunks]
 old_by_id={v['chunk_id']:v for v in old['chunks']};new_by_id={v['chunk_id']:v for v in nonfigure}
 changed=collections.Counter()
 for key in old_by_id.keys() & new_by_id.keys():
  a,b=old_by_id[key],new_by_id[key]
  for field in a.keys() | b.keys():
   if a.get(field)!=b.get(field):changed[field]+=1
 def evidence_key(v):return (v['evidence_text'],v['evidence_text_hash'],v['search_text'],v['search_text_hash'],v['source_unit_id'],json.dumps(v['source_ref'],sort_keys=True,ensure_ascii=False))
 oldset=collections.Counter(evidence_key(v) for v in old['chunks']);newset=collections.Counter(evidence_key(v) for v in nonfigure)
 output={'patched_source_sha256':hashlib.sha256(patched_source.encode()).hexdigest(),'transaction_read_only':fetch_one(c,'SHOW transaction_read_only'),'doc_id':D,'parse_run_id':P,'active_projection_id':row['projection_id'],'ir_hash':ir['ir_hash'],'source_file_sha256':ir['source_file_sha256'],'ir_has_source_document_id':'source_document_id' in ir,'ir_source_id':ir['source_id'],'old_binding':before,'fixed_binding':after,'table_page_safety_present':loaded.get('table_page_safety') is not None,'old_chunk_count':len(old['chunks']),'new_chunk_count':len(new['chunks']),'figure_node_text_count':len(figure_chunks),'target_chunks':target,'nonfigure_count':len(nonfigure),'nonfigure_evidence_and_source_refs_identical':oldset==newset,'same_nonfigure_chunk_ids':old_by_id.keys()==new_by_id.keys(),'changed_nonfigure_fields':changed,'new_only_nonfigure_ids':list(new_by_id.keys()-old_by_id.keys()),'failed_staged_projection':fetch_one(c,"SELECT projection_id,status,chunk_count FROM document_retrieval_projections WHERE projection_id='drp_d39dea47fc5975de7723cde7df4ae6a5'"),'model_calls':0,'database_writes':0,'remote_file_writes':0}
 print(json.dumps(output,ensure_ascii=False,default=str,indent=2))
 assert before is None and after and target
 assert any(all(w in v['evidence_text'] for w in ['缺血性脑卒中史','糖尿病','高血压','超高危']) for v in target)
 assert oldset==newset
