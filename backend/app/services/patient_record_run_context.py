"""Host-owned encounter bindings. No launch surface or model-supplied identity."""
import json
import uuid
from fastapi import HTTPException
from app.core.database import execute, fetch_one, utc_now_iso
from app.schemas.auth import CurrentUser
from app.services import patient_record_access as access, patient_record_chat as chat
from app.services import patient_record_processing as processing, patient_record_versions as versions
from app.services import patient_record_structure_storage as structures, patient_record_facts_storage as facts


FACTS_NOT_READY = 'PATIENT_RECORD_FACTS_NOT_READY'
FACTS_NOT_READY_MESSAGE = '病历分类信息还在整理，完成后再运行'
FACTS_PAUSED = facts.PAUSED
FACTS_PAUSED_MESSAGE = '分类信息已暂停整理，此技能需要分类信息，请改用只读原文的版本'
SOURCE_UNSUPPORTED = 'PATIENT_RECORD_SOURCE_UNSUPPORTED'
# Selected records do not meet the skill's input need: reject before any run starts.
FACTS_SCOPE_MISMATCH = 'PATIENT_RECORD_FACTS_SCOPE_MISMATCH'
RECORD_INPUT_BLOCKS = (FACTS_NOT_READY, FACTS_PAUSED, FACTS_SCOPE_MISMATCH, SOURCE_UNSUPPORTED)
NAMED_RECORD_LIMIT = 20


SNAPSHOT_KEYS = ('user_id', 'general_run_id', 'encounter_id', 'version_id', 'document_id',
                 'file_id', 'file_sha256', 'parse_run_id', 'version_revision', 'page_manifest',
                 'structure_id', 'generation_id', 'directory', 'terminology_ref', 'facts_availability',
                 'source_kind', 'source_manifest', 'source_metadata', 'manifest_ref', 'expected_detail_count', 'object_collection',
                 'source_rows_identity')


def load_user(conn, user_id):
    row=fetch_one(conn,'SELECT user_id,role,display_name,access_profile,is_active FROM users WHERE user_id=%s',(user_id,))
    if not row or row['is_active'] is not True:
        raise HTTPException(403,'PATIENT_RECORD_ACTOR_INACTIVE')
    return CurrentUser(user_id=row['user_id'],role=row['role'],display_name=row.get('display_name') or '',
                       access_profile=row.get('access_profile') or 'standard',auth_method='patient_record_run')


def host_user(conn, run_id):
    row=fetch_one(conn,'SELECT user_id FROM general_runs WHERE run_id=%s',(run_id,))
    if not row:raise HTTPException(404,'PATIENT_RECORD_RUN_NOT_FOUND')
    return load_user(conn,row['user_id'])


def authorized_version(conn, encounter_id, version_id, user, *, lock=False):
    version,run,_ = _authorized_version(conn, encounter_id, version_id, user, lock=lock)
    return version,run


def _authorized_version(conn, encounter_id, version_id, user, *, lock=False, source_projection=False):
    encounter=access.encounter(conn,encounter_id,user)
    # Binding, material reads and report gates only read the version. Keep it
    # frozen until the caller ends its transaction, without excluding peers.
    version=access.version(conn,version_id,user,lock=lock,shared_lock=True)
    if versions.resolve(conn,encounter['encounter_id']) != versions.resolve(conn,version['encounter_id']):
        raise HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')
    if version['status'] != 'active':raise HTTPException(409,'PATIENT_RECORD_VERSION_VOIDED')
    try:run=processing.bound_run(conn,version)
    except ValueError as exc:raise HTTPException(409,str(exc)) from exc
    from app.services.patient_record_runtime_source import require_readable
    readable_projection = require_readable(conn,version,run,source_projection=source_projection)
    return version,run,readable_projection


def facts_required(conn, run_id):
    """Only an explicit, validated original-only plan may omit published facts.

    Use the host's frozen declaration, never live skill edits or model arguments.
    Bound-document readers eagerly enumerate medications even for other plans.
    """
    row=fetch_one(conn,'SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(run_id,))
    try:
        snapshot=json.loads((row or {}).get('skill_version_snapshot_json') or '{}')
        material=snapshot.get('_material_plan_snapshot') or {}
        frozen_config=dict(record_reading_contract=material.get('record_reading_contract'),
            packet_execution=material.get('packet_execution'), material_plan=material.get('plan'))
        from app.schemas.authoring_writing import WRITING_FIELDS
        for key in WRITING_FIELDS:
            if key in material:
                frozen_config[key] = material[key]
        return version_requires_facts(dict(runtime_mode=snapshot.get('runtime_mode'),
            execution_protocol=snapshot.get('execution_protocol'), evidence_required=material.get('evidence_required'),
            input_schema=material.get('input_schema') or {},
            output_schema=material.get('output_schema') or {},
            skill_config=frozen_config))
    except (ValueError,TypeError,AttributeError,KeyError):
        return True


def version_requires_facts(version):
    """Same declaration as the frozen run gate; no skill names or business rules."""
    from app.services.material_blocks.skill_input import config
    from app.services.material_blocks.contracts import validate_plan
    from app.services.material_blocks.registry import plan_needs_facts
    from app.core.database import loads_json
    try:
        declared = config(version)
        from app.services.material_blocks.record_writing import declaration as writing_declaration
        if writing_declaration(version, complete=True) is not None:
            # RecordWriting reads the bound originals directly; the retained
            # template blocks are not its classification/medication runtime.
            return False
        from app.services.check_items_contract import declaration
        from app.services.per_check_packet_contract import PacketExecution
        contract = declaration(version)
        if contract and contract['object_collection'] == 'record_source_rows':
            packet = PacketExecution.model_validate(declared.get('packet_execution'))
            if packet.packet_spec_version != 2:
                return True
            return False
        if declared.get('record_reading_contract') != 'skill_loop_v1' or not declared.get('material_plan'):
            return True
        schema = version.get('input_schema') or loads_json(version.get('input_schema_json'), {})
        return plan_needs_facts(validate_plan(declared['material_plan'], schema))
    except (ValueError, TypeError, KeyError, AttributeError):
        return True


def source_rows_scope(version):
    """None unless the skill declares structured source rows; else whether the inspected bridge applies."""
    from app.services.check_items_contract import declaration
    try:
        contract = declaration(version)
    except (ValueError, TypeError, KeyError, AttributeError):
        return None
    if not contract or contract.get('object_collection') != 'record_source_rows':
        return None
    from app.services.skill_reference_scope_service import meta
    scope = dict(inspected=bool((meta(version).get('form_source') or {}).get('runtime_bridge')))
    from app.services.patient_record_pdf_source_rows import supported
    declared = contract.get('source_rows') or {}
    if supported(declared):
        scope['pdf_source_rows'] = declared
    return scope


def _which_records(conn, ids, total, kind):
    if total == 1:
        return f'所选病历是{kind}'
    if len(ids) == total:
        return f'所选的 {total} 份病历都是{kind}'
    # Same record label the batch result page shows; never the patient's name.
    from app.services.patient_record_report_presentation import record_identity
    labels = [record_identity(conn, vid)['label'] for vid in ids[:NAMED_RECORD_LIMIT]]
    more = f' 等，共 {len(ids)} 份' if len(ids) > NAMED_RECORD_LIMIT else ''
    return f'所选病历中有 {len(ids)} 份是{kind}：' + '；'.join(labels) + more


def source_block(conn, scope, records, user, *, refreshable):
    """Metadata-only check of record source against a source-row skill; no record text is read."""
    from app.services.patient_record_snapshots import authoring_bridge_sources, bridge_directory_supported
    from app.services.patient_record_prerun_refresh import can_refresh
    descriptor = authoring_bridge_sources(None, user_id=None, is_admin=False) if scope['inspected'] else None
    uploaded, early = [], []
    for record in records:
        if record.get('source_kind') == 'pdf' and scope.get('pdf_source_rows'):
            continue
        if record.get('source_kind') != 'mda_medcase':
            uploaded.append(record['version_id'])
        elif descriptor and not bridge_directory_supported(record, descriptor):
            # The importer's own launch re-reads the hospital source first and gets a current version.
            if not (refreshable and can_refresh(record, user)):
                early.append(record['version_id'])
    if not uploaded and not early:
        return None
    total, parts = len(records), []
    these = lambda ids: '这份' if len(ids) == 1 else '这几份'
    if uploaded:
        partial = len(uploaded) < total
        parts.append(_which_records(conn, uploaded, total, '上传的 PDF 病历') + '。这个技能只能读取从院内系统导入的病历，'
                     + (f'请去掉{these(uploaded)}后再运行' if partial else '请改选院内导入的病历') + '；PDF 病历请改用能读取病历原文的技能。')
    if early:
        partial = len(early) < total
        parts.append(_which_records(conn, early, total, '早期导入的版本') + '，这个技能读不了。'
                     + (f'请去掉{these(early)}，或' if partial else '请') + '由原导入账号重新读取一次院内数据，生成新版本后再运行。')
    return dict(code=SOURCE_UNSUPPORTED, message=''.join(parts))


def source_requirement(conn, skill_version, record_version_ids, *, user_id, refreshable=True):
    scope = source_rows_scope(skill_version)
    if scope is None or not record_version_ids:
        return None
    user = load_user(conn, user_id)
    records = []
    for version_id in dict.fromkeys(record_version_ids):
        try:
            records.append(access.version(conn, version_id, user))
        except HTTPException:
            continue  # Unreadable records keep their existing per-record handling.
    return source_block(conn, scope, records, user, refreshable=refreshable) if records else None


def version_prerequisite(version, *, conn=None, record_version_ids=None, user_id=None):
    from app.services.patient_record_skill_input import schema_fields
    if not any(f.get('type') == 'encounter' for f in schema_fields(version)):
        return None
    if record_version_ids and conn is not None and user_id:
        block = source_requirement(conn, version, record_version_ids, user_id=user_id)
        if block:
            return block
    if not version_requires_facts(version):
        return None
    if record_version_ids and conn is not None and user_id:
        user = load_user(conn, user_id)
        for version_id in dict.fromkeys(record_version_ids):
            selected = access.version(conn, version_id, user)
            try:
                selected, run = authorized_version(conn, selected['encounter_id'], version_id, user)
            except HTTPException as error:
                if error.status_code != 409:
                    raise
                return dict(code=FACTS_NOT_READY, message='所选病历的原文还没准备好，请等待处理完成，或选择其他病历。')
            try:
                availability = facts.current_selection(conn, selected, run, light=True)
            except ValueError as error:
                if str(error) != 'medication_generation_scope_mismatch':
                    raise
                return dict(code=FACTS_SCOPE_MISMATCH, message='这份病历的分类资料与所选版本不一致，请选择其他病历，或联系管理员。')
            if not availability['generation']:
                return dict(code=FACTS_NOT_READY if facts.facts_enabled() else FACTS_PAUSED,
                    message=availability.get('notice') or (FACTS_NOT_READY_MESSAGE if facts.facts_enabled() else FACTS_PAUSED_MESSAGE + '。也可先打开病历原文或在病历详情中提问；没有合适版本时，请联系创建者。'))
        return None  # Pausing generation never invalidates an existing usable snapshot.
    if not facts.facts_enabled():
        return dict(code=FACTS_PAUSED, message=FACTS_PAUSED_MESSAGE + '。也可选择已有分类信息的病历，或在病历详情中直接提问。')
    return None


def material_structure_id(directory, generation):
    if generation:
        return generation['structure_id']
    return directory.get('structure_id') or next((item['document_id'].split(':')[0] for item in directory['items']), None)


def bind_run(conn, run_id, encounter_id, version_id):
    """Internal only; caller owns the same transaction as general_runs creation."""
    user=host_user(conn,run_id)
    try:
        version,run=authorized_version(conn,encounter_id,version_id,user,lock=True)
    except HTTPException as exc:
        if exc.status_code==409 and exc.detail in ('PATIENT_RECORD_PARSE_NOT_FOUND','PATIENT_RECORD_NOT_READABLE'):
            raise HTTPException(409, {'code':FACTS_NOT_READY,'message':FACTS_NOT_READY_MESSAGE}) from exc
        raise
    try:
        directory=structures.directory(conn,version,run)
    except (ValueError,OSError) as exc:
        raise HTTPException(409, {'code':FACTS_NOT_READY,'message':FACTS_NOT_READY_MESSAGE}) from exc
    availability=facts.current_selection(conn,version,run,directory=directory)
    generation=availability.pop('generation')
    if not generation and facts_required(conn,run_id):
        paused=not facts.facts_enabled()
        raise HTTPException(409, {'code':FACTS_PAUSED if paused else FACTS_NOT_READY,
            'message':availability.get('notice') or (FACTS_PAUSED_MESSAGE if paused else FACTS_NOT_READY_MESSAGE)})
    structure_id = material_structure_id(directory, generation)
    if (directory.get('document_structure',{}).get('status')!='complete'
            or not structure_id
            or directory.get('structure_id',structure_id)!=structure_id
            or any(not d['document_id'].startswith(structure_id+':') for d in directory['items'])):
        raise HTTPException(409, {'code':FACTS_NOT_READY,'message':FACTS_NOT_READY_MESSAGE})
    context=dict(general_run_id=run_id,user_id=user.user_id,encounter_id=encounter_id,version_id=version_id,
        document_id=version['document_id'],file_id=version['file_id'],file_sha256=version['file_sha256'],
        parse_run_id=run['parse_run_id'],version_revision=version['revision'],page_manifest=chat.page_manifest(conn,run),
        # Optional classification reads use this same frozen generation throughout the run.
        generation_id=generation['generation_id'] if generation else None,
        structure_id=structure_id,
        directory=directory,facts_availability=availability)
    from app.services.patient_record_terminology import restore, LEGACY_REF
    vocabulary=restore(json.loads(generation.get('snapshot_json') or '{}').get('terminology_context')) if generation else None
    context['terminology_ref']=vocabulary.ref if vocabulary else dict(LEGACY_REF)
    from app.services.patient_record_runtime_source import source_context
    context.update(source_context(conn,version))
    frozen = fetch_one(conn, 'SELECT options_json,inputs_json,run_purpose FROM general_runs WHERE run_id=%s', (run_id,))
    from app.core.database import loads_json
    if ((loads_json((frozen or {}).get('options_json'), {}) or {}).get('_packet_execution') or {}).get('object_collection') == 'record_source_rows':
        context['object_collection'] = 'record_source_rows'
        skill=fetch_one(conn,'''SELECT v.* FROM skill_versions v JOIN general_runs r
            ON r.skill_version_id=v.skill_version_id WHERE r.run_id=%s''',(run_id,))
        # Launch gate after the prerun refresh: nobody is exempt here.
        scope = source_rows_scope(skill or {}) or dict(inspected=False)
        packet = (loads_json((frozen or {}).get('options_json'), {}) or {}).get('_packet_execution') or {}
        if packet.get('fact_preparation', {}).get('calculation_plan'):
            if version.get('source_kind') != 'mda_medcase':
                raise HTTPException(409, 'packet_fixed_calculation_requires_mda')
            from app.services.packet_fixed_calculation import assert_catalog_access, source_binding
            assert_catalog_access(conn, skill, user_id=user.user_id, run_purpose=frozen['run_purpose'])
            context['fixed_calculation_binding'] = source_binding(context, packet)
            from app.services.general_run_persistence import execute_run_write
            from app.services.per_check_packet_contract import digest
            execute_run_write(conn, """UPDATE general_runs SET options_json=(options_json::jsonb ||
                jsonb_build_object('_packet_run_input_hash',%s::text))::text WHERE run_id=%s""",
                (digest(loads_json(frozen['inputs_json'], {})), run_id))
        if packet.get('source_rows'):
            from app.services.patient_record_pdf_source_rows import supported
            if supported(packet['source_rows']):
                scope['pdf_source_rows'] = packet['source_rows']
            else:
                scope.pop('pdf_source_rows', None)
        block=source_block(conn,scope,[version],user,refreshable=False)
        if block:raise HTTPException(409,block)
        if version.get('source_kind') == 'pdf':
            from app.services.patient_record_pdf_source_rows import load_declared_material, enumerate_declared_source_rows
            declared = scope['pdf_source_rows']
            material = load_declared_material(conn, version, declared)
            if material['structure_id'] != context['structure_id']:
                raise HTTPException(409, 'PATIENT_RECORD_CONTENT_CHANGED_RETRY')
            context['source_rows_identity'] = enumerate_declared_source_rows(material, declared)['identity']
    execute(conn,'''INSERT INTO encounter_run_bindings(run_id,encounter_id,version_id,context_json,created_at)
        VALUES(%s,%s,%s,%s,%s)''',(run_id,encounter_id,version_id,json.dumps(context,ensure_ascii=False),utc_now_iso()))
    return context


def start_run_context(conn, run_id, qa_run_id=None, *, lock=False):
    from app.services.patient_record_bound_snapshot import active
    session = active()
    fallback = session.on_proof_reuse_failure if session is not None else None
    if fallback is not None:
        try:
            return _start_run_context(conn, run_id, qa_run_id, lock=lock, session=session)
        except (HTTPException, ValueError, OSError, TypeError, KeyError, IndexError, AttributeError):
            # File and row revisions are reuse guards. The complete check decides
            # whether the live record is still readable.
            fallback()
            session = None
    return _start_run_context(conn, run_id, qa_run_id, lock=lock, session=session)


def _start_run_context(conn, run_id, qa_run_id, *, lock, session):
    user=host_user(conn,run_id)  # Never trust RunToolContext.is_admin or cached actor grants.
    bound=(session.binding(conn, run_id) if session is not None else
        fetch_one(conn,'SELECT * FROM encounter_run_bindings WHERE run_id=%s',(run_id,)))
    if not bound:raise HTTPException(409,'PATIENT_RECORD_NOT_BOUND')
    context=bound['validated_context'] if session is not None else json.loads(bound['context_json'])
    if any(context.get(k)!=v for k,v in (('general_run_id',run_id),('user_id',user.user_id),
            ('encounter_id',bound['encounter_id']),('version_id',bound['version_id']))):
        raise HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')
    version,run,readable_projection=_authorized_version(conn,bound['encounter_id'],bound['version_id'],user,
        lock=lock,source_projection=True)
    if context.get('object_collection') == 'record_source_rows':
        structure = fetch_one(conn, """SELECT structure_id FROM patient_record_structures
            WHERE structure_id=%s AND version_id=%s AND parse_run_id=%s AND status='complete'""",
            (context['structure_id'], context['version_id'], context['parse_run_id']))
        if not structure:
            raise HTTPException(409, 'PATIENT_RECORD_CONTENT_CHANGED_RETRY')
    live=dict(document_id=version['document_id'],file_id=version['file_id'],file_sha256=version['file_sha256'],
              parse_run_id=run['parse_run_id'],version_revision=version['revision'],page_manifest=chat.page_manifest(conn,run))
    from app.services.patient_record_runtime_source import source_context
    live.update(source_context(conn,version,_readable_projection=readable_projection))
    if any(context.get(k)!=v for k,v in live.items()):
        raise HTTPException(409,'PATIENT_RECORD_CONTENT_CHANGED_RETRY')
    # Directory and generation remain frozen, including a historical superseded batch.
    if qa_run_id:
        qa = session.qa_context(conn, run_id, qa_run_id) if session is not None else None
        if qa is None:
            row=fetch_one(conn,'SELECT context_json FROM patient_record_qa_runs WHERE qa_run_id=%s AND general_run_id=%s',
                          (qa_run_id,run_id))
            if not row:raise HTTPException(404,'PATIENT_RECORD_RUN_NOT_FOUND')
            qa=json.loads(row['context_json'])
            if qa.get('qa_run_id')!=qa_run_id or any(qa.get(k)!=context.get(k) for k in SNAPSHOT_KEYS):
                raise HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')
        context=qa
    facts.validate_frozen(conn,context)
    if session is not None:
        session.check_bound(conn, context, version)
    return context,version,run


def new_qa_context(conn, run_id, *, expected_context=None):
    if expected_context is not None:
        if expected_context.get('general_run_id') != run_id:
            raise HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')
        context,version,run=revalidate(conn,expected_context,lock=True)
    else:
        context,version,run=start_run_context(conn,run_id,lock=True)
    from app.services.patient_record_bound_snapshot import active
    session = active()
    cached = session.qa_context(conn, run_id) if session is not None else None
    if cached is not None:
        return cached,version,run
    context={**context,'qa_run_id':str(uuid.uuid4())}
    execute(conn,'''INSERT INTO patient_record_qa_runs(qa_run_id,general_run_id,context_json,created_at)
        VALUES(%s,%s,%s,%s)''',(context['qa_run_id'],run_id,json.dumps(context,ensure_ascii=False),utc_now_iso()))
    if session is not None:
        context = session.remember_qa(conn, context)
    return context,version,run


def revalidate(conn, context, user=None, *, lock=False):
    if context.get('general_run_id'):
        current,version,run=start_run_context(conn,context['general_run_id'],context.get('qa_run_id'),lock=lock)
        if any(current.get(k)!=context.get(k) for k in (*SNAPSHOT_KEYS,'qa_run_id')):
            raise HTTPException(404,'PATIENT_RECORD_SCOPE_INVALID')
        return current,version,run
    # Keep chat's original ownership, revision, start and publication contract.
    user=user or load_user(conn,context['user_id'])
    return chat.start_context(conn,context['session_id'],user,context['revision'],context['qa_run_id'],lock_version=lock)


def context_view(conn, context, user=None):
    if not context.get('general_run_id'):
        return chat.binding_view(conn,context['session_id'],user)
    _,version,_=revalidate(conn,context)
    return {**{k:context[k] for k in ('source_kind','source_metadata') if k in context},'encounter_id':context['encounter_id'],
            **{k:version[k] for k in ('version_id','status','upload_sequence','created_at')}}


def receipt_context(conn, run_id, source_ref):
    """Continuation chooses a prior QA consumer only through a host-owned receipt."""
    row=fetch_one(conn,'''SELECT s.qa_run_id FROM patient_record_returned_sources s
        JOIN patient_record_qa_runs q ON q.qa_run_id=s.qa_run_id
        WHERE s.source_ref=%s AND q.general_run_id=%s''',(source_ref,run_id))
    if not row:raise HTTPException(404,'PATIENT_RECORD_SOURCE_INVALID')
    return start_run_context(conn,run_id,row['qa_run_id'])
