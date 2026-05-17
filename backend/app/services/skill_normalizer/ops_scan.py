from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.core.config import get_settings
from app.core.database import fetch_all, fetch_one, get_conn
from app.services.notify_service import notify_via_chat

from .alerting import AlertNotifier, check_and_alert, renotify_overdue_alerts

logger = logging.getLogger(__name__)

_OPS_SCAN_LOCK_ID = 2026041902
_EVIDENCE_RATIO_THRESHOLD = 0.3
_MAPPING_GAP_THRESHOLD = 3.0
_SUSTAINED_DAYS = 14


def _parse_ts(value: Optional[str]) -> Optional[datetime]:
    raw = str(value or "").strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    return datetime.fromisoformat(raw)


def _now(now_iso: Optional[str]) -> datetime:
    return _parse_ts(now_iso) or datetime.now(timezone.utc)


def _scan_evidence_link_monitor(
    conn,
    *,
    now_iso: Optional[str],
    notifier: AlertNotifier,
) -> list[dict]:
    now_dt = _now(now_iso)
    window_start = (now_dt - timedelta(days=_SUSTAINED_DAYS - 1)).isoformat()
    recent_days = fetch_all(
        conn,
        """
        SELECT day, empty_evidence_ratio
        FROM v_nl_authoring_evidence_link_monitor
        WHERE day >= date_trunc('day', %s::timestamptz)
        ORDER BY day DESC
        """,
        (window_start,),
    )
    breached_days = [
        row for row in recent_days
        if row.get("empty_evidence_ratio") is not None
        and float(row["empty_evidence_ratio"]) > _EVIDENCE_RATIO_THRESHOLD
    ]
    if len(breached_days) < _SUSTAINED_DAYS or len(recent_days) < _SUSTAINED_DAYS:
        return []

    version_rows = fetch_all(
        conn,
        """
        WITH version_findings AS (
            SELECT
                COALESCE(gsv.skill_version_id, csv.skill_version_id) AS skill_version_id,
                f.finding_id,
                EXISTS (
                    SELECT 1
                    FROM evidence_links el
                    WHERE el.finding_id = f.finding_id
                ) AS has_evidence
            FROM production_skill_runs_view srv
            JOIN findings f ON f.run_id = srv.run_id
            LEFT JOIN review_runs rr
              ON rr.run_id = srv.run_id
             AND srv.runner_scope = 'case'
            LEFT JOIN general_runs gr
              ON gr.run_id = srv.run_id
             AND srv.runner_scope = 'general'
            LEFT JOIN skill_versions gsv
              ON gsv.skill_version_id = srv.skill_version_id
             AND srv.runner_scope = 'general'
            LEFT JOIN skill_versions csv
              ON csv.skill_id = srv.skill_id
             AND csv.is_published = 1
             AND srv.runner_scope = 'case'
            WHERE f.created_at::timestamptz >= %s::timestamptz
              AND COALESCE(rr.external_run_id, gr.external_run_id) IS NULL
              AND (
                (srv.runner_scope = 'general' AND gsv.authoring_source = 'nl_clinical_method_authoring_v1')
                OR
                (srv.runner_scope = 'case' AND csv.authoring_source = 'nl_clinical_method_authoring_v1')
              )
        )
        SELECT
            skill_version_id,
            count(*) FILTER (WHERE NOT has_evidence) * 1.0 / NULLIF(count(*), 0) AS empty_evidence_ratio,
            count(*) AS findings_total
        FROM version_findings
        WHERE skill_version_id IS NOT NULL
        GROUP BY skill_version_id
        HAVING count(*) FILTER (WHERE NOT has_evidence) * 1.0 / NULLIF(count(*), 0) > %s
        ORDER BY findings_total DESC, skill_version_id ASC
        """,
        (window_start, _EVIDENCE_RATIO_THRESHOLD),
    )

    alerts: list[dict] = []
    for row in version_rows:
        alert = check_and_alert(
            conn,
            metric_name="empty_evidence_ratio",
            value=float(row["empty_evidence_ratio"]),
            threshold=_EVIDENCE_RATIO_THRESHOLD,
            version_id=str(row["skill_version_id"]),
            notifier=notifier,
        )
        alerts.append(alert)
    return alerts


def _scan_mapping_gap_monitor(
    conn,
    *,
    now_iso: Optional[str],
    notifier: AlertNotifier,
) -> list[dict]:
    now_dt = _now(now_iso)
    candidates = fetch_all(
        conn,
        """
        WITH gap_candidates AS (
            SELECT gap_kind, missing_item, occurrence_count, sample_draft_id, last_seen_at
            FROM v_nl_authoring_mapping_gaps
            WHERE occurrence_count >= %s
        ),
        spans AS (
            SELECT
                c.gap_kind,
                c.missing_item,
                c.occurrence_count,
                c.sample_draft_id,
                c.last_seen_at,
                MIN(g.created_at::timestamptz) AS first_seen_at
            FROM gap_candidates c
            JOIN nl_authoring_mapping_gaps g
              ON g.gap_kind = c.gap_kind
             AND g.missing_item = c.missing_item
            GROUP BY c.gap_kind, c.missing_item, c.occurrence_count, c.sample_draft_id, c.last_seen_at
        )
        SELECT *
        FROM spans
        ORDER BY occurrence_count DESC, last_seen_at DESC
        """,
        (int(_MAPPING_GAP_THRESHOLD),),
    )

    alerts: list[dict] = []
    for row in candidates:
        first_seen_at = _parse_ts(row.get("first_seen_at"))
        last_seen_at = _parse_ts(row.get("last_seen_at"))
        if first_seen_at is None or last_seen_at is None:
            continue
        if last_seen_at - first_seen_at < timedelta(days=_SUSTAINED_DAYS - 1):
            continue
        if now_dt - last_seen_at > timedelta(days=_SUSTAINED_DAYS):
            continue
        metric_name = f"mapping_gap:{row['gap_kind']}:{str(row['missing_item'])[:80]}"
        alert = check_and_alert(
            conn,
            metric_name=metric_name,
            value=float(row["occurrence_count"]),
            threshold=_MAPPING_GAP_THRESHOLD,
            version_id=str(row["sample_draft_id"]),
            notifier=notifier,
        )
        alerts.append(alert)
    return alerts


def scan_nl_authoring_views(
    conn,
    *,
    now_iso: Optional[str] = None,
    renotify_after_hours: Optional[int] = None,
    notifier: AlertNotifier = notify_via_chat,
) -> dict:
    settings = get_settings()
    renotify_hours = int(
        renotify_after_hours
        if renotify_after_hours is not None
        else settings.nl_authoring_alert_renotify_after_hours
    )
    evidence_alerts = _scan_evidence_link_monitor(conn, now_iso=now_iso, notifier=notifier)
    mapping_gap_alerts = _scan_mapping_gap_monitor(conn, now_iso=now_iso, notifier=notifier)
    reminders = renotify_overdue_alerts(
        conn,
        now_iso=now_iso,
        renotify_after_hours=renotify_hours,
        notifier=notifier,
    )
    return {
        "evidence_alerts": evidence_alerts,
        "mapping_gap_alerts": mapping_gap_alerts,
        "reminders": reminders,
        "total_created": sum(1 for item in evidence_alerts + mapping_gap_alerts if item.get("created", True)),
        "total_reminders": len(reminders),
    }


def run_nl_authoring_ops_scan(
    *,
    now_iso: Optional[str] = None,
    renotify_after_hours: Optional[int] = None,
    notifier: AlertNotifier = notify_via_chat,
) -> dict:
    with get_conn() as conn:
        lock_row = fetch_one(conn, "SELECT pg_try_advisory_lock(%s) AS locked", (_OPS_SCAN_LOCK_ID,))
        if not lock_row or not bool(lock_row.get("locked")):
            return {"skipped": True, "reason": "lock_not_acquired"}
        try:
            result = scan_nl_authoring_views(
                conn,
                now_iso=now_iso,
                renotify_after_hours=renotify_after_hours,
                notifier=notifier,
            )
            conn.commit()
            return {**result, "skipped": False}
        finally:
            try:
                conn.execute("SELECT pg_advisory_unlock(%s)", (_OPS_SCAN_LOCK_ID,))
            except Exception:  # noqa: BLE001
                logger.exception("failed to release nl authoring ops scan lock")


__all__ = ["run_nl_authoring_ops_scan", "scan_nl_authoring_views"]
