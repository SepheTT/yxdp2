"""Host control for the fixed encounter composition (no model calls)."""

from app.services.general_run_persistence import execute_run_write as execute

from app.llm.provider_quota import ProviderQuotaExhausted, CODE as QUOTA_CODE
from copy import deepcopy
import concurrent.futures
import logging
import math
import time
import hashlib
import json
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from psycopg import Error as PGError
from psycopg.errors import LockNotAvailable

from app.core.database import fetch_all, fetch_one, dumps_json, loads_json, utc_now_iso
from app.schemas.skill_runs import BATCH_OBJECT_MAX
from app.core.execution_settings import batch_concurrency
from app.services import workflow_v2_iteration_store as store
from app.services import encounter_skill_run_launch as launch
from app.services.general_workflow_v2_executors import NodeFailure

logger = logging.getLogger(__name__)
CHILD_SECONDS = 300
CONTROL_SECONDS = 600
CANCEL_GRACE_SECONDS = 5
HEARTBEAT_SECONDS = 15
STALE_SECONDS = 60
CHILD_TIMEOUT_CODE = 'workflow_batch_child_still_running'
RECORD_UNAVAILABLE_CODE = 'workflow_batch_record_unavailable'
RECORD_UNAVAILABLE_REASON = '这份病历不存在或当前账号无权查看，未展示其内容'
SOURCE_UPDATED_REASON = '院内数据有更新，请在病历中心确认新版本后重新创建批次。'


def preparation_ready(marker):
    """Historical batches were fully frozen at submission."""
    return marker.get('preparation_state', 'ready') == 'ready'


def require_preparation_ready(marker):
    if not preparation_ready(marker):
        raise HTTPException(409, SOURCE_UPDATED_REASON if marker.get('preparation_state') == 'source_updated'
                            else '病历还在准备，完成后才能检查或导出。')


def require_batch_continuable(marker):
    if marker.get('preparation_state') == 'source_updated':
        raise HTTPException(409, SOURCE_UPDATED_REASON)


def fixed_batch_child(conn, definition):
    """Budget/continue eligibility derives from semantics, never a user flag."""
    from app.services.encounter_batch_workflow import fixed_batch_definition
    from app.services.general_workflow_v2_service import compute_execution_definition_hash
    frozen = (definition.get('frozen_dependencies') or {}).get('skills', {}).get('check_record')
    if (not isinstance(frozen, dict) or not frozen.get('content_hash')
            or not (frozen.get('published_at_freeze') or frozen.get('workspace_step') is True)
            or frozen.get('external_write_capable')):
        return None
    child = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                      (frozen.get('skill_id'), frozen.get('skill_version_id')))
    if not child:
        return None
    try:
        expected = fixed_batch_definition(child)
    except ValueError:
        return None
    if compute_execution_definition_hash(definition) != compute_execution_definition_hash(expected):
        return None
    return frozen


def child_wait_budget(version):
    """Use the pinned material declaration, including template/default limits.

    A missing material plan uses the existing 300s execution default. Invalid
    material declarations fail validation rather than silently shrinking to it.
    """
    frozen = version.get('_runtime_limits')
    if frozen:
        # Packet v2 owns a whole-record clock (apply_budget uses T - 600).
        # item_seconds is one object's formula, not this run's allowance.
        seconds = frozen['T'] - CONTROL_SECONDS if frozen.get('packet_v2') else frozen['item_seconds']
        if (isinstance(seconds, bool) or not isinstance(seconds, (int, float))
                or not math.isfinite(seconds) or not 0 <= seconds <= 432000):
            raise ValueError('workflow_batch_child_budget_invalid')
        return seconds + CANCEL_GRACE_SECONDS
    from app.services.material_blocks.templates import normalize_material_config
    config = normalize_material_config(
        version.get('skill_config') or loads_json(version.get('skill_config_json'), {}),
        version.get('input_schema') or loads_json(version.get('input_schema_json'), {}),
        runtime_mode=version.get('runtime_mode', 'deep_agent'),
        execution_protocol=version.get('execution_protocol', 'tool_runtime_v1'))
    plan = config.get('material_plan')
    from app.services.material_blocks.run_budget import LIMITS
    seconds = min(plan['limits']['max_run_seconds'], LIMITS['max_run_seconds']) if plan else CHILD_SECONDS
    return seconds + CANCEL_GRACE_SECONDS


def batch_budget(count, *, child_seconds=None, concurrency=1):
    if not isinstance(count, int) or not 1 <= count <= BATCH_OBJECT_MAX:
        raise ValueError('workflow_batch_size_invalid')
    if type(concurrency) is not int or concurrency < 1:
        raise ValueError('workflow_batch_concurrency_invalid')
    if child_seconds is None:
        child_seconds = CHILD_SECONDS + CANCEL_GRACE_SECONDS
    if not isinstance(child_seconds, (int, float)) or not math.isfinite(child_seconds) or child_seconds < 0:
        raise ValueError('workflow_batch_child_budget_invalid')
    # Whole waves: fractional waves would cut off the final admitted child.
    return math.ceil(count / concurrency) * child_seconds + CONTROL_SECONDS


def remaining_parent_budget(conn, run_id, budget):
    row = fetch_one(conn, 'SELECT started_at FROM general_runs WHERE run_id=%s', (run_id,))
    from app.services.workflow_item_dispatch import remaining_budget
    return remaining_budget(budget, (row or {}).get('started_at'))


def frozen_children_wait_budget(conn, run_id, baseline, *, formal_only=False):
    """Raw bound limits validate recovery; formal_only gates new growth."""
    rows = fetch_all(conn, '''SELECT r.skill_version_snapshot_json::jsonb->'_runtime_limits' AS limits
        FROM workflow_v2_iteration_items i JOIN general_runs r ON r.run_id=i.child_run_id
        WHERE i.parent_run_id=%s AND i.profile='encounter_batch_v1' ''', (run_id,))
    from app.services.runtime_limits import packet_record_time_pending
    return max([baseline, *(child_wait_budget({'_runtime_limits': row['limits']})
        for row in rows if isinstance(row.get('limits'), dict)
        and (not formal_only or not packet_record_time_pending(row['limits'])))])


def _child_execution_seconds(snapshot):
    from app.services.runtime_limits import execution_seconds, packet_record_time_pending
    frozen = snapshot.get('_runtime_limits')
    seconds = (execution_seconds(frozen, whole_run=True) if packet_record_time_pending(frozen)
               else max(0, child_wait_budget(snapshot) - CANCEL_GRACE_SECONDS))
    if (isinstance(seconds, bool) or not isinstance(seconds, (int, float))
            or not math.isfinite(seconds) or not 0 <= seconds <= 432000):
        raise ValueError('workflow_batch_child_budget_invalid')
    return seconds


def _sync_child_task_clock(task, row):
    from app.services.workflow_item_dispatch import remaining_budget
    snapshot = loads_json(row.get('skill_version_snapshot_json'), {})
    seconds = _child_execution_seconds(snapshot)
    task.timeout_seconds = math.inf if row['status'] == 'queued' else seconds
    if row['status'] == 'running' and row.get('started_at'):
        wait = seconds + CANCEL_GRACE_SECONDS
        task.started_at = time.monotonic() - (wait - remaining_budget(wait, row['started_at']))
    return snapshot


def refresh_parent_child_budget(conn, parent_run_id):
    """Re-read the parent under its row lock; only formal children can grow it."""
    from app.services.material_blocks.transaction import bounded_lock_wait
    from app.services.runtime_limits import parent_seconds
    from app.services.workflow_item_dispatch import remaining_budget
    from app.services.general_workflow_v2_executors import RunCancelled
    with bounded_lock_wait(conn):
        parent = fetch_one(conn, '''SELECT inputs_json,started_at,skill_version_snapshot_json,status,cancel_requested_at
            FROM general_runs WHERE run_id=%s FOR NO KEY UPDATE''', (parent_run_id,))
        if not parent:
            raise NodeFailure('workflow_batch_parent_missing', '批次运行记录缺失')
        if parent.get('cancel_requested_at') or parent['status'] in ('cancel_requested', 'cancelled'):
            raise RunCancelled()
        saved = loads_json(parent['inputs_json'], {})
        current = saved.get('_batch_check')
        if not current or current.get('kind') != 'encounter_batch_v1':
            raise NodeFailure('workflow_batch_marker_missing', '批次执行依据缺失')
        baseline = current.get('child_wait_seconds', CHILD_SECONDS + CANCEL_GRACE_SECONDS)
        seconds = frozen_children_wait_budget(conn, parent_run_id, baseline, formal_only=True)
        grew = seconds > baseline
        if grew:
            current.update(child_wait_seconds=seconds, child_wait_source='frozen_child_runtime_limits',
                budget_seconds=batch_budget(len(current['inputs']['encounters']), child_seconds=seconds,
                    concurrency=current.get('concurrency', batch_concurrency())))
            execute(conn, 'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s', (dumps_json(saved),parent_run_id))
    conn.commit()
    left = remaining_budget(current['budget_seconds'], parent['started_at'])
    return dict(marker=current, grew=grew, remaining_seconds=parent_seconds(left,
        loads_json(parent['skill_version_snapshot_json'], {})))


def _request_timed_child_cancel(conn, ctx, child_id):
    """A returned row means verified not-expired; None always means no veto.

    Cancellation and object freeze serialize on the same run row. A lock
    timeout is unconfirmed and cannot grant a fresh execution allowance.
    """
    from app.services.material_blocks.transaction import bounded_lock_wait
    from app.services.runtime_limits import parent_seconds
    from app.services.workflow_item_dispatch import remaining_budget
    from app.services.general_run_lifecycle_service import request_cancel_intent
    veto = None
    try:
        with bounded_lock_wait(conn):
            row = fetch_one(conn, '''SELECT run_id,status,cancel_requested_at,started_at,skill_version_snapshot_json
                FROM general_runs WHERE run_id=%s FOR NO KEY UPDATE''', (child_id,))
            user_stop = bool(ctx.cancel_probe and ctx.cancel_probe())
            # ctx.deadline may still be derived from an older child estimate.
            # Only the fresh child's hard inherited deadline may veto here;
            # after releasing this row, sync refreshes the parent's formula.
            if row and not user_stop and not row.get('cancel_requested_at'):
                snapshot = loads_json(row.get('skill_version_snapshot_json'), {})
                seconds = _child_execution_seconds(snapshot)
                live = (row['status'] == 'queued' or row['status'] == 'running' and row.get('started_at')
                    and remaining_budget(seconds, row['started_at']) > 0)
                if live and parent_seconds(seconds, snapshot) > 0:
                    veto = row
            if veto is None:
                request_cancel_intent(conn, child_id, source='user' if user_stop else 'time_budget')
    except LockNotAvailable:
        logger.warning('Batch child cancellation write unconfirmed: run row is locked')
        return None
    conn.commit()
    return veto

def require_readable_selection(conn, resources, actor):
    """Cheap admission ACL/binding checks, before a parent or material read."""
    from app.services import patient_record_access as access, patient_record_versions as versions
    denied = []
    for index, resource in enumerate(resources):
        try:
            encounter = access.encounter(conn, resource['encounter_id'], actor)
            version = access.version(conn, resource['version_id'], actor)
            if (version['status'] != 'active' or versions.resolve(conn, encounter['encounter_id'])
                    != versions.resolve(conn, version['encounter_id'])):
                raise HTTPException(404, 'PATIENT_RECORD_SCOPE_INVALID')
        except (HTTPException, ValueError):
            denied.append(dict(position=index + 1, **resource))
    if denied and len(denied) == len(resources):
        positions = '、'.join(str(record['position']) for record in denied)
        raise HTTPException(404, dict(code='BATCH_RECORD_ACCESS_DENIED', records=denied,
            message=f'所选病历均无法读取（第 {positions} 份病历不存在或当前账号无权查看），没有可检查的病历，请重新选择后提交。'))
    return denied


def safe_item_error(exc):
    # No raw exception message, patient name or source text in the parent.
    if isinstance(exc, HTTPException):
        return RECORD_UNAVAILABLE_CODE
    return 'workflow_skill_version_drift' if str(exc) == 'workflow_skill_version_drift' else 'workflow_batch_item_failed'


def stream_launch_freezes(version, run_purpose):
    """Streaming launches freeze a batch before commit under the runtime's own freeze condition.

    The same predicate decides whether the workflow handoff keeps that persisted marker.
    """
    return run_purpose == 'studio_eval' or (
        run_purpose == 'production_review' and bool(int(version.get('is_published') or 0)))


def freeze_batch_if_eligible(conn, run_id, definition, inputs, *, user_id, safe_mode=False, admit_only=False):
    frozen = fixed_batch_child(conn, definition)
    if frozen is None:
        if any(n.get('type') == 'start_input' and any(f.get('type') == 'list<encounter>'
               for f in n.get('config', {}).get('fields', [])) for n in definition.get('nodes', [])):
            row = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,))
            if loads_json((row or {}).get('inputs_json'), {}).get('_batch_check'):
                raise ValueError('workflow_batch_freeze_drift')
        return None
    from app.services.general_workflow_v2_service import coerce_workflow_v2_start_inputs, workflow_v2_hashes
    from app.services.patient_record_publish_service import version_fingerprint
    from app.services.workflow_v2_encounter_input import resource_start_inputs
    from app.services.patient_record_versions import resolve
    parent = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s FOR UPDATE', (run_id,))
    if not parent or parent['user_id'] != user_id:
        raise ValueError('workflow_batch_parent_invalid')
    from app.services import managed_workflow, workspace_material_binding
    workspace_binding = loads_json(parent.get('options_json'), {}).get(workspace_material_binding.KEY) or {}
    hosted = bool(workspace_binding) and 'workspace_step' in frozen
    if hosted:
        # Admission and execution must derive the same inputs from the saved
        # material and exact version, including an empty frozen focus field.
        live = workspace_material_binding.read_binding(conn, parent, user_id=user_id)
        if live is None:
            raise ValueError('workspace_material_binding_invalid')
        adapter, declaration, binding, material = live
        inputs = adapter.workflow_inputs(declaration, binding, material)
    inputs = resource_start_inputs(definition, coerce_workflow_v2_start_inputs(definition, inputs or {}),
                                   resolve_id=lambda identity: resolve(conn, identity), fixed_batch=True)
    resources = inputs['encounters']
    if parent.get('run_purpose') == 'studio_eval' and not hosted:
        from app.services.fixed_batch_authoring import assert_record_version_author
        assert_record_version_author(conn, skill_id=parent['skill_id'],
            version_id=parent['skill_version_id'], user_id=user_id)
    saved_inputs = loads_json(parent.get('inputs_json'), {})
    hashes = workflow_v2_hashes(definition)
    existing = saved_inputs.get('_batch_check')
    child = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                      (frozen['skill_id'], frozen['skill_version_id']))
    fingerprint = managed_workflow.step_fingerprint if hosted else version_fingerprint
    if not child or fingerprint(child) != frozen['content_hash']:
        raise ValueError('workflow_skill_version_drift')
    from app.services.patient_record_skill_input import schema_fields
    shared = {f['key']: saved_inputs.get('general_input', {})[f['key']]
              for f in schema_fields(child) if f.get('decision_input')
              and f['key'] in saved_inputs.get('general_input', {})}
    child_seconds = child_wait_budget(child)
    concurrency = (existing['concurrency'] if existing and 'concurrency' in existing
                   else 1 if hosted and parent['run_purpose'] == 'studio_eval' else min(len(resources), batch_concurrency()))
    budget = batch_budget(len(resources), child_seconds=child_seconds, concurrency=concurrency)
    wrapper = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (parent.get('skill_version_id'),))
    wrapper_hash = version_fingerprint(wrapper) if wrapper else None
    if existing:
        if not admit_only:
            require_preparation_ready(existing)
        if (existing['hashes'] != hashes or existing['inputs'] != inputs
                or existing.get('decision_inputs', {}) != shared
                or existing.get('wrapper_content_hash') != wrapper_hash):
            raise ValueError('workflow_batch_freeze_drift')
        if len(store.items(conn, run_id)) != len(resources):
            raise ValueError('workflow_batch_ledger_incomplete')
        if 'child_wait_seconds' not in existing:
            # Pre-fix batches keep all frozen bindings/reports. Upgrade only
            # host timing metadata after verifying the legacy marker.
            if existing['budget_seconds'] != len(resources) * CHILD_SECONDS + CONTROL_SECONDS:
                raise ValueError('workflow_batch_freeze_drift')
            existing.update(child_wait_seconds=child_seconds, concurrency=concurrency, budget_seconds=budget)
            execute(conn, 'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s', (dumps_json(saved_inputs), run_id))
        else:
            observed = frozen_children_wait_budget(conn, run_id, child_seconds)
            previous = existing['child_wait_seconds']
            if (existing['budget_seconds'] != batch_budget(len(resources), child_seconds=previous, concurrency=concurrency)
                    or previous > observed
                    or (previous != child_seconds and existing.get('child_wait_source') != 'frozen_child_runtime_limits')):
                raise ValueError('workflow_batch_freeze_drift')
            # Historical raw limits validate an existing marker; only a
            # formal denominator can grant a new increase, never the pending cap.
            observed = max(previous, frozen_children_wait_budget(conn, run_id, child_seconds, formal_only=True))
            if observed > previous:
                existing.update(child_wait_seconds=observed, child_wait_source='frozen_child_runtime_limits',
                    budget_seconds=batch_budget(len(resources), child_seconds=observed, concurrency=concurrency))
                execute(conn, 'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s', (dumps_json(saved_inputs), run_id))
        return existing
    # The child policy is global; reject it before item dispatch or persistence.
    child = launch.eligible_child(conn, skill_id=frozen['skill_id'], version_id=frozen['skill_version_id'],
                                  user_id=user_id, **({'workspace_parent': (run_id, 'check_record')} if hosted else {}))
    if fingerprint(child) != frozen['content_hash']:
        raise ValueError('workflow_skill_version_drift')
    from app.services.patient_record_run_context import load_user
    denied = require_readable_selection(conn, resources, load_user(conn, user_id))
    denied_positions = {record['position'] for record in denied}
    from app.services.patient_record_run_context import RECORD_INPUT_BLOCKS, source_requirement
    # Name every record the skill cannot read, so the whole selection can be fixed at once.
    blocked = source_requirement(conn, child,
        [r['version_id'] for index, r in enumerate(resources) if index + 1 not in denied_positions],
        user_id=user_id, refreshable=admit_only)
    if blocked:
        raise HTTPException(409, blocked)
    mapping = next(n for n in definition['nodes'] if n['id'] == 'check_records')['config']['body']['nodes'][0]['config']['input_mapping']
    marker = {'kind': 'encounter_batch_v1', 'inputs': inputs, 'hashes': hashes,
              'wrapper_content_hash': wrapper_hash, 'budget_seconds': budget,
              'child_wait_seconds': child_seconds, 'concurrency': concurrency,
              'wrapper_version_id': parent.get('skill_version_id'),
              'wrapper_published_at_launch': bool(wrapper and int(wrapper.get('is_published') or 0) == 1)}
    if admit_only:
        marker.update(preparation_state='pending', refresh_done=False, child=deepcopy(frozen))
        if hosted:
            marker['workspace_parent'] = [run_id, 'check_record']
    from app.services.decision_rules_lifecycle import declaration as decision_declaration
    if decision_declaration(child) is not None:
        marker['decision_rules'] = decision_declaration(child)
        marker['decision_inputs'] = shared
    # Every valid child and binding is frozen before any child may execute.
    # Item-domain errors roll back their savepoint; storage errors abort all.
    with conn.transaction():
        from app.services.workspace_workflow_result import read_reused_child, reuse_for

        selection = (workspace_binding.get('private') or {}).get('selection') or {}
        for index, resource in enumerate(resources):
            child_id = None
            error = RECORD_UNAVAILABLE_CODE if index + 1 in denied_positions else None
            key = managed_workflow.references.digest(resource)
            if reuse := reuse_for(workspace_binding, key):
                item = selection['objects'][index]
                if error or item['resource'] != resource or not read_reused_child(
                        conn, workspace_binding, item, reuse, user_id=user_id):
                    raise ValueError('workspace_revision_scope_unavailable')
                store.insert(conn, run_id, index, resource, reuse=reuse)
                continue
            try:
                with conn.transaction():
                    if not error and not admit_only:
                        child_inputs = {key: resource if ref['scope'] == 'iteration' else inputs.get(ref['output_key'], '')
                                        for key, ref in mapping.items()}
                        child_inputs.update(shared)
                        child_id = launch.create_child(conn, skill_id=frozen['skill_id'], version_id=frozen['skill_version_id'],
                            inputs=child_inputs, user_id=user_id, parent_run_id=run_id, content_hash=frozen['content_hash'],
                            safe_mode=safe_mode, commit_launch=False,
                            **({'workflow_child': ('check_record', managed_workflow.references.digest(resource))} if hosted else {}))['run_id']
            except (HTTPException, ValueError) as exc:
                if isinstance(exc, HTTPException) and isinstance(exc.detail, dict) and exc.detail.get('code') in RECORD_INPUT_BLOCKS:
                    raise
                logger.info('batch %s item %s rejected during freeze: %s', run_id, index, type(exc).__name__)
                error = safe_item_error(exc)
            store.insert(conn, run_id, index, resource, child_id, error)
        saved_inputs['_batch_check'] = marker
        execute(conn, 'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s', (dumps_json(saved_inputs), run_id))
    return marker


def heartbeat(conn, run_id):
    from app.services.general_run_lifecycle_service import _update_heartbeat_sync
    _update_heartbeat_sync(run_id, conn)
    conn.commit()


def prepare_submitted_batch(conn, run_id):
    """Prepare one admitted batch under the existing session executor lock.

    Source I/O and immutable material reads never retain the parent row lock.
    A child, its binding and its attempt CAS commit together; no model runs here.
    """
    from app.services import patient_record_access as access, patient_record_prerun_refresh as refresh
    from app.services.patient_record_run_context import load_user, RECORD_INPUT_BLOCKS
    from app.services.general_workflow_v2_runtime import _cancel_requested
    from app.services.general_run_lifecycle_service import GeneralRunCancelled
    from app.services.general_workflow_v2_service import workflow_v2_hashes
    from app.services.patient_record_publish_service import version_fingerprint
    from app.services.run_process_retention import require_process_input

    def read():
        row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
        require_process_input(row)
        return row, loads_json(row.get('inputs_json'), {})

    def check_cancel():
        cancelled = _cancel_requested(conn, run_id)
        conn.commit()
        if cancelled:
            raise GeneralRunCancelled('user_stop')

    def save(**changes):
        with conn.transaction():
            row = fetch_one(conn, 'SELECT inputs_json,status,cancel_requested_at FROM general_runs WHERE run_id=%s FOR UPDATE', (run_id,))
            if changes.get('preparation_state') == 'ready' and (row['cancel_requested_at'] or row['status'] == 'cancelled'):
                raise GeneralRunCancelled('user_stop')
            inputs = loads_json(row['inputs_json'], {})
            inputs['_batch_check'].update(changes)
            execute(conn, 'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s', (dumps_json(inputs), run_id))
        conn.commit()

    row, saved = read()
    marker = saved.get('_batch_check') or {}
    require_batch_continuable(marker)
    if preparation_ready(marker):
        conn.commit()
        return
    from app.services.general_run_lifecycle_service import append_general_run_event
    append_general_run_event(conn, run_id, event_type='batch_preparing', status='running', label='正在准备病历')
    conn.commit()
    check_cancel()
    user = load_user(conn, row['user_id'])
    wrapper = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (row['skill_version_id'],))
    definition = loads_json((wrapper or {}).get('compiled_dsl_json'), {})
    frozen = fixed_batch_child(conn, definition)
    if (not frozen or frozen != marker.get('child') or workflow_v2_hashes(definition) != marker['hashes']
            or version_fingerprint(wrapper) != marker['wrapper_content_hash']):
        raise ValueError('workflow_batch_freeze_drift')
    conn.commit()
    if not marker.get('refresh_done'):
        for item in store.items(conn, run_id):
            check_cancel()
            if item['error_code']:
                continue
            try:
                selected = access.version(conn, item['version_id'], user)
                conn.commit()
                # before_launch's existing policy blocks updates only. A failed
                # refresh retains its existing fallback, then normal gates run.
                if selected.get('source_kind') == 'mda_medcase':
                    refresh.before_launch(selected, user)
            except HTTPException as exc:
                if isinstance(exc.detail, dict) and exc.detail.get('error') == 'HIS_SOURCE_UPDATED':
                    save(preparation_state='source_updated')
                    raise HTTPException(409, SOURCE_UPDATED_REASON) from None
                # Per-item live ACL failures retain the existing freeze handling.
                conn.rollback()
            check_cancel()
        save(refresh_done=True)
    mapping = next(n for n in definition['nodes'] if n['id'] == 'check_records')['config']['body']['nodes'][0]['config']['input_mapping']
    inputs = marker['inputs']
    from app.services.patient_record_run_context import source_requirement
    from app.services import managed_workflow, workspace_material_binding
    hosted = workspace_material_binding.KEY in loads_json(row.get('options_json'), {}) and 'workspace_step' in frozen
    workspace_parent = (run_id, 'check_record') if hosted else None
    if marker.get('workspace_parent', list(workspace_parent) if hosted else None) != (
            list(workspace_parent) if hosted else None):
        raise ValueError('workflow_batch_freeze_drift')
    child_version = launch.eligible_child(conn, skill_id=frozen['skill_id'], version_id=frozen['skill_version_id'],
        user_id=user.user_id, workspace_parent=workspace_parent)
    fingerprint = managed_workflow.step_fingerprint if hosted else version_fingerprint
    if fingerprint(child_version) != frozen['content_hash']:
        raise ValueError('workflow_skill_version_drift')
    blocked = source_requirement(conn, child_version,
                                 [item['version_id'] for item in store.items(conn, run_id) if not item['error_code']],
                                 user_id=user.user_id, refreshable=False)
    if blocked:
        raise HTTPException(409, blocked)
    from app.services.patient_record_skill_input import schema_fields
    shared = {f['key']: saved.get('general_input', {})[f['key']] for f in schema_fields(child_version)
              if f.get('decision_input') and f['key'] in saved.get('general_input', {})}
    conn.commit()
    for item in store.items(conn, run_id):
        check_cancel()
        if item['child_run_id'] or item['status'] in ('failed', 'success'):
            continue
        child_inputs = {key: {k: item[k] for k in ('encounter_id', 'version_id')}
                        if ref['scope'] == 'iteration' else inputs.get(ref['output_key'], '')
                        for key, ref in mapping.items()}
        child_inputs.update(shared)
        conn.commit()
        try:
            with conn.transaction():
                child = launch.create_child(conn, skill_id=frozen['skill_id'], version_id=frozen['skill_version_id'],
                    inputs=child_inputs, user_id=user.user_id, parent_run_id=run_id,
                    content_hash=frozen['content_hash'], commit_launch=False,
                    **({'workflow_child': (workspace_parent[1], managed_workflow.references.digest(
                        {key: item[key] for key in ('encounter_id', 'version_id')}))} if hosted else {}))['run_id']
                store.update(conn, item, status='pending', child_run_id=child, retry=True, commit=False)
                # This short lock serializes commit with Stop, after all large
                # reads. A stop committed during preparation rolls this item back.
                stopped = fetch_one(conn, 'SELECT status,cancel_requested_at FROM general_runs WHERE run_id=%s FOR UPDATE', (run_id,))
                if stopped['cancel_requested_at'] or stopped['status'] == 'cancelled':
                    raise GeneralRunCancelled('user_stop')
            conn.commit()
        except (HTTPException, ValueError) as exc:
            conn.rollback()
            if isinstance(exc, HTTPException) and isinstance(exc.detail, dict) and exc.detail.get('code') in RECORD_INPUT_BLOCKS:
                raise
            store.update(conn, item, status='failed', error_code=safe_item_error(exc))
        except BaseException:
            conn.rollback()
            raise
    check_cancel()
    # Recheck the immutable definition after the last preparation commit.
    _, latest = read()
    current = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (row['skill_version_id'],))
    current_child = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (frozen['skill_version_id'],))
    if (version_fingerprint(current) != marker['wrapper_content_hash']
            or workflow_v2_hashes(loads_json(current['compiled_dsl_json'], {})) != marker['hashes']
            or fixed_batch_child(conn, loads_json(current['compiled_dsl_json'], {})) != frozen
            or not current_child or fingerprint(current_child) != frozen['content_hash']):
        raise ValueError('workflow_batch_freeze_drift')
    conn.commit()
    save(preparation_state='ready')
    check_cancel()


def child_row(conn, child_id):
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (child_id,))
    conn.commit()
    if not row:
        raise NodeFailure('workflow_batch_child_missing', '批次子运行记录缺失')
    return row


def request_child_cancel(conn, child_id, *, source='time_budget'):
    """Return whether this attempt committed, not whether prior intent exists."""
    from app.services.material_blocks.transaction import bounded_lock_wait
    from app.services.general_run_lifecycle_service import request_cancel_intent
    try:
        with bounded_lock_wait(conn):
            request_cancel_intent(conn, child_id, source=source)
    except LockNotAvailable:
        # The savepoint has rolled back this attempt. Earlier cancellation
        # intent may already be durable; a lock timeout cannot disprove it.
        return False
    conn.commit()
    return True


def recently_active(row, now=None):
    value = row.get('last_heartbeat_at') or row.get('started_at')
    if not value:
        return False
    try:
        when = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return False
    return when >= (now or datetime.now(timezone.utc)) - timedelta(seconds=STALE_SECONDS)


def wait_child(conn, ctx, child_id, future=None):
    initial = child_row(conn, child_id)
    seconds = child_wait_budget(loads_json(initial.get('skill_version_snapshot_json'), {}))
    deadline = time.monotonic() + max(0, seconds - CANCEL_GRACE_SECONDS)
    cancel_deadline = None
    last_beat = 0
    while True:
        row = child_row(conn, child_id)
        # A stale heartbeat or released DB lock is not terminal proof. A
        # running child is only observed/cancel-requested, never reclassified.
        if row['status'] in ('success', 'failed', 'cancelled'):
            if future is not None:
                try:
                    future.result(timeout=CANCEL_GRACE_SECONDS)
                except PGError:
                    raise  # A child store failure interrupts dispatch, too.
                except concurrent.futures.TimeoutError as exc:
                    raise NodeFailure('workflow_batch_child_still_running', '子执行者尚未确认停止') from exc
                except Exception:
                    if row['status'] == 'success':
                        raise
                    logger.exception('batch child %s failed; persisted terminal is %s', child_id, row['status'])
            return row
        if future is not None and future.done():
            # Exceptions from the child must be surfaced, not converted into
            # a successful batch. Domain failures are recorded per item below.
            future.result()
            raise NodeFailure('workflow_batch_child_not_terminal', '子运行没有保存终态')
        now = time.monotonic()
        if now - last_beat >= HEARTBEAT_SECONDS:
            heartbeat(conn, ctx.parent_run_id)
            last_beat = now
        cancelled = ctx.cancel_probe and ctx.cancel_probe()
        expired = now >= deadline or (ctx.deadline and now >= ctx.deadline)
        if cancelled or expired:
            if cancel_deadline is None:
                request_child_cancel(conn, child_id, source='user' if cancelled else 'time_budget')
                cancel_deadline = now + CANCEL_GRACE_SECONDS
            if now >= cancel_deadline:
                # Local timeout signal; it is not proof of a child terminal.
                if cancelled:
                    from app.services.general_workflow_v2_executors import RunCancelled
                    raise RunCancelled()
                raise NodeFailure('workflow_batch_child_still_running', '子检查已请求停止，尚未确认终止；请稍后继续核对')
        time.sleep(0.05)


def prepare_item(conn, ctx, item):
    if item['status'] == 'success':
        return None
    if not item['child_run_id']:
        from app.services.patient_record_run_context import authorized_version, host_user
        try:
            authorized_version(conn, item['encounter_id'], item['version_id'], host_user(conn, ctx.parent_run_id))
            code = 'workflow_batch_freeze_missing'
        except (HTTPException, ValueError) as exc:
            code = safe_item_error(exc)
        store.update(conn, item, status='failed', error_code=code, retry=True)
        return None
    row = child_row(conn, item['child_run_id'])
    if row['status'] == 'success':
        require_saved_report(row)
        store.update(conn, item, status='success')
        return None
    if row['status'] in ('failed', 'cancelled'):
        from app.services.runtime_limits import retry_block_reason
        if retry_block_reason(loads_json(row.get('output_object_json'), {}), item.get('error_code')):
            return None
        try:
            with conn.transaction():
                child_id = launch.retry_child(conn, item['child_run_id'])
                item = store.update(conn, item, status='pending', child_run_id=child_id, retry=True, commit=False)
            conn.commit()
        except (HTTPException, ValueError) as exc:
            conn.rollback()
            store.update(conn, item, status='failed', error_code=safe_item_error(exc))
            return None
        except NodeFailure as exc:
            if exc.code != CHILD_TIMEOUT_CODE:
                raise
            store.update(conn, item, status='pending', error_code=CHILD_TIMEOUT_CODE)
            return None
        row = child_row(conn, item['child_run_id'])
    if row['status'] not in ('queued', 'running'):
        raise NodeFailure('workflow_batch_child_not_terminal', '子运行状态无法确认')
    return store.update(conn, item, status='running'), row['status'] == 'queued'


def finish_item(conn, item, row):
    if row.get('error_stage') == QUOTA_CODE:
        store.update(conn, item, status='pending', error_code=QUOTA_CODE)
        return True
    if item.get('error_code') == CHILD_TIMEOUT_CODE and row['status'] != 'success':
        store.update(conn, item, status='pending', error_code=CHILD_TIMEOUT_CODE)
        return False
    if row['status'] == 'success':
        require_saved_report(row)
    store.update(conn, item, status='success' if row['status'] == 'success' else 'failed',
                 error_code=None if row['status'] == 'success' else 'workflow_batch_child_failed')
    return False


def _settle_finished_items(conn, run_id, *, child_id=None):
    """Reconcile saved child terminals only while owning the ledger writer lock."""
    with store.executor_lock(conn, run_id) as acquired:
        if not acquired:
            return  # A current controller owns observation and continuation.
        for item in store.items(conn, run_id):
            if (item['profile'] != 'encounter_batch_v1' or item['status'] != 'running'
                    or not item['child_run_id']
                    or (child_id is not None and item['child_run_id'] != child_id)):
                continue
            row = child_row(conn, item['child_run_id'])
            if row['status'] in ('success', 'failed', 'cancelled'):
                finish_item(conn, item, row)


@contextmanager
def _settle_after_executor_exit(ctx):
    submitted = []

    def settled(_future, identity):
        try:
            with ctx.conn_factory() as conn:
                _settle_finished_items(conn, ctx.parent_run_id, child_id=identity)
        except Exception:
            logger.exception('Could not settle finished batch child %s', identity)

    try:
        yield submitted
    except BaseException:
        # Register only AFTER the controller releases its ledger lock. A child
        # can outlive the bounded cancellation drain; observing its Future must
        # not restart it or leave its original ledger row running forever.
        for future, identity in submitted:
            future.add_done_callback(lambda done, identity=identity: settled(done, identity))
        raise


def execute_iteration(ctx, *, control_conn=None):
    """One ledger writer; independent child connections and bounded in-flight work.

    Do not submit the whole list: refill only after terminal results are persisted.
    Cancellation/quota interrupts admission, while already dispatched work retains
    its own persisted terminal state and immutable binding for continuation.
    """
    with _settle_after_executor_exit(ctx) as submitted, \
            (nullcontext(control_conn) if control_conn is not None else ctx.conn_factory()) as conn, \
            store.executor_lock(conn, ctx.parent_run_id) as acquired:
        if not acquired:
            raise NodeFailure('workflow_batch_executor_busy', '该批次已有执行者')
        heartbeat(conn, ctx.parent_run_id)
        items = store.items(conn, ctx.parent_run_id)
        from app.services.workflow_item_dispatch import ItemTask, dispatch_items
        parent = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (ctx.parent_run_id,))
        marker = loads_json((parent or {}).get('inputs_json'), {}).get('_batch_check') or {}
        require_preparation_ready(marker)
        if not any(item['child_run_id'] for item in items):
            raise NodeFailure('workflow_batch_no_runnable_items', '所选病历均未能开始检查，请核对病历权限和准备情况后重试。')
        limit = marker.get('concurrency', batch_concurrency())
        child_seconds = marker.get('child_wait_seconds', CHILD_SECONDS + CANCEL_GRACE_SECONDS)
        last_beat = time.monotonic()

        def run_child(identity):
            with ctx.conn_factory() as child_conn:
                return launch.execute_child(child_conn, identity)

        def sync_budget(task, row):
            from app.services.runtime_limits import packet_record_time_pending
            snapshot = _sync_child_task_clock(task, row)
            frozen = snapshot.get('_runtime_limits')
            if not frozen or packet_record_time_pending(frozen):
                return
            if child_wait_budget(snapshot) <= marker.get('child_wait_seconds', child_seconds):
                return
            updated = refresh_parent_child_budget(conn, ctx.parent_run_id)
            marker.update(updated['marker'])
            ctx.deadline = time.monotonic() + updated['remaining_seconds']

        def observe(task, stopping=False):
            identity = task.key
            item, future = task.data, task.future
            row = child_row(conn, identity)
            sync_budget(task, row)
            if future is not None and future.done():
                try:
                    future.result()
                except PGError:
                    raise
                except (HTTPException, ValueError) as exc:
                    execute(conn, """UPDATE general_runs SET status='failed',error_text=%s,ended_at=%s
                        WHERE run_id=%s AND status='queued' """, (safe_item_error(exc), utc_now_iso(), identity))
                    conn.commit()
                    row = child_row(conn, identity)
                    if row['status'] not in ('failed', 'cancelled'):
                        raise
                except Exception:
                    if row['status'] not in ('failed', 'cancelled'):
                        raise
                # The SELECT may predate the terminal commit that Future.done
                # observed. Re-read after joining the executor before judging it.
                row = child_row(conn, identity)
                if row['status'] not in ('success', 'failed', 'cancelled'):
                    raise NodeFailure('workflow_batch_child_not_terminal', '子运行没有保存终态')
            if row['status'] in ('success', 'failed', 'cancelled') and (future is None or future.done()):
                quota = finish_item(conn, item, row)
                if quota and not stopping:
                    raise ProviderQuotaExhausted()
                return True
            # Billing failure is enough to stop new admissions, even before
            # the executing thread has unwound its DB lock.
            if row.get('error_stage') == QUOTA_CODE and not stopping:
                raise ProviderQuotaExhausted()
            return False

        def check():
            ctx.check_budget()
            if ctx.cancel_probe and ctx.cancel_probe():
                from app.services.general_workflow_v2_executors import RunCancelled
                raise RunCancelled()

        def tick():
            nonlocal last_beat
            if time.monotonic() - last_beat >= HEARTBEAT_SECONDS:
                heartbeat(conn, ctx.parent_run_id)
                last_beat = time.monotonic()

        def start(item, pool):
            ready = prepare_item(conn, ctx, item)
            if not ready:
                return None
            item, queued = ready
            future = pool.submit(run_child, item['child_run_id']) if queued else None
            if future is not None:
                submitted.append((future, item['child_run_id']))
            return ItemTask(item['child_run_id'], item, future)

        def cancel(task, timed_out):
            conn.rollback()
            if timed_out:
                fresh = _request_timed_child_cancel(conn, ctx, task.key)
                if fresh is not None:
                    sync_budget(task, fresh)
                    return False  # Only a locked fresh not-expired observation vetoes.
            else:
                source = ('user' if ctx.cancel_probe and ctx.cancel_probe()
                          else 'time_budget' if ctx.deadline and time.monotonic() >= ctx.deadline else 'unknown')
                if not request_child_cancel(conn, task.key, source=source):
                    logger.warning('Batch child cancellation write unconfirmed: run row is locked')
            if timed_out:
                task.data = store.update(conn, task.data, status='pending', error_code=CHILD_TIMEOUT_CODE)

        dispatch_items(items, concurrency=limit, start=start, observe=observe, cancel=cancel,
                       check=check, tick=tick, timeout_seconds=max(0, child_seconds - CANCEL_GRACE_SECONDS),
                       grace_seconds=CANCEL_GRACE_SECONDS)
        return store.index_projection(conn, ctx.parent_run_id)


def require_saved_report(row):
    if not isinstance(loads_json(row.get('output_object_json'), None), dict):
        raise NodeFailure('workflow_batch_report_missing', '成功子运行缺少已保存报告')


def authorized_parent(conn, run_id, user_id, *, lock=True):
    from app.services.patient_record_run_context import load_user
    actor = load_user(conn, user_id)
    from app.services.material_blocks.transaction import bounded_lock_wait
    with bounded_lock_wait(conn):
        row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s' + (' FOR NO KEY UPDATE' if lock else ''), (run_id,))
    if not row:
        raise HTTPException(404, 'BATCH_NOT_FOUND')
    marker = loads_json(row.get('inputs_json'), {}).get('_batch_check')
    if not marker or marker.get('kind') != 'encounter_batch_v1':
        raise HTTPException(409, 'BATCH_REQUIRED')
    if row['user_id'] != actor.user_id and actor.role != 'admin':
        raise HTTPException(403, 'BATCH_ACCESS_DENIED')
    return row, marker


def item_record_readable(conn, item, actor, user_id):
    """Live per-record ACL; a denied item is redacted, never its siblings."""
    from app.services import patient_record_access as access, patient_record_versions as versions
    from app.services.patient_record_run_access import bound_run_read_access
    try:
        encounter = access.encounter(conn, item['encounter_id'], actor)
        version = access.version(conn, item['version_id'], actor)
        if versions.resolve(conn, encounter['encounter_id']) != versions.resolve(conn, version['encounter_id']):
            return False
        if item['child_run_id']:
            bound, error = bound_run_read_access(conn, item['child_run_id'], user_id)
            if not bound or error:
                return False
    except (HTTPException, ValueError):
        return False
    return True


def batch_parent_access(conn, run_id, user_id):
    """Parent-only gate (owner/admin, live active record reader).

    The parent stores only a status index, so it may be read even when one of
    its records is unavailable; each item's content is gated in ``summary``.
    A batch never falls through to department/shared general-run ACL.
    """
    row = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,))
    if not loads_json((row or {}).get('inputs_json'), {}).get('_batch_check'):
        return False, None
    try:
        authorized_parent(conn, run_id, user_id, lock=False)
        from app.services.patient_record_run_context import load_user
        from app.services.patient_record_access import require_reader
        require_reader(load_user(conn, user_id))
    except (HTTPException, ValueError):
        return True, 'BATCH_RECORD_ACCESS_DENIED'
    return True, None


def batch_read_access(conn, run_id, user_id, *, redact_unreadable_records=False, describe_record_denial=False):
    """Check every record that an export may contain."""
    batch, error = batch_parent_access(conn, run_id, user_id)
    if not batch or error:
        return batch, error
    _, marker = authorized_parent(conn, run_id, user_id, lock=False)
    if not preparation_ready(marker):
        return True, 'BATCH_PREPARATION_INCOMPLETE'
    from app.services.patient_record_run_context import load_user
    actor = load_user(conn, user_id)
    items = store.items(conn, run_id)
    live = batch_result_binding(conn, run_id, user_id)
    if live is not None and len(items) != len(marker['inputs']['encounters']):
        return True, 'BATCH_RECORD_ACCESS_DENIED'
    for item in items:
        if record_result_access(conn, item, live, actor, user_id)[0]:
            continue
        if redact_unreadable_records and _redactable_record(conn, item, live, actor):
            continue
        return True, 'BATCH_RECORD_MEMBER_UNAVAILABLE' if describe_record_denial else 'BATCH_RECORD_ACCESS_DENIED'
    return True, None


def _redactable_record(conn, item, live, actor):
    """Allow a checked placeholder for a workspace record that is no longer readable."""
    if not live:
        return False
    frozen = live[2]['private']['selection']['objects']
    current = live[3]['objects']
    index = item['item_index']
    if (not 0 <= index < min(len(frozen), len(current)) or current[index] is not None
            or frozen[index]['resource'] != {key: item[key] for key in ('encounter_id', 'version_id')}):
        return False

    from app.services import patient_record_access as access

    try:
        access.encounter(conn, item['encounter_id'], actor)
        access.version(conn, item['version_id'], actor)
    except HTTPException as exc:
        return exc.status_code == 404
    return False


def batch_result_binding(conn, run_id, user_id):
    """None is legacy; an empty binding is a hosted run with no readable source."""
    from app.services import workspace_material_binding as bindings

    run = bindings.saved_row(conn, run_id)
    if not run or not bindings.requires_result_readback(run):
        return None
    try:
        live = bindings.read_binding(conn, run, user_id=user_id)
        if live and isinstance(live[3], dict) and isinstance(live[3].get('objects'), list):
            return live
    except (HTTPException, ValueError, OSError, TypeError, KeyError):
        pass
    return ()


def record_result_access(conn, item, live, actor, user_id):
    """Authorize one ledger object and resolve its original child on reuse."""
    if live is None:
        return item_record_readable(conn, item, actor, user_id), None
    from app.services import workspace_material_binding as bindings
    from app.services.workspace_workflow_result import read_reused_child, reuse_for

    objects = live[3]['objects'] if live else []
    index = item['item_index']
    selected = objects[index] if 0 <= index < len(objects) else None
    if not selected or selected['resource'] != {key: item[key] for key in ('encounter_id', 'version_id')}:
        return False, None
    try:
        saved = loads_json(item.get('result_json'), {})
        if not isinstance(saved, dict):
            return False, None
        reuse = saved.get('reuse')
        child_id = item['child_run_id']
        if reuse != reuse_for(live[2], selected['item_key']):
            return False, None
        if reuse:
            if child_id or item['status'] != 'success':
                return False, None
            child = read_reused_child(conn, live[2], selected, reuse, user_id=user_id)
            return bool(child and item_record_readable(conn, {**item, 'child_run_id': child['run_id']},
                                                       actor, user_id)), child
        if not child_id and item['status'] == 'success':
            return False, None
        if child_id:
            child = bindings.saved_row(conn, child_id)
            if not child or child['parent_run_id'] != live[2]['run_id']:
                return False, None
            claim = bindings.read_child_claim(conn, child, user_id=user_id)
            if not claim or claim['object_key'] != selected['item_key']:
                return False, None
        return item_record_readable(conn, item, actor, user_id), None
    except (HTTPException, ValueError, OSError, TypeError, KeyError):
        return False, None


def all_medications_not_applicable(report):
    """Completed scope screening, distinct from missing delivery or judgement.

    This also projects historical zero-issue reports whose analysis_completion
    counted only therapeutic judgements. Preserve that saved field and all gaps.
    Unrelated material gaps do not negate a fully delivered medication ledger.
    """
    from app.services.check_result_completion import ledger_scope_closed
    return ledger_scope_closed(report)


def project_item(item, child, report, *, record_label=None):
    from app.services.runtime_limit_visibility import safe_projection
    result = _project_item(item, child, report, record_label=record_label)
    return safe_projection(_decorate_item_completion, dict(result), item, child, report,
        fallback=result, error_code='completion_projection_failed')


def _decorate_item_completion(result, item, child, report):
    from app.services.check_result_completion import question_report
    from app.services.runtime_limit_visibility import safe_derive as derive
    available = bool(result.get('report_url'))
    version = loads_json((child or {}).get('skill_version_snapshot_json'), {})
    completion = derive(report if available else None, error_target=result,
        status=(child or {}).get('status') or item['status'],
        trace=batch_child_trace(item, child),
        run_id=(child or {}).get('run_id'), version_id=(child or {}).get('skill_version_id'),
        reason=None if available else result.get('safe_reason') or '尚未取得可核验报告', version=version)
    result.update({key: (child or {}).get(key) for key in ('started_at', 'ended_at', 'duration_ms')})
    result['stop_requested'] = bool((child or {}).get('cancel_requested_at'))
    if completion is None:
        return result
    result['result_completion'] = completion
    if available and (completion.get('record_writing') or {}).get('partial_delivery') is True:
        result.update(status='partial', unfinished_scope=[p['reason'] for p in completion['pending']])
    elif available and question_report(report, version):
        result['status'] = 'success' if completion['state'] in ('complete', 'coverage_unknown') else 'not_completed'
        result.update(ledger_status='not_applicable', not_checked_count=None,
            not_applicable_count=None, checked_ok_count=None, class_confirmation_count=None,
            expected_complete=None, analysis_completion='completed' if result['status'] == 'success' else 'not_completed',
            unfinished_scope=[p['reason'] for p in result['result_completion']['pending']])
    from app.services.runtime_limits import retry_block_reason
    blocked = retry_block_reason(report if available else None, item.get('error_code'))
    result['retry_block_reason'] = blocked
    result['retry_available'] = (not blocked and (child or {}).get('status') not in ('queued', 'running', 'cancel_requested')
        and ((item['status'] in ('failed', 'pending') and (child or {}).get('status') != 'success')
            or available and not report.get('decision') and result['result_completion']['state'] == 'incomplete'))
    return result


def batch_child_trace(item, child):
    """A saved timeout ledger can clarify old stops without rewriting history."""
    from app.services.check_result_completion import saved_trace
    trace = saved_trace(child or {})
    if (item.get('error_code') == CHILD_TIMEOUT_CODE and (child or {}).get('status') in ('failed', 'cancelled')
            and (child or {}).get('cancel_requested_at') and not trace.get('_cancel_source')):
        trace = {**trace, '_cancel_source': 'time_budget', '_cancelled': True}
    if ((child or {}).get('status') == 'stopped' and (child or {}).get('cancel_requested_at')
            and trace.get('_cancel_source')):
        trace = {**trace, '_cancelled': True}
    return trace


def child_stop_reason(item, child):
    from app.services.runtime_limits import stop_label
    source = batch_child_trace(item, child).get('_cancel_source')
    label = stop_label({'user': 'user_cancelled', 'time_budget': 'system_time_budget'}.get(source, 'cancelled'))
    if source == 'time_budget' and not (child or {}).get('started_at'):
        return ('还未轮到这份检查，系统因检查时间已用完而请求停止。'
            if (child or {}).get('status') == 'queued' else '还未轮到这份检查，系统因检查时间已用完而停止。')
    return label + '，这份检查尚未完成。'


def timeout_child_state(item, child):
    """Read-time facts for a child whose ledger still carries a wait timeout."""
    if item.get('error_code') != CHILD_TIMEOUT_CODE:
        return {}
    status = (child or {}).get('status')
    if status == 'running':
        return dict(execution_status=status)
    reasons = {
        'cancelled': child_stop_reason(item, child),
        'failed': child_stop_reason(item, child) if (child or {}).get('cancel_requested_at') else '这份检查已失败，尚未完成。',
        'success': None,
        'queued': child_stop_reason(item, child) if (child or {}).get('cancel_requested_at') else '这份检查仍在排队，请稍后查看。',
        'cancel_requested': '已请求取消这份检查，正在等待停止确认。',
    }
    return dict(execution_status=status or item['status'],
        error_code=None if status in ('success', 'failed', 'cancelled') else CHILD_TIMEOUT_CODE,
        safe_reason=reasons.get(status, '尚未确认这份检查的状态，请刷新结果后核对。'))


def _project_item(item, child, report, *, record_label=None):
    """One deterministic projection; missing reports have unknown counts."""
    result = {key: item[key] for key in ('item_index', 'encounter_id', 'version_id', 'child_run_id')}
    result.update(execution_status=(child or {}).get('status') or item['status'], status='not_run', record_label=record_label,
                  report_url=None, issue_count=None, blocked_issue_count=None, not_checked_count=None, not_applicable_count=None, checked_ok_count=None,
                  class_confirmation_count=None, issues=[], summary_notes=[], analysis_completion=None, ledger_status=None, expected_complete=None,
                  record_evidence_status=None, basis_status=None, clinical_review_status=None,
                  tool_calls=[], unfinished_scope=[],
                  error_code=item.get('error_code'), safe_reason=item.get('safe_reason'))
    if item.get('error_code') == CHILD_TIMEOUT_CODE:
        result['status'] = 'not_completed'
        # Keep the outcome/retry contract; only replace stale execution facts.
        result.update(timeout_child_state(item, child))
    elif item['status'] == 'failed' or (child and child['status'] in ('failed', 'cancelled')):
        result['status'] = 'failed'
        if child and (child['status'] == 'cancelled' or child.get('cancel_requested_at')):
            result['safe_reason'] = child_stop_reason(item, child)
        if child and 'PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT' in (child.get('error_text') or ''):
            result.update(error_code='PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT',
                          safe_reason='病历正在被系统整理/占用，请稍后重试')
    if child and child['status'] == 'queued' and child.get('cancel_requested_at'):
        result['safe_reason'] = child_stop_reason(item, child)
    if not child or child['status'] != 'success' or not isinstance(report, dict):
        if item['status'] == 'success':
            result.update(status='failed', error_code='workflow_batch_report_missing', safe_reason='已保存报告不可用')
        return result
    # Report identity must agree with the ledger; no cross-record projection.
    ref = report.get('encounter_ref')
    if (ref != {key: item[key] for key in ('encounter_id', 'version_id')}
            or child.get('run_id') != item['child_run_id']):
        result.update(status='failed', error_code='workflow_batch_report_identity_invalid', safe_reason='报告身份不一致')
        return result
    if isinstance(report.get('decision'), dict):
        return project_decision_item(result, item, child, report)
    if report.get('schema_version') == 'check_items/v1':
        return project_check_items(result,item,child,report)
    saved_trace = loads_json(child.get('trace_json'), {}) or {}
    result['tool_calls'] = (saved_trace.get('agent_trace') or {}).get('tool_calls') or []
    result['unfinished_scope'] = [e.get('reason') or e.get('entry_id') for e in report.get('ledger', []) if e.get('verdict') == 'not_checked']
    result['unfinished_scope'] += [e.get('reason') or e.get('entry_id') for e in report.get('ledger_missing_entries', [])]
    if (saved_trace.get('agent_trace') or {}).get('result_submission'):
        from app.services.common_result_exit_service import verify_submission
        if not verify_submission({'output': child.get('output'), 'output_object': report,
                'trace': saved_trace}, run_id=item['child_run_id'], version_id=child.get('skill_version_id')):
            result.update(status='failed', error_code='workflow_batch_result_submission_invalid',
                safe_reason='子运行提交结果无法验证')
            return result
    if report.get('evidence_floor') is not None:
        result['evidence_floor'] = report['evidence_floor']
        result['evidence_authority'] = 'child_result_submission'
        result['platform_rule_change'] = report.get('platform_rule_change')
    completion = report.get('analysis_completion') or ('partial' if report.get('ledger_status') == 'partial' else 'completed')
    result.update(error_code=None, safe_reason=None)
    result['status'] = {'completed': 'success', 'partial': 'partial', 'not_completed': 'not_completed'}.get(completion, 'success')
    if all_medications_not_applicable(report):
        result['status'] = 'not_applicable'
    result['report_url'] = '/skill-runs/' + child['run_id']
    for key in ('analysis_completion', 'ledger_status', 'record_evidence_status', 'basis_status', 'clinical_review_status'):
        result[key] = report.get(key)
    result['expected_complete'] = (report.get('material_coverage') or {}).get('expected_complete')
    # Preserve all four issue fields and verification states, never infer categories.
    result['issues'] = [{key: issue.get(key) for key in (
        'issue_id', 'problem', 'trigger', 'reasoning', 'recommendation',
        'record_evidence_status', 'basis_status', 'clinical_review_status', 'evidence_floor_verdict', 'evidence_floor_reasons')}
        for issue in report.get('issues', [])]
    from app.services.patient_record_report_presentation import issue_fields, summary_note_text, visible_facts
    result['summary_notes'] = [summary_note_text(report, note) for note in report.get('summary_notes', [])]
    for projected, issue in zip(result['issues'], report.get('issues', [])):
        projected.update(issue_fields(report, issue))
    if (child.get('run_purpose') == 'studio_eval' and result['status'] in ('partial', 'not_completed')
            and (report.get('material_coverage') or {}).get('stop_reason') == 'budget_exhausted'):
        result['safe_reason'] = '这份病历在试跑用量内没查完。建议先选一份内容较少的病历试跑，或缩小检查范围。'
        result['partial_findings'] = []
        for fact in visible_facts(report):
            if fact.get('review_status') != 'needs_manual' or fact.get('record_evidence_status') != 'verified':
                continue
            sources = [{**ref, 'record_evidence_status': 'verified'} for ref in fact.get('record_refs', [])
                if ref.get('version_id') == item['version_id'] and ref.get('source_ref') and ref.get('excerpt')]
            if sources:
                result['partial_findings'].append(dict(fact_id=fact['fact_id'], sources=sources))
    result['blocked_issue_count'] = sum(i['record_evidence_status'] == 'blocked' for i in result['issues'])
    result['issue_count'] = len(result['issues']) - result['blocked_issue_count']
    if result['ledger_status'] != 'not_applicable':
        unchecked = {entry['entry_id'] for entry in report.get('ledger', []) if entry.get('verdict') == 'not_checked'}
        unchecked.update(entry['entry_id'] for entry in report.get('ledger_missing_entries', []))
        result['not_checked_count'] = len(unchecked)
        for verdict, field in (('not_applicable', 'not_applicable_count'), ('no_concern', 'checked_ok_count'), ('class_confirmation_required', 'class_confirmation_count')):
            result[field] = len({entry['entry_id'] for entry in report.get('ledger', []) if entry.get('verdict') == verdict})
    return result


def issue_detail(report, issue, field):
    from app.services.patient_record_report_presentation import issue_fields
    return issue_fields(report, issue)[field]


def summary(conn, run_id, *, user_id):
    row, marker = authorized_parent(conn, run_id, user_id, lock=False)
    _, error = batch_parent_access(conn, run_id, user_id)
    if error:
        raise HTTPException(403, error)
    from app.services.patient_record_run_context import load_user
    actor = load_user(conn, user_id)
    from app.services.patient_record_report_presentation import record_identity
    projected = []
    items = store.items(conn, run_id)
    if len(items) != len(marker['inputs']['encounters']):
        raise HTTPException(409, 'BATCH_LEDGER_INCOMPLETE')
    live = batch_result_binding(conn, run_id, user_id)
    if live == ():
        raise HTTPException(403, 'BATCH_RECORD_ACCESS_DENIED')
    hosted = live is not None
    if live and len(live[3]['objects']) != len(items):
        raise HTTPException(409, 'BATCH_LEDGER_INCOMPLETE')
    for item in items:
        readable, reused_child = record_result_access(conn, item, live, actor, user_id)
        if not readable:
            # Listed, never skipped; no child report, label or identity of that record.
            hidden = project_item({**item, 'status': 'failed'}, None, None, record_label='病历不可查看')
            hidden.update(execution_status=item['status'], error_code=RECORD_UNAVAILABLE_CODE,
                          safe_reason=RECORD_UNAVAILABLE_REASON, record_identity={}, retry_available=False)
            if hosted:
                hidden.update(encounter_id=None, version_id=None, child_run_id=None)
            projected.append(hidden)
            continue
        if reused_child:
            item = {**item, 'child_run_id': reused_child['run_id']}
        child = reused_child or (fetch_one(conn, 'SELECT run_id,parent_run_id,run_purpose,status,output,output_object_json,trace_json,skill_version_id,skill_version_snapshot_json,inputs_json,started_at,ended_at,duration_ms,author_result_json,options_json,cancel_requested_at FROM general_runs WHERE run_id=%s',
                          (item['child_run_id'],)) if item['child_run_id'] else None)
        if child and not reused_child and child['parent_run_id'] != run_id:
            raise HTTPException(409, 'BATCH_CHILD_IDENTITY_INVALID')
        identity = record_identity(conn, item['version_id'])
        projected.append(project_item(item, child, loads_json((child or {}).get('output_object_json'), None),
                                      record_label=identity['label']))
        projected[-1]['record_identity'] = identity
        if reused_child:
            projected[-1].update(reused=True, retry_available=False)
        if projected[-1].get('decision'):
            from app.services.author_result_edits import run_edits
            from app.services.skill_result_view_service import author_view
            from app.services.decision_result_presentation import effective_conclusion, review_state
            edits = run_edits(conn, child['run_id'])
            author = loads_json(child.get('author_result_json'), {}) or {}
            view = author_view(author, edits) if author.get('shape') else None
            projected[-1]['effective_conclusion'] = effective_conclusion(projected[-1]['decision'], view)
            projected[-1].update(review_state(child, max((int(e['revision']) for e in edits), default=0)))
    from app.services.runtime_limit_visibility import safe_batch_counts as batch_counts
    diagnostic = {}
    completion_counts = batch_counts([i.get('result_completion') for i in projected], error_target=diagnostic)
    counts = {status: sum(item['status'] == status for item in projected)
              for status in ('success', 'not_applicable', 'partial', 'not_completed', 'failed', 'not_run')}
    counts.update(total=len(projected), records_with_issues=sum(bool(i['issue_count']) for i in projected),
        issue_count=sum(i['issue_count'] or 0 for i in projected),
        blocked_issue_count=sum(i['blocked_issue_count'] or 0 for i in projected),
        not_checked_count=sum(i['not_checked_count'] or 0 for i in projected),
        class_confirmation_count=sum(i['class_confirmation_count'] or 0 for i in projected),
        not_applicable_count=sum(i['not_applicable_count'] or 0 for i in projected),
        checked_ok_count=sum(i['checked_ok_count'] or 0 for i in projected),
        ledger_not_applicable=sum(i['ledger_status'] == 'not_applicable' for i in projected),
        counts_unknown=sum(i['issue_count'] is None for i in projected),
        scope_undetermined=sum(i['expected_complete'] is False for i in projected))
    if any('checked_object_count' in item for item in projected):
        for key in ('checked_object_count', 'scope_unconfirmed_count'):
            counts[key] = sum(item.get(key, 0) for item in projected)
    if any('preparation_pending_objects' in item for item in projected):
        for key in ('preparation_pending_objects', 'preparation_pending_pairs'):
            counts[key] = sum(item.get(key, 0) for item in projected)
    from app.services.decision_runtime_service import batch_projection
    from app.services.decision_result_presentation import batch_rules
    rules = batch_rules(conn, run_id, projected) if marker.get('decision_rules') else None
    if row.get('process_cleared_at'):
        for item in projected:
            item.update(retry_available=False, retry_block_reason='过程明细已按保留期清理，请整次重跑。')
    if marker.get('preparation_state') == 'source_updated':
        for item in projected:
            item.update(retry_available=False, retry_block_reason=SOURCE_UPDATED_REASON)
    # Original ledger truth, not the current reader's ACL-filtered projection.
    # Historical wrappers could succeed after every child failed admission.
    never_started = (row['status'] in ('success', 'failed', 'cancelled')
        and not row.get('process_cleared_at') and items and not any(i['child_run_id'] for i in items))
    return {**diagnostic, 'kind': 'encounter_batch_summary_v1', 'run_id': run_id, 'status': row['status'],
            **({'execution_status': 'not_run', 'safe_reason': '本批病历均未开始检查，请查看逐份原因后重新提交。'} if never_started else {}),
            'preparation_status': marker.get('preparation_state', 'ready'),
            'owner_user_id': row['user_id'],
            'wrapper_version_id': marker['wrapper_version_id'], 'counts': counts, 'items': projected,
            'completion_counts': completion_counts,
            **({'decision_projection': batch_projection(projected, rules=rules)} if marker.get('decision_rules') or any(i.get('decision') for i in projected) else {}),
            'can_continue': marker.get('preparation_state') != 'source_updated' and not row.get('process_cleared_at') and row['status'] not in ('queued', 'running') and (marker.get('preparation_state') == 'pending' or any(i.get('retry_available') for i in projected)),
            'unfinished': row['status'] in ('queued', 'running') or bool(counts['not_run'])
                          or any(i.get('error_code') == CHILD_TIMEOUT_CODE for i in projected)}


def available_wrapper(conn, *, skill_id, version_id, user_id, trial=False):
    """Select an already validated/published asset. Never create or publish one."""
    from app.core.database import fetch_all
    from app.services.skill_runtime_policy import resolve_runtime_policy
    from app.services.patient_record_run_context import load_user
    from app.services.patient_record_publish_service import version_fingerprint
    actor = load_user(conn, user_id)
    try:
        child = launch.eligible_child(conn, skill_id=skill_id, version_id=version_id, user_id=user_id)
        fingerprint = version_fingerprint(child)
    except ValueError as exc:
        raise HTTPException(409, 'BATCH_PUBLISHED_CHILD_REQUIRED') from exc
    condition = "s.status<>'archived'" if trial else "sv.is_published=1 AND s.status='published'"
    single = fetch_one(conn, 'SELECT authoring_meta_json FROM skill_versions WHERE skill_version_id=%s', (version_id,))
    entry = (loads_json((single or {}).get('authoring_meta_json'), {}) or {}).get('record_batch_entry') or {}
    for candidate in fetch_all(conn, f'''SELECT sv.* FROM skill_versions sv JOIN skills s ON s.skill_id=sv.skill_id
            WHERE sv.runtime_mode='workflow' AND {condition}
            ORDER BY sv.created_at DESC,sv.skill_version_id DESC'''):
        definition = loads_json(candidate.get('compiled_dsl_json'), {})
        if entry.get('skill_id') and candidate['skill_id'] != entry['skill_id']:
            continue
        # An authored flow has its own entry. Use its declaration, even if
        # it has no report settings.
        meta = loads_json(candidate.get('authoring_meta_json'), {}) or {}
        source = meta.get('form_source') or {}
        if not entry.get('skill_id') and (source.get('batch_form') or source.get('workspace_material')):
            continue
        frozen = fixed_batch_child(conn, definition)
        if (not frozen or (frozen['skill_id'], frozen['skill_version_id']) != (skill_id, version_id)
                or frozen['content_hash'] != fingerprint):
            continue
        if trial:
            from app.services.fixed_batch_authoring import assert_record_version_author
            try:
                assert_record_version_author(conn, skill_id=candidate['skill_id'], version_id=candidate['skill_version_id'], user_id=user_id)
            except ValueError:
                continue
            return candidate
        policy = resolve_runtime_policy(conn, candidate['skill_id'], user_id=user_id, is_admin=actor.role == 'admin',
            explicit_version_id=candidate['skill_version_id'], require_general=True, purpose='general_task')
        if policy.get('can_run'):
            return candidate
    raise HTTPException(409, 'BATCH_PUBLISHED_WRAPPER_REQUIRED')


def create_batch(conn, payload, *, user_id):
    from app.services import general_task_service as tasks
    from app.services.patient_record_run_context import load_user
    actor = load_user(conn, user_id)
    chat_launch = None
    # Chat origin is optional; existing non-chat callers may omit the attribute.
    chat_origin = getattr(payload, 'chat_origin', None)
    if chat_origin:
        from app.services.chat_skill_run_service import validate_chat_origin
        if payload.trial:
            raise HTTPException(422, 'chat_skill_run_trial_not_allowed')
        chat_launch = validate_chat_origin(conn, chat_origin, actor=actor,
            requested_skill_id=payload.skill_id, requested_version_id=payload.skill_version_id,
            launch_kind='record_batch', business_request=payload.model_dump(exclude={'chat_origin', 'client_request_id'}))
    if chat_launch is not None:
        from app.services.chat_skill_run_service import lock_and_replay_chat_launch
        replay = lock_and_replay_chat_launch(conn, chat_launch)
        if replay is not None:
            return replay
    key = getattr(payload, 'client_request_id', None) if chat_launch is None else None
    if key:
        request_hash = hashlib.sha256(json.dumps(payload.model_dump(exclude={'chat_origin', 'client_request_id'}),
            ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        lock = int.from_bytes(hashlib.sha256(json.dumps(['batch-submit', user_id, key]).encode()).digest()[:8], 'big', signed=True)
        conn.execute('SELECT pg_advisory_xact_lock(%s)', (lock,))
        previous = fetch_one(conn, '''SELECT run_id,status,inputs_json FROM general_runs
            WHERE user_id=%s AND inputs_json::jsonb->'_batch_submission'->>'client_request_id'=%s
            ORDER BY created_at LIMIT 1''', (user_id, key))
        if previous:
            if loads_json(previous['inputs_json'], {})['_batch_submission']['request_hash'] != request_hash:
                raise HTTPException(409, '同一次提交的内容已变化，请重新提交。')
            authorized_parent(conn, previous['run_id'], user_id, lock=False)
            return dict(run_id=previous['run_id'], status=previous['status'], replayed=True)
    wrapper = available_wrapper(conn, skill_id=payload.skill_id, version_id=payload.skill_version_id, user_id=user_id, trial=payload.trial)
    require_readable_selection(conn, [item.model_dump() for item in payload.encounters], actor)
    from app.services.patient_record_skill_input import schema_fields
    child = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
                      (payload.skill_id, payload.skill_version_id)) if payload.general_input else None
    allowed = {f['key'] for f in schema_fields(child or {}) if f.get('decision_input')}
    if set(payload.general_input) - allowed or set(payload.general_input) & {'encounters', 'focus'}:
        raise HTTPException(422, 'BATCH_USER_INPUT_NOT_DECLARED')
    try:
        with conn.transaction():
            result = tasks._create_general_task_internal(conn, {'skill_id': wrapper['skill_id'],
                'general_input': {**payload.general_input, 'encounters': [item.model_dump() for item in payload.encounters], 'focus': payload.focus}},
                user_id=user_id, is_admin=actor.role == 'admin', skill_version_id=wrapper['skill_version_id'], batch_trial=payload.trial,
                defer_batch_prepare=True, defer_execution=True, commit_launch=False, refresh_source=False,
                **({'chat_launch': chat_launch} if chat_launch is not None else {}))
            if result.get('replayed'):
                return result
            if key:
                saved = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (result['run_id'],))
                inputs = loads_json(saved['inputs_json'], {})
                inputs['_batch_submission'] = dict(client_request_id=key, request_hash=request_hash)
                execute(conn, 'UPDATE general_runs SET inputs_json=%s WHERE run_id=%s', (dumps_json(inputs), result['run_id']))
        conn.commit()
    except ValueError as exc:
        raise HTTPException(409, 'BATCH_INPUT_OR_SKILL_UNAVAILABLE') from exc
    row = fetch_one(conn, 'SELECT input_text,input_files_json,options_json FROM general_runs WHERE run_id=%s', (result['run_id'],))
    task_payload = dict(skill_id=wrapper['skill_id'], input_text=row['input_text'],
        input_files=loads_json(row['input_files_json'], []), options=loads_json(row['options_json'], {}))
    conn.commit()
    try:
        tasks._EXECUTOR.submit(tasks._run_task, result['run_id'], task_payload, dict(wrapper))
    except Exception:
        execute(conn, "UPDATE general_runs SET status='failed',error_text='executor submit failed' WHERE run_id=%s AND status='queued'", (result['run_id'],))
        conn.commit()
        raise
    return result


def continue_batch(conn, run_id, *, user_id, janitor_claimed=False):
    """janitor_claimed: see user_table_review.continue_table; only the lock is rechecked."""
    from app.services import general_task_service as tasks
    from app.services.general_workflow_v2_service import workflow_v2_hashes
    tasks._ensure_skill_runs_create_accept()
    row, marker = authorized_parent(conn, run_id, user_id)
    require_batch_continuable(marker)
    from app.services.run_process_retention import require_process_input
    try: require_process_input(row)
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    # Request actor and original executor actor are separately checked live.
    from app.services.patient_record_run_context import load_user
    original_actor = load_user(conn, row['user_id'])
    if row.get('run_purpose') == 'studio_eval':
        from app.services.fixed_batch_authoring import assert_record_version_author
        assert_record_version_author(conn, skill_id=row['skill_id'], version_id=row['skill_version_id'], user_id=original_actor.user_id)
    version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (row['skill_version_id'],))
    definition = loads_json((version or {}).get('compiled_dsl_json'), {})
    from app.services.patient_record_publish_service import version_fingerprint
    if (fixed_batch_child(conn, definition) is None or workflow_v2_hashes(definition) != marker['hashes']
            or version_fingerprint(version) != marker['wrapper_content_hash']):
        raise HTTPException(409, 'BATCH_FREEZE_DRIFT')
    # This response contains only parent status. Record ACL/parse revalidation
    # is per child, so one revoked/voided item cannot block the remaining items.
    conn.commit()
    with store.executor_lock(conn, run_id) as free:
        row, marker = authorized_parent(conn, run_id, user_id)
        require_batch_continuable(marker)
        try: require_process_input(row)
        except ValueError as exc: raise HTTPException(409, str(exc)) from exc
        live = row['status'] == 'queued' or (row['status'] == 'running' and recently_active(row))
        if not free or (live and not janitor_claimed):
            conn.commit()
            return {'run_id': run_id, 'status': row['status'], 'executor_active': True}
        items = store.items(conn, run_id)
        if not janitor_claimed:
            # Only a user's request may replace a successful but unfinished run.
            # Recovery/janitor continues execution; it never retries such reports.
            children = {i['child_run_id']: fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s',
                (i['child_run_id'],)) for i in items if i['child_run_id']}
            for index, item in enumerate(items):
                child = children.get(item['child_run_id'])
                if child and child['status'] == 'success':
                    report = loads_json(child.get('output_object_json'), {})
                    if project_item(item, child, report)['retry_available']:
                        with conn.transaction():
                            child_id = launch.retry_child(conn, item['child_run_id'], allow_incomplete=True)
                            items[index] = store.update(conn, item, status='pending', child_run_id=child_id, retry=True, commit=False)
        if row['status'] == 'success' and items and all(item['status'] == 'success' for item in items):
            conn.commit()
            return {'run_id': run_id, 'status': row['status'], 'executor_active': False}
        # started_at restarts the queued age clock; the janitor's age rule must
        # not fail a requeued parent that waits for a free executor thread.
        execute(conn, '''UPDATE general_runs SET status='queued',cancel_requested_at=NULL,
            ended_at=NULL,error_text=NULL,error_stage=NULL,started_at=%s WHERE run_id=%s''', (utc_now_iso(), run_id))
        conn.commit()
        payload = {'skill_id': row['skill_id'], 'input_text': row['input_text'],
                   'input_files': loads_json(row['input_files_json'], []),
                   'options': {**loads_json(row['options_json'], {}), '_workflow_inputs': marker['inputs']}}
    # The queued CAS reserves dispatch. Release the session lock before the
    # worker can enter, so an immediate executor does not race this request.
    conn.commit()
    try:
        tasks._EXECUTOR.submit(tasks._run_task, run_id, payload, dict(version))
    except Exception:
        execute(conn, "UPDATE general_runs SET status='failed',error_text='executor submit failed' WHERE run_id=%s AND status='queued'", (run_id,))
        conn.commit()
        raise
    return {'run_id': run_id, 'status': 'queued', 'executor_active': False}


def cancel_batch(conn, run_id, *, user_id):
    row, _ = authorized_parent(conn, run_id, user_id)
    from app.services.material_blocks.transaction import bounded_lock_wait
    from app.services.general_run_lifecycle_service import request_cancel_intent
    with bounded_lock_wait(conn):
        if row['status'] in ('queued', 'running'):
            request_cancel_intent(conn, run_id, source='user', close_queued=True)
            for item in store.items(conn, run_id):
                if item['child_run_id']:
                    request_cancel_intent(conn, item['child_run_id'], source='user')
        current = fetch_one(conn, 'SELECT status,cancel_requested_at FROM general_runs WHERE run_id=%s', (run_id,))
    conn.commit()
    if current['status'] == 'cancelled':
        # Repeating Stop also closes historical rows whose child settled after
        # the old controller had gone. No execution or report is scheduled.
        _settle_finished_items(conn, run_id)
    if current['status'] == 'cancelled' and row['status'] == 'queued':
        from app.services.batch_report_service import ensure_batch_report
        ensure_batch_report(run_id)
    return {'run_id': run_id, 'status': current['status'], 'cancel_requested': bool(current['cancel_requested_at'])}


def active_long_batch(row, now=None):
    """Janitor exemption only for host-frozen, live, finitely bounded batches."""
    marker = loads_json(row.get('inputs_json'), {}).get('_batch_check')
    if not marker or marker.get('kind') != 'encounter_batch_v1' or row['status'] != 'running':
        return False
    now = now or datetime.now(timezone.utc)
    try:
        count = len(marker['inputs']['encounters'])
        if 'child_wait_seconds' in marker:
            from app.services.material_blocks.run_budget import LIMITS
            seconds, concurrency = marker['child_wait_seconds'], marker['concurrency']
            ceiling = (432000 if marker.get('child_wait_source') == 'frozen_child_runtime_limits'
                else max(CHILD_SECONDS, LIMITS['max_run_seconds'])) + CANCEL_GRACE_SECONDS
            if not 0 <= seconds <= ceiling or not 1 <= concurrency <= count:
                return False
            budget = batch_budget(count, child_seconds=seconds, concurrency=concurrency)
        else:
            budget = batch_budget(count, child_seconds=CHILD_SECONDS)
        start = datetime.fromisoformat(row['started_at'])
        return (marker['budget_seconds'] == budget and recently_active(row, now)
                and now < start + timedelta(seconds=budget))
    except (ValueError, TypeError, KeyError):
        return False


def project_check_items(result, item, child, report):
    from app.services.common_result_exit_service import verify_submission
    from app.services.check_items_contract import validate_saved
    trace=loads_json(child.get('trace_json'),{}) or {}
    if not verify_submission(dict(output=child.get('output'),output_object=report,trace=trace),
            run_id=item['child_run_id'],version_id=child.get('skill_version_id'),original_input=loads_json(child.get('inputs_json'),None),check_input=True):
        result.update(status='failed',error_code='workflow_batch_result_submission_invalid',safe_reason='子运行提交结果无法验证')
        return result
    try:
        validate_saved(report)
    except ValueError:
        result.update(status='failed',error_code='workflow_batch_report_invalid',safe_reason='逐项合同无法验证')
        return result
    rows=report['items']; c=report['completion']
    selection = (report.get('preparation_coverage') or {}).get('target_selection') or {}
    unconfirmed = sum(d['state'] == 'unknown' for d in selection.get('decisions', []))
    fixed_coverage = (report.get('preparation_coverage') or {}).get('fixed_calculation')
    fixed_gaps = {(gap['object_id'], gap['check_id']) for gap in fixed_coverage['gaps']} if fixed_coverage else set()
    if fixed_coverage:
        prepared = {obj['object_id'] for obj in report['coverage_snapshot']['objects']
                    if obj.get('source_status') == 'unknown'}
        unconfirmed = len(prepared & {row['object_id'] for row in rows if row['conclusion_code'] == 'not_checked'})
    scope=not unconfirmed and bool(rows) and all(r['conclusion_code'] in ('not_applicable','out_of_scope') for r in rows)
    result.update(status='not_applicable' if scope else {'complete':'success','partial':'partial','not_completed':'not_completed'}[c['status']],
        report_url='/skill-runs/'+child['run_id'],analysis_completion='completed' if c['status']=='complete' else c['status'],
        ledger_status='complete' if c['status']=='complete' else 'partial',expected_complete=not (unconfirmed or fixed_gaps),
        clinical_review_status=report['clinical_review_status'],check_items=deepcopy(rows),completion=deepcopy(c),
        evidence_floor=deepcopy(report['evidence_floor']),schema_version=report['schema_version'],
        coverage_snapshot=deepcopy(report['coverage_snapshot']),error_code=None,safe_reason=None)
    if report.get('object_scope') is not None:
        result['object_scope']=deepcopy(report['object_scope'])
        result['overall_verdict']=report.get('overall_verdict')
    result['issues']=[dict(issue_id=f"{r['object_id']}:{r['check_id']}",problem=r.get('proposed_conclusion') or r['conclusion'],
        trigger=r['object_name']+' · '+r['check_label'],reasoning=r['reason'],recommendation=r['recommendation'],
        original_sources=[dict(b,excerpt=b['quote'],source_kind='basis' if b['role']=='reference_original' else 'record' if b.get('source_kind')=='record' else 'unlocated') for b in r['basis']],evidence_floor_verdict=r['evidence_floor_verdict'],
        clinical_review_status='pending_pharmacist_review',record_evidence_status=r['basis_status']['object_original'],
        basis_status=r['basis_status']['reference_original']) for r in rows
        if r['conclusion_code']=='issue' or r.get('proposed_conclusion_code')=='issue']
    result.update(issue_count=len(result['issues']),blocked_issue_count=0,manual_required_pairs=c['counts']['manual_required'],
        out_of_scope_pairs=c['counts']['out_of_scope'],not_applicable_pairs=c['counts']['not_applicable'],
        record_evidence_status='partial' if any(r['basis_status']['object_original']!='verified' for r in rows) else 'verified',
        basis_status='partial' if any(r['basis_status']['reference_original'] not in ('verified','not_required') for r in rows) else 'verified')
    groups = {}
    for row in rows:
        groups.setdefault(row['object_id'], []).append(row['conclusion_code'])
    # The validated ledger can include completed checks on v1 scope-unknown objects.
    result['not_checked_count'] = sum('not_checked' in codes for codes in groups.values())
    result['not_applicable_count'] = sum(all(code in ('not_applicable', 'out_of_scope') for code in codes)
                                         for codes in groups.values())
    result['checked_ok_count'] = sum(all(code == 'no_concern' for code in codes) for codes in groups.values())
    result['checked_object_count'] = sum(any(code != 'not_checked' for code in codes) for codes in groups.values())
    result['scope_unconfirmed_count'] = unconfirmed
    if fixed_coverage:
        result.update(preparation_pending_objects=len({oid for oid, _ in fixed_gaps}),
            preparation_pending_pairs=len(fixed_gaps))
    result['class_confirmation_count']=0
    result['unfinished_scope']=[r['object_name']+' · '+r['check_label']+'：'+r['reason'] for r in rows if r['conclusion_code'] in ('manual_required','not_checked')]
    result['summary_notes']=[f"逐项：{c['resolved_pairs']}/{c['expected_pairs']} 已核对；需人工 {c['counts']['manual_required']}；宿主补缺 {c['host_missing_pairs']}；待药师审核"]
    return result


def project_decision_item(result, item, child, report):
    from app.services.common_result_exit_service import verify_submission
    trace = loads_json(child.get('trace_json'), {}) or {}
    if not verify_submission(dict(output=child.get('output'), output_object=report, trace=trace),
            run_id=item['child_run_id'], version_id=child.get('skill_version_id')):
        result.update(status='failed', error_code='workflow_batch_result_submission_invalid', safe_reason='子运行计算结果无法验证')
        return result
    d = report['decision']
    result.update(decision=d, status='partial' if d['conclusion']['id'] == 'manual' else 'success',
        report_url='/skill-runs/' + child['run_id'], error_code=None, safe_reason=None,
        issue_count=sum(bool(c['hit_count']) for c in d['checks'].values()),
        blocked_issue_count=0, not_checked_count=sum(c['unknown_count'] != 0 for c in d['checks'].values()),
        checked_ok_count=0, not_applicable_count=0, class_confirmation_count=0,
        analysis_completion='completed', ledger_status='complete', expected_complete=True)
    return result
