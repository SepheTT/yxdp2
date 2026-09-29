"""SELECT-only comparison. Candidate source loaded into this disposable process only."""
import json, time, types
from app.core.database import get_conn, fetch_all
from app.services import document_retrieval_gateway as gw
from app.retrieval.query_priority_terms import select_lexical_residual_relation_facets
from app.retrieval import pg_fts

old = pg_fts.search_retrieval_chunks_fts
candidate = types.ModuleType('app.retrieval.pg_fts_candidate')
exec(compile(CANDIDATE_SOURCE, '<candidate-pg-fts>', 'exec'), candidate.__dict__)
class Capture:
 def __init__(self): self.statements=[]
 def cursor(self): return self
 def __enter__(self): return self
 def __exit__(self,*args): pass
 def execute(self,sql,params): self.statements.append((sql,params))
 def fetchall(self): return []
def profile(c, statements):
 rows=[]; elapsed=0; plans=[]
 for sql,params in statements:
  t=time.perf_counter(); rows.extend(c.execute(sql,params).fetchall());elapsed+=(time.perf_counter()-t)*1000
  cache_key=json.dumps([sql,params],ensure_ascii=False,sort_keys=True)
  if cache_key in BASELINE_PLANS:
   plans.append({'reused_previous_identical_sql_plan':BASELINE_PLANS[cache_key]})
  else:
   plans.append(c.execute('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) '+sql,params).fetchone())
 rows.sort(key=lambda x:(-float(x['lexical_score']),str(x['chunk_id']))) if len(statements)>1 else None
 return {'ms':elapsed,'rows':[{k:x[k] for k in ('chunk_id','lexical_score')} for x in rows[:180]],'plans':plans,'statements':statements}
with get_conn() as c:
 c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
 turns=fetch_all(c,"""SELECT turn_id,chat_session_id,created_at,dispatch_context_json->'source_qa' AS f
 FROM chat_agent_turns WHERE created_at>=now()-interval '14 days'
 AND dispatch_context_json->'source_qa' IS NOT NULL ORDER BY created_at DESC""")
 turns.sort(key=lambda t: t['chat_session_id']!='cc5d1d36-342b-4818-8d6d-ed4cc1e42e84')
 seen=set()
 for t in turns:
  f=t['f'];q=f.get('question','')
  key=' '.join(q.split())
  if not key or key in seen: continue
  seen.add(key)
  if len(seen)>20:break
  ids=[d['source_document_id'] for d in f['context']['documents']]
  scope=gw.resolve_retrieval_scope(c,gw.AuthorizationContext(kind='user_chat',actor_user_id=f['actor_user_id'],session_id=t['chat_session_id']),gw.RequestedScope(requested_doc_ids=tuple(ids)))
  vs=scope.document_version_scope
  assert not vs.lifecycle_scopes and not vs.legacy_doc_ids and len(vs.canonical_triples)<=64
  args=dict(source_scope='kb',doc_projection_triples=list(vs.canonical_triples),limit=180,require_searchable=True,prioritize_query_terms=True,query_facet_ranking=bool(select_lexical_residual_relation_facets(q)),query_title_context=True,query_facet_doc_ids=gw._named_source_doc_ids(q,scope))
  captures=[]
  for fn in (old,candidate.search_retrieval_chunks_fts):
   cap=Capture();fn(q,conn=cap,**args);captures.append(cap.statements)
  # Alternate order to reduce systematic cache-order advantage.
  results={}
  for idx in ([0,1] if len(seen)%2 else [1,0]):results[idx]=profile(c,captures[idx])
  item={'number':len(seen),'turn_id':t['turn_id'],'session_id':t['chat_session_id'],'question':q,'frozen_document_count':len(ids),'effective_document_count':len(vs.canonical_triples),'denied':scope.denied_requested_ids,'triples':vs.canonical_triples,'old':results[0],'new':results[1],'equal':results[0]['rows']==results[1]['rows']}
  print(json.dumps(item,ensure_ascii=False,default=str),flush=True)
