import json,sys,time
from pathlib import Path
from unittest.mock import patch
from app.core.database import get_conn,fetch_one
from app.services import document_retrieval_gateway as g, document_source_reading_service as r
from app.retrieval import pg_qdrant_stack
from app.retrieval.pg_fts import analyze_search_text
from app.services.document_dual_layer_rag_service import _normalize_hit
plan=json.loads(Path('tasks/platform-capability/label-section-heading-split.review-replay-plan.json').read_text())
old_ns=dict(vars(g));exec(Path('tasks/platform-capability/label-section-heading-split.review-before-locator.py').read_text(),old_ns)
old_hits=old_ns['_named_document_topic_hits']
before=json.loads(Path('tasks/platform-capability/label-section-heading-split.before.answers.json').read_text())
ids=json.loads(Path('tasks/platform-capability/label-section-heading-split.before.answers.json').read_text())[0]['scope_doc_ids']
with get_conn() as c:actor=fetch_one(c,'SELECT user_id FROM chat_sessions WHERE session_id=%s',(before[0]['session_id'],))['user_id']
auth=g.AuthorizationContext(kind='admin_diagnostic',actor_user_id=actor)
request=g.RequestedScope(requested_doc_ids=tuple(ids))
analyze_search_text('普通检索')
mode=sys.argv[1];out=[]
if mode=='before':
 def old_needs(unit,next_unit=None):
  text=str(unit.get('text') or '').strip()
  return bool(text and unit.get('source_type') in {'paragraph','heading'} and (unit.get('source_type')=='heading' or r.re.fullmatch(r'【[^】]+】',text) or text.endswith((':','：')) or not r.sentence_complete(text)))
 r.needs_following_content=old_needs
for i,q in enumerate(plan['questions']+plan['positive_questions']):
 item={'query':q,'ordinary':i<len(plan['questions'])}
 try:
  with get_conn() as c, g.source_span_read_request():
   sets={}
   for name,fn in [('without_locator',lambda *a,**kw:[]),('old',old_hits),('new',g._named_document_topic_hits)]:
    with patch.object(g,'_named_document_topic_hits',fn):
     b=g.search(c,query=q,authorization_context=auth,requested_scope=request,candidate_budget=12,
       semantic_enabled=False,query_embedding_status='not_attempted',query_title_context=True,allow_linearrag=False)
    sets[name]={'ids':[x['chunk_id'] for x in b.candidates], 'named_count':b.trace.get('named_document_topic_anchor_count',0), 'status':b.trace['retrieval_status']}
    if name=='new':new=b
   item['ranking']=sets
   b=new;meta={**b.trace,'retrieval_receipt':b.receipt,'authorization_scope_hash':b.resolved_scope.authorization_scope_hash}
   selected=[_normalize_hit(u,tier='source_document') for u in b.candidates][:5];initial=extra=trigger=0;read_ids=[]
   for exact in b.resolved_scope.canonical_scopes:
    group=[u for u in selected if u['doc_id']==exact.doc_id]
    if not group:continue
    context={'source_document_id':exact.doc_id,'document_title':b.resolved_scope.authoritative_doc_title(exact.doc_id),'parse_run_id':exact.active_parse_run_id,'retrieval_projection_id':exact.active_projection_id}
    common=dict(question=q,context=context,authorization_context=auth,retrieval_meta=meta,accepted_retrieval_statuses={'complete','degraded'})
    verified=r.revalidate_query_candidates_before_model(c,candidates=group,**common)
    for completion in (False,True):
     read=r.prepare_query_read(conn=c,candidates=verified,budget=r.ReadingBudget(),supported_source_types={'paragraph','heading','table_row'},include_following_context=True,complete_intro_context=True,**common) if completion else r.prepare_query_read(conn=c,candidates=verified,budget=r.ReadingBudget(),supported_source_types={'paragraph','heading','table_row'},**common)
     size=sum(len(u['text'].encode()) for u in read['citeable_units'])
     if not completion:initial+=size;base_size=size
     else:
      extra+=size-base_size;trigger+=bool(read.get('following_context'));read_ids.extend(u['chunk_id'] for u in read['citeable_units'])
   item['reading']={'initial_bytes':initial,'extra_bytes':extra,'triggered':bool(trigger),'read_ids':read_ids}
 except Exception as e:item['error_type']=type(e).__name__; item['error_code']=getattr(e,'code','redacted')
 out.append(item)
 print('replay',mode,i+1,'ok' if 'error_type' not in item else item['error_type'],item.get('error_code',''),flush=True)

Path('tasks/platform-capability/label-section-heading-split.review-replay-'+mode+'.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
