"""Standalone scheduler process — triggers scheduled tasks via APScheduler.

Single active instance, guarded by systemd/supervisor.
Communicates with FastAPI via Redis pub/sub (CRUD events).
Actual execution happens in the dedicated arq scheduled worker.

Start: python -m app.scheduler_main
"""
from __future__ import annotations

import json
import logging
import signal
import sys
import threading
import uuid
from datetime import datetime, timezone
from typing import Optional

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(name)-30s %(message)s",
)
logger = logging.getLogger("scheduler_main")


def main() -> None:
    from apscheduler.schedulers.blocking import BlockingScheduler
    from app.core.config import get_settings
    from app.core.database import get_conn, init_pool, close_pool
    from app.core.database_pg import init_pg_tables

    settings = get_settings()
    if not settings.feature_scheduler:
        logger.warning("FEATURE_SCHEDULER is disabled. Exiting.")
        sys.exit(0)

    # Initialize DB pool
    init_pool()
    init_pg_tables()

    # Cleanup zombie runs on startup
    _cleanup_zombie_runs()

    # Create scheduler (memory-only job store)
    scheduler = BlockingScheduler(
        job_defaults={"coalesce": True, "misfire_grace_time": 1},
    )

    # Register job listener for next_run_at writeback
    _setup_job_listener(scheduler)

    # Rebuild jobs from DB
    _rebuild_jobs(scheduler)

    # Periodic reconciliation (every 5 minutes)
    scheduler.add_job(
        func=_reconcile,
        args=(scheduler,),
        trigger="interval",
        minutes=5,
        id="__reconciler__",
        replace_existing=True,
    )

    # Listen for CRUD events from FastAPI (in background thread)
    crud_thread = threading.Thread(
        target=_listen_crud_events,
        args=(scheduler,),
        daemon=True,
    )
    crud_thread.start()

    # Graceful shutdown
    def _signal_handler(signum, frame):
        logger.info("Received signal %s, shutting down scheduler...", signum)
        scheduler.shutdown(wait=False)
        close_pool()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _signal_handler)
    signal.signal(signal.SIGINT, _signal_handler)

    logger.info("Scheduler started. Listening for CRUD events and running jobs.")
    try:
        scheduler.start()  # Blocks
    finally:
        close_pool()


# ─── Job management ────────────────────────────────────────────────

# Memory map: task_id → config_updated_at (for drift detection)
_config_versions: dict[str, str] = {}


def _rebuild_jobs(scheduler) -> None:
    """Load all active tasks from DB and register as APScheduler jobs."""
    from app.core.database import fetch_all, get_conn

    with get_conn() as conn:
        tasks = fetch_all(conn, "SELECT * FROM scheduled_tasks WHERE is_active = TRUE")

    count = 0
    for task in tasks:
        try:
            _register_job(scheduler, dict(task))
            count += 1
        except Exception:
            logger.exception("Failed to register job for task %s", task.get("task_id"))

    logger.info("Rebuilt %d jobs from DB", count)


def _register_job(scheduler, task: dict) -> None:
    """Register a single task as an APScheduler job."""
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger
    from apscheduler.triggers.date import DateTrigger

    job_id = f"scheduled_{task['task_id']}"
    task_id = task["task_id"]
    kwargs = {"task_id": task_id}

    if task['trigger_type'] == 'run_at' and task.get('run_at'):
        if task.get('current_run_id') or task.get('completed_at'):
            return  # The DB lease/terminal state survives DateTrigger removal and restart.
        instant = datetime.fromisoformat(task['run_at'])
        if (datetime.now(timezone.utc) - instant).total_seconds() > 1:
            _mark_once_missed(task_id, task['run_at'])
            return
        trigger = DateTrigger(run_date=instant)
        kwargs['scheduled_run_at'] = task['run_at']
    elif task["trigger_type"] == "cron" and task.get("cron_expression"):
        trigger = CronTrigger.from_crontab(
            task["cron_expression"],
            timezone=task.get("timezone", "Asia/Shanghai"),
        )
    elif task["trigger_type"] == "interval" and task.get("interval_seconds"):
        trigger = IntervalTrigger(seconds=task["interval_seconds"])
    else:
        logger.warning("Task %s has invalid trigger config, skipping", task_id)
        return

    scheduler.add_job(
        func=_on_trigger,
        trigger=trigger,
        id=job_id,
        replace_existing=True,
        kwargs=kwargs,
    )

    _config_versions[task_id] = task.get("config_updated_at", "")

    # Write next_run_at back to DB
    job = scheduler.get_job(job_id)
    if job and getattr(job, 'next_run_time', None):
        _update_next_run_at(task_id, job.next_run_time.isoformat())


def _on_trigger(task_id: str, scheduled_run_at: Optional[str] = None) -> None:
    """Called by APScheduler when a job fires. Acquires lease then enqueues to arq."""
    logger.info("Triggering scheduled task %s", task_id)
    try:
        from app.core.database import get_conn
        from app.services.scheduled_task_service import (
            _try_acquire_lease,
            release_lease,
            _enqueue_execution,
        )
        run_id = str(uuid.uuid4())
        with get_conn() as conn:
            if not _try_acquire_lease(conn, task_id, run_id, scheduled_run_at=scheduled_run_at, scheduled=True):
                logger.info("Task %s: lease not acquired (overlap skip)", task_id)
                return
        try:
            _enqueue_execution(task_id, run_id)
        except Exception:
            # Enqueue failed — release lease
            with get_conn() as conn:
                release_lease(conn, task_id, run_id, "failed")
            raise
    except Exception:
        logger.exception("Failed to trigger scheduled task %s", task_id)


# ─── Reconciliation ────────────────────────────────────────────────


def _reconcile(scheduler) -> None:
    """Periodic reconciliation: DB is truth, memory is projection."""
    from app.core.database import fetch_all, get_conn

    try:
        with get_conn() as conn:
            db_tasks = {
                t["task_id"]: dict(t)
                for t in fetch_all(conn, "SELECT * FROM scheduled_tasks WHERE is_active = TRUE")
            }
    except Exception:
        logger.exception("Reconcile: failed to fetch tasks from DB")
        return

    memory_jobs = {
        j.id.removeprefix("scheduled_"): j
        for j in scheduler.get_jobs()
        if j.id.startswith("scheduled_")
    }
    db_ids = set(db_tasks.keys())
    memory_ids = set(memory_jobs.keys())

    added = 0
    removed = 0
    updated = 0

    # DB has but memory doesn't → register
    for tid in db_ids - memory_ids:
        try:
            _register_job(scheduler, db_tasks[tid])
            added += 1
        except Exception:
            logger.exception("Reconcile: failed to add job %s", tid)

    # Memory has but DB doesn't → remove
    for tid in memory_ids - db_ids:
        try:
            scheduler.remove_job(f"scheduled_{tid}")
            _config_versions.pop(tid, None)
            removed += 1
        except Exception:
            logger.exception("Reconcile: failed to remove job %s", tid)

    # Both exist → check for config drift (compare config_updated_at)
    for tid in db_ids & memory_ids:
        db_config_ver = db_tasks[tid].get("config_updated_at", "")
        registered_ver = _config_versions.get(tid, "")
        if db_config_ver and db_config_ver != registered_ver:
            try:
                scheduler.remove_job(f"scheduled_{tid}")
                _register_job(scheduler, db_tasks[tid])
                updated += 1
            except Exception:
                logger.exception("Reconcile: failed to update job %s", tid)

    if added or removed or updated:
        logger.info("Reconcile: added=%d removed=%d updated=%d", added, removed, updated)


# ─── CRUD event listener ──────────────────────────────────────────


def _listen_crud_events(scheduler) -> None:
    """Listen for Redis pub/sub CRUD events from FastAPI."""
    import redis
    from app.core.config import get_settings
    from app.core.database import fetch_one, get_conn

    settings = get_settings()
    try:
        r = redis.Redis.from_url(settings.redis_url)
        pubsub = r.pubsub()
        pubsub.subscribe("scheduler_events")
        logger.info("CRUD event listener started")
    except Exception:
        logger.exception("Failed to connect to Redis for CRUD events")
        return

    for msg in pubsub.listen():
        if msg["type"] != "message":
            continue
        try:
            event = json.loads(msg["data"])
            etype = event.get("type")
            tid = event.get("task_id")
            if not etype or not tid:
                continue

            logger.info("CRUD event: %s %s", etype, tid)
            job_id = f"scheduled_{tid}"

            if etype in ("deleted", "paused"):
                try:
                    scheduler.remove_job(job_id)
                    _config_versions.pop(tid, None)
                except Exception:
                    pass  # Job may not exist
            elif etype in ("created", "updated", "resumed"):
                with get_conn() as conn:
                    task = fetch_one(conn, "SELECT * FROM scheduled_tasks WHERE task_id = %s", (tid,))
                if task and task.get("is_active"):
                    try:
                        scheduler.remove_job(job_id)
                    except Exception:
                        pass
                    _register_job(scheduler, dict(task))
        except Exception:
            logger.exception("Error processing CRUD event")


# ─── APScheduler listener for next_run_at ──────────────────────────


def _setup_job_listener(scheduler) -> None:
    """Register APScheduler event listener to update next_run_at after execution."""
    from apscheduler.events import EVENT_JOB_EXECUTED, EVENT_JOB_ERROR, EVENT_JOB_MISSED

    def _on_job_done(event):
        if not event.job_id.startswith('scheduled_'):
            return
        task_id = event.job_id.removeprefix('scheduled_')
        if event.code == EVENT_JOB_MISSED:
            # Date jobs have already been removed when this listener is called.
            _mark_once_missed(task_id, event.scheduled_run_time.astimezone(timezone.utc).isoformat())
        job = scheduler.get_job(event.job_id)
        if job:
            next_time = getattr(job, 'next_run_time', None)
            _update_next_run_at(task_id, next_time.isoformat() if next_time else None)

    scheduler.add_listener(_on_job_done, EVENT_JOB_EXECUTED | EVENT_JOB_ERROR | EVENT_JOB_MISSED)


def _mark_once_missed(task_id: str, run_at: str) -> None:
    """Keep the existing no-catch-up policy; never mark a newer plan missed."""
    from app.core.database import execute, get_conn, utc_now_iso
    with get_conn() as conn:
        now = utc_now_iso()
        execute(conn, """UPDATE scheduled_tasks
            SET is_active = FALSE, completed_at = %s, next_run_at = NULL,
                last_skip_at = %s, last_skip_reason = 'missed_schedule', updated_at = %s
            WHERE task_id = %s AND trigger_type = 'run_at' AND run_at = %s
              AND is_active = TRUE AND completed_at IS NULL AND current_run_id IS NULL""",
            (now, now, now, task_id, run_at))
        conn.commit()


def _update_next_run_at(task_id: str, next_run_at: Optional[str]) -> None:
    """Write next_run_at back to DB."""
    try:
        from app.core.database import execute, get_conn, utc_now_iso
        with get_conn() as conn:
            execute(
                conn,
                "UPDATE scheduled_tasks SET next_run_at = %s, updated_at = %s WHERE task_id = %s",
                (next_run_at, utc_now_iso(), task_id),
            )
            conn.commit()
    except Exception:
        logger.debug("Failed to update next_run_at for %s", task_id)


# ─── Zombie cleanup ────────────────────────────────────────────────


def _cleanup_zombie_runs() -> None:
    """Clean up zombie queued/running runs from crashed executions."""
    from app.services.general_task_service import janitor_cleanup_stale_general_runs

    try:
        janitor_cleanup_stale_general_runs()
    except Exception:
        logger.exception("Zombie cleanup failed")


if __name__ == "__main__":
    main()
