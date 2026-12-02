"""Durable ledger for the controlled encounter iteration, never report storage."""
import hashlib
import json
from copy import deepcopy
from contextlib import contextmanager, nullcontext

from app.core.database import execute, fetch_all, fetch_one, dumps_json, loads_json, utc_now_iso
from app.llm.provider_quota import disable_wait

from app.services import packet_storage

MAX_TABLE_MODEL_RESPONSE_CHARS = 65536




def lock_key(run_id):
    return int.from_bytes(hashlib.sha256(('encounter-batch:' + run_id).encode()).digest()[:8],
                          'big', signed=True)


@contextmanager
def executor_lock(conn, run_id):
    key = lock_key(run_id)
    acquired = fetch_one(conn, 'SELECT pg_try_advisory_lock(%s) AS acquired', (key,))['acquired']
    try:
        with disable_wait() if acquired else nullcontext():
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


def stop_unstarted_for_budget(conn, parent_run_id):
    from app.services.general_run_persistence import execute_run_write

    now = utc_now_iso()
    stopped = [row['child_run_id'] for row in fetch_all(conn, '''
        UPDATE workflow_v2_iteration_items SET status='failed', error_code='budget_exhausted',
               safe_reason='本次试跑的用量已用完，这一份没有开始', updated_at=%s
        WHERE parent_run_id=%s AND status='pending' RETURNING child_run_id''', (now, parent_run_id))
        if row['child_run_id']]
    if stopped:
        # Child status is a completion input: write it through the projection boundary.
        execute_run_write(conn, '''UPDATE general_runs SET status='failed', error_text='budget_exhausted', ended_at=%s
            WHERE run_id = ANY(%s) AND status='queued' ''', (now, stopped))
    conn.commit()
    return len(stopped)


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


def insert(conn, parent_run_id, index, resource, child_run_id=None, error_code=None, *, reuse=None):
    now = utc_now_iso()
    history = ([{'attempt': 1, 'child_run_id': child_run_id, 'status': 'pending'}]
               if child_run_id else [])
    execute(conn, '''INSERT INTO workflow_v2_iteration_items
        (parent_run_id,iteration_node_id,item_index,encounter_id,version_id,child_run_id,
         status,attempt,attempts_json,error_code,safe_reason,created_at,updated_at,result_json)
        VALUES(%s,'check_records',%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
        (parent_run_id, index, resource['encounter_id'], resource['version_id'], child_run_id,
         'success' if reuse else 'failed' if error_code else 'pending', 1 if child_run_id else 0,
         dumps_json(history), error_code, '该就诊或冻结能力当前不可用' if error_code else None, now, now,
         dumps_json({'reuse': reuse}) if reuse else None))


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


def insert_table(conn, parent_run_id, index, prescription, *, profile, iteration_node_id, reuse=None):
    now = utc_now_iso()
    if profile == "per_check_packet/v2" and packet_storage.load_shared(conn, parent_run_id):
        prescription = packet_storage.freeze_resource(prescription)
    execute(conn, '''INSERT INTO workflow_v2_iteration_items
        (parent_run_id,iteration_node_id,item_index,profile,item_key,frozen_input_json,
         status,attempt,attempts_json,created_at,updated_at,result_json)
        VALUES(%s,%s,%s,%s,%s,%s,%s,0,'[]',%s,%s,%s)''',
        (parent_run_id, iteration_node_id, index, profile, prescription['item_key'], dumps_json(prescription),
         'success' if reuse else 'pending', now, now, dumps_json({'reuse': reuse}) if reuse else None))


class TableOneShotCheckpoint:
    """Checkpoint on the existing object's current attempt, bound to its child run."""

    def __init__(self, conn, binding, run_id):
        self.conn = conn
        self.parent_id = binding['parent_run_id']
        self.item_key = binding['item_key']
        self.run_id = run_id
        self.attempt = None

    @staticmethod
    def resumable_child(item):
        if item.get('profile') != 'user_table_review/v1' or item['status'] not in ('running', 'pending', 'failed'):
            return None
        history = loads_json(item['attempts_json'], [])
        latest = history[-1] if history else {}
        child = (loads_json(item['result_json'], {}) or {}).get('child_run') or {}
        run_id = child.get('run_id')
        if (run_id and latest.get('attempt') == item['attempt']
                and latest.get('child_run_id') == run_id and latest.get('table_one_shot')):
            return run_id

    def _load(self, *, lock=False):
        row = fetch_one(self.conn, """SELECT iteration_node_id,item_index,status,attempt,attempts_json,result_json
            FROM workflow_v2_iteration_items WHERE parent_run_id=%s AND item_key=%s
            AND profile='user_table_review/v1'""" + (' FOR UPDATE' if lock else ''),
            (self.parent_id, self.item_key))
        child = (loads_json(row['result_json'], {}) or {}).get('child_run', {}) if row else {}
        history = loads_json(row['attempts_json'], []) if row else []
        if (not row or row['status'] != 'running' or child.get('run_id') != self.run_id
                or not history or history[-1].get('attempt') != row['attempt']
                or self.attempt not in (None, row['attempt'])):
            raise RuntimeError('workflow_table_attempt_conflict')
        self.attempt = row['attempt']
        return row, history

    def read(self):
        _, history = self._load()
        return history[-1].get('table_one_shot', {})

    def save(self, state):
        try:
            row, history = self._load(lock=True)
            history[-1].update(child_run_id=self.run_id, table_one_shot=state)
            execute(self.conn, """UPDATE workflow_v2_iteration_items SET attempts_json=%s,updated_at=%s
                WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s""",
                (dumps_json(history), utc_now_iso(), self.parent_id, row['iteration_node_id'], row['item_index']))
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise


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
    live = packet_storage.hydrate_row(conn, live)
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
    if item.get('profile') == 'per_check_packet/v2' and packet_storage.load_shared(conn, item['parent_run_id']):
        resource = loads_json(live['frozen_input_json'], {})
        if result is not None:
            result = packet_storage.pack_result(result, resource, history)
        history = packet_storage.pack_attempts(history, resource)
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
    return packet_storage.hydrate_row(conn, row)




def reset_failed_table(conn, item, *, by_user_id, allow_incomplete=False):
    """A user's rerun of a failed object: pending with a fresh attempt budget.

    The prior failure stays in attempts_json as a closing marker, so the
    exhausted attempts, their reason and the failed child run remain traceable.
    The stale partial result is cleared so a pending object never shows it. Late CAS fails."""
    history = loads_json(item['attempts_json'], [])
    if item['status'] != 'failed' and not (allow_incomplete and item['status'] == 'success'):
        raise RuntimeError('workflow_table_attempt_conflict')
    previous_child = ((loads_json(item['result_json'], {}) or {}).get('child_run') or {}).get('run_id')
    history.append({'kind': 'manual_rerun_failed', 'at': utc_now_iso(), 'by_user_id': by_user_id,
                    'previous_attempt': item['attempt'], 'previous_status': item['status'],
                    'error_code': item['error_code'], 'safe_reason': item['safe_reason'],
                    'previous_child_run_id': previous_child})
    history[-1]['previous_result'] = loads_json(item['result_json'], {})
    row = fetch_one(conn, '''UPDATE workflow_v2_iteration_items SET status='pending',attempt=0,
        attempts_json=%s,result_json=NULL,error_code=NULL,safe_reason=NULL,updated_at=%s
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s AND attempt=%s AND status=%s
        RETURNING *''',
        (dumps_json(history), utc_now_iso(), item['parent_run_id'], item['iteration_node_id'],
         item['item_index'], item['attempt'], item['status']))
    if not row:
        raise RuntimeError('workflow_table_attempt_conflict')
    return row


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
PACKET_PROFILES = (PACKET_PROFILE, 'per_check_packet/v2')


def _packet_rows(conn, run_id):
    return fetch_all(conn, '''SELECT * FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND profile=ANY(%s) AND iteration_node_id=%s ORDER BY item_index''',
        (run_id, list(PACKET_PROFILES), PACKET_NODE))


def packet_items(conn, run_id):
    rows = _packet_rows(conn, run_id)
    shared = packet_storage.load_shared(conn, run_id) if any(r['profile'] == 'per_check_packet/v2' for r in rows) else None
    return [packet_storage.hydrate_row(conn, r, shared) for r in rows]


def packet_proof_items(conn, run_id):
    """Verify the same stored references without re-encoding the expanded ledger."""
    rows = _packet_rows(conn, run_id)
    shared = packet_storage.load_shared(conn, run_id) if any(r['profile'] == 'per_check_packet/v2' for r in rows) else None
    proof = packet_storage.PacketProofRead(shared)
    for row in rows:
        parts = packet_storage.hydrate_parts(conn, row, proof=proof)
        if parts is None:
            yield row, loads_json(row['frozen_input_json'], {}), loads_json(row['result_json'], {})
        else:
            resource, _, result = parts
            yield row, resource, {} if result is None else result


def _raw_packet_row(conn, item, *, lock=False, columns='*'):
    row = fetch_one(conn, f"""SELECT {columns} FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s AND profile=%s"""
        + (' FOR UPDATE' if lock else ''),
        (item['parent_run_id'], PACKET_NODE, item['item_index'], item['profile']))
    if not row or row['attempt'] != item['attempt'] or row['status'] != item['status']:
        raise RuntimeError('packet_attempt_conflict')
    return row


def check_packet_claim(conn, item, *, lock=False):
    # Stop/admission checks need only the claim. The worker already validated
    # its frozen input; the submission path still verifies the persisted seals.
    _raw_packet_row(conn, item, lock=lock, columns='attempt,status')


def packet_row(conn, item, *, lock=False):
    row = _raw_packet_row(conn, item, lock=lock)
    return packet_storage.hydrate_row(conn, row)


def _save_packet_v2(conn, item, *, status=None, result=None, error_code=None,
                    response=None, round_index=None, checkpoint=None):
    """Prepare large JSON without locks, then commit only the unchanged raw row.

    Diagnostics can arrive during preparation. Release both locks before a
    reload, and check the parent's stop latch before doing that work again.
    """
    try:
        while True:
            _parent_for_submission(conn, item['parent_run_id'], lock=False)
            raw = _raw_packet_row(conn, item, columns="*, ctid::text AS row_location, xmin::text AS row_version")
            shared_raw = fetch_one(conn, 'SELECT run_id,packet_shared_json,options_json FROM general_runs WHERE run_id=%s',
                (item['parent_run_id'],))
            shared = packet_storage.expand_shared(shared_raw or {}, conn=conn)
            live = packet_storage.hydrate_row(conn, raw, shared)
            history = loads_json(live['attempts_json'], [])
            prepared_result = result
            packed_history = None
            if status is None:
                if not history or history[-1].get('logical_calls') != round_index + 1:
                    raise RuntimeError('packet_attempt_conflict')
                history[-1].setdefault('packet_responses', []).append(dict(
                    round=round_index, response=deepcopy(response), checkpoint=deepcopy(checkpoint)))
            elif history:
                history[-1].update(status=status, error_code=error_code,
                    cost=loads_json(live['cost_json'], {}))
                if result is not None and 'model_response' in history[-1]:
                    prepared_result = {**result, 'model_response':history[-1]['model_response']}
                # The input and the existing responses did not change. Preserve
                # their packed references when touching attempt status and cost.
                packed_history = loads_json(raw['attempts_json'], [])
                packed_history[-1].update(status=status, error_code=error_code,
                                          cost=history[-1]['cost'])
            if shared:
                resource = loads_json(live['frozen_input_json'], {})
                if prepared_result is not None:
                    prepared_result = packet_storage.pack_result(prepared_result, resource, history)
                if packed_history is None:
                    packed_history = packet_storage.pack_attempts(history, resource)
            history_json = dumps_json(packed_history if packed_history is not None else history)
            result_json = dumps_json(prepared_result) if prepared_result is not None else None

            lock_parent_for_submission(conn, item['parent_run_id'])
            current = _raw_packet_row(conn, item, lock=True,
                columns="attempt,status,ctid::text AS row_location,xmin::text AS row_version")
            current_shared = fetch_one(conn, 'SELECT run_id,packet_shared_json,options_json FROM general_runs WHERE run_id=%s',
                (item['parent_run_id'],))
            if current_shared != shared_raw or any(current[key] != raw[key] for key in ('row_location', 'row_version')):
                conn.rollback()  # Never rehydrate/repack while holding either lock.
                continue
            if status is None:
                execute(conn, '''UPDATE workflow_v2_iteration_items SET attempts_json=%s
                    WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s
                    AND profile=%s AND attempt=%s AND status='running' ''',
                    (history_json, item['parent_run_id'], PACKET_NODE, item['item_index'], item['profile'], item['attempt']))
                conn.commit()
                return
            row = fetch_one(conn, '''UPDATE workflow_v2_iteration_items SET status=%s,
                attempts_json=%s,result_json=COALESCE(%s,result_json),error_code=%s,
                safe_reason=NULL,updated_at=%s,child_run_id=%s
                WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s
                AND profile=%s AND attempt=%s AND status=%s RETURNING *''',
                (status, history_json, result_json, error_code, utc_now_iso(), live.get('child_run_id'),
                 item['parent_run_id'], PACKET_NODE, item['item_index'], item['profile'], item['attempt'], item['status']))
            if not row:
                raise RuntimeError('packet_attempt_conflict')
            conn.commit()
            return packet_storage.hydrate_row(conn, row, shared)
    except BaseException:
        conn.rollback()
        raise


def claim_packet(conn, item):
    if item['profile'] not in PACKET_PROFILES or item['iteration_node_id'] != PACKET_NODE or item['status'] != 'pending':
        raise RuntimeError('packet_not_pending')
    packet_row(conn, item, lock=True)
    return update_table(conn, item, status='running', retry=True)


def begin_packet_call(conn, item):
    """Persist before transport. Unknown outcomes are never replayed on recovery."""
    live = _raw_packet_row(conn, item, lock=True, columns='attempt,status,attempts_json')
    history = loads_json(live['attempts_json'], [])
    round_index = history[-1].get('logical_calls', 0)
    if round_index >= 2:
        raise RuntimeError('packet_correction_exhausted')
    history[-1]['logical_calls'] = round_index + 1
    execute(conn, '''UPDATE workflow_v2_iteration_items SET attempts_json=%s
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s
        AND profile=%s AND attempt=%s AND status='running' ''',
        (dumps_json(history), item['parent_run_id'], PACKET_NODE, item['item_index'], item['profile'], item['attempt']))
    conn.commit()
    return round_index


def save_packet_attempt(conn, item, response, *, round_index, checkpoint=None):
    if item['profile'] == 'per_check_packet/v2' and checkpoint is not None:
        return _save_packet_v2(conn, item, response=response, round_index=round_index, checkpoint=checkpoint)
    if checkpoint is not None:
        lock_parent_for_submission(conn, item['parent_run_id'])
    live = packet_row(conn, item, lock=True)
    history = loads_json(live['attempts_json'], [])
    if history[-1].get('logical_calls') != round_index + 1:
        raise RuntimeError('packet_attempt_conflict')
    entry = dict(round=round_index, response=deepcopy(response))
    if checkpoint is not None:
        entry['checkpoint'] = deepcopy(checkpoint)
    history[-1].setdefault('packet_responses', []).append(entry)
    if item['profile'] == 'per_check_packet/v2' and packet_storage.load_shared(conn, item['parent_run_id']):
        history = packet_storage.pack_attempts(history, loads_json(live['frozen_input_json'], {}))
    execute(conn, '''UPDATE workflow_v2_iteration_items SET attempts_json=%s
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s
        AND profile=%s AND attempt=%s AND status='running' ''',
        (dumps_json(history), item['parent_run_id'], PACKET_NODE, item['item_index'], item['profile'], item['attempt']))
    conn.commit()


def finish_packet(conn, item, *, result, error_code=None):
    if item['profile'] == 'per_check_packet/v2':
        return _save_packet_v2(conn, item, status='success', result=result, error_code=error_code)
    lock_parent_for_submission(conn,item["parent_run_id"])
    packet_row(conn, item, lock=True)
    return update_table(conn, item, status='success' if result['execution_state'] in
        ('technical_complete', 'manual_required') else 'failed', result=result, error_code=error_code)


def cancel_packets(conn, run_id, *, reason='cancelled'):
    rows = fetch_all(conn, '''SELECT * FROM workflow_v2_iteration_items
        WHERE parent_run_id=%s AND profile=ANY(%s) AND iteration_node_id=%s
        AND status IN ('pending','running') FOR UPDATE''', (run_id, list(PACKET_PROFILES), PACKET_NODE))
    for row in rows:
        if row['profile'] == 'per_check_packet/v2':
            # Cancellation changes only outer metadata. Keep packed references,
            # response/checkpoint seals and their original JSON key order intact;
            # expanding and repacking them here would hold this lock for minutes.
            history = json.loads(row['attempts_json']) if row['attempts_json'] is not None else []
            preserved = json.loads(row['result_json']) if row['result_json'] is not None else {}
            if not isinstance(history, list) or any(not isinstance(entry, dict) for entry in history):
                raise ValueError('packet_cancel_history_invalid')
            if not isinstance(preserved, dict):
                raise ValueError('packet_cancel_result_invalid')
            if history:
                history[-1].update(status='failed', error_code=reason, cost=loads_json(row['cost_json'], {}))
            execute(conn, '''UPDATE workflow_v2_iteration_items SET status='failed',attempts_json=%s,
                result_json=%s,error_code=%s,safe_reason=NULL,updated_at=%s
                WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s
                AND profile=%s AND attempt=%s AND status=%s''',
                (dumps_json(history), dumps_json(dict(preserved, execution_state='cancelled')), reason,
                 utc_now_iso(), row['parent_run_id'], row['iteration_node_id'], row['item_index'],
                 row['profile'], row['attempt'], row['status']))
            continue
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
    _parent_for_submission(conn, run_id, lock=True)


def _parent_for_submission(conn, run_id, *, lock):
    row=fetch_one(conn,'SELECT status,cancel_requested_at FROM general_runs WHERE run_id=%s'
        + (' FOR SHARE' if lock else ''),(run_id,))
    if not row or row['cancel_requested_at'] or row['status']=='cancelled':
        raise InterruptedError('cancelled')
    if row['status'] not in ('running','queued'):
        raise RuntimeError('packet_parent_terminal')


def save_packet_progress(conn, item, result):
    """Commit the signed first unique answers before any missing-item followup."""
    if item['profile'] == 'per_check_packet/v2':
        return _save_packet_v2(conn, item, status='running', result=result)
    lock_parent_for_submission(conn, item['parent_run_id'])
    packet_row(conn, item, lock=True)
    return update_table(conn, item, status='running', result=result)


NARRATIVE_PROFILE = 'narrative_prepare/v1'


def narrative_items(conn, key):
    return fetch_all(conn, '''SELECT * FROM workflow_v2_iteration_items
        WHERE profile=%s AND iteration_node_id=%s ORDER BY item_index''', (NARRATIVE_PROFILE,'prepare:'+key))


def begin_narrative_call(conn, item):
    live = fetch_one(conn, '''SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s
        AND iteration_node_id=%s AND item_index=%s FOR UPDATE''',
        (item['parent_run_id'],item['iteration_node_id'],item['item_index']))
    if not live or live['status'] != 'running' or live['attempt'] != item['attempt']:
        raise RuntimeError('narrative_attempt_conflict')
    history = loads_json(live['attempts_json'],[])
    if history[-1].get('logical_calls',0):
        raise RuntimeError('narrative_attempt_already_started')
    history[-1]['logical_calls'] = 1
    history[-1]['narrative_transport'] = dict(state='claimed', attempts=[])
    execute(conn, '''UPDATE workflow_v2_iteration_items SET attempts_json=%s WHERE parent_run_id=%s
        AND iteration_node_id=%s AND item_index=%s''',
        (dumps_json(history),item['parent_run_id'],item['iteration_node_id'],item['item_index']))
    conn.commit()


def narrative_row(conn, item):
    live = fetch_one(conn,'''SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s
        AND iteration_node_id=%s AND item_index=%s AND profile=%s FOR UPDATE''',
        (item['parent_run_id'],item['iteration_node_id'],item['item_index'],NARRATIVE_PROFILE))
    if not live or live['attempt']!=item['attempt'] or live['status']!=item['status']:
        raise RuntimeError('narrative_attempt_conflict')
    return live


def narrative_transport_event(conn, item, event):
    """Persist transport evidence before send, on the existing attempt ledger."""
    live = narrative_row(conn,item)
    history = loads_json(live['attempts_json'],[])
    transport = history[-1].get('narrative_transport') if history else None
    if transport is None:
        raise RuntimeError('narrative_transport_not_claimed')
    kind = event['event']
    if kind == 'opened':
        if any(a['attempt_id']==event['attempt_id'] for a in transport['attempts']):
            raise RuntimeError('narrative_transport_attempt_conflict')
        transport['attempts'].append(dict(attempt_id=event['attempt_id'],run_id=event['run_id'],
            logical_call_id=event['logical_call_id'],retry_index=event['retry_index'],request_hash=event['request_hash'],sent=False))
    elif kind == 'delivery_observed':
        transport['delivery_observed'] = True
    else:
        attempt = next(a for a in transport['attempts'] if a['attempt_id']==event['attempt_id'])
        if kind == 'reserved':
            attempt['reservation'] = deepcopy(event['reservation'])
        elif kind == 'sending':
            attempt['sent'] = True
        elif kind == 'settled':
            attempt.update(settlement=event['outcome'],sent=event['request_sent'])
        else:
            raise RuntimeError('narrative_transport_event_invalid')
    transport['state'] = 'sent_unknown' if transport.get('delivery_observed') or any(a['sent'] for a in transport['attempts']) else 'claimed'
    execute(conn,'''UPDATE workflow_v2_iteration_items SET attempts_json=%s WHERE parent_run_id=%s
        AND iteration_node_id=%s AND item_index=%s AND attempt=%s''',
        (dumps_json(history),item['parent_run_id'],item['iteration_node_id'],item['item_index'],item['attempt']))
    conn.commit()


def narrative_dispatch_state(conn, item):
    """Unprocessed requests are reusable only with zero unresolved fees.

    Missing legacy evidence stays unknown. Opened IDs cover a crash between
    the fee commit and its ledger callback; the atomic leaf pool is authoritative.
    """
    history = loads_json(item['attempts_json'],[])
    if not history:
        return 'unclaimed'
    last = history[-1]
    if last.get('narrative_response'):
        return 'responded'
    transport = last.get('narrative_transport')
    if not transport or transport.get('delivery_observed'):
        return 'sent_unknown'
    for attempt in transport['attempts']:
        # HTTP delivery alone is not processing: an explicit rejection (e.g.
        # 429) plus its zero-cost settlement proves this attempt is safe to retry.
        if attempt.get('sent') and attempt.get('settlement') != 'rejected':
            return 'sent_unknown'
        row = fetch_one(conn,'SELECT options_json FROM general_runs WHERE run_id=%s',(attempt['run_id'],))
        pool = loads_json(row['options_json'],{}).get('_runtime_input_pool',{}) if row else {}
        if 'packet_attempts' not in pool:
            return 'sent_unknown'
        fee = pool['packet_attempts'].get(attempt['attempt_id'])
        if attempt.get('sent') and not fee:
            return 'sent_unknown'
        if fee and (fee['state']!='settled' or fee.get('actual')!=0):
            return 'sent_unknown'
    return 'not_sent'


def reclaim_narrative_item(conn, item, run_id):
    live = narrative_row(conn,item)
    if live['result_json'] or narrative_dispatch_state(conn,live) not in ('unclaimed','not_sent'):
        raise RuntimeError('narrative_segment_not_resumable')
    row = fetch_one(conn,'''UPDATE workflow_v2_iteration_items SET parent_run_id=%s,status='pending',error_code=NULL
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s AND attempt=%s
        AND status=%s AND attempts_json=%s AND result_json IS NULL RETURNING *''',
        (run_id,live['parent_run_id'],live['iteration_node_id'],live['item_index'],live['attempt'],live['status'],live['attempts_json']))
    if not row:
        raise RuntimeError('narrative_attempt_conflict')
    conn.commit()
    return row


def mark_narrative_not_sent(conn, item):
    live = narrative_row(conn,item)
    if narrative_dispatch_state(conn,live) != 'not_sent':
        return False
    history = loads_json(live['attempts_json'],[])
    history[-1]['narrative_transport']['state'] = 'not_sent'
    execute(conn,'''UPDATE workflow_v2_iteration_items SET attempts_json=%s,status='failed',error_code='narrative_not_sent'
        WHERE parent_run_id=%s AND iteration_node_id=%s AND item_index=%s AND attempt=%s''',
        (dumps_json(history),item['parent_run_id'],item['iteration_node_id'],item['item_index'],item['attempt']))
    conn.commit()
    return True


def save_narrative_response(conn, item, checkpoint):
    """Raw response before parsing, including a concurrent cancellation.

    A cancellation stops dispatch; it cannot erase an already received response.
    Attempt CAS and the unique response slot reject late/duplicate overwrites.
    """
    live = fetch_one(conn, '''SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s
        AND iteration_node_id=%s AND item_index=%s FOR UPDATE''',
        (item['parent_run_id'],item['iteration_node_id'],item['item_index']))
    if not live or live['attempt'] != item['attempt'] or live['status'] not in ('running','failed'):
        raise RuntimeError('narrative_attempt_conflict')
    history = loads_json(live['attempts_json'],[])
    if not history or history[-1].get('logical_calls') != 1 or history[-1].get('narrative_response'):
        raise RuntimeError('narrative_response_conflict')
    history[-1]['narrative_response'] = deepcopy(checkpoint)
    if history[-1].get('narrative_transport'):
        history[-1]['narrative_transport']['state'] = 'responded'
    execute(conn, '''UPDATE workflow_v2_iteration_items SET attempts_json=%s WHERE parent_run_id=%s
        AND iteration_node_id=%s AND item_index=%s''',
        (dumps_json(history),item['parent_run_id'],item['iteration_node_id'],item['item_index']))
    conn.commit()
