"""Shared encounter launch boundary; freeze first, execute a queued child once.

No batch loop, report algorithm or client-supplied authorization lives here.
"""
from contextlib import contextmanager

from app.core.database import fetch_one, loads_json
from app.services import patient_record_run_context as contexts


@contextmanager
def freeze_run(conn, run_id, encounter, *, version=None, expected_content_hash=None):
    """The caller's INSERT and the binding succeed or roll back together."""
    with conn.transaction():
        if expected_content_hash:
            from app.services.patient_record_publish_service import version_fingerprint
            live = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s FOR SHARE',
                             (version['skill_id'], version['skill_version_id']))
            if (not live or int(live.get('is_published') or 0) != 1
                    or version_fingerprint(live) != expected_content_hash
                    or version_fingerprint(version) != expected_content_hash):
                raise ValueError('workflow_skill_version_drift')
        yield
        contexts.bind_run(conn, run_id, **encounter)


def eligible_child(conn, *, skill_id, version_id, user_id, require_published=True):
    from app.services.skill_runtime_policy import resolve_runtime_policy, enforce_runtime_policy
    from app.services.patient_record_publish_service import has_encounter_input
    from app.services.general_workflow_v2_service import child_external_binding_snapshot
    actor = contexts.load_user(conn, user_id)
    policy = resolve_runtime_policy(conn, skill_id, user_id=actor.user_id,
        is_admin=actor.role == 'admin', purpose='production_review',
        explicit_version_id=version_id, require_published_version=require_published)
    enforce_runtime_policy(policy)
    version = policy['version']
    if (version.get('skill_id') != skill_id or version.get('skill_version_id') != version_id
            or (require_published and int(version.get('is_published') or 0) != 1)
            or version.get('runtime_mode') != 'deep_agent'
            or version.get('runtime_status') != 'ready' or not has_encounter_input(version)):
        raise ValueError('workflow_encounter_child_ineligible')
    if any(b.get('effect') == 'write' for b in child_external_binding_snapshot(conn, version)):
        raise ValueError('workflow_encounter_child_external_write')
    return dict(version)


def create_child(conn, *, skill_id, version_id, inputs, user_id, parent_run_id,
                 content_hash, options=None, safe_mode=False):
    from app.services.patient_record_publish_service import version_fingerprint
    from app.services.general_task_service import _create_general_task_internal
    version = eligible_child(conn, skill_id=skill_id, version_id=version_id, user_id=user_id)
    if not content_hash or version_fingerprint(version) != content_hash:
        raise ValueError('workflow_skill_version_drift')
    from app.services.patient_record_skill_input import schema_fields
    resource_keys = [f['key'] for f in schema_fields(version) if f.get('type') == 'encounter']
    if len(resource_keys) != 1 or inputs.get(resource_keys[0]) is None:
        raise ValueError('PATIENT_RECORD_ENCOUNTER_REQUIRED')
    actor = contexts.load_user(conn, user_id)
    return _create_general_task_internal(conn, {'skill_id': skill_id, 'general_input': inputs,
        'safe_mode': safe_mode, 'options': dict(options or {})}, user_id=actor.user_id,
        is_admin=actor.role == 'admin', skill_version_id=version_id,
        defer_execution=True, parent_run_id=parent_run_id, expected_content_hash=content_hash)


def load_frozen_child(conn, run_id):
    """Live ACL and executable hash checks happen before any runtime call."""
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR UPDATE', (run_id,))
    if not row or row.get('status') != 'queued' or not row.get('parent_run_id'):
        raise ValueError('workflow_encounter_child_not_queued')
    if row.get('cancel_requested_at') or row.get('run_purpose') != 'production_review':
        raise ValueError('workflow_encounter_child_not_queued')
    contexts.start_run_context(conn, run_id, lock=True)
    snapshot = loads_json(row.get('skill_version_snapshot_json'), {}) or {}
    if snapshot.get('encounter_published_at_launch') is not True:
        raise ValueError('workflow_encounter_child_ineligible')
    fetch_one(conn, 'SELECT skill_version_id FROM skill_versions WHERE skill_version_id=%s FOR SHARE',
              (row['skill_version_id'],))
    version = eligible_child(conn, skill_id=row['skill_id'], version_id=row['skill_version_id'],
                             user_id=row['user_id'], require_published=False)
    from app.services.patient_record_publish_service import version_fingerprint
    if (snapshot.get('skill_id') != row['skill_id']
            or snapshot.get('skill_version_id') != row['skill_version_id']
            or snapshot.get('encounter_trial_content_hash') != version_fingerprint(version)):
        raise ValueError('workflow_skill_version_drift')
    return row, version


def execute_child(conn, run_id):
    from app.services.general_task_service import run_skill_sync
    # All arguments that affect execution are replaced by persisted host data.
    return run_skill_sync(conn, skill_id='', version={}, input_text='',
        lifecycle_enforcement='active_published', run_purpose='production_review',
        frozen_encounter_run_id=run_id)
