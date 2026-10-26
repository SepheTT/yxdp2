"""Generate an idempotent fixed record batch draft from a committed publication."""
from app.core.database import execute, fetch_one, loads_json, dumps_json


def materialize_record_batch_after_publish(conn, *, skill_id, version_id, publish_warnings=None):
    from app.services.patient_record_publish_service import has_encounter_input
    from app.services.skill_brief import batch_candidate_for
    from app.services.general_workflow_v2_service import child_external_binding_snapshot
    from app.services.general_authoring_service import apply_general_workflow_v2_draft, _find_existing_apply, _editor_contract

    # Serialize automatic generation and retries on the source version. The
    # caller owns a transaction separate from the completed publication.
    row = fetch_one(conn, '''SELECT sv.*,s.owner_user_id,s.skill_name FROM skill_versions sv
        JOIN skills s ON s.skill_id=sv.skill_id WHERE sv.skill_id=%s AND sv.skill_version_id=%s
        FOR UPDATE OF sv''', (skill_id, version_id))
    if not row or not has_encounter_input(row) or not row.get('is_published'):
        return None
    meta = loads_json(row.get('authoring_meta_json'), {}) or {}
    # Transported content must use its own deployment payload, as table batches do.
    if meta.get('content_release'):
        return None
    # authoring_meta is inherited by later versions; an entry pinned to another
    # version is not this version's batch draft.
    if (meta.get('record_batch_entry') or {}).get('single_version_id') == version_id:
        _follow_publish(conn, meta['record_batch_entry'], owner=row.get('owner_user_id'), publish_warnings=publish_warnings)
        return meta['record_batch_entry']
    owner = row.get('owner_user_id')
    if not owner:
        raise ValueError('record_batch_owner_required')
    draft_id = f'record-batch:{version_id}'
    actor = fetch_one(conn, 'SELECT role FROM users WHERE user_id=%s', (owner,)) or {}
    is_admin = actor.get('role') == 'admin'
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
        result = apply_general_workflow_v2_draft(conn, draft=draft, user_id=owner, is_admin=is_admin)
    meta['record_batch_entry'] = dict(skill_id=result['skill_id'], version_id=result['version_id'],
        single_version_id=version_id, **_editor_contract('workflow', result['skill_id'], result['version_id'],
            'general_workflow_v2', is_admin=is_admin))
    execute(conn, 'UPDATE skill_versions SET authoring_meta_json=%s WHERE skill_version_id=%s', (dumps_json(meta), version_id))
    _follow_publish(conn, meta['record_batch_entry'], owner=owner, publish_warnings=publish_warnings)
    return meta['record_batch_entry']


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
