"""Workflow display composition. Never change lifecycle, sealed reports or evidence decisions."""
from copy import deepcopy

from app.core.database import fetch_all, loads_json


def workflow_parts(row):
    inputs = row.get('inputs') or loads_json(row.get('inputs_json'), {}) or {}
    # Batch entry points own their existing denominators and result pages.
    if inputs.get('_table_review') or inputs.get('_batch_check') or inputs.get('_document_sections'):
        return []
    trace = row.get('trace') or loads_json(row.get('trace_json'), {}) or {}
    workflow = (row.get('workflow_trace') or trace.get('workflow_trace')
                or loads_json(row.get('workflow_trace_json'), {}) or {})
    if not isinstance(workflow, dict) or workflow.get('format') != 'general_workflow_v2':
        return []
    # Retries replace the previous attempt; iteration objects stay separate.
    parts = {}
    for node in workflow.get('nodes') or []:
        if node.get('type') == 'skill' and node.get('status') != 'skipped':
            parts[(node.get('node_id'), node.get('iteration_index'))] = deepcopy(node)
    return list(parts.values())


def unknown_completion(status='success'):
    from app.services.check_result_completion import derive
    return derive({}, status=status)


def compose(parts, *, status='success'):
    """The least complete part wins. Different check denominators are NEVER added."""
    if not parts:
        return None
    from app.services.check_result_completion import ACTIVE, FAILED
    values = [p.get('result_completion') or unknown_completion(p.get('status')) for p in parts]
    states = {c['state'] for c in values}
    failed_part = any(p.get('status') in FAILED for p in parts)
    state = ('processing' if status in ACTIVE else 'incomplete' if status in FAILED or failed_part or 'incomplete' in states
             else 'coverage_unknown' if 'coverage_unknown' in states
             else 'processing' if 'processing' in states else 'complete')
    result = unknown_completion(status)
    result.update(state=state, label={'processing': '运行中', 'incomplete': '没查完',
        'coverage_unknown': '覆盖范围待核对', 'complete': '检查已结束'}[state],
        coverage_known=all(c.get('coverage_known') for c in values),
        can_claim_clear=state == 'complete' and all(c.get('can_claim_clear') for c in values),
        scope_note='各部分按各自检查范围分别计数，不相加。',
        # Counts remain on each part, not a misleading parent total.
        expected=None, checked=0, issue_count=0, manual_count=0,
        parts=[{k: deepcopy(p[k]) for k in ('node_id', 'label', 'iteration_index', 'status',
            'child_run_id', 'child_run_purpose', 'result_completion') if k in p} for p in parts])
    for field in ('pending', 'manual'):
        result[field] = [{**item, 'label': (p.get('label') or '检查部分') + ' · ' + item['label']}
            for p, c in zip(parts, values) for item in c.get(field) or []]
    result['stop_reasons'] = list(dict.fromkeys(r for c in values for r in c.get('stop_reasons') or []))
    result['limit_codes'] = sorted({code for c in values for code in c.get('limit_codes') or []}
        | {h['code'] for c in values for h in (c.get('runtime_limits') or {}).get('hits') or []})
    if state == 'complete':
        result['label'] = ('需人工' if any(c.get('manual_count') or c.get('manual') for c in values)
            else '有问题' if any(c.get('issue_count') for c in values)
            else '没有符合的对象' if all(c.get('coverage_known') and c.get('expected') == 0 for c in values)
            else '完整无问题' if result['can_claim_clear'] else '覆盖范围待核对')
    return result


def project_saved(conn, detail, *, user_id, role):
    """Enrich old node indexes at read time after parent ACL; no writes or reruns.

    A saved parent link alone cannot grant access to a child's completion prose.
    The ordinary child detail endpoint remains responsible for report validation.
    """
    parts = workflow_parts(detail)
    if not parts:
        return None
    from app.services.object_access_policy import check_object_read_access
    from app.services.runtime_limit_visibility import safe_for_saved_run
    ids = list({p['child_run_id'] for p in parts if p.get('child_run_id')})
    rows = fetch_all(conn, '''SELECT run_id,parent_run_id,run_purpose,status,output_object_json,
        trace_json,agent_trace_json,skill_version_snapshot_json,options_json,cancel_requested_at
        FROM general_runs WHERE parent_run_id=%s AND run_id=ANY(%s)''', (detail['run_id'], ids)) if ids else []
    children = {r['run_id']: r for r in rows}
    for part in parts:
        child = children.get(part.get('child_run_id'))
        allowed = child and not check_object_read_access(conn, table_name='general_runs',
            id_column='run_id', id_value=child['run_id'], user_id=user_id, role=role, owner_column='user_id')
        if allowed:
            part['child_run_purpose'] = child['run_purpose']
            part['result_completion'] = safe_for_saved_run(child) or unknown_completion(child['status'])
        else:
            part['result_completion'] = unknown_completion(part.get('status'))
    # Only the display trace is decorated; output_object and its seal stay intact.
    workflow = deepcopy(detail.get('workflow_trace') or {})
    by_key = {(p.get('node_id'), p.get('iteration_index')): p for p in parts}
    workflow['nodes'] = [{**node, **{k: part[k] for k in ('result_completion', 'child_run_purpose') if k in part}}
        if (part := by_key.get((node.get('node_id'), node.get('iteration_index')))) else node
        for node in workflow.get('nodes') or []]
    detail['workflow_trace'] = workflow
    return compose(parts, status=detail.get('status'))
