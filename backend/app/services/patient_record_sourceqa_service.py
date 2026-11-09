"""Patient persistence/model/publication adapter for Source QA (default off)."""
import asyncio
import json
import logging
import os
import time
from app.core.database import bounded_run_connection, get_conn, fetch_all, fetch_one, execute
from app.services import patient_record_sourceqa_reading as reading
from app.services import patient_record_sourceqa_index as index
from app.services.patient_record_models import MODEL
from app.services.patient_record_scan_hint import SCAN_HINT, HANDWRITING_HINT

from app.services.patient_record_sourceqa_enhanced import Enhanced, CONFIG_SOURCE
from app.services.source_qa_failure import failure_notice
from app.services import patient_record_runtime_source as runtime_source

TASK='patient_record_source_qa_v1'


def engine_choice():
    value=os.getenv('PATIENT_RECORD_QA_ENGINE','six_step')
    if value not in {'six_step','source_qa'}:raise ValueError('PATIENT_RECORD_QA_ENGINE_INVALID')
    return value


def model_target(*,task_name,source_context,policy):
    from app.core.config import get_settings
    from app.core.forbidden_models import assert_model_allowed, assert_api_base_allowed
    from app.llm.registry_runtime import ChatCompletionTarget
    from app.services.llm_registry_service import _resolved_from_row, _capability_json, get_config_version
    from app.services.patient_record_identity import _authorize_transmission
    if task_name not in {'default_agent_turn_v1','document_rag_answerability'}:raise ValueError('PATIENT_RECORD_SOURCEQA_TASK_UNKNOWN')
    settings=get_settings()
    if settings.llm_mock_mode or not settings.llm_enabled:raise ValueError('MODEL_MOCK_REJECTED')
    with get_conn() as conn:
        rows=fetch_all(conn,'''SELECT p.*,m.model_id,m.model_name,m.model_alias,m.capabilities
            FROM llm_model_registry m JOIN llm_provider p ON p.provider_id=m.provider_id
            WHERE m.model_name=%s AND m.status='enabled' AND p.status='enabled' ''',(MODEL,))
        rows=[r for r in rows if r['model_name']==MODEL and 'chat' in _capability_json(r['capabilities'])]
        if len(rows)!=1:raise ValueError('PATIENT_RECORD_SOURCEQA_MODEL_MISSING_OR_AMBIGUOUS')
        row=rows[0]
        assert_model_allowed(row['model_name'],row.get('model_alias'),where=TASK)
        assert_api_base_allowed(row['api_base'],where=TASK)
        target=_resolved_from_row(row,task_name=task_name,capability='chat',config_version=get_config_version(conn))
    _authorize_transmission(policy,'model',target.api_base)
    return ChatCompletionTarget(settings=settings,task_name=task_name,source_context=source_context,
        model_name=target.model_name,api_base=target.api_base,api_key=target.api_key,registry_mode='true',
        resolved=target,exact_route=True,qwen36_thinking_mode='disabled',qwen36_thinking_source=CONFIG_SOURCE)


def generation_steps(route, attempts):
    return [dict(role='generation',task_name=route.get('task'),model=route.get('model'),
        model_source='病历专用精确 resolver，无回退',thinking=route.get('thinking'),
        thinking_source=route.get('thinking_source'),status=a['status'],
        elapsed_seconds=a.get('elapsed_seconds',0),started_epoch=a.get('started_epoch',0),
        terminal=a.get('terminal',{})) for a in attempts]


def publication(answer,sources):
    """Publish the parsed Source QA body intact; citations are provenance only.

    The shared loop owns name correction/annotation. Re-parse here so replay
    callers cannot bypass the shared citation-number and answer-shape contract.
    """
    from app.services.source_qa_contract import parse_answer
    parsed=parse_answer(json.dumps({'kind':answer.get('kind','answer'),'body':answer['body'],
                                   'completeness':answer['completeness']},
                                  ensure_ascii=False),sources,transport_complete=True)
    completeness=parsed['completeness']
    return {'answer_body':parsed['body'],'source_ids':parsed['source_ids'],
            'gaps':[] if completeness=='answered' else [{'reason':'模型声明已读资料不足或仅部分作答'}],
            'status':{'answered':'complete','partial':'partial','insufficient':'insufficient'}[completeness]}


def public_result(conn,context,answer,sources):
    from app.services.patient_record_qa_evidence import register,mark_returned
    result=publication(answer,sources)
    citations=[]
    for sid in result.pop('source_ids'):
        unit=sources[sid]
        source=register(conn,context,context['qa_run_id'],unit_id=unit['chunk_id'] if unit.get('physical_spans') or unit.get('locators') else unit['source_unit_id'],page_no=unit['page_no'],
            representation='sourceqa_fragment' if unit.get('physical_spans') or unit.get('locators') else unit['representation'],start=0,end=len(unit.get('evidence_text',unit['text'])),text=unit.get('evidence_text',unit['text']),
            quality='source_qa_original',citation_eligible=True,
            physical_spans=unit.get('physical_spans',[]),**({'locators':unit['locators']} if unit.get('locators') else {}),record_document_id=unit.get('record_document_id'),
            document_title=unit.get('doc_title'),
            recognition=unit.get('recognition'),scan_origin=unit.get('scan_origin',False),
            page_handwriting_signal=unit.get('page_handwriting_signal',False))
        source.update(citation=sid,notice='；'.join(x for x,enabled in (
            (SCAN_HINT,unit.get('scan_origin')),(unit.get('handwriting_notice') or HANDWRITING_HINT,unit.get('page_handwriting_signal'))) if enabled))
        citations.append(source)
    result.update(kind='patient_record_qa',engine='source_qa',qa_run_id=context['qa_run_id'],
        version_id=context['version_id'],model_name=MODEL,comparison=False,semantic_review='not_performed',
        facts=[],citations=citations,**{k:context[k] for k in ('source_kind','source_metadata') if k in context},notice='试验：资料问答；未执行独立模型语义核查。')
    if not context.get('general_run_id'):
        mark_returned(conn,context,context['qa_run_id'],result)
    return result


async def execute_run(session_id,user,run_id,accepted,*,execute_source_qa_fn=None):
    from app.services.source_qa_service import execute_source_qa
    execute_source_qa=execute_source_qa_fn or execute_source_qa
    from app.services.patient_record_qa_store import write_terminal
    from app.services.patient_record_qa_service import encoded
    context,state,policy=accepted
    frozen=reading.freeze_context(context,state['question'],state['recent'])
    from app.services.material_blocks.run_budget import ACTIVE
    material_budget = ACTIVE.get()
    if material_budget:
        frozen['deadline_seconds'] = min(frozen['deadline_seconds'], material_budget.remaining())
        if 'hash' in frozen:
            from app.services.source_qa_contract import digest
            frozen.pop('hash'); frozen['hash'] = digest(frozen)
    state['source_qa_context']=frozen
    execution={'stage':'retrieving','deadline_epoch':time.time()+frozen['deadline_seconds'],'sources':{},'calls':0}
    token=run_id
    def checkpoint(_turn,_token,*,audit_only=False,progress=None,**values):
        started = time.monotonic()
        try:
            with bounded_run_connection(get_conn) as conn:
                row=fetch_one(conn,'SELECT cancel_requested,state_json FROM patient_record_qa_runs WHERE qa_run_id=%s FOR UPDATE',(run_id,))
                if not row:raise ValueError('source_qa_cancelled_or_expired')
                saved = json.loads(row['state_json'])
                if saved['status'] != 'running':
                    if not audit_only:raise ValueError('source_qa_cancelled_or_expired')
                    saved.setdefault('source_qa_execution', {})['preparation'] = execution.get('preparation', {})
                    execute(conn,'UPDATE patient_record_qa_runs SET state_json=%s WHERE qa_run_id=%s',(encoded(saved),run_id))
                    conn.commit()
                    return execution
                if not audit_only:
                    if row['cancel_requested'] or time.time()>=execution['deadline_epoch']:raise ValueError('source_qa_cancelled_or_expired')
                    reading.live(conn,frozen)
                execution.update(values)
                if progress:state['progress']={'step':1,'calls':execution['calls'],'label':
                    ((context.get('facts_availability') or {}).get('notice','')+' '+progress['label']).strip()}
                state['source_qa_execution']=execution
                execute(conn,'UPDATE patient_record_qa_runs SET state_json=%s WHERE qa_run_id=%s',(encoded(state),run_id))
                conn.commit()
            return execution
        finally:
            runtime_source.record_metric('checkpoint', time.monotonic()-started)
    def finish(_turn,_token,answer,*,error=None):
        with runtime_source.full_validation():
            with bounded_run_connection(get_conn) as conn:
                row=fetch_one(conn,'SELECT cancel_requested,state_json FROM patient_record_qa_runs WHERE qa_run_id=%s FOR UPDATE',(run_id,))
                if not row or json.loads(row['state_json'])['status']!='running':return
                result=dict(kind='patient_record_qa',engine='source_qa',qa_run_id=run_id,version_id=context['version_id'],
                    model_name=MODEL,comparison=False,answer_body='',citations=[],facts=[],gaps=[],status='failed')
                if row['cancel_requested']:
                    result.update(status='cancelled')
                    error='source_qa_cancelled'
                elif time.time()>=execution['deadline_epoch']:
                    error='source_qa_deadline'
                elif answer:
                    reading.revalidate(conn,frozen,execution['sources'],lock=True)
                    result=public_result(conn,context,answer,execution['sources'])
                    for trace in execution.get('traces',[]):
                        if trace.get('retrieval',{}).get('ranking_degraded'):
                            result['gaps'].append({'reason':'检索排序降级，结果可能不完整'})
                        if any(read.get('complete') is False for read in trace.get('reads',[])):
                            result['gaps'].append({'reason':'读取预算不足，部分原文单元未交付模型'})
                    if result['gaps'] and result['status']=='complete':result['status']='partial'
                if result['status'] in {'failed','cancelled'}:
                    notice=failure_notice(error,execution)
                    if notice['kind']!='reading_consistency':notice['message']=index.index_notice(error) or notice['message']
                    result.update(failure=notice)
                    result['gaps']=[{'reason':notice['message']}]
                    execution['error']=error
                    logging.getLogger(__name__).info('Patient Source QA failed: %s',error)
                result.update(model_route=execution.get('model_route'),calls=execution.get('calls',0),
                              retrieval_traces=execution.get('traces',[]))
                result.update(execution.get('enhanced',{}))
                if result['status'] in {'failed','cancelled'} or not result.get('answer_body'):
                    result.update(publication_outcome='withheld', publication_issues=[], answer_segments=[])
                    execution.setdefault('enhanced', {}).update(publication_outcome='withheld', publication_issues=[], answer_segments=[])
                route=execution.get('model_route') or {}
                result['steps']=generation_steps(route,execution.get('attempts',[])) + result.get('steps',[])
                result['steps'].sort(key=lambda step:step.get('started_epoch',0))
                result['calls']=len(result['steps'])
                result['notice']='资料问答增强；语义核验仅针对本次已读资料，不代表全文穷尽或医疗适用性判断。'
                transition=(context.get('facts_availability') or {}).get('notice')
                if transition:
                    result['notice']=transition+' '+result['notice']
                    result['facts_availability']=context['facts_availability']
                result.update(upload_sequence=state['upload_sequence'],uploaded_at=state['uploaded_at'])
                if context.get('general_run_id'):result['general_run_id']=context['general_run_id']
                else:result['binding_revision']=context['revision']
                state.update(status=result['status'],result=result,source_qa_execution=execution)
                write_terminal(conn,run_id,state);conn.commit()
    def resolve(**kwargs):
        checkpoint(run_id,token)
        # Refresh consent immediately before outbound; acceptance's policy is not a grant forever.
        with get_conn() as conn:
            reading.live(conn,frozen)
            current_policy=index.processing.processing_policy(conn)
        source_context={**kwargs['source_context'], 'source_kind':'patient_record','source_id':context['version_id']}
        if context.get('general_run_id'):
            from app.services.patient_record_models import skill_run_target

            return skill_run_target(run_id=context['general_run_id'], source_context=source_context)
        return model_target(task_name=kwargs['task_name'],source_context=source_context,policy=current_policy)
    with runtime_source.qa_validation_session(frozen) as validation:
        try:
            try:
                with get_conn() as conn:
                    reading.live(conn,frozen)
            except Exception as exc:
                if not context.get('general_run_id') and isinstance(exc,ValueError) and str(exc) in {
                    'PATIENT_RECORD_INDEX_MISSING_OR_STALE','PATIENT_RECORD_INDEX_STRUCTURE_CHANGED'}:
                    try:
                        from app.services.patient_record_sourceqa_jobs import schedule_version
                        with get_conn() as schedule_conn:
                            schedule_version(schedule_conn,context['version_id'])
                            schedule_conn.commit()
                    except Exception:
                        logging.getLogger(__name__).warning('PATIENT_RECORD_INDEX_SCHEDULE_DEFERRED')
                finish(run_id,token,None,error=type(exc).__name__+':'+str(exc)[:160])
                return
            await asyncio.to_thread(reading.warm_reranker)
            execution['deadline_epoch']=time.time()+(min(frozen['deadline_seconds'],material_budget.remaining()) if material_budget else frozen['deadline_seconds'])
            enhanced=Enhanced(frozen=frozen,resolve_target=resolve,
                checkpoint=lambda **values: checkpoint(run_id,token,audit_only=bool(values),**values))
            enhanced.save()
            await execute_source_qa(frozen,turn_id=run_id,token=token,runtime_run_id=run_id,
                checkpoint_fn=checkpoint,finish_fn=finish,resolve_target=resolve,enhanced=enhanced)
        finally:
            if validation is not None:
                execution['preparation'] = validation.metrics
                try:
                    checkpoint(run_id, token, audit_only=True)
                except Exception:
                    # The primary failure/cancellation must survive audit failure.
                    logging.getLogger(__name__).warning('PATIENT_RECORD_QA_PREPARATION_AUDIT_DEFERRED')


async def execute_general_run(run_id, question, *, execute_source_qa_fn=None):
    """QA consumer without chat acceptance, history, or message writes."""
    from app.services.patient_record_run_context import new_qa_context, revalidate
    with bounded_run_connection(get_conn) as conn:
        context,version,_=new_qa_context(conn,run_id)
        state=dict(status='running',question=question,recent=[],accepted_at=time.time(),
                   upload_sequence=version['upload_sequence'],uploaded_at=version['created_at'])
        execute(conn,'UPDATE patient_record_qa_runs SET state_json=%s WHERE qa_run_id=%s',
                (json.dumps(state,ensure_ascii=False),context['qa_run_id']))
        conn.commit()
    try:
        await execute_run(None,None,context['qa_run_id'],(context,state,{}),execute_source_qa_fn=execute_source_qa_fn)
    except Exception as exc:
        # A failed adapter must leave a durable terminal QA run, never a draft.
        with bounded_run_connection(get_conn) as conn:
            from app.services.patient_record_qa_store import write_terminal
            error=type(exc).__name__+':'+str(getattr(exc,'detail',None) or exc)[:160]
            notice=failure_notice(error,state.get('source_qa_execution',{}))
            logging.getLogger(__name__).warning('Patient Source QA adapter failed: %s',error)
            state.update(status='failed',result=dict(kind='patient_record_qa',engine='source_qa',
                status='failed',qa_run_id=context['qa_run_id'],general_run_id=run_id,
                version_id=context['version_id'],answer_body='',failure=notice,facts=[],citations=[],
                notice=(context.get('facts_availability') or {}).get('notice',''),
                facts_availability=context.get('facts_availability') or {},
                gaps=[{'reason':notice['message']}]))
            write_terminal(conn,context['qa_run_id'],state)
            conn.commit()
    with bounded_run_connection(get_conn) as conn:
        revalidate(conn,context,lock=True)  # Outer tool delivery, after QA publication.
        row=fetch_one(conn,'SELECT state_json FROM patient_record_qa_runs WHERE qa_run_id=%s AND general_run_id=%s',
                      (context['qa_run_id'],run_id))
        saved=json.loads(row['state_json'])
        if saved.get('status')=='running':raise ValueError('PATIENT_RECORD_QA_NOT_TERMINAL')
        from app.services.patient_record_qa_evidence import mark_returned
        mark_returned(conn,context,context['qa_run_id'],saved['result'])
        execute(conn,'UPDATE patient_record_qa_runs SET state_json=%s WHERE qa_run_id=%s',
                (json.dumps(saved,ensure_ascii=False),context['qa_run_id']))
        conn.commit()
        return saved['result']
