import json,time
from pathlib import Path
from app.core.database import get_conn,fetch_one
from app.services import document_retrieval_gateway as g,document_source_reading_service as r
from app.services.document_dual_layer_rag_service import _normalize_hit
from app.services import source_qa_retrieval_policy as p
from app.retrieval.pg_fts import analyze_search_text
from app.retrieval import pg_qdrant_stack
b=json.loads(Path('tasks/platform-capability/label-section-heading-split.before.answers.json').read_text())
ids=json.loads(Path('tasks/platform-capability/label-section-heading-split.before.answers.json').read_text())[0]['scope_doc_ids']
plan=json.loads(Path('tasks/platform-capability/label-section-heading-split.review-replay-plan.json').read_text())
with get_conn() as c:actor=fetch_one(c,'SELECT user_id FROM chat_sessions WHERE session_id=%s',(b[0]['session_id'],))['user_id']
auth=g.AuthorizationContext(kind='admin_diagnostic',actor_user_id=actor)
analyze_search_text('普通检索');out=[]
for q in plan['positive_questions']:
 with get_conn() as c,g.source_span_read_request():
  b=g.search(c,query=q,authorization_context=auth,requested_scope=g.RequestedScope(requested_doc_ids=tuple(ids)),candidate_budget=36,semantic_enabled=False,query_embedding_status='not_attempted',query_title_context=True,allow_linearrag=False)
  cs=[_normalize_hit(u,tier='source_document') for u in b.candidates]
  # A deterministic complete top-12 scorer ranks every chapter reserve outside
  # the returned limit. This tests successful production selection, not quality
  # of a real remote cross-encoder or model-generated medical answers.
  pool=[u for u in cs if not u.get('named_document_topic_anchor')]
  assert len(pool)>=12
  ranked=[{**u,'_rerank_score':1-i/100} for i,u in enumerate(pool[:12])]
  selected,reason,basis=p.select_ranking(cs,ranked,limit=12,common_reserves=False,query=q,policy_version=p.VERSION)
  assert reason is None
  anchors=[u for u in selected if u.get('named_document_topic_anchor')]
  assert anchors and all('_rerank_score' not in u for u in anchors)
  documents=[{'source_document_id':s.doc_id} for s in b.resolved_scope.canonical_scopes]
  admitted=p.admit_objects(selected,documents,ranking_basis=basis)
  units=[];budget=r.ReadingBudget()
  for exact in b.resolved_scope.canonical_scopes:
   group=[u for u in admitted if u['doc_id']==exact.doc_id]
   if not group or budget.action_count>=3:continue
   context={'source_document_id':exact.doc_id,'document_title':b.resolved_scope.authoritative_doc_title(exact.doc_id),'parse_run_id':exact.active_parse_run_id,'retrieval_projection_id':exact.active_projection_id}
   meta={**b.trace,'authorization_scope_hash':b.resolved_scope.authorization_scope_hash,'retrieval_receipt':b.receipt}
   common=dict(question=q,retrieval_meta=meta,context=context,authorization_context=auth,accepted_retrieval_statuses={'complete','degraded'})
   verified=r.revalidate_query_candidates_before_model(c,candidates=group,**common)
   read=r.prepare_query_read(conn=c,candidates=verified,budget=budget,supported_source_types={'paragraph','heading','table_row'},include_following_context=True,complete_intro_context=True,**common)
   units.extend(read['citeable_units'])
  target=anchors[0]['doc_id'];target_units=[u for u in units if u['doc_id']==target]
  indications=[u for u in target_units if '适应症' in u['source_identity']['section_path_json']]
  text=''.join(u['text'] for u in indications)
  if q==plan['positive_questions'][0]:
   checks={'first_indication':all(w in text for w in ['硼替佐米','来那度胺','地塞米松','移植']), 'second_indication':all(w in text for w in ['泊马度胺','蛋白酶体抑制剂'])}
  elif q==plan['positive_questions'][1]:
   checks={'whole_sentence':all(w in text for w in ['至少三线','免疫调节剂','抗 CD38','成人患者。']), 'cross_page':len({u['page_no'] for u in indications})>=2}
  else:
   expected=['适应症','禁忌'] if '禁忌' in q else ['适应症','用法用量']
   checks={'both_chapters_delivered':all(any(section in u['source_identity']['section_path_json'] for u in target_units) for section in expected)}
  item={'question':q,'method':'真实PG规范片段 + 确定性精排成功top12输出，预留均在limit外 + 正式准入、来源重校验和补读；未调用真实重排序或生成模型','ranked_count':len(ranked),'candidate_count':len(cs),'reserve_count':len(anchors),'checks':checks,'consumed_bytes':budget.consumed_bytes,'actions':budget.action_count,'target_units':[{k:u.get(k) for k in ('doc_id','doc_title','parse_run_id','projection_id','chunk_id','page_no','text','evidence_text_hash','source_identity')} for u in target_units]}
  out.append(item);print('ranked_corpus',q,checks,flush=True)
Path('tasks/platform-capability/label-section-heading-split.review-ranked-corpus.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
