"""Fixed encounter/version binding and per-call authorization; independent of pi."""
import json
import re
import uuid
from fastapi import HTTPException
from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.services import patient_record_access as access, patient_record_versions as versions
from app.services import patient_record_processing as processing
from app.services import patient_record_structure_storage as structures
from app.services import patient_record_facts_storage as facts
from app.services.patient_record_qa_evidence import digest


def session_owner(conn, session_id, user, *, lock=False):
    access.require_reader(user)
    row=fetch_one(conn,'SELECT * FROM chat_sessions WHERE session_id=%s'+(' FOR UPDATE' if lock else ''),(session_id,))
    if not row or row['user_id'] != user.user_id:
        raise HTTPException(404,'PATIENT_RECORD_CHAT_NOT_FOUND')
    return row


def binding(conn, session_id, user, *, active=False, revision=None, lock_version=True):
    session=session_owner(conn,session_id,user)
    row=fetch_one(conn,'SELECT * FROM chat_patient_record_bindings WHERE session_id=%s',(session_id,))
    if not row or not row.get('is_bound',True) or session.get('session_type') != 'patient_record':
        raise HTTPException(409,'PATIENT_RECORD_NOT_BOUND')
    if revision is not None and row['revision'] != revision:
        raise HTTPException(409,'PATIENT_RECORD_BINDING_CHANGED')
    encounter=access.encounter(conn,row['encounter_id'],user)
    version=access.version(conn,row['version_id'],user,lock=active and lock_version)
    if versions.resolve(conn,version['encounter_id']) != versions.resolve(conn,encounter['encounter_id']):
        raise HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')
    if active and version['status'] != 'active':
        raise HTTPException(409,'PATIENT_RECORD_VERSION_VOIDED')
    return row, version


def patient_record_chat_title(encounter, version):
    match = re.match(r'^\d{4}-\d{2}-\d{2}', str(encounter.get('encounter_time') or ''))
    date = match.group() if match else ''
    key = str(encounter['encounter_id'])[:8]
    return f"病历 · {date + ' · ' if date else ''}{key} · 第 {version['upload_sequence']} 版"


def bind(conn, session_id, user, request):
    session=session_owner(conn,session_id,user,lock=True)
    if session.get('session_type') not in {'chat','patient_record'} or session.get('document_context_json') or session.get('default_skill_id'):
        raise HTTPException(409,'PATIENT_RECORD_MIXED_INPUT_NOT_ALLOWED')
    if fetch_one(conn,'SELECT message_id FROM chat_messages WHERE session_id=%s LIMIT 1',(session_id,)):
        raise HTTPException(409,'PATIENT_RECORD_NEW_CHAT_REQUIRED')
    current=fetch_one(conn,'SELECT * FROM chat_patient_record_bindings WHERE session_id=%s',(session_id,))
    if request.revision != (current['revision'] if current else 0):
        raise HTTPException(409,'PATIENT_RECORD_BINDING_CHANGED')
    encounter=access.encounter(conn,request.encounter_id,user)
    version=access.version(conn,request.version_id,user,lock=True)
    if versions.resolve(conn,encounter['encounter_id']) != versions.resolve(conn,version['encounter_id']):
        raise HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')
    if version['status'] != 'active':
        raise HTTPException(409,'PATIENT_RECORD_VERSION_VOIDED')
    medcase_id=getattr(request,'medcase_id',None)
    if medcase_id is not None:
        # Hospital medcase detail: the chosen case must currently read to exactly
        # this version. Without medcase_id the mainline path below is unchanged.
        from app.services.medcase_read_state import NOT_READY, read_states
        from app.services.medcase_service import require_medcase_reader
        require_medcase_reader(user)
        selected=read_states(conn,user.user_id,[medcase_id]).get(medcase_id)
        if not selected or not selected.get('version_id'):
            raise HTTPException(409,NOT_READY)
        if selected['version_id'] != version['version_id']:
            raise HTTPException(409,'病案版本已更新，请返回病历管理刷新后再试')
    # Bind a readable transcription, not necessarily a published classification.
    try: run=processing.bound_run(conn,version)
    except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    from app.services.patient_record_runtime_source import require_readable
    require_readable(conn,version,run)
    if current:
        execute(conn,'DELETE FROM patient_record_qa_runs WHERE binding_id=%s',(current['binding_id'],))
        execute(conn,'''UPDATE chat_patient_record_bindings SET encounter_id=%s,version_id=%s,bound_by=%s,medcase_id=%s,
                       revision=revision+1,is_bound=true WHERE binding_id=%s''',
                (encounter['encounter_id'],version['version_id'],user.user_id,medcase_id,current['binding_id']))
    else:
        execute(conn,'''INSERT INTO chat_patient_record_bindings(binding_id,session_id,encounter_id,version_id,bound_by,medcase_id,revision,created_at)
                       VALUES(%s,%s,%s,%s,%s,%s,1,%s)''',
                (str(uuid.uuid4()),session_id,encounter['encounter_id'],version['version_id'],user.user_id,
                 medcase_id,utc_now_iso()))
    execute(conn,"UPDATE chat_sessions SET session_type='patient_record',runtime_kind='legacy',runtime_assigned_at=NULL,title=%s WHERE session_id=%s",
            (patient_record_chat_title(encounter, version),session_id))
    return binding_view(conn,session_id,user)


def unbind(conn,session_id,user,revision):
    session_owner(conn,session_id,user,lock=True)
    row,_=binding(conn,session_id,user,revision=revision)
    if fetch_one(conn,'SELECT message_id FROM chat_messages WHERE session_id=%s LIMIT 1',(session_id,)):
        raise HTTPException(409,'PATIENT_RECORD_NEW_CHAT_REQUIRED')
    execute(conn,'DELETE FROM patient_record_qa_runs WHERE binding_id=%s',(row['binding_id'],))
    execute(conn,'UPDATE chat_patient_record_bindings SET is_bound=false,revision=revision+1 WHERE binding_id=%s',(row['binding_id'],))
    # Preserve the revision across unbind/rebind; old tabs cannot pass an ABA revision.
    return {'unbound':True,'revision':row['revision']+1}


def binding_view(conn,session_id,user):
    session_owner(conn,session_id,user)
    existing=fetch_one(conn,'SELECT revision,is_bound FROM chat_patient_record_bindings WHERE session_id=%s',(session_id,))
    if not existing or not existing['is_bound']:
        return {'unbound':True,'revision':existing['revision'] if existing else 0}
    row,version=binding(conn,session_id,user)
    eid=versions.resolve(conn,row['encounter_id'])
    encounter=access.encounter(conn,eid,user)
    all_versions=versions.versions(conn,eid,version['uploaded_by'])
    latest=all_versions[-1] if all_versions else version
    identifiers=fetch_all(conn,'''SELECT DISTINCT identifier_type,raw_value FROM encounter_identifiers
                                 WHERE encounter_id=ANY(%s) ORDER BY identifier_type,raw_value''',(versions.members(conn,eid),))
    locations={'hospital':encounter['hospital'],'source':encounter['source']}
    if not all(locations.values()):
        for confirmation in versions.confirmations(conn,eid,version['uploaded_by']):
            for value in json.loads(confirmation['confirmed_values_json']):
                if value['field'] in locations and not locations[value['field']]:
                    locations[value['field']]=value['value'].strip() or None
    from app.services.patient_record_runtime_source import source_context
    return {**source_context(conn,version),**row,'upload_sequence':version['upload_sequence'],'status':version['status'],
            'created_at':version['created_at'],'identifiers':identifiers,'encounter_time':encounter['encounter_time'],
            **locations,
            'latest_version_id':latest['version_id'],'latest_upload_sequence':latest['upload_sequence'],
            'latest_status':latest['status'],'latest_readable':bool(latest.get('layer2_readable'))}


def page_manifest(conn,run):
    if run.get("parser_backend") == "mda_snapshot_v1":
        return json.loads(run["artifact_paths_json"])["manifest"]["sha256"]
    rows=processing.page_rows(conn,run['parse_run_id'])
    return digest(json.dumps([{k:r.get(k) for k in ('page_no','status','artifact_sha256','raw_response_sha256')}
                              for r in rows],sort_keys=True))


def start_context(conn,session_id,user,revision,qa_run_id=None,*,lock_version=True):
    bound,version=binding(conn,session_id,user,active=True,revision=revision,lock_version=lock_version)
    try: run=processing.bound_run(conn,version)
    except ValueError as exc: raise HTTPException(409,str(exc)) from exc
    if qa_run_id:
        row=fetch_one(conn,'SELECT context_json FROM patient_record_qa_runs WHERE qa_run_id=%s AND binding_id=%s',
                      (qa_run_id,bound['binding_id']))
        if not row: raise HTTPException(404,'PATIENT_RECORD_RUN_NOT_FOUND')
        context=json.loads(row['context_json'])
        if context['user_id'] != user.user_id or context['revision'] != bound['revision'] or context['version_id'] != version['version_id']:
            raise HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')
        if context['parse_run_id'] != run['parse_run_id'] or context['page_manifest'] != page_manifest(conn,run) or context['version_revision'] != version['revision']:
            raise HTTPException(409,'PATIENT_RECORD_CONTENT_CHANGED_RETRY')
        from app.services.patient_record_runtime_source import source_context
        live=source_context(conn,version)
        if any(context.get(k)!=v for k,v in live.items()):
            raise HTTPException(409,'PATIENT_RECORD_CONTENT_CHANGED_RETRY')
        facts.validate_frozen(conn,context)
        return context,version,run
    try:
        directory=structures.directory(conn,version,run)
    except (ValueError,OSError):
        directory={'items':[],'total':0,'document_structure':{'status':'failed'}}
    availability=facts.current_selection(conn,version,run,directory=directory)
    generation=availability.pop('generation')
    context={**{k:bound[k] for k in ('binding_id','session_id','encounter_id','version_id','revision')},
             'qa_run_id':str(uuid.uuid4()),'user_id':user.user_id,'parse_run_id':run['parse_run_id'],
             'document_id':version['document_id'],'file_id':version['file_id'],'file_sha256':version['file_sha256'],
             'version_revision':version['revision'],'page_manifest':page_manifest(conn,run),
             'generation_id':generation['generation_id'] if generation else None,
             'structure_id':directory.get('structure_id') or next((d['document_id'].split(':')[0] for d in directory['items']),None),
             'directory':directory}
    context['facts_availability']=availability
    from app.services.patient_record_terminology import restore, LEGACY_REF
    vocabulary=restore(json.loads(generation.get('snapshot_json') or '{}').get('terminology_context')) if generation else None
    context['terminology_ref']=vocabulary.ref if vocabulary else dict(LEGACY_REF)
    from app.services.patient_record_runtime_source import source_context
    context.update(source_context(conn,version))
    execute(conn,'INSERT INTO patient_record_qa_runs(qa_run_id,binding_id,context_json,created_at) VALUES(%s,%s,%s,%s)',
            (context['qa_run_id'],bound['binding_id'],json.dumps(context,ensure_ascii=False),utc_now_iso()))
    return context,version,run


def history(conn,session_id,user):
    binding(conn,session_id,user)  # including history: current permissions, void allowed
    rows=fetch_all(conn,'''SELECT message_id,role,content,tool_result_json FROM chat_messages
                          WHERE session_id=%s ORDER BY seq''',(session_id,))
    return [{**{k:v for k,v in row.items() if k!='tool_result_json'},
             'result':json.loads(row['tool_result_json']) if row['tool_result_json'] else None} for row in rows]


def direct_message(conn,session_id,user,request):
    from app.services.patient_record_tools import execute_tool
    from app.services.chat_service import append_message
    session_owner(conn,session_id,user,lock=True)
    bound,_=binding(conn,session_id,user,active=True)
    if (request.file_ids or request.referenced_file_ids or request.selected_document_ids or
        request.selected_collection_ids or request.requested_skill_id or request.requested_skill_version_id or
        request.pinned_inputs or request.selection_source_turn_id or request.source_qa_mode or
        request.controlled_output_mode or request.document_answer_mode!='document_only'):
        raise HTTPException(422,'PATIENT_RECORD_MIXED_INPUT_NOT_ALLOWED')
    if not request.client_message_id: raise HTTPException(422,'client_message_id_required')
    args=request.patient_record_operation
    identity=json.dumps(args.model_dump() if args else None,sort_keys=True,ensure_ascii=False)
    previous=fetch_one(conn,'SELECT * FROM chat_messages WHERE session_id=%s AND client_message_id=%s',
                       (session_id,request.client_message_id))
    if previous:
        if previous['content']!=request.content or previous['tool_args_json']!=identity:
            raise HTTPException(409,'client_message_id_conflict')
        answer=fetch_one(conn,"SELECT * FROM chat_messages WHERE session_id=%s AND tool_call_id=%s AND role='assistant'",
                         (session_id,previous['message_id']))
        if not answer: raise HTTPException(409,'PATIENT_RECORD_RESPONSE_MISSING')
        return {'message_id':answer['message_id'],'content':answer['content'],'result':json.loads(answer['tool_result_json'])}
    if args:
        result=execute_tool(conn,session_id,user,args)
        content='原始记录 · '+{'patient_record_overview':'概况','patient_record_list_records':'分类',
            'patient_record_search':'搜索','patient_record_read_original':'原文'}[args.tool]
    else:
        raise HTTPException(409,'PATIENT_RECORD_QA_SERVICE_REQUIRED')
    # append_message uses the existing seq/metadata schema, but this pair and
    # its receipts commit together; a failed call cannot leave partial evidence.
    message=append_message(conn,session_id,'user',request.content,tool_args_json=identity,
                           client_message_id=request.client_message_id,commit=False)
    assistant=append_message(conn,session_id,'assistant',content,tool_call_id=message['message_id'],
                             tool_result_json=json.dumps(result,ensure_ascii=False),commit=False)
    return {'message_id':assistant['message_id'],'content':content,'result':result}


def historical_source(conn,session_id,user,source_ref):
    bound,version=binding(conn,session_id,user)  # void is still viewable
    row=fetch_one(conn,'''SELECT s.payload_json FROM patient_record_returned_sources s
        JOIN patient_record_qa_runs r ON r.qa_run_id=s.qa_run_id
        WHERE s.source_ref=%s AND r.binding_id=%s''',(source_ref,bound['binding_id']))
    if not row:raise HTTPException(404,'PATIENT_RECORD_SOURCE_INVALID')
    source=json.loads(row['payload_json'])
    if not source.get('returned') or source['returned_to']!=user.user_id or source['version_id']!=version['version_id']:
        raise HTTPException(404,'PATIENT_RECORD_SOURCE_INVALID')
    return {**source,'voided':version['status']=='voided'}
