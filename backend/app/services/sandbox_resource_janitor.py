"""Docker sandbox resource janitor for tool-runtime containers."""
from __future__ import annotations

import json
import logging
import subprocess
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.database import fetch_one, get_conn
from app.services.general_run_event_service import append_general_run_event
from app.services.general_run_lifecycle_service import DOCKER_CLI_TIMEOUT_SECONDS

logger = logging.getLogger(__name__)

PURPOSE_LABEL = "yxdp2.purpose"
PURPOSE_VALUE = "tool_runtime_sandbox"
RUN_ID_LABEL = "yxdp2.run_id"


def _docker(args: list[str], *, timeout: int = DOCKER_CLI_TIMEOUT_SECONDS) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)


def _parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        raw = str(value or "").strip()
        if not raw:
            return None
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        if "." in raw:
            head, tail = raw.split(".", 1)
            zone = ""
            for marker in ("+", "-"):
                idx = tail.find(marker)
                if idx > 0:
                    zone = tail[idx:]
                    tail = tail[:idx]
                    break
            raw = f"{head}.{tail[:6]}{zone}"
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _container_age(now: datetime, created: Any) -> timedelta | None:
    created_at = _parse_datetime(created)
    if created_at is None:
        return None
    return now - created_at


def _remove_container(container_id: str, *, reason: str, timeout_s: int) -> tuple[bool, str]:
    try:
        result = _docker(["rm", "-f", container_id], timeout=timeout_s)
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    if result.returncode != 0:
        return False, (result.stderr or "").strip()
    return True, ""


def _event_for_cleanup(conn: Any, run_id: str, *, removed: bool, reason: str, container_id: str, error: str = "") -> None:
    try:
        append_general_run_event(
            conn,
            run_id,
            event_type="sandbox_janitor_removed" if removed else "sandbox_janitor_remove_failed",
            status="done" if removed else "error",
            label="沙箱资源已清理" if removed else "沙箱资源清理失败",
            detail=reason if removed else (error or reason),
            payload={
                "container_id": container_id,
                "reason": reason,
                "error": error,
            },
        )
    except Exception:
        logger.debug("sandbox janitor failed to append event for run_id=%s", run_id, exc_info=True)


def janitor_cleanup_sandbox_resources(
    conn: Any | None = None,
    *,
    exited_grace_minutes: int = 10,
    terminal_grace_seconds: int = 60,
    heartbeat_stale_minutes: int = 5,
    orphan_hours: int = 2,
    purpose_only_hours: int = 2,
    docker_timeout_s: int = DOCKER_CLI_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Clean labeled tool-runtime Docker sandbox containers.

    Returns a structured summary. Docker CLI/socket failures are reported as
    docker_available=False instead of being treated as a zero-orphan scan.
    """
    if conn is None:
        with get_conn() as managed_conn:
            result = janitor_cleanup_sandbox_resources(
                managed_conn,
                exited_grace_minutes=exited_grace_minutes,
                terminal_grace_seconds=terminal_grace_seconds,
                heartbeat_stale_minutes=heartbeat_stale_minutes,
                orphan_hours=orphan_hours,
                purpose_only_hours=purpose_only_hours,
                docker_timeout_s=docker_timeout_s,
            )
            managed_conn.commit()
            return result

    try:
        ps = _docker(["ps", "-aq", "--filter", f"label={PURPOSE_LABEL}={PURPOSE_VALUE}"], timeout=docker_timeout_s)
    except FileNotFoundError as exc:
        logger.warning("sandbox janitor docker CLI unavailable: %s", exc)
        return {"docker_available": False, "error": str(exc), "scanned": 0, "removed": 0, "failed": 0}
    except subprocess.TimeoutExpired as exc:
        logger.warning("sandbox janitor docker ps timed out: %s", exc)
        return {"docker_available": False, "error": f"docker ps timeout: {exc}", "scanned": 0, "removed": 0, "failed": 0}
    except Exception as exc:  # noqa: BLE001
        logger.warning("sandbox janitor docker ps failed: %s", exc)
        return {"docker_available": False, "error": str(exc), "scanned": 0, "removed": 0, "failed": 0}
    if ps.returncode != 0:
        error = (ps.stderr or "").strip()
        logger.warning("sandbox janitor docker ps failed: %s", error)
        return {"docker_available": False, "error": error, "scanned": 0, "removed": 0, "failed": 0}

    container_ids = [line.strip() for line in (ps.stdout or "").splitlines() if line.strip()]
    now = datetime.now(timezone.utc)
    summary: dict[str, Any] = {
        "docker_available": True,
        "scanned": len(container_ids),
        "removed": 0,
        "failed": 0,
        "reported": 0,
        "items": [],
    }
    for container_id in container_ids:
        try:
            inspect_result = _docker(["inspect", container_id], timeout=docker_timeout_s)
        except Exception as exc:  # noqa: BLE001
            summary["failed"] += 1
            summary["items"].append({"container_id": container_id, "action": "inspect_failed", "error": str(exc)})
            continue
        if inspect_result.returncode != 0:
            summary["failed"] += 1
            summary["items"].append(
                {"container_id": container_id, "action": "inspect_failed", "error": (inspect_result.stderr or "").strip()}
            )
            continue
        try:
            info = json.loads(inspect_result.stdout or "[]")[0]
        except Exception as exc:  # noqa: BLE001
            summary["failed"] += 1
            summary["items"].append({"container_id": container_id, "action": "inspect_parse_failed", "error": str(exc)})
            continue

        labels = ((info.get("Config") or {}).get("Labels") or {})
        run_id = str(labels.get(RUN_ID_LABEL) or "").strip()
        state = (info.get("State") or {})
        status = str(state.get("Status") or "").lower()
        age = _container_age(now, info.get("Created"))
        reason = ""
        remove = False

        if status != "running":
            remove = age is not None and age >= timedelta(minutes=exited_grace_minutes)
            reason = "exited_grace"
        elif not run_id:
            remove = age is not None and age >= timedelta(hours=purpose_only_hours)
            reason = "purpose_only_orphan"
        else:
            row = fetch_one(
                conn,
                "SELECT status, ended_at, last_heartbeat_at FROM general_runs WHERE run_id = %s",
                (run_id,),
            )
            if not row:
                remove = age is not None and age >= timedelta(hours=orphan_hours)
                reason = "missing_run"
            else:
                run_status = str(row.get("status") or "").strip().lower()
                if run_status in {"success", "failed", "cancelled"}:
                    ended_at = _parse_datetime(row.get("ended_at"))
                    remove = ended_at is not None and (now - ended_at) >= timedelta(seconds=terminal_grace_seconds)
                    reason = "terminal_run"
                elif run_status == "running":
                    heartbeat_at = _parse_datetime(row.get("last_heartbeat_at"))
                    if heartbeat_at is not None and (now - heartbeat_at) >= timedelta(minutes=heartbeat_stale_minutes):
                        remove = True
                        reason = "stale_heartbeat"
                    elif age is not None and age >= timedelta(hours=orphan_hours):
                        reason = "running_over_budget_report_only"

        if not remove:
            if reason == "running_over_budget_report_only":
                summary["reported"] += 1
                summary["items"].append({"container_id": container_id, "run_id": run_id, "action": "reported", "reason": reason})
            continue

        ok, error = _remove_container(container_id, reason=reason, timeout_s=docker_timeout_s)
        if ok:
            summary["removed"] += 1
            logger.warning("sandbox janitor removed container=%s run_id=%s reason=%s", container_id, run_id, reason)
        else:
            summary["failed"] += 1
            logger.warning("sandbox janitor failed to remove container=%s run_id=%s reason=%s error=%s", container_id, run_id, reason, error)
        if run_id:
            _event_for_cleanup(conn, run_id, removed=ok, reason=reason, container_id=container_id, error=error)
        summary["items"].append(
            {
                "container_id": container_id,
                "run_id": run_id,
                "action": "removed" if ok else "remove_failed",
                "reason": reason,
                "error": error,
            }
        )
    return summary
