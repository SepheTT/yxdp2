"""Bounded second-layer reading adapter for the shared Source QA loop."""
import logging
import os
import time
from app.core.database import get_conn
from app.services import patient_record_sourceqa_index as index
from app.services.document_retrieval_gateway import AuthorizationContext, RequestedScope
from app.services.source_qa_contract import freeze, digest, DEADLINE_SECONDS


def warm_reranker():
    """Source QA ranks only with a preloaded reranker (require_preloaded_reranker).
    KB Source QA runs in the review worker, which warms it at startup; patient-record
    QA runs in the API process, which never does, so load it once before the deadline starts."""
    from app.retrieval.reranker import assert_reranker_ready, get_reranker_status
    try:
        if get_reranker_status(load_model=False).get('enabled'):
            assert_reranker_ready(load_model=True)
    except Exception:
        logging.getLogger(__name__).exception('patient-record reranker warmup failed; ranking will degrade')


def auth_for(frozen):
    c=frozen['patient_record_context']
    return AuthorizationContext(kind='patient_record',actor_user_id=c['user_id'],session_id=c.get('session_id'),
                                persisted_run_id=c.get('general_run_id'),patient_record_context=c)


def live(conn,frozen,*,lock=False):
    c=frozen['patient_record_context']
    current,version,run=index.authorize(conn,auth_for(frozen),RequestedScope(requested_doc_ids=(c['document_id'],)),lock=lock)
    from app.services.patient_record_runtime_source import scoped_session
    session = scoped_session()
    if session is not None:
        session.check(conn, frozen, current, version)
    row = index.require_index(conn,current)
    if session is not None:
        session.check_index(row)
    return current,version,run


def freeze_context(context, question, history):
    doc={'source_document_id':context['document_id'],'source_document_title':'本版病历',
         'parse_run_id':context['parse_run_id'],'retrieval_projection_id':index.projection(context)}
    result=freeze(question=question,actor=context['user_id'],session_id=context.get('session_id') or context['general_run_id'],
        context={'documents':[doc],'controlled_retrieval_policy':{'strategy':'existing_kb','semantic_external_authorized':True}},
        history=[{'role':h['role'],'content':h['content'][:2000]} for h in history],
        scope={'patient_record_doc_ids':[context['document_id']]})
    # Shared freeze now defaults to KB ranking v3. Keep the patient HEAD's
    # fallback selection until that policy is separately qualified for records.
    from app.services.source_qa_retrieval_policy import PREVIOUS_VERSION
    result['retrieval_policy'] = PREVIOUS_VERSION
    result.pop('caption_navigation_policy', None)  # KB v3-only reader policy.
    # KB-only: whole small documents and the carried-forward model view are not
    # qualified for records, whose reviewers read per-unit document context.
    from app.services.source_qa_model_view import VERSION_V1
    result['model_view_policy'] = VERSION_V1
    result.pop('whole_document_policy', None)
    result.pop('whole_document_scope_policy', None)
    result.pop('whole_document_max_bytes', None)
    result.pop('whole_document_max_input_bytes', None)
    override=os.getenv('PATIENT_RECORD_SOURCEQA_DEADLINE_SECONDS')
    if override is not None:
        if not override.isdecimal() or not 60<=int(override)<=DEADLINE_SECONDS:
            raise ValueError('PATIENT_RECORD_SOURCEQA_DEADLINE_SECONDS_INVALID')
        result['deadline_seconds']=int(override)
    result['patient_record_context']=context
    result.pop('hash');result['hash']=digest(result)
    return result


def revalidate(conn,frozen,sources,*,lock=False):
    from app.services.patient_record_runtime_source import full_validation
    with full_validation():
        c,v,r=live(conn,frozen,lock=lock)
        for original,current in zip(sources.values(),index.hydrate(conn,c,v,r,list(sources.values()))):
            if any(original.get(k)!=current.get(k) for k in ('text','evidence_text','system_annotations','page_no','source_unit_id','source_identity','representation',
                'physical_spans','locators','doc_title','record_document_id','evidence_recognition','recognition','scan_origin','page_handwriting_signal','handwriting_notice','usage_restrictions')):
                raise ValueError('PATIENT_RECORD_CITATION_CHANGED')


def read(conn,frozen,anchors,budget,check,*,pages=(),previously_read=()):
    c,v,r=live(conn,frozen)
    # Only same second-layer document supplies parent siblings. No fact generation.
    directory=c.get('directory',{}).get('items',[])
    page_cache={};unread_pages=[]
    budget.begin()
    def page(no):
        if no not in page_cache:
            check();page_cache[no]=index.page_units(conn,c,v,r,no)
            if not page_cache[no]:unread_pages.append({'page_no':no,'reason':'no_readable_physical_text'})
        return page_cache[no]
    verified=index.hydrate(conn,c,v,r,anchors)
    preferred=list(verified)
    snapshot=c.get('source_kind')=='mda_medcase'
    if snapshot and pages: raise ValueError('SNAPSHOT_PAGE_INVALID')
    for no in pages:preferred.extend(page(no))
    expansions=[]
    for seed in preferred:
        parent_id=seed.get('record_document_id')
        parent=next((n for n in directory if n['document_id']==parent_id),None)
        first=parent['start_page'] if parent else seed['page_no']
        last=parent['end_page'] if parent else seed['page_no']
        siblings=[u for no in ([None] if snapshot else range(first,last+1)) for u in page(no)
                  if u.get('record_document_id')==parent_id]
        pos=next(i for i,u in enumerate(siblings) if u['chunk_id']==seed['chunk_id'])
        expansions.extend(u for _,u in sorted(enumerate(siblings),key=lambda pair:(abs(pair[0]-pos),pair[0])))
    ordered=preferred+expansions
    seen={u['chunk_id'] for u in previously_read};delivered=[];omitted=[]
    for unit in ordered:
        check()
        if unit['chunk_id'] in seen:continue
        seen.add(unit['chunk_id'])
        amount=len(unit['text'].encode())+len('\n'.join(unit.get('table_headers',[])).encode())
        if amount>budget.remaining_bytes:
            omitted.append(unit['chunk_id']);continue
        budget.consume(amount,per_call_remaining=budget.remaining_bytes)
        delivered.append(unit)
    return delivered,{'kind':'patient_record_units','complete':not omitted and not unread_pages,'omitted_chunk_ids':omitted,'unread_pages':unread_pages,
        'delivered_chunk_ids':[u['chunk_id'] for u in delivered],
        'fallback_pages':sorted({u['page_no'] for u in delivered if u.get('structure_fallback')}),
        'scope':'已读同文书物理片段；文本表无验证列筛选；不证明全文穷尽'}


def retrieve(frozen,query,budget,deadline,check,previously_read=(),progress=None,*,supplement=False):
    from app.services.agent_controlled_excerpt_tool_service import _controlled_retrieval_kwargs, _explicit_source_pages
    from app.services.document_dual_layer_rag_service import retrieve_dual_layer_candidates
    from app.services.source_qa_retrieval_policy import admit_objects
    progress=progress or (lambda **kw:None)
    check()
    fact_units, fact_trace = [], None
    with get_conn() as conn:
        c,v,r=live(conn,frozen)
        fact_audit = None
        from app.services.patient_record_sourceqa_facts import prepare, lookup_entry_ids
        # User-pasted IDs are not a model lookup request.
        entry_ids = lookup_entry_ids(query) if supplement or previously_read else set()
        if not previously_read or entry_ids:
            units, fact_audit = prepare(conn, frozen, v, r, budget, check,
                **({'entry_ids':entry_ids} if entry_ids else {}))
            conn.commit()
            if units or fact_audit.get('selection_policy'):
                fact_units = units
                fact_trace = {'kind': 'patient_record_facts', 'complete': not any(
                        isinstance(g, dict) and g.get('code') == 'fact_read_budget' for g in fact_audit['gaps']),
                        'gaps': fact_audit['gaps'], 'delivered_chunk_ids': [u['chunk_id'] for u in units],
                        'scope': '问题对应已整理事实及其实际交付原文；不证明全文穷尽'}
                if (entry_ids or fact_audit.get('selection_policy') and fact_audit['requested_dimensions'] == ['medications']
                        or all(fact_audit['delivered_dimensions'].get(kind) for kind in fact_audit['requested_dimensions'])):
                    return units, {'record_facts_audit': fact_audit, 'retrieval': {'status': 'published_facts_first'},
                                   'reads': [fact_trace], 'budget': vars(budget).copy()}
        index.authorize_retrieval_transmission(conn)
    pages=[] if c.get('source_kind')=='mda_medcase' else _explicit_source_pages(frozen['question'])
    meta={'retrieval_status':'complete','status':'exact_location_no_embedding'}
    candidates=[]
    if not pages:
        kwargs,_=_controlled_retrieval_kwargs(query,frozen['context'],deadline_monotonic=deadline)
        # Patient units include whole physical tables (KB chunks are short), so the KB 8 s
        # retrieval budget cannot cover reranking them on CPU; trial-only override.
        limit=os.getenv('PATIENT_RECORD_SOURCEQA_RETRIEVAL_DEADLINE_SECONDS')
        if limit:kwargs['deadline_monotonic']=min(deadline,time.monotonic()+float(limit))
        with get_conn() as conn:
            candidates,meta=retrieve_dual_layer_candidates(conn,query=query,scope=frozen['scope'],
                authorization_context=auth_for(frozen),rank_only_fusion=True,prioritize_query_terms=True,
                preserve_query_reserves=True,ranking_policy=frozen['retrieval_policy'],
                ranking_execution=frozen.get('ranking_execution'),scoring_execution=frozen.get('scoring_execution'),**kwargs)
        if meta.get('retrieval_status') not in {'complete','degraded'}:raise ValueError('PATIENT_RECORD_RETRIEVAL_UNAVAILABLE')
        candidates=admit_objects(candidates,frozen['context']['documents'],rank_documents=True,
            ranking_basis=meta.get('ranking_basis'),selection_audit=meta.get('selection_audit'))
    progress(stage='reading',label='读取本版病历',detail=f'{len(candidates)} 个候选；仅原文读取后可引用')
    if time.monotonic()>=deadline:raise ValueError('source_qa_deadline')
    with get_conn() as conn:
        units,trace=read(conn,frozen,candidates,budget,check,pages=pages,previously_read=[*previously_read, *fact_units])
    if fact_audit and fact_audit['gaps']:
        trace['fact_gaps'] = fact_audit['gaps']
    return [*fact_units, *units],{'retrieval':meta,'reads':([fact_trace] if fact_trace else [])+[trace],'budget':vars(budget).copy(),
                  **({'record_facts_audit': fact_audit} if fact_audit else {})}
