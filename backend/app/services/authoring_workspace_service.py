"""Owner of authoring workspace state, requests, and the default working version."""
from copy import deepcopy
from uuid import uuid4

from fastapi import HTTPException
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from app.core.database import fetch_one
from app.services import authoring_form_service as forms
from app.services.authoring_workspace_adapters import ADAPTERS
from app.services.authoring_workspace_core import preview_call, result_digest
from app.services.skill_reference_scope_service import digest

ACTIVE = ('pending', 'queued', 'running')


def workspace_of(row):
    return (row.get('assist_json') or {}).get('workspace')


def _owned(conn, root_id, user_id, *, lock=False):
    row = forms._owned(conn, root_id, user_id, for_update=lock)
    ws = deepcopy(workspace_of(row))
    if not ws or ws['root_id'] != root_id:
        raise forms.AuthoringFormError('workspace_not_found', 404)
    if row['state'] == 'archived':
        raise forms.AuthoringFormError('form_archived', 409)
    return row, ws, ADAPTERS[ws['adapter_key']]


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


def create_workspace(conn, *, create_request_id, adapter_key, form, user_id, is_admin=False):
    adapter = ADAPTERS.get(adapter_key)
    if adapter is None:
        raise forms.AuthoringFormError('workspace_entry_unsupported')
    adapter.check_entry(is_admin=is_admin)
    form = adapter.editable_form(form)
    root = forms.create_form(conn, create_request_id=create_request_id, form=form,
        user_id=user_id, is_admin=is_admin, _workspace=dict(adapter_key=adapter_key,
            workspace_revision=0, create_digest=digest(form.model_dump()), materials={},
            shape=None, attempts={}, active_attempt_key=None, current=None, review_target=None))
    return forms.get_form(conn, form_draft_id=root['form_draft_id'], user_id=user_id, is_admin=is_admin)


def update_workspace(conn, *, root_id, user_id, is_admin=False, expected_workspace_revision, form=None,
                     shape=None, materials=None):
    row, ws, adapter = _owned(conn, root_id, user_id, lock=True)
    _expect(ws, expected_workspace_revision)
    saved_form = forms.parse_form(row['form_json'])
    editable = adapter.editable_form(form) if form is not None else saved_form
    forms.validate_file_references(conn, editable, user_id=user_id, is_admin=is_admin)
    if materials is not None:
        # The server resolves the revision when first selected and rechecks it on later writes.
        ws['materials'] = {key: adapter.resolve_material(conn, value, user_id=user_id)
                           for key, value in materials.items() if value is not None}
    if shape is not None:
        _, ws['shape'] = adapter.prepare_form(editable, shape)
    elif editable.model_dump() != saved_form.model_dump():
        ws['shape'] = None
    ws['active_attempt_key'] = None
    ws['workspace_revision'] += 1
    _write(conn, row, ws, form=editable)
    conn.commit()
    return forms.get_form(conn, form_draft_id=root_id, user_id=user_id, is_admin=is_admin)


def _preview(conn, attempt, *, user_id, is_admin):
    from app.api.v1.skill_test import _project_saved_version_preview
    if not attempt.get('version_id'):
        return None
    run = fetch_one(conn, '''SELECT skill_id, skill_version_id, user_id, run_purpose, parent_run_id
        FROM general_runs WHERE run_id=%s''', (attempt['run_id'],))
    if not run:
        return None
    if (run['run_purpose'] != 'studio_eval' or run['parent_run_id'] or str(run['user_id']) != user_id
            or str(run['skill_id']) != attempt['skill_id'] or str(run['skill_version_id']) != attempt['version_id']):
        raise forms.AuthoringFormError('workspace_run_mismatch', 409)
    return _project_saved_version_preview(conn, attempt['run_id'], user_id=user_id, is_admin=is_admin)


def _advance(conn, root_id, key, preview, *, user_id, is_admin):
    row, ws, adapter = _owned(conn, root_id, user_id, lock=True)
    attempt = ws['attempts'].get(key)
    if not attempt or ws['active_attempt_key'] != key:
        return ws
    pair = dict(version_id=attempt['version_id'], run_id=attempt['run_id'])
    if ws['current'] == pair or not adapter.assess_run(preview):
        return ws
    ws.update(current=pair, skill_id=attempt['skill_id'], review_target=None,
              workspace_revision=ws['workspace_revision'] + 1)
    _write(conn, row, ws)
    conn.commit()
    return ws


def project_workspace(conn, row, *, user_id, is_admin):
    ws = workspace_of(row)
    key = ws['active_attempt_key']
    attempt = ws['attempts'].get(key)
    current = ws.get('current')
    if attempt:
        try:
            preview = _preview(conn, attempt, user_id=user_id, is_admin=is_admin)
        except HTTPException:
            preview = None
        if preview is not None and preview['status'] not in ACTIVE and (
                not current or current['run_id'] != attempt['run_id']):
            if ADAPTERS[ws['adapter_key']].assess_run(preview):
                ws = _advance(conn, ws['root_id'], key, preview, user_id=user_id, is_admin=is_admin)
    adapter = ADAPTERS[ws['adapter_key']]
    materials = {}
    for slot, ref in ws['materials'].items():
        try:
            materials[slot] = adapter.resolve_material(conn, ref, user_id=user_id)
        except (HTTPException, forms.AuthoringFormError):
            continue
    attempts = []
    for app_key, stored in sorted(ws['attempts'].items(), key=lambda item: item[1]['sequence'], reverse=True):
        item = {field: stored.get(field) for field in ('purpose', 'run_id', 'skill_id', 'version_id',
                                                        'expected_workspace_revision')}
        item['active'] = app_key == ws['active_attempt_key']
        try:
            preview = _preview(conn, stored, user_id=user_id, is_admin=is_admin)
        except HTTPException:
            item['status'] = 'unavailable'
        else:
            item['status'] = preview['status'] if preview is not None else 'pending'
        attempts.append(dict(item, request_key=app_key))
    units = []
    preferred = next((a for a in ws['attempts'].values() if (ws['current'] or {}).get('run_id') == a['run_id']),
                     ws['attempts'].get(ws['active_attempt_key']))
    if preferred:
        try:
            preview = _preview(conn, preferred, user_id=user_id, is_admin=is_admin)
        except HTTPException:
            preview = None
        if preview is not None:
            units = adapter.project_result(preferred['run_id'], preview.get('result_view') or {})
    return dict(adapter_key=ws['adapter_key'], workspace_revision=ws['workspace_revision'], materials=materials,
        shape=ws['shape'], current=ws['current'], review_target=ws['review_target'], attempts=attempts,
        units=units, result_digest=result_digest(preferred['run_id'], units) if preferred and preview is not None else None)


def reserve_attempt(conn, *, root_id, user_id, is_admin, request_key, expected_workspace_revision, purpose,
                    base_version_id=None, base_run_id=None):
    row, ws, adapter = _owned(conn, root_id, user_id, lock=True)
    request_hash = digest([expected_workspace_revision, purpose, base_version_id, base_run_id])
    if attempt := ws['attempts'].get(request_key):
        if attempt['request_digest'] != request_hash:
            raise forms.AuthoringFormError('workspace_request_conflict', 409)
        conn.commit()
        return attempt
    _expect(ws, expected_workspace_revision)
    if purpose != 'initial' or base_version_id or base_run_id or ws['current']:
        raise forms.AuthoringFormError('workspace_attempt_invalid', 409)
    material = ws['materials'].get('primary')
    if material is None:
        raise forms.AuthoringFormError('workspace_material_required', 409)
    adapter.resolve_material(conn, material, user_id=user_id)
    editable = forms.parse_form(row['form_json'])
    prepared, _ = adapter.prepare_form(editable, ws['shape'])
    source = forms.create_form(conn, create_request_id=str(uuid4()), form=prepared,
        user_id=user_id, is_admin=is_admin, _workspace_source=dict(root_id=root_id, request_key=request_key))
    attempt = dict(purpose=purpose, request_digest=request_hash, source_draft_id=source['form_draft_id'],
                   run_id=str(uuid4()), material=material, sequence=len(ws['attempts']),
                   expected_workspace_revision=expected_workspace_revision)
    ws['attempts'][request_key] = attempt
    ws.update(active_attempt_key=request_key, workspace_revision=ws['workspace_revision'] + 1)
    _write(conn, row, ws)
    conn.commit()
    return attempt


def _prepare_version(conn, root_id, request_key, attempt, *, user_id, is_admin):
    from app.services import authoring_form_compile_service as compile_form
    from app.services.authoring_assist_service import confirm_form_shape
    source_id = attempt['source_draft_id']
    source = forms._owned(conn, source_id, user_id, for_update=True)
    if (source.get('assist_json') or {}).get('workspace_source') != dict(root_id=root_id, request_key=request_key):
        raise forms.AuthoringFormError('workspace_source_changed', 409)
    form = forms.parse_form(source['form_json'])
    revision = source['revision']
    if not form.author_shape_confirmation:
        confirmed = confirm_form_shape(conn, form_draft_id=source_id, expected_revision=revision,
            shape=form.author_shape, user_id=user_id, is_admin=is_admin, _workspace=True)
        revision = confirmed['revision']
    prepared = compile_form.prepare_form(conn, form_draft_id=source_id, expected_revision=revision,
        user_id=user_id, is_admin=is_admin, _workspace=True)
    if prepared.get('issues') or not prepared.get('prepared_hash'):
        raise forms.AuthoringFormError('workspace_prepare_failed', detail=prepared.get('issues') or 'workspace_prepare_failed')
    applied = compile_form.generate_form(conn, form_draft_id=source_id, expected_revision=revision,
        prepared_hash=prepared['prepared_hash'], checks_review_hash=prepared['checks_review_hash'],
        user_id=user_id, is_admin=is_admin, _workspace=True)
    row, ws, _ = _owned(conn, root_id, user_id, lock=True)
    attempt = ws['attempts'][request_key]
    attempt.update(version_id=applied['version_id'], skill_id=applied['skill_id'])
    _write(conn, row, ws)
    conn.commit()
    return attempt


async def start_attempt(conn, *, root_id, actor, **payload):
    from app.api.v1.skill_test import start_saved_version_preview
    user_id, is_admin = actor.user_id, actor.is_admin
    attempt = reserve_attempt(conn, root_id=root_id, user_id=user_id, is_admin=is_admin, **payload)
    request_key = payload['request_key']
    if not attempt.get('version_id'):
        attempt = _prepare_version(conn, root_id, request_key, attempt, user_id=user_id, is_admin=is_admin)
    if _preview(conn, attempt, user_id=user_id, is_admin=is_admin) is not None:
        return None, attempt['run_id']
    _, ws, adapter = _owned(conn, root_id, user_id, lock=True)
    if ws['active_attempt_key'] != request_key:
        raise forms.AuthoringFormError('workspace_attempt_superseded', 409)
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                        (attempt['skill_id'], attempt['version_id']))
    source = forms._owned(conn, attempt['source_draft_id'], user_id)
    if not version:
        raise forms.AuthoringFormError('workspace_source_changed', 409)
    material = adapter.resolve_material(conn, attempt['material'], user_id=user_id)
    args = preview_call(skill_id=attempt['skill_id'], version_id=attempt['version_id'], version=version, material=material, adapter=adapter,
                        author_text=forms.parse_form(source['form_json']).authoring_entry.original_text)
    conn.commit()
    try:
        response = await start_saved_version_preview(conn, *args, current_user=actor,
            reserved_run_id=attempt['run_id'], expected_material_revision=material['source_revision'])
    except UniqueViolation:
        conn.rollback()
        if _preview(conn, attempt, user_id=user_id, is_admin=is_admin) is None:
            raise
        return None, attempt['run_id']
    return response, attempt['run_id']
