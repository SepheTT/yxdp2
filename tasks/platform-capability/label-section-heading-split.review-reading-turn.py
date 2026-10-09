"""Read-only lexical replay; run only via scripts/dev/run-with-local-env.sh."""
import json
from pathlib import Path
from unittest.mock import patch
from app.core.database import get_conn, fetch_one
from app.services import document_retrieval_gateway as g
from app.services import document_source_reading_service as r
from app.services import source_qa_retrieval_policy as p
from app.services.document_dual_layer_rag_service import _normalize_hit
from app.retrieval.pg_fts import analyze_search_text
from app.retrieval import pg_qdrant_stack

prefix = 'tasks/platform-capability/label-section-heading-split.'
plan = json.loads(Path(prefix+'review-replay-plan.json').read_text())
prior = json.loads(Path(prefix+'before.answers.json').read_text())
ids = prior[0]['scope_doc_ids']
with get_conn() as conn:
    actor = fetch_one(conn, 'SELECT user_id FROM chat_sessions WHERE session_id=%s',
                      (prior[0]['session_id'],))['user_id']
auth = g.AuthorizationContext(kind='admin_diagnostic', actor_user_id=actor)
analyze_search_text('普通检索')


def old_needs(unit, next_unit=None):
    text = str(unit.get('text') or '').strip()
    return bool(text and unit.get('source_type') in {'paragraph', 'heading'} and (
        unit.get('source_type') == 'heading' or r.re.fullmatch(r'【[^】]+】', text)
        or text.endswith((':', '：')) or not r.sentence_complete(text)))


out = []
for index, question in enumerate(plan['questions']):
    item = {'question': question}
    try:
        with get_conn() as conn, g.source_span_read_request():
            bundle = g.search(conn, query=question, authorization_context=auth,
                requested_scope=g.RequestedScope(requested_doc_ids=tuple(ids)),
                candidate_budget=36, semantic_enabled=False,
                query_embedding_status='not_attempted', query_title_context=True,
                allow_linearrag=False)
            pool = [_normalize_hit(c, tier='source_document') for c in bundle.candidates]
            selected, skipped, basis = p.select_ranking(pool, [], limit=12,
                reason='not_ready', query=question, common_reserves=False,
                policy_version=p.VERSION)
            docs = [{'source_document_id':s.doc_id,
                     'document_title':bundle.resolved_scope.authoritative_doc_title(s.doc_id),
                     'parse_run_id':s.active_parse_run_id,
                     'retrieval_projection_id':s.active_projection_id}
                    for s in bundle.resolved_scope.canonical_scopes]
            admitted = p.admit_objects(selected, docs, rank_documents=True, ranking_basis=basis)
            first_rank = {}
            for i, candidate in enumerate(admitted):
                first_rank.setdefault(candidate['doc_id'], i)
            docs.sort(key=lambda d:first_rank.get(d['source_document_id'],len(admitted)))
            meta = {**bundle.trace, 'retrieval_receipt':bundle.receipt,
                    'authorization_scope_hash':bundle.resolved_scope.authorization_scope_hash}
            item.update(retrieval_status=bundle.trace['retrieval_status'],
                        admitted_count=len(admitted), named_reserve_count=sum(
                            bool(c.get('named_document_topic_anchor')) for c in admitted))
            verified_by_doc = {}
            for doc in docs:
                group = [c for c in admitted if c['doc_id']==doc['source_document_id']]
                if not group:
                    continue
                verified_by_doc[doc['source_document_id']] = r.revalidate_query_candidates_before_model(
                    conn, question=question, retrieval_meta=meta, context=doc,
                    authorization_context=auth, candidates=group,
                    accepted_retrieval_statuses={'complete','degraded'})
            for name, predicate, completion in [('without',r.needs_following_content,False),
                                               ('before',old_needs,True),
                                               ('after',r.needs_following_content,True)]:
                budget = r.ReadingBudget(max_total_bytes=24000,max_actions=3)
                read_ids, trigger, reads = [], False, []
                with patch.object(r,'needs_following_content',predicate):
                    for doc in docs:
                        if budget.action_count>=budget.max_actions or not budget.remaining_bytes:
                            break
                        group = verified_by_doc.get(doc['source_document_id'])
                        if not group:
                            continue
                        read = r.prepare_query_read(conn=conn, question=question,
                            candidates=group,retrieval_meta=meta,context=doc,
                            authorization_context=auth,budget=budget,
                            supported_source_types={'paragraph','heading','table_row'},
                            accepted_retrieval_statuses={'complete','degraded'},
                            include_following_context=completion,complete_intro_context=completion)
                        trigger |= bool(read.get('following_context'))
                        read_ids.extend(u['chunk_id'] for u in read['citeable_units'])
                        reads.append({'doc_id':doc['source_document_id'],
                                      'following':read.get('following_contexts',[])})
                item[name] = {'bytes':budget.consumed_bytes,'actions':budget.action_count,
                              'triggered':trigger,'read_ids':read_ids,'reads':reads}
            for name in ('before','after'):
                item[name]['extra_bytes'] = item[name]['bytes'] - item['without']['bytes']
    except Exception as exc:
        item['error_type'] = type(exc).__name__
        item['error_code'] = getattr(exc,'code','redacted')
    out.append(item)
    print('turn_read_replay',index+1,'ok' if 'error_type' not in item else item['error_type'],flush=True)
    Path(prefix+'review-reading-turn.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
