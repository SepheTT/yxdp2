from __future__ import annotations

from datetime import date, datetime, time, timezone
from typing import Optional

from app.core.database import fetch_all, fetch_one, loads_json


def _normalize_date_filter(raw: Optional[str], *, is_end: bool) -> Optional[str]:
    if not raw:
        return None

    value = raw.strip()
    if not value:
        return None

    try:
        if "T" in value:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        else:
            day = date.fromisoformat(value)
            dt = datetime.combine(day, time.max if is_end else time.min)

        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    except ValueError:
        return value


def list_audits(
    conn,
    status: Optional[str] = None,
    skill_id: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
) -> list[dict]:
    query = """
    SELECT rr.run_id, rr.case_id, rr.status, rr.started_at, rr.ended_at,
           ar.skill_version_bundle_json, ar.kb_snapshot_id, ar.model_name,
           ar.prompt_hash, ar.retrieval_trace_json, ar.insufficient_judgement_count,
           ar.evidence_link_rate, ar.error_type,
           (SELECT COUNT(1) FROM findings f WHERE f.run_id = rr.run_id) AS finding_count
    FROM review_runs rr
    LEFT JOIN audit_runs ar ON ar.run_id = rr.run_id
    """
    where_parts: list[str] = []
    params: list[str] = []

    if status:
        where_parts.append("rr.status = %s")
        params.append(status)

    if date_from:
        where_parts.append("rr.created_at >= %s")
        params.append(_normalize_date_filter(date_from, is_end=False) or date_from)

    if date_to:
        where_parts.append("rr.created_at <= %s")
        params.append(_normalize_date_filter(date_to, is_end=True) or date_to)

    if skill_id:
        skill = fetch_one(conn, "SELECT applicable_review_type FROM skills WHERE skill_id = %s", (skill_id,))
        if skill and skill.get("applicable_review_type"):
            where_parts.append("rr.review_types_json LIKE %s")
            params.append(f"%\"{skill['applicable_review_type']}\"%")

    if where_parts:
        query += " WHERE " + " AND ".join(where_parts)

    query += " ORDER BY rr.created_at DESC"
    rows = fetch_all(conn, query, tuple(params))

    for row in rows:
        row["skill_version"] = loads_json(row.pop("skill_version_bundle_json"), [])
        trace = loads_json(row.pop("retrieval_trace_json"), [])
        row["retrieval_trace_id"] = trace[0]["finding_id"] if trace else None
        row["retrieval_trace_count"] = len(trace)
    return rows
