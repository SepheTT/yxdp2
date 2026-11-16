"""Explicit, single-segment recovery. All mutations use the preparation lock.

Old ledger rows and fee reservations are immutable. Only a confirmed new run
may append a send; successful appended rows can be adopted by ordinary runs.
"""
from copy import deepcopy
from uuid import uuid4

from app.core.database import fetch_one, fetch_all, execute, loads_json, dumps_json, utc_now_iso
from app.services.check_items_contract import digest, ItemIdentityError
from app.services import workflow_v2_iteration_store as store


def identity(item):
    return {k: item[k] for k in ('parent_run_id', 'iteration_node_id', 'item_index', 'attempt')}


def original_input(root, item):
    value = dict(root, segment_id=item['item_key'], attempt=item['attempt'])
    if ':retry:' in item['iteration_node_id']:
        value['execution'] = identity(item)
    return value


def load_item(conn, ref):
    item = fetch_one(conn, '''SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s
        AND iteration_node_id=%s AND item_index=%s''',
        (ref['parent_run_id'], ref['iteration_node_id'], ref['item_index']))
    if not item or 'attempt' in ref and item['attempt'] != ref['attempt']:
        raise ItemIdentityError('narrative_retry_reference_changed')
    return item


def state_for(conn, key):
    row = fetch_one(conn, 'SELECT * FROM record_narrative_preparations WHERE preparation_key=%s', (key,))
    return row, loads_json(row.get('retry_json'), {}) if row else {}


def save(conn, key, state):
    execute(conn, 'UPDATE record_narrative_preparations SET retry_json=%s WHERE preparation_key=%s', (dumps_json(state), key))


def authorize(conn, *, source_run, target, new_run_id, actor_id):
    """Caller holds preparation lock and has validated run/actor/input authority."""
    key = loads_json(target['frozen_input_json'], {})['preparation_key']
    _, state = state_for(conn, key)
    grants = state.setdefault('authorizations', {})
    for grant in grants.values():
        if grant['source_run_id'] == source_run['run_id']:
            return grant
        if grant['previous'] == identity(target):
            raise ValueError('这部分资料已创建重试，请打开新的运行记录。')
    if store.narrative_dispatch_state(conn, target) != 'sent_unknown' or target['error_code'] != 'narrative_attempt_outcome_unknown':
        raise ValueError('这次运行没有可以重试的未知请求。')
    grant = dict(authorization_id=uuid4().hex, source_run_id=source_run['run_id'], new_run_id=new_run_id,
        actor_id=actor_id, execution_user_id=source_run['user_id'], confirmed_at=utc_now_iso(),
        duplicate_cost_confirmed=True, previous=identity(target), previous_signed_hash=digest(target['result_json']),
        segment_id=target['item_key'], plan_hash=loads_json(target['frozen_input_json'], {})['plan_hash'])
    grants[grant['authorization_id']] = grant
    save(conn, key, state)
    return grant


def assert_target(conn, run_id, key, plan_hash):
    rows = fetch_all(conn, """SELECT preparation_key,retry_json FROM record_narrative_preparations
        WHERE EXISTS (SELECT 1 FROM jsonb_each(retry_json::jsonb->'authorizations') g
                      WHERE g.value->>'new_run_id'=%s)""", (run_id,))
    for row in rows:
        for grant in loads_json(row['retry_json'], {}).get('authorizations', {}).values():
            if grant['new_run_id'] == run_id and (row['preparation_key'] != key or grant['plan_hash'] != plan_hash):
                raise ItemIdentityError('narrative_retry_input_changed')


def selected_items(conn, key, run_id=None, *, consume=False):
    rows = store.narrative_items(conn, key)
    saved, state = state_for(conn, key)
    grants = state.get('authorizations', {})
    selected = {r['item_key']: r for r in rows}
    from app.services import packet_narrative_runtime as runtime, packet_narrative_preparation as narrative
    if not saved:
        return rows
    plan = loads_json(saved['plan_json'], {})
    root = dict(preparation_key=key, plan_hash=plan['plan_hash'])
    changed = False
    for grant in grants.values():
        item = load_item(conn, grant['execution']) if grant.get('execution') else None
        if item and item['result_json']:
            envelope = loads_json(item['result_json'], {})
            # Valid signed success is the only cross-run adoption authority.
            result = runtime.unseal(envelope, original_input(root, item), version_id=envelope['version_id'])
            if result.get('status') == 'completed' and result.get('result_policy') == narrative.RESULT_POLICY:
                selected[grant['segment_id']] = item
                continue
        history = loads_json(item['attempts_json'], []) if item else []
        if item and not item['result_json'] and history and history[-1].get('narrative_response'):
            selected[grant['segment_id']] = item
            continue  # The runtime verifies and replays this exact signed response.
        if grant['new_run_id'] != run_id:
            continue
        if not item and consume:
            previous = load_item(conn, grant['previous'])
            if digest(previous['result_json']) != grant['previous_signed_hash']:
                raise ItemIdentityError('narrative_retry_previous_changed')
            store.insert_table(conn, run_id, previous['item_index'], loads_json(previous['frozen_input_json'], {}),
                profile=store.NARRATIVE_PROFILE, iteration_node_id='prepare:'+key+':retry:'+grant['authorization_id'])
            ref = dict(parent_run_id=run_id, iteration_node_id='prepare:'+key+':retry:'+grant['authorization_id'],
                item_index=previous['item_index'], attempt=0)
            item = load_item(conn, ref)
            grant['execution'] = {k: item[k] for k in ('parent_run_id', 'iteration_node_id', 'item_index')}
            grant['consumed_at'] = utc_now_iso()
            changed = True
        if item:
            selected[grant['segment_id']] = item
    if changed:
        save(conn, key, state)
        conn.commit()  # Consume durably BEFORE any provider attempt.
    return [selected[r['item_key']] for r in rows]


def references(conn, key, run_id):
    return [identity(r) for r in selected_items(conn, key, run_id)]


def target_for_run(conn, row):
    options = loads_json(row.get('options_json'), {})
    prep = (options.get('_packet_v2_preparation') or {}).get('preparation') or {}
    ref = prep.get('preparation_ref') or loads_json(row.get('output_object_json'), {}).get('preparation_ref') or {}
    key = ref.get('preparation_key')
    if not key:
        return None
    saved, state = state_for(conn, key)
    if not saved or loads_json(saved['plan_json'], {}).get('preparation_kind'):
        return None
    for grant in state.get('authorizations', {}).values():
        if grant['source_run_id'] == row['run_id']:
            return dict(key=key, existing=grant)
    refs = ref.get('segment_refs')
    rows = [load_item(conn, r) for r in refs] if refs else store.narrative_items(conn, key)
    from app.services import packet_narrative_runtime as runtime
    plan = loads_json(saved['plan_json'], {})
    for item in rows:
        if item['error_code'] != 'narrative_attempt_outcome_unknown' or store.narrative_dispatch_state(conn, item) != 'sent_unknown':
            continue
        if any(g['previous'] == identity(item) for g in state.get('authorizations', {}).values()):
            continue
        envelope = loads_json(item['result_json'], {})
        result = runtime.unseal(envelope, original_input(dict(preparation_key=key, plan_hash=plan['plan_hash']), item),
            version_id=row['skill_version_id'])
        if result.get('status') == 'outcome_unknown':
            return dict(key=key, item=item)
    return None


def validate_new_run(conn, old, new):
    from app.services.per_check_packet_contract import INTERNAL_KEY, validate_packet_snapshot
    from app.services.patient_record_run_context import SNAPSHOT_KEYS
    for row in (old, new):
        frozen = loads_json(row['options_json'], {})[INTERNAL_KEY]
        validate_packet_snapshot(frozen, run_id=row['run_id'], version_id=row['skill_version_id'])
    a, b = [loads_json(r['options_json'], {})[INTERNAL_KEY] for r in (old, new)]
    if a['packet_spec_hash'] != b['packet_spec_hash']:
        raise ValueError('原运行的处理设置已变化，不能按原准备重试。')
    bindings = [loads_json((fetch_one(conn, 'SELECT context_json FROM encounter_run_bindings WHERE run_id=%s',
        (r['run_id'],)) or {}).get('context_json'), {}) for r in (old, new)]
    if not all(bindings) or any(bindings[0].get(k) != bindings[1].get(k) for k in SNAPSHOT_KEYS if k != 'general_run_id'):
        raise ValueError('原资料或读取权限已变化，不能按原准备重试。')


def submit(conn, run_id):
    from app.services import general_task_service as tasks
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    if row['status'] == 'queued':
        version = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_version_id=%s', (row['skill_version_id'],))
        payload = dict(skill_id=row['skill_id'], input_text=row['input_text'], input_files=loads_json(row['input_files_json'], []),
            options=loads_json(row['options_json'], {}))
        tasks._EXECUTOR.submit(tasks._run_task, run_id, payload, dict(version))
    return dict(run_id=run_id, status=row['status'], runner_scope='general')


async def retry_run(conn, run_id, *, confirmed, **actor):
    from app.services import skill_run_control_service as controls, skill_run_router_service as runs
    from app.services.patient_record_run_context import load_user
    from app.services.packet_narrative_runtime import preparation_lock
    from app.services.general_run_event_service import append_general_run_event
    from app.services import general_task_service as tasks
    _, row = controls.read_run(conn, run_id, **actor)
    if actor['role'] not in ('member', 'admin') or actor['role'] != 'admin' and row['user_id'] != actor['user_id']:
        raise runs.SkillRunRouteError(403, '只有发起人或管理员可以重试。')
    if not confirmed:
        raise runs.SkillRunRouteError(409, '请先确认重试可能产生重复费用。')
    if row['status'] not in controls.TERMINAL:
        raise runs.SkillRunRouteError(409, '请等本次运行结束后再重试。')
    try:
        target = target_for_run(conn, row)
        if not target:
            raise ValueError('这次运行没有可以重试的未知请求。')
        with store.executor_lock(conn, run_id) as free:
            if not free:
                raise ValueError('本次运行仍在结束中，请稍后重试。')
            row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
            if row['status'] not in controls.TERMINAL:
                raise ValueError('请等本次运行结束后再重试。')
            with preparation_lock(conn, target['key'], lambda: None):
                target = target_for_run(conn, row)
                if not target:
                    raise ValueError('这部分资料已创建重试，请刷新后查看。')
                subject = load_user(conn, row['user_id'])
                if subject.role not in ('member', 'admin'):
                    raise ValueError('原发起人当前没有运行权限，不能重试。')
                payload = controls.prepare_rerun(conn, 'general', row, user_id=subject.user_id, role=subject.role)
                if target.get('existing'):
                    conn.commit()
                    return submit(conn, target['existing']['new_run_id'])
                result = tasks._create_general_task_internal(conn, payload, user_id=subject.user_id,
                    is_admin=subject.role == 'admin', skill_version_id=row['skill_version_id'],
                    defer_execution=True, commit_launch=False, refresh_source=False)
                new = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (result['run_id'],))
                validate_new_run(conn, row, new)
                grant = authorize(conn, source_run=row, target=target['item'], new_run_id=new['run_id'], actor_id=actor['user_id'])
                append_general_run_event(conn, new['run_id'], event_type='preparation_retry_authorized', status='queued',
                    label='已确认重试未完成的准备', payload=dict(authorization=deepcopy(grant), preparation_key=target['key']))
                conn.commit()
        return submit(conn, result['run_id'])
    except (ValueError, KeyError, ItemIdentityError) as exc:
        conn.rollback()
        raise runs.SkillRunRouteError(409, controls.unavailable_reason(exc)) from exc
