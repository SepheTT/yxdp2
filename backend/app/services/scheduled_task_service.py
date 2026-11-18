"""Scheduled task service: CRUD, lease management, execution orchestration.

Scheduled tasks are periodic executions of general_flexible skills,
triggered by APScheduler and executed via arq worker.
"""
from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_all, fetch_one, utc_now_iso
from app.services.skill_predicates import is_skill_drift
from app.services.skill_runtime_policy import (
    invalid_pinned_install_exclusion_sql,
    published_ready_pin_version_sql,
    resolve_runtime_policy,
)

logger = logging.getLogger(__name__)

#: Host-owned key inside the existing ``input_config_json`` execution-target
#: column. "创建定时任务" hands off an exact published version, so the task has to
#: remember which one instead of resolving "whatever is published" at fire time.
#: This is a value inside a column the task already owns — no schema change.
TASK_VERSION_PIN_KEY = "skill_version_id"


def pinned_task_version_id(input_config_json: Any) -> Optional[str]:
    """The exact published version this task was created against, if any.

    Anything malformed reads as "no pin" rather than raising: a broken stored
    value must fall back to the ordinary published-version resolution, not break
    the scheduler.
    """

    raw = input_config_json
    if isinstance(raw, str):
        if not raw.strip():
            return None
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return None
    if not isinstance(raw, dict):
        return None
    return str(raw.get(TASK_VERSION_PIN_KEY) or "").strip() or None


def _merge_task_version_pin(
    input_config_json: Optional[str], skill_version_id: Optional[str]
) -> Optional[str]:
    """Write the pin into the task's existing execution-target config blob."""

    pin = str(skill_version_id or "").strip()
    raw = input_config_json
    config: dict[str, Any] = {}
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            config = dict(parsed)
    elif isinstance(raw, dict):
        config = dict(raw)
    if pin:
        config[TASK_VERSION_PIN_KEY] = pin
    else:
        config.pop(TASK_VERSION_PIN_KEY, None)
    if not config:
        return None
    return json.dumps(config, ensure_ascii=False)


# ─── CRUD ──────────────────────────────────────────────────────────


def validate_run_at(value: Optional[str]) -> str:
    """Store an unambiguous instant; the UI submits its local time with offset."""
    try:
        instant = datetime.fromisoformat((value or '').replace('Z', '+00:00'))
        if instant.tzinfo is None or instant.utcoffset() is None:
            raise ValueError()
    except (TypeError, ValueError, AttributeError):
        raise ValueError('请选择有效的执行日期和时间（须包含时区）') from None
    if instant <= datetime.now(timezone.utc):
        raise ValueError('执行时间必须晚于当前时间')
    return instant.astimezone(timezone.utc).isoformat()


def _require_unfinished_once(task: dict) -> None:
    if task.get('trigger_type') == 'run_at' and task.get('completed_at'):
        raise ValueError('一次性任务已结束；再次执行请新建任务')


def create_scheduled_task(
    conn: Any,
    user_id: str,
    *,
    task_name: str,
    skill_id: str,
    trigger_type: str = "cron",
    cron_expression: Optional[str] = None,
    interval_seconds: Optional[int] = None,
    run_at: Optional[str] = None,
    input_text: str = "",
    input_config_json: Optional[str] = None,
    skill_version_id: Optional[str] = None,
    network_enabled: bool = False,
    timeout_seconds: int = 600,
    overlap_policy: str = "skip",
    max_retries: int = 0,
    retry_delay_seconds: int = 60,
    notify_on: str = "failure",
) -> dict:
    """Create a scheduled task. Publishes Redis CRUD event for scheduler process."""
    settings = get_settings()

    # Validate limits
    count = fetch_one(
        conn,
        "SELECT COUNT(*) AS cnt FROM scheduled_tasks WHERE user_id = %s",
        (user_id,),
    )
    if count and count["cnt"] >= settings.scheduler_max_tasks_per_user:
        raise ValueError(f"每用户最多 {settings.scheduler_max_tasks_per_user} 个定时任务")

    if trigger_type == "interval":
        if not interval_seconds or interval_seconds < settings.scheduler_min_interval_seconds:
            raise ValueError(f"最小执行间隔 {settings.scheduler_min_interval_seconds} 秒")
    elif trigger_type == "cron":
        if not cron_expression:
            raise ValueError("cron 模式必须提供 cron_expression")
        # Validate cron expression
        _validate_cron(cron_expression)
    elif trigger_type == 'run_at':
        run_at = validate_run_at(run_at)
    else:
        raise ValueError(f"不支持的调度类型: {trigger_type}")

    input_config_json = _merge_task_version_pin(input_config_json, skill_version_id)
    config_error = _check_task_config(
        conn,
        {
            "skill_id": skill_id,
            "user_id": user_id,
            "input_config_json": input_config_json,
        },
    )
    if config_error:
        raise ValueError(f"skill_not_runnable: {config_error}")

    task_id = str(uuid.uuid4())
    now = utc_now_iso()

    execute(
        conn,
        """INSERT INTO scheduled_tasks(
            task_id, user_id, task_name,
            trigger_type, cron_expression, interval_seconds, run_at, next_run_at, timezone,
            skill_id, input_text, input_config_json,
            network_enabled, timeout_seconds,
            overlap_policy, max_retries, retry_delay_seconds,
            notify_on, is_active,
            total_runs, total_failures,
            config_updated_at, created_at, updated_at
        ) VALUES (
            %s, %s, %s,
            %s, %s, %s, %s, %s, 'Asia/Shanghai',
            %s, %s, %s,
            %s, %s,
            %s, %s, %s,
            %s, TRUE,
            0, 0,
            %s, %s, %s
        )""",
        (
            task_id, user_id, task_name,
            trigger_type, cron_expression, interval_seconds, run_at if trigger_type == 'run_at' else None,
            run_at if trigger_type == 'run_at' else None,
            skill_id, input_text, input_config_json,
            network_enabled, timeout_seconds,
            overlap_policy, max_retries, retry_delay_seconds,
            notify_on,
            now, now, now,
        ),
    )
    conn.commit()

    _publish_crud_event("created", task_id)
    return get_scheduled_task_raw(conn, task_id)


def update_scheduled_task(
    conn: Any,
    task_id: str,
    user_id: str,
    **fields: Any,
) -> dict:
    """Update a scheduled task. Only config fields update config_updated_at."""
    task = _require_owner(conn, task_id, user_id, for_update=True)
    _require_unfinished_once(task)
    if task.get('current_run_id') and 'run_at' in (task.get('trigger_type'), fields.get('trigger_type')):
        raise ValueError('一次性任务正在执行或等待重试，请结束后新建任务')

    config_fields = {
        "task_name", "skill_id", "trigger_type", "cron_expression",
        "interval_seconds", "run_at", "input_text", "input_config_json",
        "network_enabled", "timeout_seconds", "overlap_policy",
        "max_retries", "retry_delay_seconds", "notify_on",
    }
    allowed = config_fields | {"timeout_seconds"}
    updates = {k: v for k, v in fields.items() if k in allowed and v is not None}

    if not updates:
        return task

    # Cross-field validation: effective trigger_type must have matching schedule field
    settings = get_settings()
    effective_trigger = updates.get("trigger_type", task.get("trigger_type"))
    if effective_trigger == "cron":
        effective_cron = updates.get("cron_expression", task.get("cron_expression"))
        if not effective_cron:
            raise ValueError("cron 模式必须提供 cron_expression")
        _validate_cron(effective_cron)
    elif effective_trigger == "interval":
        effective_interval = updates.get("interval_seconds", task.get("interval_seconds"))
        if not effective_interval:
            raise ValueError("固定间隔模式必须提供 interval_seconds")
        if effective_interval < settings.scheduler_min_interval_seconds:
            raise ValueError(f"最小执行间隔 {settings.scheduler_min_interval_seconds} 秒")
    elif effective_trigger == 'run_at':
        if 'run_at' in updates or task.get('trigger_type') != 'run_at':
            updates['run_at'] = validate_run_at(updates.get('run_at', task.get('run_at')))
            updates['next_run_at'] = updates['run_at'] if task.get('is_active') else None
            updates['last_skip_at'] = None
            updates['last_skip_reason'] = None
    else:
        raise ValueError(f'不支持的调度类型: {effective_trigger}')

    if effective_trigger != task.get('trigger_type'):
        updates['next_run_at'] = updates.get('run_at') if effective_trigger == 'run_at' and task.get('is_active') else None
        if effective_trigger != 'run_at':
            updates['run_at'] = None

    if "skill_id" in updates:
        # Changing the Skill drops any version pin that belonged to the old one:
        # a pin is only meaningful for the Skill it was created against.
        updates["input_config_json"] = _merge_task_version_pin(
            updates.get("input_config_json", task.get("input_config_json")), None
        )
        config_error = _check_task_config(
            conn,
            {
                "skill_id": updates["skill_id"],
                "user_id": user_id,
                "input_config_json": updates["input_config_json"],
            },
        )
        if config_error:
            raise ValueError(f"skill_not_runnable: {config_error}")

    now = utc_now_iso()
    updates["updated_at"] = now
    if any(k in config_fields for k in updates):
        updates["config_updated_at"] = now

    set_clauses = ", ".join(f"{k} = %s" for k in updates)
    params = tuple(updates.values()) + (task_id,)
    execute(conn, f"UPDATE scheduled_tasks SET {set_clauses} WHERE task_id = %s", params)
    conn.commit()

    _publish_crud_event("updated", task_id)
    return get_scheduled_task_raw(conn, task_id)


def delete_scheduled_task(conn: Any, task_id: str, user_id: str) -> None:
    _require_owner(conn, task_id, user_id)
    execute(conn, "DELETE FROM scheduled_tasks WHERE task_id = %s", (task_id,))
    conn.commit()
    _publish_crud_event("deleted", task_id)


def pause_task(conn: Any, task_id: str, user_id: str) -> dict:
    _require_owner(conn, task_id, user_id)
    now = utc_now_iso()
    execute(
        conn,
        "UPDATE scheduled_tasks SET is_active = FALSE, next_run_at = NULL, updated_at = %s WHERE task_id = %s",
        (now, task_id),
    )
    conn.commit()
    _publish_crud_event("paused", task_id)
    return get_scheduled_task_raw(conn, task_id)


def resume_task(conn: Any, task_id: str, user_id: str) -> dict:
    task = _require_owner(conn, task_id, user_id, for_update=True)
    _require_unfinished_once(task)
    now = utc_now_iso()
    execute(
        conn,
        "UPDATE scheduled_tasks SET is_active = TRUE, updated_at = %s WHERE task_id = %s",
        (now, task_id),
    )
    conn.commit()
    _publish_crud_event("resumed", task_id)
    return get_scheduled_task_raw(conn, task_id)


def trigger_task(conn: Any, task_id: str, user_id: str) -> dict:
    """Manually trigger a scheduled task. Returns {status, run_id?}."""
    task = _require_owner(conn, task_id, user_id)
    _require_unfinished_once(task)

    run_id = str(uuid.uuid4())
    if not _try_acquire_lease(conn, task_id, run_id):
        return {"status": "skipped", "reason": "上一次执行尚未完成"}

    # Enqueue to arq scheduled worker
    try:
        _enqueue_execution(task_id, run_id)
    except Exception:
        # Enqueue failed — release lease to prevent permanent wedge
        release_lease(conn, task_id, run_id, "failed")
        raise
    return {"status": "accepted", "run_id": run_id}


# ─── Query ──────────────────────────────────────────────────────────


def get_scheduled_task_raw(conn: Any, task_id: str) -> dict:
    """Get task without ownership check (internal use)."""
    row = fetch_one(conn, "SELECT * FROM scheduled_tasks WHERE task_id = %s", (task_id,))
    if not row:
        raise ValueError("task_not_found")
    task = dict(row)
    task["skill_version_id"] = pinned_task_version_id(task.get("input_config_json"))
    return task


def get_scheduled_task_detail(conn: Any, task_id: str, user_id: str) -> dict:
    """Get task detail with recent runs and config_error_reason."""
    task = _require_owner(conn, task_id, user_id)

    # Skill name + version
    skill = fetch_one(conn, "SELECT skill_name FROM skills WHERE skill_id = %s", (task["skill_id"],))
    task["skill_name"] = skill["skill_name"] if skill else None

    # Config error detection (same logic as execution step 3)
    task["config_error_reason"] = _check_task_config(conn, task)
    task["skill_version_id"] = pinned_task_version_id(task.get("input_config_json"))

    # Recent runs (last 20)
    runs = fetch_all(
        conn,
        """SELECT srv.run_id, srv.status, srv.runtime_mode, srv.started_at, srv.duration_ms,
                  gr.output, gr.error_text, gr.error_stage, gr.options_json
           FROM skill_runs_view srv
           LEFT JOIN general_runs gr ON gr.run_id = srv.run_id
           WHERE srv.runner_scope = 'general'
             AND srv.run_purpose IN ('production_review', 'scheduled_task')
             AND srv.scheduled_task_id = %s
             AND gr.external_run_id IS NULL
           ORDER BY srv.created_at DESC LIMIT 20""",
        (task_id,),
    )
    task["recent_runs"] = [
        {
            "run_id": r["run_id"],
            "status": r["status"],
            "runtime_mode": r.get("runtime_mode"),
            "started_at": r.get("started_at"),
            "duration_ms": r.get("duration_ms"),
            "output_preview": (r.get("output") or "")[:100],
            "error": r.get("error_text"),
            "error_stage": r.get("error_stage"),
            "retry_attempt": _get_retry_attempt(r),
        }
        for r in runs
    ]

    return task


def list_scheduled_tasks(
    conn: Any,
    user_id: str,
    *,
    status: Optional[str] = None,
    skill_id: Optional[str] = None,
    keyword: Optional[str] = None,
    limit: int = 20,
    offset: int = 0,
) -> dict:
    """List user's scheduled tasks with filtering."""
    where = ["user_id = %s"]
    params: list = [user_id]

    filter_error = False
    filter_active = False
    if status == "active":
        where.append("is_active = TRUE AND current_run_id IS NULL")
        filter_active = True  # post-filter to exclude config_error
    elif status == "executing":
        where.append("current_run_id IS NOT NULL")
    elif status == "paused":
        where.append("is_active = FALSE AND completed_at IS NULL")
    elif status == 'completed':
        where.append('completed_at IS NOT NULL')
    elif status == "error":
        # config_error is computed — fetch all active tasks, filter in Python, then paginate
        where.append("is_active = TRUE AND current_run_id IS NULL")
        filter_error = True

    if skill_id:
        where.append("skill_id = %s")
        params.append(skill_id)

    if keyword:
        where.append("task_name ILIKE %s")
        params.append(f"%{keyword}%")

    where_sql = " AND ".join(where)

    total_row = fetch_one(conn, f"SELECT COUNT(*) AS cnt FROM scheduled_tasks WHERE {where_sql}", tuple(params))
    total = total_row["cnt"] if total_row else 0

    # For error filter: fetch all rows (paginate in Python after config check)
    qualified_where = where_sql.replace('user_id', 'st.user_id').replace('skill_id = %s', 'st.skill_id = %s').replace('is_active', 'st.is_active').replace('current_run_id', 'st.current_run_id').replace('task_name', 'st.task_name')
    if filter_error or filter_active:
        rows = fetch_all(
            conn,
            f"""SELECT st.*, s.skill_name
                FROM scheduled_tasks st
                LEFT JOIN skills s ON s.skill_id = st.skill_id
                WHERE {qualified_where}
                ORDER BY st.created_at DESC""",
            tuple(params),
        )
    else:
        rows = fetch_all(
            conn,
            f"""SELECT st.*, s.skill_name
                FROM scheduled_tasks st
                LEFT JOIN skills s ON s.skill_id = st.skill_id
                WHERE {qualified_where}
                ORDER BY st.created_at DESC
                LIMIT %s OFFSET %s""",
            tuple(params) + (limit, offset),
        )

    items = []
    for r in rows:
        item = dict(r)
        item["config_error_reason"] = _check_task_config(conn, item)
        # Surface the pin as a first-class field so a caller never has to parse
        # the execution-target blob to know which version this task runs.
        item["skill_version_id"] = pinned_task_version_id(item.get("input_config_json"))
        items.append(item)

    # Post-filter computed states (config_error_reason is not in SQL)
    if filter_error:
        items = [i for i in items if i.get("config_error_reason")]
        total = len(items)
        items = items[offset:offset + limit]
    elif filter_active:
        items = [i for i in items if not i.get("config_error_reason")]
        total = len(items)
        items = items[offset:offset + limit]

    # Distinct skills for filter dropdown
    distinct = fetch_all(
        conn,
        """SELECT DISTINCT st.skill_id, COALESCE(s.skill_name, '(已下线)') AS skill_name
           FROM scheduled_tasks st
           LEFT JOIN skills s ON s.skill_id = st.skill_id
           WHERE st.user_id = %s
           ORDER BY skill_name""",
        (user_id,),
    )

    return {
        "items": items,
        "total": total,
        "distinct_skills": [dict(d) for d in distinct],
    }


def list_selectable_skills(conn: Any, user_id: str) -> list[dict]:
    """List installed + runnable skills for the task creation form."""
    rows = fetch_all(
        conn,
        f"""SELECT DISTINCT ON (s.skill_id) s.skill_id, s.skill_name
           FROM skills s
           LEFT JOIN skill_installs si ON si.installed_skill_id = s.skill_id
             AND (
                  si.user_id = %s
                  OR (s.visibility_scope = 'system' AND si.user_id IN ('system', 'default'))
             )
             AND si.status = 'active'
           JOIN skill_versions sv ON sv.skill_version_id = COALESCE(
               {published_ready_pin_version_sql()},
               (SELECT skill_version_id FROM skill_versions
                WHERE skill_id = s.skill_id AND is_published = 1
                ORDER BY created_at DESC, skill_version_id DESC LIMIT 1)
           )
           WHERE s.execution_profile = 'general_flexible'
             AND s.status = 'published'
             AND NULLIF(BTRIM(s.archived_at), '') IS NULL
             AND (
                  COALESCE(s.owner_user_id, s.updated_by, '') = %s
                  OR s.visibility_scope = 'system'
                  OR si.user_id = %s
             )
             AND {invalid_pinned_install_exclusion_sql()}
             AND sv.is_published = 1
             AND (sv.bundle_status IS NULL OR sv.bundle_status = 'ready')
             AND (sv.runtime_mode != 'deep_agent' OR sv.runtime_status = 'ready')
           ORDER BY s.skill_id, (si.user_id = %s) DESC""",
        (user_id, user_id, user_id, user_id, user_id),
    )
    return [{"skill_id": r["skill_id"], "skill_name": r["skill_name"]} for r in rows]


def preview_cron(cron_expression: str) -> dict:
    """Return next 3 run times for a cron expression."""
    _validate_cron(cron_expression)
    from apscheduler.triggers.cron import CronTrigger
    from datetime import datetime, timezone

    trigger = CronTrigger.from_crontab(cron_expression, timezone="Asia/Shanghai")
    now = datetime.now(tz=timezone.utc)
    runs = []
    prev_fire = None
    for _ in range(3):
        next_time = trigger.get_next_fire_time(prev_fire, now)
        if next_time is None:
            break
        runs.append(next_time.isoformat())
        prev_fire = next_time
        now = next_time
    return {"next_runs": runs}


# ─── Lease management ──────────────────────────────────────────────


def _try_acquire_lease(conn: Any, task_id: str, new_run_id: str, *, scheduled_run_at: Optional[str] = None, scheduled: bool = False) -> bool:
    """Acquire execution lease. Check + write in same transaction."""
    row = fetch_one(
        conn,
        """SELECT task_id, overlap_policy, current_run_id, trigger_type, is_active, completed_at, run_at
           FROM scheduled_tasks WHERE task_id = %s FOR UPDATE""",
        (task_id,),
    )
    if not row:
        return False

    if scheduled_run_at is not None and (row.get('trigger_type') != 'run_at' or scheduled_run_at != row.get('run_at')):
        return False
    if row.get('trigger_type') == 'run_at':
        if scheduled and scheduled_run_at is None:
            return False  # A stale periodic callback cannot consume a new one-shot plan.
        if not row.get('is_active', True) or row.get('completed_at') or row.get('current_run_id'):
            return False

    if row["overlap_policy"] == "skip" and row.get("current_run_id"):
        # current_run_id is the authoritative lease signal.
        # If non-null, something is in progress (queued, running, or deferred retry).
        # Only release_lease() clears it — no need to check general_runs status.
        return False

    now = utc_now_iso()
    execute(
        conn,
        "UPDATE scheduled_tasks SET current_run_id = %s, lease_acquired_at = %s WHERE task_id = %s",
        (new_run_id, now, task_id),
    )
    conn.commit()
    return True


def release_lease(conn: Any, task_id: str, run_id: str, status: str) -> None:
    """Release lease and update stats."""
    failed_incr = 1 if status == "failed" else 0
    now = utc_now_iso()
    execute(
        conn,
        """UPDATE scheduled_tasks
           SET current_run_id = NULL, lease_acquired_at = NULL,
               last_run_id = %s, last_run_status = %s, last_run_at = %s,
               total_runs = total_runs + 1,
               total_failures = total_failures + %s,
               completed_at = CASE WHEN trigger_type = 'run_at' THEN %s ELSE completed_at END,
               is_active = CASE WHEN trigger_type = 'run_at' THEN FALSE ELSE is_active END,
               next_run_at = CASE WHEN trigger_type = 'run_at' THEN NULL ELSE next_run_at END,
               updated_at = %s
           WHERE task_id = %s AND (trigger_type != 'run_at' OR current_run_id = %s)""",
        (run_id, status, now, failed_incr, now, now, task_id, run_id),
    )
    conn.commit()


# ─── Config error detection ────────────────────────────────────────


def _check_task_config(conn: Any, task: dict) -> Optional[str]:
    """Check task config health. Uses installed version resolution (same as execution)."""
    user_id = task.get("user_id", "system")
    decision = resolve_runtime_policy(
        conn,
        task["skill_id"],
        user_id=user_id,
        is_admin=False,
        purpose="scheduled_task_config",
        require_general=True,
        # The health check must ask about the same version the worker will run,
        # or a task pinned to a version that stopped being publishable would
        # keep reporting healthy.
        explicit_version_id=pinned_task_version_id(task.get("input_config_json")),
        require_published_version=True,
        fetch_one_fn=fetch_one,
        fetch_all_fn=fetch_all,
    )
    if decision.get("reason") == "skill_not_found":
        return "skill_missing"
    if decision.get("reason") == "archived":
        return "skill_archived"
    if decision.get("reason") == "drift_repair_required":
        return "skill_drift_repair_required"
    if decision.get("reason") == "not_published":
        return "skill_missing"
    if decision.get("reason") in {"not_general_flexible", "install_required"}:
        return "version_unavailable"
    if decision.get("reason") == "runtime_not_ready":
        return "runtime_not_ready"
    if not decision.get("can_run"):
        return "version_unavailable"

    return None


# ─── Helpers ────────────────────────────────────────────────────────


def _require_owner(conn: Any, task_id: str, user_id: str, *, for_update: bool = False) -> dict:
    row = fetch_one(
        conn,
        "SELECT * FROM scheduled_tasks WHERE task_id = %s" + (' FOR UPDATE' if for_update else ''),
        (task_id,),
    )
    if not row:
        raise ValueError("task_not_found")
    if row["user_id"] != user_id:
        raise PermissionError("无权访问此任务")
    return dict(row)


def _validate_cron(expr: str) -> None:
    """Validate cron expression using APScheduler."""
    try:
        from apscheduler.triggers.cron import CronTrigger
        CronTrigger.from_crontab(expr, timezone="Asia/Shanghai")
    except Exception as exc:
        raise ValueError(f"无效的 cron 表达式: {exc}") from exc


def _get_retry_attempt(run: dict) -> int:
    opts = run.get("options_json")
    if opts:
        try:
            obj = json.loads(opts) if isinstance(opts, str) else opts
            return obj.get("retry_attempt", 0)
        except (json.JSONDecodeError, TypeError):
            pass
    return 0


def _publish_crud_event(event_type: str, task_id: str) -> None:
    """Publish CRUD event to Redis for scheduler process."""
    try:
        import redis
        settings = get_settings()
        r = redis.Redis.from_url(settings.redis_url)
        r.publish("scheduler_events", json.dumps({
            "type": event_type,
            "task_id": task_id,
        }))
    except Exception:
        logger.warning("Failed to publish scheduler CRUD event: %s %s", event_type, task_id)


def _enqueue_execution(task_id: str, run_id: str, attempt: int = 0) -> None:
    """Enqueue task execution to arq scheduled worker."""
    import asyncio

    async def _enqueue():
        from arq import create_pool
        from arq.connections import RedisSettings
        settings = get_settings()
        redis = await create_pool(RedisSettings.from_dsn(settings.redis_url))
        await redis.enqueue_job(
            "execute_scheduled_task",
            task_id, run_id, attempt,
            _queue_name="scheduled",
        )

    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            asyncio.ensure_future(_enqueue())
        else:
            loop.run_until_complete(_enqueue())
    except RuntimeError:
        asyncio.run(_enqueue())
