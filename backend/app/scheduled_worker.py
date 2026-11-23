"""Dedicated arq worker for scheduled task execution.

Independent from the main arq worker (review/kb_index) to avoid
affecting existing SLA. Uses separate 'scheduled' queue.

Start: arq app.scheduled_worker.ScheduledWorkerSettings
"""
from __future__ import annotations

from app.services.general_run_persistence import execute_run_write as execute, fetch_one_run_write


import asyncio
import logging
import time
from datetime import timedelta
from functools import partial

from app.core.config import get_settings
from app.core.database import dumps_json, fetch_one, get_conn, utc_now_iso
from app.services.sandbox_arq_utils import get_arq_redis_settings

logger = logging.getLogger(__name__)


async def execute_scheduled_task(
    ctx: dict,
    task_id: str,
    run_id: str = "",
    attempt: int = 0,
) -> None:
    """Execute a scheduled task. Called by arq from the 'scheduled' queue.

    Follows the state machine from scheduled-tasks-plan.md §4:
    1. Load task → 2. Acquire lease → 3. Resolve version → 4. Create run
    → 5. Inject previous result → 6. Execute → 7. Update stats → 8. Notify
    """
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, partial(
        _execute_sync, task_id, run_id, attempt,
    ))


def _execute_sync(task_id: str, run_id: str, attempt: int) -> None:
    """Synchronous execution wrapper (runs in thread pool)."""
    from app.services.scheduled_task_service import (
        _try_acquire_lease,
        config_error_message,
        get_scheduled_task_raw,
        release_lease,
        resolve_scheduled_task_version,
    )

    settings = get_settings()

    # Step 1: Load task
    with get_conn() as conn:
        try:
            task = get_scheduled_task_raw(conn, task_id)
        except ValueError:
            logger.warning("Scheduled task %s not found, skipping", task_id)
            return

        if task.get('trigger_type') == 'run_at' and (
            task.get('completed_at') or (attempt > 0 and task.get('current_run_id') != run_id)
        ):
            logger.info('One-shot task %s already ended or retry lease changed, skipping', task_id)
            return

        # Step 2: Acquire lease (only on first attempt, and only if not already held)
        # Manual triggers (/run) acquire lease before enqueue, so run_id is already set
        # and current_run_id already points to it — skip re-acquisition.
        if attempt == 0:
            if not run_id:
                import uuid
                run_id = str(uuid.uuid4())
            current_lease = task.get("current_run_id")
            if current_lease == run_id:
                pass  # Already holds lease (manual trigger path)
            elif not _try_acquire_lease(conn, task_id, run_id):
                logger.info("Task %s: lease not acquired (overlap skip), skipping", task_id)
                return

        # Check active AFTER lease acquisition (manual trigger acquires lease
        # before enqueue; task may be paused between enqueue and execution)
        if not task.get("is_active"):
            if attempt > 0:
                logger.info("Task %s is paused; ending its queued retry", task_id)
                _finish_blocked_retry(conn, task_id, run_id, "任务已暂停，后续重试已停止")
                return
            logger.info("Task %s is paused, clearing lease without recording failure", task_id)
            _clear_lease(conn, task_id, run_id)
            return

        # Step 3: Resolve and validate the version for this attempt.
        version, config_error = resolve_scheduled_task_version(conn, task)
        if config_error or version is None:
            error_code = config_error or "version_unavailable"
            message = config_error_message(error_code)
            logger.warning("Task %s config error: %s", task_id, error_code)
            if attempt > 0:
                if not _finish_blocked_retry(conn, task_id, run_id, message):
                    return
            else:
                release_lease(conn, task_id, run_id, "failed")
            _notify_if_needed(task, {"status": "failed", "error": message})
            return

    # Step 4-6: Create run + execute
    actual_run_id = run_id
    try:
        result = _run_skill(task, run_id, attempt, version)
        actual_run_id = result.get("run_id", run_id)

        # Step 7: Update stats
        with get_conn() as conn:
            _sync_lease_and_stamp(conn, task_id, run_id, actual_run_id)
            release_lease(conn, task_id, actual_run_id, "success")

        # Step 8: Notify
        _notify_if_needed(task, result)

    except Exception as exc:
        if isinstance(exc, ValueError) and str(exc).upper() == "SERVICE_UNAVAILABLE":
            logger.info(
                "Scheduled task %s skipped because skill runs are under maintenance",
                task_id,
            )
            with get_conn() as conn:
                skipped_at = utc_now_iso()
                execute(
                    conn,
                    """
                    UPDATE scheduled_tasks
                    SET current_run_id = NULL,
                        lease_acquired_at = NULL,
                        last_skip_at = %s,
                        last_skip_reason = %s,
                        completed_at = CASE WHEN trigger_type = 'run_at' THEN %s ELSE completed_at END,
                        is_active = CASE WHEN trigger_type = 'run_at' THEN FALSE ELSE is_active END,
                        next_run_at = CASE WHEN trigger_type = 'run_at' THEN NULL ELSE next_run_at END,
                        updated_at = %s
                    WHERE task_id = %s AND current_run_id = %s
                    """,
                    (skipped_at, "maintenance_window", skipped_at, skipped_at, task_id, run_id),
                )
                conn.commit()
            return
        logger.exception("Scheduled task %s execution failed (attempt %d)", task_id, attempt)
        # Recover actual_run_id from task dict (set by _run_skill on success path)
        actual_run_id = task.get("_actual_run_id", actual_run_id)
        # Stamp scheduled_task_id on the run row before updating retry/failure state
        try:
            with get_conn() as conn:
                _sync_lease_and_stamp(conn, task_id, run_id, actual_run_id)
        except Exception:
            pass

        max_retries = task.get("max_retries", 0)
        retry_delay = task.get("retry_delay_seconds", 60)

        if attempt < max_retries:
            try:
                with get_conn() as conn:
                    _update_run_retry(conn, actual_run_id, attempt + 1, str(exc))
                import asyncio as _aio
                _aio.run(_enqueue_retry(task_id, actual_run_id, attempt + 1, retry_delay))
            except Exception as enq_exc:
                logger.error("Retry enqueue failed for task %s: %s", task_id, enq_exc)
                with get_conn() as conn:
                    _update_run_failed(conn, actual_run_id, f"重试入队失败: {enq_exc}")
                    release_lease(conn, task_id, actual_run_id, "failed")
                _notify_if_needed(task, {"status": "failed", "error": f"重试入队失败: {enq_exc}"})
        else:
            with get_conn() as conn:
                _update_run_failed(conn, actual_run_id, str(exc))
                release_lease(conn, task_id, actual_run_id, "failed")
            _notify_if_needed(task, {"status": "failed", "error": str(exc)[:500]})


def _run_skill(task: dict, run_id: str, attempt: int, version: dict) -> dict:
    """Execute the skill via run_skill_sync.

    run_skill_sync creates its own general_runs record internally.
    We then stamp scheduled_task_id onto it for correlation.
    """
    from app.services.general_task_service import run_skill_sync
    from app.services.scheduled_task_service import _scheduled_text_contract

    with get_conn() as conn:
        # A declared workflow field decodes the original input, including JSON objects.
        input_text = task.get("input_text", "")
        has_workflow_text_field = (
            version.get("runtime_mode") == "workflow" and _scheduled_text_contract(version)[2] is not None
        )
        if task.get("last_run_id") and not has_workflow_text_field:
            last_run = fetch_one(
                conn,
                """SELECT output FROM general_runs
                   WHERE run_id = %s AND scheduled_task_id = %s AND user_id = %s
                     AND skill_id = %s AND skill_version_id = %s""",
                (task["last_run_id"], task["task_id"], task["user_id"], task["skill_id"],
                 version["skill_version_id"]),
            )
            if last_run and last_run.get("output"):
                input_text = (
                    f"[上次执行结果（{task.get('last_run_at', '')}）]\n"
                    f"{last_run['output'][:8000]}\n"
                    f"[/上次执行结果]\n\n"
                    f"{input_text}"
                )

        # Inject task-level network + timeout into agent_policy
        version = dict(version)
        import json as _json
        policy = {}
        if version.get("agent_policy_json"):
            try:
                policy = _json.loads(version["agent_policy_json"]) if isinstance(version["agent_policy_json"], str) else version["agent_policy_json"]
            except (ValueError, TypeError):
                policy = {}
        if task.get("network_enabled"):
            policy["network_enabled"] = True
        if task.get("timeout_seconds"):
            policy["timeout_override"] = task["timeout_seconds"]
        version["agent_policy_json"] = _json.dumps(policy)

        result = run_skill_sync(
            conn,
            skill_id=task["skill_id"],
            version=version,
            input_text=input_text,
            user_id=task["user_id"],
            run_id_override=run_id,
            scheduled_task_id=task["task_id"],
            lifecycle_enforcement="active_published",
            run_purpose="scheduled_task",
            options_override={"retry_attempt": attempt} if attempt > 0 else None,
        )

    result["status"] = "success"
    result["run_id"] = result.get("run_id", run_id)
    task["_actual_run_id"] = result["run_id"]
    return result


def _sync_lease_and_stamp(conn, task_id: str, queue_run_id: str, actual_run_id: str) -> None:
    """Update lease to actual run_id and stamp scheduled_task_id on the run record."""
    if actual_run_id and actual_run_id != queue_run_id:
        execute(conn, "UPDATE scheduled_tasks SET current_run_id = %s WHERE task_id = %s AND current_run_id = %s",
                (actual_run_id, task_id, queue_run_id))
    if actual_run_id:
        execute(conn, "UPDATE general_runs SET scheduled_task_id = %s WHERE run_id = %s AND scheduled_task_id IS NULL",
                (task_id, actual_run_id))
    conn.commit()


def _update_run_retry(conn, run_id: str, attempt: int, error: str) -> None:
    """Mark a run as queued-for-retry while preserving the same run_id."""
    opts_row = fetch_one(conn, "SELECT options_json FROM general_runs WHERE run_id = %s", (run_id,))
    opts = {}
    if opts_row and opts_row.get("options_json"):
        try:
            import json
            opts = json.loads(opts_row["options_json"])
        except Exception:
            pass
    opts["retry_attempt"] = attempt
    opts["last_error"] = error[:200]
    execute(
        conn,
        """UPDATE general_runs
           SET status = 'queued',
               options_json = %s,
               error_text = NULL,
               started_at = NULL,
               ended_at = NULL,
               duration_ms = NULL,
               error_stage = NULL
           WHERE run_id = %s""",
        (dumps_json(opts), run_id),
    )
    conn.commit()


def _clear_lease(conn, task_id: str, run_id: str) -> None:
    execute(
        conn,
        """UPDATE scheduled_tasks
           SET current_run_id = NULL, lease_acquired_at = NULL, updated_at = %s
           WHERE task_id = %s AND current_run_id = %s""",
        (utc_now_iso(), task_id, run_id),
    )
    conn.commit()


def _finish_blocked_retry(conn, task_id: str, run_id: str, reason: str) -> bool:
    """Release the retry lease and indicate whether to send a failure notification."""
    from app.services.scheduled_task_service import release_lease

    updated = _update_run_failed(conn, run_id, reason, commit=False, queued_only=True)
    if not updated:
        existing = fetch_one(conn, "SELECT ended_at FROM general_runs WHERE run_id = %s", (run_id,))
        if existing is not None:
            if existing["ended_at"] is not None:
                _clear_lease(conn, task_id, run_id)
            return False

    release_lease(conn, task_id, run_id, "failed")
    return True


def _update_run_failed(
    conn, run_id: str, error: str, *, commit: bool = True, queued_only: bool = False,
) -> bool:
    now = utc_now_iso()
    updated = fetch_one_run_write(
        conn,
        """UPDATE general_runs
           SET status = 'failed',
               error_text = %s,
               ended_at = %s,
               error_stage = COALESCE(error_stage, 'execution')
           WHERE run_id = %s AND (NOT %s OR status = 'queued')
           RETURNING run_id""",
        (error[:500], now, run_id, queued_only),
    )
    if commit:
        conn.commit()
    return updated is not None


async def _enqueue_retry(task_id: str, run_id: str, attempt: int, delay_seconds: int) -> None:
    from arq import create_pool
    from arq.connections import RedisSettings
    settings = get_settings()
    redis = await create_pool(RedisSettings.from_dsn(settings.redis_url))
    await redis.enqueue_job(
        "execute_scheduled_task",
        task_id, run_id, attempt,
        _queue_name="scheduled",
        _defer_by=timedelta(seconds=delay_seconds),
    )


def _notify_if_needed(task: dict, result: dict) -> None:
    """Send notification based on task.notify_on setting."""
    notify_on = task.get("notify_on", "failure")
    status = result.get("status", "unknown")

    if notify_on == "never":
        return
    if notify_on == "failure" and status != "failed":
        return

    try:
        from app.services.notify_service import notify_via_chat
        notify_via_chat(
            user_id=task["user_id"],
            task_name=task["task_name"],
            result=result,
        )
    except Exception:
        logger.warning("Failed to send notification for task %s", task.get("task_id"))


# ─── Worker Settings ──────────────────────────────────────────────


class ScheduledWorkerSettings:
    """arq worker settings for scheduled task execution."""

    functions = [execute_scheduled_task]
    queue_name = "scheduled"
    # Reuse the shared REDIS_URL parser so prod URLs with password / db index
    # match the behavior of other ARQ workers.
    redis_settings = get_arq_redis_settings()
    max_jobs = 2
    job_timeout = 1800  # 30 minutes
    retry_jobs = False  # Business-level retry via re-enqueue
    health_check_interval = 30
