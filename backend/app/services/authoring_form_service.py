"""PG owns saved form input; this service creates no skills or authoring sessions."""
from __future__ import annotations

from uuid import uuid4
from copy import deepcopy

from psycopg.types.json import Jsonb

from app.core.database import fetch_all, fetch_one, loads_json
from app.core.knowledge_reference_policy import is_reference_document
from app.schemas.authoring_form import AuthoringForm, AuthoringFormInput, parse_form
from app.schemas.decision import Decision
from app.services.library_file_service import get_file_or_raise

FORM_SCHEMA_VERSION = 'authoring_form_v1'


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
    waiting = (row.get('assist_json') or {}).get('decision_package_wait')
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
            from app.services.decision_rules_lifecycle import validation, confirmation_valid, chapters
            from app.services.decision_rules import rules_hash
            result['decision_validation'] = validation(form)
            result['decision_hash'] = rules_hash(form.decision) if form.decision else None
            result['decision_confirmed'] = confirmation_valid(form)
            result['decision_chapters'] = chapters(form)
        result['workflow_return_contexts'] = (row.get('generation_json') or {}).get('workflow_return_contexts', {})
        # The assistant's last look and the author's choices travel with the draft, so a reload keeps them.
        result['assist'] = deepcopy(row.get('assist_json') or {})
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


def create_form(conn, *, create_request_id: str, form: AuthoringForm, user_id: str, is_admin: bool = False) -> dict:
    existing = fetch_one(conn, '''SELECT * FROM authoring_form_drafts
        WHERE owner_user_id=%s AND create_request_id=%s''', (user_id, create_request_id))
    if existing:
        # First write wins; retries return the current saved input even after
        # edits, or loss of access to an old file. Never overwrite on POST retry.
        return _project(existing)
    if isinstance(form, AuthoringFormInput):
        form = form.model_copy(update={'decision_confirmation': None, 'decision_chapter_reviews': {}})
    validate_file_references(conn, form, user_id=user_id, is_admin=is_admin)
    row = fetch_one(conn, '''INSERT INTO authoring_form_drafts
        (form_draft_id,owner_user_id,create_request_id,schema_version,form_json)
        VALUES (%s,%s,%s,%s,%s) ON CONFLICT (owner_user_id,create_request_id)
        DO NOTHING RETURNING *''',
        (str(uuid4()), user_id, create_request_id, FORM_SCHEMA_VERSION, Jsonb(form.model_dump())))
    if row is None:
        row = fetch_one(conn, '''SELECT * FROM authoring_form_drafts
            WHERE owner_user_id=%s AND create_request_id=%s''', (user_id, create_request_id))
    return _project(row)


def get_form(conn, *, form_draft_id: str, user_id: str, is_admin: bool = False) -> dict:
    row = _owned(conn, form_draft_id, user_id)
    result = _project(row)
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


def reopen_version_form(conn, *, skill_id: str, version_id: str, create_request_id: str,
                        user_id: str, is_admin: bool = False) -> dict:
    """Resume current work or fork the exact saved source, using existing apply anchors."""
    from app.services.capability_library_service import content_edit_managed_sql, form_version_source, preserved_form_version
    from app.services.authoring_form_compile_service import _generation, _result
    skill = fetch_one(conn, f"SELECT s.*, {content_edit_managed_sql('s.skill_id')} AS content_edit_managed FROM skills s WHERE s.skill_id=%s FOR SHARE", (skill_id,))
    if not skill or not (is_admin or (skill.get('owner_user_id') or skill.get('updated_by')) == user_id):
        raise AuthoringFormError('form_not_found', 404)
    if skill.get('content_edit_managed'):
        raise AuthoringFormError('content_release_managed', 409)
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s', (skill_id, version_id))
    source = form_version_source(version)
    if not source and preserved_form_version(skill, version):
        return _reopen_preserved(conn, skill=skill, version=version, create_request_id=create_request_id,
                                 user_id=user_id, is_admin=is_admin)
    if not source or source.get('mode', 'ability') != 'ability':
        raise AuthoringFormError('form_version_source_unavailable', 409)
    # Skill ACL authorizes reading provenance, never editing another user's draft.
    row = fetch_one(conn, 'SELECT * FROM authoring_form_drafts WHERE form_draft_id=%s FOR UPDATE',
                    (source['form_draft_id'],))
    if not row or (row['owner_user_id'] != user_id and not is_admin):
        raise AuthoringFormError('form_not_found', 404)
    generation = _generation(row, source.get('source_revision'))
    exact = _result(conn, generation, user_id=row['owner_user_id'], is_admin=is_admin) if generation else None
    if not exact or exact['skill_id'] != skill_id or exact['version_id'] != version_id:
        raise AuthoringFormError('form_version_source_unavailable', 409)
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


def _reopen_preserved(conn, *, skill: dict, version: dict, create_request_id: str, user_id: str, is_admin: bool) -> dict:
    """Open a version the form did not build as one prose text; its runtime is kept on generation.

    The draft never changes the version. Resuming prefers the caller's unfinished
    draft on the same exact version, so repeated edit clicks do not pile up copies.
    """
    from app.services.authoring_form_assembler import split_prose
    from app.services.general_authoring_session_service import AuthoringError, project_baseline_snapshot
    skill_id, version_id = str(skill['skill_id']), str(version['skill_version_id'])
    try:
        # Same ACL/format owner the generation uses; a version it cannot project is not editable here.
        projected = project_baseline_snapshot(conn, skill_id=skill_id, version_id=version_id, user_id=user_id, is_admin=is_admin)
    except AuthoringError as exc:
        raise AuthoringFormError('form_version_source_unavailable', 409) from exc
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


def list_forms(conn, *, user_id: str, page: int = 1, page_size: int = 20) -> dict:
    if page < 1 or not 1 <= page_size <= 100:
        raise AuthoringFormError('form_pagination_invalid')
    where = "owner_user_id=%s AND state NOT IN ('published','archived')"
    total = fetch_one(conn, f'SELECT count(*) AS total FROM authoring_form_drafts WHERE {where}', (user_id,))['total']
    rows = fetch_all(conn, f'''SELECT form_draft_id,schema_version,revision,state,created_at,updated_at,
        jsonb_build_object('decision_package_wait',assist_json->'decision_package_wait') AS assist_json,
        jsonb_build_object('name',form_json->'name','processing',form_json->'processing','mode',form_json->'mode') AS form_json
        FROM authoring_form_drafts WHERE {where}
        ORDER BY updated_at DESC, form_draft_id DESC LIMIT %s OFFSET %s''',
        (user_id, page_size, (page - 1) * page_size))
    return {'items': [_project(r, detail=False) for r in rows], 'total': total, 'page': page, 'page_size': page_size}


def update_form(conn, *, form_draft_id: str, expected_revision: int, form: AuthoringForm,
                user_id: str, is_admin: bool = False, preview_run_id: str | None = None, _decision_confirmation=None,
                _chapter_reviews=None) -> dict:
    current = _owned(conn, form_draft_id, user_id, for_update=True)
    if current['revision'] != expected_revision:
        raise AuthoringFormError('form_revision_conflict', 409)
    if current['state'] == 'archived':
        raise AuthoringFormError('form_archived', 409)
    if parse_form(current['form_json']).mode != form.mode and (current.get('generation_json') or {}).get('generations'):
        raise AuthoringFormError('form_mode_change_requires_new_form', 409)
    if preview_run_id is not None:
        return _attach_preview(conn, current, form=form, run_id=preview_run_id, user_id=user_id, expected_revision=expected_revision)
    if isinstance(form, AuthoringFormInput):
        from app.services.decision_rules_lifecycle import questions_hash
        from app.services.decision_rules import rules_hash
        old = parse_form(current['form_json'])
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
    validate_file_references(conn, form, user_id=user_id, is_admin=is_admin)
    row = fetch_one(conn, '''UPDATE authoring_form_drafts
        SET form_json=%s, revision=revision+1, state='editing', updated_at=now()
        WHERE form_draft_id=%s AND owner_user_id=%s AND revision=%s AND state<>'archived'
        RETURNING *''', (Jsonb(form.model_dump()), form_draft_id, user_id, expected_revision))
    if row is None:
        raise AuthoringFormError('form_revision_conflict', 409)
    assist = deepcopy(current.get('assist_json') or {})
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
    _owned(conn, form_draft_id, user_id)
    row = fetch_one(conn, '''UPDATE authoring_form_drafts
        SET state='archived', revision=revision+1, updated_at=now()
        WHERE form_draft_id=%s AND owner_user_id=%s AND revision=%s RETURNING *''',
        (form_draft_id, user_id, expected_revision))
    if row is None:
        raise AuthoringFormError('form_revision_conflict', 409)
    conn.commit()
    invalidate_analyses(user_id=user_id, form_draft_id=form_draft_id, revision=row['revision'])
    # Archive only: never delete library objects or generation recovery data.
    return _project(row)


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


def _attach_preview(conn, current, *, form, run_id, user_id, expected_revision):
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
    generation = _generation(current, current['revision'])
    applied = _result(conn, generation, user_id=user_id, is_admin=False) if generation else None
    run = fetch_one(conn, "SELECT * FROM general_runs WHERE run_id=%s AND user_id=%s AND run_purpose='studio_eval'", (run_id, user_id))
    trial_target = ((applied or {}).get('document_batch_entry') or applied) if form.processing == 'document' else applied
    if (not trial_target or not run or str(run['skill_id']) != trial_target['skill_id']
            or str(run['skill_version_id']) != trial_target['version_id']):
        raise AuthoringFormError('form_preview_mismatch', 422)
    _, error = bound_run_read_access(conn, run_id, user_id)
    if error:
        raise AuthoringFormError('form_preview_unavailable', 403)
    data = deepcopy(current['generation_json'])
    next(g for g in data['generations'] if g['source_revision'] == current['revision'])['preview_run_id'] = run_id
    conn.execute('UPDATE authoring_form_drafts SET generation_json=%s WHERE form_draft_id=%s AND owner_user_id=%s',
                 (Jsonb(data), current['form_draft_id'], user_id))
    return _project({**current, 'generation_json': data})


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
