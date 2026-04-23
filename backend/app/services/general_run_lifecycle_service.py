"""General run lifecycle helpers — terminal state transitions.

Used by chat.py to mark runs as failed/cancelled in paths where the service
layer (general_task_service._run_task) does not get a chance to write status
itself (user Stop, tool timeout, or stream abandoned).

Design:
    - Idempotent: `WHERE status = 'running'` + `RETURNING run_id` ensures the
      first writer wins and subsequent calls no-op.
    - Only the winning writer appends the terminal run_progress event to
      general_run_events — event seq race is already absorbed by the UPDATE
      gate, so append_general_run_event's normal seq = MAX+1 path is safe.
"""
from __future__ import annotations

import logging
from typing import Literal, Optional

from app.core.database import fetch_one, get_conn, utc_now_iso
from app.services.general_run_event_service import append_general_run_event

logger = logging.getLogger(__name__)

RunTerminalStatus = Literal["failed", "cancelled", "success"]

_STATUS_LABELS: dict[str, str] = {
    "failed": "执行失败",
    "cancelled": "已取消",
    "success": "执行完成",
}


def mark_run_terminal(
    run_id: str,
    status: RunTerminalStatus,
    error_text: Optional[str] = None,
) -> bool:
    """Idempotently mark a general_run as terminal.

    Returns True if this call actually changed the DB (winner), False if the
    run was already terminal (no-op).
    """
    if not run_id:
        return False

    with get_conn() as conn:
        row = fetch_one(
            conn,
            """
            UPDATE general_runs
               SET status = %s,
                   error_text = COALESCE(%s, error_text),
                   ended_at = COALESCE(ended_at, %s)
             WHERE run_id = %s AND status = 'running'
            RETURNING run_id
            """,
            (status, error_text, utc_now_iso(), run_id),
        )
        changed = row is not None
        if changed:
            try:
                append_general_run_event(
                    conn,
                    run_id,
                    event_type="run_progress",
                    status=status,
                    label=_STATUS_LABELS.get(status, status),
                    detail=error_text or "",
                )
            except Exception:
                logger.exception(
                    "mark_run_terminal: failed to append terminal event for run_id=%s status=%s",
                    run_id, status,
                )
    return changed
