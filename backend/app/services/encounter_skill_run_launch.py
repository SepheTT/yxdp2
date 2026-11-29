"""Shared encounter launch boundary; freeze first, execute a queued child once.

No batch loop, report algorithm or client-supplied authorization lives here.
"""

from app.services.general_run_persistence import execute_run_write as execute

from contextlib import contextmanager

from app.core.database import fetch_one, loads_json
from app.services import patient_record_run_context as contexts


@contextmanager
def freeze_run(conn, run_id, encounter, *, version=None, expected_content_hash=None, expected_material_revision=None,
               workspace_child=False):
    """The caller's INSERT and the binding succeed or roll back together."""
    with conn.transaction():
        if expected_content_hash:
            from app.services.patient_record_publish_service import version_fingerprint
            from app.services.managed_workflow import step_fingerprint
            live = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s FOR SHARE',
                             (version['skill_id'], version['skill_version_id']))
            fingerprint = step_fingerprint if workspace_child else version_fingerprint
            if (not live or (not workspace_child and int(live.get('is_published') or 0) != 1)
                    or fingerprint(live) != expected_content_hash or fingerprint(version) != expected_content_hash):
                raise ValueError('workflow_skill_version_drift')
        yield
        context = contexts.bind_run(conn, run_id, **encounter)
        if expected_material_revision is not None and str(context['parse_run_id']) != expected_material_revision:
            raise ValueError('workspace_material_changed')
        from app.services.runtime_limits import freeze_bound_record_limits
        freeze_bound_record_limits(conn, run_id, context)


def eligible_child(conn, *, skill_id, version_id, user_id, require_published=True, workspace_parent=None):
    from app.services.skill_runtime_policy import resolve_runtime_policy, enforce_runtime_policy
    from app.services.patient_record_publish_service import has_encounter_input
    from app.services.general_workflow_v2_service import child_external_binding_snapshot
    actor = contexts.load_user(conn, user_id)
    if workspace_parent:
        from app.services.managed_workflow import parent_step

        _, _, version = parent_step(conn, parent_run_id=workspace_parent[0], node_id=workspace_parent[1],
                                     user_id=user_id, lock=True, starting=True)
    else:
        policy = resolve_runtime_policy(conn, skill_id, user_id=actor.user_id,
            is_admin=actor.role == 'admin', purpose='production_review',
            explicit_version_id=version_id, require_published_version=require_published)
        enforce_runtime_policy(policy)
        version = policy['version']
    if (version.get('skill_id') != skill_id or version.get('skill_version_id') != version_id
            or (require_published and not workspace_parent and int(version.get('is_published') or 0) != 1)
            or version.get('runtime_mode') != 'deep_agent'
            or version.get('runtime_status') != 'ready' or not has_encounter_input(version)):
        raise ValueError('workflow_encounter_child_ineligible')
    if any(b.get('effect') == 'write' for b in child_external_binding_snapshot(conn, version)):
        raise ValueError('workflow_encounter_child_external_write')
    return dict(version)


def create_child(conn, *, skill_id, version_id, inputs, user_id, parent_run_id,
                 content_hash, options=None, safe_mode=False, commit_launch=True, workflow_child=None):
    from app.services.patient_record_publish_service import version_fingerprint
    from app.services.managed_workflow import step_fingerprint
    from app.services.general_task_service import _create_general_task_internal
    version = eligible_child(conn, skill_id=skill_id, version_id=version_id, user_id=user_id,
        **({'workspace_parent': (parent_run_id, workflow_child[0])} if workflow_child else {}))
    fingerprint = step_fingerprint if workflow_child else version_fingerprint
    if not content_hash or fingerprint(version) != content_hash:
        raise ValueError('workflow_skill_version_drift')
    from app.services.patient_record_skill_input import schema_fields
    resource_keys = [f['key'] for f in schema_fields(version) if f.get('type') == 'encounter']
    if len(resource_keys) != 1 or inputs.get(resource_keys[0]) is None:
        raise ValueError('PATIENT_RECORD_ENCOUNTER_REQUIRED')
    actor = contexts.load_user(conn, user_id)
    return _create_general_task_internal(conn, {'skill_id': skill_id, 'general_input': inputs,
        'safe_mode': safe_mode, 'options': dict(options or {})}, user_id=actor.user_id,
        is_admin=actor.role == 'admin', skill_version_id=version_id,
        defer_execution=True, parent_run_id=parent_run_id, expected_content_hash=content_hash,
        commit_launch=commit_launch, **({'workflow_child': workflow_child} if workflow_child else {}))


def load_frozen_child(conn, run_id):
    """Live ACL and executable hash checks happen before any runtime call."""
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR UPDATE', (run_id,))
    if not row or row.get('status') != 'queued' or not row.get('parent_run_id'):
        raise ValueError('workflow_encounter_child_not_queued')
    from app.services.workspace_material_binding import read_child_claim
    claim = read_child_claim(conn, row, user_id=row['user_id'])
    if row.get('cancel_requested_at') or (not claim and row.get('run_purpose') != 'production_review'):
        raise ValueError('workflow_encounter_child_not_queued')
    contexts.start_run_context(conn, run_id, lock=True)
    snapshot = loads_json(row.get('skill_version_snapshot_json'), {}) or {}
    if not claim and snapshot.get('encounter_published_at_launch') is not True:
        raise ValueError('workflow_encounter_child_ineligible')
    fetch_one(conn, 'SELECT skill_version_id FROM skill_versions WHERE skill_version_id=%s FOR SHARE',
              (row['skill_version_id'],))
    version = eligible_child(conn, skill_id=row['skill_id'], version_id=row['skill_version_id'],
                             user_id=row['user_id'], require_published=False,
                             **({'workspace_parent': (row['parent_run_id'], claim['node_id'])} if claim else {}))
    from app.services.patient_record_publish_service import version_fingerprint
    if (snapshot.get('skill_id') != row['skill_id']
            or snapshot.get('skill_version_id') != row['skill_version_id']
            or snapshot.get('encounter_trial_content_hash') != version_fingerprint(version)):
        raise ValueError('workflow_skill_version_drift')
    return row, version


def execute_child(conn, run_id):
    from app.services.general_task_service import run_skill_sync
    from app.services.workflow_v2_iteration_store import executor_lock
    # All arguments that affect execution are replaced by persisted host data.
    with executor_lock(conn, run_id) as acquired:
        if not acquired:
            raise ValueError('workflow_encounter_child_already_running')
        return run_skill_sync(conn, skill_id='', version={}, input_text='',
            lifecycle_enforcement='active_published', run_purpose='production_review',
            frozen_encounter_run_id=run_id)


def retry_child(conn, run_id, *, allow_incomplete=False):
    from app.services.workflow_v2_iteration_store import executor_lock
    from app.services.general_workflow_v2_executors import NodeFailure
    with executor_lock(conn, run_id) as free:
        if not free:
            raise NodeFailure('workflow_batch_child_still_running', '旧子执行者尚未确认停止')
        return _retry_child(conn, run_id, allow_incomplete=allow_incomplete)


def _retry_child(conn, run_id, *, allow_incomplete=False):
    """Clone the original host freeze; never bind against a newer parse/plan."""
    import uuid
    from app.core.database import dumps_json, utc_now_iso
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR UPDATE', (run_id,))
    from app.services.runtime_limit_visibility import safe_for_saved_run as for_saved_run
    incomplete = for_saved_run(row) if row and allow_incomplete and row['status'] == 'success' else None
    if not row or (row['status'] not in ('failed', 'cancelled')
            and not (incomplete and incomplete['state'] == 'incomplete')):
        raise ValueError('workflow_encounter_child_not_terminal')
    context, _, _ = contexts.start_run_context(conn, run_id, lock=True)
    from app.services.workspace_material_binding import KEY, STEP_KEY, read_child_claim
    claim = read_child_claim(conn, row, user_id=row['user_id'])
    version = eligible_child(conn, skill_id=row['skill_id'], version_id=row['skill_version_id'],
                             user_id=row['user_id'], require_published=False,
                             **({'workspace_parent': (row['parent_run_id'], claim['node_id'])} if claim else {}))
    from app.services.patient_record_publish_service import version_fingerprint
    snapshot = loads_json(row['skill_version_snapshot_json'], {})
    if snapshot.get('encounter_trial_content_hash') != version_fingerprint(version):
        raise ValueError('workflow_skill_version_drift')
    identity = str(uuid.uuid4())
    columns = ('skill_id', 'skill_version_id', 'user_id', 'engine_profile', 'input_text',
        'input_files_json', 'inputs_json', 'options_json', 'skill_snapshot_json',
        'skill_version_snapshot_json', 'runtime_mode', 'execution_protocol',
        'bound_files_snapshot_json', 'caller_is_admin', 'file_role_context_snapshot',
        'parent_run_id', 'department_id', 'visibility_scope', 'run_purpose')
    execute(conn, f'''INSERT INTO general_runs(run_id,status,created_at,{','.join(columns)})
        SELECT %s,'queued',%s,{','.join(columns)} FROM general_runs WHERE run_id=%s''',
        (identity, utc_now_iso(), run_id))
    # Stop provenance belongs to the old attempt, just like its timestamp.
    execute(conn, "UPDATE general_runs SET options_json=(COALESCE(options_json,'{}')::jsonb - '_cancel_source')::text WHERE run_id=%s", (identity,))
    if claim:
        from app.services.skill_reference_scope_service import digest, RUN_KEY

        options = loads_json(row['options_json'], {})
        options.pop('_cancel_source', None)
        claim['run_id'] = identity
        options[STEP_KEY] = claim
        if KEY in options:
            options[KEY].update(run_id=identity, parent_step_digest=digest(claim))
        if RUN_KEY in options:
            options[RUN_KEY]['run_id'] = identity
        execute(conn, 'UPDATE general_runs SET options_json=%s WHERE run_id=%s', (dumps_json(options), identity))
    context['general_run_id'] = identity
    execute(conn, '''INSERT INTO encounter_run_bindings(run_id,encounter_id,version_id,context_json,created_at)
        VALUES(%s,%s,%s,%s,%s)''', (identity, context['encounter_id'], context['version_id'],
                                  dumps_json(context), utc_now_iso()))
    return identity
