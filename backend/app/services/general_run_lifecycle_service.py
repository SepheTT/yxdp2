"""General run lifecycle helpers — terminal state transitions + liveness.

Used by chat.py to mark runs as failed/cancelled in paths where the service
layer (general_task_service._run_task) does not get a chance to write status
itself (user Stop, tool timeout, or stream abandoned). Also provides a
heartbeat context manager so front-ends can detect hard backend crashes
where try/finally never ran.

Design:
    - Idempotent: `WHERE status = 'running'` + `RETURNING run_id` ensures the
      first writer wins and subsequent calls no-op.
    - Only the winning writer appends the terminal run_progress event to
      general_run_events — event seq race is already absorbed by the UPDATE
      gate, so append_general_run_event's normal seq = MAX+1 path is safe.
    - Heartbeat writes run via asyncio.to_thread to avoid blocking the event
      loop; uses `WHERE status = 'running'` so terminal runs never get
      revived by a late heartbeat write.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from contextlib import asynccontextmanager, contextmanager, suppress
from typing import AsyncIterator, Iterator, Literal, Optional

from app.core.database import execute, fetch_one, get_conn, utc_now_iso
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

    Critical: the terminal UPDATE and the run_progress event are written in
    SEPARATE transactions / connections. If they shared a connection and
    append_general_run_event raised a real psycopg error, the conn would
    enter an aborted-transaction state — the try/except would absorb the
    Python exception, but `with get_conn()` exit would attempt commit, the
    aborted txn would silently roll back, and the UPDATE would be lost. By
    committing the UPDATE first (via its own `with` block exit) then doing
    a fresh connection for the event append, a failed append only loses
    the event row, never the terminal status.
    """
    if not run_id:
        return False

    # Step 1: terminal UPDATE in its own transaction. Pool context exit
    # commits on success.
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

    # Step 2: best-effort event append on a separate connection. The
    # terminal status is already committed and durable; a failure here
    # only loses the run_progress event row.
    if changed:
        try:
            with get_conn() as event_conn:
                append_general_run_event(
                    event_conn,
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


HEARTBEAT_INTERVAL_SECONDS = 15.0


def _update_heartbeat_sync(run_id: str) -> None:
    """Bump last_heartbeat_at for a running general_run. No-op for terminal runs."""
    with get_conn() as conn:
        execute(
            conn,
            "UPDATE general_runs SET last_heartbeat_at = NOW() "
            "WHERE run_id = %s AND status = 'running'",
            (run_id,),
        )


@asynccontextmanager
async def run_heartbeat(
    run_id: str,
    interval_s: float = HEARTBEAT_INTERVAL_SECONDS,
) -> AsyncIterator[None]:
    """Write a heartbeat every `interval_s` seconds for the lifetime of the context.

    DB UPDATE runs in a worker thread (`asyncio.to_thread`) so it does not
    block the event loop. The task is cancelled cleanly on exit — any
    in-flight UPDATE finishes, and CancelledError is suppressed on the
    awaited task to avoid spurious warnings.
    """
    if not run_id:
        # Nothing to heartbeat; enter+exit without doing anything.
        yield
        return

    async def _beat() -> None:
        while True:
            try:
                await asyncio.to_thread(_update_heartbeat_sync, run_id)
            except Exception:
                logger.debug("heartbeat write failed for run_id=%s", run_id, exc_info=True)
            await asyncio.sleep(interval_s)

    task = asyncio.create_task(_beat())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@contextmanager
def run_heartbeat_sync(
    run_id: str,
    interval_s: float = HEARTBEAT_INTERVAL_SECONDS,
) -> Iterator[None]:
    """Sync variant of run_heartbeat for code that runs in a thread pool
    (e.g. general_task_service.run_skill_sync / _run_task).

    Spawns a daemon thread that writes heartbeats until the stop event is
    set on context exit. The thread exits promptly because Event.wait()
    unblocks immediately when set().
    """
    if not run_id:
        yield
        return

    stop_event = threading.Event()

    def _beat() -> None:
        while not stop_event.is_set():
            try:
                _update_heartbeat_sync(run_id)
            except Exception:
                logger.debug("heartbeat write failed for run_id=%s", run_id, exc_info=True)
            # Returns True if stop was signaled, False if timed out — we use
            # the timeout behavior as the interval between beats.
            stop_event.wait(interval_s)

    thread = threading.Thread(
        target=_beat,
        daemon=True,
        name=f"heartbeat-{run_id[:8]}",
    )
    thread.start()
    try:
        yield
    finally:
        stop_event.set()
        # Don't join — daemon thread will exit promptly. Avoiding the join
        # keeps the caller from blocking if the heartbeat UPDATE is mid-flight.
