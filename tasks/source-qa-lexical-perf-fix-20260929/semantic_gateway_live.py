"""Up to 20 embeddings + 20 Qdrant search POSTs; zero generation/reranking.
Candidate modules replace globals only in this disposable Python process.
No collection ensure, no schema init, no application request or persisted trace.
"""
import importlib,json,time,httpx
from dataclasses import asdict
for name,source in PATCHED_MODULES:
 module=importlib.import_module(name)
 exec(compile(source,'<readonly-candidate:'+name+'>','exec'),module.__dict__)
from app.core.database import get_conn,fetch_one
from app.core.config import get_settings
from app.llm.embedding import _embedding_url
from app.retrieval import vector_qdrant as qd
from app.services import document_retrieval_gateway as gw
settings=get_settings()
embedding_url=_embedding_url(settings.embedding_api_base or settings.llm_api_base)
assert 'minimax' not in (embedding_url+' '+settings.embedding_model_name).lower()
counts={'embedding':0,'qdrant':0};requests=[]
original_qdrant=qd._qdrant_request
def read_query(method,url,payload,**kwargs):
 assert method=='POST' and url.endswith('/points/search') and payload['limit']==300
 assert counts['qdrant']<20
 counts['qdrant']+=1
 item={'number':counts['qdrant'],'limit':payload['limit'],'filter':payload.get('filter')}
 requests.append(item);started=time.perf_counter()
 # One actual transport attempt; no retry is authorized for this measurement.
 code,data=original_qdrant(method,url,payload,max_retries=1,deadline_monotonic=kwargs.get('deadline_monotonic'))
 item.update(ms=(time.perf_counter()-started)*1000,http_status=code,server_seconds=data.get('time'),returned=len(data.get('result',[])))
 return code,data
qd._qdrant_request=read_query
qd._ensure_qdrant_collection=lambda *a,**k: (_ for _ in ()).throw(AssertionError('collection writes forbidden'))
qd._embed=lambda *a,**k: (_ for _ in ()).throw(AssertionError('implicit embedding forbidden'))
for number,turn_id in enumerate(TURN_IDS,1):
 item={'number':number,'turn_id':turn_id}
 try:
  with get_conn() as c:
   c.execute('SET TRANSACTION READ ONLY')
   row=fetch_one(c,"SELECT chat_session_id,dispatch_context_json->'source_qa' AS f FROM chat_agent_turns WHERE turn_id=%s",(turn_id,));f=row['f'];q=f['question'];ids=[d['source_document_id']for d in f['context']['documents']]
   auth=gw.AuthorizationContext(kind='user_chat',actor_user_id=f['actor_user_id'],session_id=row['chat_session_id']);requested=gw.RequestedScope(requested_doc_ids=tuple(ids));scope=gw.resolve_retrieval_scope(c,auth,requested)
   assert len(scope.document_version_scope.canonical_triples)<=64 and not scope.document_version_scope.lifecycle_scopes
   item.update(question=q,requested_document_count=len(ids),effective_document_count=len(scope.document_version_scope.canonical_triples))
   assert counts['embedding']<20;counts['embedding']+=1
   start=time.monotonic();deadline=start+8
   response=httpx.post(embedding_url,json={'model':settings.embedding_model_name,'input':[q],'encoding_format':'float'},headers={'Authorization':'Bearer '+(settings.embedding_api_key or settings.llm_api_key)},timeout=10)
   item.update(embedding_ms=(time.monotonic()-start)*1000,embedding_status=response.status_code)
   response.raise_for_status();vec=response.json()['data'][0]['embedding'];assert len(vec)==settings.embedding_dim
   if number==1:
    outer=gw._deadline_connection(c,gw._DeadlineBudget(time.monotonic()+180))
    gateway_started=time.monotonic()
    bundle=gw.search(outer,query=q,authorization_context=auth,requested_scope=requested,candidate_budget=36,deadline_monotonic=deadline,query_vector=vec,query_embedding_status='remote_ok',semantic_enabled=True,rank_only_fusion=True,prioritize_query_terms=True,query_title_context=True,allow_figure_text=True)
    item.update(gateway_ms=(time.monotonic()-gateway_started)*1000,trace=bundle.trace,bundle=asdict(bundle))
    item['mode']='hybrid' if any(float(r.get('_semantic_score') or 0)>0 for r in bundle.candidates) else 'lexical_only'
    item['target_ranks']={target:next(({'rank':i+1,'hydration':(r.get('structural_ref') or {}).get('structure_hydration_status'),'candidate':r}for i,r in enumerate(bundle.candidates)if r['chunk_id']==target),None)for target in ['kbc_9ca5ce76cb57679ae835842d38e92a6e16734ee6','kbc_68d3beb177a2cf28f9265a43db016519efe9c8a0']}
   else:
    trace={}
    hits=qd.search_semantic_remote(query=q,source_scope='kb',doc_projection_triples=list(scope.document_version_scope.canonical_triples),limit=180,require_searchable=True,query_vector=vec,query_vector_is_authoritative=True,deadline_monotonic=time.monotonic()+60,retrieval_trace=trace)
    item.update(trace=trace,semantic_ids=[r['chunk_id']for r in hits],semantic_count=len(hits))
   item['qdrant_requests']=requests[-1:] if requests else []
 except Exception as exc:
  item['error']={'type':type(exc).__name__,'message':str(exc)}
 item['counts']=dict(counts)
 print(json.dumps(item,ensure_ascii=False,default=str),flush=True)
