"""PG owns saved form input; this service creates no skills or authoring sessions."""
from __future__ import annotations

from uuid import uuid4
from copy import deepcopy
import re

from psycopg.types.json import Jsonb

from app.core.database import fetch_all, fetch_one, loads_json
from app.core.knowledge_reference_policy import is_reference_document
from app.schemas.authoring_form import AuthoringForm, AuthoringFormInput, parse_form
from app.schemas.decision import Decision
from app.services.library_file_service import get_file_or_raise

FORM_SCHEMA_VERSION = 'authoring_form_v1'
COMMON_AUTHORING_SECTIONS = ('purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes')


class AuthoringFormError(ValueError):
    def __init__(self, code: str, status_code: int = 422, *, detail=None):
        super().__init__(code)
        self.code = code
        self.status_code = status_code
        self.detail = detail or code


def _project(row: dict, *, detail: bool = True) -> dict:
    # Owner-only summaries expose identification, never section prose or file paths.
    result = {k: row[k] for k in ('schema_version', 'revision', 'state')}
    result['form_draft_id'] = str(row['form_draft_id'])
    data = row.get('form_json') or {}
    result['name'] = data.get('name') or ('未命名流程' if data.get('mode') == 'workflow' else '未命名能力')
    result['mode'] = data.get('mode') or 'ability'
    result['processing'] = data.get('processing') or 'material'
    if data.get('authoring_entry') is not None:
        result['entry_pending'] = data['authoring_entry'].get('route') is None
    assist = row.get('assist_json') or {}
    if (workspace := assist.get('workspace')) is not None:
        result['workspace_entry'] = workspace['adapter_key']
    waiting = assist.get('decision_package_wait')
    result['waiting_for_rule_package'] = bool(waiting)
    result['rule_package_wait_stale'] = bool(waiting and waiting.get('stale'))
    for key in ('created_at', 'updated_at'):
        result[key] = row[key].isoformat()
    preserved = (row.get('generation_json') or {}).get('preserved_runtime')
    if preserved:
        # Only what the page needs to show the single-prose editor; the anchor stays host-owned.
        result['preserved_runtime'] = {k: deepcopy(preserved.get(k)) for k in ('runtime_mode', 'files', 'reference_editable')}
    if detail:
        form = parse_form(row['form_json'])
        result['form'] = form.model_dump()
        if isinstance(form, AuthoringFormInput):
            from app.services.patient_record_snapshots import writing_source_options
            from app.services.decision_rules_lifecycle import validation, confirmation_valid, chapters
            from app.services.decision_rules import rules_hash
            result['writing_source_options'] = writing_source_options()
            result['decision_validation'] = validation(form)
            result['decision_hash'] = rules_hash(form.decision) if form.decision else None
            result['decision_confirmed'] = confirmation_valid(form)
            result['decision_chapters'] = chapters(form)
        generation_data = row.get('generation_json') or {}
        result['workflow_return_contexts'] = generation_data.get('workflow_return_contexts', {})
        if notices := generation_data.get('creation_notices'):
            result['creation_notices'] = notices
        # The assistant's last look and the author's choices travel with the draft, so a reload keeps them.
        from app.services.authoring_assist_store import public_assist
        result['assist'] = deepcopy(public_assist(assist))
        from app.services.authoring_form_compile_service import _generation, project_generation
        generation = project_generation(_generation(row, row['revision']))
        if generation is not None:
            result['generation'] = generation
        applied = [g for g in (row.get('generation_json') or {}).get('generations', []) if g.get('apply_result')]
        if applied:
            result['last_applied_generation'] = project_generation(max(applied, key=lambda g: g['source_revision']))
    return result


def _owned(conn, form_draft_id: str, user_id: str, *, for_update: bool = False) -> dict:
    row = fetch_one(conn, '''SELECT * FROM authoring_form_drafts
        WHERE form_draft_id=%s AND owner_user_id=%s''' + (' FOR UPDATE' if for_update else ''), (form_draft_id, user_id))
    if row is None:
        raise AuthoringFormError('form_not_found', 404)
    return row


def legacy_writing_form(form):
    return form.get('processing') == 'encounter' and (form.get('creation_intent') or {}).get('kind') == 'writing'


def workflow_child_form(conn, row):
    if row is None:
        return False
    return bool(fetch_one(conn, """SELECT 1 FROM authoring_form_drafts p,
        jsonb_each(COALESCE(p.generation_json->'workflow_return_contexts','{}'::jsonb)) context
        WHERE p.owner_user_id=%s AND p.state<>'archived' AND p.form_json->>'mode'='workflow'
        AND context.value->>'state'='pending' AND context.value->>'child_form_draft_id'=%s LIMIT 1""",
        (row['owner_user_id'], str(row['form_draft_id']))))


def _retired_adapter(row, form):
    from app.services.authoring_workspace_adapters import ADAPTERS

    raw = (row or {}).get('form_json') or {}
    return next((adapter for adapter in ADAPTERS.values() if (match := getattr(adapter, 'retires_form', None))
                 and (match(raw) or match(form))), None)


def retired_entry(conn, row, form):
    return _retired_adapter(row, form) is not None and not workflow_child_form(conn, row)


def require_independent_entry(conn, row, form, *, internal=False):
    retired = _retired_adapter(row, form)
    if retired is None:
        return
    if internal and row and (source := (row.get('assist_json') or {}).get('workspace_source')):
        root = _owned(conn, source['root_id'], row['owner_user_id'])
        ws = (root.get('assist_json') or {}).get('workspace') or {}
        attempt = (ws.get('attempts') or {}).get(source['request_key']) or {}
        if (ws.get('adapter_key') == retired.KEY and retired.retires_form(form)
                and root['state'] != 'archived' and not attempt.get('cancelled')
                and attempt.get('source_draft_id') == str(row['form_draft_id'])):
            return
    if not workflow_child_form(conn, row):
        raise AuthoringFormError('legacy_authoring_read_only', 409, detail={
            'code': 'legacy_authoring_read_only', 'message': '此草稿用的是旧方式，复制原要求可新建。'})


def require_writing_entry(conn, row, form, *, internal=False):
    if not any(legacy_writing_form(raw) for raw in (form, (row or {}).get('form_json') or {})):
        return
    if internal and row:
        from app.services.authoring_workspace_adapters import ADAPTERS
        from app.services.authoring_workspace_writing import KEY
        identity = (row.get('assist_json') or {}).get('workspace_source')
        if identity:
            root = _owned(conn, identity['root_id'], row['owner_user_id'])
            state = (root.get('assist_json') or {}).get('workspace') or {}
            attempt = state.get('attempts', {}).get(identity['request_key']) or {}
            if (state.get('adapter_key') == KEY and state['adapter_key'] in ADAPTERS
                    and root['state'] != 'archived' and not attempt.get('cancelled')
                    and attempt.get('source_draft_id') == str(row['form_draft_id'])):
                return
    if workflow_child_form(conn, row):
        return
    raise AuthoringFormError('legacy_writing_read_only', 409, detail=dict(code='legacy_writing_read_only',
        message='旧写作草稿可查看。请复制原话去新建报告。'))


def validate_file_references(conn, form: AuthoringForm, *, user_id: str, is_admin: bool) -> None:
    # Same department-aware ACL/private-source exclusion as the library. Save
    # needs a completed library row, not an indexed or physically mounted file.
    basis_ids = set(form.basis_file_ids)
    ids = dict.fromkeys([a.file_id for a in form.assets] + form.basis_file_ids)
    for file_id in ids:
        try:
            row = get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
        except ValueError as exc:
            raise AuthoringFormError('form_file_not_accessible') from exc
        if row.get('lifecycle_status') != 'active':
            raise AuthoringFormError('form_file_not_accessible')
        if file_id in basis_ids and not is_reference_document(row):
            raise AuthoringFormError('form_basis_not_reference')
        # index_status/availability are intentionally not save gates. The live
        # ACL and readiness will be checked again by PR2 before generation.


def _initialize_questionnaire(form: AuthoringFormInput, *, schema_version: str,
                              original_requirement: str) -> AuthoringFormInput:
    from app.schemas.authoring_questions import QuestionnaireState

    data = form.model_dump()
    data['authoring_questions'] = QuestionnaireState(
        schema_version=schema_version,
        original_requirement=original_requirement,
        record_core_defaults=schema_version == 'authoring_questions/v3' and form.processing == 'encounter',
    ).model_dump()
    return AuthoringFormInput.model_validate(data)


def create_form(conn, *, create_request_id: str, form: AuthoringForm, user_id: str, is_admin: bool = False,
                authoring_flow=None, _creation_notices=None, _workspace=None, _workspace_source=None,
                _workflow_child=False) -> dict:
    existing = fetch_one(conn, '''SELECT * FROM authoring_form_drafts
        WHERE owner_user_id=%s AND create_request_id=%s''', (user_id, create_request_id))
    if existing:
        _check_workspace_creation(existing, _workspace, _workspace_source)
        # First write wins; retries return the current saved input even after
        # edits, or loss of access to an old file. Never overwrite on POST retry.
        return question_project(conn, existing, user_id=user_id, is_admin=is_admin) if is_question_form(existing) else _project(existing)
    if _workspace_source is None:
        require_writing_entry(conn, None, form.model_dump())
    if _workspace_source is None and _workspace is None and not _workflow_child:
        require_independent_entry(conn, None, form.model_dump())
    if authoring_flow or getattr(form, 'authoring_questions', None) is not None:
        if authoring_flow != 'questions_v1' or form.mode != 'ability' or form.authoring_questions is None:
            raise AuthoringFormError('questionnaire_flow_required')
        if any(getattr(form, k) for k in ('purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes',
                                          'body', 'decision', 'questions', 'author_shape', 'author_shape_confirmation',
                                          'operation', 'asset_operations', 'batch_report')):
            raise AuthoringFormError('questionnaire_unconfirmed_body')
        form = _initialize_questionnaire(form, schema_version=form.authoring_questions.schema_version,
                                         original_requirement=form.authoring_questions.original_requirement)
    if isinstance(form, AuthoringFormInput):
        form = form.model_copy(update={'decision_confirmation': None, 'decision_chapter_reviews': {}, 'author_shape_confirmation': None})
    validate_file_references(conn, form, user_id=user_id, is_admin=is_admin)
    draft_id = str(uuid4())
    assist = ({'workspace': dict(_workspace, root_id=draft_id)} if _workspace is not None else
              {'workspace_source': _workspace_source} if _workspace_source is not None else None)
    row = fetch_one(conn, '''INSERT INTO authoring_form_drafts
        (form_draft_id,owner_user_id,create_request_id,schema_version,form_json,generation_json,assist_json)
        VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (owner_user_id,create_request_id)
        DO NOTHING RETURNING *''',
        (draft_id, user_id, create_request_id, FORM_SCHEMA_VERSION, Jsonb(form.model_dump()),
         Jsonb({'generations': [], 'creation_notices': _creation_notices}) if _creation_notices else None,
         Jsonb(assist) if assist is not None else None))
    if row is None:
        row = fetch_one(conn, '''SELECT * FROM authoring_form_drafts
            WHERE owner_user_id=%s AND create_request_id=%s''', (user_id, create_request_id))
    _check_workspace_creation(row, _workspace, _workspace_source)
    return question_project(conn, row, user_id=user_id, is_admin=is_admin) if is_question_form(row) else _project(row)


def _check_workspace_creation(row, workspace, source):
    assist = row.get('assist_json') or {}
    existing = assist.get('workspace')
    if ((existing is None) != (workspace is None)
            or (existing or {}).get('create_adapter_key', (existing or {}).get('adapter_key')) != (workspace or {}).get('adapter_key')
            or (existing or {}).get('create_digest') != (workspace or {}).get('create_digest')
            or assist.get('workspace_source') != source):
        raise AuthoringFormError('workspace_create_conflict', 409)


def _creation_check_lines(text):
    lines = list(dict.fromkeys(line.strip() for line in text.splitlines() if line.strip()))
    if len(lines) > 2 and lines[0].endswith((':', '：')) and all(
            re.match(r'^[0-9]+[.、)）]', line) for line in lines[1:]):
        lines = lines[1:]
    return lines


def _creation_aspects(lines, previous=()):
    if len(lines) > 100:
        raise AuthoringFormError('record_questionnaire_checks_capacity')
    ids = {item['label']: item['id'] for item in previous}
    return [dict(id=ids.get(line) or str(uuid4()), label=line) for line in lines]


def adopt_record_questionnaire(conn, *, form_draft_id: str, expected_revision: int, user_id: str,
                               is_admin: bool = False) -> dict:
    from app.services.packet_v2_contract import authoring_bridge_runtime

    row = _owned(conn, form_draft_id, user_id, for_update=True)
    if row['state'] == 'archived':
        raise AuthoringFormError('form_archived', 409)
    if row['revision'] != expected_revision or is_question_form(row):
        raise AuthoringFormError('form_revision_conflict', 409)
    form = parse_form(row['form_json'])
    entry = form.authoring_entry
    if (not isinstance(form, AuthoringFormInput) or row['state'] != 'editing'
            or (row.get('generation_json') or {}).get('generations') or row.get('assist_json')
            or entry is None or entry.route is not None or not entry.original_text.strip()
            or form.creation_intent is None or form.creation_intent.kind != 'checking'):
        raise AuthoringFormError('record_questionnaire_adoption_not_applicable')
    suggestion = entry.suggestion
    if suggestion is not None and (suggestion.fallback or (suggestion.processing != 'encounter' and
            (suggestion.batch_plan is None or suggestion.batch_plan.object_kind != 'encounter'))
            or suggestion.writing_sections
            or suggestion.task_intent is None or suggestion.task_intent.kind != 'checking'
            or not suggestion.task_intent.source_quotes
            or any(not quote.strip() or quote not in entry.original_text for quote in suggestion.task_intent.source_quotes)):
        raise AuthoringFormError('record_questionnaire_adoption_not_applicable')
    sections = {key: getattr(form, key) for key in COMMON_AUTHORING_SECTIONS}
    if (suggestion is None and any(sections.values())) or form.processing not in ('material', 'encounter') or form != AuthoringFormInput(
            name=form.name, assets=form.assets, basis_file_ids=form.basis_file_ids,
            authoring_entry=entry, creation_intent=form.creation_intent, processing=form.processing, **sections):
        raise AuthoringFormError('record_questionnaire_adoption_not_applicable')
    authoring_bridge_runtime(conn, user_id=user_id, is_admin=is_admin)
    next_form = _initialize_questionnaire(AuthoringFormInput(
        name=form.name, assets=form.assets, basis_file_ids=form.basis_file_ids, processing='encounter',
    ), schema_version='authoring_questions/v3', original_requirement=entry.original_text)
    data = deepcopy(row.get('generation_json') or {})
    data.setdefault('generations', [])
    if suggestion and any(sections.values()):
        from app.services import authoring_light as light
        from app.schemas.authoring_light import Core1, Core2

        next_data = next_form.model_dump()
        questionnaire = next_data['authoring_questions']
        questionnaire['light_material'] = 'record'
        # Only verbatim authored lines may become question candidates.
        lines = _creation_check_lines(sections['checks'])
        if len(lines) > 100:
            raise AuthoringFormError('record_questionnaire_checks_capacity')
        aspects = [line for line in lines if line in entry.original_text]
        light.save_core(questionnaire, Core1(aspects=_creation_aspects(aspects)).model_dump())
        scope = sections['input'].strip()
        scope = scope if scope and scope in entry.original_text else ''
        if scope:
            light.save_core(questionnaire, Core2(range=scope).model_dump())
        output = sections['output'].strip()
        if output:
            questionnaire['supplements']['T8'] = output
        next_form = AuthoringFormInput.model_validate(next_data)
        data['creation_seed'] = dict(entry=entry.model_dump(), sections=sections)
    validate_file_references(conn, next_form, user_id=user_id, is_admin=is_admin)
    saved = fetch_one(conn, '''UPDATE authoring_form_drafts
        SET form_json=%s, generation_json=%s, revision=revision+1, updated_at=now()
        WHERE form_draft_id=%s AND owner_user_id=%s AND revision=%s AND state='editing'
        RETURNING *''', (Jsonb(next_form.model_dump()), Jsonb(data) if data != {'generations': []} else None,
                         form_draft_id, user_id, expected_revision))
    if saved is None:
        raise AuthoringFormError('form_revision_conflict', 409)
    return question_project(conn, saved, user_id=user_id, is_admin=is_admin)


def switch_creation_route(conn, *, form_draft_id, expected_revision, route, user_id, is_admin=False):
    """Create an independent draft from the current owner's saved author input."""
    from app.schemas.authoring_form import AuthoringEntry, BatchFlowPlan, WorkflowFormInput
    from app.schemas.workflow_cards import WorkflowCards

    source = _owned(conn, form_draft_id, user_id, for_update=True)
    if source['revision'] != expected_revision or source['state'] == 'archived':
        raise AuthoringFormError('form_revision_conflict', 409)
    raw = source['form_json']
    require_independent_entry(conn, source, raw)
    batch = raw.get('batch_plan') or {}
    if raw.get('mode') == 'workflow' and not batch:
        raise AuthoringFormError('batch_flow_out_of_scope')
    processing = batch.get('object_kind') or raw.get('processing', 'material')
    if route == 'batch' and processing not in ('table', 'encounter'):
        raise AuthoringFormError('batch_flow_out_of_scope')

    notices = {}
    question = is_question_form(source)
    if question:
        # A questionnaire's answers, confirmations and reference excerpts
        # have no representation in the new draft. Keep only its entry data.
        common = dict.fromkeys(COMMON_AUTHORING_SECTIONS, '')
        entry = AuthoringEntry(original_text=raw['authoring_questions']['original_requirement'])
        notices['questionnaire_source_draft_id'] = str(source['form_draft_id'])
    else:
        common = _creation_sections(source, notices=notices, single_from_batch=route == 'single' and bool(batch))
        entry = _creation_entry(source, common)
        entry.route = 'batch' if route == 'batch' else processing
    if route == 'single' and batch:
        if batch.get('summary_requirement', '').strip():
            notices['batch_summary_kept'] = True
            notices.setdefault('retained_author_text', []).append({'label': '整批汇总要求', 'text': batch['summary_requirement']})
        if entry.suggestion:
            entry.suggestion = entry.suggestion.model_copy(update={'batch_plan': None})
    fields = dict(**common, name=raw['name'], assets=[] if question else raw.get('assets', []),
                  basis_file_ids=_creation_basis_ids(conn, raw, user_id=user_id, is_admin=is_admin),
                  authoring_entry=entry)
    if route == 'batch':
        suggestion = entry.suggestion
        plan = suggestion.batch_plan if suggestion and suggestion.batch_plan and suggestion.batch_plan.object_kind == processing else None
        value = plan.model_dump() if plan else {'object_kind': processing}
        child_query = value.get('child_query') or common['purpose'][:4000]
        value['child_query'] = child_query
        cards = WorkflowCards.model_validate(dict(schema_version='workflow_cards/v1', form_revision=0,
                                                  steps=[dict(step_id='batch_single', description=child_query)]))
        form = WorkflowFormInput(**fields, mode='workflow', cards=cards,
                                 batch_plan=BatchFlowPlan(original_text=entry.original_text, **value))
    else:
        form = AuthoringFormInput(**fields, processing=processing)
    return create_form(conn, create_request_id=str(uuid4()), form=form, user_id=user_id, is_admin=is_admin,
                       _creation_notices=notices)


def _creation_entry(row, sections):
    from app.schemas.authoring_form import AuthoringEntry

    raw = row['form_json']
    entry = AuthoringEntry.model_validate(raw.get('authoring_entry') or {})
    if not raw.get('authoring_entry'):
        entry.original_text = (raw.get('batch_plan') or {}).get('original_text') or sections['purpose']
    return entry


def _creation_basis_ids(conn, raw, *, user_id, is_admin):
    result = []
    for file_id in raw.get('basis_file_ids', []):
        try:
            file = get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
        except ValueError:
            continue
        if file.get('lifecycle_status') == 'active' and is_reference_document(file):
            result.append(file_id)
    return result


def _creation_sections(row, *, notices, single_from_batch=False):
    from pydantic import ValidationError
    from app.schemas.authoring_form import CommonFormInput

    raw = row['form_json']
    sections = {key: raw.get(key, '') for key in COMMON_AUTHORING_SECTIONS}
    if not single_from_batch:
        return sections
    work = raw['batch_plan'].get('child_query', '')
    purpose = sections['purpose']
    if not work.strip() or work == purpose:
        return sections
    combined = f'{purpose}\n\n你指定的工作：\n{work}' if purpose else work
    try:
        CommonFormInput(**{**sections, 'purpose': combined}, name=raw['name'], authoring_entry=_creation_entry(row, sections))
    except ValidationError:
        notices.setdefault('retained_author_text', []).append({'label': '你指定的工作', 'text': work})
    else:
        sections['purpose'] = combined
    return sections


def get_form(conn, *, form_draft_id: str, user_id: str, is_admin: bool = False, advance_workspace=True) -> dict:
    row = _owned(conn, form_draft_id, user_id)
    if (row.get('assist_json') or {}).get('workspace_source'):
        raise AuthoringFormError('form_not_found', 404)
    if not (row.get('assist_json') or {}).get('workspace') and retired_entry(conn, row, row['form_json']):
        return dict(_project(row), legacy_authoring_read_only=True)
    if is_question_form(row):
        return question_project(conn, row, user_id=user_id, is_admin=is_admin)
    result = _project(row)
    if 'workspace_entry' in result:
        from app.services.authoring_workspace_service import project_workspace
        workspace = project_workspace(conn, row, user_id=user_id, is_admin=is_admin, advance=advance_workspace)
        if workspace['current'] != (row['assist_json']['workspace'].get('current')):
            result = _project(_owned(conn, form_draft_id, user_id))
        return dict(result, workspace=workspace)
    if legacy_writing_form(row['form_json']) and not workflow_child_form(conn, row):
        result.pop('writing_source_options', None)
        return dict(result, legacy_writing_read_only=True)
    from app.services.skill_reference_scope_service import project_draft
    scope = project_draft(conn, row, user_id=user_id, is_admin=is_admin)
    if scope is not None:
        result['reference_scope'] = scope
    from app.services.authoring_form_compile_service import _generation, _result
    generation = _generation(row, row['revision'])
    if generation and generation.get('started'):
        applied = _result(conn, generation, user_id=user_id, is_admin=is_admin)
        if applied and result.get('generation') is not None:
            result['generation']['apply_result'] = applied
            result['state'] = 'applied' if row['state'] != 'archived' else row['state']
    from app.services.authoring_form_compile_service import _needs_bundle
    if (parse_form(row['form_json']).mode == 'ability' and generation and not (result.get('generation') or {}).get('apply_result')
            and (generation.get('bundle_asset_state') or _needs_bundle(generation))):
        from app.services.authoring_bundle_asset_service import (verify_upload_sources, _load_baseline, restore_bundle, BundleAssetError)
        try:
            if not generation.get('bundle_asset_state'):
                raise BundleAssetError('asset_prepare_required')
            verify_upload_sources(conn, generation['bundle_asset_state'], user_id=user_id, is_admin=is_admin)
            _load_baseline(restore_bundle(generation['bundle_asset_state']))
        except BundleAssetError:
            result.pop('generation', None)
            result['recovery_reason'] = 'form_source_changed'
    return result


def _resolve_saved_form_generation(conn, *, skill_id, version, source, user_id, is_admin, lock=False):
    """Resolve the same saved draft and exact generation for an editor link and reopen."""
    from app.services.authoring_form_compile_service import _generation, _result

    if not source or source.get('mode', 'ability') != 'ability':
        raise AuthoringFormError('form_version_source_unavailable', 409)
    # Skill ACL authorizes reading provenance, never editing another user's draft.
    lock_clause = ' FOR UPDATE' if lock else ''
    row = fetch_one(conn, 'SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s' + lock_clause,
                    (source['form_draft_id'],))
    if not row or (row['owner_user_id'] != user_id and not is_admin):
        raise AuthoringFormError('form_not_found', 404)
    if source.get('runtime_bridge'):
        from app.services.authoring_runtime_bridge import _bridge_generation
        generation = _bridge_generation(row, source['runtime_bridge'].get('generation_key'))
    else:
        generation = _generation(row, source.get('source_revision'))
    exact = _result(conn, generation, user_id=row['owner_user_id'], is_admin=is_admin) if generation else None
    if not exact or exact['skill_id'] != skill_id or exact['version_id'] != version['skill_version_id']:
        raise AuthoringFormError('form_version_source_unavailable', 409)
    return row, generation, exact


def can_restore_saved_form_version(conn, *, skill_id, version, source, user_id, is_admin=False):
    try:
        if source:
            _resolve_saved_form_generation(conn, skill_id=skill_id, version=version, source=source,
                                           user_id=user_id, is_admin=is_admin)
        else:
            _project_preserved_form(conn, skill_id=skill_id, version_id=version['skill_version_id'],
                                    user_id=user_id, is_admin=is_admin)
    except (AuthoringFormError, KeyError, TypeError):
        return False
    except ValueError as exc:
        if str(exc) != 'authoring_idempotency_conflict':
            raise
        return False
    return True


def reopen_version_form(conn, *, skill_id: str, version_id: str, create_request_id: str,
                        user_id: str, is_admin: bool = False) -> dict:
    """Resume current work or fork the exact saved source, using existing apply anchors."""
    from app.services.capability_library_service import content_edit_managed_sql, form_version_source, preserved_form_version
    from app.services.authoring_form_compile_service import _result
    skill = fetch_one(conn, f"SELECT s.*, {content_edit_managed_sql('s.skill_id')} AS content_edit_managed FROM skills s WHERE s.skill_id=%s FOR SHARE", (skill_id,))
    if not skill or not (is_admin or (skill.get('owner_user_id') or skill.get('updated_by')) == user_id):
        raise AuthoringFormError('form_not_found', 404)
    if skill.get('content_edit_managed'):
        raise AuthoringFormError('content_release_managed', 409)
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s', (skill_id, version_id))
    source = form_version_source(version)
    if source and source.get('workspace_root_id'):
        from app.services.authoring_workspace_identity import version_root
        root = version_root(conn, version)
        if not root or root['owner_user_id'] != user_id:
            raise AuthoringFormError('form_not_found', 404)
        return get_form(conn, form_draft_id=str(root['form_draft_id']), user_id=user_id, is_admin=is_admin)
    if not source and preserved_form_version(skill, version):
        return _reopen_preserved(conn, skill=skill, version=version, create_request_id=create_request_id,
                                 user_id=user_id, is_admin=is_admin)
    row, generation, exact = _resolve_saved_form_generation(
        conn, skill_id=skill_id, version=version, source=source, user_id=user_id, is_admin=is_admin, lock=True)
    if legacy_writing_form(generation.get('source_form') or {}) and not workflow_child_form(conn, row):
        result = _project(dict(row, form_json=generation['source_form']))
        result.pop('writing_source_options', None)
        return dict(result, legacy_writing_read_only=True)
    if retired_entry(conn, row, generation.get('source_form') or {}):
        return dict(_project(dict(row, form_json=generation['source_form'])), legacy_authoring_read_only=True)
    applied = [g for g in (row.get('generation_json') or {}).get('generations', []) if g.get('started') and not g.get('failed')]
    latest = max(applied, key=lambda g: g['source_revision']) if applied else generation
    latest_result = _result(conn, latest, user_id=row['owner_user_id'], is_admin=is_admin)
    from app.services.decision_rules_lifecycle import declaration
    if (version.get('is_published') and row['owner_user_id'] == user_id and row['state'] not in ('published', 'archived')
            and row['revision'] > source.get('source_revision', -1) and latest_result and latest_result['version_id'] == version_id):
        # Work already in progress wins. Add host display context, never merge
        # the live basis into a form the author has edited.
        if not (row.get('generation_json') or {}).get('reference_baseline'):
            from app.services.skill_reference_scope_service import baseline
            state = deepcopy(row.get('generation_json') or {})
            state['reference_baseline'] = baseline(conn, skill_id)
            conn.execute('UPDATE authoring_form_drafts SET generation_json=%s WHERE form_draft_id=%s',
                (Jsonb(state), row['form_draft_id']))
        return get_form(conn, form_draft_id=str(row['form_draft_id']), user_id=user_id, is_admin=is_admin)
    if not version.get('is_published') and not (version.get('snapshot_digest') and declaration(version)) and row['owner_user_id'] == user_id and row['state'] != 'archived' and (not latest_result or latest_result['version_id'] == version_id):
        # Includes editing/generated work that has not yet produced a new version.
        return get_form(conn, form_draft_id=source['form_draft_id'], user_id=user_id, is_admin=is_admin)
    # A different owner or an advanced/archived form needs a private revision.
    # Only the exact generation's source_form is copied; unfinished prose stays
    # with its author. prepare_form already knows how to revise this baseline.
    existing = fetch_one(conn, '''SELECT * FROM authoring_form_drafts WHERE owner_user_id=%s
        AND (create_request_id=%s OR (generation_json->'reference_baseline'->>'skill_id'=%s
          AND generation_json->'reference_baseline'->>'version_id'=%s AND state NOT IN ('published','archived')))
        ORDER BY updated_at DESC LIMIT 1''', (user_id, create_request_id, skill_id, version_id))
    if existing:
        anchors = (existing.get('generation_json') or {}).get('generations', [])
        if not anchors or anchors[0].get('session_id') != generation['session_id']:
            raise AuthoringFormError('form_revision_conflict', 409)
        return get_form(conn, form_draft_id=str(existing['form_draft_id']), user_id=user_id, is_admin=is_admin)
    snapshot = parse_form(generation['source_form'])
    from app.services.skill_reference_scope_service import baseline
    reference_baseline = baseline(conn, skill_id)
    snapshot = snapshot.model_copy(update={'basis_file_ids': list(dict.fromkeys(
        m['file_id'] for m in reference_baseline['members'] if m['enabled'] and m['file_id']))})
    anchor = deepcopy(generation)
    anchor['apply_result'] = exact
    # This copied generation is a baseline anchor, not executable current work.
    # Resolve it through the admin-aware exact-session revise lookup even when
    # the original generation created the skill under a different user.
    from app.services.decision_rules_lifecycle import declaration, read_version_rules
    if declaration(version):
        snapshot = snapshot.model_copy(update={'decision': Decision.model_validate(
            read_version_rules(conn, skill_id=skill_id, version_id=version_id)), 'decision_confirmation': None,
            'decision_chapter_reviews': {}})
    anchor['base'] = {k: exact[k] for k in ('skill_id', 'version_id')}
    anchor['started'] = True
    anchor.pop('preview_run_id', None)
    kept = (row.get('generation_json') or {}).get('preserved_runtime')
    fork = fetch_one(conn, '''INSERT INTO authoring_form_drafts
        (form_draft_id,owner_user_id,create_request_id,schema_version,form_json,revision,generation_json)
        VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (owner_user_id,create_request_id)
        DO NOTHING RETURNING *''', (str(uuid4()), user_id, create_request_id, FORM_SCHEMA_VERSION,
        Jsonb(snapshot.model_dump()), generation['source_revision'] + 1,
        Jsonb({'generations': [anchor], 'reference_baseline': reference_baseline, **({'preserved_runtime': kept} if kept else {})})))
    if fork is None:
        return reopen_version_form(conn, skill_id=skill_id, version_id=version_id, create_request_id=create_request_id,
                                   user_id=user_id, is_admin=is_admin)
    return get_form(conn, form_draft_id=str(fork['form_draft_id']), user_id=user_id, is_admin=is_admin)


def bound_basis_file_ids(conn, skill_id: str) -> list[str]:
    """Library files behind the skill's enabled reference bindings, in a stable order."""
    rows = fetch_all(conn, '''SELECT d.source_file_id FROM skill_kb_bindings b JOIN kb_documents d ON d.doc_id=b.doc_id
        WHERE b.skill_id=%s AND COALESCE(b.enabled, TRUE) AND COALESCE(b.binding_role, 'reference')='reference'
          AND d.source_file_id IS NOT NULL ORDER BY b.created_at, b.doc_id''', (skill_id,))
    return list(dict.fromkeys(str(r['source_file_id']) for r in rows))


def _project_preserved_form(conn, *, skill_id, version_id, user_id, is_admin):
    from app.services.general_authoring_session_service import AuthoringError, project_baseline_snapshot
    try:
        return project_baseline_snapshot(conn, skill_id=skill_id, version_id=version_id, user_id=user_id, is_admin=is_admin)
    except AuthoringError as exc:
        raise AuthoringFormError('form_version_source_unavailable', 409) from exc


def _reopen_preserved(conn, *, skill: dict, version: dict, create_request_id: str, user_id: str, is_admin: bool) -> dict:
    """Open a version the form did not build as one prose text; its runtime is kept on generation.

    The draft never changes the version. Resuming prefers the caller's unfinished
    draft on the same exact version, so repeated edit clicks do not pile up copies.
    """
    from app.services.authoring_form_assembler import split_prose
    skill_id, version_id = str(skill['skill_id']), str(version['skill_version_id'])
    projected = _project_preserved_form(conn, skill_id=skill_id, version_id=version_id, user_id=user_id, is_admin=is_admin)
    anchor = "generation_json->'preserved_runtime'"
    existing = fetch_one(conn, f'''SELECT * FROM authoring_form_drafts WHERE owner_user_id=%s
        AND (create_request_id=%s OR ({anchor}->>'skill_id'=%s AND {anchor}->>'version_id'=%s
             AND state NOT IN ('published','archived') AND jsonb_array_length(generation_json->'generations')=0))
        ORDER BY (create_request_id=%s) DESC, updated_at DESC LIMIT 1''',
        (user_id, create_request_id, skill_id, version_id, create_request_id))
    if existing:
        kept = (existing.get('generation_json') or {}).get('preserved_runtime') or {}
        if (kept.get('skill_id'), kept.get('version_id')) != (skill_id, version_id):
            raise AuthoringFormError('form_revision_conflict', 409)
        return get_form(conn, form_draft_id=str(existing['form_draft_id']), user_id=user_id, is_admin=is_admin)
    meta = loads_json(version.get('authoring_meta_json'), {}) or {}
    from app.services.skill_reference_scope_service import baseline, supports_trial
    reference_baseline = baseline(conn, skill_id)
    _, body = split_prose(str(version.get('logic_notes') or ''))
    form = AuthoringFormInput(name=str(skill.get('skill_name') or '未命名能力')[:200], body=body,
                              basis_file_ids=bound_basis_file_ids(conn, skill_id))
    from app.services.decision_rules_lifecycle import declaration, read_version_rules
    if declaration(version):
        proof = (meta.get('form_source') or {}).get('decision_authoring') or {}
        form = AuthoringFormInput.model_validate({**form.model_dump(), 'decision': read_version_rules(conn, skill_id=skill_id, version_id=version_id),
            'questions': proof.get('questions', []), 'decision_confirmation': None})
    from app.services.authoring_bundle_asset_service import CONTROL_FILES, asset_summary
    # The kept version's frozen files, so the first edit can delete or replace one by exact target.
    files = [{k: f[k] for k in ('asset_ref', 'path', 'sha256', 'size_bytes')} for f in
             (asset_summary(projected['bundle_asset_state'])['files'] if projected.get('bundle_asset_state') else [])
             if f['path'] not in CONTROL_FILES]
    kept = dict(skill_id=skill_id, version_id=version_id, runtime_mode=str(version.get('runtime_mode') or 'default'),
                reference_editable=supports_trial(version),
                schema_version=meta.get('schema_version') if isinstance(meta, dict) else None, files=files)
    row = fetch_one(conn, '''INSERT INTO authoring_form_drafts
        (form_draft_id,owner_user_id,create_request_id,schema_version,form_json,generation_json)
        VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (owner_user_id,create_request_id) DO NOTHING RETURNING *''',
        (str(uuid4()), user_id, create_request_id, FORM_SCHEMA_VERSION, Jsonb(form.model_dump()),
         Jsonb({'generations': [], 'preserved_runtime': kept, 'reference_baseline': reference_baseline})))
    if row is None:
        return _reopen_preserved(conn, skill=skill, version=version, create_request_id=create_request_id,
                                 user_id=user_id, is_admin=is_admin)
    return get_form(conn, form_draft_id=str(row['form_draft_id']), user_id=user_id, is_admin=is_admin)


def list_forms(conn, *, user_id: str, page: int = 1, page_size: int = 20, is_admin=False) -> dict:
    if page < 1 or not 1 <= page_size <= 100:
        raise AuthoringFormError('form_pagination_invalid')
    where = "owner_user_id=%s AND state NOT IN ('published','archived') AND assist_json->'workspace_source' IS NULL"
    total = fetch_one(conn, f'SELECT count(*) AS total FROM authoring_form_drafts WHERE {where}', (user_id,))['total']
    rows = fetch_all(conn, f'''SELECT *
        FROM authoring_form_drafts WHERE {where}
        ORDER BY updated_at DESC, form_draft_id DESC LIMIT %s OFFSET %s''',
        (user_id, page_size, (page - 1) * page_size))
    return {'items': [question_project(conn, r, user_id=user_id, is_admin=is_admin, detail=False)
                      if is_question_form(r) else _project({**r, 'generation_json': None}, detail=False) for r in rows],
            'total': total, 'page': page, 'page_size': page_size}


def update_form(conn, *, form_draft_id: str, expected_revision: int, form: AuthoringForm,
                user_id: str, is_admin: bool = False, preview_run_id: str | None = None, _decision_confirmation=None,
                _chapter_reviews=None, request_id=None, questionnaire_edits=None, _shape_confirmation=None, _assist=None, _workspace=False) -> dict:
    current = _owned(conn, form_draft_id, user_id, for_update=True)
    if current['state'] == 'archived':
        raise AuthoringFormError('form_archived', 409)
    workspace = current.get('assist_json') or {}
    if (workspace.get('workspace') or (workspace.get('workspace_source') and
            (not _workspace or (current.get('generation_json') or {}).get('workspace_checkpoint')))):
        raise AuthoringFormError('workspace_source_read_only', 409)
    require_writing_entry(conn, current, form.model_dump(), internal=_workspace)
    require_independent_entry(conn, current, form.model_dump(), internal=_workspace)
    if is_question_form(current):
        return update_question_form(conn, current, expected_revision=expected_revision, form=form,
            user_id=user_id, is_admin=is_admin, request_id=request_id, edits=questionnaire_edits,
            preview_run_id=preview_run_id)
    if getattr(form, 'authoring_questions', None) is not None or questionnaire_edits is not None:
        raise AuthoringFormError('questionnaire_new_draft_required')
    if current['revision'] != expected_revision:
        raise AuthoringFormError('form_revision_conflict', 409)
    if parse_form(current['form_json']).mode != form.mode and (current.get('generation_json') or {}).get('generations'):
        raise AuthoringFormError('form_mode_change_requires_new_form', 409)
    if preview_run_id is not None:
        return _attach_preview(conn, current, form=form, run_id=preview_run_id, user_id=user_id, expected_revision=expected_revision,is_admin=is_admin)
    if isinstance(form, AuthoringFormInput):
        # model_copy callers may have changed chapters: recompute the writing
        # output before comparing hashes or accepting an internal confirmation.
        form = AuthoringFormInput.model_validate(form.model_dump())
        from app.services.decision_rules_lifecycle import questions_hash
        from app.services.decision_rules import rules_hash
        old = parse_form(current['form_json'])
        from app.services.authoring_writing import retained_shape_confirmation
        form = form.model_copy(update={'author_shape_confirmation': _shape_confirmation or retained_shape_confirmation(
            old if isinstance(old, AuthoringFormInput) else None, form)})
        same = (isinstance(old, AuthoringFormInput)
            and (rules_hash(old.decision) if old.decision else None) == (rules_hash(form.decision) if form.decision else None)
            and questions_hash(old.questions) == questions_hash(form.questions))
        # Public full-form PUT cannot manufacture an author confirmation.
        form = form.model_copy(update={'decision_confirmation': _decision_confirmation or (old.decision_confirmation if same else None)})
        from app.services.decision_rules_lifecycle import retained_chapter_reviews
        reviews = retained_chapter_reviews(old, form) if isinstance(old, AuthoringFormInput) else {}
        # Public PUT cannot forge chapter reviews or keep one after a content edit.
        form = form.model_copy(update={'decision_chapter_reviews': reviews if _chapter_reviews is None else _chapter_reviews})
        from app.services.decision_rules_lifecycle import chapters
        if not all(c['reviewed'] for c in chapters(form)):
            form = form.model_copy(update={'decision_confirmation': None})
    if form.mode == 'workflow' and form.batch_plan and form.authoring_entry:
        saved_form = current['form_json']
        old = saved_form.get('batch_plan') or {}
        plan = form.batch_plan
        original = form.authoring_entry.original_text
        confirmed_original = old.get('confirmed_original_text')
        if old.get('confirmed'):
            confirmed_original = confirmed_original if confirmed_original is not None else old.get('original_text')
            baseline = confirmed_original
        else:
            # An author's confirmation acknowledges the words already saved.
            baseline = (saved_form.get('authoring_entry') or {}).get('original_text', old.get('original_text'))
        if original.split() != (baseline or '').split():
            plan.confirmed = False
        plan.confirmed_original_text = original if plan.confirmed else confirmed_original
    validate_file_references(conn, form, user_id=user_id, is_admin=is_admin)
    row = fetch_one(conn, '''UPDATE authoring_form_drafts
        SET form_json=%s, revision=revision+1, state='editing', updated_at=now()
        WHERE form_draft_id=%s AND owner_user_id=%s AND revision=%s AND state<>'archived'
        RETURNING *''', (Jsonb(form.model_dump()), form_draft_id, user_id, expected_revision))
    if row is None:
        raise AuthoringFormError('form_revision_conflict', 409)
    assist = deepcopy(_assist if _assist is not None else (current.get('assist_json') or {}))
    waiting = assist.get('decision_package_wait')
    if waiting:
        # A downloaded package is tied to the exact revision, including rule edits.
        # Otherwise rule edits/review confirmations do not change the requested job.
        excluded = {'decision', 'questions', 'decision_confirmation', 'decision_chapter_reviews',
                    'author_shape', 'author_shape_confirmation'}
        old_requirement = {k: v for k, v in current['form_json'].items() if k not in excluded}
        new_requirement = {k: v for k, v in form.model_dump().items() if k not in excluded}
        if old_requirement != new_requirement or waiting.get('downloaded'):
            waiting['stale'] = True
    for trial_round in assist.get('trial_rounds', []):
        for run in trial_round.get('runs', []):
            run['stale'] = True
    if assist:
        conn.execute('UPDATE authoring_form_drafts SET assist_json=%s WHERE form_draft_id=%s', (Jsonb(assist), form_draft_id))
        row['assist_json'] = assist
    conn.commit()  # PG revision is authoritative before invalidating temporary results.
    invalidate_analyses(user_id=user_id, form_draft_id=form_draft_id, revision=row['revision'])
    # Preserve the old host generation anchor for recovery of in-flight apply;
    # its source_revision cannot qualify the newly saved input (PR2 owner).
    result = _project(row)
    from app.services.skill_reference_scope_service import project_draft
    scope = project_draft(conn, row, user_id=user_id, is_admin=is_admin)
    if scope is not None:
        result['reference_scope'] = scope
    return result


def archive_form(conn, *, form_draft_id: str, expected_revision: int, user_id: str) -> dict:
    row = _owned(conn, form_draft_id, user_id, for_update=True)
    if (row.get('assist_json') or {}).get('workspace_source'):
        raise AuthoringFormError('workspace_source_read_only', 409)
    row = fetch_one(conn, '''UPDATE authoring_form_drafts
        SET state='archived', revision=revision+1, updated_at=now()
        WHERE form_draft_id=%s AND owner_user_id=%s AND revision=%s RETURNING *''',
        (form_draft_id, user_id, expected_revision))
    if row is None:
        raise AuthoringFormError('form_revision_conflict', 409)
    conn.commit()
    invalidate_analyses(user_id=user_id, form_draft_id=form_draft_id, revision=row['revision'])
    # Archive only: never delete library objects or generation recovery data.
    return question_project(conn, row, user_id=user_id) if is_question_form(row) else _project(row)


def invalidate_analyses(*, user_id, form_draft_id, revision):
    from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore, DraftStoreUnavailable
    try:
        GeneralAuthoringDraftStore().invalidate_form_analysis(user_id=user_id, form_id=form_draft_id, revision=revision)
    except DraftStoreUnavailable:
        # A Redis outage cannot undo saved PG text. Every analysis API and model
        # continuation independently checks the PG revision before serving/commit.
        pass


def cancel_current_analysis(*, user_id, form_draft_id):
    from app.services.general_authoring_draft_store import GeneralAuthoringDraftStore, DraftStoreUnavailable, DraftConflict
    try:
        GeneralAuthoringDraftStore().cancel_form_analysis(user_id=user_id, form_id=form_draft_id)
    except (DraftStoreUnavailable, DraftConflict):
        # Optional AI work must not introduce a new generation availability gate.
        pass


def _attach_preview(conn, current, *, form, run_id, user_id, expected_revision, is_admin=False):
    """Store only a pointer to the owner's exact-version studio trial, never its verdict."""
    if form.mode != 'ability':
        raise AuthoringFormError('form_preview_ability_required')
    from copy import deepcopy
    from app.services.authoring_form_compile_service import _generation, _result
    from app.services.patient_record_run_access import bound_run_read_access
    current = fetch_one(conn, 'SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s AND owner_user_id=%s FOR UPDATE',
                        (current['form_draft_id'], user_id))
    if current['revision'] != expected_revision or current['form_json'] != form.model_dump() or current['state'] == 'archived':
        raise AuthoringFormError('form_source_changed', 409)
    run = fetch_one(conn, "SELECT * FROM general_runs WHERE run_id=%s AND user_id=%s AND run_purpose='studio_eval'", (run_id, user_id))
    if is_question_form(current):
        from app.services.authoring_runtime_bridge import VERSION
        matches=[]
        for g in (current.get('generation_json') or {}).get('generations',[]):
            if g.get('bridge_version')!=VERSION:
                continue
            target=_result(conn,g,user_id=user_id,is_admin=is_admin)
            if target and run and str(run['skill_id'])==target['skill_id'] and str(run['skill_version_id'])==target['version_id']:
                matches.append((g,target))
        generation,applied=matches[0] if len(matches)==1 else (None,None)
    else:
        generation = _generation(current, current['revision'])
        applied = _result(conn, generation, user_id=user_id, is_admin=is_admin) if generation else None
    trial_target = ((applied or {}).get('document_batch_entry') or applied) if form.processing == 'document' else applied
    if (not trial_target or not run or str(run['skill_id']) != trial_target['skill_id']
            or str(run['skill_version_id']) != trial_target['version_id']):
        raise AuthoringFormError('form_preview_mismatch', 422)
    _, error = bound_run_read_access(conn, run_id, user_id)
    if error:
        raise AuthoringFormError('form_preview_unavailable', 403)
    data = deepcopy(current['generation_json'])
    saved=next(g for g in data['generations'] if g.get('generation_key')==generation['generation_key']) if generation.get('bridge_version') else next(g for g in data['generations'] if g['source_revision']==current['revision'])
    saved['preview_run_id']=run_id
    if generation.get('bridge_version'):
        saved['preview_run_ids']=list(dict.fromkeys([*saved.get('preview_run_ids',[]),run_id]))
    conn.execute('UPDATE authoring_form_drafts SET generation_json=%s WHERE form_draft_id=%s AND owner_user_id=%s',
                 (Jsonb(data), current['form_draft_id'], user_id))
    updated={**current,'generation_json':data}
    return question_project(conn,updated,user_id=user_id,is_admin=is_admin) if is_question_form(current) else _project(updated)


def _decision_form(conn, form_draft_id, user_id, expected_revision):
    row = _owned(conn, form_draft_id, user_id, for_update=True)
    if row['revision'] != expected_revision or row['state'] == 'archived':
        raise AuthoringFormError('form_revision_conflict', 409)
    form = parse_form(row['form_json'])
    if not isinstance(form, AuthoringFormInput):
        raise AuthoringFormError('流程请在对应步骤中修改评分规则')
    return form


def save_decision(conn, *, form_draft_id, user_id, expected_revision, decision, questions, is_admin=False):
    form = _decision_form(conn, form_draft_id, user_id, expected_revision)
    form = AuthoringFormInput.model_validate({**form.model_dump(), 'decision': decision.model_dump(by_alias=True, exclude_none=True) if decision else None,
        'questions': [q.model_dump() for q in questions]})
    return update_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
                       form=form, user_id=user_id, is_admin=is_admin)


def answer_decision_question(conn, *, form_draft_id, question_id, user_id, expected_revision, status, answer=None, is_admin=False):
    from app.schemas.authoring_form import DecisionQuestion
    form = _decision_form(conn, form_draft_id, user_id, expected_revision)
    question = next((q for q in form.questions if q.id == question_id), None)
    if question is None:
        raise AuthoringFormError('找不到这个规则问题', 404)
    try:
        updated = DecisionQuestion.model_validate({**question.model_dump(), 'status': status, 'answer': answer})
    except ValueError as exc:
        raise AuthoringFormError('请填写答案；跳过问题时请清空答案') from exc
    form = form.model_copy(update={'questions': [updated if q.id == question_id else q for q in form.questions]})
    return update_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision, form=form, user_id=user_id, is_admin=is_admin)


def confirm_decision(conn, *, form_draft_id, user_id, expected_revision, rules_hash, is_admin=False):
    from app.schemas.authoring_form import DecisionConfirmation
    from app.services.decision_rules_lifecycle import validation, questions_hash
    from app.services.decision_rules import rules_hash as current_hash
    from app.core.database import utc_now_iso
    form = _decision_form(conn, form_draft_id, user_id, expected_revision)
    checked = validation(form)
    if not form.decision or not checked['valid'] or any(q.status != 'answered' for q in form.questions):
        raise AuthoringFormError('请先修正评分规则并回答所有问题', detail=dict(message='请先修正评分规则并回答所有问题', **checked))
    if rules_hash != current_hash(form.decision):
        raise AuthoringFormError('评分规则已改变，请重新核对', 409)
    from app.services.decision_rules_lifecycle import chapters
    if not all(c['reviewed'] for c in chapters(form)):
        raise AuthoringFormError('请逐章对照原文核对后勾选')
    confirmation = DecisionConfirmation(rules_hash=rules_hash, questions_hash=questions_hash(form.questions),
        confirmed_by=user_id, confirmed_at=utc_now_iso())
    return update_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision, form=form,
                       user_id=user_id, is_admin=is_admin, _decision_confirmation=confirmation)


def review_decision_chapter(conn, *, form_draft_id, user_id, expected_revision, chapter_id,
                            content_hash, reviewed, is_admin=False):
    from app.services.decision_rules_lifecycle import chapters
    form = _decision_form(conn, form_draft_id, user_id, expected_revision)
    chapter = next((c for c in chapters(form) if c['id'] == chapter_id), None)
    if not chapter or chapter['content_hash'] != content_hash:
        raise AuthoringFormError('这一章已改变，请重新核对', 409)
    reviews = {c['id']: c['content_hash'] for c in chapters(form) if c['reviewed']}
    if reviewed:
        reviews[chapter_id] = content_hash
    else:
        reviews.pop(chapter_id, None)
    # Unchecking a chapter revokes an existing overall confirmation too.
    if not reviewed:
        form = form.model_copy(update={'decision_confirmation': None})
    return update_form(conn, form_draft_id=form_draft_id, expected_revision=expected_revision,
        form=form, user_id=user_id, is_admin=is_admin, _chapter_reviews=reviews)


def is_question_form(row):
    return bool((row.get('form_json') or {}).get('authoring_questions'))


def reject_question_form(row):
    if is_question_form(row):
        raise AuthoringFormError('questionnaire_runtime_not_open', 409,
            detail='这份创建草稿尚未开放生成运行版本，请继续逐题核对并保存完整草稿。')


def reject_question_source(conn, source, user_id, *, is_admin=False, candidate=None):
    if not source:
        return
    if source.get('runtime_bridge'):
        from app.services.authoring_runtime_bridge import validate_bridge_source
        validate_bridge_source(conn, source, user_id, is_admin=is_admin, candidate=candidate)
        return
    if source.get('authoring_flow') == 'questions_v1' or source.get('authoring_questions'):
        raise AuthoringFormError('questionnaire_runtime_not_open', 409)
    if source.get('form_draft_id'):
        # Old sessions keep their existing ACL/validation path. Only the
        # persisted opt-in flow is rejected, including a stripped source marker.
        row = fetch_one(conn, """SELECT form_draft_id,owner_user_id,form_json,generation_json,assist_json
            FROM authoring_form_drafts WHERE form_draft_id::text=%s""",
                        (str(source['form_draft_id']),))
        if row:
            form = row['form_json']
            if not (_retired_adapter(row, form) or is_question_form(row)
                    or (row.get('generation_json') or {}).get('workspace_checkpoint')):
                return
            if row['owner_user_id'] != user_id:
                raise AuthoringFormError('form_not_found', 404)
            require_independent_entry(conn, row, form, internal=bool(source.get('workspace_root_id')))
            if (row.get('generation_json') or {}).get('workspace_checkpoint'):
                raise AuthoringFormError('workspace_source_changed', 409)
            reject_question_form(row)


def _question_error(exc):
    from app.services.authoring_questions import QuestionError
    if isinstance(exc, QuestionError):
        raise AuthoringFormError(exc.code, exc.status, detail=dict(code=exc.code, question_ids=exc.question_ids)) from exc
    raise exc


def _question_sources(conn, row, *, user_id, is_admin, lock=False, contexts=None):
    """Re-read through the existing ACL + parsed-content owner; no cached excerpt is authority."""
    from app.services import authoring_questions as questions
    from app.services.document_parsed_content_service import list_parsed_content, ParsedContentError
    source_contexts = contexts
    form = row['form_json']
    state = form['authoring_questions']
    sources = {}
    for a in state['answers'].values():
        for s in a['sources']:
            if s['kind'] == 'source_text':
                sources[questions.digest(s)] = s
    # Check historical receipts too, so cached excerpts cannot escape through history/checkpoints.
    for c in state['confirmations']:
        for s in c['answer']['sources']:
            if s['kind'] == 'source_text':
                sources[questions.digest(s)] = s
    for decision in list(state.get('shared_decisions', {}).values()) + [d for g in state.get('group_confirmations', []) for d in g['decision_snapshots']]:
        for s in decision['answer']['sources']:
            if s['kind'] == 'source_text':
                sources[questions.digest(s)] = s
    valid, readable, files = {}, {}, {}
    for key, s in sources.items():
        valid[key] = False
        readable[key] = False
        file_id = s.get('file_id')
        if not file_id or file_id not in form['basis_file_ids']:
            continue
        if file_id not in files:
            try:
                if lock:
                    # Pin ACL and active version rows until the confirmation transaction ends.
                    conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR SHARE', (user_id,)).fetchall()
                    conn.execute('SELECT file_id FROM files WHERE file_id=%s FOR SHARE', (file_id,)).fetchall()
                    conn.execute('SELECT doc_id FROM kb_documents WHERE source_file_id=%s FOR SHARE', (file_id,)).fetchall()
                file = get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
                if file.get('lifecycle_status') != 'active' or not is_reference_document(file):
                    raise ValueError('unavailable')
                if lock and file.get('doc_id'):
                    conn.execute('SELECT kb_chunk_id FROM kb_chunks WHERE doc_id=%s FOR SHARE', (file['doc_id'],)).fetchall()
                cursor, all_items, identity = None, {}, None
                while True:
                    page = list_parsed_content(conn, file, cursor=cursor, limit=100, kind='text')
                    if page['state'] != 'ready':
                        raise ValueError('source_incomplete')
                    identity = {k: page[k] for k in ('document_id', 'parse_run_id', 'document_ir_hash')}
                    for item in page['items']:
                        if item['id'] in all_items:
                            raise ValueError('ambiguous_locator')
                        all_items[item['id']] = item
                    cursor = page['next_cursor']
                    if not cursor:
                        break
                    if len(all_items) > 20000:
                        raise ValueError('source_capacity')
                if not identity['document_ir_hash']:
                    identity['document_ir_hash'] = questions.digest([questions.source_item_snapshot(i) for i in all_items.values()])
                files[file_id] = (identity, all_items)
            except (ValueError, ParsedContentError):
                files[file_id] = None
        loaded = files[file_id]
        if loaded is None:
            continue
        readable[key] = True
        identity, items = loaded
        item = items.get(s.get('item_id'))
        contexts = [items.get(i) for i in s['context_item_ids']]
        valid[key] = bool(item and all(contexts)
            and all(identity[k] == s.get(k) for k in identity)
            and questions.digest(questions.source_item_snapshot(item)) == s.get('item_hash')
            and questions.digest([questions.source_item_snapshot(i) for i in contexts]) == s.get('context_hash')
            and item['text'] == s['original_text']
            and s['fragment'] and s['fragment'] in item['text'])
        if source_contexts is not None and valid[key]:
            source_contexts[key] = [questions.source_item_snapshot(i) for i in contexts]
    return valid, readable


def _question_projection(conn, row, *, user_id, is_admin, lock=False):
    from app.services import authoring_questions as questions
    contexts = {}
    valid, readable = _question_sources(conn, row, user_id=user_id, is_admin=is_admin, lock=lock, contexts=contexts)
    from app.services import authoring_light as light
    if light.is_light(row['form_json']['authoring_questions']):
        contexts['_light_files'] = light.method_sources(conn, row, user_id=user_id, is_admin=is_admin, lock=lock)
        contexts['_light_processing'] = row['form_json']['processing']
        for fid, file in contexts['_light_files'].items():
            readable['method:' + fid] = bool(file)
    try:
        result = questions.projection(str(row['form_draft_id']), row['form_json']['authoring_questions'], valid, contexts)
    except questions.QuestionError as exc:
        _question_error(exc)
    if light.is_light(row['form_json']['authoring_questions']):
        form = row['form_json']
        result['metadata_errors'] = []
        if not form['name'].strip() or form['name'] == '未命名能力':
            result['metadata_errors'].append('请给这项工作起个名字。')
        if not form['authoring_questions']['original_requirement'].strip():
            result['metadata_errors'].append('请先写一句你希望完成的检查。')
        if not form['authoring_questions'].get('light_material'):
            result['metadata_errors'].append('请选择以后会用到的材料类型。')
        elif form['processing'] != ('encounter' if form['authoring_questions']['light_material'] == 'record' else 'material'):
            result['metadata_errors'].append('使用的材料类型改过了，请核对检查对象与范围。')
        output_seed = ((row.get('generation_json') or {}).get('creation_seed') or {}).get('sections', {}).get('output')
        t8 = next((item for item in result.get('supplements', []) if item['topic'] == 'T8'), None)
        result['output_confirmation_required'] = bool(output_seed and t8 and t8['text'].strip() and not t8['confirmation'])
        result['requirements_complete'] = (result['core_complete'] and not result['metadata_errors']
                                           and not result['output_confirmation_required'])
        from app.schemas.author_shape import confirmed_shape
        shape = form.get('author_shape')
        words = next(r for r in result['core_questions'] if r['key']=='C10')
        allowed = {x['word'] for x in (words['confirmation'] or words)['core_answer']['labels']}
        chosen = ((shape.get('conclusion') or {}).get('options', []) + [v for f in shape.get('fields', []) for v in f.get('options', [])]) if shape else []
        result['optional_shape_valid'] = bool(shape and words['status'] in questions.RESOLVED and set(chosen) <= allowed
            and confirmed_shape(shape, form.get('author_shape_confirmation'), result['sections']['output']))
    return result, valid, readable


def question_project(conn, row, *, user_id, is_admin=False, detail=True):
    from app.services import authoring_light as light, authoring_questions as questions
    projected, valid, readable = _question_projection(conn, row, user_id=user_id, is_admin=is_admin)
    result = {k: row[k] for k in ('schema_version', 'revision', 'state')}
    result.update(form_draft_id=str(row['form_draft_id']), mode='ability',
        name=row['form_json']['name'], processing=row['form_json']['processing'],
        authoring_flow='questions_v1')
    if 'table_progress' in projected:
        result['questionnaire_progress'] = {**projected['table_progress'], 'resolved_count': projected['resolved_count'], 'total_instances': projected['total']}
    if projected.get('authoring_profile'):
        result['authoring_profile'] = projected['authoring_profile']
        if projected.get('record_core_defaults'):
            result['questionnaire_progress'] = dict(total=len(light.REQUIRED), confirmed=sum(
                r['key'] in light.REQUIRED and r['status'] in questions.RESOLVED for r in projected['core_questions']))
        else:
            result['questionnaire_progress'] = dict(confirmed=projected['resolved_count'], total=10)
    for key in ('created_at', 'updated_at'):
        result[key] = row[key].isoformat()
    checkpoints = deepcopy((row.get('generation_json') or {}).get('authoring_checkpoints', []))
    current = None
    for checkpoint in checkpoints:
        checkpoint['valid'] = bool(projected['requirements_complete']
            and all(checkpoint[k] == projected[k] for k in ('required_manifest_hash', 'confirmation_hash', 'body_hash'))
            and checkpoint['output_shape_hash'] == questions.digest(_effective_question_shape(row, projected))
            and checkpoint.get('metadata_hash') == _question_metadata_hash(row['form_json']))
        if projected.get('authoring_profile'):
            checkpoint['valid'] = bool(checkpoint['valid'] and checkpoint.get('authoring_profile') == projected['authoring_profile']
                and checkpoint.get('effective_policy_hash') == projected['effective_policy_hash'])
        if checkpoint['valid']:
            current = checkpoint
        if any(not readable.get(s.get('source_hash') or questions.digest(s), False) for s in checkpoint.get('source_bindings', [])):
            # Historical bodies contain source excerpts. Keep receipts for controlled audit only.
            checkpoint.pop('body', None)
            checkpoint.pop('body_text', None)
            checkpoint.pop('source_bindings', None)
            checkpoint.pop('question_outcomes', None)
            checkpoint.pop('output_shape', None)
            checkpoint.pop('retired_items', None)
            for key in ('core_rules', 'advanced_rules', 'supplements', 'reference_bindings', 'resolution_map', 'general_policy_binding'):
                checkpoint.pop(key, None)
    result['authoring_status'] = 'complete' if current else ('stale' if checkpoints else 'incomplete')
    if not detail:
        return result
    form = deepcopy(row['form_json'])
    form.update(projected['sections'])
    # Public form is a writable marker. Host history/projections are separately read-only.
    form['authoring_questions'] = {k: form['authoring_questions'][k] for k in ('schema_version', 'original_requirement')}
    state = row['form_json']['authoring_questions']
    seed = (row.get('generation_json') or {}).get('creation_seed')
    if seed:
        result['creation_seed'] = deepcopy(seed)
    result['registered_items'] = deepcopy(state['items'])
    result['retired_items'] = deepcopy(state['retired_items'])
    result['confirmation_history'] = deepcopy(state['confirmations'])
    result['group_confirmation_history'] = deepcopy(state.get('group_confirmations', []))
    result['registration_id_map'] = {key: value for receipt in state['edit_receipts'].values() for key, value in receipt.get('registration_ids', {}).items()}
    # No cached raw source, readback, answer or adopted text survives ACL withdrawal.
    forbidden = {key for key, can_read in readable.items() if not can_read}
    def redact(value):
        if isinstance(value, dict):
            sources = value.get('sources') or (value.get('answer') or {}).get('sources') or []
            if any(questions.digest(s) in forbidden for s in sources):
                for key in ('text', 'original_text', 'fragment', 'candidate_text', 'adopted_text', 'readback'):
                    if key in value:
                        value[key] = ''
                if isinstance(value.get('answer'), dict):
                    from app.schemas.authoring_questions import DraftAnswer
                    value['answer'] = DraftAnswer(requested_disposition=value['answer']['requested_disposition']).model_dump()
                if 'sources' in value:
                    value['sources'] = []
                if 'author_statements' in value:
                    value['author_statements'] = {}
                if 'impact_cases' in value:
                    value['impact_cases'] = []
                value['source_unavailable'] = True
            for child in value.values():
                redact(child)
        elif isinstance(value, list):
            for child in value:
                redact(child)
    redact(projected)
    for question in projected['questions']:
        if (projected.get('shared_decisions', {}).get(question.get('decision_ref')) or {}).get('source_unavailable'):
            question['source_unavailable'] = True
    redact(result['confirmation_history'])
    for record in result['group_confirmation_history']:
        if any(questions.digest(s) in forbidden for d in record['decision_snapshots'] for s in d['answer']['sources']):
            record.pop('source_context_snapshot', None)
    redact(result['group_confirmation_history'])
    if forbidden:
        for group in projected.get('groups', []):
            if any(any(questions.digest(s) in forbidden for s in d['answer']['sources'])
                   for d in state.get('shared_decisions', {}).values() if d['template_id'] in group['template_ids']):
                group['source_contexts'] = {}
                group['source_context_by_binding'] = {}
                group['body_changes'] = []
                group['source_unavailable'] = True
                group['can_confirm'] = False
    from app.services.authoring_question_groups import compact_public_projection
    compact_public_projection(projected)
    from app.services.authoring_form_assembler import render_confirmed_draft
    from app.services.authoring_light import is_light
    if is_light(state):
        from app.services.authoring_runtime_bridge import project_bridge
        result['runtime_bridge'] = project_bridge(row, current, conn=conn, user_id=user_id, is_admin=is_admin)
    result.update(form=form, questionnaire=projected, confirmed_body=render_confirmed_draft(form['name'], projected['sections']), authoring_checkpoint=current,
                  authoring_checkpoints=checkpoints, assist={})
    return result


def _question_metadata_hash(form):
    from app.services.authoring_questions import digest
    return digest({k: form.get(k) for k in ('name', 'processing', 'record_variant', 'focus_scope_label', 'assets', 'basis_file_ids')})


def _effective_question_shape(row, projected):
    if projected.get('authoring_profile') and not projected.get('optional_shape_valid'):
        return None
    return row['form_json'].get('author_shape')


def _question_row(conn, draft_id, user_id, expected_revision=None):
    row = _owned(conn, draft_id, user_id, for_update=True)
    require_independent_entry(conn, row, row['form_json'])
    if not is_question_form(row):
        raise AuthoringFormError('questionnaire_flow_required')
    if row['state'] == 'archived':
        raise AuthoringFormError('form_archived', 409)
    if expected_revision is not None and row['revision'] != expected_revision:
        raise AuthoringFormError('form_revision_conflict', 409)
    return row


def _validated_question_state(data):
    from pydantic import ValidationError
    from app.schemas.authoring_questions import QuestionnaireState
    try:
        return QuestionnaireState.model_validate(data).model_dump()
    except ValidationError as exc:
        # Never reflect host history (which may contain withdrawn excerpts) in
        # a validation error. Public DTO validation is separate from this state.
        raise AuthoringFormError('questionnaire_capacity_or_input_invalid') from exc


def _question_write(conn, row, form, *, user_id, is_admin):
    from app.services import authoring_questions as questions
    # Validate aggregate byte limits before any SQL mutation. Never trim history or the denominator.
    form['authoring_questions'] = _validated_question_state(form['authoring_questions'])
    trial_row = {**row, 'form_json': form}
    projected, _, _ = _question_projection(conn, trial_row, user_id=user_id, is_admin=is_admin, lock=True)
    now_valid = {q['question_id'] for q in projected['questions'] if q['status'] in questions.RESOLVED}
    existing_receipts = len(row['form_json']['authoring_questions']['confirmations'])
    if any(c['question_id'] not in now_valid and not c.get('scope_change')
           for c in form['authoring_questions']['confirmations'][existing_receipts:]):
        raise AuthoringFormError('questionnaire_source_or_dependency_changed', 409)
    old_state = row['form_json']['authoring_questions']
    from app.services import authoring_light as light
    if light.is_light(form['authoring_questions']):
        light_rows = projected['core_questions'] + projected['supplements']
        light_valid = {r['question_id'] for r in light_rows if r['status'] in questions.RESOLVED}
        for field in ('core_confirmations', 'supplement_confirmations'):
            before = old_state.get(field, [])
            for c in form['authoring_questions'][field][len(before):]:
                if c['question_id'] not in light_valid:
                    raise AuthoringFormError('questionnaire_source_or_dependency_changed', 409)
            invalid = {e.get('confirmation_id') for e in form['authoring_questions']['invalidations']}
            for c in before:
                if c['question_id'] not in light_valid and c['confirmation_id'] not in invalid:
                    form['authoring_questions']['invalidations'].append(dict(question_id=c['question_id'],
                        confirmation_id=c['confirmation_id'], at=_question_now(), revision=row['revision']+1,
                        reason='content_or_dependency_changed'))
    for group in form['authoring_questions'].get('group_confirmations', [])[len(old_state.get('group_confirmations', [])):]:
        if any(m['question_id'] not in now_valid for m in group['members']):
            raise AuthoringFormError('questionnaire_source_or_dependency_changed', 409)
    invalidated = {e.get('confirmation_id') for e in form['authoring_questions']['invalidations']}
    from app.services import authoring_question_groups as groups
    previous = groups.receipts(old_state) if groups.v2(old_state) else {c['question_id']: c for c in old_state['confirmations']}
    for qid, receipt in previous.items():
        if qid not in now_valid and receipt['confirmation_id'] not in invalidated and not receipt.get('scope_change'):
            form['authoring_questions']['invalidations'].append(dict(question_id=qid,
                confirmation_id=receipt['confirmation_id'], at=_question_now(), revision=row['revision'] + 1,
                group_confirmation_id=receipt.get('group_confirmation_id'), reason='content_or_dependency_changed'))
    form['authoring_questions'] = _validated_question_state(form['authoring_questions'])
    form.update(projected['sections'])
    from pydantic import ValidationError
    try:
        parsed = parse_form(form)
    except ValidationError as exc:
        raise AuthoringFormError('questionnaire_body_capacity_exceeded') from exc
    saved = fetch_one(conn, '''UPDATE authoring_form_drafts SET form_json=%s,
        revision=revision+1,state='editing',updated_at=now()
        WHERE form_draft_id=%s AND owner_user_id=%s AND revision=%s AND state<>'archived' RETURNING *''',
        (Jsonb(parsed.model_dump()), row['form_draft_id'], user_id, row['revision']))
    if not saved:
        raise AuthoringFormError('form_revision_conflict', 409)
    return question_project(conn, saved, user_id=user_id, is_admin=is_admin)


def _question_now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


def _question_request_seen(row, request_id, action, payload_hash):
    state = row['form_json']['authoring_questions']
    receipt = state['edit_receipts'].get(request_id)
    candidates = ([('edit', receipt)] if receipt else [])
    candidates += [('confirm:' + c['question_id'], c) for c in state['confirmations'] if c['request_id'] == request_id]
    candidates += [('confirm:' + c['question_id'], c) for c in state.get('core_confirmations', []) + state.get('supplement_confirmations', []) if c['request_id'] == request_id]
    candidates += [('group:' + c['group_id'], c) for c in state.get('group_confirmations', []) if c['request_id'] == request_id]
    candidates += [('complete', c) for c in (row.get('generation_json') or {}).get('authoring_checkpoints', []) if c['request_id'] == request_id]
    if any(kind != action or c['payload_hash'] != payload_hash for kind, c in candidates):
        raise AuthoringFormError('questionnaire_idempotency_conflict', 409)
    return bool(candidates)


def update_question_form(conn, row, *, expected_revision, form, user_id, is_admin,
                         request_id, edits, preview_run_id=None):
    from app.services import authoring_questions as questions
    from app.schemas.authoring_questions import RegisteredItem
    from app.services import authoring_question_groups as groups
    from app.services import authoring_light as light
    if row['state'] == 'archived':
        raise AuthoringFormError('form_archived', 409)
    old = row['form_json']
    incoming = form.model_dump()
    if form.mode != 'ability' or not incoming.get('authoring_questions'):
        raise AuthoringFormError('questionnaire_marker_required')
    # Exact replay is checked before CAS; it reports the current state, never revives a receipt.
    edits = [e.model_dump() if hasattr(e, 'model_dump') else e for e in (edits or [])]
    payload_hash = questions.digest(dict(expected_revision=expected_revision, form=incoming, edits=edits,
        **({'preview_run_id': preview_run_id} if preview_run_id is not None else {})))
    state = deepcopy(old['authoring_questions'])
    if request_id and _question_request_seen(row, request_id, 'edit', payload_hash):
        return question_project(conn, row, user_id=user_id, is_admin=is_admin)
    marker = {k: old['authoring_questions'][k] for k in ('schema_version', 'original_requirement')}
    if incoming['authoring_questions'] != marker:
        raise AuthoringFormError('questionnaire_host_fields_readonly')
    if row['revision'] != expected_revision:
        raise AuthoringFormError('form_revision_conflict', 409)
    if edits and not request_id:
        raise AuthoringFormError('questionnaire_request_id_required')
    if preview_run_id is not None:
        from app.services.authoring_runtime_bridge import VERSION
        if not light.is_light(state) or edits or not any(g.get('bridge_version')==VERSION for g in (row.get('generation_json') or {}).get('generations', [])):
            raise AuthoringFormError('questionnaire_runtime_not_open', 409)
        public=question_project(conn,row,user_id=user_id,is_admin=is_admin)['form']
        if incoming!=public:
            raise AuthoringFormError('form_source_changed',409)
        return _attach_preview(conn,row,form=parse_form(row['form_json']),run_id=preview_run_id,user_id=user_id,
            expected_revision=expected_revision,is_admin=is_admin)
    live, live_sources, _ = _question_projection(conn, row, user_id=user_id, is_admin=is_admin)
    for key in questions.BODY_KEYS + ('body', 'decision', 'questions', 'decision_confirmation',
        'decision_chapter_reviews', 'author_shape', 'author_shape_confirmation', 'batch_report',
        'operation', 'asset_operations', 'show_normal_items'):
        if incoming.get(key) != old.get(key) and not (key in questions.BODY_KEYS and incoming.get(key) == live['sections'][key]):
            raise AuthoringFormError('questionnaire_host_fields_readonly')
    next_form = {**deepcopy(old), **{k: incoming[k] for k in ('name', 'processing', 'record_variant',
        'focus_scope_label', 'assets', 'basis_file_ids') if k in incoming}}
    if next_form['processing'] != old['processing'] and not light.is_light(state):
        # This is a change of task material, not a display-title edit. Keep the
        # old receipts, but require explicit rechecking against the new scope.
        state['invalidations'] += [dict(question_id=c['question_id'], confirmation_id=c['confirmation_id'],
            reason='task_material_changed', revision=row['revision'] + 1, at=_question_now()) for c in state['confirmations']]
        state['invalidations'] += [dict(question_id=qid, confirmation_id=c['confirmation_id'], reason='task_material_changed',
            revision=row['revision'] + 1, at=_question_now()) for qid, c in groups.receipts(state).items() if c.get('group_confirmation_id')]
    try:
        registration_ids = {}
        for index, edit in enumerate(edits):
            action = edit['action']
            if action == 'upgrade_light':
                if light.is_light(state):
                    raise questions.QuestionError('questionnaire_already_light')
                if not groups.v2(state):
                    groups.migrate_legacy_scopes(str(row['form_draft_id']), state, live_sources)
                state['schema_version'] = 'authoring_questions/v3'
                # Keep every original answer and receipt. Mixed legacy prose is
                # not silently split into an approved business/platform policy.
                # Seed a candidate, without treating upgrade as a scope edit.
                state['core_answers']['C1'] = {**deepcopy(light.DEFAULTS['C1']), 'aspects':
                    [dict(id=i['id'], label=i['label']) for i in state['items'] if i['kind'] == 'aspect']}
                current_questions = {r['question_id']: r for r in questions.manifest(str(row['form_draft_id']), state)}
                for qid, c in groups.receipts(old['authoring_questions']).items():
                    question = current_questions.get(qid)
                    reason = None
                    if question and question['template_id'] in light.PURE_PLATFORM:
                        reason = 'light_profile_platform_readonly'
                    elif question and question['template_id'] in light.MIXED:
                        reason = 'light_profile_requires_business_readback'
                    elif question:
                        try:
                            light.guard_advanced(state, question, questions.answer_for(state, qid))
                        except questions.QuestionError:
                            reason = 'light_profile_core_conflict'
                    if reason:
                        state['invalidations'].append(dict(question_id=qid, confirmation_id=c['confirmation_id'],
                            reason=reason, at=_question_now(), revision=row['revision']+1))
            elif action in {'core_answer', 'supplement', 'light_material'}:
                if not light.is_light(state):
                    raise questions.QuestionError('questionnaire_light_required')
                if action == 'core_answer':
                    if not edit.get('core_answer'):
                        raise questions.QuestionError('questionnaire_light_answer_invalid')
                    light.save_core(state, edit['core_answer'])
                elif action == 'supplement':
                    if not edit.get('topic') or edit['text'] is None:
                        raise questions.QuestionError('questionnaire_light_supplement_invalid')
                    state['supplements'][edit['topic']] = edit['text']
                else:
                    if edit['text'] not in {'', 'record', 'report', 'prescription', 'other'}:
                        raise questions.QuestionError('questionnaire_light_material_invalid')
                    state['light_material'] = edit['text']
            elif action == 'upgrade_groups':
                if groups.v2(state):
                    raise questions.QuestionError('questionnaire_already_grouped')
                groups.migrate_legacy_scopes(str(row['form_draft_id']), state, live_sources)
                state['schema_version'] = 'authoring_questions/v2'
                state['legacy_confirmation_receipt_count'] = len(state['confirmations'])
                # Historical leaf receipts remain direct. No group action is invented.
            elif action == 'register_items':
                if not groups.v2(state) or not edit['registration_rows']:
                    raise questions.QuestionError('questionnaire_groups_required')
                rows = edit['registration_rows']
                if light.is_light(state) and any(r['kind'] == 'aspect' for r in rows):
                    raise questions.QuestionError('questionnaire_light_scope_at_core')
                if len({r['id'] for r in rows}) != len(rows) or any(r['id'] in {i['id'] for i in state['items']} for r in rows):
                    raise questions.QuestionError('questionnaire_duplicate_item')
                ids = {r['id']: questions.stable_id(str(row['form_draft_id']), 'registration', [request_id, str(index), r['id']]) for r in rows}
                registration_ids.update(ids)
                for registration in rows:
                    item = RegisteredItem.model_validate({k: v for k, v in registration.items() if k != 'scope'}).model_dump()
                    item['id'] = ids[item['id']]
                    for key in ('aspect_ids', 'scenario_ids', 'field_ids', 'related_ids'):
                        item[key] = [ids.get(value, value) for value in item[key]]
                    state['items'].append(item)
                    groups.set_scope(state, item, registration['scope'])
            elif action == 'set_item_scope':
                item = next((i for i in state['items'] if i['id'] == edit['item_id']), None)
                if not groups.v2(state) or not item or not edit['registration_scope']:
                    raise questions.QuestionError('questionnaire_item_required')
                groups.set_scope(state, item, edit['registration_scope'])
            elif action == 'request_item_update':
                registration = edit['registration_row']
                item = next((i for i in state['items'] if registration and i['id'] == registration['id']), None)
                if light.is_light(state) and item and item['kind'] == 'aspect':
                    raise questions.QuestionError('questionnaire_light_scope_at_core')
                if not groups.v2(state) or not item or item['kind'] != registration['kind'] or not edit['reason'].strip():
                    raise questions.QuestionError('questionnaire_scope_reason_required')
                if any(r['item_id'] == item['id'] and not r.get('confirmed') for r in state['scope_requests']):
                    raise questions.QuestionError('questionnaire_scope_reason_required')
                proposed = RegisteredItem.model_validate({k: v for k, v in registration.items() if k != 'scope'}).model_dump()
                for key in ('aspect_ids', 'scenario_ids', 'field_ids', 'related_ids'):
                    proposed[key] = [registration_ids.get(value, value) for value in proposed[key]]
                trial = deepcopy(state)
                trial['items'] = [proposed if i['id'] == item['id'] else i for i in trial['items']]
                questions.validate_items(trial)
                groups.set_scope(trial, proposed, registration['scope'])
                state['scope_requests'].append(dict(id=str(uuid4()), item_id=item['id'], reason=edit['reason'], confirmed=False,
                    proposed_item=proposed, proposed_scope=registration['scope']))
            elif action == 'save_group':
                if light.is_light(state):
                    for d in edit['decisions']:
                        if d['template_id'] in light.PURE_PLATFORM:
                            raise questions.QuestionError('questionnaire_platform_readonly')
                        if d['template_id'] == 'G1.aspects':
                            raise questions.QuestionError('questionnaire_light_scope_at_core')
                groups.save_group(str(row['form_draft_id']), state, edit)
            elif action == 'add_item':
                if light.is_light(state) and edit['kind'] == 'aspect':
                    raise questions.QuestionError('questionnaire_light_scope_at_core')
                if not edit['kind'] or not edit['label']:
                    raise questions.QuestionError('questionnaire_item_required')
                item_id = questions.stable_id(str(row['form_draft_id']), 'registration', [request_id, str(index)])
                item = RegisteredItem(id=item_id, kind=edit['kind'], label=edit['label'], roles=edit['roles'],
                    **{k: edit[k] for k in ('aspect_ids', 'scenario_ids', 'field_ids', 'related_ids')}).model_dump()
                state['items'].append(item)
                if groups.v2(state) and edit['registration_scope']:
                    groups.set_scope(state, item, edit['registration_scope'])
            elif action in {'rename_item', 'request_remove'}:
                item = next((i for i in state['items'] if i['id'] == edit['item_id']), None)
                if not item:
                    raise questions.QuestionError('questionnaire_item_not_found')
                if light.is_light(state) and item['kind'] == 'aspect':
                    raise questions.QuestionError('questionnaire_light_scope_at_core')
                if action == 'rename_item':
                    if not edit['label']:
                        raise questions.QuestionError('questionnaire_item_required')
                    item['label'] = edit['label']
                else:
                    if not edit['reason'].strip() or any(r['item_id'] == item['id'] and not r.get('confirmed') for r in state['scope_requests']):
                        raise questions.QuestionError('questionnaire_scope_reason_required')
                    state['scope_requests'].append(dict(id=str(uuid4()), item_id=item['id'], reason=edit['reason'], confirmed=False))
            elif action == 'answer':
                current_questions = questions.manifest(str(row['form_draft_id']), state)
                current_question = next((q for q in current_questions if q['question_id'] == edit['question_id']), None)
                if not current_question or edit['answer'] is None:
                    raise questions.QuestionError('questionnaire_question_not_found')
                if light.is_light(state):
                    light.guard_advanced(state, current_question, edit['answer'])
                if (any(c['question_id'] == edit['question_id'] for c in state['confirmations'])
                        and questions.answer_digest(questions.answer_for(state, edit['question_id'])) != questions.answer_digest(edit['answer'])):
                    # Free prose may refer to another paragraph without a machine-readable edge.
                    # Recheck this aspect conservatively, retaining unrelated aspects and task answers.
                    affected = set(next(q['affected_question_ids'] for q in questions.projection(str(row['form_draft_id']), state)['questions']
                        if q['question_id'] == edit['question_id']))
                    for c in state['confirmations']:
                        if c['question_id'] in affected:
                            state['invalidations'].append(dict(question_id=c['question_id'], confirmation_id=c['confirmation_id'],
                                reason='related_prose_changed', revision=row['revision'] + 1, at=_question_now()))
                state['answers'][edit['question_id']] = edit['answer']
                if groups.v2(state):
                    qid = edit['question_id']
                    old_binding = state['resolution_bindings'].get(qid, {})
                    latest_direct = next((c for c in reversed(state['confirmations']) if c['question_id'] == qid), None)
                    state['resolution_bindings'][qid] = dict(resolution_kind='direct',
                        confirmation_id=latest_direct['confirmation_id'] if latest_direct else None)
                    for group_draft in state['group_drafts'].values():
                        group_draft['members'] = [m for m in group_draft['members'] if m['question_id'] != qid]
                    prior_deps = state['direct_dependencies'].get(qid, {})
                    if prior_deps and (prior_deps.get('complete') != edit['dependencies_complete'] or prior_deps.get('decision_ids') != edit['dependency_decision_ids']):
                        if latest_direct:
                            state['invalidations'].append(dict(question_id=qid, confirmation_id=latest_direct['confirmation_id'],
                                reason='declared_dependencies_changed', revision=row['revision'] + 1, at=_question_now()))
                    state['direct_dependencies'][qid] = {**prior_deps, 'complete': edit['dependencies_complete'],
                        'decision_ids': edit['dependency_decision_ids']}
                    if state['direct_impacts'].get(qid, []) != edit['impact_cases'] and latest_direct:
                        state['invalidations'].append(dict(question_id=qid, confirmation_id=latest_direct['confirmation_id'],
                            reason='impact_cases_changed', revision=row['revision'] + 1, at=_question_now()))
                    state['direct_impacts'][qid] = edit['impact_cases']
            elif action in {'add_question', 'source_ambiguity'}:
                if not edit['label'] or not edit['related_ids']:
                    raise questions.QuestionError('questionnaire_custom_binding_required')
                if any(i not in {x['id'] for x in state['items']} for i in edit['related_ids']):
                    raise questions.QuestionError('questionnaire_dangling_binding')
                state['custom_questions'].append(dict(id=str(uuid4()), label=edit['label'],
                    bindings=edit['related_ids'], trigger='author_added' if action == 'add_question' else 'source_ambiguity'))
            elif action == 'requirement':
                if edit['text'] is None:
                    raise questions.QuestionError('questionnaire_requirement_required')
                state['original_requirement'] = edit['text']
        questions.validate_items(state)
        questions.manifest(str(row['form_draft_id']), state)
        if groups.v2(state):
            old_decisions = old['authoring_questions'].get('shared_decisions', {})
            changed = {did for did, d in state['shared_decisions'].items() if did in old_decisions and d != old_decisions[did]}
            if changed:
                old_projection = questions.projection(str(row['form_draft_id']), old['authoring_questions'])
                old_receipts = groups.receipts(old['authoring_questions'])
                affected = set().union(*(set(r['affected_question_ids']) for r in old_projection['questions']
                    if old_receipts.get(r['question_id'], {}).get('decision_id') in changed))
                for qid in affected:
                    if qid in old_receipts:
                        state['invalidations'].append(dict(question_id=qid, confirmation_id=old_receipts[qid]['confirmation_id'],
                            reason='related_prose_changed', revision=row['revision'] + 1, at=_question_now()))
    except questions.QuestionError as exc:
        _question_error(exc)
    if request_id:
        state['edit_receipts'][request_id] = dict(payload_hash=payload_hash, revision=row['revision']+1, registration_ids=registration_ids)
    next_form['authoring_questions'] = _validated_question_state(state)
    # Only these reference fields changed; persisted body is validated after
    # rebuilding from current receipts in _question_write.
    validate_file_references(conn, form, user_id=user_id, is_admin=is_admin)
    return _question_write(conn, row, next_form, user_id=user_id, is_admin=is_admin)


def _confirm_question_state(row, projected, state, qid, payload, *, user_id, internal_output=False):
    from app.services import authoring_questions as questions
    from app.services import authoring_light as light
    if light.is_light(state):
        try:
            if light.confirm(state, projected, qid, payload, user_id=user_id, now=_question_now(), revision=row['revision']):
                return
        except questions.QuestionError as exc:
            _question_error(exc)
    q = next((q for q in projected['questions'] if q['question_id'] == qid), None)
    if not q:
        raise AuthoringFormError('questionnaire_question_not_found', 404)
    if q['template_id'] in questions.OUTPUT and not internal_output and not light.is_light(state):
        raise AuthoringFormError('questionnaire_confirm_at_shape')
    for key in ('answer_hash', 'readback_hash', 'source_hash', 'target_before_hash'):
        if payload[key] != q[key]:
            raise AuthoringFormError('questionnaire_readback_changed', 409)
    answer = q['answer']
    if q['template_id'].startswith('scope.'):
        if payload['disposition'] != 'scope_change':
            raise AuthoringFormError('questionnaire_scope_confirmation_required')
        change = next(r for r in state['scope_requests'] if 'scope.' + r['id'] == q['template_id'])
        target = change['item_id']
        if change.get('proposed_item'):
            from app.services import authoring_question_groups as groups
            old_item = next(i for i in state['items'] if i['id'] == target)
            state['items'] = [deepcopy(change['proposed_item']) if i['id'] == target else i for i in state['items']]
            groups.set_scope(state, change['proposed_item'], change['proposed_scope'])
            state['scope_change_history'].append(dict(before=old_item, after=deepcopy(change['proposed_item']),
                reason=change['reason'], confirmed_by=user_id, confirmed_at=_question_now()))
            change['confirmed'] = True
            # Scope receipts use the same append-only path, without deleting the item.
            target = None
        # Dependants remain explicit. They must be removed first, never silently pruned.
        if target and any(target in i['aspect_ids'] + i['scenario_ids'] + i['field_ids'] + i['related_ids']
               for i in state['items'] if i['id'] != target):
            raise AuthoringFormError('questionnaire_scope_dependants_remain')
        if target and target in {i['id'] for i in state['items'] if i['kind'] == 'aspect'} and sum(i['kind'] == 'aspect' for i in state['items']) < 2:
            raise AuthoringFormError('questionnaire_aspect_required')
        if target:
            item = next(i for i in state['items'] if i['id'] == target)
            state['items'] = [i for i in state['items'] if i['id'] != target]
            state['retired_items'].append(dict(item=item, reason=change['reason'], confirmed_by=user_id, confirmed_at=_question_now()))
        for custom in state['custom_questions']:
            if target in custom['bindings']:
                custom.update(retired=True, reason=change['reason'], confirmed_by=user_id, confirmed_at=_question_now())
        change['confirmed'] = True
    else:
        if payload['disposition'] != answer['requested_disposition']:
            raise AuthoringFormError('questionnaire_disposition_changed', 409)
        try:
            from app.services import authoring_question_groups as groups
            if light.is_light(state):
                light.guard_advanced(state, q, answer)
            if groups.v2(state):
                groups.validate_registration_applicability(state, q, answer)
                groups.validate_impact(q['template_id'], answer, state.get('direct_impacts', {}).get(qid, []))
                if any(not ref for ref in q['dependencies'].values()):
                    raise questions.QuestionError('questionnaire_reference_stale', question_ids=[qid])
            validation_questions = [{**r, 'answer': questions.answer_for(state, r['question_id'])} for r in projected['questions']]
            questions.validate_answer(q, answer, validation_questions)
        except questions.QuestionError as exc:
            _question_error(exc)
        if answer['requested_disposition'] == 'source' and q.get('source_invalid'):
            raise AuthoringFormError('questionnaire_source_changed', 409)
        if q['template_id'] == 'G1.aspects' and not any(i['kind'] == 'aspect' for i in state['items']):
            raise AuthoringFormError('questionnaire_aspect_required')
    disposition = payload['disposition']
    status = 'confirmed_not_applicable' if disposition == 'not_applicable' else ('confirmed_source' if disposition == 'source' or any(s['kind'] == 'source_text' for s in answer['sources']) else 'confirmed_author')
    text = questions.adopted_text(answer, disposition, state.get('direct_impacts', {}).get(qid))
    if q['destination'] in {'output_shape', 'authoring_only'} or disposition == 'scope_change':
        text = ''
    confirmation_id = str(uuid4())
    from app.services import authoring_question_groups as groups
    if groups.v2(state):
        last = groups.receipts(state)
        validity = {r['question_id']: r['status'] in questions.RESOLVED for r in projected['questions']}
        deps = state['direct_dependencies'].get(qid, {})
        bindings = {}
        for did in deps.get('decision_ids', []):
            decision = state['shared_decisions'].get(did)
            refs = [c['confirmation_id'] for key, c in last.items() if validity.get(key) and c.get('decision_id') == did]
            if not decision or not refs:
                raise AuthoringFormError('questionnaire_reference_stale')
            bindings[did] = dict(content_revision=decision['content_revision'], receipt_refs=refs)
        if qid in state['direct_dependencies']:
            state['direct_dependencies'][qid]['bindings'] = bindings
        state['resolution_bindings'][qid] = dict(resolution_kind='direct', confirmation_id=confirmation_id)
    state['confirmations'].append(dict(confirmation_id=confirmation_id, question_id=qid, fingerprint=q['fingerprint'],
        prompt_version=q['prompt_version'], answer_hash=q['answer_hash'], readback_hash=q['readback_hash'],
        source_hash=q['source_hash'], target_before_hash=q['target_before_hash'], target_binding=q['target_binding'],
        dependencies=q['dependencies'], answer=deepcopy(answer), adopted_text=text, status=status,
        readback=q['readback'], confirmed_by=user_id, confirmed_at=_question_now(), request_id=payload['request_id'],
        scope_change=disposition == 'scope_change',
        **({'impact_cases': deepcopy(state.get('direct_impacts', {}).get(qid, [])),
            'member_scope_hash': questions.digest(groups.member_scope(state, q)),
            'decision_dependencies': deepcopy(state.get('direct_dependencies', {}).get(qid, {}).get('bindings', {})),
            'dependencies_complete': state.get('direct_dependencies', {}).get(qid, {}).get('complete', False)} if groups.v2(state) else {}),
        author_statements={k: answer[k] for k in ('scope', 'premise', 'reason', 'impact', 'responsibility', 'empty_inventory_reason')},
        source_revision=row['revision'], payload_hash=questions.digest(payload)))


def confirm_question(conn, *, form_draft_id, question_id, payload, user_id, is_admin=False):
    from app.services import authoring_questions as questions
    row = _question_row(conn, form_draft_id, user_id)
    state = deepcopy(row['form_json']['authoring_questions'])
    if _question_request_seen(row, payload['request_id'], 'confirm:' + question_id, questions.digest(payload)):
        return question_project(conn, row, user_id=user_id, is_admin=is_admin)
    if row['revision'] != payload['expected_revision']:
        raise AuthoringFormError('form_revision_conflict', 409)
    projected, sources, _ = _question_projection(conn, row, user_id=user_id, is_admin=is_admin, lock=True)
    q = next((q for q in projected['questions'] if q['question_id'] == question_id), None)
    if q and any(s['kind'] == 'source_text' and not sources.get(questions.digest(s)) for s in q['answer']['sources']):
        raise AuthoringFormError('questionnaire_source_changed', 409)
    _confirm_question_state(row, projected, state, question_id, payload, user_id=user_id)
    form = {**deepcopy(row['form_json']), 'authoring_questions': state}
    return _question_write(conn, row, form, user_id=user_id, is_admin=is_admin)


def _confirm_group_state(row, projected, state, group_id, payload, sources, *, user_id, internal_output=False):
    from app.services import authoring_questions as questions, authoring_question_groups as groups
    from app.services import authoring_light as light
    group = next((g for g in projected.get('groups', []) if g['group_id'] == group_id), None)
    if not group:
        raise AuthoringFormError('questionnaire_group_not_found', 404)
    if group_id == 'G8.shape' and not internal_output and not light.is_light(state):
        raise AuthoringFormError('questionnaire_confirm_at_shape')
    try:
        if light.is_light(state):
            for member in group['members']:
                question = next(r for r in projected['questions'] if r['question_id'] == member['question_id'])
                light.guard_advanced(state, question, state['shared_decisions'][member['decision_id']]['answer'])
        groups.validate_group(state, projected, group, payload, sources)
        return groups.confirm_state(state, projected, group, payload, confirmation_id=str(uuid4()),
            user_id=user_id, now=_question_now(), revision=row['revision'])
    except questions.QuestionError as exc:
        _question_error(exc)


def confirm_question_group(conn, *, form_draft_id, group_id, payload, user_id, is_admin=False):
    from app.services import authoring_questions as questions
    row = _question_row(conn, form_draft_id, user_id)
    if _question_request_seen(row, payload['request_id'], 'group:' + group_id, questions.digest(payload)):
        return question_project(conn, row, user_id=user_id, is_admin=is_admin)
    if row['revision'] != payload['expected_revision']:
        raise AuthoringFormError('form_revision_conflict', 409)
    projected, sources, _ = _question_projection(conn, row, user_id=user_id, is_admin=is_admin, lock=True)
    state = deepcopy(row['form_json']['authoring_questions'])
    _confirm_group_state(row, projected, state, group_id, payload, sources, user_id=user_id)
    return _question_write(conn, row, {**deepcopy(row['form_json']), 'authoring_questions': state}, user_id=user_id, is_admin=is_admin)


def confirm_question_shape(conn, *, form_draft_id, expected_revision, shape, user_id, is_admin=False, group_confirmation=None):
    from app.schemas.author_shape import AuthorShape, ShapeConfirmation, shape_hash, output_hash
    from app.services import authoring_questions as questions
    from app.services import authoring_question_groups as groups
    from app.services import authoring_light as light
    row = _question_row(conn, form_draft_id, user_id)
    grouped = groups.v2(row['form_json']['authoring_questions'])
    shape_payload = {**(group_confirmation or {}), 'shape': shape}
    if grouped and group_confirmation:
        if group_confirmation['expected_revision'] != expected_revision:
            raise AuthoringFormError('questionnaire_readback_changed', 409)
        if _question_request_seen(row, group_confirmation['request_id'], 'group:G8.shape', questions.digest(shape_payload)):
            return question_project(conn, row, user_id=user_id, is_admin=is_admin)
    if row['revision'] != expected_revision:
        raise AuthoringFormError('form_revision_conflict', 409)
    if grouped and not group_confirmation and not light.is_light(row['form_json']['authoring_questions']):
        raise AuthoringFormError('questionnaire_output_readback_required')
    import json
    try:
        raw = json.dumps(shape, ensure_ascii=False)
        size = len(raw.encode('utf-8'))
    except UnicodeEncodeError as exc:
        raise AuthoringFormError('questionnaire_input_invalid') from exc
    if '\\u0000' in raw or size > 1048576:
        raise AuthoringFormError('questionnaire_input_invalid')
    # show must be an explicit author choice, not a schema default.
    if 'show' not in shape:
        raise AuthoringFormError('questionnaire_shape_show_required')
    shape = AuthorShape.model_validate(shape)
    state = deepcopy(row['form_json']['authoring_questions'])
    projected, sources, _ = _question_projection(conn, row, user_id=user_id, is_admin=is_admin, lock=True)
    if light.is_light(state):
        words = next(r for r in projected['core_questions'] if r['key']=='C10')
        if words['status'] not in questions.RESOLVED:
            raise AuthoringFormError('questionnaire_labels_unconfirmed')
        labels = {x['word'] for x in words['confirmation']['core_answer']['labels']}
        chosen = (shape.conclusion.options if shape.conclusion else []) + [v for f in shape.fields for v in f.options]
        if any(v not in labels for v in chosen):
            raise AuthoringFormError('questionnaire_shape_business_labels_changed')
        # Optional presentation adoption does not approve any business answer.
        form = {**deepcopy(row['form_json']), 'author_shape': shape.model_dump()}
        form['author_shape_confirmation'] = ShapeConfirmation(shape_hash=shape_hash(shape),
            output_hash=output_hash(projected['sections']['output'])).model_dump()
        return _question_write(conn, row, form, user_id=user_id, is_admin=is_admin)
    label_questions = [q for q in projected['questions'] if q['template_id'] == 'G8.labels']
    if not label_questions or any(q['status'] not in questions.RESOLVED for q in label_questions):
        raise AuthoringFormError('questionnaire_labels_unconfirmed')
    labels = set(v for q in label_questions for v in questions.answer_for(state, q['question_id'])['labels'])
    chosen = (shape.conclusion.options if shape.conclusion else []) + [v for f in shape.fields for v in f.options]
    if any(v not in labels for v in chosen):
        raise AuthoringFormError('questionnaire_shape_business_labels_changed')
    if grouped:
        group = next(g for g in projected['groups'] if g['group_id'] == 'G8.shape')
        if {m['question_id'] for m in group['members']} != {q['question_id'] for q in projected['questions'] if q['template_id'] in questions.OUTPUT}:
            raise AuthoringFormError('questionnaire_output_readback_required')
        record = _confirm_group_state(row, projected, state, 'G8.shape', group_confirmation, sources, user_id=user_id, internal_output=True)
        record['payload_hash'] = questions.digest(shape_payload)
    for q in ([] if grouped else projected['questions']):
        if q['template_id'] not in questions.OUTPUT:
            continue
        if any(s['kind'] == 'source_text' and not sources.get(questions.digest(s)) for s in q['answer']['sources']):
            raise AuthoringFormError('questionnaire_source_changed', 409)
        payload = {k: q[k] for k in ('answer_hash', 'readback_hash', 'source_hash', 'target_before_hash')}
        payload.update(request_id='shape.' + str(uuid4()), expected_revision=expected_revision,
                       disposition=q['answer']['requested_disposition'])
        _confirm_question_state(row, projected, state, q['question_id'], payload, user_id=user_id, internal_output=True)
    output_ids = {q['question_id'] for q in projected['questions'] if q['template_id'] in questions.OUTPUT | {'G8.labels'}}
    last = groups.receipts(state) if grouped else {c['question_id']: c for c in state['confirmations']}
    state['shape_receipt'] = dict(confirmed_by=user_id, confirmed_at=_question_now(),
        shape_hash=shape_hash(shape), output_decisions={qid: c['confirmation_id'] for qid, c in last.items() if qid in output_ids})
    form = {**deepcopy(row['form_json']), 'authoring_questions': state, 'author_shape': shape.model_dump()}
    # Hash the effective output, not stale cached prose.
    next_projected = questions.projection(form_draft_id, state, sources)
    form['author_shape_confirmation'] = ShapeConfirmation(shape_hash=shape_hash(shape),
        output_hash=output_hash(next_projected['sections']['output'])).model_dump()
    return _question_write(conn, row, form, user_id=user_id, is_admin=is_admin)


def complete_question_form(conn, *, form_draft_id, payload, user_id, is_admin=False):
    from app.services import authoring_questions as questions
    from app.services import authoring_light as light
    row = _question_row(conn, form_draft_id, user_id)
    data = deepcopy(row.get('generation_json') or {})
    data.setdefault('generations', [])
    from app.services.authoring_runtime_bridge import VERSION as BRIDGE_VERSION
    if any(g.get('bridge_version') != BRIDGE_VERSION or not g.get('generation_key') for g in data['generations']) or data.get('preserved_runtime'):
        raise AuthoringFormError('questionnaire_runtime_pointer_forbidden')
    checkpoints = data.setdefault('authoring_checkpoints', [])
    if _question_request_seen(row, payload['request_id'], 'complete', questions.digest(payload)):
        return question_project(conn, row, user_id=user_id, is_admin=is_admin)
    if row['revision'] != payload['expected_revision']:
        raise AuthoringFormError('form_revision_conflict', 409)
    projected, _, _ = _question_projection(conn, row, user_id=user_id, is_admin=is_admin, lock=True)
    if projected['readback_hash'] != payload['readback_hash']:
        raise AuthoringFormError('questionnaire_readback_changed', 409)
    if not projected['requirements_complete']:
        raise AuthoringFormError('questionnaire_incomplete', detail=dict(code='questionnaire_incomplete',
            question_ids=projected['unresolved_question_ids'],
            tables=[dict(family_id=g['family_id'], title=g['title'], question_ids=[r['question_id'] for r in projected['questions']
                if r.get('family_id') == g['family_id'] and r['question_id'] in projected['unresolved_question_ids']])
                for g in projected.get('groups', []) if g['unresolved_count'] or g['group_id'] == 'G8.shape' and not projected['shape_valid']],
            message=('请先确认输出要求，再保存完整草稿。' if projected.get('output_confirmation_required') else
                     '还有主要要求没确认，请核对后再保存。' if projected.get('authoring_profile') else
                     '仍有未核对的问题或输出样式，请按所属表补充。')))
    if not projected.get('authoring_profile') and any(row['form_json'][k] != projected['sections'][k] for k in questions.BODY_KEYS):
        raise AuthoringFormError('questionnaire_body_changed', 409)
    # The locked, source-checked projection and author readback are authoritative.
    # Optional source withdrawal can legitimately make the saved prose cache stale.
    frozen_form = {**deepcopy(row['form_json']), **deepcopy(projected['sections'])}
    from pydantic import ValidationError
    try:
        frozen_form = parse_form(frozen_form).model_dump()
    except ValidationError as exc:
        raise AuthoringFormError('questionnaire_body_capacity_exceeded') from exc
    from app.schemas.author_shape import confirmed_shape
    from app.services.authoring_form_assembler import render_confirmed_draft
    if not projected.get('authoring_profile') and not confirmed_shape(row['form_json'].get('author_shape'), row['form_json'].get('author_shape_confirmation'),
                           projected['sections']['output']):
        raise AuthoringFormError('questionnaire_shape_unconfirmed')
    bindings = {}
    for question in projected['questions']:
        if projected.get('authoring_profile') and question['status'] not in questions.RESOLVED:
            continue
        for source in questions.answer_for(row['form_json']['authoring_questions'], question['question_id'])['sources']:
            if source['kind'] == 'source_text':
                source_hash = questions.digest(source)
                bindings[source_hash] = {k: deepcopy(source[k]) for k in ('file_id', 'document_id', 'parse_run_id',
                    'document_ir_hash', 'item_id', 'item_hash', 'context_item_ids', 'context_hash')}
                bindings[source_hash].update(source_hash=source_hash, fragment_hash=questions.digest(source['fragment']),
                    original_text_hash=questions.digest(source['original_text']))
    checkpoint = dict(checkpoint_id=str(uuid4()), request_id=payload['request_id'],
        source_revision=row['revision'], skeleton_version=questions.SKELETON_VERSION,
        body=deepcopy(projected['sections']), output_shape_hash=questions.digest(_effective_question_shape(row, projected)),
        body_text=render_confirmed_draft(row['form_json']['name'], projected['sections']),
        output_shape=deepcopy(_effective_question_shape(row, projected)),
        question_outcomes=[dict(question_id=q['question_id'], status=q['status'],
            reason=questions.answer_for(row['form_json']['authoring_questions'], q['question_id'])['reason'],
            impact=questions.answer_for(row['form_json']['authoring_questions'], q['question_id'])['impact']) for q in projected['questions']],
        retired_items=deepcopy(row['form_json']['authoring_questions']['retired_items']),
        metadata_hash=_question_metadata_hash(row['form_json']),
        source_bindings=list(bindings.values()),
        created_by=user_id, created_at=_question_now(), payload_hash=questions.digest(payload),
        **{k: projected[k] for k in ('required_manifest_hash', 'confirmation_hash', 'body_hash')})
    if projected.get('authoring_profile'):
        checkpoint.update(authoring_profile=light.PROFILE, core_catalog_version=light.CATALOG,
            effective_policy_hash=projected['effective_policy_hash'],
            core_rules=[deepcopy(r['confirmation']) for r in projected['core_questions']],
            advanced_rules=light.freeze_advanced(row['form_json']['authoring_questions'], projected),
            supplements=[deepcopy(r['confirmation']) for r in projected['supplements'] if r['confirmation']],
            reference_bindings=[deepcopy(f) for f in light.method_sources(conn, row, user_id=user_id, is_admin=is_admin, lock=True).values()
                if f and f['file_id'] in light.used_files(light.effective_answer(row['form_json']['authoring_questions'], 'C3'))],
            **{k: deepcopy(projected[k]) for k in ('general_policy_binding', 'platform_policy_binding', 'template_responsibilities')})
        checkpoint['source_bindings'] += [dict(source_hash='method:' + f['file_id']) for f in checkpoint['reference_bindings']]
    if 'resolution_map' in projected:
        checkpoint['resolution_map'] = deepcopy(projected['resolution_map'])
        checkpoint['group_confirmation_refs'] = list(dict.fromkeys(r['resolution_ref'].split(':')[0]
            for r in projected['resolution_map'] if r['decision_id'] and r['resolution_ref']))
        checkpoint['decision_versions'] = {did: d['content_revision'] for did, d in projected['shared_decisions'].items()
            if any(r['decision_id'] == did for r in projected['resolution_map'])}
    checkpoints.append(checkpoint)
    # Bound the complete history as well; no implicit retention/truncation.
    if len(__import__('json').dumps(data, ensure_ascii=False).encode('utf-8')) > 16 * 1024 * 1024:
        raise AuthoringFormError('questionnaire_capacity_exceeded')
    saved = fetch_one(conn, 'UPDATE authoring_form_drafts SET generation_json=%s,form_json=%s,updated_at=now() WHERE form_draft_id=%s AND owner_user_id=%s RETURNING *',
        (Jsonb(data), Jsonb(frozen_form), form_draft_id, user_id))
    return question_project(conn, saved, user_id=user_id, is_admin=is_admin)
