"""Derive an idempotent fixed record batch from a published single version."""
import logging

from app.core.database import execute, fetch_one, fetch_all, loads_json, dumps_json

logger = logging.getLogger(__name__)


def record_batch_wrapper_versions(conn, *, skill_id):
    """Latest versions of active wrappers registered by any single version.

    Release payloads intentionally omit the backlink, so an upgrade must also
    look through the single's local history. Never revive an archived wrapper.
    """
    return fetch_all(conn, '''SELECT latest.*,s.status,s.visibility_scope,s.department_id,s.owner_user_id
        FROM skills s JOIN LATERAL (
            SELECT * FROM skill_versions WHERE skill_id=s.skill_id
            ORDER BY created_at DESC,skill_version_id DESC LIMIT 1
        ) latest ON TRUE
        WHERE s.status IN ('published','draft') AND NULLIF(s.archived_at,'') IS NULL
        AND NULLIF(s.replaced_by_skill_id,'') IS NULL
        AND EXISTS (SELECT 1 FROM skill_versions source WHERE source.skill_id=%s
            AND COALESCE(NULLIF(source.authoring_meta_json,''),'{}')::jsonb
                #>> '{record_batch_entry,skill_id}' = s.skill_id)
        ORDER BY latest.created_at DESC,latest.skill_version_id DESC''', (skill_id,))


def generated_record_batch_child(conn, version):
    """Both platform provenance and an unchanged fixed shell are required."""
    from app.services.batch_check_service import fixed_batch_child
    if not version or version.get('runtime_mode') != 'workflow':
        return None
    child = fixed_batch_child(conn, loads_json(version.get('compiled_dsl_json'), {}))
    meta = loads_json(version.get('authoring_meta_json'), {}) or {}
    if child and meta.get('general_authoring_draft_id') == f"record-batch:{child['skill_version_id']}":
        return child
    return None


def published_record_batch(conn, *, skill_id, version_id, visibility_scope=None, owner=None):
    """Match the real template/frozen child, including manually published shells."""
    from app.services.batch_check_service import fixed_batch_child
    rows = fetch_all(conn, '''SELECT sv.*,s.visibility_scope,s.owner_user_id FROM skill_versions sv
        JOIN skills s ON s.skill_id=sv.skill_id
        WHERE sv.runtime_mode='workflow' AND sv.is_published=1 AND s.status='published'
        AND NULLIF(s.archived_at,'') IS NULL AND NULLIF(s.replaced_by_skill_id,'') IS NULL
        AND COALESCE(NULLIF(sv.compiled_dsl_json,''),'{}')::jsonb
            #>> '{frozen_dependencies,skills,check_record,skill_id}' = %s
        AND COALESCE(NULLIF(sv.compiled_dsl_json,''),'{}')::jsonb
            #>> '{frozen_dependencies,skills,check_record,skill_version_id}' = %s
        ORDER BY sv.created_at DESC,sv.skill_version_id DESC''', (skill_id, version_id))
    for row in rows:
        if visibility_scope and row.get('visibility_scope') != visibility_scope:
            continue
        if visibility_scope == 'user' and row.get('owner_user_id') != owner:
            continue
        child = fixed_batch_child(conn, loads_json(row.get('compiled_dsl_json'), {}))
        if child and (child['skill_id'], child['skill_version_id']) == (skill_id, version_id):
            return row
    return None


def reconcile_record_batch_after_publish(conn, *, skill_id, version_id):
    """Best effort derivative in the caller's transaction; never commit it here."""
    warnings = []
    try:
        # A nested transaction is a SAVEPOINT, including PostgreSQL errors during
        # draft creation. Publication rejection retains the draft via _follow_publish.
        with conn.transaction():
            entry = materialize_record_batch_after_publish(conn, skill_id=skill_id,
                version_id=version_id, publish_warnings=warnings)
            if entry and not warnings and published_record_batch(conn, skill_id=skill_id, version_id=version_id):
                return dict(status='published', entry=entry, message='病历批量入口已生成并发布')
    except Exception:
        logger.exception('record batch derivation failed for %s/%s', skill_id, version_id)
        return dict(status='warning', reason='generation_failed',
            message='病历批量入口生成失败，单份已导入；可在能力详情点「生成批量草稿」重试')
    return dict(status='warning', reason='publish_failed' if warnings else 'ineligible',
        entry=entry, message='；'.join(warnings) if warnings else
        '该单份版本暂不满足病历批量入口生成条件；可在能力详情点「生成批量草稿」重试')


def materialize_record_batch_after_publish(conn, *, skill_id, version_id, publish_warnings=None):
    from app.services.patient_record_publish_service import has_encounter_input
    from app.services.skill_brief import batch_candidate_for
    from app.services.general_workflow_v2_service import child_external_binding_snapshot
    from app.services.general_authoring_service import (
        apply_general_workflow_v2_draft, revise_general_workflow_v2_version,
        _find_existing_apply, _find_existing_revise_apply, _editor_contract,
    )

    # Match publish_version's lock order: skill, then version. Local publication
    # calls after commit; content activation owns the containing transaction.
    fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_id=%s FOR UPDATE', (skill_id,))
    row = fetch_one(conn, '''SELECT sv.*,s.owner_user_id,s.skill_name,s.visibility_scope FROM skill_versions sv
        JOIN skills s ON s.skill_id=sv.skill_id WHERE sv.skill_id=%s AND sv.skill_version_id=%s
        FOR UPDATE OF sv''', (skill_id, version_id))
    if not row or not has_encounter_input(row) or not row.get('is_published'):
        return None
    from app.services.managed_workflow import private_step
    if private_step(row) is not None:
        return None
    meta = loads_json(row.get('authoring_meta_json'), {}) or {}
    # A matching published shell (including a manual one) wins over a stale or
    # missing backlink. Imported system skills need a system-distributed shell.
    existing = published_record_batch(conn, skill_id=skill_id, version_id=version_id,
        visibility_scope=row.get('visibility_scope'), owner=row.get('owner_user_id'))
    if existing:
        entry = dict(skill_id=existing['skill_id'], version_id=existing['skill_version_id'],
            single_version_id=version_id, **_editor_contract('workflow', existing['skill_id'],
                existing['skill_version_id'], 'general_workflow_v2', is_admin=False))
        meta['record_batch_entry'] = entry
        execute(conn, 'UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s', (dumps_json(meta), version_id))
        return entry
    owner = row.get('owner_user_id')
    if not owner:
        raise ValueError('record_batch_owner_required')
    draft_id = f'record-batch:{version_id}'
    actor = fetch_one(conn, 'SELECT role FROM users WHERE user_id=%s', (owner,)) or {}
    is_admin = actor.get('role') == 'admin'
    wrappers = record_batch_wrapper_versions(conn, skill_id=skill_id)
    inherited_id = (meta.get('record_batch_entry') or {}).get('skill_id')
    previous = next((w for w in wrappers if w['skill_id'] == inherited_id), None)
    previous = previous or next(iter(wrappers), None)
    if previous:
        wrapper_id = previous['skill_id']
        fetch_one(conn, 'SELECT skill_id FROM skills WHERE skill_id=%s FOR UPDATE', (wrapper_id,))
        previous = fetch_one(conn, '''SELECT * FROM skill_versions WHERE skill_id=%s
            ORDER BY created_at DESC,skill_version_id DESC LIMIT 1 FOR UPDATE''', (wrapper_id,))
        child = generated_record_batch_child(conn, previous)
        if not child or child['skill_id'] != skill_id:
            if publish_warnings is not None:
                publish_warnings.append('病历批量入口已由作者修改，未自动跟随单份新版本；请在工作流编辑器中核对并更新')
            return dict(skill_id=wrapper_id, version_id=previous['skill_version_id'],
                **_editor_contract('workflow', wrapper_id, previous['skill_version_id'],
                    'general_workflow_v2', is_admin=is_admin))
        # A failed follow-publish leaves a draft. Reuse it on retry; never add
        # another version or publish an older draft over an author's later edit.
        result = _find_existing_revise_apply(conn, draft_id=draft_id,
            skill_id=wrapper_id, user_id=owner, is_admin=is_admin)
        if result is None and child['skill_version_id'] == version_id:
            result = dict(skill_id=wrapper_id, version_id=previous['skill_version_id'])
    else:
        result = _find_existing_apply(conn, draft_id=draft_id, user_id=owner)
    if result is None:
        # Only structural eligibility here: runtime readiness is enforced when
        # a batch actually runs (eligible_child). A
        # skill that cannot be batched still publishes; it just gets no draft.
        if row.get('runtime_mode') != 'deep_agent' or any(
                b.get('effect') == 'write' for b in child_external_binding_snapshot(conn, row)):
            return None
        try:
            candidate = batch_candidate_for(row, row['skill_name'])
        except ValueError as exc:
            if str(exc) in ('workflow_encounter_child_ineligible', 'workflow_skill_pin_required'):
                return None
            raise
        draft = dict(candidate, draft_id=draft_id, general_authoring_session_id=draft_id,
            request_id=draft_id, workflow_format='general_workflow_v2', authoring_model={})
        if previous:
            result = revise_general_workflow_v2_version(conn, draft=draft, base=previous,
                user_id=owner, is_admin=is_admin)
        else:
            result = apply_general_workflow_v2_draft(conn, draft=draft, user_id=owner, is_admin=is_admin)
    meta['record_batch_entry'] = dict(skill_id=result['skill_id'], version_id=result['version_id'],
        single_version_id=version_id, **_editor_contract('workflow', result['skill_id'], result['version_id'],
            'general_workflow_v2', is_admin=is_admin))
    execute(conn, 'UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s', (dumps_json(meta), version_id))
    _match_distribution(conn, skill_id, result['skill_id'])
    _follow_publish(conn, meta['record_batch_entry'], owner=owner, publish_warnings=publish_warnings)
    return meta['record_batch_entry']


def _match_distribution(conn, single_skill_id, wrapper_skill_id):
    """Drafts start personal; the batch must reach exactly the single's users."""
    execute(conn, '''UPDATE skills w SET visibility_scope=s.visibility_scope,department_id=s.department_id
        FROM skills s WHERE s.skill_id=%s AND w.skill_id=%s''', (single_skill_id, wrapper_skill_id))


def _follow_publish(conn, entry, *, owner, publish_warnings=None):
    from app.services.skill_service import publish_version
    row = fetch_one(conn, 'SELECT is_published FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                    (entry['skill_id'], entry['version_id']))
    if row and row.get('is_published'):
        return
    actor = fetch_one(conn, 'SELECT role FROM users WHERE user_id=%s', (owner,)) or {}
    execute(conn, 'SAVEPOINT record_batch_follow_publish')
    try:
        publish_version(conn, entry['skill_id'], entry['version_id'],
            f"跟随单份版本 {entry['single_version_id']} 自动发布", user_id=owner,
            is_admin=actor.get('role') == 'admin', record_batch_follow_single_version_id=entry['single_version_id'])
    except ValueError:
        execute(conn, 'ROLLBACK TO SAVEPOINT record_batch_follow_publish')
        if publish_warnings is not None:
            publish_warnings.append('病历批量入口暂未发布，单份已发布；可在能力详情点「生成批量草稿」重试')
    finally:
        execute(conn, 'RELEASE SAVEPOINT record_batch_follow_publish')
