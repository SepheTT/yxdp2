"""Host-owned limits for new runs. Old snapshots deliberately have no v1 budget.

Calibration: runtime-limits-audit.md §5.1 (2026-10-09). These are admission
ceilings, not clinical quality claims. Single-request capacity and total cost
are independent; a larger context does not multiply the cumulative allowance.
"""

from app.services.general_run_persistence import execute_run_write as execute

from copy import deepcopy
from contextvars import ContextVar
import json
import math

QWEN_CAPACITY = dict(accepted_input_tokens=191239, effective_input_tokens=100000,
                     output_tokens=16384, source='runtime-limits-audit:2026-10-09:5.1; L7 56643 pass/113242 fail')
ACTIVE_WORKFLOW_STEP = ContextVar('active_workflow_step', default=None)
SINGLE_FILE_RUN_TOKEN_LIMIT = 260000
STOP_LABELS = dict(input_cap='资料太多，超出一次能处理的量',
    estimate_policy_drift='模型配置或模板已变化，请重新发起检查以冻结预算',
    findings_complete='已转为提交报告，检查覆盖范围仍需核对',
    tool_call_repeated='工具和参数连续重复，已停止继续读取',
    tool_call_incomplete='工具连续执行失败，已转为提交已保存结果',
    repeated_empty_search='重复检索未取得新资料，已停止继续读取',
    report_output_truncated='报告输出被截断，尚未完整提交',
    output_truncated='输出达到上限，尚未完整提交',
    submission_no_progress='连续尝试后没有保存新结果，已停止继续提交',
    prefetch_time_cap='材料准备时间已用完，部分材料尚未交付',
    prefetch_response_cap='材料准备次数已用完，部分材料尚未交付',
    item_submission_correction='部分检查结果提交不合格，已转为收尾',
    findings_required='连续读取原文后未记录发现，已停止继续读取',
    cumulative_input_cap='本次检查已达到使用限额', time_cap='本次检查时间已用完',
    max_steps='本次检查已达到处理次数上限', max_rounds='本次检查已达到处理次数上限',
    model_attempt_cap='本次检查已达到处理次数上限', cancelled='本次检查已停止',
    user_cancelled='用户已停止本次检查', system_time_budget='系统因检查时间已用完而停止',
    budget_exhausted='本次试跑已达到使用限额',
    finalize_output_truncated='收尾答复过长，未能完整保存',
    finalize_empty_output='本次未返回可保存的答复',
    report_repeated_invalid='报告连续两次原样交回且格式不合格，已停止修复',
    provider_error='检查服务中途出错，未能继续检查',
    object_timeout='该对象的检查时间已用完',object_cancelled='该对象检查已停止',
    record_object_parent_budget_exhausted='本次检查时间已用完')


def stop_label(reason):
    if reason in STOP_LABELS:
        return STOP_LABELS[reason]
    from app.services.runtime_limit_visibility import ALIASES, LIMITS
    normalized = ALIASES.get(reason, reason)
    if normalized in LIMITS:
        return LIMITS[normalized][2]
    return '本次未能形成完整结果，请复核已保存部分'


def validate_capacity(value):
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) - (set(QWEN_CAPACITY) | {'packet_v2'}):
        raise ValueError('model_capacity_invalid')
    for key in ('accepted_input_tokens', 'effective_input_tokens', 'output_tokens'):
        if type(value.get(key)) is not int or value[key] <= 0:
            raise ValueError('model_capacity_invalid')
    if value['effective_input_tokens'] > value['accepted_input_tokens']:
        raise ValueError('model_capacity_invalid')
    if value.get('packet_v2') is not None:
        from app.services.packet_v2_capacity import RoutePolicy
        RoutePolicy.model_validate(value['packet_v2'])
    return deepcopy(value)


def capacity_limits(target):
    resolved = getattr(target, 'resolved', target)
    value = getattr(resolved, 'model_capacity', None)
    if not isinstance(value, dict):
        return dict(S=60000, O=None, capacity_source='unknown')
    capacity = validate_capacity(value)
    return dict(S=min(capacity['effective_input_tokens'], capacity['accepted_input_tokens']),
                O=capacity['output_tokens'], capacity_source=capacity.get('source', 'registry'))


def admit_target_payload(target, payload, *, material_budget=None):
    """Use the resolved target, never a name-based lookup or a different route."""
    from app.services.material_blocks.run_budget import LEGACY_ESTIMATE, estimate_measurement, target_estimate_policy
    from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET, ToolLoopBudgetExceeded
    loop = ACTIVE_TOOL_LOOP_BUDGET.get()
    limits = capacity_limits(target)
    frozen = target_run_limits(target)
    source = getattr(target,'source_context',None)
    if isinstance(source,dict) and isinstance(source.get('_runtime_capacity'),dict):
        frozen={**source['_runtime_capacity'],'enforce_input':True}
    if frozen is not None:
        limits = frozen
    # An existing loop owns its immutable snapshot, including legacy caps.
    maximum = loop.max_input if loop else limits['S']
    output = loop.max_output if loop else limits['O']
    if output:
        payload['max_tokens'] = min(payload.get('max_tokens') or output, output)
    policy = target_estimate_policy(target)
    if (payload.get('enable_thinking') is not False
            or payload.get('chat_template_kwargs') != {'enable_thinking': False}
            or payload.keys() & {'chat_template', 'add_generation_prompt', 'continue_final_message'}):
        policy = LEGACY_ESTIMATE
    owner = loop if loop is not None else material_budget
    if owner is not None:
        frozen_policy = owner.estimate_policy
    elif frozen is not None:
        resolved = getattr(target, 'resolved', target)
        frozen_policy = (frozen.get('estimate_policy', LEGACY_ESTIMATE)
            if getattr(resolved, 'task_name', None) == 'patient_record_skill_run' else LEGACY_ESTIMATE)
    else:
        frozen_policy = policy
    if ((frozen_policy != LEGACY_ESTIMATE and frozen_policy != policy)
            or (material_budget is not None and material_budget.estimate_policy != frozen_policy)):
        reason = 'estimate_policy_drift'
        raise ToolLoopBudgetExceeded(reason, message=stop_label(reason))
    policy = frozen_policy
    measurement = estimate_measurement(payload, policy)
    if (loop is not None or limits.get('enforce_input') or limits['capacity_source'] != 'unknown') and measurement['estimated_prompt_tokens'] > maximum:
        if loop is not None:
            loop.record_limit_hit('input_cap', payload=payload)
        raise ToolLoopBudgetExceeded('input_cap')
    return {**limits, 'S':maximum, 'O':output, 'input_estimate':measurement,
        **(dict(C=loop.max_total_input,T=loop.max_seconds) if loop else {})}


def target_run_limits(target):
    """Non-loop requests also use the run's snapshot, never current capacity."""
    from app.core.database import get_conn, fetch_one, loads_json
    source = getattr(target, 'source_context', None)
    run_id = source.get('general_run_id') if isinstance(source, dict) else None
    if not run_id:
        return None
    with get_conn() as conn:
        row = fetch_one(conn, 'SELECT skill_version_snapshot_json,inputs_json,options_json FROM general_runs WHERE run_id=%s', (run_id,))
    if not row:
        return None
    snapshot = loads_json(row['skill_version_snapshot_json'], {}) or {}
    frozen = snapshot.get('_runtime_limits')
    workflow = (loads_json(row['options_json'], {}) or {}).get('_workflow_runtime_limits', {})
    if workflow.get('model_capacity'):
        return {**workflow['model_capacity'],'enforce_input':True}
    marker = (loads_json(row['inputs_json'], {}) or {}).get('_table_review', {})
    if isinstance(frozen, dict) and frozen.get('schema_version') == 'runtime-limits/v1':
        return frozen
    # Historical runs have no capacity snapshot; retain their original guards.
    return dict(S=60000, O=None, capacity_source='unknown')


def freeze_pool(conn, run_id, frozen):
    """One existing run row owns C for all of its concurrent model attempts."""
    # Ordinary native/deep loops historically have no cumulative input cap.
    # A derived cost estimate must not become a new database admission guard.
    if frozen.get('route') == 'general':
        return
    from app.core.database import dumps_json
    execute(conn, '''UPDATE general_runs SET options_json=(COALESCE(options_json,'{}')::jsonb ||
        jsonb_build_object('_runtime_input_pool',%s::jsonb))::text
        WHERE run_id=%s AND NOT COALESCE(options_json,'{}')::jsonb ? '_runtime_input_pool' ''',
        (dumps_json(dict(limits=frozen, estimated=0, actual=0, attempts=0, actual_attempts=0)), run_id))


def children_cumulative(conn, parent_run_id):
    """Sum of the cumulative caps each child run froze for itself (360k when absent)."""
    from app.core.database import fetch_one
    row = fetch_one(conn, '''SELECT COALESCE(sum(COALESCE((skill_version_snapshot_json::jsonb
        #>> '{_runtime_limits,C}')::bigint, 360000)), 0) AS c FROM general_runs WHERE parent_run_id=%s''',
        (parent_run_id,))
    return int(row['c'])


def reserve_pool(target, payload, tokens=None):
    """Atomic admission prevents N children from independently spending C.

    ``tokens`` is the owning loop's growth estimate for this request; usage
    later records measured uncached tokens, or retains the reservation when
    cache usage is unreported.
    """
    from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET
    loop = ACTIVE_TOOL_LOOP_BUDGET.get()
    if loop is not None and loop.max_total_input is None:
        return None
    from app.core.database import get_conn, fetch_one, loads_json
    from app.services.material_blocks.run_budget import estimate_tokens, target_estimate_policy
    from app.services.tool_loop_budget import ToolLoopBudgetExceeded
    source = getattr(target, 'source_context', None)
    run_id = source.get('general_run_id') if isinstance(source, dict) else None
    if not run_id:
        return None
    tokens = estimate_tokens(payload, target_estimate_policy(target)) if tokens is None else tokens
    with get_conn() as conn:
        row = fetch_one(conn, '''SELECT p.run_id,p.options_json FROM general_runs r JOIN general_runs p
            ON p.run_id IN (r.run_id,r.parent_run_id)
            WHERE r.run_id=%s AND COALESCE(p.options_json,'{}')::jsonb ? '_runtime_input_pool'
            ORDER BY (p.run_id=r.parent_run_id) DESC LIMIT 1''', (run_id,))
        if not row:
            return None
        accepted = fetch_one(conn, '''UPDATE general_runs SET options_json=jsonb_set(jsonb_set(
            options_json::jsonb,'{_runtime_input_pool,estimated}',
            to_jsonb((options_json::jsonb #>> '{_runtime_input_pool,estimated}')::bigint+%s)),
            '{_runtime_input_pool,attempts}',to_jsonb((options_json::jsonb #>> '{_runtime_input_pool,attempts}')::bigint+1))::text
            WHERE run_id=%s AND GREATEST((options_json::jsonb #>> '{_runtime_input_pool,estimated}')::bigint,
            (options_json::jsonb #>> '{_runtime_input_pool,actual}')::bigint)+%s
            <= (options_json::jsonb #>> '{_runtime_input_pool,limits,C}')::bigint RETURNING run_id''',
            (tokens,row['run_id'],tokens))
        conn.commit()
    if not accepted:
        if loop is not None:
            from app.services.runtime_limit_visibility import safe_hit as hit
            pool = loads_json(row['options_json'], {})['_runtime_input_pool']
            loop.add_limit_hit(hit('cumulative_input_cap', limit_key='parent_pool.C',
                effective_value=pool['limits']['C'], used=max(pool['estimated'], pool['actual']),
                attempted=tokens, measurement='estimated', source='frozen', origin='platform_default',
                owner=dict(run_id=row['run_id']), unfinished=[dict(kind='unsubmitted', known=False,
                    unknown_reason='remaining_parent_scope_not_enumerated')]))
        raise ToolLoopBudgetExceeded('cumulative_input_cap')
    return dict(run_id=row['run_id'], estimated=tokens, limits=loads_json(row['options_json'], {})['_runtime_input_pool']['limits'])


def record_pool_usage(reservation, usage):
    from app.llm.usage import cumulative_prompt_tokens
    if not reservation:
        return
    # Include unknown-cache rounds at their own admitted estimate so a mixed
    # measured/estimated pool cannot lose those rounds from its usage total.
    charged = cumulative_prompt_tokens(usage, reservation['estimated'])
    from app.core.database import get_conn
    with get_conn() as conn:
        execute(conn, '''UPDATE general_runs SET options_json=jsonb_set(jsonb_set(options_json::jsonb,
            '{_runtime_input_pool,actual}',to_jsonb((options_json::jsonb #>>
            '{_runtime_input_pool,actual}')::bigint+%s)),
            '{_runtime_input_pool,actual_attempts}',to_jsonb((options_json::jsonb #>> '{_runtime_input_pool,actual_attempts}')::bigint+1))::text WHERE run_id=%s''',
            (charged,reservation['run_id']))
        conn.commit()


# Calls of the trial run itself (outside any object's step) share this allowance.
# Each object's step gets the allowance its own frozen run limits already grant
# (the same as trialling that step alone), so one heavy object can neither starve
# the next nor stop objects that already finished.
WORKSPACE_TRIAL_ROOT_TOKENS = 120000
WORKSPACE_TRIAL_STEP_DEFAULT_TOKENS = 360000
WORKSPACE_TRIAL_BATCH_CHILD_TOKENS = 840_000  # 11-30 主会话代定


def new_workspace_trial_budget(*, encounter_batch=False):
    pool = dict(max_run=WORKSPACE_TRIAL_ROOT_TOKENS, charges={}, stopped=False)
    if encounter_batch:
        pool['encounter_batch'] = True
    return pool


def _batch_trial_limit(conn, parent_id, parent_allowance):
    from app.core.database import fetch_all, loads_json

    rows = fetch_all(conn, """
        SELECT r.skill_version_snapshot_json
        FROM workflow_v2_iteration_items i
        JOIN general_runs r ON r.run_id=COALESCE(i.child_run_id, i.result_json::jsonb #>> '{reuse,child_run_id}')
        WHERE i.parent_run_id=%s AND i.iteration_node_id='check_records' AND i.profile='encounter_batch_v1'
        """, (parent_id,))
    frozen = sum(_snapshot_step_allowance(loads_json(row['skill_version_snapshot_json'], {})) for row in rows)
    return parent_allowance + min(frozen, WORKSPACE_TRIAL_BATCH_CHILD_TOKENS)


def _snapshot_step_allowance(snapshot):
    allowance = ((snapshot or {}).get('_runtime_limits') or {}).get('C')
    return allowance if type(allowance) is int and allowance > 0 else WORKSPACE_TRIAL_STEP_DEFAULT_TOKENS


def _workspace_step_allowance(conn, run_id):
    from app.core.database import fetch_one, loads_json
    row = fetch_one(conn, 'SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s', (run_id,))
    return _snapshot_step_allowance(loads_json((row or {}).get('skill_version_snapshot_json'), {}))


def _step_total(pool, step):
    return sum(charge['charged'] for charge in pool['charges'].values() if list(charge['step']) == list(step))


def _root_total(pool, parent_id):
    return sum(charge['charged'] for charge in pool['charges'].values() if charge['run_id'] == parent_id)


def _workspace_budget_owner(conn, run_id):
    from app.core.database import fetch_all, loads_json
    from app.services.record_per_object_fanout import NODE, PROFILE
    from app.services.workspace_material_binding import STEP_KEY, TRIAL_BUDGET_KEY

    rows = fetch_all(conn, """
        WITH RECURSIVE lineage AS (
            SELECT run_id,parent_run_id,run_purpose,user_id,skill_id,skill_version_id,options_json
            FROM general_runs WHERE run_id=%s AND run_purpose='studio_eval'
            UNION
            SELECT p.run_id,p.parent_run_id,p.run_purpose,p.user_id,p.skill_id,p.skill_version_id,p.options_json
            FROM general_runs p JOIN lineage c ON p.run_id=c.parent_run_id
        )
        SELECT l.*, EXISTS (
            SELECT 1 FROM workflow_v2_iteration_items item
            WHERE item.child_run_id=l.run_id AND item.parent_run_id=l.parent_run_id
              AND item.profile=%s AND item.iteration_node_id=%s
        ) AS record_object
        FROM lineage l
        """, (run_id, PROFILE, NODE))
    by_id = {row['run_id']: row for row in rows}
    options = {row['run_id']: loads_json(row['options_json'], {}) or {} for row in rows}
    roots = [row for row in rows if TRIAL_BUDGET_KEY in options[row['run_id']]]
    if not roots and not any(STEP_KEY in value for value in options.values()):
        return None
    if len(roots) != 1 or roots[0]['parent_run_id']:
        raise ValueError('workspace_budget_lineage_invalid')
    root = roots[0]
    if root['run_id'] == run_id:
        return run_id, None, None
    row = by_id[run_id]
    direct = by_id.get(row['parent_run_id']) if row['record_object'] else row
    if (len(rows) != (3 if row['record_object'] else 2)
            or not direct or direct['parent_run_id'] != root['run_id']
            or any(r['user_id'] != root['user_id'] or r['run_purpose'] != 'studio_eval' for r in rows)
            or (row is not direct and any(row[k] != direct[k] for k in ('skill_id', 'skill_version_id')))):
        raise ValueError('workspace_budget_lineage_invalid')
    claim = options[direct['run_id']].get(STEP_KEY) or {}
    if (claim.get('parent_run_id') != root['run_id'] or claim.get('run_id') != direct['run_id']
            or not claim.get('node_id') or not claim.get('object_key')
            or (row is not direct and options[run_id].get(STEP_KEY) != claim)):
        raise ValueError('workspace_budget_lineage_invalid')
    return root['run_id'], (claim['node_id'], claim['object_key']), direct['run_id']


def reserve_workspace_trial_attempt(target, payload, attempt_id, *, input_tokens=None, packet_count=None):
    """Charge the admitted payload, or the Packet transport's validated count receipt."""
    from app.core.database import dumps_json, fetch_one, get_conn, loads_json
    from app.services.material_blocks.run_budget import estimate_tokens
    from app.services.tool_loop_budget import ToolLoopBudgetExceeded
    from app.services.workspace_material_binding import TRIAL_BUDGET_KEY

    source = getattr(target, 'source_context', None) or {}
    run_id = source.get('general_run_id')
    if not run_id:
        return None
    with get_conn() as conn:
        owner = _workspace_budget_owner(conn, run_id)
        if not owner:
            return None
        parent_id, step, direct_id = owner
        row = fetch_one(conn, 'SELECT options_json FROM general_runs WHERE run_id=%s FOR NO KEY UPDATE', (parent_id,))
        options = loads_json(row['options_json'], {})
        pool = options[TRIAL_BUDGET_KEY]
        if pool['stopped']:
            raise ToolLoopBudgetExceeded('budget_exhausted')
        record_batch = pool.get('encounter_batch') is True
        if record_batch and 'max_total' not in pool:
            # Batch preparation freezes the selected children before a model call.
            pool['max_total'] = _batch_trial_limit(conn, parent_id, pool['max_run'])
        allowance = _workspace_step_allowance(conn, direct_id) if record_batch and direct_id else None
        step = step or ACTIVE_WORKFLOW_STEP.get() or (
            source.get('workflow_node_id') or 'batch_summary', source.get('workflow_item_key') or 'root')
        charges = pool['charges']
        if attempt_id in charges:
            raise ValueError('workspace_budget_attempt_already_reserved')
        requested_input = (packet_count['input_upper_tokens'] if packet_count is not None
                           else max(input_tokens or 0, estimate_tokens(payload)))
        requested_output = (packet_count['output_reserve_tokens'] if packet_count is not None
                            else payload.get('max_tokens'))
        if (type(requested_input) is not int or requested_input < 0
                or type(requested_output) is not int or requested_output <= 0):
            raise ValueError('workspace_workflow_step_budget_unsupported')
        reserved = requested_input + requested_output
        if packet_count is not None and (packet_count['reserved_tokens'] != reserved
                or type(payload.get('max_tokens')) is not int or not 0 < payload['max_tokens'] <= requested_output):
            raise ValueError('workspace_workflow_step_budget_unsupported')
        limit = pool.get('max_total', pool['max_run'])
        total_rejected = sum(charge['charged'] for charge in charges.values()) + reserved > limit
        root_rejected = (record_batch and direct_id is None
                         and _root_total(pool, parent_id) + reserved > pool['max_run'])
        step_rejected = allowance is not None and _step_total(pool, step) + reserved > allowance
        rejected = step_rejected or total_rejected or root_rejected
        if step_rejected:
            # A single object exhausting its allowance leaves other objects eligible.
            exhausted = pool.setdefault('exhausted_steps', [])
            if list(step) not in exhausted:
                exhausted.append(list(step))
        elif rejected:
            pool['stopped'] = True
        if not rejected:
            charges[attempt_id] = dict(step=step, run_id=run_id, charged=reserved, actual=False)
        execute(conn, 'UPDATE general_runs SET options_json=%s WHERE run_id=%s', (dumps_json(options), parent_id))
        conn.commit()
    if rejected:
        raise ToolLoopBudgetExceeded('budget_exhausted')
    return parent_id, attempt_id


def settle_workspace_trial_attempt(reservation, usage):
    if not reservation or not isinstance(usage, dict):
        return
    prompt, completion = usage.get('prompt_tokens'), usage.get('completion_tokens')
    if type(prompt) is not int or type(completion) is not int or prompt <= 0 or completion < 0:
        return
    from app.core.database import dumps_json, fetch_one, get_conn, loads_json
    from app.services.workspace_material_binding import TRIAL_BUDGET_KEY

    parent_id, attempt_id = reservation
    with get_conn() as conn:
        row = fetch_one(conn, 'SELECT options_json FROM general_runs WHERE run_id=%s FOR NO KEY UPDATE', (parent_id,))
        options = loads_json(row['options_json'], {})
        pool = options[TRIAL_BUDGET_KEY]
        charge = pool['charges'][attempt_id]
        if not charge['actual']:
            charge.update(charged=prompt + completion, actual=True)
            # An object's step overrun is caught by its own next reservation.
            total = sum(item['charged'] for item in pool['charges'].values())
            if (total > pool.get('max_total', pool['max_run'])
                    or (pool.get('encounter_batch') and _root_total(pool, parent_id) > pool['max_run'])):
                pool['stopped'] = True
            execute(conn, 'UPDATE general_runs SET options_json=%s WHERE run_id=%s', (dumps_json(options), parent_id))
            conn.commit()


def workspace_trial_budget_stopped(conn, run_id):
    from app.core.database import fetch_one, loads_json
    from app.services.workspace_material_binding import TRIAL_BUDGET_KEY

    row = fetch_one(conn, 'SELECT options_json FROM general_runs WHERE run_id=%s', (run_id,))
    options = loads_json((row or {}).get('options_json'), {}) or {}
    return (options.get(TRIAL_BUDGET_KEY) or {}).get('stopped') is True


def declared_checks(version):
    from app.services.check_items_contract import declaration
    contract = declaration(version)
    if contract:
        return [dict(check_id=c['check_id'], label=c['label']) for c in contract['checks']]
    # Numbered instructions are prose, not a frozen denominator.
    return []


def derive_budget(capacity, *, route, checks, objects=1, concurrency=1):
    if type(objects) is not int or objects < 0 or type(concurrency) is not int or concurrency < 1:
        raise ValueError('runtime_work_size_invalid')
    count = len(checks)
    # Same-route measured per-call p95, with 25% margin. A user check can
    # require search + assessment + correction (3 calls); record check 2.
    profiles = dict(general=(21.18, 3, 900), user_table=(21.18, 3, 480), record=(69.65, 2, 900),
                    ppi_table=(66.01, 1, 480))
    p95, calls, lower = profiles[route]
    work = max(1, count)
    item_seconds = min(7200, max(lower, math.ceil(120 + work * calls * p95 * 1.25)))
    # Historical one-object cumulative baseline is 360k. Work increments use
    # measured route p95 prompt sizes, never S times a round count.
    prompt_p95 = dict(general=57304, user_table=57304, record=44436, ppi_table=17959)[route]
    # No token ceiling: each object's share (apply_budget) stays the same however many
    # objects there are, so the objects after a heavy one are never starved. The
    # platform's batch size limit bounds the total.
    from app.schemas.skill_runs import BATCH_OBJECT_MAX
    cumulative = max(360000, max(1, min(objects, BATCH_OBJECT_MAX)) * math.ceil(work * calls * prompt_p95 * 1.25 + 60000))
    waves = (max(1, objects) + concurrency - 1) // concurrency
    return dict(schema_version='runtime-limits/v1', **capacity, route=route,
        checks=deepcopy(checks), check_count=count, object_count=objects, concurrency=concurrency,
        item_seconds=item_seconds, T=min(432600, waves * item_seconds + 600), C=cumulative,
        p95_seconds=p95, calls_per_check=calls,
        calibration='audit per-HTTP-call p95; calls_per_check is a conservative reservation, not a measured per-check distribution',
        formula='item=clamp(120+max(1,checks)*calls*p95*1.25,route_floor,7200); T=min(432600,ceil(max(1,objects)/concurrency)*item+600); C=max(360000,clamp(objects,1,300)*ceil(max(1,checks)*calls*prompt_p95*1.25+60000))')


RUN_TOKEN_CAP_OPTION = '_run_token_cap'


def cap_run_tokens(budget, cap):
    """Optional caller cap on one run's total (input+output) tokens.

    The run and its child calls then count prompt+completion against
    ``min(C, cap)``. No cap (the default) leaves the budget unchanged. Packet v2
    runs already reserve input+output against their own frozen total pool.
    """
    if type(cap) is not int or cap <= 0 or not isinstance(budget, dict) or budget.get('packet_v2'):
        return budget
    return {**budget, 'C': min(budget['C'], cap), 'C_cap': cap, 'cumulative_usage': 'total_tokens'}


def run_cap_total(total, options):
    """``min(total, caller cap)`` for a pool total frozen outside ``cap_run_tokens``.

    The cap is the run's own ``RUN_TOKEN_CAP_OPTION``; without one the total is
    returned unchanged.
    """
    cap = (options or {}).get(RUN_TOKEN_CAP_OPTION) if isinstance(options, dict) else None
    return min(total, cap) if type(cap) is int and cap > 0 else total


def cap_workflow_limits(limits, cap):
    """Bound a whole workflow run, and every step it freezes, by the caller cap.

    Steps then count input+output against their own pool or the parent pool
    (whichever ``reserve_pool`` selects), which is itself at most the cap.
    No cap leaves the frozen workflow limits unchanged.
    """
    if type(cap) is not int or cap <= 0 or not isinstance(limits, dict):
        return limits
    return {**limits, 'C': min(limits['C'], cap), 'C_cap': cap,
        'skills': {key: cap_run_tokens(value, cap) for key, value in (limits.get('skills') or {}).items()}}


def record_text_chars(conn, parse_run_id):
    """Text size of one bound record parse; None when its content units are unavailable."""
    from app.core.database import fetch_one
    size = fetch_one(conn, '''SELECT count(*) AS unit_count,
        sum(char_length(full_text)) AS text_chars
        FROM document_content_units WHERE parse_run_id=%s''', (parse_run_id,))
    if size and size['unit_count'] and type(size['text_chars']) is int and size['text_chars'] >= 0:
        return size['text_chars']
    return None


def single_file_limits(budget):
    return {**budget, 'C': min(budget.get('C', SINGLE_FILE_RUN_TOKEN_LIMIT), SINGLE_FILE_RUN_TOKEN_LIMIT),
            'cumulative_usage': 'total_tokens', 'C_source': 'single_file_run_token_limit'}


def freeze_version(conn, version, *, record=False):
    from app.llm.registry_runtime import resolve_chat_completion_target
    from app.core.database import loads_json
    cfg = version.get('llm_config') or loads_json(version.get('llm_config_json'), {}) or {}
    from app.services.packet_v2_contract import enabled as packet_v2_enabled
    packet_v2 = packet_v2_enabled(version)
    if packet_v2:
        from app.services.per_check_packet_contract import object_value
        from app.services.packet_v2_contract import RuntimeConfig
        from app.services.packet_v2_contract import resolve_runtime_route
        runtime = RuntimeConfig.model_validate(object_value(version, 'skill_config').get('packet_runtime')).model_dump()
        target = resolve_runtime_route(conn, runtime, version)
        if target.model_name != runtime['model']:
            raise ValueError('packet_model_exact_name_required')
    elif record:
        from app.services.patient_record_models import resolve_skill_run_model
        target = resolve_skill_run_model(conn)
    else:
        target = resolve_chat_completion_target(task_name='general_task', model_override=cfg.get('model') or None,
            source_context=dict(source_kind='skill_version',source_id=str(version.get('skill_version_id') or 'runtime_budget')))
    concurrency = 1
    if record:
        from app.services.record_per_object_fanout import enabled, CONCURRENCY
        if enabled(version):
            concurrency = CONCURRENCY
    budget = derive_budget(capacity_limits(target), route='record' if record else 'general',
                           checks=declared_checks(version), concurrency=concurrency)
    from app.services.workspace_material_binding import declaration
    if (declaration(version) or {}).get('adapter') == 'document-file':
        budget = single_file_limits(budget)
    resolved = getattr(target, 'resolved', target)
    from app.services.material_blocks.run_budget import LEGACY_ESTIMATE, target_estimate_policy
    thinking_mode = 'disabled' if record and not packet_v2 else getattr(target, 'qwen36_thinking_mode', None)
    budget.update(model_name=target.model_name if isinstance(target.model_name, str) else None,
        model_id=resolved.model_id if isinstance(getattr(resolved, 'model_id', None), str) else None,
        config_version=resolved.config_version if type(getattr(resolved, 'config_version', None)) is int else None,
        estimate_policy=LEGACY_ESTIMATE if packet_v2 else target_estimate_policy(target, thinking_mode=thinking_mode))
    if packet_v2:
        from app.services.packet_v2_capacity import freeze_capacity
        capacity_contract = freeze_capacity(target, runtime)
        budget.update(S=capacity_contract['input_budget'], O=capacity_contract['output_reserve_tokens'], concurrency=runtime['concurrency'],
            C=runtime['total_token_limit'], C_base=runtime['total_token_limit'], packet_v2=True, packet_capacity=capacity_contract)
    if record:
        # The skill alone has no encounter identity. Launch completes this
        # snapshot after bind_run, in the same transaction as the run INSERT.
        budget.update(record_text_chars=None, record_text_chars_source=None,
            record_text_chars_unavailable_reason='record_binding_unavailable',
            C_base=budget['C'], C_source='original_formula')
    return budget


def record_text_budget(frozen, text_basis):
    """Only single-record cumulative input changes; all other guards survive."""
    budget = deepcopy(frozen)
    if budget.get('route') != 'record' or budget.get('packet_v2'):
        return budget
    for key in ('record_text_chars', 'record_text_chars_source',
                'record_text_chars_unavailable_reason', 'record_text_version_id',
                'record_text_parse_run_id', 'record_text_source_kind'):
        if key in text_basis:
            budget[key] = text_basis[key]
    chars = budget.get('record_text_chars')
    budget['C_base'] = budget.get('C_base', budget['C'])
    budget.setdefault('C_source', 'original_formula')
    if type(chars) is int and chars >= 0:
        budget['C'] = min(1080000, max(budget['C_base'], 4 * chars))
        budget['C_source'] = 'record_text_formula'
        # Retain the derivation of C_base for the audit, including inherited
        # workflow limits. Do not repeatedly append on snapshot reuse.
        if 'C=min(1080000,' not in budget['formula']:
            budget['formula'] = budget['formula'].replace('; C=', '; C_base=') + (
                '; C=min(1080000,max(C_base,ceil(4*record_text_chars)))')
    return cap_run_tokens(budget, budget.get('C_cap'))


def freeze_bound_record_limits(conn, run_id, context):
    """Finish the launch freeze using bind_run's locked, authoritative parse."""
    from app.core.database import fetch_one, loads_json, dumps_json
    from app.services.check_items_contract import PER_OBJECT_MARKER
    from psycopg import Error
    row = fetch_one(conn, 'SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s', (run_id,))
    snapshot = loads_json((row or {}).get('skill_version_snapshot_json'), {}) or {}
    frozen = snapshot.get('_runtime_limits')
    if not isinstance(frozen, dict) or frozen.get('route') != 'record':
        return
    basis = dict(record_text_chars=None, record_text_chars_source=None,
        record_text_chars_unavailable_reason='record_binding_unavailable')
    if (snapshot.get('_material_plan_snapshot') or {}).get('record_reading_contract') == PER_OBJECT_MARKER:
        # These runs rederive a shared pool by object count at prefetch. Never
        # apply the single-record cap to that parent or its cloned children.
        basis['record_text_chars_unavailable_reason'] = 'per_object_budget_unchanged'
    elif context and context.get('version_id') and context.get('parse_run_id'):
        basis.update(record_text_version_id=context['version_id'],
            record_text_parse_run_id=context['parse_run_id'],
            record_text_source_kind=context.get('source_kind', 'pdf'))
        try:
            with conn.transaction():
                chars = record_text_chars(conn, context['parse_run_id'])
            if chars is not None:
                basis.update(record_text_chars=chars,
                    record_text_chars_source='document_content_units.full_text:sum(char_length),bound_parse_run_id',
                    record_text_chars_unavailable_reason=None)
            else:
                basis['record_text_chars_unavailable_reason'] = 'bound_parse_content_units_unavailable'
        except Error:
            # The savepoint preserves the launch transaction. Never include
            # provider/SQL exception text or patient text in the audit.
            basis['record_text_chars_unavailable_reason'] = 'bound_parse_text_query_failed'
    snapshot['_runtime_limits'] = record_text_budget(frozen, basis)
    execute(conn, 'UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',
        (dumps_json(snapshot), run_id))


def freeze_workflow_limits(conn, definition, manifest):
    from app.core.database import fetch_one
    from app.services.patient_record_publish_service import has_encounter_input
    from app.services.general_workflow_v2_runtime import NODE_TIMEOUT_SECONDS, MAX_RUN_SECONDS
    skills={}
    for key, child in manifest.get('skills',{}).items():
        version=fetch_one(conn,'SELECT * FROM skill_versions WHERE skill_version_id=%s',(child['skill_version_id'],))
        if version:
            skills[key]=freeze_version(conn,dict(version),record=has_encounter_input(version))
    return dict(skills=skills,T=max(MAX_RUN_SECONDS,workflow_seconds(definition,skills,NODE_TIMEOUT_SECONDS)+120),
        C=max(360000,workflow_cumulative(definition,skills)))


def workflow_tool_budget(base, workflow):
    # Node grants already expire in two hours. Preserve that policy and bound
    # the selected whole graph with it rather than timing one node as the graph.
    seconds=min(7200,workflow['T'])
    return {**base,'item_seconds':seconds,'T':seconds,'C':workflow['C'],
        'workflow':deepcopy(workflow)}


def freeze_packet_record_time_budget(conn, run_id, *, objects):
    """Complete the v2 launch budget once navigation knows the whole record.

    Preparation and judgement spend this same wall clock. Only time scales;
    the packet's explicit capacity and token pools remain independently frozen.
    """
    from app.core.database import fetch_one, loads_json, dumps_json
    row = fetch_one(conn, '''SELECT skill_version_snapshot_json,options_json FROM general_runs
        WHERE run_id=%s FOR NO KEY UPDATE''', (run_id,))
    snapshot = loads_json((row or {}).get('skill_version_snapshot_json'), {}) or {}
    frozen = snapshot.get('_runtime_limits')
    if not isinstance(frozen, dict) or not frozen.get('packet_v2') or frozen.get('route') != 'record':
        return frozen
    if frozen.get('T_source') == 'record_object_formula':
        # A clock anchor is not a finalized object denominator. Recovery still
        # never changes a completed freeze or restarts its original clock.
        return frozen
    derived = derive_budget({k:frozen[k] for k in ('S','O','capacity_source')},
        route=frozen['route'], checks=frozen['checks'], objects=objects, concurrency=frozen['concurrency'])
    frozen = {**frozen, **{k:derived[k] for k in ('object_count','item_seconds','T')},
        'T_source':'record_object_formula'}
    snapshot['_runtime_limits'] = frozen
    execute(conn, 'UPDATE general_runs SET skill_version_snapshot_json=%s WHERE run_id=%s',
        (dumps_json(snapshot), run_id))
    return frozen


def packet_record_time_pending(frozen):
    """Only the real object denominator finalizes this record's formula."""
    return (isinstance(frozen, dict) and frozen.get('packet_v2')
            and frozen.get('route') == 'record' and frozen.get('T_source') != 'record_object_formula')


def execution_seconds(frozen, *, whole_run):
    """Execution allowance only; pending must never enlarge a parent marker."""
    if packet_record_time_pending(frozen):
        return 432600 - 600  # Existing absolute formula ceiling; no new policy.
    return frozen['T'] - 600 if whole_run else frozen['item_seconds']


def apply_budget(loop, frozen, *, objects=None):
    if not isinstance(frozen, dict) or frozen.get('schema_version') != 'runtime-limits/v1':
        return False
    budget = frozen if objects is None or frozen.get('packet_v2') else derive_budget(
        {k:frozen[k] for k in ('S','O','capacity_source')}, route=frozen['route'],
        checks=frozen['checks'], objects=objects, concurrency=frozen['concurrency'])
    if objects is not None:
        budget = record_text_budget(budget, frozen)
        budget.update({key: frozen[key] for key in ('model_name', 'model_id', 'config_version', 'estimate_policy')
            if key in frozen})
    budget = cap_run_tokens(budget, frozen.get('C_cap'))
    from app.services.material_blocks.run_budget import LEGACY_ESTIMATE
    loop.estimate_policy = budget.get('estimate_policy', LEGACY_ESTIMATE)
    loop.max_input = budget['S']
    loop.max_output = budget['O']
    loop.total_token_budget = budget.get('cumulative_usage') == 'total_tokens'
    if budget['route'] != 'general' or loop.max_total_input is not None or loop.total_token_budget:
        loop.max_total_input = budget['C']
        if objects is None and budget.get('object_count', 1) > 1 and not frozen.get('packet_v2'):
            # One object of a batch: its fair share of the shared pool, so a heavy
            # object degrades only itself instead of starving the objects after it.
            loop.max_total_input = -(-budget['C'] // budget['object_count'])
    whole_run = objects is not None or bool(budget.get('packet_v2'))
    loop.max_seconds = execution_seconds(budget, whole_run=whole_run)
    if frozen.get('parent_deadline_at'):
        from datetime import datetime, timezone
        deadline = datetime.fromisoformat(frozen['parent_deadline_at'].replace('Z','+00:00'))
        loop.max_seconds = min(loop.max_seconds, max(0,(deadline-datetime.now(timezone.utc)).total_seconds()))
    loop.reserve_seconds = min(120, loop.max_seconds)
    loop.frozen_limits = {**deepcopy(budget), 'cumulative_input_limit_enabled':loop.max_total_input is not None}
    # Display provenance only: keep the frozen policy and all arithmetic above intact.
    loop.limit_provenance.update(
        S=dict(source='frozen', origin='model_registry' if budget.get('capacity_source') != 'unknown' else 'unknown',
            constraints=[dict(key='S', value=budget['S'], source='frozen')]),
        C=dict(source='frozen', origin='platform_default', constraints=[
            dict(key='C', value=budget['C'], source='frozen', basis=budget.get('C_source')),
            dict(key='object_count', value=budget.get('object_count'), source='frozen',
                basis='ceil(C/object_count)' if objects is None and budget.get('object_count', 1) > 1 else None)]),
        T=dict(source='frozen', origin='platform_default', constraints=[
            dict(key='pending_record_object_count' if packet_record_time_pending(budget) else 'T-600' if whole_run else 'item_seconds', value=execution_seconds(budget, whole_run=whole_run),
                source='frozen'), dict(key='parent_deadline_at', value=frozen.get('parent_deadline_at'), source='frozen')]))
    if loop.max_output:
        loop.final_output_tokens = min(loop.final_output_tokens, loop.max_output)
    return True


def parent_seconds(seconds, snapshot):
    deadline=(snapshot.get('_runtime_limits') or {}).get('parent_deadline_at')
    if not deadline:
        return seconds
    from datetime import datetime, timezone
    return min(seconds,max(0,(datetime.fromisoformat(deadline.replace('Z','+00:00'))-datetime.now(timezone.utc)).total_seconds()))


# Display only: saved reasons, judgements and evidence remain untouched.
UNFINISHED_REASONS = dict(
    packet_answer_shape_invalid='模型返回的检查结果格式仍不正确，本项未检查',
    packet_invalid_json='模型返回的检查结果无法解析，本项未检查',
    packet_single_object_capacity_blocked='资料太多，超出一次能处理的量',
    packet_context_length_rejected='资料太多，超出一次能处理的量',
    input_cap='资料太多，超出一次能处理的量',
    object_or_evidence_role_mismatch='回答引用的原文与本条不符，未采用',
    invalid_basis_claim='回答的出处说明不完整，未采用',
    basis_shape_invalid='回答的出处说明不完整，未采用',
    basis_structure_incomplete='回答的出处说明不完整，未采用',
    source_ref_unknown_or_unsent='回答引用的出处未找到，未采用',
    explicit_range_not_sent='回答引用的内容不在本次提供的原文中，未采用',
    source_range_not_sent='回答引用的内容不在本次提供的原文中，未采用',
    cross_object_reference='回答引用了其他对象的原文，未采用',
    invalid_label='回答未使用已确认的结果用词，未采用',
    invalid_label_scope_combination='回答与已确认的检查范围不符，未采用',
    answer_structure_incomplete='回答内容不完整，未采用',
    determinate_reason_missing='回答未说明判断原因，未采用',
    unverified_calculation='回答中的计算未能核对，未采用',
    material_preparation_incomplete='所需材料尚未整理完成',
    packet_fixed_calculation_incomplete='计算所需的原文字段不完整',
    reference_lookup_unavailable='没有取得可作标准的参考原文',
    reference_lookup_unbound='所选记录不能按名称查这个数据包',
    packet_fixed_preflight_capacity='本次资料无法在计算检查限额内完整发出',
    packet_fixed_attempt_capacity='本次检查已达到累计输入或调用次数上限',
    result_not_submitted='尚未收到这项检查的结果',
    not_submitted='尚未收到这项检查的结果',
    invalid_submission='这项检查结果未能保存',
    call_failed='检查服务中途出错，未能完成',
    total_token_cap='本次检查已达到使用限额',
    budget_exhausted='本次检查已达到使用限额',
)
CAPACITY_REASONS = {'packet_single_object_capacity_blocked', 'packet_context_length_rejected', 'input_cap', 'workflow_table_input_too_large'}


def item_failure_codes(item):
    return list(dict.fromkeys([*(item.get('gap_reasons') or []),
        *(item.get('hard_failures') or []), *(item.get('execution_errors') or []),
        *(item.get('format_errors') or []),
        *(r.get('code') for r in item.get('rejected_citations') or [] if r.get('code'))]))


def retry_block_reason(report, error_code=None):
    """A new attempt keeps the same materials; it cannot cure a size rejection."""
    report = report or {}
    codes = {error_code, (report.get('completion') or {}).get('stop_reason')}
    if 'budget_exhausted' in codes:
        return stop_label('budget_exhausted')
    for item in report.get('items') or []:
        if item.get('conclusion_code') == 'not_checked' or item.get('completion_state') == 'not_checked':
            codes.update(item_failure_codes(item))
    # Historical unledgered loops may deliver less on a retry. Only explicit
    # per-item size rejection (or an explicit transport error) blocks retry.
    if (codes & (CAPACITY_REASONS - {'input_cap'}) or
            report.get('schema_version') == 'check_items/v1' and 'input_cap' in codes):
        return '资料太多，补跑也无法完成，需要缩小技能里的资料范围后重新生成版本'
    return None


def pending_reason(item):
    """Host failure explanations, never an unaccepted answer's reasoning."""
    if item.get('conclusion_code') == 'not_checked' or item.get('completion_state') == 'not_checked':
        codes = item_failure_codes(item)
        if set(codes) & CAPACITY_REASONS:
            return UNFINISHED_REASONS['input_cap']
        reasons = [UNFINISHED_REASONS.get(code) or STOP_LABELS.get(code) for code in codes]
        return next((r for r in reasons if r), '尚未形成可用的检查结果')
    from app.services.evidence_floor_service import ITEM_REASONS
    reasons = item.get('review_reasons') or [
        '需要人工核对，原因见该项' if g == 'manual_required' else ITEM_REASONS.get(g, g if any('\u3400' <= c <= '\u9fff' for c in g) else '需要人工核对，原因见该项')
        for g in item.get('gap_reasons') or []]
    return '；'.join(dict.fromkeys(r.replace('模型判为需人工，理由见该项', '需要人工核对，原因见该项') for r in reasons if r)) or '需要人工核对，原因见该项'


def conclusion_notice(rows):
    """rows: dicts with status (done / manual_required / not_checked), label, reason.

    需人工 is a delivered conclusion; only 未检查 means the check did not finish."""
    n = {k: sum(r['status'] == k for r in rows) for k in ('done', 'manual_required', 'not_checked')}
    head = (f"已给出结论 {len(rows)-n['not_checked']}/{len(rows)} 项"
            f"（已核对 {n['done']}，需人工 {n['manual_required']}" + (f"，未检查 {n['not_checked']}" if n['not_checked'] else '') + '）')
    parts = []
    for status, title in (('not_checked', '未检查'), ('manual_required', '需人工')):
        groups = {}
        for r in rows:
            if r['status'] == status:
                key = (r['label'], r['reason'])
                groups[key] = groups.get(key, 0) + 1
        if groups:
            parts.append(title + '：' + '；'.join(f'{label} {count} 项——{reason}' for (label, reason), count in groups.items()))
    return head + ''.join('。' + p for p in parts)


def completion_summary(report):
    return conclusion_notice([dict(status=i.get('completion_state') or (
        'not_checked' if i['conclusion_code'] == 'not_checked' else
        'manual_required' if i['conclusion_code'] == 'manual_required' or i.get('gap_reasons') else 'done'),
        label=i['check_label'], reason=pending_reason(i)) for i in report['items']])


def text_coverage(checks, output, *, stop_reason=None):
    """Presence reconciliation only; no claim of evidence or clinical validity."""
    rows = []
    for check in checks:
        present = check['label'] in output
        rows.append({**check, 'status':'manual_required' if present else 'not_checked',
            'reason':'已交付文本，需人工核对结论与依据' if present else
                     stop_label(stop_reason) if stop_reason else '答复没有交代该检查项'})
    submitted = sum(r['status'] != 'not_checked' for r in rows)
    return dict(expected=len(checks), submitted=submitted, resolved=0,
        missing=len(checks)-submitted, items=rows, stop_reason=stop_reason,
        notice=f'完成 0/{len(checks)} 项，未完成原因：普通文本待人工核对；声明 {len(checks)} 项，交付 {submitted} 项。')


def expose_text_completion(result, frozen, *, reason=None):
    obj = result.get('output_object')
    if not frozen or (obj is not None and (not isinstance(obj, dict) or obj.get('schema_version')!='evidence_floor/v1')):
        return result
    output = result.get('output') or ''
    if not frozen.get('checks'):
        if not output.strip():
            result.update(status='failed', output='本次未形成可保存的答复；请复核任务要求后重试。')
        return result
    coverage = text_coverage(frozen['checks'], output, stop_reason=reason)
    result.setdefault('trace', {})['text_completion'] = coverage
    result['trace']['runtime_limits'] = deepcopy(frozen)
    result['completion'] = coverage
    if frozen['checks']:
        lines = [coverage['notice']]
        lines.extend(f"{r['label']}：{r['reason']}" for r in coverage['items'] if r['status']=='not_checked')
        result['output'] = '\n'.join([*lines, output])
    if not output.strip():
        result.update(status='failed', output='本次未形成可保存的答复；请复核任务要求后重试。')
    return result


def workflow_seconds(graph, skills, ceilings):
    """Longest DAG path; iteration waves include the frozen bounded body."""
    nodes = {n['id']:n for n in graph['nodes']}
    parents = {key:[] for key in nodes}
    for edge in graph.get('edges', []):
        parents[edge['target']].append(edge['source'])
    memo = {}
    def end(key):
        if key in memo:
            return memo[key]
        node = nodes[key]
        kind = node['type']
        cfg = node.get('config') or {}
        if kind == 'skill' and key in skills:
            cost = skills[key]['item_seconds']
        elif kind == 'iteration':
            waves = math.ceil(cfg.get('max_items', 50)/cfg.get('max_concurrency', 1))
            cost = waves * workflow_seconds(cfg['body'], skills, ceilings)
        else:
            cost = ceilings.get(kind, 30)
        cost *= (node.get('error_policy') or {}).get('max_attempts', 1)
        memo[key] = max((end(p) for p in parents[key]), default=0) + cost
        return memo[key]
    return min(432600, max((end(k) for k in nodes), default=0))


def workflow_cumulative(graph, skills):
    # Unlike wall-clock critical paths, parallel work still adds to cost. The shared
    # pool is the sum of its items' own caps: a ceiling here would starve later items.
    total=0
    for node in graph['nodes']:
        cfg=node.get('config') or {}
        if node['type']=='iteration':
            cost=cfg.get('max_items',50)*workflow_cumulative(cfg['body'],skills)
        elif node['type']=='skill' and node['id'] in skills:
            cost=skills[node['id']]['C']
        elif node['type']=='llm':
            cost=math.ceil(57304*1.25)
        else:
            cost=0
        total+=cost*(node.get('error_policy') or {}).get('max_attempts',1)
    return total


def table_completion(projection, marker):
    """Public coverage is independent of the ledger's persistence success."""
    if projection.get('check_runner_summary') is not None or any(
            (i.get('result') or {}).get('check_runner_report') for i in projection['items']):
        from app.services.check_runner.report import table_summary
        summary = table_summary(projection)
        cells = summary['cells']
        expected, resolved = cells['expected'], cells['judged']
        return dict(expected=expected, submitted=expected-cells['not_checked'], resolved=resolved,
            missing=cells['not_checked'], status=summary['status'], items=summary['items'],
            pending_scope=summary['pending_scope'],
            notice=f"已判断 {resolved}/{expected} 格；尚待范围判断 {summary['pending_scope']['objects']} 个对象、{summary['pending_scope']['rows']} 行")
    frozen = marker.get('runtime_limits') or {}
    checks = [c for b in frozen.values() for c in b.get('checks', [])]
    rows = []
    pending_scope = dict(objects=0, rows=0)
    material_incomplete = 0
    from app.services.check_result_completion import material_gap_notes, table_material_coverage
    for item in projection['items']:
        coverage = table_material_coverage(item)
        if coverage['scope_unknown']:
            pending_scope['objects'] += 1
            pending_scope['rows'] += len(item.get('row_indices') or [])
            continue
        material_incomplete += bool(material_gap_notes(coverage['gaps']))
        result = item.get('result') or {}
        nested = result.get('check_items_report')
        if nested:
            rows.extend(dict(object_id=i['object_id'],check_id=i['check_id'],label=i['check_label'],
                status='done' if i['conclusion_code'] in ('issue','no_concern','not_applicable','out_of_scope') and not i['gap_reasons'] else
                    'not_checked' if i['conclusion_code']=='not_checked' else 'manual_required',reason=pending_reason(i)) for i in nested['items'])
            continue
        delivered = item.get('checks', result.get('findings', []))
        declarations = checks or [dict(check_id=str(i),label=d.get('check_label',d.get('check_key','审核结果'))) for i,d in enumerate(delivered)] or [dict(check_id='legacy',label='审核结果')]
        for check in declarations:
            found = next((d for d in delivered if check['label'] in
                (d.get('check_label'),d.get('check_key'))),None)
            if found is None and not checks and len(delivered)==1:
                found=delivered[0]
            if found is None:
                state='not_checked'
                reason=item.get('safe_reason') or (stop_label(item.get('error_code')) if item.get('error_code') else '该检查项尚未交付结论')
            elif found.get('verdict')=='需人工' or found.get('gap_reasons'):
                state='manual_required'; reason=found.get('reason') or '判断与依据仍需人工核对'
            else:
                state='done'; reason=''
            rows.append(dict(object_id=str(item['item_index']),check_id=check['check_id'],label=check['label'],status=state,reason=reason))
    resolved=sum(r['status']=='done' for r in rows)
    submitted=sum(r['status']!='not_checked' for r in rows)
    notice = conclusion_notice(rows)
    if pending_scope['objects']:
        notice += f'。归属待核对 {pending_scope["objects"]} 组、{pending_scope["rows"]} 行，未纳入应查项数'
    if material_incomplete:
        notice += f'。另有 {material_incomplete} 组存在原表缺口'
    return dict(expected=len(rows),submitted=submitted,resolved=resolved,missing=len(rows)-submitted,
        status='complete' if submitted==len(rows) and not (pending_scope['objects'] or material_incomplete)
            else 'partial' if submitted else 'not_completed', items=rows, notice=notice,
        **({'pending_scope': pending_scope} if pending_scope['objects'] else {}))


def freeze_packet_pool(conn, run_id, runtime):
    """Extend the existing parent input pool, without resetting prior attempts."""
    from app.core.database import fetch_one, dumps_json, loads_json
    row = fetch_one(conn, 'SELECT options_json FROM general_runs WHERE run_id=%s FOR NO KEY UPDATE', (run_id,))
    options = loads_json(row['options_json'], {})
    pool = options.setdefault('_runtime_input_pool', {})
    limits = {k:runtime[k] for k in ('total_token_limit', 'stage_token_limit', 'authorized_batch_token_limit') if runtime.get(k) is not None}
    cap = options.get(RUN_TOKEN_CAP_OPTION)
    if type(cap) is int and cap > 0:
        # Caller cap (hospital batch items): one more ceiling on the same input+output pool.
        limits['run_token_cap'] = cap
    if 'packet_attempts' in pool:
        if pool['packet_limits'] != limits:
            raise ValueError('packet_pool_limits_changed')
        conn.commit()  # Existing reservations also release the parent row before preparation.
        return
    pool.update(packet_limits=limits, packet_attempts={}, packet_overrun=False)
    execute(conn, 'UPDATE general_runs SET options_json=%s WHERE run_id=%s', (dumps_json(options), run_id))
    conn.commit()


def packet_occupancy(pool):
    attempts = pool['packet_attempts'].values()
    return dict(known=sum(a['actual'] for a in attempts if a['state'] == 'settled'),
        unknown=sum(a['reserved'] for a in attempts if a['state'] == 'unknown'),
        inflight=sum(a['reserved'] for a in attempts if a['state'] == 'inflight'))


def packet_budget_block(pool, reserved):
    """An overrun is historical disclosure, not an admission veto."""
    occupancy = packet_occupancy(pool)
    occupied = sum(occupancy.values())
    violations = {name: dict(limit=limit, remaining=limit-occupied, deficit=occupied+reserved-limit)
        for name, limit in pool['packet_limits'].items() if occupied+reserved > limit}
    return dict(reason='remaining_tokens_insufficient', occupancy=occupancy,
        requested_reservation=reserved, violated_limits=violations) if violations else None


def reserve_packet_attempt(target, payload, attempt_id, *, count_receipt):
    """Persist one U(input)+max(output) reservation per HTTP attempt, atomically.

    The same attempt is charged to each frozen ancestor scope (record, stage,
    authorized batch) in one transaction. Locks always go from root to leaf.
    """
    from app.core.database import get_conn, fetch_one, fetch_all, dumps_json, loads_json
    from app.services.tool_loop_budget import ToolLoopBudgetExceeded
    from app.services.check_items_contract import digest
    source = getattr(target, 'source_context', {}) or {}
    run_id = source.get('general_run_id')
    if not run_id:
        raise ValueError('packet_budget_run_required')
    if count_receipt['messages_hash'] != digest(payload['messages']):
        raise ValueError('packet_count_receipt_changed')
    reserved = count_receipt['reserved_tokens']
    with get_conn() as conn:
        owners = fetch_all(conn, '''WITH RECURSIVE lineage AS (
            SELECT run_id,parent_run_id,options_json,0 AS depth FROM general_runs WHERE run_id=%s
            UNION ALL SELECT p.run_id,p.parent_run_id,p.options_json,l.depth+1 FROM general_runs p
            JOIN lineage l ON p.run_id=l.parent_run_id WHERE l.depth<16)
            SELECT run_id,(SELECT bool_or(depth=16 AND parent_run_id IS NOT NULL) FROM lineage) AS lineage_invalid
            FROM lineage WHERE options_json::jsonb #> '{_runtime_input_pool,packet_attempts}' IS NOT NULL
            ORDER BY depth DESC''', (run_id,))
        if not owners:
            raise ValueError('packet_budget_pool_required')
        if owners[0]['lineage_invalid']:
            raise ValueError('packet_budget_lineage_invalid')
        from app.services.check_items_contract import digest
        updates = []
        for owner in owners:
            row = fetch_one(conn, 'SELECT options_json FROM general_runs WHERE run_id=%s FOR NO KEY UPDATE', (owner['run_id'],))
            options = loads_json(row['options_json'], {})
            pool = options['_runtime_input_pool']
            if attempt_id in pool['packet_attempts']:
                raise ValueError('packet_budget_attempt_already_reserved')
            from app.services.packet_capacity import fixed_attempt_block
            fixed_block = fixed_attempt_block(options, pool, count_receipt, run_id=run_id, owner_run_id=owner['run_id'])
            block = fixed_block or packet_budget_block(pool, reserved)
            if block:
                block.update(owner_run_id=owner['run_id'], attempt_id=attempt_id)
                # Nothing has been reserved in any scope. Retain a content-free
                # explanation on the requesting run without changing pool usage.
                execute(conn, """UPDATE general_runs SET options_json=jsonb_set(
                    COALESCE(options_json,'{}')::jsonb,'{_packet_budget_last_block}',%s::jsonb)::text
                    WHERE run_id=%s""", (dumps_json(block), run_id))
                conn.commit()
                error = ToolLoopBudgetExceeded(fixed_block['reason'] if fixed_block else 'total_token_cap')
                error.budget_details = block
                raise error
            pool['packet_attempts'][attempt_id] = dict(state='inflight', reserved=reserved, actual=None,
                request_hash=digest(payload), run_id=run_id, count_receipt=deepcopy(count_receipt))
            updates.append((options,owner['run_id']))
        for options, owner_id in updates:
            execute(conn, 'UPDATE general_runs SET options_json=%s WHERE run_id=%s', (dumps_json(options), owner_id))
        conn.commit()
    return dict(run_id=owners[0]['run_id'], run_ids=[o['run_id'] for o in owners], attempt_id=attempt_id, reserved=reserved)


def settle_packet_attempt(reservation, usage=None, *, outcome='unknown'):
    """CAS settlement is idempotent; unknown outcomes keep their full reserve."""
    if reservation is None:
        return
    from app.core.database import get_conn, fetch_one, dumps_json, loads_json
    actual = None
    usage = usage or {}
    if outcome == 'rejected':
        actual = 0
    elif all(type(usage.get(k)) is int and usage[k] >= 0 for k in ('prompt_tokens', 'completion_tokens')):
        # Completion already includes reasoning; prompt includes cached tokens.
        actual = usage['prompt_tokens'] + usage['completion_tokens']
    state = 'settled' if actual is not None else 'unknown'
    with get_conn() as conn:
        for owner_id in reservation.get('run_ids', [reservation['run_id']]):
            row = fetch_one(conn, 'SELECT options_json FROM general_runs WHERE run_id=%s FOR NO KEY UPDATE', (owner_id,))
            options = loads_json(row['options_json'], {})
            pool = options['_runtime_input_pool']
            attempt = pool['packet_attempts'][reservation['attempt_id']]
            if attempt['state'] != 'inflight':
                # A later known receipt may resolve a previously unknown attempt once.
                if attempt['state'] != 'unknown' or actual is None:
                    continue
            attempt.update(state=state, actual=actual)
            if actual is not None and actual > attempt['reserved']:
                pool['packet_overrun'] = True
                attempt['overrun'] = actual-attempt['reserved']
            pool['packet_usage'] = packet_occupancy(pool)
            execute(conn, 'UPDATE general_runs SET options_json=%s WHERE run_id=%s', (dumps_json(options), owner_id))
        conn.commit()
