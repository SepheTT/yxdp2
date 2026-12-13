"""Single-file authoring on the existing tool runtime."""

import re

from fastapi import HTTPException
from pydantic import ValidationError

from app.core.database import fetch_one, loads_json
from app.schemas.author_shape import AuthorShape
from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
from app.services import ordinary_file_material as files, workspace_material_binding as bindings
from app.services.authoring_form_service import AuthoringFormError
from app.services.authoring_workspace_core import result_units
from app.services.skill_brief import digest

KEY = 'document-file'
SLOT = 'material_file'
REVIEW_ON_PUBLISH = True
REIDENTIFY_AFTER_DESCRIPTION_EDIT = True
ACTIONS = ('confirm_document_input',)
PROMPT = '按已确认要求处理本次主资料。'
_SENTENCE_START = r'(?:^|[。！？；\n])\s*'
_PER_RUN = re.compile(_SENTENCE_START
    + r'(每次(?:运行)?(?:给(?:你)?|提供|上传|提交|从[^，,。！？；\n]{1,16}?选(?:择)?)一份[^，,。！？；\n]{1,40})')
_WHOLE = re.compile(_SENTENCE_START + r'(?:请\s*)?((?:读完|阅读|读取)整[份篇](?:材料|文件|文档|原文)?)')
_COLUMNS = re.compile(r'(?:^|[。！？；，,\n])\s*(?:列为|(?:表格)?栏目\s*[:：为是])\s*([^，,。！？；;\n]+)')


def _row_shape(text):
    matches = list(_COLUMNS.finditer(text))
    if len(matches) != 1:
        return None
    labels = [part.strip(' \t“”「」\"') for part in matches[0][1].split('、')]
    if (not 2 <= len(labels) <= 20 or len(set(labels)) != len(labels)
            or any(not re.fullmatch(r'[\w（）() /／-]{1,40}', label) for label in labels)):
        return None
    return dict(kind='row', fields=[dict(key=f'field_{i}', label=label, type='cited_text')
                                   for i, label in enumerate(labels, 1)])


def _suggestion(form, suggestion):
    data = dict(suggestion.get('material_input') or {})
    text = form.authoring_entry.original_text
    if suggestion.get('multi_step') or suggestion.get('batch_plan'):
        return None
    if (suggestion.get('material_organization') or {}).get('kind') not in (None, 'one_file'):
        return None
    if suggestion.get('processing') != 'material':
        return None
    source = data.get('source_quote') or ''
    if data.get('source') != 'selected' or _PER_RUN.fullmatch(source):
        matches = [match[1] for match in _PER_RUN.finditer(text) if text.count(match[1]) == 1]
        if matches:
            data.update(source='per_run', source_quote=source if source in matches else matches[0])
    if data.get('granularity') in (None, 'undecided'):
        matches = list(_WHOLE.finditer(text))
        if len(matches) == 1 and text.count(matches[0][1]) == 1:
            data.update(granularity='whole', granularity_quote=matches[0][1])
    quote = data.get('granularity_quote')
    if data.get('granularity') != 'whole' or not quote or text.count(quote) != 1:
        return None
    return data


def identify(form, suggestion):
    data = _suggestion(form, suggestion)
    if data:
        selected = form.model_copy(update={'name': suggestion.get('name') or form.name})
        text = form.authoring_entry.original_text
        sections = suggestion['sections']
        draft = dict(suggestion=data, sections=sections)
        state = dict(adapter_draft=draft)
        source = data.get('source_quote')
        if data.get('source') == 'per_run' and source and _PER_RUN.fullmatch(source) and text.count(source) == 1:
            draft['policy'] = 'per_run'
        if shape := _row_shape(text):
            draft['suggested_shape'] = shape
        return editable_form(selected), state


_LEGACY_SECTIONS = ('purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes')


def retires_form(form, *, assist=None):
    # Every independent single-file draft of the old form is read-only. Kept
    # editable: questionnaires, rule packages (and drafts waiting for one),
    # external operations, imported bodies, and an original whose route is
    # still open or points to several steps/a batch (the workflow entry).
    # Workflow child forms are exempted by the caller while their return is pending.
    if (form.get('mode', 'ability') != 'ability' or form.get('processing', 'material') != 'material'
            or form.get('authoring_questions') or form.get('decision') or form.get('operation')
            or form.get('body') is not None or 'decision_package_wait' in (assist or {})):
        return False
    entry = form.get('authoring_entry')
    if entry is None:
        # A pre-entry seven-section draft. A blank form has nothing to retire.
        return any((form.get(key) or '').strip() for key in _LEGACY_SECTIONS)
    suggestion = entry.get('suggestion') or {}
    return (entry.get('route') == 'material' and not suggestion.get('multi_step')
            and not suggestion.get('batch_plan')
            and (suggestion.get('material_organization') or {}).get('kind') in (None, 'one_file'))


def editable_form(form):
    if (not isinstance(form, AuthoringFormInput) or form.authoring_questions is not None
            or form.operation or form.decision or form.body is not None or not form.authoring_entry):
        raise AuthoringFormError('workspace_entry_unsupported')
    return AuthoringFormInput(processing='material', name=form.name, basis_file_ids=form.basis_file_ids,
        authoring_entry=AuthoringEntry(original_text=form.authoring_entry.original_text, route='material'))


def check_entry(*, is_admin):
    return None


def perform_action(conn, row, ws, action, payload, *, base, request_id, user_id, is_admin):
    draft = ws.get('adapter_draft') or {}
    suggestion = draft.get('suggestion') or {}
    policy = payload.get('policy')
    if (ws.get('current') or set(payload) != {'policy'} or policy not in ('fixed', 'per_run')
            or suggestion.get('granularity') != 'whole'):
        raise AuthoringFormError('workspace_material_invalid', 422)
    draft['policy'] = policy
    ws['adapter_draft'] = draft
    return None, None


def project_workspace(conn, row, ws, **actor):
    return ws.get('adapter_draft')


def _open(conn, file_id, user_id):
    try:
        return files.open_material(conn, file_id=file_id, user_id=user_id)
    except (HTTPException, OSError, ValueError) as exc:
        raise AuthoringFormError('workspace_material_unavailable', 409, detail=str(getattr(exc, 'detail', exc))) from exc


def resolve_material(conn, material, *, user_id):
    if material.get('adapter_key') != KEY or material.get('source_kind') not in (None, 'file'):
        raise AuthoringFormError('workspace_material_invalid', 422)
    opened = _open(conn, material['material_id'], user_id)
    revision = opened.manifest()['material_revision']
    if material.get('material_revision') not in ('current', revision):
        raise AuthoringFormError('workspace_material_changed', 409)
    return dict(adapter_key=KEY, material_id=opened.file_id, material_revision=revision, source_kind='file')


def prepare_form(form, shape):
    from app.schemas.author_shape import ShapeConfirmation, output_hash, shape_hash

    try:
        shape = AuthorShape.model_validate({**(shape or {}), 'show': 'all'})
    except ValidationError as exc:
        raise AuthoringFormError('workspace_shape_invalid', 422) from exc
    if (shape.conclusion or any(field.type == 'choice' for field in shape.fields)
            or any(not section.cited for section in shape.sections)):
        raise AuthoringFormError('workspace_shape_invalid', 422)
    text = form.authoring_entry.original_text
    output = '、'.join([field.label for field in shape.fields] or [section.title for section in shape.sections])
    confirmation = ShapeConfirmation(shape_hash=shape_hash(shape), output_hash=output_hash(output))
    updated = form.model_copy(update=dict(purpose=text, input='一份主资料', output=output,
        author_shape=shape, author_shape_confirmation=confirmation))
    return updated, shape.model_dump()


def _source(form, shape, policy, fixed):
    material = dict(adapter=KEY, policy=policy, shape_hash=digest(shape), author_hash=digest(form.authoring_entry.original_text))
    if fixed:
        material['fixed'] = fixed
    return dict(generations=[], workspace_material=material)


def prepare_initial(conn, ws, form, material, *, user_id, is_admin):
    draft = ws.get('adapter_draft') or {}
    if draft.get('policy') is None or (draft.get('suggestion') or {}).get('granularity') != 'whole' or not material:
        raise AuthoringFormError('workspace_material_confirmation_required', 409)
    prepared, shape = prepare_form(form, ws['shape'])
    fixed = resolve_material(conn, material, user_id=user_id) if draft['policy'] == 'fixed' else None
    return prepared, shape, _source(prepared, shape, draft['policy'], fixed)


def prepare_revision(conn, ws, previous, form, text, file_ids, feedback, *, user_id, is_admin):
    if text == form.authoring_entry.original_text and set(file_ids) == set(form.basis_file_ids):
        return None, None, None
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
        (previous['skill_id'], previous['version_id']))
    policy = bindings.declaration(version)
    if not policy:
        raise AuthoringFormError('workspace_source_changed', 409)
    amended = form.model_copy(update=dict(basis_file_ids=file_ids, authoring_entry=AuthoringEntry(original_text=text, route='material')))
    prepared, shape = prepare_form(amended, previous['shape'])
    return prepared, shape, _source(prepared, shape, policy['policy'], policy.get('fixed'))


def source_context_hash(fields):
    return digest(fields['workspace_material'])


def prepare_version(conn, source, *, user_id, is_admin):
    from app.services import authoring_form_compile_service as compile_form
    from app.services.authoring_assist_service import confirm_form_shape

    form = AuthoringFormInput.model_validate(source['form_json'])
    actor = dict(form_draft_id=str(source['form_draft_id']), expected_revision=source['revision'],
        user_id=user_id, is_admin=is_admin, _workspace=True)
    if not form.author_shape_confirmation:
        confirmed = confirm_form_shape(conn, shape=form.author_shape, **actor)
        actor['expected_revision'] = confirmed['revision']
    prepared = compile_form.prepare_form(conn, **actor)
    if not prepared.get('prepared_hash') or prepared.get('issues'):
        raise AuthoringFormError('workspace_prepare_failed', detail=prepared.get('issues'))
    return compile_form.generate_form(conn, prepared_hash=prepared['prepared_hash'],
        checks_review_hash=prepared['checks_review_hash'], **actor)


def verify_version_source(version, source, row, generation, form):
    declared = bindings.declaration(version)
    shape = form.author_shape
    return (bool(declared and shape)
        and declared == (row.get('generation_json') or {}).get('workspace_material')
        and declared['author_hash'] == digest(form.authoring_entry.original_text)
        and declared['shape_hash'] == digest(shape.model_dump())
        and version.get('logic_notes') == form.authoring_entry.original_text)


def validate_declaration(declared):
    required = {'adapter', 'policy', 'author_hash', 'shape_hash'}
    if (declared.get('policy') not in ('fixed', 'per_run')
            or set(declared) != required | ({'fixed'} if declared.get('policy') == 'fixed' else set())
            or any(not isinstance(declared[key], str) or len(declared[key]) != 64 for key in ('author_hash', 'shape_hash'))):
        raise ValueError('workspace_material_binding_invalid')
    if 'fixed' in declared:
        fixed = declared['fixed']
        if (not isinstance(fixed, dict) or fixed.get('adapter_key') != KEY or not fixed.get('material_id')
                or not isinstance(fixed.get('material_revision'), str) or len(fixed['material_revision']) != 64):
            raise ValueError('workspace_material_binding_invalid')


def compile_candidate(spec, declared):
    validate_declaration(declared)
    spec['tool_runtime_tools'] = []


def version_input_schema(schema, declared):
    fields = [dict(key=SLOT, label='本次资料', type='file', required=True)] if declared['policy'] == 'per_run' else schema['fields']
    return {**schema, 'fields': fields}


def build_preview_request(version, material):
    policy = bindings.declaration(version)
    return dict(inputs={SLOT: material['material_id']} if policy.get('policy') == 'per_run' else {'input': PROMPT},
        input_files=[])


def preview_launch_kwargs(ws, attempt, material, *, user_id):
    key = next(key for key, value in ws['attempts'].items() if value['run_id'] == attempt['run_id'])
    return dict(workspace_material_binding=bindings.trial_binding(ws, attempt, material, actor_id=user_id,
        attempt_key=key, private=dict(material=material)))


def validate_preview_material_binding(conn, ws, attempt, binding, *, user_id, input_files, supplementary_files):
    stored = attempt['material']
    expected = preview_launch_kwargs(ws, attempt, stored, user_id=user_id)['workspace_material_binding']
    if expected != binding or input_files or supplementary_files:
        raise ValueError('workspace_material_binding_invalid')
    material = files.open_material(conn, file_id=stored['material_id'], user_id=user_id)
    manifest = material.manifest()
    if stored['material_revision'] != manifest['material_revision']:
        raise ValueError('workspace_material_changed')
    return True, {bindings.KEY: dict(binding, private=dict(manifest=manifest))}


def public_material_policy(conn, declared, *, user_id):
    fixed = declared.get('fixed')
    available = True
    if fixed:
        try:
            resolve_material(conn, fixed, user_id=user_id)
        except AuthoringFormError:
            available = False
    return dict(source='library', required=not fixed, available=available, field=SLOT if not fixed else None,
                extensions=list(files.SUFFIXES))


def freeze_formal_material(conn, declared, *, user_id, input_files, supplementary_files, inputs):
    fixed = declared.get('fixed')
    selected = inputs.get(SLOT)
    if (supplementary_files or (fixed and (input_files or selected))
            or (not fixed and (len(input_files) != 1 or selected != input_files[0]))):
        raise ValueError('workspace_material_input_invalid')
    file_id = fixed['material_id'] if fixed else input_files[0]
    material = files.open_material(conn, file_id=file_id, user_id=user_id)
    manifest = material.manifest()
    if fixed and fixed['material_revision'] != manifest['material_revision']:
        raise ValueError('workspace_material_changed')
    return dict(manifest=manifest)


def verify_bound_material(conn, declared, binding, *, user_id):
    manifest = (binding.get('private') or {}).get('manifest') or {}
    if not manifest.get('file_id'):
        raise ValueError('workspace_material_binding_invalid')
    from app.services.workspace_workflow_material import cached
    material = cached(('file', user_id, manifest['file_id']),
                      lambda: files.open_material(conn, file_id=manifest['file_id'], user_id=user_id))
    if material.manifest() != manifest:
        raise ValueError('workspace_material_changed')
    if binding['purpose'] == 'production_review' and (fixed := declared.get('fixed')):
        if (material.file_id, manifest['material_revision']) != (fixed['material_id'], fixed['material_revision']):
            raise ValueError('workspace_material_changed')
    return material


def validate_reactivation(conn, declared, *, user_id):
    if declared.get('fixed'):
        try:
            freeze_formal_material(conn, declared, user_id=user_id, input_files=[], supplementary_files=[], inputs={})
        except (HTTPException, OSError, ValueError) as exc:
            raise ValueError('workspace_rollback_material_unavailable') from exc


def project_preview(run_id, preview):
    view = preview.get('result_view') or {}
    rows = view.get('table_rows') or []
    parts = [(row['id'], '\n'.join(str(value) for value in row['values'].values()), row['sources'])
             for row in rows if row['values']]
    for section in view.get('sections') or []:
        if section.get('text') and section.get('sources'):
            parts.append((section['key'], section['text'], section['sources'], section.get('reader_parts') or []))
    return result_units(run_id, parts)


def self_edit_scopes(_version, _shape, text, _unit_id):
    from app.services.authoring_workspace_core import edit_scope
    return {'document': edit_scope('文书要求', [(0, len(text))])}


def self_edit_instructions(_conn, version, _targets):
    return {'document': ('文书要求', version['logic_notes'])}


def compare_results(before, after):
    left = {unit['unit_id']: unit for unit in before}
    right = {unit['unit_id']: unit for unit in after}
    rows = []
    for key in dict.fromkeys([*right, *left]):
        a, b = left.get(key, {}), right.get(key, {})
        rows.append(dict(before=[key] if a else [], after=[key] if b else [],
            changed=any(a.get(field) != b.get(field) for field in ('text', 'source_ids'))))
    return [dict(key='body', rows=rows)]


def assess_progress(_conn, preview, _revising):
    view = preview.get('result_view') or {}
    if (view.get('shape') or {}).get('kind') == 'row':
        return preview.get('status') == 'success' and any(row['values'] for row in view.get('table_rows') or [])
    return assess_run(preview)


def assess_run(preview):
    view = preview.get('result_view') or {}
    return (preview.get('status') == 'success' and view.get('state') == 'done'
            and (preview.get('result_completion') or {}).get('state') == 'complete')


def assess_revision_base(conn, preview):
    return bool(project_preview(preview['run_id'], preview))


def assess_review(conn, skill_id, version_id, run_id):
    from app.services.common_result_exit_service import verify_submission
    from app.services.tool_runtime.ordinary_file_submission import is_complete

    run = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    if (not run or run['skill_id'] != skill_id or run['skill_version_id'] != version_id
            or run['status'] != 'success' or run['run_purpose'] != 'studio_eval'):
        return False
    try:
        _, _, binding, material = bindings.read_binding(conn, run, user_id=run['user_id'])
        report = loads_json(run['output_object_json'], {})
        result = dict(output=run['output'], output_object=report, trace=loads_json(run['trace_json'], {}))
        if not is_complete(report) or not verify_submission(result, run_id=run_id, version_id=version_id,
                original_input=binding['private']['manifest'], check_input=True):
            return False
        view = read_author_result(run, binding, material)
        # A field held during execution is reviewable. Evidence adopted into the
        # sealed result must still be intact when the trial is handed off.
        return view['state'] == 'done' and all(
            view['refs'].get(cite['source_ref'], {}).get('quote') == cite['quote']
            for unit in report['units'] for cite in unit['citations'])
    except (HTTPException, TypeError, KeyError, ValueError, OSError):
        return False


def create_runtime(conn, version, run, declared, binding, material):
    from app.services.tool_runtime.ordinary_file_authoring import FileRuntime

    return FileRuntime(material, binding['private']['manifest'], version=version, run_id=run['run_id'],
        check_access=lambda: verify_bound_material(conn, declared, binding, user_id=run['user_id']))


def verify_source(material, source, *, run_id):
    from app.services.knowledge_source_projection_service import valid_sent_window

    if source.get('origin_run_id') != run_id:
        raise ValueError('ordinary_file_saved_source_unavailable')
    manifest = material.manifest()
    if source.get('locator_kind') == 'file_unit':
        locator = source['file_locator']
        if (any(locator[k] != manifest[k] for k in ('file_id', 'file_sha256', 'material_revision', 'parser_revision'))
                or not 1 <= locator['ordinal'] <= len(material.units)):
            raise ValueError('ordinary_file_saved_source_unavailable')
        unit = material.units[locator['ordinal'] - 1]
        start, end = locator['start'], locator['end']
        belongs = unit.key == locator['unit_key']
    else:
        exact = material.identity.get('exact') or {}
        if (not exact or source.get('locator_kind') != 'chunk' or not valid_sent_window(source)
                or (source['document_id'], source['parse_run_id'], source['projection_id']) != (
                    exact['doc_id'], exact['active_parse_run_id'], exact['active_projection_id'])):
            raise ValueError('ordinary_file_saved_source_unavailable')
        unit = next((unit for unit in material.units if unit.key == source['chunk_id']), None)
        start, end = source['delivery_window']
        belongs = (unit is not None and unit.locator['page_no'] == source['page_no']
                   and unit.locator['evidence_text_hash'] == source['evidence_text_hash']
                   and source['sent_window'][1] <= len(unit.text))
    if not belongs or not 0 <= start < end <= len(unit.text) or unit.text[start:end] != source['excerpt']:
        raise ValueError('ordinary_file_saved_source_unavailable')
    return material


def accept_runtime_result(result, *, version, run_id, original_input):
    from app.services.common_result_exit_service import terminal_status, verify_submission
    from app.services.tool_runtime.ordinary_file_submission import SCHEMA

    if terminal_status(result) != 'success' and not result.get('output_object'):
        return result
    report = result.get('output_object') or {}
    if (not isinstance(original_input, dict) or report.get('schema_version') != SCHEMA
            or not verify_submission(result, run_id=run_id, version_id=version['skill_version_id'],
                original_input=original_input, check_input=True)):
        raise ValueError('ordinary_file_host_submission_required')
    return result


def project_author_result(version, result):
    from app.services.author_result_service import SCHEMA, version_shape
    from app.services.tool_runtime.ordinary_file_submission import citation_notes, is_complete, report_gaps

    report = result.get('output_object') or {}
    if not report:
        return None
    shape = version_shape(version)
    grounding = (result.get('knowledge_grounding') or {}).get('sources') or []
    refs = {source['source_ref']: dict(source, quote=source['excerpt']) for source in grounding}
    for source in refs.values():
        if locator := source.pop('file_locator', None):
            source['ordinal'] = locator['ordinal']
        for key in ('delivery_window', 'sent_window', 'receipt_seal', 'receipt_seal_version'):
            source.pop(key, None)
    units = report.get('units') or []
    labels = {field.key: field.label for field in shape.fields}
    rows, reader_parts, section_refs, texts = [], {}, {}, {}
    for unit in units:
        key = unit['key']
        sources = list(dict.fromkeys(cite['source_ref'] for cite in unit['citations'] if cite['source_ref'] in refs))
        if shape.kind == 'row':
            rows.append(dict(id=unit['unit_id'], values=unit.get('cells') or {}, sources=sources,
                state='done' if unit['state'] == 'verified' else 'manual_required', pairable=unit['pairable']))
            if notes := _row_citation_notes(unit, labels):
                rows[-1]['citation_notes'] = notes
            if unit.get('evidence_status') == 'not_found':
                delivered, expected = (report['coverage'][field] for field in ('delivered', 'expected'))
                rows[-1]['coverage_note'] = f'在本次已查范围内未找到。已读完全部可核原文（{delivered}/{expected}）。'
            elif report['coverage'].get('gaps') and unit.get('reasons') == ['coverage_incomplete']:
                rows[-1]['coverage_note'] = '原文有未能核对的内容，这一行的未见结论待人工核对。'
        else:
            parts = reader_parts.setdefault(key, [])
            sentences = unit.get('sentences') or []
            for span in sentences:
                ids = [cite['source_ref'] for cite in span['citations'] if cite['source_ref'] in refs]
                if span.get('text'):
                    parts.append(dict(text=span['text'], source_ids=ids))
                for note in citation_notes(span):
                    parts.append(dict(text=f'（{note}）', source_ids=[]))
            if sentences:
                parts.append(dict(text='\n\n', source_ids=[]))
            if unit['state'] != 'verified':
                parts.append(dict(text='待人工核对。\n\n', source_ids=[]))
            section_refs.setdefault(key, []).extend(sources)
    if shape.kind == 'sections':
        texts = {key: ''.join(part['text'] for part in parts).strip() for key, parts in reader_parts.items()}
    return dict(schema=SCHEMA, shape=shape.model_dump(), state='done' if is_complete(report) else 'not_checked',
        organized=True, refs=refs, values={}, sections=texts, reader_parts=reader_parts, sources=section_refs,
        reasons=report_gaps(report), table_rows=rows if shape.kind == 'row' else None)


def read_material_result(run, binding, material):
    from copy import deepcopy
    from app.services.knowledge_source_projection_service import verify_persisted_source_receipt_seal
    from app.services.tool_runtime.ordinary_file_submission import full_coverage, is_complete, row_from_cell_claims

    report = loads_json(run.get('output_object_json'), None)
    if not report:
        return dict(output=None, output_object=None, knowledge_grounding=None)
    trace = loads_json(run.get('trace_json'), {}) or {}
    result = dict(output=run.get('output'), output_object=report, trace=trace, status=run['status'])
    version = {'skill_version_id': run['skill_version_id'], 'output_schema': {'author_shape': report.get('shape')}}
    accept_runtime_result(result, version=version, run_id=run['run_id'],
        original_input=binding['private']['manifest'])
    accepted = []
    for source in (trace.get('knowledge_grounding') or {}).get('sources') or []:
        try:
            if verify_persisted_source_receipt_seal(source):
                verify_source(material, source, run_id=run['run_id'])
                accepted.append(source)
        except (ValueError, TypeError, KeyError, OSError):
            continue
    by_ref = {source['source_ref']: source['excerpt'] for source in accepted}
    report = deepcopy(report)
    fully_read = full_coverage(report['coverage'])

    def verified(assertion):
        if assertion.get('evidence_status') == 'not_found':
            return fully_read and not assertion['citations']
        return bool(assertion['citations']) and all(by_ref.get(cite['source_ref']) == cite['quote']
                                                      for cite in assertion['citations'])

    for unit in report['units']:
        if 'sentences' in unit:
            for sentence in unit['sentences']:
                if sentence.get('text') and not verified(sentence):
                    sentence.update(state='manual_required', citations=[])
                    sentence.pop('text')
            unit['citations'] = [cite for sentence in unit['sentences'] for cite in sentence['citations']]
            if any(sentence['state'] != 'verified' for sentence in unit['sentences']):
                unit['state'] = 'manual_required'
        elif 'cell_claims' in unit:
            for claim in unit['cell_claims'].values():
                if claim.get('text') and not verified(claim):
                    claim.update(state='manual_required', citations=[], reasons=['source_unavailable'])
                    claim.pop('text')
                    claim.pop('evidence_status', None)
            unit.update(row_from_cell_claims(unit['cell_claims']))
        elif unit.get('cells') and not verified(unit):
            unit.update(state='manual_required', citations=[], reasons=['source_unavailable'])
            unit.pop('cells')
            unit.pop('evidence_status', None)
    report.setdefault('completion', {})['status'] = 'complete' if is_complete(report) else 'incomplete'
    # The verified report is host data. Readers without the arranged view
    # (e.g. chat/IM status) get its verified content as plain text, never the JSON.
    return dict(output=_reader_text(report), output_object=report,
                knowledge_grounding=dict(status='used' if accepted else 'not_used', scope='skill_kb', sources=accepted))


def _row_citation_notes(unit, labels):
    from app.services.tool_runtime.ordinary_file_submission import citation_notes

    if 'cell_claims' in unit:
        return [f'{labels.get(key, key)}：{note}' for key, claim in unit['cell_claims'].items()
                for note in citation_notes(claim)]
    return citation_notes(unit)


def _reader_text(report):
    from app.services.tool_runtime.ordinary_file_submission import citation_notes, report_gaps

    shape = report.get('shape') or {}
    labels = {field['key']: field['label'] for field in shape.get('fields') or []}
    titles = {section['key']: section['title'] for section in shape.get('sections') or []}
    lines = []
    for unit in report.get('units') or []:
        if 'cell_claims' in unit:
            for key, claim in unit['cell_claims'].items():
                lines.append(f"{labels.get(key, key)}：{claim.get('text') or '（此处待人工核对）'}")
        elif unit.get('cells'):
            lines.extend(f'{labels.get(key, key)}：{value}' for key, value in unit['cells'].items())
        elif unit.get('sentences'):
            text = ''.join((sentence.get('text') or '') + ''.join(f'（{note}）' for note in citation_notes(sentence))
                           for sentence in unit['sentences'])
            if text:
                lines.append(f'{titles.get(unit["key"], unit["key"])}：{text}')
        if 'cell_claims' not in unit and unit.get('state') != 'verified':
            lines.append('（此处待人工核对）')
        if 'cell_claims' in unit or 'cells' in unit:
            lines.extend(_row_citation_notes(unit, labels))
        lines.append('')
    return '\n'.join([*lines, *report_gaps(report)]).strip()


def read_author_result(run, binding, material):
    result = read_material_result(run, binding, material)
    return author_result_from_readback(result)


def author_result_from_readback(result):
    report = result['output_object']
    return project_author_result({'output_schema': {'author_shape': report['shape']}}, result) if report else None
