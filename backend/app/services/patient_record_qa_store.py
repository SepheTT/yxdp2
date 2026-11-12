"""Small durable chat adapter; every transaction is short and re-authorized.

Only the request that creates the run executes it. Retrying the client key or
reconnecting can only read it, including after a process interruption.
"""
import asyncio
import json
import os
import time
from fastapi import HTTPException
from psycopg import OperationalError
from psycopg_pool import PoolTimeout
from app.core.database import get_conn, execute, fetch_one, fetch_all
from app.services import patient_record_chat as chat
from app.services.patient_record_qa_service import QAService, encoded
from app.services.patient_record_qa_contract import ToolInput
from app.services.patient_record_models import qa_model_choice

TERMINAL={'complete','partial_minor','partial','insufficient','failed','cancelled'}
TASKS=set()


def validate_request(request):
    if (request.file_ids or request.referenced_file_ids or request.selected_document_ids or
        request.selected_collection_ids or request.requested_skill_id or request.requested_skill_version_id or
        request.pinned_inputs or request.selection_source_turn_id or request.source_qa_mode or
        request.controlled_output_mode or request.document_answer_mode!='document_only'):
        raise HTTPException(422,'PATIENT_RECORD_MIXED_INPUT_NOT_ALLOWED')
    if not request.client_message_id:raise HTTPException(422,'client_message_id_required')
    if request.patient_record_binding_revision is None:raise HTTPException(422,'patient_record_binding_revision_required')


def accept(session_id,user,request):
    from app.services.chat_service import append_message
    from app.services.patient_record_processing import processing_policy
    validate_request(request)
    identity=encoded({'revision':request.patient_record_binding_revision,'focus':request.patient_record_focus})
    with get_conn() as conn:
        chat.session_owner(conn,session_id,user,lock=True)
        chat.binding(conn,session_id,user,revision=request.patient_record_binding_revision)
        old=fetch_one(conn,'SELECT * FROM chat_messages WHERE session_id=%s AND client_message_id=%s',
                      (session_id,request.client_message_id))
        if old:
            if old['content']!=request.content or old['tool_args_json']!=identity:raise HTTPException(409,'client_message_id_conflict')
            answer=fetch_one(conn,"SELECT * FROM chat_messages WHERE session_id=%s AND tool_call_id=%s AND role='assistant'",(session_id,old['message_id']))
            if not answer:raise HTTPException(409,'PATIENT_RECORD_RESPONSE_MISSING')
            return json.loads(answer['tool_result_json'])['qa_run_id'],False,None
        _, selected = chat.binding(conn, session_id, user, active=True,
                                   revision=request.patient_record_binding_revision, lock_version=False)
        from app.services.patient_record_prerun_refresh import before_launch
        refresh_result = before_launch(selected, user)
        from app.services.patient_record_sourceqa_service import engine_choice
        engine=engine_choice()
        if engine == 'source_qa':
            from app.services.llm_registry_service import resolve_provider_for_exact_task_route
            target = resolve_provider_for_exact_task_route(conn, task_name='default_agent_turn_v1', capability='chat')
            choice = {'model_name': target.model_name, 'comparison': False, 'engine': 'source_qa'}
        else:
            choice = qa_model_choice(conn)
        context,version,_=chat.start_context(conn,session_id,user,request.patient_record_binding_revision)
        context.update(choice)
        if selected.get('source_kind') == 'mda_medcase':
            context['source_refresh'] = refresh_result
        execute(conn,'UPDATE patient_record_qa_runs SET context_json=%s WHERE qa_run_id=%s',
                (encoded(context),context['qa_run_id']))
        # Small same-version context resolves pronouns only. Never registered as evidence.
        recent=fetch_all(conn,"SELECT role,content FROM chat_messages WHERE session_id=%s ORDER BY seq DESC LIMIT 4",(session_id,))
        message=append_message(conn,session_id,'user',request.content,tool_args_json=identity,
            client_message_id=request.client_message_id,commit=False)
        result={'kind':'patient_record_qa','status':'running','qa_run_id':context['qa_run_id'],**choice,
                'version_id':context['version_id'],'binding_revision':context['revision']}
        assistant=append_message(conn,session_id,'assistant','正在查找并核对本版病历',
            tool_call_id=message['message_id'],tool_result_json=encoded(result),commit=False)
        state={'status':'running',**choice,**({'source_refresh': refresh_result} if selected.get('source_kind') == 'mda_medcase' else {}),'client_message_id':request.client_message_id,'question':request.content,'focus':request.patient_record_focus,
            'user_message_id':message['message_id'],'message_id':assistant['message_id'],
            'accepted_at':time.time(),'upload_sequence':version['upload_sequence'],'uploaded_at':version['created_at'],
            'progress':{'step':0,'label':'已接受','calls':0},'recent':list(reversed(recent))}
        execute(conn,'UPDATE patient_record_qa_runs SET state_json=%s WHERE qa_run_id=%s',(encoded(state),context['qa_run_id']))
        policy=processing_policy(conn);conn.commit()
        return context['qa_run_id'],True,(context,state,policy)


def recovery_deadline(state):
    if state.get('engine') == 'source_qa':
        from app.services.source_qa_contract import DEADLINE_SECONDS
        execution = state.get('source_qa_execution', {})
        return (execution.get('deadline_epoch') or state.get('accepted_at', 0) +
                state.get('source_qa_context', {}).get('deadline_seconds', DEADLINE_SECONDS)) + 5
    return state.get('accepted_at', 0) + 305


def load(session_id,user,run_id):
    with get_conn() as conn:
        bound,_=chat.binding(conn,session_id,user)
        row=fetch_one(conn,'SELECT state_json,cancel_requested FROM patient_record_qa_runs WHERE qa_run_id=%s AND binding_id=%s',(run_id,bound['binding_id']))
        if not row:raise HTTPException(404,'PATIENT_RECORD_RUN_NOT_FOUND')
        state=json.loads(row['state_json'])
        # Interrupted process has no permission to automatically rerun paid calls.
        if state.get('status')=='running' and time.time()>recovery_deadline(state):
            # The normal poll is MVCC read-only. Expiry must not wait behind a
            # live writer, nor overwrite a terminal state committed meanwhile.
            locked=fetch_one(conn,'SELECT state_json FROM patient_record_qa_runs WHERE qa_run_id=%s AND binding_id=%s FOR UPDATE SKIP LOCKED',(run_id,bound['binding_id']))
            if not locked:return state
            state=json.loads(locked['state_json'])
            if state.get('status')!='running':return state
            if time.time()<=recovery_deadline(state):return state
            state.update(status='partial',result={'kind':'patient_record_qa','status':'partial','qa_run_id':run_id,
                'model_name':state.get('model_name'),'comparison':state.get('comparison',False),
                'version_id':bound['version_id'],'facts':[],'gaps':[{'reason':'运行中断或超时，未重新调用模型'}]})
            if state.get('engine') == 'source_qa':
                from app.services.source_qa_failure import failure_notice
                notice = failure_notice('source_qa_worker_expired_consumption_unknown', state.get('source_qa_execution', {}))
                state.update(status='failed')
                state['result'].update(engine='source_qa', status='failed', answer_body='',
                                       citations=[], failure=notice, gaps=[{'reason':notice['message']}])
            write_terminal(conn,run_id,state)
            conn.commit()
        return state


async def stream_states(session_id,user,run_id,*,interval=.5,initial=None):
    """One outstanding poll, even during pool/lock/thread starvation.

    Heartbeats report waiting only, never a cached authorized result. A result
    still comes exclusively from a fresh authorized durable read.
    """
    pending=None;last=initial
    def heartbeat():
        return {'status':'running','message_id':(last or {}).get('message_id'),
                'progress':{'qa_run_id':run_id,'step':0,'calls':0,**(last or {}).get('progress',{}),
                            'heartbeat':True,'label':'等待运行状态'}}
    try:
        while True:
            if pending is None:
                pending=asyncio.create_task(asyncio.to_thread(load,session_id,user,run_id))
            done,_=await asyncio.wait({pending},timeout=interval)
            if not done:
                yield heartbeat()
                continue
            try:
                state=pending.result()
            except (OperationalError,PoolTimeout,TimeoutError):
                pending=None
                yield heartbeat()
                await asyncio.sleep(interval)
                continue
            pending=None;last=state
            yield state
            if state.get('status') in TERMINAL:return
            await asyncio.sleep(interval)
    finally:
        if pending:
            pending.cancel()
            await asyncio.gather(pending,return_exceptions=True)


def write_terminal(conn,run_id,state):
    result=state['result']
    if state.get('source_refresh'):
        result['source_refresh'] = state['source_refresh']
    content={'complete':'已完成本次查找与逐条核对','partial_minor':'主要查找项已完成，部分次要范围未核实','partial':'部分完成，请先查看缺口',
             'insufficient':'在本版已查范围内未找到足够信息','failed':'本次问答失败','cancelled':'已取消'}[state['status']]
    if result.get('engine')=='source_qa':
        content=result.get('failure', {}).get('message') or result.get('answer_body') or content
    # Persist only the terminal, validated body; never a draft.
    execute(conn,'UPDATE patient_record_qa_runs SET state_json=%s WHERE qa_run_id=%s',(encoded(state),run_id))
    if state.get('message_id'):
        execute(conn,'UPDATE chat_messages SET content=%s,tool_result_json=%s WHERE message_id=%s',
                (content,encoded(result),state['message_id']))


def cancel(session_id,user,run_id):
    with get_conn() as conn:
        bound,_=chat.binding(conn,session_id,user)
        row=fetch_one(conn,'SELECT state_json FROM patient_record_qa_runs WHERE qa_run_id=%s AND binding_id=%s FOR UPDATE',(run_id,bound['binding_id']))
        if not row:raise HTTPException(404,'PATIENT_RECORD_RUN_NOT_FOUND')
        state=json.loads(row['state_json'])
        if state.get('status')=='running':
            execute(conn,'UPDATE patient_record_qa_runs SET cancel_requested=true WHERE qa_run_id=%s',(run_id,))
        conn.commit()
        return {'qa_run_id':run_id,'cancel_requested':True}


async def execute_run(session_id,user,run_id,accepted):
    from app.services.patient_record_tools import execute_tool
    from app.services.patient_record_qa_model import call
    context,state,policy=accepted
    if context.get('engine') == 'source_qa':
        from app.services.patient_record_sourceqa_service import execute_run as sourceqa_run
        return await sourceqa_run(session_id,user,run_id,accepted)
    # Freeze each exact step target once; retries cannot silently switch routes.
    from app.services.patient_record_models import QA_TASKS, resolve_model
    targets = None
    recording=os.getenv('PATIENT_RECORD_QA_RECORD_CALLS')
    trace=None
    if recording:
        from app.services.patient_record_qa_replay import Recording
        trace=Recording(recording,context, state)
    def transaction_tool(name,params):
        with get_conn() as conn:
            row=fetch_one(conn,'SELECT cancel_requested FROM patient_record_qa_runs WHERE qa_run_id=%s',(run_id,))
            if row['cancel_requested']:
                from app.services.patient_record_qa_service import Cancelled
                raise Cancelled()
            result=execute_tool(conn,session_id,user,ToolInput(tool='patient_record_'+name,
                binding_revision=context['revision'],qa_run_id=run_id,**params))
            conn.commit();return result
    async def tool(name,**params):
        try:
            result=await asyncio.to_thread(transaction_tool,name,params)
        except Exception as exc:
            if trace:trace.tool(name,params,None,error=type(exc).__name__,status_code=getattr(exc,'status_code',None))
            raise
        if trace:trace.tool(name,params,result)
        return result
    async def model(task,payload,schema,**limits):
        nonlocal targets
        # Permission/lifecycle + cancel immediately before each paid call.
        if await stopped():
            from app.services.patient_record_qa_service import Cancelled
            raise Cancelled()
        try:
            if targets is None:
                try:
                    with get_conn() as conn:
                        targets = {name: resolve_model(conn, name) for name in QA_TASKS}
                        conn.commit()
                except ValueError as exc:
                    raise RuntimeError('PATIENT_RECORD_ROUTE_OR_AUTH_FAILED') from exc
            result=await call(task,payload,schema,context['version_id'],policy,
                              expected_model=context['model_name'],expected_comparison=context['comparison'],
                              resolved=targets[task],**limits)
        except asyncio.CancelledError:
            if trace:trace.model(task,payload,schema,error='TimeoutError')
            raise
        except Exception as exc:
            if trace:trace.model(task,payload,schema,error=type(exc).__name__)
            raise
        if trace:trace.model(task,payload,schema,result=result)
        return result
    def check_live():
        with get_conn() as conn:
            row=fetch_one(conn,'SELECT cancel_requested,state_json FROM patient_record_qa_runs WHERE qa_run_id=%s',(run_id,))
            if row['cancel_requested'] or json.loads(row['state_json'])['status']!='running':return True
            chat.start_context(conn,session_id,user,context['revision'],run_id)
            return False
    async def stopped():return await asyncio.to_thread(check_live)
    def save_progress(progress):
        with get_conn() as conn:
            row=fetch_one(conn,'SELECT state_json FROM patient_record_qa_runs WHERE qa_run_id=%s FOR UPDATE',(run_id,))
            if json.loads(row['state_json'])['status']!='running':return
            state.update(progress=progress,steps=engine.steps,budget={'calls':engine.calls},
                         checklist={'terms':engine.terms,'tools':engine.tool_log,'skipped':engine.skipped},verification=engine.verification)
            execute(conn,'UPDATE patient_record_qa_runs SET state_json=%s WHERE qa_run_id=%s',(encoded(state),run_id));conn.commit()
    async def progress(value):await asyncio.to_thread(save_progress,value)
    engine=QAService(context,tool,model,progress,stopped)
    result=await engine.run(state['question'],focus=state['focus'],recent=state['recent'])
    result.update(upload_sequence=state['upload_sequence'],uploaded_at=state['uploaded_at'],
                  binding_revision=context['revision'],model_name=context['model_name'],comparison=context['comparison'])
    def finish():
        with get_conn() as conn:
            row=fetch_one(conn,'SELECT cancel_requested,state_json FROM patient_record_qa_runs WHERE qa_run_id=%s FOR UPDATE',(run_id,))
            if json.loads(row['state_json'])['status']!='running':return
            try:chat.start_context(conn,session_id,user,context['revision'],run_id)
            except Exception:
                result.update(status='cancelled',facts=[]);result['gaps'].append({'reason':'绑定、权限或版本状态已改变'})
            if row['cancel_requested']:result.update(status='cancelled',facts=[])
            state.update(status=result['status'],result=result);write_terminal(conn,run_id,state);conn.commit()
    await asyncio.to_thread(finish)
    if trace:trace.finish(result)


def launch(session_id,user,run_id,accepted):
    task=asyncio.create_task(execute_run(session_id,user,run_id,accepted))
    TASKS.add(task)
    def done(t):
        TASKS.discard(t)
        # Consume exception; durable expiry reports interrupted, never reruns.
        if not t.cancelled():t.exception()
    task.add_done_callback(done)
