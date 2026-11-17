"""Persist the run-list projection in the SAME transaction as its source write.

All production general_runs inserts and changes to projection inputs use these
explicit write helpers. No read path interprets historical JSON for filtering.
"""
from __future__ import annotations

import json
import logging
import re

from app.core.database import fetch_all, execute as raw_execute, fetch_one as raw_fetch_one

logger = logging.getLogger(__name__)
SOURCE_COLUMNS = ('status', 'output_object_json', 'trace_json', 'agent_trace_json',
                  'skill_version_snapshot_json', 'options_json', 'inputs_json', 'cancel_requested_at')


def project_completion(row):
    """One Python authority, bounded to one run. Never modify a sealed result."""
    from app.services.check_result_completion import derive, for_saved_run, list_summary
    source = dict(row)
    try:
        # Decode once, including the legacy trace used twice by for_saved_run.
        for key in SOURCE_COLUMNS[1:]:
            if key == 'cancel_requested_at':
                continue  # Scalar stop evidence; never decode as JSON.
            raw = source.get(key)
            if not isinstance(raw, dict):
                try:
                    value = json.loads(raw or '{}')
                except (ValueError, TypeError):
                    value = {}
                source[key] = value if isinstance(value, dict) else {}
        completion = for_saved_run(source)
        if completion is None:
            completion = derive({}, status=source.get('status'))
        summary = list_summary(completion)
        if source.get('runtime_limits_error'):
            summary['runtime_limits_error'] = source['runtime_limits_error']
        return summary['state'], sorted(set(summary.get('limit_codes') or [])), summary
    except Exception as exc:
        # Presentation cannot prevent a run from being saved. Never retain a
        # previous complete state when recomputing a changed source fails.
        try:
            logger.warning('completion_projection_failed exception_type=%s', type(exc).__name__)
        except Exception:
            pass
        return 'coverage_unknown', [], dict(state='coverage_unknown', label='未知',
            pending=[], manual=[], can_claim_clear=False,
            runtime_limits_error=dict(code='completion_projection_failed', exception_type=type(exc).__name__))


def persist_completion(conn, row):
    state, codes, summary = project_completion(row)
    conn.execute('''UPDATE general_runs SET completion_state=%s,limit_codes=%s,
        completion_summary_json=%s WHERE run_id=%s''',
        (state, codes, json.dumps(summary, ensure_ascii=False), row['run_id']))


def _write(conn, query, params=()):
    # The source UPDATE already owns the row lock. RETURNING also identifies
    # every row in cascade/batch writes, without re-evaluating their WHERE.
    sql = query.rstrip().rstrip(';')
    has_returning = bool(re.search(r'\bRETURNING\b', sql, re.I))
    sql += (', ' if has_returning else ' RETURNING ') + 'general_runs.run_id AS _completion_run_id'
    rows = fetch_all(conn, sql, params)
    for result in rows:
        run_id = result.pop('_completion_run_id')
        source = conn.execute('SELECT run_id,' + ','.join(SOURCE_COLUMNS) +
            ' FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
        persist_completion(conn, dict(source))
    return rows


def _projection_write(query):
    # This adapter also preserves the module's ordinary DB interface for its
    # other tables and SELECTs. Only changes to actual completion inputs need
    # a projection; metadata/heartbeat/options-preserving writes do not.
    normalized = ' '.join(query.split())
    if re.match(r'INSERT\s+INTO\s+general_runs\b', normalized, re.I):
        return True
    if not re.match(r'UPDATE\s+general_runs\s+SET\b', normalized, re.I):
        return False
    assignments = re.split(r'\bWHERE\b', normalized, maxsplit=1, flags=re.I)[0]
    return bool(re.search(r'\b(status|output_object_json|trace_json|agent_trace_json|skill_version_snapshot_json)\s*=', assignments))


def execute_run_write(conn, query, params=()):
    if _projection_write(query):
        _write(conn, query, params)
    else:
        raw_execute(conn, query, params)


def fetch_one_run_write(conn, query, params=()):
    if not _projection_write(query):
        return raw_fetch_one(conn, query, params)
    rows = _write(conn, query, params)
    return rows[0] if rows else None
