from __future__ import annotations

from datetime import date, datetime, time, timezone
from typing import Any, Optional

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
    conn: Any,
    status: Optional[str] = None,
    skill_id: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    page: int = 1,
    page_size: int = 30,
) -> dict:
    base = """
    FROM review_runs rr
    LEFT JOIN audit_runs ar ON ar.run_id = rr.run_id
    """
    where_parts: list[str] = []
    params: list[str | int] = []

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

    where_clause = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""

    count_row = fetch_one(conn, f"SELECT COUNT(1) AS cnt {base}{where_clause}", tuple(params))
    total = count_row["cnt"] if count_row else 0

    query = f"""
    SELECT rr.run_id, rr.case_id, rr.status, rr.started_at, rr.ended_at,
           ar.skill_version_bundle_json, ar.kb_snapshot_id, ar.model_name,
           ar.prompt_hash, ar.retrieval_trace_json, ar.insufficient_judgement_count,
           ar.evidence_link_rate, ar.error_type,
           (SELECT COUNT(1) FROM findings f WHERE f.run_id = rr.run_id) AS finding_count
    {base}{where_clause} ORDER BY rr.created_at DESC LIMIT %s OFFSET %s
    """
    params.extend([page_size, (page - 1) * page_size])
    rows = fetch_all(conn, query, tuple(params))

    for row in rows:
        row["skill_version"] = loads_json(row.pop("skill_version_bundle_json"), [])
        trace = loads_json(row.pop("retrieval_trace_json"), [])
        row["retrieval_trace_id"] = trace[0]["finding_id"] if trace else None
        row["retrieval_trace_count"] = len(trace)
    return {"items": rows, "total": total, "page": page, "page_size": page_size}


# ─── MCP Audit Log ─────────────────────────────────────────────────


def list_mcp_audits(
    conn: Any,
    *,
    status: Optional[str] = None,
    tool_name: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    page: int = 1,
    page_size: int = 50,
) -> dict:
    """List MCP audit log entries with pagination."""
    query = """
    SELECT audit_id, im_platform, im_user_id, mcp_tool_name, source_skill,
           result_status, error_code, run_id, matched_skill_id,
           skill_match_method, duration_ms, created_at
    FROM mcp_audit_log
    """
    where_parts: list[str] = []
    params: list[str | int] = []

    if status:
        where_parts.append("result_status = %s")
        params.append(status)
    if tool_name:
        where_parts.append("mcp_tool_name = %s")
        params.append(tool_name)
    if date_from:
        where_parts.append("created_at >= %s")
        params.append(_normalize_date_filter(date_from, is_end=False) or date_from)
    if date_to:
        where_parts.append("created_at <= %s")
        params.append(_normalize_date_filter(date_to, is_end=True) or date_to)

    where_clause = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""

    count_row = fetch_one(conn, f"SELECT COUNT(1) AS cnt FROM mcp_audit_log{where_clause}", tuple(params))
    total = count_row["cnt"] if count_row else 0

    query += where_clause + " ORDER BY created_at DESC LIMIT %s OFFSET %s"
    params.extend([page_size, (page - 1) * page_size])
    rows = fetch_all(conn, query, tuple(params))

    return {"items": [dict(r) for r in rows], "total": total, "page": page, "page_size": page_size}


# ─── General Task Audit ────────────────────────────────────────────


def list_general_task_audits(
    conn: Any,
    *,
    status: Optional[str] = None,
    skill_id: Optional[str] = None,
    skill_version_id: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    page: int = 1,
    page_size: int = 50,
) -> dict:
    """List general task runs for audit purposes."""
    query = """
    SELECT gr.run_id, gr.skill_id, gr.skill_version_id, gr.user_id, gr.status, gr.runtime_mode,
           gr.error_text, gr.error_stage, gr.duration_ms,
           gr.started_at, gr.ended_at, gr.created_at,
           s.skill_name, s.skill_code
    FROM general_runs gr
    LEFT JOIN skills s ON s.skill_id = gr.skill_id
    """
    where_parts: list[str] = []
    params: list[str | int] = []

    if status:
        where_parts.append("gr.status = %s")
        params.append(status)
    if skill_id:
        where_parts.append("gr.skill_id = %s")
        params.append(skill_id)
    if skill_version_id:
        where_parts.append("gr.skill_version_id = %s")
        params.append(skill_version_id)
    if date_from:
        where_parts.append("gr.created_at >= %s")
        params.append(_normalize_date_filter(date_from, is_end=False) or date_from)
    if date_to:
        where_parts.append("gr.created_at <= %s")
        params.append(_normalize_date_filter(date_to, is_end=True) or date_to)
    where_parts.append("gr.parent_run_id IS NULL")

    where_clause = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""

    count_row = fetch_one(conn, f"SELECT COUNT(1) AS cnt FROM general_runs{where_clause}", tuple(params))
    total = count_row["cnt"] if count_row else 0

    query += where_clause + " ORDER BY gr.created_at DESC LIMIT %s OFFSET %s"
    params.extend([page_size, (page - 1) * page_size])
    rows = fetch_all(conn, query, tuple(params))

    return {"items": [dict(r) for r in rows], "total": total, "page": page, "page_size": page_size}
