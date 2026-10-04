"""Durable ledger for the controlled encounter iteration, never report storage."""
import hashlib
from contextlib import contextmanager

from app.core.database import execute, fetch_all, fetch_one, dumps_json, loads_json, utc_now_iso


def lock_key(run_id):
    return int.from_bytes(hashlib.sha256(('encounter-batch:' + run_id).encode()).digest()[:8],
                          'big', signed=True)


@contextmanager
def executor_lock(conn, run_id):
    key = lock_key(run_id)
    acquired = fetch_one(conn, 'SELECT pg_try_advisory_lock(%s) AS acquired', (key,))['acquired']
    try:
        yield acquired
    finally:
        if acquired:
            fetch_one(conn, 'SELECT pg_advisory_unlock(%s)', (key,))


def items(conn, parent_run_id):
    return fetch_all(conn, '''SELECT * FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s ORDER BY item_index''', (parent_run_id,))


def insert(conn, parent_run_id, index, resource, child_run_id=None, error_code=None):
    now = utc_now_iso()
    history = ([{'attempt': 1, 'child_run_id': child_run_id, 'status': 'pending'}]
               if child_run_id else [])
    execute(conn, '''INSERT INTO workflow_v2_iteration_items
        (parent_run_id,iteration_node_id,item_index,encounter_id,version_id,child_run_id,
         status,attempt,attempts_json,error_code,safe_reason,created_at,updated_at)
        VALUES(%s,'check_records',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
        (parent_run_id, index, resource['encounter_id'], resource['version_id'], child_run_id,
         'failed' if error_code else 'pending', 1 if child_run_id else 0,
         dumps_json(history), error_code, '该就诊或冻结能力当前不可用' if error_code else None, now, now))


def update(conn, item, *, status, child_run_id=None, error_code=None, retry=False, commit=True):
    """Attempt CAS prevents a late result from replacing a newer child."""
    child_run_id = child_run_id or item['child_run_id']
    attempt = item['attempt'] + (1 if retry else 0)
    history = loads_json(item['attempts_json'], [])
    if retry:
        history.append({'attempt': attempt, 'child_run_id': child_run_id, 'status': status})
    elif history:
        history[-1].update(status=status, error_code=error_code)
    row = fetch_one(conn, '''UPDATE workflow_v2_iteration_items SET status=%s,child_run_id=%s,
        attempt=%s,attempts_json=%s,error_code=%s,safe_reason=%s,updated_at=%s
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s AND attempt=%s
        AND child_run_id IS NOT DISTINCT FROM %s RETURNING *''',
        (status, child_run_id, attempt, dumps_json(history), error_code,
         ('创建时未能冻结该病历，请新建批次' if error_code == 'workflow_batch_freeze_missing'
          else '该份检查失败，请核对后继续') if error_code else None, utc_now_iso(),
         item['parent_run_id'], item['iteration_node_id'], item['item_index'],
         item['attempt'], item['child_run_id']))
    if not row:
        raise RuntimeError('workflow_batch_attempt_conflict')
    if commit:
        conn.commit()  # A failure here is a control failure: dispatch must stop.
    return row


def index_projection(conn, parent_run_id):
    rows = items(conn, parent_run_id)
    return [{'child_run_id': row['child_run_id'], 'status': row['status'],
             **({'error_code': row['error_code'], 'safe_reason': row['safe_reason']}
                if row['error_code'] else {})} for row in rows]


def insert_table(conn, parent_run_id, index, prescription):
    now = utc_now_iso()
    execute(conn, '''INSERT INTO workflow_v2_iteration_items
        (parent_run_id,iteration_node_id,item_index,profile,item_key,frozen_input_json,
         status,attempt,attempts_json,created_at,updated_at)
        VALUES(%s,'review_prescriptions',%s,'ppi_table_review/v1',%s,%s,'pending',0,'[]',%s,%s)''',
        (parent_run_id, index, prescription['item_key'], dumps_json(prescription), now, now))


def update_table(conn, item, *, status, retry=False, result=None, cost=None, error_code=None,
                 rejection_diagnostics=None):
    """Canonical result + terminal state share one commit; late attempt CAS fails."""
    attempt = item['attempt'] + int(retry)
    history = loads_json(item['attempts_json'], [])
    if retry:
        if history:
            history[-1]['cost'] = loads_json(item['cost_json'], {})
            if item['status'] == 'running' and item['result_json'] is None:
                history[-1]['outcome_unknown'] = True
                history[-1]['cost']['duration_ms'] = None
        history.append({'attempt': attempt, 'status': status})
    elif history:
        history[-1].update(status=status, error_code=error_code, cost=cost or loads_json(item['cost_json'], {}))
        if rejection_diagnostics is not None:
            history[-1]['rejection_diagnostics'] = rejection_diagnostics
    row = fetch_one(conn, '''UPDATE workflow_v2_iteration_items SET status=%s,attempt=%s,
        attempts_json=%s,result_json=COALESCE(%s,result_json),cost_json=COALESCE(%s,cost_json),
        error_code=%s,updated_at=%s WHERE parent_run_id=%s AND iteration_node_id=%s
        AND item_index=%s AND attempt=%s AND status=%s RETURNING *''',
        (status, attempt, dumps_json(history), dumps_json(result) if result is not None else None,
         dumps_json(cost) if cost is not None else None, error_code, utc_now_iso(),
         item['parent_run_id'], item['iteration_node_id'], item['item_index'], item['attempt'], item['status']))
    if not row:
        raise RuntimeError('workflow_table_attempt_conflict')
    conn.commit()
    return row


def table_projection(conn, parent_run_id):
    return [{'item_index': r['item_index'], 'item_key': r['item_key'], 'status': r['status'],
             'attempt': r['attempt'], 'result': loads_json(r['result_json'], None),
             'cost': loads_json(r['cost_json'], {}), 'total_cost': table_cost_total(r), 'attempts': loads_json(r['attempts_json'], []), 'error_code': r['error_code']}
            for r in items(conn, parent_run_id) if r['profile'] == 'ppi_table_review/v1']


def table_cost_total(row):
    current = loads_json(row['cost_json'], {})
    previous = [h.get('cost', {}) for h in loads_json(row['attempts_json'], []) if h['attempt'] < row['attempt']]
    costs = previous + [current]
    result = {}
    for key in ('logical_calls', 'http_attempts', 'prompt_tokens', 'completion_tokens', 'duration_ms', 'model_duration_ms', 'retrieval_duration_ms'):
        values = [c.get(key) for c in costs]
        result[key] = sum(values) if all(isinstance(v, (int, float)) for v in values) else None
    return result
