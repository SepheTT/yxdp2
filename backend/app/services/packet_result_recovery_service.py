"""Once-only terminal packet aggregation; readers only schedule existing workers."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
import logging
import threading
import time
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row

from app.core.config import get_settings
from app.core.database import dumps_json, fetch_one, loads_json, utc_now_iso
from app.services.general_run_event_service import append_general_run_event
from app.services.general_run_persistence import fetch_one_run_write

KEY = '_packet_result_recovery'
MAX_SECONDS = 360
logger = logging.getLogger(__name__)
_scheduled = set()
_schedule_lock = threading.Lock()


@contextmanager
def _connection(*, reconstruction=False):
    # Never reuse the executor's potentially closed/aborted connection.
    with psycopg.connect(get_settings().pg_dsn, row_factory=dict_row, connect_timeout=5,
            options=f'-c statement_timeout={30000 if reconstruction else 5000} -c lock_timeout=1000',
            application_name='packet_result_recovery') as conn:
        yield conn


def _eligible(row, *, retry_failed=False, executing=False):
    if not row or row.get('status') not in ('failed', 'cancelled') or row.get('output') or row.get('output_object_json'):
        return False
    options = loads_json(row.get('options_json'), {})
    frozen = options.get('_packet_execution') or {}
    marker = options.get(KEY) or {}
    return (frozen.get('mode') == 'per_check_packet/v2'
        and '_packet_v2_preparation' in options and '_packet_v2_plan' in options
        and (executing or retry_failed or marker.get('state') not in ('failed', 'saved'))
        and (executing or retry_failed or marker.get('state') != 'running' or marker.get('attempts', 0) < 2))


def _metadata(run_id, state, reason='', **counts):
    return dict(run_id=run_id, state=state, reason=reason, checked=counts.get('checked'),
        uncompleted=counts.get('uncompleted'), elapsed_seconds=counts.get('elapsed_seconds'))


def _mark(conn, run_id, marker, *, expected_attempt=None):
    changed = fetch_one_run_write(conn, '''UPDATE general_runs SET options_json=(options_json::jsonb ||
        jsonb_build_object(%s::text,%s::jsonb))::text WHERE run_id=%s
        AND status IN ('failed','cancelled') AND COALESCE(output,'')=''
        AND (output_object_json IS NULL OR output_object_json='')
        AND (%s::text IS NULL OR options_json::jsonb->%s->>'attempt_id'=%s) RETURNING run_id''',
        (KEY, dumps_json(marker), run_id, expected_attempt, KEY, expected_attempt))
    if changed:
        append_general_run_event(conn, run_id, event_type='packet_result_recovery',
            status='running' if marker['state'] in ('pending', 'running') else 'error',
            label='正在保存已完成结果' if marker['state'] in ('pending','running') else '部分结果尚未保存',
            payload=marker)
    conn.commit()
    return bool(changed)


def _persist_child(run_id, attempt_id, deadline):
    """Own all source checks and final CAS in a fresh, killable transaction."""
    try:
        with _connection(reconstruction=True) as conn:
            row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
            if not _eligible(row, executing=True):
                return
            options = loads_json(row['options_json'], {})
            current_marker = options.get(KEY) or {}
            if current_marker.get('attempt_id') != attempt_id or current_marker.get('state') != 'running':
                return
            from app.services.per_check_packet_service import project_terminal_v2_result
            result = project_terminal_v2_result(conn, row)
            if time.monotonic() >= deadline:
                raise TimeoutError('packet_result_recovery_timeout')
            if not result.get('output_object_json'):
                _mark(conn, run_id, dict(state='failed', reason='verification_unavailable', attempt_id=attempt_id,
                    attempts=current_marker.get('attempts', 1)), expected_attempt=attempt_id)
                return
            report = loads_json(result['output_object_json'], {})
            completion = report['completion']
            marker = dict(state='saved', attempt_id=attempt_id, checked=completion['resolved_pairs'],
                uncompleted=completion['uncompleted_pairs'], finished_at=utc_now_iso(),
                attempts=(options.get(KEY) or {}).get('attempts', 1))
            # All expensive validation finishes before this atomic source write.
            # A concurrent normal result, retry or changed input wins unchanged.
            saved = fetch_one_run_write(conn, '''UPDATE general_runs SET output=%s,output_object_json=%s,
                agent_trace_json=%s,trace_json=%s,options_json=(options_json::jsonb ||
                    jsonb_build_object(%s::text,%s::jsonb))::text
                WHERE run_id=%s AND status=%s AND COALESCE(output,'')=''
                  AND (output_object_json IS NULL OR output_object_json='')
                  AND inputs_json IS NOT DISTINCT FROM %s AND skill_version_id=%s
                  AND options_json::jsonb->%s->>'attempt_id'=%s
                  AND options_json::jsonb->'_packet_execution'=%s::jsonb
                  AND options_json::jsonb->'_packet_v2_plan'=%s::jsonb
                  AND options_json::jsonb->'_packet_v2_preparation'=%s::jsonb
                  AND options_json::jsonb->'_packet_v2_blocked' IS NOT DISTINCT FROM %s::jsonb
                  AND options_json::jsonb->'_packet_fixed_coverage' IS NOT DISTINCT FROM %s::jsonb
                  AND options_json::jsonb->'_packet_run_input_hash' IS NOT DISTINCT FROM %s::jsonb RETURNING run_id''',
                (result['output'], result['output_object_json'], result['agent_trace_json'], result['trace_json'],
                 KEY, dumps_json(marker), run_id, row['status'], row.get('inputs_json'), row['skill_version_id'],
                 KEY, attempt_id, dumps_json(options['_packet_execution']), dumps_json(options['_packet_v2_plan']),
                 dumps_json(options['_packet_v2_preparation']),
                 dumps_json(options['_packet_v2_blocked']) if '_packet_v2_blocked' in options else None,
                 dumps_json(options['_packet_fixed_coverage']) if '_packet_fixed_coverage' in options else None,
                 dumps_json(options['_packet_run_input_hash']) if '_packet_run_input_hash' in options else None))
            if saved:
                append_general_run_event(conn, run_id, event_type='packet_result_recovery', status='done',
                    label='已保存部分结果', payload=marker)
            if time.monotonic() >= deadline:
                # Context exit rolls back source write + completion + event.
                raise TimeoutError('packet_result_recovery_timeout')
            conn.commit()
    except TimeoutError:
        raise SystemExit(124)
    except (psycopg.OperationalError, psycopg.InterfaceError):
        # Stable child exit metadata, never a provider/body/patient exception.
        raise SystemExit(75)
    except Exception:
        raise SystemExit(1)


def recover_terminal_packet_result(run_id, timeout_seconds=MAX_SECONDS, *, retry_failed=False):
    """Operational entry point. Metadata only; source reconstruction never escapes."""
    started = time.monotonic()
    seconds = min(MAX_SECONDS, max(0, timeout_seconds))
    attempt_id = uuid4().hex
    try:
        with _connection() as conn:
            from app.services import workflow_v2_iteration_store as store
            with store.executor_lock(conn, run_id) as acquired:
                if not acquired:
                    return _metadata(run_id, 'skipped', 'executor_active')
                row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
                if not _eligible(row, retry_failed=retry_failed):
                    return _metadata(run_id, 'skipped', 'not_eligible')
                previous = loads_json(row.get('options_json'), {}).get(KEY) or {}
                attempts = previous.get('attempts', 0) + 1
                if not _mark(conn, run_id, dict(state='running', attempt_id=attempt_id,
                        attempts=attempts, started_at=utc_now_iso())):
                    return _metadata(run_id, 'skipped', 'not_eligible')
                from app.services.patient_record_job_process import run_child
                deadline = time.monotonic() + seconds
                try:
                    asyncio.run(run_child(_persist_child, (run_id, attempt_id, deadline), seconds=seconds,
                        deadline_monotonic=deadline+10))  # Execution budget + at most ten seconds reaping.
                except TimeoutError:
                    _mark(conn, run_id, dict(state='failed', reason='timeout', attempt_id=attempt_id,
                        attempts=attempts), expected_attempt=attempt_id)
                except RuntimeError as exc:
                    pending = getattr(exc, 'exitcode', None) == 75
                    _mark(conn, run_id, dict(state='pending' if pending else 'failed',
                        reason='database_unavailable' if pending else ('timeout' if getattr(exc, 'exitcode', None) == 124 else 'reconstruction_failed'),
                        attempt_id=attempt_id, attempts=attempts), expected_attempt=attempt_id)
                current = fetch_one(conn, 'SELECT options_json FROM general_runs WHERE run_id=%s', (run_id,)) or {}
                marker = loads_json(current.get('options_json'), {}).get(KEY) or {}
                return _metadata(run_id, marker.get('state', 'skipped'), marker.get('reason', ''),
                    checked=marker.get('checked'), uncompleted=marker.get('uncompleted'),
                    elapsed_seconds=round(time.monotonic()-started, 3))
    except (psycopg.OperationalError, psycopg.InterfaceError):
        logger.warning('packet_result_recovery_pending run_id=%s reason=database_unavailable', run_id)
        return _metadata(run_id, 'pending', 'database_unavailable')
    except Exception as exc:
        logger.warning('packet_result_recovery_failed run_id=%s exception_type=%s', run_id, type(exc).__name__)
        return _metadata(run_id, 'failed', 'reconstruction_failed')


recover_terminal_v2_result = recover_terminal_packet_result


def schedule_terminal_packet_recovery(run_id, row=None):
    """GET/terminal callbacks do no reconstruction or additional DB acquisition."""
    if row is not None and not _eligible(row):
        return False
    with _schedule_lock:
        if run_id in _scheduled:
            return False
        _scheduled.add(run_id)
    def work():
        try:
            recover_terminal_packet_result(run_id)
        finally:
            with _schedule_lock:
                _scheduled.discard(run_id)
    try:
        from app.services.general_task_service import _EXECUTOR
        _EXECUTOR.submit(work)
        return True
    except Exception:
        with _schedule_lock:
            _scheduled.discard(run_id)
        return False


def schedule_pending_packet_recoveries(conn):
    """Use the existing startup/minute janitor; failed/timeout work stays stopped."""
    from app.core.database import fetch_all
    rows = fetch_all(conn, '''SELECT run_id FROM general_runs WHERE status IN ('failed','cancelled')
        AND COALESCE(output,'')='' AND (output_object_json IS NULL OR output_object_json='')
        AND options_json::jsonb->'_packet_execution'->>'mode'='per_check_packet/v2'
        AND options_json::jsonb ? '_packet_v2_preparation' AND options_json::jsonb ? '_packet_v2_plan'
        AND (COALESCE(options_json::jsonb->%s->>'state','pending')='pending'
          OR (options_json::jsonb->%s->>'state'='running'
            AND (options_json::jsonb->%s->>'started_at')::timestamptz < now()-interval '360 seconds'
            AND COALESCE((options_json::jsonb->%s->>'attempts')::int,0)<2))
        ORDER BY ended_at LIMIT 3''', (KEY, KEY, KEY, KEY))
    for row in rows:
        schedule_terminal_packet_recovery(row['run_id'])


def recovery_notice(row):
    marker = (loads_json(row.get('options_json'), {}).get(KEY) or {})
    if _eligible(row):
        return '正在保存已完成的部分结果，请稍后刷新。'
    if (not row.get('output') and not row.get('output_object_json')
            and (marker.get('state') == 'failed' or (marker.get('state') == 'running' and marker.get('attempts', 0) >= 2))):
        return '部分结果尚未保存，请联系管理员处理。'
    return None


def project_target_terminal_read(conn, row):
    """Recover a frozen scope on read when no page plan was ever committed."""
    if (not row or row.get('status') not in ('failed','cancelled') or row.get('process_cleared_at')
            or row.get('output') or row.get('output_object_json')):
        return row
    options=loads_json(row.get('options_json'),{})
    frozen=options.get('_packet_execution') or {}
    if frozen.get('mode') != 'per_check_packet/v2' or '_packet_v2_plan' in options:
        return row
    preparation = frozen.get('fact_preparation') or {}
    target = '_packet_v2_target_scope' in options and any(
        declaration.get('purpose') == 'target' for declaration in preparation.get('classifications') or [])
    if not target and not (preparation.get('calculation_plan') and options.get('_packet_run_input_hash')):
        return row
    from app.services.per_check_packet_service import project_terminal_v2_result
    return project_terminal_v2_result(conn,row)
