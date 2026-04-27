from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from app.core.database import dumps_json, execute, fetch_all, fetch_one, utc_now_iso
from app.services.notify_service import notify_via_chat

logger = logging.getLogger(__name__)

AlertNotifier = Callable[[str, str, dict], None]
_ALERT_TASK_NAME = "NL Authoring Alert"
_ALERT_RENOTIFY_TASK_NAME = "NL Authoring Alert Reminder"
_NON_ACCEPT_ACTIONS = {"rollback_to_prev", "downgrade_to_draft"}


def _parse_ts(value: Optional[str]) -> Optional[datetime]:
    raw = str(value or "").strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    return datetime.fromisoformat(raw)


def _emit_event(
    conn,
    *,
    event_type: str,
    skill_version_id: Optional[str],
    payload: dict,
    success: bool = True,
    failure_kind: Optional[str] = None,
) -> None:
    execute(
        conn,
        """
        INSERT INTO nl_authoring_events(
          event_id, event_type, skill_version_id, payload_json, success, failure_kind, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            str(uuid.uuid4()),
            event_type,
            skill_version_id,
            dumps_json(payload),
            success,
            failure_kind,
            utc_now_iso(),
        ),
    )


def _resolve_alert_context(conn, *, skill_version_id: str) -> dict:
    row = fetch_one(
        conn,
        """
        SELECT
          sv.skill_version_id,
          sv.skill_id,
          sv.version_label,
          s.skill_name,
          s.owner_user_id,
          s.updated_by
        FROM skill_versions sv
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE sv.skill_version_id = %s
        """,
        (skill_version_id,),
    )
    if not row:
        raise ValueError("version_not_found")
    return row


def _recipient_user_ids(conn, *, owner_user_id: Optional[str]) -> list[str]:
    rows = fetch_all(
        conn,
        """
        SELECT user_id
        FROM users
        WHERE is_active IS TRUE
          AND (role = 'admin' OR COALESCE(is_department_head, FALSE) IS TRUE)
        ORDER BY user_id
        """,
    )
    recipients: list[str] = []
    owner = str(owner_user_id or "").strip()
    if owner:
        recipients.append(owner)
    for row in rows:
        user_id = str(row.get("user_id") or "").strip()
        if user_id and user_id not in recipients:
            recipients.append(user_id)
    return recipients


def _notify_many(
    conn,
    *,
    task_name: str,
    payload: dict,
    owner_user_id: Optional[str],
    notifier: AlertNotifier = notify_via_chat,
) -> list[str]:
    recipients = _recipient_user_ids(conn, owner_user_id=owner_user_id)
    for user_id in recipients:
        try:
            notifier(user_id, task_name, payload)
        except Exception:  # noqa: BLE001
            logger.exception("failed to send '%s' to user %s", task_name, user_id)
    return recipients


def check_and_alert(
    conn,
    *,
    metric_name: str,
    value: float,
    threshold: float,
    version_id: str,
    notifier: AlertNotifier = notify_via_chat,
) -> dict:
    if float(value) < float(threshold):
        raise ValueError("alert_threshold_not_breached")

    context = _resolve_alert_context(conn, skill_version_id=version_id)
    existing = fetch_one(
        conn,
        """
        SELECT alert_id, created_at
        FROM nl_authoring_alerts
        WHERE skill_version_id = %s
          AND metric_name = %s
          AND resolved_at IS NULL
        """,
        (version_id, metric_name),
    )
    if existing:
        return {
            "alert_id": existing["alert_id"],
            "skill_id": context["skill_id"],
            "skill_version_id": version_id,
            "metric_name": metric_name,
            "threshold": float(threshold),
            "observed_value": float(value),
            "created_at": existing["created_at"],
            "recipient_user_ids": [],
            "created": False,
        }
    alert_id = str(uuid.uuid4())
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO nl_authoring_alerts(
          alert_id, skill_version_id, metric_name, threshold, observed_value, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s)
        """,
        (alert_id, version_id, metric_name, float(threshold), float(value), now),
    )
    recipients = _notify_many(
        conn,
        task_name=_ALERT_TASK_NAME,
        payload={
            "status": "success",
            "output": (
                f"技能 {context['skill_name']}（version={context['version_label']}）触发告警："
                f"{metric_name}={value}，阈值={threshold}。"
            ),
        },
        owner_user_id=context.get("owner_user_id") or context.get("updated_by"),
        notifier=notifier,
    )
    _emit_event(
        conn,
        event_type="alert_created",
        skill_version_id=version_id,
        payload={
            "alert_id": alert_id,
            "metric_name": metric_name,
            "threshold": float(threshold),
            "observed_value": float(value),
            "recipient_count": len(recipients),
        },
    )
    return {
        "alert_id": alert_id,
        "skill_id": context["skill_id"],
        "skill_version_id": version_id,
        "metric_name": metric_name,
        "threshold": float(threshold),
        "observed_value": float(value),
        "created_at": now,
        "recipient_user_ids": recipients,
        "created": True,
    }


def list_overdue_unresolved_alerts(
    conn,
    *,
    now_iso: Optional[str] = None,
    renotify_after_hours: int = 48,
) -> list[dict]:
    now_dt = _parse_ts(now_iso) or datetime.now(timezone.utc)
    rows = fetch_all(
        conn,
        """
        SELECT
          a.alert_id,
          a.skill_version_id,
          a.metric_name,
          a.threshold,
          a.observed_value,
          a.created_at,
          sv.skill_id,
          sv.version_label,
          s.skill_name,
          s.owner_user_id,
          s.updated_by
        FROM nl_authoring_alerts a
        JOIN skill_versions sv ON sv.skill_version_id = a.skill_version_id
        JOIN skills s ON s.skill_id = sv.skill_id
        WHERE a.resolved_at IS NULL
        ORDER BY a.created_at ASC, a.alert_id ASC
        """,
    )
    overdue: list[dict] = []
    cutoff = timedelta(hours=renotify_after_hours)
    for row in rows:
        created_at = _parse_ts(row.get("created_at"))
        if created_at is None:
            continue
        if now_dt - created_at >= cutoff:
            overdue.append(row)
    return overdue


def renotify_overdue_alerts(
    conn,
    *,
    now_iso: Optional[str] = None,
    renotify_after_hours: int = 48,
    notifier: AlertNotifier = notify_via_chat,
) -> list[dict]:
    overdue = list_overdue_unresolved_alerts(
        conn,
        now_iso=now_iso,
        renotify_after_hours=renotify_after_hours,
    )
    now_dt = _parse_ts(now_iso) or datetime.now(timezone.utc)
    renotify_cutoff = timedelta(hours=renotify_after_hours)
    filtered: list[dict] = []
    for row in overdue:
        last_notice = fetch_one(
            conn,
            """
            SELECT created_at
            FROM nl_authoring_events
            WHERE event_type = 'alert_renotified'
              AND skill_version_id = %s
              AND (payload_json::jsonb ->> 'alert_id') = %s
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (row["skill_version_id"], row["alert_id"]),
        )
        last_notice_at = _parse_ts(None if not last_notice else last_notice.get("created_at"))
        if last_notice_at is not None and now_dt - last_notice_at < renotify_cutoff:
            continue
        recipients = _notify_many(
            conn,
            task_name=_ALERT_RENOTIFY_TASK_NAME,
            payload={
                "status": "success",
                "output": (
                    f"技能 {row['skill_name']}（version={row['version_label']}）的告警 {row['alert_id']} "
                    f"已超过 {renotify_after_hours} 小时未处置，请人工处理。"
                ),
            },
            owner_user_id=row.get("owner_user_id") or row.get("updated_by"),
            notifier=notifier,
        )
        _emit_event(
            conn,
            event_type="alert_renotified",
            skill_version_id=row.get("skill_version_id"),
            payload={"alert_id": row["alert_id"], "recipient_count": len(recipients)},
        )
        filtered.append(row)
    return filtered


def is_non_accept_action(action: str) -> bool:
    return str(action or "").strip() in _NON_ACCEPT_ACTIONS


__all__ = [
    "check_and_alert",
    "is_non_accept_action",
    "list_overdue_unresolved_alerts",
    "renotify_overdue_alerts",
]
