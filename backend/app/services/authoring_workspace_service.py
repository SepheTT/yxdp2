"""Owner of authoring workspace state, requests, and the default working version."""
from copy import deepcopy
from uuid import uuid4

from fastapi import HTTPException
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from app.core.config import get_settings
from app.core.database import fetch_one
from app.services import authoring_form_service as forms
from app.services.authoring_workspace_adapters import ADAPTERS
from app.services.authoring_workspace_core import (
    active_self_edits, apply_edits, changed_mark_ids, checked_marks, confirmed_edits, edit_readback,
    plan_self_edit, preview_call, result_digest, self_edit_anchors, self_edit_readback_plan, verify_self_edit_text,
)
from app.services import skill_reference_scope_service as reference_scope
from app.services.skill_reference_scope_service import digest
from app.services import authoring_review_loop as review_loop

ACTIVE = ('pending', 'queued', 'running')
FOLLOW_UP = ('secondary', 'repeat')


def workspace_of(row):
    return (row.get('assist_json') or {}).get('workspace')


def require_workspace_writes():
    if not get_settings().feature_authoring_workspace_writes:
        raise forms.AuthoringFormError('workspace_writes_disabled', 503)


def _owned(conn, root_id, user_id, *, lock=False):
    row = forms._owned(conn, root_id, user_id, for_update=lock)
    ws = deepcopy(workspace_of(row))
    if not ws or ws['root_id'] != root_id:
        raise forms.AuthoringFormError('workspace_not_found', 404)
    if row['state'] == 'archived':
        raise forms.AuthoringFormError('form_archived', 409)
    return row, ws, ADAPTERS.get(ws['adapter_key'])


def require_adapter(adapter):
    if adapter is None:
        raise forms.AuthoringFormError('workspace_adapter_required', 409)
    return adapter


def _entry_routes():
    from app.services.authoring_workspace_adapters import ADAPTERS
    return {route for adapter in ADAPTERS.values() for route in getattr(adapter, 'ENTRY_ROUTES', ())}


def unbound_form(form):
    from app.schemas.authoring_form import AuthoringEntry, AuthoringFormInput
    if (not isinstance(form, AuthoringFormInput) or not form.authoring_entry
            or not form.authoring_entry.original_text.strip()):
        raise forms.AuthoringFormError('form_describe_text_empty')
    # Only an explicit author choice of route survives (e.g. 改做批量); identification honours it.
    route = form.authoring_entry.route if form.authoring_entry.route in _entry_routes() else None
    return AuthoringFormInput(name=form.name, basis_file_ids=form.basis_file_ids, assets=form.assets,
                              authoring_entry=AuthoringEntry(original_text=form.authoring_entry.original_text, route=route))


def _write(conn, row, ws, *, form=None):
    assist = {**(row.get('assist_json') or {}), 'workspace': ws}
    if form is not None:
        conn.execute('UPDATE authoring_form_drafts SET form_json=%s WHERE form_draft_id=%s',
                     (Jsonb(form.model_dump()), ws['root_id']))
    conn.execute('UPDATE authoring_form_drafts SET assist_json=%s, updated_at=now() WHERE form_draft_id=%s',
                 (Jsonb(assist), ws['root_id']))


def _expect(ws, expected):
    if ws['workspace_revision'] != expected:
        raise forms.AuthoringFormError('workspace_revision_conflict', 409)


def _resolve_material(conn, ws, adapter, material, *, user_id):
    from types import MappingProxyType

    resolver = getattr(adapter, 'resolve_workspace_material', None)
    if resolver:
        context = dict(root_id=ws['root_id'], adapter_materials=deepcopy(ws.get('adapter_materials') or {}))
        return resolver(conn, MappingProxyType(context), material, user_id=user_id)
    return adapter.resolve_material(conn, material, user_id=user_id)


def create_workspace(conn, *, create_request_id, adapter_key, form, user_id, is_admin=False):
    require_workspace_writes()
    adapter = ADAPTERS.get(adapter_key)
    if adapter_key is not None and adapter is None:
        raise forms.AuthoringFormError('workspace_entry_unsupported')
    if adapter:
        adapter.check_entry(is_admin=is_admin)
    seed = getattr(adapter, 'creation_seed', None) if adapter else None
    fields = seed(form) if seed else {}
    form = adapter.editable_form(form) if adapter else unbound_form(form)
    form_hash = digest([form.model_dump(), fields]) if fields else digest(form.model_dump())
    root = forms.create_form(conn, create_request_id=create_request_id, form=form,
        user_id=user_id, is_admin=is_admin, _workspace=dict(adapter_key=adapter_key, create_adapter_key=adapter_key,
            workspace_revision=0, create_digest=form_hash, materials={},
            shape=None, attempts={}, active_attempt_key=None, current=None, review_target=None, **fields))
    return forms.get_form(conn, form_draft_id=root['form_draft_id'], user_id=user_id, is_admin=is_admin)


def _save_run_fields(ws, adapter, fields, values):
    """The author's questions and the trial answers; neither resets the configuration or feedback."""
    from app.schemas.authoring_form import RunField, validate_run_fields
    from app.services import run_fields as asked
    if not getattr(adapter, 'RUN_FIELDS', False):
        raise forms.AuthoringFormError('workspace_run_fields_unsupported', 422)
    try:
        if fields is not None:
            parsed = validate_run_fields([RunField.model_validate(field) for field in fields])
            ws['run_fields'] = asked.assign_keys([field.model_dump() for field in parsed], ws.get('run_fields') or [])
        current = ws.get('run_fields') or []
        if values is None:
            # Earlier answers survive only where they still fit the edited questions.
            values = {key: value for key, value in (ws.get('run_values') or {}).items()
                      if any(field['key'] == key for field in current) and _fits(asked, current, key, value)}
        ws['run_values'] = asked.clean_values(current, values)
    except ValueError as exc:
        raise forms.AuthoringFormError('workspace_run_fields_invalid', 422) from exc


def _fits(asked, fields, key, value):
    try:
        asked.clean_values([field for field in fields if field['key'] == key], {key: value})
    except ValueError:
        return False
    return True


def _attempt_run_inputs(ws, adapter, purpose, previous):
    """(questions, answers) frozen into one trial; the questions are those its version declares."""
    from app.services import run_fields as asked
    if not getattr(adapter, 'RUN_FIELDS', False):
        return None
    if purpose in ('repeat', 'secondary'):
        # A repeat or second record answers exactly as the trial it follows.
        return previous.get('run_fields') or [], dict(previous.get('run_values') or {})
    fields = ws.get('run_fields') or []
    values = asked.clean_values(fields, ws.get('run_values'))
    if missing := asked.missing_required(fields, values):
        raise forms.AuthoringFormError('workspace_run_fields_missing', 422, detail={
            'code': 'workspace_run_fields_missing', 'fields': missing, 'message': '还没填：' + '、'.join(missing)})
    return fields, values


def _project_run_fields(ws, adapter):
    if not getattr(adapter, 'RUN_FIELDS', False):
        return {}
    fields = ws.get('run_fields') or []
    current = ws.get('current')
    trial = _attempt_for_run(ws, current['run_id']) if current else None
    return dict(run_fields=fields, run_values=ws.get('run_values') or {},
                run_fields_changed=bool(trial is not None and (trial.get('run_fields') or []) != fields))


def update_workspace(conn, *, root_id, user_id, is_admin=False, expected_workspace_revision, form=None,
                     shape=None, materials=None, marks=None, choices=None, feedback_run_id=None,
                     reference_delta=None, review_run_id=None, cancel_reserved_key=None, pending_input_file_ids=None,
                     report_blueprint=None, review_choice=None, recheck_choice=None, run_fields=None, run_values=None,
                     settled_run_questions=None):
    require_workspace_writes()
    row, ws, adapter = _owned(conn, root_id, user_id, lock=True)
    _expect(ws, expected_workspace_revision)
    from app.services import report_blueprint_workspace as reports
    if report_blueprint is not None:
        reports.save_outline(ws, report_blueprint)
    if any(value is not None for value in (shape, materials, marks, choices, reference_delta, review_run_id,
                                           cancel_reserved_key, feedback_run_id, review_choice, recheck_choice,
                                           run_fields, run_values, settled_run_questions)):
        require_adapter(adapter)
    if run_fields is not None or run_values is not None:
        _save_run_fields(ws, adapter, run_fields, run_values)
    if settled_run_questions is not None:
        if not getattr(adapter, 'RUN_FIELDS', False):
            raise forms.AuthoringFormError('workspace_run_fields_unsupported', 422)
        adapter.settle_run_questions(ws, set(settled_run_questions))
    if cancel_reserved_key is not None:
        attempt = ws['attempts'].get(cancel_reserved_key)
        if not attempt or cancel_reserved_key != ws['active_attempt_key'] or fetch_one(conn,
                'SELECT run_id FROM general_runs WHERE run_id=%s', (attempt['run_id'],)):
            raise forms.AuthoringFormError('workspace_reservation_changed', 409)
        attempt['cancelled'] = True
        ws['active_attempt_key'] = None
        ws['workspace_revision'] += 1
        _write(conn, row, ws)
        conn.commit()
        return forms.get_form(conn, form_draft_id=root_id, user_id=user_id, is_admin=is_admin)
    if ws['current'] and (form is not None or shape is not None):
        raise forms.AuthoringFormError('workspace_use_feedback', 409)
    review_ready = False
    if review_run_id:
        review_attempt = _attempt_for_run(ws, review_run_id)
        preview = _preview(conn, review_attempt, user_id=user_id, is_admin=is_admin)
        review_ready = _review_eligible(conn, ws, adapter, review_attempt, preview)
        if not review_ready:
            raise forms.AuthoringFormError('workspace_review_target_changed', 409)
    saved_form = forms.parse_form(row['form_json'])
    editable = (adapter.editable_form(form) if adapter else unbound_form(form)) if form is not None else saved_form
    forms.validate_file_references(conn, editable, user_id=user_id, is_admin=is_admin)
    if pending_input_file_ids is not None:
        from app.services.library_file_service import get_file_or_raise

        pending_files = list(dict.fromkeys(pending_input_file_ids))
        try:
            for file_id in pending_files:
                get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
        except ValueError as exc:
            raise forms.AuthoringFormError('form_file_not_accessible', 422) from exc
        ws['pending_input_file_ids'] = pending_files
    if materials is not None:
        # The server resolves the revision when first selected and rechecks it on later writes.
        ws['materials'] = {key: _resolve_material(conn, ws, adapter, value, user_id=user_id)
                           for key, value in materials.items() if value is not None}
    identified_by_description = getattr(adapter, 'REIDENTIFY_AFTER_DESCRIPTION_EDIT', False)
    description_changed = editable.authoring_entry.original_text != saved_form.authoring_entry.original_text
    reidentify = identified_by_description and description_changed
    if reidentify:
        editable = unbound_form(editable)
        ws['adapter_key'] = None
    if shape is not None and not reidentify:
        _, ws['shape'] = adapter.prepare_form(editable, shape)
    elif reidentify or (not identified_by_description and editable.model_dump() != saved_form.model_dump()):
        ws['shape'] = None
        if description_changed:
            ws.pop('chain_answers', None)
        if description_changed or not (ws.get('chain_answers') or (ws.get('identification') or {}).get('answer_separately')):
            ws.pop('identification', None)
        ws.pop('adapter_draft', None)
    # Some adapters keep the form they confirmed requirements against; a name saved
    # afterwards must reach it, or the next confirmation writes the old name back.
    if form is not None and isinstance(cached := (ws.get('adapter_draft') or {}).get('form'), dict):
        cached['name'] = editable.name
    if marks is not None or choices is not None or reference_delta is not None or review_choice is not None:
        self_choices = any(item.get('choice') == 'self' for item in (choices or []))
        if self_choices:
            fetch_one(conn, 'SELECT run_id FROM general_runs WHERE run_id=%s FOR SHARE', (feedback_run_id,))
        attempt, preview, units = _feedback_context(conn, ws, adapter, feedback_run_id, user_id=user_id, is_admin=is_admin)
        feedback = ws.setdefault('feedback', {}).setdefault(attempt['run_id'], {'marks': [], 'changes': []})
        stale = _stale_feedback(attempt['run_id'], units, feedback)
        if marks is not None:
            scope = getattr(adapter, 'feedback_scope', None)
            if scope:
                visible = scope(preview, units)
                hidden = {mark['mark_id'] for mark in feedback['marks'] if mark['unit_id'] not in visible}
                if any(mark['mark_id'] in hidden or mark['unit_id'] not in visible for mark in marks):
                    raise forms.AuthoringFormError('workspace_result_changed', 409)
            _save_marks(attempt['run_id'], units, feedback, marks, stale, object_scoped=bool(scope))
            stale = _stale_feedback(attempt['run_id'], units, feedback)
        if len(feedback['marks']) > 30 or any(not mark['text'].strip() for mark in feedback['marks']):
            raise forms.AuthoringFormError('workspace_mark_invalid')
        if choices is not None:
            base = _attempt_for_run(ws, ws['current']['run_id']) if ws['current'] else attempt
            resolve = None
            if self_choices:
                text, version = _self_edit_source(conn, ws, adapter, base, attempt, preview,
                                                  user_id=user_id, is_admin=is_admin)
                if feedback.get('base_version_id') not in (None, base['version_id']):
                    raise forms.AuthoringFormError('workspace_result_changed', 409)
                feedback['base_version_id'] = base['version_id']

                def resolve(choice, mark):
                    bound = any(choice.get(field) is not None for field in (
                        'operation', 'base_version_id', 'target', 'anchor_id', 'placement'))
                    if bound and choice.get('base_version_id') != base['version_id']:
                        raise forms.AuthoringFormError('workspace_result_changed', 409)
                    scopes = _self_edit_scopes(adapter, version, base, text, mark, preview, units)
                    return plan_self_edit(text, scopes, choice, mark, base['version_id'])

            step_cuts = _revision_step_cuts(adapter, base['shape'])
            _set_choices(feedback, choices, stale=stale, step_cuts=step_cuts, resolve=resolve)
            if self_choices:
                _bind_legacy_self_choices(feedback, resolve)
                ready = [change for change in feedback['changes'] if change.get('choice') == 'self']
                edits = confirmed_edits(text, ready, step_cuts=step_cuts)
                verify_self_edit_text(apply_edits(text, edits), ready)
        if reference_delta is not None:
            feedback['reference_delta'] = reference_delta
        if review_choice is not None:
            review_loop.save_choice(conn, adapter, attempt, preview, units, feedback, review_choice, stale,
                                    user_id=user_id)
    def pending_review(run_id=None):
        draft = dict(row, assist_json=dict(row['assist_json'], workspace=ws))
        _, loop = _project_workspace(conn, draft, user_id=user_id, is_admin=is_admin, advance=False,
                                     review_only=True, review_run_id=run_id)
        return loop or {}

    if recheck_choice is not None or review_ready:
        # A released version keeps the list its administrator approved.
        release = fetch_one(conn, 'SELECT is_published,authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',
                            ((ws.get('current') or {}).get('version_id'),)) or {}
        if release.get('is_published') or reference_scope.meta(release).get('published_reference_basis'):
            raise forms.AuthoringFormError('workspace_review_target_changed', 409)
    if recheck_choice is not None:
        review_loop.save_recheck(ws, pending_review(), recheck_choice)
    if review_ready:
        loop = pending_review(review_run_id)
        if loop.get('version_id') != review_attempt['version_id'] or not loop.get('can_review'):
            raise forms.AuthoringFormError('workspace_review_target_changed', 409)
        ws['review_target'] = dict(version_id=review_attempt['version_id'], run_id=review_run_id,
                                   review_items=loop['review_items'], review_digest=loop['_review_digest'],
                                   limits=loop['limits'],
                                   incomplete_trial_sequences=loop['incomplete_trial_sequences'],
                                   comparison_repeat_id=loop['_comparison_repeat_id'])
        # A reserved/running trial has no outcome to acknowledge yet.
        ws.pop('review_submission_incomplete_trials', None)
        ws.pop('review_submission_sequence', None)
        reports.confirm(conn, ws, review_attempt)
    if any(value is not None for value in (form, shape, materials, marks, choices, reference_delta, run_fields, run_values)):
        ws['active_attempt_key'] = None
    ws['workspace_revision'] += 1
    _write(conn, row, ws, form=editable)
    conn.commit()
    return forms.get_form(conn, form_draft_id=root_id, user_id=user_id, is_admin=is_admin)


def _preview(conn, attempt, *, user_id, is_admin):
    from app.api.v1.skill_test import _project_saved_version_preview
    if not attempt.get('version_id'):
        return None
    run = fetch_one(conn, '''SELECT skill_id, skill_version_id, user_id, run_purpose, parent_run_id, external_run_id
        FROM general_runs WHERE run_id=%s''', (attempt['run_id'],))
    if not run:
        return None
    if (run['run_purpose'] != 'studio_eval' or run['parent_run_id'] or run.get('external_run_id')
            or str(run['user_id']) != user_id
            or str(run['skill_id']) != attempt['skill_id'] or str(run['skill_version_id']) != attempt['version_id']):
        raise forms.AuthoringFormError('workspace_run_mismatch', 409)
    return _project_saved_version_preview(conn, attempt['run_id'], user_id=user_id, is_admin=is_admin)


# Why the current trial cannot be handed to an administrator; the page shows it beside the hand-off.
REVIEW_BLOCKED = '这次试跑没有全部完成，暂时不能交给管理员核对。请补跑没完成的部分，或换一份材料重新试跑，完成后再交。'


REVIEW_UNPROVEN = '这次试跑的核对凭证不完整或材料已变化，暂时不能交给管理员核对。请重新试跑后再交。'


def _review_blocked_reason(adapter, ws, previews, published):
    current = ws['current']
    if not current or ws.get('review_eligible') or published:
        return None
    preview = previews.get(current['run_id'])
    return REVIEW_UNPROVEN if preview is not None and adapter.assess_run(preview) else REVIEW_BLOCKED


def _assess_progress(conn, adapter, ws, attempt, preview):
    if progress := getattr(adapter, 'assess_progress', None):
        # A revision of an existing current version; without a current, partial
        # results stay revision bases (_partial_revision_bases) instead.
        revising = bool(ws['current']) and attempt.get('purpose') == 'revision'
        return progress(conn, preview, revising)
    return adapter.assess_run(preview)


def _advance(conn, root_id, key, preview, *, user_id, is_admin, reviewable=False):
    row, ws, adapter = _owned(conn, root_id, user_id, lock=True)
    attempt = ws['attempts'].get(key)
    if not attempt or ws['active_attempt_key'] != key:
        return ws
    base = attempt.get('base')
    pair = dict(version_id=attempt['version_id'], run_id=attempt['run_id'])
    if (attempt.get('cancelled') or ws['current'] == pair or not _assess_progress(conn, adapter, ws, attempt, preview)
            or ws['current'] != attempt.get('current_at_reservation', base)
            or attempt['changes_digest'] != digest(ws.get('feedback', {}).get((base or {}).get('run_id'), {}))):
        return ws
    if base and not ws['current']:
        prior = _attempt_for_run(ws, base['run_id'])
        if (prior['version_id'] != base['version_id'] or prior['skill_id'] != attempt['skill_id']
                or not _editable_partial_source(conn, ws, adapter, prior, user_id=user_id, is_admin=is_admin)):
            return ws
    target = ws['review_target']
    if attempt.get('execution_scope') == 'partial':
        target = None
        reviewable = False
    elif target and target['version_id'] != pair['version_id']:
        target = None
    ws.update(current=pair, skill_id=attempt['skill_id'], review_target=target, review_eligible=reviewable,
              shape=attempt.get('shape', ws['shape']),
              workspace_revision=ws['workspace_revision'] + 1)
    if finish := getattr(adapter, 'finish_attempt', None):
        finish(ws, attempt)
    source = forms._owned(conn, attempt['source_draft_id'], user_id)
    form = adapter.editable_form(forms.parse_form(source['form_json']))
    if restore := getattr(adapter, 'restore_draft_attachments', None):
        form = restore(form, forms.parse_form(row['form_json']))
    _write(conn, row, ws, form=form)
    conn.commit()
    return ws


def _readable_input_files(conn, ws, raw_form, *, user_id, is_admin):
    from app.services.library_file_service import get_file_or_raise

    # A selected table can also be present in the public form as an input sample.
    candidates = dict.fromkeys(ws.get('pending_input_file_ids', []))
    draft_form = (ws.get('adapter_draft') or {}).get('form') or {}
    for form in (raw_form, draft_form):
        candidates.update(dict.fromkeys(a['file_id'] for a in form.get('assets', []) if a['role'] == 'input_sample'))
    readable = set()
    for file_id in candidates:
        try:
            file = get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
        except ValueError:
            continue
        if file.get('lifecycle_status') == 'active':
            readable.add(file_id)
    return readable


def project_input_samples(form, readable):
    return dict(form, assets=[asset for asset in form.get('assets', [])
                             if asset['role'] != 'input_sample' or asset['file_id'] in readable])


def project_workspace(conn, row, *, user_id, is_admin, advance=True):
    from app.services.workspace_workflow_material import read_once
    with read_once():
        return _project_workspace(conn, row, user_id=user_id, is_admin=is_admin, advance=advance)


def _review_eligible(conn, ws, adapter, attempt, preview):
    return bool(preview and attempt.get('execution_scope') != 'partial' and ws['current']
                and ws['current']['version_id'] == attempt['version_id']
                and review_loop.complete(adapter, preview)
                and adapter.assess_review(conn, attempt['skill_id'], attempt['version_id'], attempt['run_id']))


def _project_workspace(conn, row, *, user_id, is_admin, advance=True, review_only=False, review_run_id=None):
    ws = workspace_of(row)
    key = ws['active_attempt_key']
    attempt = ws['attempts'].get(key)
    current = ws.get('current')
    writes_enabled = get_settings().feature_authoring_workspace_writes
    adapter = ADAPTERS.get(ws['adapter_key'])
    if adapter is not None and advance and writes_enabled and attempt and row['state'] != 'archived':
        try:
            preview = _preview(conn, attempt, user_id=user_id, is_admin=is_admin)
        except HTTPException:
            preview = None
        if preview is not None and preview['status'] not in ACTIVE and (
                not current or current['run_id'] != attempt['run_id']):
            if _assess_progress(conn, adapter, ws, attempt, preview):
                qualified = attempt.get('execution_scope') != 'partial' and adapter.assess_review(
                    conn, attempt['skill_id'], attempt['version_id'], attempt['run_id'])
                ws = _advance(conn, ws['root_id'], key, preview, user_id=user_id, is_admin=is_admin, reviewable=qualified)
    readable = _readable_input_files(conn, ws, row['form_json'], user_id=user_id, is_admin=is_admin)
    pending = [file_id for file_id in ws.get('pending_input_file_ids', []) if file_id in readable]
    if adapter is None:
        if review_only:
            return None, None
        identification = ws.get('identification')
        if identification and ws.get('chain_answers') and identification.get('key') != 'workflow-unsupported':
            identification = dict(identification, answer_separately=True)
        if identification and identification.get('fallback_reason') == 'model_failed':
            identification = dict(identification, key='model-failed',
                                  question='系统这次没能识别你的工作说明，内容已保留，无需补写，请再点一次“去试一试”。')
        return dict(adapter_key=ws['adapter_key'], workspace_revision=ws['workspace_revision'],
                    pending_input_file_ids=pending, writes_enabled=writes_enabled, identification=identification,
                    attempts=[], materials={}, shape=None, current=None, review_target=None, feedback={}, views={}), readable
    materials = {}
    for slot, ref in ws['materials'].items():
        try:
            materials[slot] = _resolve_material(conn, ws, adapter, ref, user_id=user_id)
        except (HTTPException, forms.AuthoringFormError):
            continue
    attempts = []
    authorized_previews = {}
    for app_key, stored in sorted(ws['attempts'].items(), key=lambda item: item[1]['sequence'], reverse=True):
        item = {field: stored.get(field) for field in ('purpose', 'run_id', 'skill_id', 'version_id',
                                                        'expected_workspace_revision')}
        if 'execution_scope' in stored:
            item['execution_scope'] = stored['execution_scope']
        if stored.get('impact_digest'):
            item['impact_digest'] = stored['impact_digest']
        item['base_run_id'] = (stored.get('base') or {}).get('run_id')
        item['active'] = app_key == ws['active_attempt_key']
        try:
            preview = _preview(conn, stored, user_id=user_id, is_admin=is_admin)
        except HTTPException:
            item['status'] = 'unavailable'
        else:
            item['status'] = preview['status'] if preview is not None else (
                'cancelled' if stored.get('cancelled') else 'pending')
            if preview is None and not stored.get('cancelled'):
                item['reserved'] = True
            if preview is not None:
                authorized_previews[stored['run_id']] = preview
                item['complete'] = review_loop.complete(adapter, preview)
                if stored['version_id'] == (ws.get('current') or {}).get('version_id'):
                    item['review_eligible'] = _review_eligible(conn, ws, adapter, stored, preview)
        attempts.append(dict(item, request_key=app_key))
    if not ws['current']:
        bases = _partial_revision_bases(ws, lambda stored: _editable_partial_source(
            conn, ws, adapter, stored, user_id=user_id, is_admin=is_admin,
            preview_for=lambda item: authorized_previews.get(item['run_id'])))
        for item in attempts:
            if source := bases.get(item['run_id']):
                item.update(can_revise=True, reference_file_ids=source.basis_file_ids,
                            shape=_attempt_for_run(ws, item['run_id'])['shape'])
    views = {}
    feedback = {}
    for run_id, preview in authorized_previews.items():
        units = adapter.project_preview(run_id, preview)
        views[run_id] = {'units': units, 'result_digest': result_digest(run_id, units)}
    for run_id, saved in ws.get('feedback', {}).items():
        if run_id not in views:
            feedback[run_id] = {'unavailable': True}
            continue
        units = views[run_id]['units']
        saved = _readable_feedback(conn, adapter, authorized_previews[run_id], units, saved, run_id=run_id)
        stale = _stale_feedback(run_id, units, saved)
        feedback[run_id] = dict(saved, stale_mark_ids=sorted(stale), changes=[
            change if change['mark_id'] not in stale else
            dict(mark_id=change['mark_id'], choice='skip' if change.get('choice') == 'skip' else None)
            for change in saved.get('changes', [])])
    comparison = None
    published = previously_published = False
    if current := ws['current']:
        release = fetch_one(conn, 'SELECT is_published,authoring_meta_json FROM skill_versions WHERE skill_version_id=%s',
                            (current['version_id'],))
        published = bool((release or {}).get('is_published'))
        previously_published = bool(reference_scope.meta(release or {}).get('published_reference_basis'))
        attempt = _attempt_for_run(ws, current['run_id'])
        if attempt['purpose'] == 'revision':
            before = attempt['base']['run_id']
            after = current['run_id']
            if before in views and after in views and attempt['material'] == _attempt_for_run(ws, before)['material']:
                comparison = dict(before_run_id=before, after_run_id=after,
                                  groups=adapter.compare_results(views[before]['units'], views[after]['units']))
    project_adapter = getattr(adapter, 'project_workspace', None)
    public_row = dict(row, form_json=project_input_samples(row['form_json'], readable))
    public_ws = dict(ws, materials=materials, pending_input_file_ids=pending)
    if (draft := ws.get('adapter_draft')) and draft.get('form'):
        public_ws['adapter_draft'] = dict(draft, form=project_input_samples(draft['form'], readable))
    from app.services.report_blueprint_workspace import project as project_report
    eligible = {item['run_id'] for item in attempts if item.get('review_eligible')}
    loop = review_loop.project(conn, ws, adapter, authorized_previews, views, feedback,
                               user_id=user_id, review_ready=bool(eligible), review_run_id=review_run_id)
    target = review_loop.effective_target(ws['review_target'], loop, eligible, published=published or previously_published)
    if review_only:
        return target, loop
    if loop:
        _project_feedback_facts(conn, ws, adapter, authorized_previews, views, feedback,
                                user_id=user_id, is_admin=is_admin)
    return dict(adapter_key=ws['adapter_key'], workspace_revision=ws['workspace_revision'], materials=materials,
        **project_report(conn, ws, published=published),
        pending_input_file_ids=pending,
        identification=ws.get('identification'),
        writes_enabled=writes_enabled,
        adapter_view=project_adapter(conn, public_row, public_ws,
                                     user_id=user_id, is_admin=is_admin) if project_adapter else None,
        shape=ws['shape'], current=ws['current'], review_target=target, review_eligible=any(
            item.get('review_eligible') for item in attempts if item['run_id'] == (ws.get('current') or {}).get('run_id')),
        review_blocked_reason=_review_blocked_reason(adapter, ws, authorized_previews, published),
        attempts=attempts,
        feedback=feedback, views=views, comparison=comparison,
        review_loop={key: value for key, value in loop.items() if not key.startswith('_')} if loop else None,
        current_published=published,
        current_previously_published=previously_published,
        **_project_run_fields(ws, adapter)), readable


def _readable_feedback(conn, adapter, preview, units, saved, *, run_id):
    scope = getattr(adapter, 'feedback_scope', None)
    visible = scope(preview, units) if scope else None
    marks = [mark for mark in saved.get('marks', []) if visible is None or mark['unit_id'] in visible]
    mark_ids = {mark['mark_id'] for mark in marks}
    fields = ('mark_id', 'choice', 'self_edit', 'self_before', 'self_text', 'self_step')
    changes = [{field: change[field] for field in fields if field in change}
               for change in saved.get('changes', []) if change['mark_id'] in mark_ids
               and change.get('choice') in ('self', 'skip')]
    choice_fields = ('route', 'item_key', 'material_note', 'paragraph')
    return dict(marks=marks, changes=changes, reference_delta=saved.get('reference_delta'),
                review_choices={mark_id: {field: choice[field] for field in choice_fields if field in choice}
                                for mark_id, choice in (saved.get('review_choices') or {}).items() if mark_id in mark_ids})


def _project_feedback_facts(conn, ws, adapter, previews, views, feedback, *, user_id, is_admin):
    from app.services import authoring_review_facts as facts

    for run_id, saved in feedback.items():
        marks = saved.get('marks') or []
        if not marks:
            continue
        attempt = _attempt_for_run(ws, run_id)
        units = views[run_id]['units']
        projected = facts.run_facts(conn, adapter, attempt, previews[run_id], units, user_id=user_id)
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                            (attempt['skill_id'], attempt['version_id']))
        try:
            form, _, legacy = _resolve_attempt_source(conn, ws, attempt, user_id=user_id, is_admin=is_admin,
                                                 allow_legacy_read=True, version=version)
            text = _revision_text(adapter, form, attempt['shape'])
        except (HTTPException, forms.AuthoringFormError, KeyError, ValueError):
            text = ''
        saved['facts'] = {
            mark['mark_id']: dict(requirements=facts.requirements(
                conn, adapter, version, attempt['shape'], text, mark['unit_id'], verified_version=not legacy) if text else [],
                items=facts.mark_facts(projected, mark['unit_id']))
            for mark in marks if mark['mark_id'] not in saved['stale_mark_ids']
        }


def _attempt_for_run(ws, run_id):
    for attempt in ws['attempts'].values():
        if attempt['run_id'] == run_id and attempt.get('version_id'):
            return attempt
    raise forms.AuthoringFormError('workspace_run_mismatch', 409)


def _editable_partial_source(conn, ws, adapter, attempt, *, user_id, is_admin, preview_for=None):
    if not attempt.get('version_id'):
        return None
    try:
        preview = (preview_for(attempt) if preview_for else
                   _preview(conn, attempt, user_id=user_id, is_admin=is_admin))
        if preview is not None and adapter.assess_revision_base(conn, preview):
            form, _ = _exact_source(conn, ws, attempt, user_id=user_id, is_admin=is_admin)
            return form
    except (HTTPException, forms.AuthoringFormError):
        return None
    return None


def _partial_revision_bases(ws, editable_source):
    attempts = sorted(ws['attempts'].values(), key=lambda item: item['sequence'], reverse=True)
    bases = {}
    for item in attempts:
        if source := editable_source(item):
            bases[item['run_id']] = source
            break
    # A retry retains the material it was based on and the result where the
    # author confirmed the wording carried into a failed material swap.
    latest = attempts[0] if attempts else {}
    prior_run = (latest.get('base') or {}).get('run_id')
    if prior_run:
        prior = _attempt_for_run(ws, prior_run)
        if prior_run not in bases and (source := editable_source(prior)):
            bases[prior_run] = source
        if latest['purpose'] == 'material' and prior['purpose'] == 'revision':
            origin = _attempt_for_run(ws, prior['base']['run_id'])
            if origin['run_id'] not in bases and (source := editable_source(origin)):
                bases[origin['run_id']] = source
    return bases


def _feedback_context(conn, ws, adapter, run_id, *, user_id, is_admin):
    attempt = _attempt_for_run(ws, run_id)
    preview = _preview(conn, attempt, user_id=user_id, is_admin=is_admin)
    if not preview or preview['status'] in ACTIVE:
        raise forms.AuthoringFormError('workspace_result_pending', 409)
    return attempt, preview, adapter.project_preview(run_id, preview)


def _stale_feedback(run_id, units, feedback):
    stale = changed_mark_ids(run_id, units, feedback.get('marks', []))
    # Earlier custom edits overwrote the proposal's anchor. That proposal
    # cannot be reconstructed from the saved pair.
    stale.update(change['mark_id'] for change in feedback.get('changes', [])
                 if change.get('self_text') is not None and 'self_before' not in change)
    return stale


def _save_marks(run_id, units, feedback, additions, stale, *, object_scoped=False):
    rebound = {mark['mark_id'] for mark in additions} & stale
    previous = {mark['mark_id']: mark for mark in feedback['marks']}
    if any(mark['text'] != previous[mark['mark_id']]['text'] for mark in additions if mark['mark_id'] in rebound):
        raise forms.AuthoringFormError('workspace_mark_conflict', 409)
    updated = checked_marks(run_id, units, [mark for key, mark in previous.items() if key not in rebound], additions)
    by_id = {mark['mark_id']: mark for mark in updated}
    feedback['marks'] = [by_id.pop(key) for key in previous] + list(by_id.values())
    discarded = set(rebound)
    feedback['changes'] = [change for change in feedback['changes'] if change['mark_id'] not in discarded]
    for mark_id in discarded:
        (feedback.get('review_choices') or {}).pop(mark_id, None)


def _set_choices(feedback, choices, *, stale=(), step_cuts=None, resolve=None):
    existing = {item['mark_id']: item for item in feedback['changes']}
    marks = {mark['mark_id']: mark for mark in feedback.get('marks', [])}
    for choice in choices:
        mark_id = choice['mark_id']
        selected = choice.get('choice')
        if mark_id in stale:
            if choice.get('choice') != 'skip':
                raise forms.AuthoringFormError('workspace_result_changed', 409)
            if mark_id not in existing:
                existing[mark_id] = {'mark_id': mark_id}
                feedback['changes'].append(existing[mark_id])
        item = existing.get(mark_id)
        if item is None and mark_id in marks and selected in ('self', 'skip'):
            item = existing[mark_id] = {'mark_id': mark_id}
            feedback['changes'].append(item)
        if item is None:
            raise forms.AuthoringFormError('workspace_mark_not_found', 409)
        if selected == 'self' and resolve is not None:
            mark = marks.get(mark_id)
            if mark is None:
                raise forms.AuthoringFormError('workspace_mark_not_found', 409)
            edit = resolve(choice, mark)
            item.update(self_edit=edit, self_before=edit['before'], self_text=edit['self_text'], self_step=edit['step'])
        elif selected == 'self':
            if not (choice.get('before') or '').strip() or not (choice.get('self_text') or '').strip():
                raise forms.AuthoringFormError('workspace_edit_required', 409)
            item.update(self_before=choice['before'], self_text=choice['self_text'])
            step = choice.get('step')
            if step is None:
                item.pop('self_step', None)
            elif step_cuts is None or step > len(step_cuts) + 1:
                raise forms.AuthoringFormError('workspace_edit_anchor_changed', 409)
            else:
                item['self_step'] = step
        item['choice'] = selected


def _revision_step_cuts(adapter, shape):
    cuts = getattr(adapter, 'revision_step_cuts', None)
    return cuts(shape) if cuts else None


def _bind_legacy_self_choices(feedback, resolve):
    marks = {mark['mark_id']: mark for mark in feedback['marks']}
    for change in feedback['changes']:
        if change.get('choice') != 'self' or change.get('self_edit'):
            continue
        mark = marks.get(change['mark_id'])
        if mark is None:
            raise forms.AuthoringFormError('workspace_edit_anchor_changed', 409)
        choice = dict(before=change.get('self_before'), self_text=change.get('self_text'), step=change.get('self_step'))
        change['self_edit'] = resolve(choice, mark)


def _self_edit_source(conn, ws, adapter, base, attempt, preview, *, user_id, is_admin):
    if base['run_id'] != attempt['run_id'] or base['version_id'] != attempt['version_id']:
        raise forms.AuthoringFormError('workspace_result_changed', 409)
    if ws['current']:
        form, _ = _exact_source(conn, ws, base, user_id=user_id, is_admin=is_admin)
    else:
        def editable(stored):
            options = {'preview_for': lambda _: preview} if stored['run_id'] == attempt['run_id'] else {}
            return _editable_partial_source(conn, ws, adapter, stored, user_id=user_id, is_admin=is_admin, **options)

        bases = _partial_revision_bases(ws, editable)
        form = bases.get(attempt['run_id'])
        if form is None:
            raise forms.AuthoringFormError('workspace_result_changed', 409)
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                        (base['skill_id'], base['version_id']))
    return _revision_text(adapter, form, base['shape']), version


def _self_edit_scopes(adapter, version, base, text, mark, preview, units):
    checked_marks(base['run_id'], units, [], [mark])
    visible = getattr(adapter, 'feedback_scope', None)
    if visible and mark['unit_id'] not in visible(preview, units):
        raise forms.AuthoringFormError('workspace_result_changed', 409)
    return adapter.self_edit_scopes(version, base['shape'], text, mark['unit_id'])


def self_edit_options(conn, ws, adapter, base, mark_id, *, user_id, is_admin):
    if not base or ws['current'] and ws['current'] != base or not isinstance(mark_id, str):
        raise forms.AuthoringFormError('workspace_result_changed', 409)
    run_id = base['run_id']
    attempt, preview, units = _feedback_context(conn, ws, adapter, run_id, user_id=user_id, is_admin=is_admin)
    if base['version_id'] != attempt['version_id']:
        raise forms.AuthoringFormError('workspace_result_changed', 409)
    feedback = ws.get('feedback', {}).get(run_id, {})
    mark = next((mark for mark in feedback.get('marks', []) if mark['mark_id'] == mark_id), None)
    if mark is None:
        raise forms.AuthoringFormError('workspace_mark_not_found', 409)
    text, version = _self_edit_source(conn, ws, adapter, attempt, attempt, preview, user_id=user_id, is_admin=is_admin)
    scopes = _self_edit_scopes(adapter, version, attempt, text, mark, preview, units)
    if not scopes:
        raise forms.AuthoringFormError('workspace_self_edit_unsupported', 409)
    return [dict(key=key, label=scope['label'], anchors=[
        dict(id=anchor_id, text=quote) for anchor_id, (quote, _, _) in self_edit_anchors(text, key, scope).items()])
        for key, scope in scopes.items()]


def _exact_source(conn, ws, attempt, *, user_id, is_admin):
    form, basis, _ = _resolve_attempt_source(conn, ws, attempt, user_id=user_id, is_admin=is_admin)
    return form, basis


def _resolve_attempt_source(conn, ws, attempt, *, user_id, is_admin, allow_legacy_read=False, version=None):
    if version is None:
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                            (attempt['skill_id'], attempt['version_id']))
    source = reference_scope.meta(version or {}).get('form_source') or {}
    if (not version or source.get('workspace_root_id') != ws['root_id']
            or source.get('form_draft_id') != attempt['source_draft_id']):
        raise forms.AuthoringFormError('workspace_source_changed', 409)
    row, generation, _ = forms._resolve_saved_form_generation(conn, skill_id=attempt['skill_id'],
        version=version, source=source, user_id=user_id, is_admin=is_admin)
    if (row['revision'] != source['source_revision'] or generation['source_hash'] != source['source_hash']
            or digest(row['form_json']) != source['source_hash']
            or digest(generation['source_form']) != source['source_hash']
            or (row.get('assist_json') or {}).get('workspace_source', {}).get('root_id') != ws['root_id']):
        raise forms.AuthoringFormError('workspace_source_changed', 409)
    basis = reference_scope._trial_basis(version)
    if basis is None:
        raise forms.AuthoringFormError('workspace_reference_changed', 409)
    form = forms.parse_form(generation['source_form'])
    adapter = require_adapter(ADAPTERS.get(ws['adapter_key']))
    if adapter.verify_version_source(version, source, row, generation, form):
        return form, basis, False
    legacy_verify = getattr(adapter, 'verify_legacy_version_source', None)
    if allow_legacy_read and legacy_verify and legacy_verify(version, row, form):
        return form, basis, True
    raise forms.AuthoringFormError('workspace_source_changed', 409)


def _current_revision_feedback(conn, ws, adapter, attempt, *, user_id, is_admin):
    run_id = attempt['run_id']
    # Result edits take FOR UPDATE on this row before changing the readback.
    fetch_one(conn, 'SELECT run_id FROM general_runs WHERE run_id=%s FOR SHARE', (run_id,))
    feedback = ws.get('feedback', {}).get(run_id, {})
    if feedback:
        retained = [change for change in feedback.get('changes', []) if change.get('choice') in ('self', 'skip')]
        if retained != feedback.get('changes', []):
            feedback = dict(feedback, changes=retained)
    try:
        _, preview, units = _feedback_context(conn, ws, adapter, run_id, user_id=user_id, is_admin=is_admin)
    except HTTPException:
        # An earlier trial whose material or step grant was revoked can no longer be read. With no
        # marks or edits on it there is nothing to check against, so the author can still revise
        # (for example replace the step or the table); feedback on it still requires the readback.
        if feedback.get('marks') or feedback.get('changes'):
            raise forms.AuthoringFormError('workspace_result_unavailable', 409)
        return feedback
    changes = feedback.get('changes', [])
    if changes and feedback.get('base_version_id') not in (None, attempt['version_id']):
        raise forms.AuthoringFormError('workspace_result_changed', 409)
    adopted = {change['mark_id'] for change in changes if change.get('choice') == 'self'}
    retry_marked = getattr(adapter, 'retry_marked_feedback', lambda _: False)(feedback)
    selected_marks = {mark['mark_id'] for mark in adapter.execution_marks(feedback)} if retry_marked else adopted
    stale = selected_marks & _stale_feedback(run_id, units, feedback)
    if stale:
        raise forms.AuthoringFormError('workspace_result_changed', 409, detail={
            'code': 'workspace_result_changed', 'mark_ids': sorted(stale)})
    legacy_self = any(change.get('choice') == 'self' and not change.get('self_edit') for change in changes)
    if adopted and feedback.get('base_version_id') != attempt['version_id'] and not legacy_self:
        raise forms.AuthoringFormError('workspace_result_changed', 409)
    if legacy_self or active_self_edits(changes):
        text, version = _self_edit_source(conn, ws, adapter, attempt, attempt, preview, user_id=user_id, is_admin=is_admin)

        def resolve(choice, mark):
            scopes = _self_edit_scopes(adapter, version, attempt, text, mark, preview, units)
            return plan_self_edit(text, scopes, choice, mark, attempt['version_id'])

        if legacy_self:
            if (feedback.get('base_version_id') is None
                    and any(change.get('self_edit') for change in changes
                            if change['mark_id'] in adopted)):
                raise forms.AuthoringFormError('workspace_result_changed', 409)
            _bind_legacy_self_choices(feedback, resolve)
            feedback['base_version_id'] = attempt['version_id']
        marks = {mark['mark_id']: mark for mark in feedback['marks']}
        for mark_id, edit in active_self_edits(changes):
            mark = marks.get(mark_id)
            if mark is None or not all(edit[field] == mark[field] for field in ('run_id', 'unit_id', 'unit_digest')):
                raise forms.AuthoringFormError('workspace_result_changed', 409)
            if resolve(edit, mark) != edit:
                raise forms.AuthoringFormError('workspace_edit_anchor_changed', 409)
    return feedback


def _revision_text(adapter, form, shape):
    project = getattr(adapter, 'revision_text', None)
    return project(form, shape) if project else form.authoring_entry.original_text


def revision_inputs(conn, ws, adapter, current_attempt, *, user_id, is_admin):
    feedback = _current_revision_feedback(conn, ws, adapter, current_attempt, user_id=user_id, is_admin=is_admin)
    form, basis = _exact_source(conn, ws, current_attempt, user_id=user_id, is_admin=is_admin)
    delta = feedback.get('reference_delta', {})
    remove, add = set(delta.get('remove_file_ids', [])), set(delta.get('add_file_ids', []))
    prior = [m for m in basis['members'] if m['enabled'] and m['file_id'] not in remove]
    if remove & add or remove - set(form.basis_file_ids):
        raise forms.AuthoringFormError('workspace_reference_changed', 409)
    live_readiness = reference_scope.readiness_identity(conn, prior)
    previous_readiness = current_attempt.get('reference_readiness', {})
    if any(previous_readiness.get(file_id) != value for file_id, value in live_readiness.items()):
        raise forms.AuthoringFormError('workspace_reference_changed', 409)
    file_ids = list(dict.fromkeys([m['file_id'] for m in prior] + sorted(add)))
    original = _revision_text(adapter, form, current_attempt['shape'])
    edits = confirmed_edits(original, feedback.get('changes', []),
                            step_cuts=_revision_step_cuts(adapter, current_attempt['shape']))
    text = apply_edits(original, edits)
    verify_self_edit_text(text, feedback.get('changes', []))
    return form, text, edits, file_ids, prior, feedback


def _revision_source(conn, ws, adapter, current_attempt, *, user_id, is_admin):
    form, text, edits, file_ids, prior, feedback = revision_inputs(
        conn, ws, adapter, current_attempt, user_id=user_id, is_admin=is_admin)
    original = form.authoring_entry.original_text
    from app.services import report_blueprint_workspace as reports
    if (not edits and set(file_ids) == set(form.basis_file_ids) and not (ws.get('adapter_draft') or {}).get('base')
            and reports.needs_revision(conn, ws, current_attempt)):
        source = forms._owned(conn, current_attempt['source_draft_id'], user_id)
        fields = source['generation_json']
        frozen_keys = ('workspace_checkpoint', 'runtime_bridge', 'confirmed_checklist', 'workspace_material')
        return form, current_attempt['shape'], prior, {key: fields[key] for key in frozen_keys if key in fields}
    if prepare := getattr(adapter, 'prepare_revision', None):
        prepared, shape, source_fields = prepare(conn, ws, current_attempt, form, text, file_ids, feedback,
                                                user_id=user_id, is_admin=is_admin)
        return prepared, shape, prior, source_fields
    asked_changed = getattr(adapter, 'RUN_FIELDS', False) and (
        [field.model_dump() for field in form.run_fields] != (ws.get('run_fields') or []))
    if text == original and set(file_ids) == set(form.basis_file_ids) and not asked_changed:
        return None, None, None, None
    prepared, shape = adapter.revise_form(form, current_attempt['shape'], text, edits, file_ids, feedback=feedback)
    return prepared, shape, prior, None


def _revision_readback_plan(conn, ws, adapter, prior, *, user_id, is_admin, revised_shape):
    changes = [change for change in ws.get('feedback', {}).get(prior['run_id'], {}).get('changes', [])
               if change.get('choice') in ('self', 'skip')]
    if not active_self_edits(changes):
        return []
    form, _ = _exact_source(conn, ws, prior, user_id=user_id, is_admin=is_admin)
    original = _revision_text(adapter, form, prior['shape'])
    cuts = _revision_step_cuts(adapter, prior['shape'])
    edits = confirmed_edits(original, changes, step_cuts=cuts)
    project = getattr(adapter, 'self_edit_instruction_sources', None)
    return self_edit_readback_plan(original, changes, edits, step_cuts=cuts,
        instruction_sources=(lambda text, targets: project(revised_shape, text, targets)) if project else None)


def reserve_attempt(conn, *, root_id, user_id, is_admin, request_key, expected_workspace_revision, purpose,
                    base_version_id=None, base_run_id=None, expected_impact_digest=None):
    if purpose != 'initial':
        _, ws, _ = _owned(conn, root_id, user_id)
        skill_id = ws.get('skill_id')
        if not skill_id and purpose in ('revision', 'material') and base_run_id:
            skill_id = _attempt_for_run(ws, base_run_id)['skill_id']
        if skill_id:
            # Approval takes the skill lock before the workspace lock.
            fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_id=%s FOR SHARE', (skill_id,))
    row, ws, adapter = _owned(conn, root_id, user_id, lock=True)
    require_adapter(adapter)
    request_parts = [expected_workspace_revision, purpose, base_version_id, base_run_id]
    if expected_impact_digest is not None:
        request_parts.append(expected_impact_digest)
    request_hash = digest(request_parts)
    if attempt := ws['attempts'].get(request_key):
        if attempt['request_digest'] != request_hash:
            raise forms.AuthoringFormError('workspace_request_conflict', 409)
        if attempt.get('cancelled'):
            raise forms.AuthoringFormError('workspace_attempt_superseded', 409)
        conn.commit()
        return attempt
    _expect(ws, expected_workspace_revision)
    current = ws['current']
    base = dict(version_id=base_version_id, run_id=base_run_id) if base_run_id and base_version_id else None
    if purpose == 'initial':
        valid = current is None and not (base_version_id or base_run_id)
    elif current is not None:
        valid = current == base
    elif purpose in ('revision', 'material') and base:
        candidate = _attempt_for_run(ws, base_run_id)
        valid = candidate['version_id'] == base_version_id and base_run_id in _partial_revision_bases(ws,
            lambda stored: _editable_partial_source(conn, ws, adapter, stored, user_id=user_id, is_admin=is_admin))
    else:
        valid = False
    if not valid:
        raise forms.AuthoringFormError('workspace_attempt_invalid', 409)
    material = ws['materials'].get('primary')
    prepared = None
    source_meta = None
    shape = ws['shape']
    previous = _attempt_for_run(ws, base_run_id) if base else None
    if purpose == 'revision':
        active_key = ws['active_attempt_key']
        active = ws['attempts'].get(active_key)
        if (active and active['purpose'] == 'revision' and active['base'] == base and not active.get('cancelled')
                and active.get('impact_digest') == expected_impact_digest
                and not fetch_one(conn, 'SELECT run_id FROM general_runs WHERE run_id=%s', (active['run_id'],))):
            # A refreshed client can still reach the same unstarted reservation.
            conn.commit()
            return dict(active, request_key=active_key)
        material = previous['material']
        if revision_material := getattr(adapter, 'revision_material', None):
            material = revision_material(ws, previous)
        prepared, shape, members, source_fields = _revision_source(conn, ws, adapter, previous, user_id=user_id, is_admin=is_admin)
        if prepared is None:
            conn.commit()
            return dict(no_change=True, run_id=base_run_id)
        source_meta = dict(generations=[], workspace_base=dict(
            version=dict(skill_id=previous['skill_id'], version_id=base_version_id), members=members,
            source_draft_id=previous['source_draft_id']),
            reference_baseline=reference_scope.baseline(conn, previous['skill_id']))
        source_meta.update(source_fields or {})
    elif purpose == 'secondary':
        material = ws['materials'].get('secondary')
        if material and material['material_id'] == previous['material']['material_id']:
            raise forms.AuthoringFormError('workspace_material_unchanged', 409)
    elif purpose == 'repeat':
        material = previous['material']
    elif purpose == 'material':
        asks = getattr(adapter, 'RUN_FIELDS', False)
        if asks and (ws.get('run_fields') or []) != (previous.get('run_fields') or []):
            # The reused version still asks its old questions.
            raise forms.AuthoringFormError('workspace_run_fields_changed', 409, detail={
                'code': 'workspace_run_fields_changed',
                'message': '使用时要问的内容改过了，请先按新内容重新试跑。'})
        # New answers to the run questions are a new trial of the same record.
        answers_changed = asks and (ws.get('run_values') or {}) != (previous.get('run_values') or {})
        if material and not answers_changed and (material == previous['material'] or (
                not current and material['material_id'] == previous['material']['material_id'])):
            raise forms.AuthoringFormError('workspace_material_unchanged', 409)
        shape = previous['shape']
    else:
        form = forms.parse_form(row['form_json'])
        if prepare := getattr(adapter, 'prepare_initial', None):
            prepared, shape, source_meta = prepare(conn, ws, form, material, user_id=user_id, is_admin=is_admin)
        else:
            prepared, shape = adapter.prepare_form(form, shape)
    if material is None:
        raise forms.AuthoringFormError('workspace_material_required', 409)
    _resolve_material(conn, ws, adapter, material, user_id=user_id)
    run_inputs = _attempt_run_inputs(ws, adapter, purpose, previous)
    if run_inputs is not None and prepared is not None:
        from app.schemas.authoring_form import RunField
        prepared = prepared.model_copy(update=dict(run_fields=[RunField.model_validate(field) for field in run_inputs[0]]))
    attempt = dict(purpose=purpose, request_digest=request_hash, run_id=str(uuid4()), base=base,
                   current_at_reservation=current,
                   material=material, sequence=len(ws['attempts']), shape=shape,
                   changes_digest=digest(ws.get('feedback', {}).get(base_run_id, {})),
                   expected_workspace_revision=expected_workspace_revision)
    if run_inputs is not None:
        attempt.update(run_fields=run_inputs[0], run_values=run_inputs[1])
    if purpose == 'revision':
        attempt['self_edits'] = _revision_readback_plan(conn, ws, adapter, previous,
            user_id=user_id, is_admin=is_admin, revised_shape=shape)
    if planner := getattr(adapter, 'plan_revision', None):
        attempt['execution_scope'] = 'full'
        if purpose == 'revision':
            plan = planner(conn, ws, previous, source_fields=source_meta, user_id=user_id, is_admin=is_admin)
            if expected_impact_digest != digest([expected_workspace_revision, attempt['changes_digest'], plan]):
                raise forms.AuthoringFormError('workspace_revision_impact_changed', 409)
            attempt['impact_digest'] = expected_impact_digest
            if plan and plan.get('execution_scope') == 'partial':
                attempt.update(execution_scope='partial', revision_plan=plan)
    if prepared is None:
        attempt.update({field: previous[field] for field in ('source_draft_id', 'version_id', 'skill_id')})
        attempt['reference_readiness'] = previous.get('reference_readiness', {})
        if 'source_context_hash' in previous:
            attempt['source_context_hash'] = previous['source_context_hash']
    else:
        from app.services.report_blueprint_workspace import draft_value
        if (blueprint := draft_value(ws)) is not None and (ws.get('report_blueprint') or
                ws.get('adapter_key') in ('record-checking', 'table-checking')):
            attempt['report_blueprint'] = blueprint.model_dump(mode='json')
        source = forms.create_form(conn, create_request_id=str(uuid4()), form=prepared,
            user_id=user_id, is_admin=is_admin, _workspace_source=dict(root_id=root_id, request_key=request_key))
        attempt['source_draft_id'] = source['form_draft_id']
        if source_meta:
            if source_context := getattr(adapter, 'source_context_hash', None):
                attempt['source_context_hash'] = source_context(source_meta)
            conn.execute('UPDATE authoring_form_drafts SET generation_json=%s WHERE form_draft_id=%s',
                         (Jsonb(source_meta), source['form_draft_id']))
    ws['attempts'][request_key] = attempt
    if purpose not in FOLLOW_UP:
        ws['active_attempt_key'] = request_key
    ws['workspace_revision'] += 1
    _write(conn, row, ws)
    conn.commit()
    return attempt


def revision_impact(conn, ws, adapter, base, *, user_id, is_admin):
    previous = _attempt_for_run(ws, base['run_id'])
    if previous['version_id'] != base['version_id']:
        raise forms.AuthoringFormError('workspace_attempt_invalid', 409)
    _, _, _, source_fields = _revision_source(conn, ws, adapter, previous, user_id=user_id, is_admin=is_admin)
    feedback = ws.get('feedback', {}).get(previous['run_id'], {})
    plan = adapter.plan_revision(conn, ws, previous, source_fields=source_fields, user_id=user_id, is_admin=is_admin)
    return dict(plan=adapter.project_revision_plan(plan),
                impact_digest=digest([ws['workspace_revision'], digest(feedback), plan]))


def _validate_reserved_revision(conn, ws, adapter, request_key, attempt, *, user_id, is_admin):
    base = attempt['base']
    if (ws['active_attempt_key'] != request_key or attempt.get('cancelled')
            or ws['current'] != attempt.get('current_at_reservation', base)):
        raise forms.AuthoringFormError('workspace_attempt_superseded', 409)
    prior = _attempt_for_run(ws, base['run_id'])
    if (prior['version_id'] != base['version_id'] or not ws['current']
            and not _editable_partial_source(conn, ws, adapter, prior, user_id=user_id, is_admin=is_admin)):
        raise forms.AuthoringFormError('workspace_attempt_invalid', 409)
    _current_revision_feedback(conn, ws, adapter, prior, user_id=user_id, is_admin=is_admin)
    if (attempt['changes_digest'] != digest(ws.get('feedback', {}).get(prior['run_id'], {}))
            or (attempt.get('self_edits') or []) != _revision_readback_plan(
                conn, ws, adapter, prior, user_id=user_id, is_admin=is_admin, revised_shape=attempt['shape'])):
        raise forms.AuthoringFormError('workspace_attempt_superseded', 409)


def revalidate_self_edits_before_version_insert(conn, source, skill_id, *, user_id, is_admin):
    # The form compiler commits its intermediate receipts. Reacquire the same locks
    # at formal Apply to guard the interval between preparation and version insertion.
    root_id, source_id = source['workspace_root_id'], source['form_draft_id']
    private = forms._owned(conn, source_id, user_id)
    link = (private.get('assist_json') or {}).get('workspace_source') or {}
    if link.get('root_id') != root_id:
        return
    key = link['request_key']
    _, ws, _ = _owned(conn, root_id, user_id)
    if not (ws['attempts'].get(key) or {}).get('self_edits'):
        return
    fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_id=%s FOR UPDATE', (skill_id,))
    _, ws, adapter = _owned(conn, root_id, user_id, lock=True)
    attempt = ws['attempts'][key]
    _validate_reserved_revision(conn, ws, adapter, key, attempt, user_id=user_id, is_admin=is_admin)


def _prepare_version(conn, root_id, request_key, attempt, *, user_id, is_admin):
    if attempt['purpose'] == 'revision':
        _, ws, _ = _owned(conn, root_id, user_id)
        prior = _attempt_for_run(ws, attempt['base']['run_id'])
        fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_id=%s FOR UPDATE', (prior['skill_id'],))
        _, ws, adapter = _owned(conn, root_id, user_id, lock=True)
        attempt = ws['attempts'][request_key]
        if attempt.get('version_id'):
            return attempt
        _validate_reserved_revision(conn, ws, adapter, request_key, attempt, user_id=user_id, is_admin=is_admin)
    else:
        _, _, adapter = _owned(conn, root_id, user_id)
    require_adapter(adapter)
    source_id = attempt['source_draft_id']
    source = forms._owned(conn, source_id, user_id, for_update=True)
    if (source.get('assist_json') or {}).get('workspace_source') != dict(root_id=root_id, request_key=request_key):
        raise forms.AuthoringFormError('workspace_source_changed', 409)
    applied = adapter.prepare_version(conn, source, user_id=user_id, is_admin=is_admin)
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                        (applied['skill_id'], applied['version_id']))
    basis = reference_scope._trial_basis(version or {})
    readiness = reference_scope.readiness_identity(conn, (basis or {}).get('members', []))
    row, ws, _ = _owned(conn, root_id, user_id, lock=True)
    attempt = ws['attempts'][request_key]
    if attempt.get('report_blueprint'):
        from app.services.report_blueprint_workspace import set_version_outline
        set_version_outline(conn, version, attempt['report_blueprint'])
    attempt.update(version_id=applied['version_id'], skill_id=applied['skill_id'], reference_readiness=readiness)
    _exact_source(conn, ws, attempt, user_id=user_id, is_admin=is_admin)
    _write(conn, row, ws)
    conn.commit()
    return attempt


async def start_attempt(conn, *, root_id, actor, **payload):
    require_workspace_writes()
    from app.api.v1.skill_test import start_saved_version_preview
    user_id, is_admin = actor.user_id, actor.is_admin
    attempt = reserve_attempt(conn, root_id=root_id, user_id=user_id, is_admin=is_admin, **payload)
    request_key = attempt.get('request_key', payload['request_key'])
    if attempt.get('no_change'):
        return None, attempt['run_id']
    if not attempt.get('version_id'):
        attempt = _prepare_version(conn, root_id, request_key, attempt, user_id=user_id, is_admin=is_admin)
    # Use the publication lock order and keep the reservation selected until
    # the runner inserts and commits its row. The returned stream executes later.
    fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_id=%s FOR SHARE', (attempt['skill_id'],))
    _, ws, adapter = _owned(conn, root_id, user_id, lock=True)
    attempt = ws['attempts'][request_key]
    if _preview(conn, attempt, user_id=user_id, is_admin=is_admin) is not None:
        conn.commit()
        return None, attempt['run_id']
    reserved_current = attempt.get('current_at_reservation', attempt.get('base'))
    still_selected = ws['current'] == reserved_current and (
        attempt['purpose'] in FOLLOW_UP or ws['active_attempt_key'] == request_key)
    if not still_selected or attempt.get('cancelled'):
        raise forms.AuthoringFormError('workspace_attempt_superseded', 409)
    base = attempt.get('base')
    if base and not reserved_current:
        prior = _attempt_for_run(ws, base['run_id'])
        if (prior['version_id'] != base['version_id'] or prior['skill_id'] != attempt['skill_id']
                or not _editable_partial_source(conn, ws, adapter, prior, user_id=user_id, is_admin=is_admin)):
            raise forms.AuthoringFormError('workspace_attempt_invalid', 409)
    if attempt['purpose'] == 'revision':
        _validate_reserved_revision(conn, ws, adapter, request_key, attempt, user_id=user_id, is_admin=is_admin)
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                        (attempt['skill_id'], attempt['version_id']))
    if not version:
        raise forms.AuthoringFormError('workspace_source_changed', 409)
    source, basis = _exact_source(conn, ws, attempt, user_id=user_id, is_admin=is_admin)
    if validate := getattr(adapter, 'validate_trial_confirmation', None):
        validate(ws, attempt, version)
    if validate := getattr(adapter, 'validate_trial_basis', None):
        validate(conn, basis, attempt, user_id=user_id, is_admin=is_admin)
    material = _resolve_material(conn, ws, adapter, attempt['material'], user_id=user_id)
    if resolve_preview := getattr(adapter, 'resolve_preview_material', None):
        material = resolve_preview(conn, ws, material, user_id=user_id)
    launch = getattr(adapter, 'preview_launch_kwargs', None)
    launch_kwargs = launch(ws, attempt, material, user_id=user_id) if launch else {
        'expected_material_revision': material.get('source_revision')}
    if set(launch_kwargs) - {'expected_material_revision', 'workspace_material_binding'}:
        raise forms.AuthoringFormError('workspace_material_invalid', 422)
    author_text = source.authoring_entry.original_text
    if effective_text := getattr(adapter, 'effective_author_text', None):
        author_text = effective_text(author_text, attempt['shape'])
    args = preview_call(skill_id=attempt['skill_id'], version_id=attempt['version_id'], version=version, material=material, adapter=adapter,
                        author_text=author_text, run_values=attempt.get('run_values'))
    try:
        response = await start_saved_version_preview(conn, *args, current_user=actor,
            reserved_run_id=attempt['run_id'], **launch_kwargs)
    except UniqueViolation:
        conn.rollback()
        if _preview(conn, attempt, user_id=user_id, is_admin=is_admin) is None:
            raise
        return None, attempt['run_id']
    return response, attempt['run_id']


def _revision_places(conn, adapter, attempt, version, source_form):
    edits = attempt.get('self_edits') or []
    targets = {edit['target'] for _, edit in edits}
    instructions = adapter.self_edit_instructions(conn, version, targets) if targets else {}
    # A target outside every declared unit is read back against this revision's own shape.
    if targets and (overview := getattr(adapter, 'self_edit_overview', None)):
        instructions.update(overview(version, attempt['shape']))
    return edit_readback(_revision_text(adapter, source_form, attempt['shape']), instructions, edits)


def validate_saved_version_self_edits(conn, version, *, user_id, is_admin):
    if version['is_published']:
        return
    source = reference_scope.meta(version).get('form_source') or {}
    root_id, source_id = source.get('workspace_root_id'), source.get('form_draft_id')
    if not root_id or not source_id:
        return
    private = fetch_one(conn, 'SELECT owner_user_id, assist_json FROM authoring_form_drafts WHERE form_draft_id=%s',
                        (source_id,))
    if not private or (not is_admin and private['owner_user_id'] != user_id):
        raise forms.AuthoringFormError('workspace_source_changed', 409)
    link = (private.get('assist_json') or {}).get('workspace_source') or {}
    if link.get('root_id') != root_id:
        return
    root = forms._owned(conn, root_id, private['owner_user_id'])
    ws = workspace_of(root) or {}
    origin = (ws.get('attempts') or {}).get(link.get('request_key')) or {}
    if not origin.get('self_edits'):
        return
    # The editable workspace and its exact version are independent of the request's run/material.
    if (origin.get('source_draft_id') != source_id
            or origin.get('skill_id') != str(version['skill_id'])
            or origin.get('version_id') != str(version['skill_version_id'])):
        raise forms.AuthoringFormError('workspace_source_changed', 409)
    form, _, _ = _resolve_attempt_source(conn, ws, origin, user_id=user_id, is_admin=is_admin, version=version)
    adapter = require_adapter(ADAPTERS.get(ws['adapter_key']))
    if not all(place['landed'] for place in _revision_places(conn, adapter, origin, version, form)):
        raise forms.AuthoringFormError('workspace_edit_not_landed', 409)


def prepare_revision_preview(conn, *, root_id, user_id, is_admin, **payload):
    require_workspace_writes()
    if payload['purpose'] != 'revision':
        raise forms.AuthoringFormError('workspace_attempt_invalid', 409)
    attempt = reserve_attempt(conn, root_id=root_id, user_id=user_id, is_admin=is_admin, **payload)
    if attempt.get('no_change'):
        return dict(no_change=True, run_id=attempt['run_id'], edits=[])
    request_key = attempt.get('request_key', payload['request_key'])
    if not attempt.get('version_id'):
        attempt = _prepare_version(conn, root_id, request_key, attempt, user_id=user_id, is_admin=is_admin)
    _, ws, adapter = _owned(conn, root_id, user_id, lock=True)
    attempt = ws['attempts'][request_key]
    _validate_reserved_revision(conn, ws, adapter, request_key, attempt, user_id=user_id, is_admin=is_admin)
    form, _ = _exact_source(conn, ws, attempt, user_id=user_id, is_admin=is_admin)
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                        (attempt['skill_id'], attempt['version_id']))
    if not version or version['is_published']:
        raise forms.AuthoringFormError('workspace_source_changed', 409)
    edits = _revision_places(conn, adapter, attempt, version, form)
    conn.commit()
    return dict(request_key=request_key, run_id=attempt['run_id'], version_id=attempt['version_id'], edits=edits)
