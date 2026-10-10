"""Durable ledger for the controlled encounter iteration, never report storage."""
import hashlib
from copy import deepcopy
from contextlib import contextmanager

from app.core.database import execute, fetch_all, fetch_one, dumps_json, loads_json, utc_now_iso

MAX_TABLE_MODEL_RESPONSE_CHARS = 65536


def save_table_model_response(conn, item, content):
    """Persist before parsing/sanitizing; failed outputs live in their attempt.

    The attempt CAS also contains late replies after cancellation. Never put a
    diagnostic-only row in result_json: that column means canonical success.
    """
    content = content if isinstance(content, str) else ''
    response = {'content': content[:MAX_TABLE_MODEL_RESPONSE_CHARS],
                'original_chars': len(content), 'truncated': len(content) > MAX_TABLE_MODEL_RESPONSE_CHARS}
    row = fetch_one(conn, '''SELECT attempts_json FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND iteration_node_id='review_prescriptions' AND item_index=%s
        AND attempt=%s AND profile='ppi_table_review/v1' FOR UPDATE''',
        (item['parent_run_id'], item['item_index'], item['attempt']))
    if row is None:
        return False  # a newer attempt already owns the row
    history = loads_json(row['attempts_json'], [])
    if not history or history[-1]['attempt'] != item['attempt']:
        raise RuntimeError('workflow_table_attempt_conflict')
    # Keep the original failed JSON. A syntax-only second call belongs to the
    # same item attempt, never overwrites the judgement response.
    field = 'format_repair_response' if 'model_response' in history[-1] else 'model_response'
    history[-1][field] = response
    execute(conn, '''UPDATE workflow_v2_iteration_items SET attempts_json=%s
        WHERE parent_run_id=%s AND iteration_node_id='review_prescriptions' AND item_index=%s AND attempt=%s''',
        (dumps_json(history), item['parent_run_id'], item['item_index'], item['attempt']))
    conn.commit()
    return True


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
            from psycopg.pq import TransactionStatus
            if getattr(getattr(conn,'info',None),'transaction_status',None)==TransactionStatus.INERROR:
                conn.rollback()
            fetch_one(conn, 'SELECT pg_advisory_unlock(%s)', (key,))


def items(conn, parent_run_id):
    return fetch_all(conn, '''SELECT * FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s ORDER BY item_index''', (parent_run_id,))


def profile_items(conn, parent_run_id, *, profile, node):
    return fetch_all(conn, '''SELECT * FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND profile=%s AND iteration_node_id=%s ORDER BY item_index''',
        (parent_run_id, profile, node))


def save_profile_response(conn, item, response, *, correction):
    """Private response is durable before parsing; status/attempt CAS rejects late writes."""
    live = fetch_one(conn, '''SELECT * FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s FOR UPDATE''',
        (item['parent_run_id'], item['iteration_node_id'], item['item_index']))
    if not live or live['status'] != 'running' or live['attempt'] != item['attempt']:
        raise RuntimeError('workflow_table_attempt_conflict')
    history = loads_json(live['attempts_json'], [])
    history[-1].setdefault('scope_responses', []).append(dict(correction=correction, response=response))
    execute(conn, '''UPDATE workflow_v2_iteration_items SET attempts_json=%s
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s AND attempt=%s AND status='running' ''',
        (dumps_json(history),item['parent_run_id'],item['iteration_node_id'],item['item_index'],item['attempt']))
    conn.commit()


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
          else '子检查超时/仍在运行，可稍后继续核对' if error_code == 'workflow_batch_child_still_running'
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


def insert_table(conn, parent_run_id, index, prescription, *, profile='ppi_table_review/v1', iteration_node_id='review_prescriptions'):
    now = utc_now_iso()
    execute(conn, '''INSERT INTO workflow_v2_iteration_items
        (parent_run_id,iteration_node_id,item_index,profile,item_key,frozen_input_json,
         status,attempt,attempts_json,created_at,updated_at)
        VALUES(%s,%s,%s,%s,%s,%s,'pending',0,'[]',%s,%s)''',
        (parent_run_id, iteration_node_id, index, profile, prescription['item_key'], dumps_json(prescription), now, now))


def update_table(conn, item, *, status, retry=False, quota_pause=False, result=None, cost=None, error_code=None,
                 rejection_diagnostics=None, safe_reason=None, commit=True):
    """Canonical result + terminal state share one commit; late attempt CAS fails."""
    # Model diagnostics can be saved by the provider thread while the scheduler
    # still holds its pre-call row. Read the locked current history so a terminal
    # update/retry cannot erase that response.
    live = fetch_one(conn, '''SELECT * FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s FOR UPDATE''',
        (item['parent_run_id'], item['iteration_node_id'], item['item_index']))
    if not live or live['attempt'] != item['attempt'] or live['status'] != item['status']:
        raise RuntimeError('workflow_table_attempt_conflict')
    attempt = max(0, item['attempt'] + int(retry) - int(quota_pause))
    history = loads_json(live['attempts_json'], [])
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
        if result is not None and 'model_response' in history[-1]:
            result = {**result, 'model_response': history[-1]['model_response']}
    if history and safe_reason is not None:
        history[-1]['safe_reason'] = safe_reason
    child_run_id=item.get('child_run_id')
    if item.get('profile')=='document_sections/v1' and result is not None:
        candidate=(result.get('child_run') or {}).get('run_id')
        # Before dispatch the child has an allocated id but no general_runs row
        # yet. Keep that provisional binding in JSON, respecting the FK here.
        if candidate and fetch_one(conn,'SELECT run_id FROM general_runs WHERE run_id=%s',(candidate,)):
            child_run_id=candidate
        if history:
            history[-1]['child_run_id']=child_run_id
            if (result.get('child_run') or {}).get('trace') is not None:
                history[-1]['trace']=deepcopy(result['child_run']['trace'])
    row = fetch_one(conn, '''UPDATE workflow_v2_iteration_items SET status=%s,attempt=%s,
        attempts_json=%s,result_json=COALESCE(%s,result_json),cost_json=COALESCE(%s,cost_json),
        error_code=%s,safe_reason=%s,updated_at=%s,child_run_id=%s WHERE parent_run_id=%s AND iteration_node_id=%s
        AND item_index=%s AND attempt=%s AND status=%s RETURNING *''',
        (status, attempt, dumps_json(history), dumps_json(result) if result is not None else None,
         dumps_json(cost) if cost is not None else None, error_code, safe_reason, utc_now_iso(),child_run_id,
         item['parent_run_id'], item['iteration_node_id'], item['item_index'], item['attempt'], item['status']))
    if not row:
        raise RuntimeError('workflow_table_attempt_conflict')
    if commit:
        conn.commit()
    return row


def table_projection(conn, parent_run_id):
    rows = items(conn, parent_run_id)
    values = [{'item_index': r['item_index'], 'item_key': r['item_key'], 'status': r['status'],
             'attempt': r['attempt'], 'result': _without_model_response(loads_json(r['result_json'], None)),
             'cost': loads_json(r['cost_json'], {}), 'total_cost': table_cost_total(r),
             'attempts': [_without_model_response(h) for h in loads_json(r['attempts_json'], [])], 'error_code': r['error_code']}
            for r in rows if r['profile'] == 'ppi_table_review/v1']
    from app.services.evidence_miss_guards import annotate_projection
    return annotate_projection(rows, values)[0]


def _without_model_response(value):
    # This projection flows into general_runs outputs, checkpoints and traces.
    # Full responses belong exclusively to the run's private iteration ledger.
    return {k: v for k, v in value.items() if k not in {'model_response', 'format_repair_response'}} if isinstance(value, dict) else value


def table_cost_total(row):
    current = loads_json(row['cost_json'], {})
    previous = [h.get('cost', {}) for h in loads_json(row['attempts_json'], []) if h['attempt'] < row['attempt']]
    costs = previous + [current]
    result = {}
    for key in ('logical_calls', 'http_attempts', 'prompt_tokens', 'completion_tokens', 'duration_ms', 'model_duration_ms', 'retrieval_duration_ms'):
        values = [c.get(key) for c in costs]
        result[key] = sum(values) if all(isinstance(v, (int, float)) for v in values) else None
    return result

# PACK-PR2 uses the same durable rows, with a narrow profile and attempt CAS.
PACKET_PROFILE = 'per_check_packet/v1'
PACKET_NODE = 'check_packets'


def packet_items(conn, run_id):
    return profile_items(conn, run_id, profile=PACKET_PROFILE, node=PACKET_NODE)


def packet_row(conn, item, *, lock=False):
    row = fetch_one(conn, '''SELECT * FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s AND profile=%s'''
        + (' FOR UPDATE' if lock else ''),
        (item['parent_run_id'], PACKET_NODE, item['item_index'], PACKET_PROFILE))
    if not row or row['attempt'] != item['attempt'] or row['status'] != item['status']:
        raise RuntimeError('packet_attempt_conflict')
    return row


def claim_packet(conn, item):
    if item['profile'] != PACKET_PROFILE or item['iteration_node_id'] != PACKET_NODE or item['status'] != 'pending':
        raise RuntimeError('packet_not_pending')
    packet_row(conn, item, lock=True)
    return update_table(conn, item, status='running', retry=True)


def begin_packet_call(conn, item):
    """Persist before transport. Unknown outcomes are never replayed on recovery."""
    live = packet_row(conn, item, lock=True)
    history = loads_json(live['attempts_json'], [])
    round_index = history[-1].get('logical_calls', 0)
    if round_index >= 2:
        raise RuntimeError('packet_correction_exhausted')
    history[-1]['logical_calls'] = round_index + 1
    execute(conn, '''UPDATE workflow_v2_iteration_items SET attempts_json=%s
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s
        AND profile=%s AND attempt=%s AND status='running' ''',
        (dumps_json(history), item['parent_run_id'], PACKET_NODE, item['item_index'], PACKET_PROFILE, item['attempt']))
    conn.commit()
    return round_index


def save_packet_attempt(conn, item, response, *, round_index):
    live = packet_row(conn, item, lock=True)
    history = loads_json(live['attempts_json'], [])
    if history[-1].get('logical_calls') != round_index + 1:
        raise RuntimeError('packet_attempt_conflict')
    history[-1].setdefault('packet_responses', []).append(dict(round=round_index, response=deepcopy(response)))
    execute(conn, '''UPDATE workflow_v2_iteration_items SET attempts_json=%s
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s
        AND profile=%s AND attempt=%s AND status='running' ''',
        (dumps_json(history), item['parent_run_id'], PACKET_NODE, item['item_index'], PACKET_PROFILE, item['attempt']))
    conn.commit()


def finish_packet(conn, item, *, result, error_code=None):
    lock_parent_for_submission(conn,item["parent_run_id"])
    packet_row(conn, item, lock=True)
    return update_table(conn, item, status='success' if result['execution_state'] in
        ('technical_complete', 'manual_required') else 'failed', result=result, error_code=error_code)


def cancel_packets(conn, run_id, *, reason='cancelled'):
    rows = fetch_all(conn, '''SELECT * FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND profile=%s AND iteration_node_id=%s
        AND status IN ('pending','running') FOR UPDATE''', (run_id, PACKET_PROFILE, PACKET_NODE))
    for row in rows:
        update_table(conn, row, status='failed', error_code=reason,
                     result=dict(execution_state='cancelled'), commit=False)
    # Scope shares the parent lifetime; its late response CAS must fail too.
    rows = fetch_all(conn, '''SELECT * FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND profile='object_scope/v1' AND iteration_node_id='classify_object_scope'
        AND status IN ('pending','running') FOR UPDATE''', (run_id,))
    for row in rows:
        update_table(conn, row, status='failed', error_code=reason, commit=False)


def lock_parent_for_submission(conn, run_id):
    """Serialize terminal packet/scope writes with the parent's cancellation latch."""
    row=fetch_one(conn,'SELECT status,cancel_requested_at FROM general_runs WHERE run_id=%s FOR SHARE',(run_id,))
    if not row or row['cancel_requested_at'] or row['status']=='cancelled':
        raise InterruptedError('cancelled')
    if row['status'] not in ('running','queued'):
        raise RuntimeError('packet_parent_terminal')
