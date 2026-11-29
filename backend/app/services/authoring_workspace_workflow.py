"""Author-confirmed fixed workflows on the existing V2 runtime."""
from copy import deepcopy
from uuid import uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from app.core.database import fetch_one, loads_json
from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.services import document_section_organize as sections, workspace_material_binding as bindings
from app.services import skill_reference_scope_service as references
from app.services import workspace_workflow_material as materials
from app.services.authoring_form_service import AuthoringFormError
from app.services.authoring_workspace_core import IdentificationQuestion, result_units

KEY = 'fixed-workflow'
WORKSPACE_CONTRACT_VARIANTS = ('encounter_batch', 'document_parts')
REVIEW_ON_PUBLISH = True
REIDENTIFY_AFTER_DESCRIPTION_EDIT = True
ACTIONS = ('confirm_workflow_requirements', 'confirm_workflow_material')
READ_ACTIONS = ('inspect_workflow_material', 'available_workflow_record_steps')


def check_entry(*, is_admin):
    pass


def retry_marked_feedback(feedback):
    return bool(feedback.get('marks') and not feedback.get('changes') and not feedback.get('reference_delta'))


def retires_form(form, *, assist=None):
    return (form.get('mode') == 'ability' and form.get('processing') == 'document'
            and not (form.get('authoring_questions') or form.get('decision') or form.get('operation'))
            and form.get('body') is None)


def editable_form(form):
    if (not isinstance(form, AuthoringFormInput) or not form.authoring_entry
            or form.authoring_questions or form.operation or form.decision or form.body is not None):
        raise AuthoringFormError('workspace_entry_unsupported')
    return AuthoringFormInput(name=form.name, basis_file_ids=form.basis_file_ids, assets=form.assets,
        authoring_entry=AuthoringEntry(original_text=form.authoring_entry.original_text))


def identify(form, suggestion):
    organization = suggestion.get('material_organization') or {}
    plan = suggestion.get('batch_plan') or {}
    if organization.get('kind') == materials.SECTIONS and not plan and not suggestion.get('multi_step'):
        text = form.authoring_entry.original_text
        if not organization.get('quote') or text.count(organization['quote']) != 1:
            return None
        try:
            columns = sections.columns_from_text(text)
        except ValueError:
            columns = []
        draft = dict(kind=materials.SECTIONS, suggested_columns=columns)
    elif plan.get('object_kind') == 'encounter':
        if plan.get('unsupported_reason'):
            return IdentificationQuestion('workflow-unsupported', plan['unsupported_reason'])
        text = form.authoring_entry.original_text
        focus, summary = plan.get('child_query'), plan.get('summary_requirement')
        if any(not quote or text.count(quote) != 1 for quote in (focus, summary)):
            return IdentificationQuestion('record-batch-requirements', '每份病历要做什么？全部处理后希望看到什么汇总？')
        draft = dict(kind=materials.RECORDS, focus=focus, summary=summary)
    else:
        return None
    return editable_form(form.model_copy(update={'name': suggestion.get('name') or form.name})), dict(adapter_draft=draft)


def _open(conn, kind, payload, user_id):
    try:
        if kind == materials.SECTIONS and set(payload) in ({'file_id'}, {'file_id', 'item_keys'}):
            kwargs = {'item_keys': payload['item_keys']} if 'item_keys' in payload else {}
            return materials.section_selection(conn, payload['file_id'], user_id=user_id, **kwargs)
        if kind == materials.RECORDS and set(payload) == {'encounters'}:
            return materials.record_selection(conn, payload['encounters'], user_id=user_id)
    except (HTTPException, ValueError, OSError, TypeError, KeyError) as exc:
        raise AuthoringFormError('workspace_material_unavailable', 409) from exc
    raise AuthoringFormError('workspace_material_invalid', 422)


def _selection_view(selection):
    objects = selection['objects']
    if selection['kind'] == materials.SECTIONS:
        entries = [dict(item_key=obj['item_key'], pages=obj['pages'], section_path=obj['section_path'], gaps=obj['gaps'])
                   for obj in objects]
        gaps = [dict(page_no=gap['page_no'], notice=gap['notice']) for gap in selection.get('page_gaps', [])]
    else:
        entries = [dict(position=index) for index, _ in enumerate(objects, 1)]
        gaps = []
    return dict(objects=entries, page_gaps=gaps, selection_digest=references.digest(selection),
                original_object_count=selection.get('original_object_count', len(objects)))


def _record_step(conn, skill_id, version_id, user_id):
    from app.services.encounter_skill_run_launch import eligible_child
    from app.services.encounter_batch_workflow import fixed_batch_definition
    try:
        step = eligible_child(conn, skill_id=skill_id, version_id=version_id, user_id=user_id)
        graph = fixed_batch_definition(step)
    except (ValueError, HTTPException) as exc:
        raise AuthoringFormError('workspace_workflow_step_unavailable', 409) from exc
    mapping = graph['nodes'][1]['config']['body']['nodes'][0]['config']['input_mapping']
    return step, graph, any(ref['scope'] == 'node' for ref in mapping.values())


def perform_action(conn, row, ws, action, payload, *, base, request_id, user_id, is_admin):
    draft = ws.get('adapter_draft') or {}
    kind = draft.get('kind')
    if action == 'available_workflow_record_steps':
        if kind != materials.RECORDS or payload:
            raise AuthoringFormError('workspace_action_unavailable', 409)
        from app.services.workflow_service import list_available_skills_for_workflow

        options = []
        for item in list_available_skills_for_workflow(conn, scope='user', user_id=user_id):
            if item['runtime_mode'] != 'deep_agent':
                continue
            try:
                step, _, accepts_focus = _record_step(conn, item['skill_id'], item['latest_published_version_id'], user_id)
            except AuthoringFormError:
                continue
            options.append(dict(skill_id=step['skill_id'], version_id=step['skill_version_id'],
                                label=item['skill_name'], accepts_focus=accepts_focus))
        return None, options
    if action == 'confirm_workflow_requirements':
        if ws.get('current'):
            raise AuthoringFormError('workspace_use_feedback', 409)
        if kind == materials.SECTIONS and set(payload) == {'columns'}:
            try:
                columns = sections.declared_columns({'authoring_meta_json': {'document_batch_intent': payload}})
            except ValueError as exc:
                raise AuthoringFormError('workspace_shape_invalid', 422) from exc
            draft['requirements'] = dict(columns=columns)
        elif kind == materials.RECORDS and set(payload) in (
                {'skill_id', 'version_id', 'summary_kind'}, {'skill_id', 'version_id', 'summary_kind', 'use_saved_scope'}):
            if payload['summary_kind'] != 'coverage':
                raise AuthoringFormError('workspace_workflow_summary_unsupported', 422)
            step, _, accepts_focus = _record_step(conn, payload['skill_id'], payload['version_id'], user_id)
            if not accepts_focus and payload.get('use_saved_scope') is not True:
                raise AuthoringFormError('workspace_workflow_step_needs_focus_input', 422)
            draft['requirements'] = dict(skill_id=step['skill_id'], version_id=step['skill_version_id'],
                                         focus=draft['focus'] if accepts_focus else '', summary=draft['summary'])
        else:
            raise AuthoringFormError('workspace_shape_invalid', 422)
        return None, None
    selection_args = {key: value for key, value in payload.items()
                      if key not in ('slot', 'selection_digest', 'confirm_attachment_roles')}
    selection = _open(conn, kind, selection_args, user_id)
    view = _selection_view(selection)
    if action == 'inspect_workflow_material':
        return None, view
    slot = payload.get('slot')
    if (action != 'confirm_workflow_material' or slot not in ('primary', 'secondary')
            or view['selection_digest'] != payload.get('selection_digest')):
        raise AuthoringFormError('workspace_material_changed', 409)
    if kind == materials.SECTIONS and slot == 'primary' and not ws.get('current'):
        from app.schemas.authoring_form import parse_form

        attachments = _attachments(parse_form(row['form_json']))
        if attachments:
            if payload.get('confirm_attachment_roles') is not True:
                raise AuthoringFormError('workspace_workflow_attachment_roles_required', 409)
            # One main PDF is delivered. The remaining originals stay in the draft.
            draft['attachment_roles'] = references.digest([attachments, view['selection_digest']])
    saved = ws.setdefault('adapter_materials', {})
    selection_id = next((key for key, value in saved.items() if selection == value), request_id)
    ref = dict(adapter_key=KEY, material_id=selection_id, material_revision=view['selection_digest'])
    saved[selection_id] = selection
    ws['materials'][slot] = ref
    return None, ref


def project_workspace(conn, row, ws, *, user_id, is_admin):
    view = deepcopy(ws.get('adapter_draft') or {})
    view['materials'] = {}
    if view.get('kind') == materials.SECTIONS and 'requirements' in view:
        view['confirmed_columns'] = view['requirements']['columns']
    for slot, ref in ws['materials'].items():
        try:
            selection = _selection(conn, ws, ref, user_id)
        except AuthoringFormError:
            continue
        view['materials'][slot] = _selection_view(selection)
    return view


def _selection(conn, ws, ref, user_id):
    saved = (ws.get('adapter_materials') or {}).get(ref.get('material_id'))
    if ref.get('adapter_key') != KEY or not saved or references.digest(saved) != ref.get('material_revision'):
        raise AuthoringFormError('workspace_material_changed', 409)
    try:
        return materials.launch_selection(conn, saved, user_id=user_id)
    except (HTTPException, ValueError, OSError, TypeError, KeyError) as exc:
        raise AuthoringFormError('workspace_material_changed', 409) from exc


def resolve_workspace_material(conn, ws, material, *, user_id):
    _selection(conn, ws, material, user_id)
    return dict(adapter_key=KEY, material_id=material['material_id'], material_revision=material['material_revision'])


def _source(form, kind, requirements):
    return dict(generations=[], workspace_material=dict(adapter=KEY, kind=kind,
        requirements=requirements, author_hash=references.digest(form.authoring_entry.original_text)))


def _attachments(form):
    return [[asset.file_id, asset.role] for asset in form.assets] + [
        [file_id, 'reference'] for file_id in form.basis_file_ids]


def restore_draft_attachments(form, previous):
    return form.model_copy(update={'assets': previous.assets, 'basis_file_ids': previous.basis_file_ids})


def prepare_initial(conn, ws, form, material, *, user_id, is_admin):
    draft = ws.get('adapter_draft') or {}
    requirements = draft.get('requirements')
    if not material or not requirements:
        raise AuthoringFormError('workspace_material_confirmation_required', 409)
    _selection(conn, ws, material, user_id)
    if attachments := _attachments(form):
        if draft['kind'] != materials.SECTIONS:
            raise AuthoringFormError('workspace_workflow_references_unsupported', 422)
        if draft.get('attachment_roles') != references.digest([attachments, material['material_revision']]):
            raise AuthoringFormError('workspace_workflow_attachment_roles_required', 409)
        form = form.model_copy(update={'assets': [], 'basis_file_ids': []})
    source = _source(form, draft['kind'], requirements)
    return form, requirements, source


def prepare_revision(conn, ws, previous, form, text, file_ids, feedback, *, user_id, is_admin):
    if file_ids:
        raise AuthoringFormError('workspace_workflow_references_unsupported', 422)
    original = form.authoring_entry.original_text
    retry_marked = text == original and retry_marked_feedback(feedback)
    if text == original and not retry_marked:
        return None, None, None
    prior = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (previous['version_id'],))
    declared = bindings.declaration(prior)
    kind, requirements = declared['kind'], deepcopy(declared['requirements'])
    amended = form.model_copy(update={'authoring_entry': AuthoringEntry(original_text=text)})
    if kind == materials.SECTIONS and not retry_marked:
        try:
            columns_match = all(
                sections.columns_from_text(candidate, require_complete=True) == requirements['columns']
                for candidate in (original, text)
            )
        except ValueError:
            columns_match = False
        if not columns_match:
            raise AuthoringFormError('workspace_workflow_columns_need_confirmation', 409)
    if kind == materials.RECORDS and not retry_marked:
        from app.services.authoring_workspace_core import apply_edits, confirmed_edits
        if not requirements['focus']:
            raise AuthoringFormError('workspace_workflow_revision_needs_confirmation', 409)
        offset = original.index(requirements['focus'])
        start = len(original[:offset].encode('utf-16-le')) // 2
        end = start + len(requirements['focus'].encode('utf-16-le')) // 2
        edits = confirmed_edits(original, feedback['changes'])
        if any(left < start or right > end for left, right, _, _ in edits):
            raise AuthoringFormError('workspace_workflow_revision_needs_confirmation', 409)
        requirements['focus'] = apply_edits(requirements['focus'], [
            (left - start, right - start, after, mark) for left, right, after, mark in edits])
    source = _source(amended, kind, requirements)
    if retry_marked:
        units = {mark['unit_id'] for mark in feedback['marks']}
        if None in units:
            source['retry_all_objects'] = True
        else:
            source['retry_marked_units'] = sorted(units)
    return amended, requirements, source


def source_context_hash(fields):
    return references.digest(fields['workspace_material'])


def _section_step(conn, *, parent_id, root_id, source_id, text, columns, user_id, is_admin):
    from app.services import general_authoring_service as authoring
    from app.services.skill_brief import document_section_candidate

    text = ('按作者确认的栏目和要求整理。未覆盖的页及缺失原文一律写待核对。\n'
            + '固定栏目：' + '、'.join(columns) + '。\n' + text)
    draft = document_section_candidate(text, resources=[])
    # The host supplies the selected main scope. Search could otherwise read
    # adjacent documents through a separate retrieval operation.
    draft['skill_spec']['tool_runtime_tools'] = ['read_skill_kb_section']
    draft.update(draft_id=source_id + '_organize', request_id=source_id,
                 form_source=dict(processing='document', declared_columns=columns))
    skill_id = authoring._create_skill_record(conn, draft=draft, user_id=user_id, skill_kind='package')
    result = authoring._revise_deep_agent_skill(conn, draft=draft, base={'skill_id': skill_id}, user_id=user_id,
        is_admin=is_admin, _workspace_source={'workflow_step_source': dict(parent_skill_id=parent_id, root_id=root_id)})
    return sections.definition(skill_id, result['version_id'])


def prepare_version(conn, source, *, user_id, is_admin):
    from app.services import general_authoring_service as authoring, general_workflow_v2_service as v2, skill_service

    raw = source['form_json']
    source_id = str(source['form_draft_id'])
    root_id = source['assist_json']['workspace_source']['root_id']
    generation = deepcopy(source['generation_json'])
    declared = generation['workspace_material']
    validate_declaration(declared)
    if generation['generations']:
        old = generation['generations'][0]['apply_result']
        return old
    prior = (generation.get('workspace_base') or {}).get('version')
    text = raw['authoring_entry']['original_text']
    parent_id = prior['skill_id'] if prior else authoring._create_skill_record(conn,
        draft=dict(draft_id=source_id, display_name=raw['name'] or '批量处理'),
        user_id=user_id, skill_kind='workflow')
    requirements = declared['requirements']
    if (generation.get('retry_marked_units') or generation.get('retry_all_objects')) and prior:
        previous = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (prior['version_id'],))
        if bindings.declaration(previous) != declared or previous['logic_notes'] != text:
            raise AuthoringFormError('workspace_source_changed', 409)
        from app.services import managed_workflow
        graph, _ = managed_workflow.validate_frozen(conn, previous, user_id=user_id, lock=True)
    elif declared['kind'] == materials.RECORDS:
        _, graph, _ = _record_step(conn, requirements['skill_id'], requirements['version_id'], user_id)
    else:
        graph = _section_step(conn, parent_id=parent_id, root_id=root_id, source_id=source_id,
            text=text, columns=requirements['columns'], user_id=user_id, is_admin=is_admin)
    resolver = v2.DbDependencyResolver(conn, user_id=user_id, is_admin=False, skill_id=parent_id, workspace_root_id=root_id)
    status, issues, frozen = v2.validate_general_workflow_v2_definition(conn, workflow_definition=graph,
        user_id=user_id, freeze_dependencies=True, dependency_resolver=resolver)
    if status != 'pass':
        raise AuthoringFormError('workspace_workflow_invalid', 422, detail={'issues': issues})
    identity = dict(form_draft_id=source_id, source_revision=source['revision'], source_hash=references.digest(raw))
    basis = references.build_candidate(conn, skill_id=parent_id, file_ids=[], source=identity,
        user_id=user_id, is_admin=False, base=generation.get('reference_baseline'))
    version_id = skill_service.create_skill_version(conn, parent_id, dict(version_label='工作区试跑',
        clinical_intent=raw['name'], logic_notes=text, runtime_mode='workflow', runtime_adapter='workflow',
        workflow_definition=frozen, **v2.project_workflow_v2_io_schema(frozen)), caller_is_admin=is_admin,
        caller_user_id=user_id, _workspace_source=dict(
            form_source=dict(**identity, workspace_root_id=root_id, workspace_material=declared),
            general_authoring_draft_id=source_id, general_authoring_session_id=source_id, reference_basis=basis))
    result = dict(skill_id=parent_id, version_id=version_id)
    generation['generations'].append(dict(**identity, source_form=raw, session_id=source_id,
        apply_result=result, base=prior))
    conn.execute("UPDATE authoring_form_drafts SET generation_json=%s,state='applied' WHERE form_draft_id=%s",
                 (Jsonb(generation), source_id))
    return result


def verify_version_source(version, source, row, generation, form):
    material = bindings.declaration(version)
    return (material == row['generation_json'].get('workspace_material')
            and material['author_hash'] == references.digest(form.authoring_entry.original_text)
            and version['logic_notes'] == form.authoring_entry.original_text)


def validate_declaration(declared):
    if (declared.get('adapter') != KEY or declared.get('kind') not in WORKSPACE_CONTRACT_VARIANTS
            or not isinstance(declared.get('requirements'), dict) or not declared.get('author_hash')):
        raise ValueError('workspace_material_binding_invalid')


def build_preview_request(version, material):
    declared = bindings.declaration(version)
    return dict(inputs={}, input_files=[]) if declared['kind'] == materials.SECTIONS else dict(
        inputs={'encounters': [obj['resource'] for obj in material['objects']],
                'focus': declared['requirements']['focus']}, input_files=[])


def resolve_preview_material(conn, ws, material, *, user_id):
    return _selection(conn, ws, material, user_id)


def preview_launch_kwargs(ws, attempt, material, *, user_id):
    key = next(key for key, value in ws['attempts'].items() if value['run_id'] == attempt['run_id'])
    context = dict(selection=material)
    return dict(workspace_material_binding=bindings.trial_binding(ws, attempt, attempt['material'],
        actor_id=user_id, attempt_key=key, private=context))


def validate_preview_material_binding(conn, ws, attempt, binding, *, user_id, input_files, supplementary_files):
    if input_files or supplementary_files:
        raise ValueError('workspace_material_binding_invalid')
    selection = _selection(conn, ws, attempt['material'], user_id)
    if binding['private']['selection'] != selection:
        raise ValueError('workspace_material_changed')
    if attempt.get('execution_scope') == 'partial':
        from app.services.workspace_workflow_result import reusable_objects
        from app.services.general_workflow_v2_service import workflow_v2_hashes

        plan = attempt['revision_plan']
        previous = bindings.saved_row(conn, plan['base_run_id'])
        version = fetch_one(conn, 'SELECT compiled_dsl_json FROM skill_versions WHERE skill_version_id=%s',
                            (attempt['version_id'],))
        hashes = workflow_v2_hashes(loads_json(version['compiled_dsl_json'], {}))
        old_binding = loads_json(previous['options_json'], {}).get(bindings.KEY) if previous else None
        if (not old_binding or old_binding['workflow_hashes'] != hashes
                or old_binding['root_id'] != binding['root_id'] or old_binding['skill_id'] != binding['skill_id']
                or attempt['base']['run_id'] != plan['base_run_id']):
            raise ValueError('workspace_revision_scope_unavailable')
        available = reusable_objects(conn, plan['base_run_id'], selection, user_id=user_id)
        if not plan['reuse'] or any(available.get(key) != receipt for key, receipt in plan['reuse'].items()):
            raise ValueError('workspace_revision_scope_unavailable')
        if fetch_one(conn, '''SELECT 1 FROM general_runs WHERE parent_run_id=%s
                    AND status IN ('queued','running','cancel_requested') LIMIT 1''', (plan['base_run_id'],)):
            raise ValueError('workspace_revision_scope_unavailable')
    return True, {bindings.KEY: binding}


def public_material_policy(conn, declared, *, user_id):
    if declared['kind'] == materials.SECTIONS:
        return dict(source='library', required=True, available=True, field='material_file', extensions=['.pdf'])
    return None


def freeze_formal_material(conn, declared, *, user_id, input_files, supplementary_files, inputs):
    if supplementary_files:
        raise ValueError('workspace_material_input_invalid')
    if declared['kind'] == materials.RECORDS and not input_files:
        selection = materials.record_selection(conn, inputs.get('encounters'), user_id=user_id)
    elif declared['kind'] == materials.SECTIONS and len(input_files) == 1:
        selection = materials.section_selection(conn, input_files[0], user_id=user_id)
    else:
        raise ValueError('workspace_material_input_invalid')
    return dict(selection=selection)


def verify_bound_material(conn, declared, binding, *, user_id):
    selection = binding['private']['selection']
    if selection['kind'] != declared['kind']:
        raise ValueError('workspace_material_binding_invalid')
    return materials.read_selection(conn, selection, user_id=user_id)


def workflow_inputs(declared, binding, material):
    if declared['kind'] == materials.SECTIONS:
        return {}
    if any(item is None for item in material['objects']):
        raise ValueError('workspace_material_changed')
    return dict(encounters=[obj['resource'] for obj in material['objects']],
                focus=declared['requirements']['focus'])


freeze_child_material = materials.freeze_child_material
verify_child_material = materials.verify_child_material


def supports_partial_reuse(declared, definition, *, prepared_iteration):
    if declared['kind'] == materials.SECTIONS:
        return sections.qualified_definition(definition)
    return bool(declared['kind'] == materials.RECORDS and prepared_iteration
                and prepared_iteration.get('kind') == 'encounter_batch_v1')


def plan_revision(conn, ws, previous, *, source_fields, user_id, is_admin):
    if source_fields is None:
        return dict(execution_scope='full', objects=[], steps=[], changed=False)
    selection = _selection(conn, ws, previous['material'], user_id)
    if selection['kind'] == materials.SECTIONS:
        steps = ['整理', '合并']
        unit = '段'
    else:
        steps = ['检查', '汇总']
        unit = '份'
    objects = [dict(key=obj['item_key'], position=index) for index, obj in enumerate(selection['objects'], 1)]
    if marked := source_fields.get('retry_marked_units'):
        from app.services.workspace_workflow_result import reusable_objects, unit_id

        selected = {item['key'] for item in objects if unit_id(selection['kind'], item['key']) in marked}
        if len(selected) != len(set(marked)):
            raise AuthoringFormError('workspace_result_changed', 409)
        available = reusable_objects(conn, previous['run_id'], selection, user_id=user_id)
        reuse = {key: value for key, value in available.items() if key not in selected}
        return dict(execution_scope='partial' if reuse else 'full', changed=True, unit=unit, steps=steps,
                    marked=True, base_run_id=previous['run_id'], reuse=reuse,
                    objects=[item for item in objects if item['key'] not in reuse])
    return dict(execution_scope='full', changed=True, unit=unit, steps=steps, objects=objects)


def project_revision_plan(plan):
    if not plan['changed']:
        return dict(message='要求没有变化，这次无需重跑。')
    count = len(plan['objects'])
    step, aggregate = plan['steps']
    if plan.get('marked'):
        reused = len(plan['reuse'])
        return dict(message=f'按原要求重新{step} {count} {plan["unit"]}资料，沿用 {reused} {plan["unit"]}已核对的结果，再{aggregate}。',
                    object_positions=[item['position'] for item in plan['objects']], steps=plan['steps'])
    return dict(message=f'{step}要求在这 {count} {plan["unit"]}资料上共用。本次重新{step}全部 {count} {plan["unit"]}，再{aggregate}。',
                object_positions=[item['position'] for item in plan['objects']], steps=plan['steps'])


def project_preview(run_id, preview):
    from app.services.workspace_workflow_result import preview_units
    return result_units(run_id, preview_units(preview))


def feedback_scope(preview, units):
    from app.services.workspace_workflow_result import has_unavailable_objects

    visible = {unit['unit_id'] for unit in units}
    if not has_unavailable_objects(preview):
        visible.add(None)
    return visible


def diagnostic_summary(preview):
    # Diagnosis already receives each marked unit. The saved parent trace may
    # contain evidence from an object outside the requested marks.
    return {}


def compare_results(before, after):
    from app.services.authoring_workspace_document import compare_results
    return compare_results(before, after)


def assess_revision_base(conn, preview):
    return bool(project_preview(preview['run_id'], preview))


def assess_progress(preview):
    return bool(project_preview(preview['run_id'], preview))


def assess_run(preview):
    packet = preview.get('workspace_result') or {}
    return preview['status'] == 'success' and packet.get('complete') is True


def assess_review(conn, skill_id, version_id, run_id):
    from app.api.v1.skill_test import _project_saved_version_preview
    run = fetch_one(conn, 'SELECT user_id,skill_id,skill_version_id FROM general_runs WHERE run_id=%s', (run_id,))
    if not run or (run['skill_id'], run['skill_version_id']) != (skill_id, version_id):
        return False
    try:
        return assess_run(_project_saved_version_preview(conn, run_id, user_id=run['user_id'], is_admin=False))
    except HTTPException:
        return False


def reader_presenter(preview):
    from app.services.workspace_workflow_result import from_preview
    return from_preview(preview)


def read_bound_result(conn, run, binding, material, *, user_id):
    from app.services.workspace_workflow_result import read_result
    return read_result(conn, run, binding, material, user_id=user_id)


def author_result_from_readback(result):
    return None


def accept_runtime_result(result, *, version, run_id, original_input):
    from app.services.common_result_exit_service import seal_submission, terminal_status

    if terminal_status(result) != 'success':
        return result
    declared = bindings.declaration(version)
    output = result.get('output_object') or {}
    if declared['kind'] == materials.SECTIONS:
        valid = output.get('kind') == sections.PROFILE
    else:
        valid = result.get('batch_check_active') is True and isinstance(output.get('reports'), list)
    if not valid:
        raise ValueError('workspace_workflow_result_invalid')
    return seal_submission(result, version=version, run_id=run_id, original_input=original_input)


def project_author_result(version, result):
    # Every reader gets the ledger and reconciles current source grants.
    return None
