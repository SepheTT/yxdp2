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

from app.services.general_run_persistence import fetch_one_run_write as fetch_one


import asyncio
import logging
import inspect
from functools import wraps
import subprocess
import threading
from contextlib import asynccontextmanager, contextmanager, suppress
from typing import Any, AsyncIterator, Iterator, Literal, Optional

from app.core.database import bounded_run_connection, execute, fetch_all, get_conn, utc_now_iso
from app.services.general_run_event_service import append_general_run_event

logger = logging.getLogger(__name__)

RunTerminalStatus = Literal["failed", "cancelled", "success"]

_STATUS_LABELS: dict[str, str] = {
    "failed": "执行失败",
    "cancelled": "已取消",
    "success": "执行完成",
}

_AGENT_TOOL_CHILD_CANCEL_LOCK_SEED = 73025


def lock_agent_tool_child_cancel_binding(conn: Any, invocation_id: str) -> None:
    """Serialize child reservation with cancellation for one Agent tool.

    ``run_skill_sync`` creates the child ``general_runs`` row on a different
    connection from the Agent tool job.  Without a shared transaction lock,
    Stop can mark the tool job just before the child commits while both sides
    miss the other's row.  Holding this lock until either transaction commits
    makes one side observe the other's durable state.
    """

    target = str(invocation_id or "").strip()
    if not target:
        return
    fetch_one(
        conn,
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,%s)) AS locked",
        (f"agent-runtime-v1:tool-child-cancel:{target}", _AGENT_TOOL_CHILD_CANCEL_LOCK_SEED),
    )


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
    with bounded_run_connection(get_conn) as conn:
        row = fetch_one(
            conn,
            """
            UPDATE general_runs
               SET status = %s,
                   error_text = COALESCE(%s, error_text),
                   ended_at = COALESCE(ended_at, %s)
             WHERE run_id = %s AND status = 'running'
            RETURNING run_id,status,output,output_object_json,options_json
            """,
            (status, error_text, utc_now_iso(), run_id),
        )
    changed = row is not None

    # Step 2: best-effort event append on a separate connection. The
    # terminal status is already committed and durable; a failure here
    # only loses the run_progress event row.
    if changed:
        try:
            with bounded_run_connection(get_conn) as event_conn:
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
    if changed and status in ('failed', 'cancelled'):
        from app.services.packet_result_recovery_service import schedule_terminal_packet_recovery
        schedule_terminal_packet_recovery(run_id, row=row)
    return changed


HEARTBEAT_INTERVAL_SECONDS = 15.0
DOCKER_CLI_TIMEOUT_SECONDS = 10
MAX_CANCEL_CASCADE_DEPTH = 20


def _update_heartbeat_sync(run_id: str, conn: Any | None = None) -> None:
    """Bump last_heartbeat_at for a running general_run. No-op for terminal runs."""
    if conn is None:
        with bounded_run_connection(get_conn) as managed:
            _update_heartbeat_sync(run_id, managed)
        return
    # Never wait on the run row: a holder of its lock (e.g. the record result
    # contract) is the live run itself, so a skipped beat loses nothing.
    execute(conn, "UPDATE general_runs SET last_heartbeat_at = NOW() WHERE run_id = "
            "(SELECT run_id FROM general_runs WHERE run_id = %s AND status = 'running' "
            "FOR UPDATE SKIP LOCKED)", (run_id,))


def _docker_run(args: list[str], *, timeout: int = DOCKER_CLI_TIMEOUT_SECONDS) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def force_close_labeled_sandboxes(
    run_ids: list[str],
    *,
    reason: str,
    docker_timeout_s: int = DOCKER_CLI_TIMEOUT_SECONDS,
) -> list[dict[str, Any]]:
    """Best-effort removal of Docker sandboxes labeled with yxdp2.run_id."""
    results: list[dict[str, Any]] = []
    unique_run_ids = [rid for rid in dict.fromkeys(str(r or "").strip() for r in run_ids) if rid]
    for run_id in unique_run_ids:
        try:
            ps = _docker_run(
                [
                    "ps",
                    "-aq",
                    "--filter",
                    "label=yxdp2.purpose=tool_runtime_sandbox",
                    "--filter",
                    f"label=yxdp2.run_id={run_id}",
                ],
                timeout=docker_timeout_s,
            )
        except FileNotFoundError as exc:
            results.append({"run_id": run_id, "status": "docker_unavailable", "error": str(exc)})
            continue
        except subprocess.TimeoutExpired as exc:
            results.append({"run_id": run_id, "status": "docker_unavailable", "error": f"docker ps timeout: {exc}"})
            continue
        except Exception as exc:  # noqa: BLE001
            results.append({"run_id": run_id, "status": "docker_unavailable", "error": str(exc)})
            continue
        if ps.returncode != 0:
            results.append(
                {
                    "run_id": run_id,
                    "status": "docker_unavailable",
                    "error": (ps.stderr or "").strip()[:500],
                }
            )
            continue
        container_ids = [line.strip() for line in (ps.stdout or "").splitlines() if line.strip()]
        if not container_ids:
            results.append({"run_id": run_id, "status": "no_containers", "container_count": 0})
            continue
        for container_id in container_ids:
            try:
                rm = _docker_run(["rm", "-f", container_id], timeout=docker_timeout_s)
            except subprocess.TimeoutExpired as exc:
                results.append(
                    {
                        "run_id": run_id,
                        "container_id": container_id,
                        "status": "remove_failed",
                        "reason": reason,
                        "error": f"docker rm timeout: {exc}",
                    }
                )
                continue
            except Exception as exc:  # noqa: BLE001
                results.append(
                    {
                        "run_id": run_id,
                        "container_id": container_id,
                        "status": "remove_failed",
                        "reason": reason,
                        "error": str(exc),
                    }
                )
                continue
            if rm.returncode == 0:
                results.append(
                    {
                        "run_id": run_id,
                        "container_id": container_id,
                        "status": "removed",
                        "reason": reason,
                    }
                )
            else:
                results.append(
                    {
                        "run_id": run_id,
                        "container_id": container_id,
                        "status": "remove_failed",
                        "reason": reason,
                        "error": (rm.stderr or "").strip()[:500],
                    }
                )
    return results


def append_sandbox_force_close_events(conn: Any, docker_results: list[dict[str, Any]], *, reason: str) -> None:
    """Persist best-effort Docker cleanup observations after cancel intent is committed."""
    for item in docker_results:
        rid = str(item.get("run_id") or "").strip()
        status = str(item.get("status") or "")
        if not rid or status == "no_containers":
            continue
        event_type = "sandbox_force_closed" if status == "removed" else "sandbox_force_close_failed"
        try:
            from app.services.material_blocks.transaction import bounded_lock_wait
            with bounded_lock_wait(conn):
                append_general_run_event(
                    conn,
                    rid,
                    event_type=event_type,
                    status="error" if status != "removed" else "done",
                    label="沙箱资源已释放" if status == "removed" else "沙箱资源释放失败",
                    detail=reason,
                    payload=item,
                )
        except Exception:
            logger.debug("failed to append sandbox cleanup event for run_id=%s", rid, exc_info=True)


def _collect_cancel_descendant_run_ids(conn: Any, run_id: str, *, max_depth: int = MAX_CANCEL_CASCADE_DEPTH) -> list[str]:
    rows = fetch_all(
        conn,
        """
        WITH RECURSIVE descendants(run_id, depth) AS (
            SELECT run_id, 0
              FROM general_runs
             WHERE run_id = %s
            UNION ALL
            SELECT gr.run_id, descendants.depth + 1
              FROM general_runs gr
              JOIN descendants ON gr.parent_run_id = descendants.run_id
             WHERE descendants.depth < %s
               AND gr.status IN ('queued', 'running')
        )
        SELECT run_id
          FROM descendants
        """,
        (run_id, max_depth),
    )
    return [str(row.get("run_id") or "").strip() for row in rows if str(row.get("run_id") or "").strip()]


def request_cancel_intent(conn, run_id, *, source='unknown', close_queued=False):
    """Persist provenance with the first stop intent in one row update.

    Callers retain transaction ownership. A later user/system stop cannot
    relabel an already requested cancellation, including historical unknowns.
    """
    if source not in ('user', 'time_budget', 'unknown'):
        raise ValueError('run_cancel_source_invalid')
    from app.services.general_run_persistence import execute_run_write
    execute_run_write(conn, '''UPDATE general_runs SET
        options_json=CASE WHEN cancel_requested_at IS NULL THEN
            (COALESCE(options_json,'{}')::jsonb || jsonb_build_object('_cancel_source',%s::text))::text
            ELSE options_json END,
        cancel_requested_at=COALESCE(cancel_requested_at,%s),
        status=CASE WHEN status='queued' AND %s THEN 'cancelled' ELSE status END
        WHERE run_id=%s AND status IN ('queued','running')''',
        (source, utc_now_iso(), close_queued, run_id))


def request_cancel_cascade(
    conn: Any,
    run_id: str,
    *,
    reason: str,
    force_close: bool = False,
) -> dict[str, Any]:
    """Request cooperative cancellation for a run and active descendants.

    DB cancellation is cooperative. Docker label cleanup is opt-in best-effort;
    callers should commit the cooperative cancel intent before invoking Docker
    cleanup so a stuck daemon cannot hide cancel_requested_at from workers.
    """
    root_run_id = str(run_id or "").strip()
    if not root_run_id:
        return {"run_ids": [], "docker_results": []}

    run_ids = _collect_cancel_descendant_run_ids(conn, root_run_id)
    if root_run_id not in run_ids:
        run_ids.insert(0, root_run_id)

    for rid in run_ids:
        from app.services.material_blocks.transaction import bounded_lock_wait
        with bounded_lock_wait(conn):
            request_cancel_intent(conn, rid,
                source='user' if reason in ('user_stop', 'user_cancel') else 'unknown')
        try:
            with bounded_lock_wait(conn):
                append_general_run_event(
                    conn,
                    rid,
                    event_type="cancel_requested",
                    status="running",
                    label="已请求取消",
                    detail=reason,
                    payload={"reason": reason, "source_run_id": root_run_id},
                )
        except Exception:
            logger.debug("failed to append cancel_requested event for run_id=%s", rid, exc_info=True)

    from app.services.record_per_object_fanout import cancel_items
    for rid in run_ids:
        cancel_items(conn, rid, reason=reason)
        from app.services.per_check_packet_service import finish_cancel
        finish_cancel(conn, rid, reason=reason)

    docker_results = force_close_labeled_sandboxes(run_ids, reason=reason) if force_close else []
    append_sandbox_force_close_events(conn, docker_results, reason=reason)

    return {"run_ids": run_ids, "docker_results": docker_results}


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
    *, conn_factory=None,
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
                if conn_factory is None:
                    _update_heartbeat_sync(run_id)
                else:
                    with bounded_run_connection(conn_factory) as conn:
                        _update_heartbeat_sync(run_id, conn)
                        conn.commit()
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


class GeneralRunCancelled(Exception):
    """Cooperative stop at a generic runtime boundary."""


def check_general_run_control(run_id: str | None) -> None:
    """Read durable stop intent and commit one round's heartbeat independently."""
    if not run_id:
        return
    with bounded_run_connection(get_conn) as conn:
        row = fetch_one(conn, "SELECT status, cancel_requested_at FROM general_runs WHERE run_id=%s", (run_id,))
        if row and (row.get('cancel_requested_at') or row.get('status') in ('cancelled', 'failed', 'success')):
            raise GeneralRunCancelled('user_stop')
        _update_heartbeat_sync(run_id, conn)


def with_general_run_heartbeat(fn):
    """Keep long model/tool calls live, and turn cooperative stop into a result."""
    signature = inspect.signature(fn)

    @wraps(fn)
    def wrapped(*args, **kwargs):
        run_id = signature.bind(*args, **kwargs).arguments.get('run_id')
        try:
            with run_heartbeat_sync(run_id):
                check_general_run_control(run_id)
                result = fn(*args, **kwargs)
                # A cancelled item executor has already sealed its partial denominator.
                # Keep that host result rather than discarding it at the heartbeat boundary.
                if result.get('status') == 'cancelled' and isinstance(result.get('output_object'), dict) and result['output_object'].get('execution_mode') in ('record_per_object/v1','per_check_packet/v1','per_check_packet/v2'):
                    from app.services.common_result_exit_service import verify_submission
                    if verify_submission(result, run_id=run_id):
                        return result
                check_general_run_control(run_id)
                return result
        except GeneralRunCancelled:
            if 'result' in locals() and isinstance(result.get('output_object'), dict) and result['output_object'].get('execution_mode') in ('record_per_object/v1','per_check_packet/v1','per_check_packet/v2'):
                from app.services.common_result_exit_service import verify_submission
                if verify_submission(result, run_id=run_id):
                    result['status'] = 'cancelled'
                    return result
            return {'status': 'cancelled', 'output': '', 'artifacts': [],
                    'warnings': ['general_run_cancelled'], 'trace': {'cancelled': True}}
    return wrapped
