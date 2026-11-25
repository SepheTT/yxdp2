from __future__ import annotations

from datetime import date, datetime, time, timezone
from typing import Any, Optional

from app.core.database import fetch_all, fetch_one, loads_json


_GENERAL_AUDIT_RUN_FILTER = (
    "srv.runner_scope = 'general' AND gr.external_run_id IS NULL AND gr.parent_run_id IS NULL"
)


_AUDITED_REVIEW_VERSIONS = """(CASE WHEN ar.skill_version_bundle_json IS JSON ARRAY
    THEN ar.skill_version_bundle_json::jsonb ELSE '[]'::jsonb END)"""


def list_audit_skills(conn: Any, *, kind: str) -> list[dict]:
    from app.services.default_agent_substrate_marker import default_agent_substrate_exclusion_sql

    if kind == "review":
        candidates = f"""
            SELECT DISTINCT version->>'skill_id' AS skill_id
            FROM review_runs rr JOIN audit_runs ar ON ar.run_id = rr.run_id
            CROSS JOIN LATERAL jsonb_array_elements({_AUDITED_REVIEW_VERSIONS}) AS version
        """
    else:
        candidates = f"""
            SELECT DISTINCT srv.skill_id
            FROM production_skill_runs_view srv JOIN general_runs gr ON gr.run_id = srv.run_id
            WHERE {_GENERAL_AUDIT_RUN_FILTER}
        """
    return fetch_all(conn, f"""
        SELECT s.skill_id, s.skill_name FROM skills s
        JOIN ({candidates}) audited_skills USING (skill_id)
        WHERE s.status IN ('draft', 'published')
          AND NULLIF(BTRIM(s.archived_at), '') IS NULL
          AND NULLIF(BTRIM(s.replaced_by_skill_id), '') IS NULL
          AND {default_agent_substrate_exclusion_sql(skill_alias='s')}
        ORDER BY lower(s.skill_name), s.skill_id
    """)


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
    LEFT JOIN users u ON u.user_id = rr.owner_user_id
    LEFT JOIN review_cases c ON c.case_id = rr.case_id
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
        where_parts.append(f"{_AUDITED_REVIEW_VERSIONS} @> jsonb_build_array(jsonb_build_object('skill_id', %s::text))")
        params.append(skill_id)

    where_clause = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""

    count_row = fetch_one(conn, f"SELECT COUNT(1) AS cnt {base}{where_clause}", tuple(params))
    total = count_row["cnt"] if count_row else 0

    query = f"""
    SELECT rr.run_id, rr.case_id, rr.status, rr.started_at, rr.ended_at,
           NULLIF(BTRIM(u.display_name), '') AS operator_display_name,
           NULLIF(BTRIM(c.patient_id_masked), '') AS object_display_name,
           ar.skill_version_bundle_json, ar.kb_snapshot_id, ar.model_name,
           ar.prompt_hash, ar.retrieval_trace_json, ar.insufficient_judgement_count,
           ar.error_type,
           (SELECT COUNT(1) FROM findings f WHERE f.run_id = rr.run_id
              AND EXISTS (SELECT 1 FROM evidence_links ev WHERE ev.finding_id = f.finding_id)) AS linked_finding_count,
           (SELECT COUNT(1) FROM findings f WHERE f.run_id = rr.run_id) AS finding_count
    {base}{where_clause} ORDER BY rr.created_at DESC LIMIT %s OFFSET %s
    """
    params.extend([page_size, (page - 1) * page_size])
    rows = fetch_all(conn, query, tuple(params))

    for row in rows:
        # A finding with several links contributes once. Historical audit rates
        # used a different numerator and cannot be read as coverage percentages.
        total_findings = row['finding_count']
        row['evidence_link_rate'] = row['linked_finding_count'] / total_findings if total_findings else None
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


def _general_audit_result_read_where(conn, run_ids, *, user_id):
    from app.services.patient_record_run_access import bound_run_read_where

    bound, params = bound_run_read_where(conn=conn, user_id=user_id,
        candidate_filter='report_run.run_id=ANY(%s)', candidate_params=(run_ids,))
    return f"""(strpos(COALESCE(gr.inputs_json, ''), '"_document_sections"')=0
          AND ({bound} OR NOT EXISTS (
              SELECT 1 FROM encounter_run_bindings b WHERE b.run_id=gr.run_id)))""", params


def _read_general_audit_facts(conn, run_ids, *, user_id):
    if user_id is None or not run_ids:
        return {}
    from app.services.saved_run_status import read_authorized_run_status_facts

    permitted, params = _general_audit_result_read_where(conn, run_ids, user_id=user_id)
    # Keep execution-only audit rows when the result itself has a separate read ACL.
    readable = fetch_all(conn, 'SELECT gr.run_id FROM general_runs gr '
        f'WHERE gr.run_id=ANY(%s) AND {permitted}', (run_ids, *params))
    return read_authorized_run_status_facts(conn, [row['run_id'] for row in readable])


def list_general_task_audits(
    conn: Any,
    *,
    status: Optional[str] = None,
    result_status: Optional[str] = None,
    skill_id: Optional[str] = None,
    skill_version_id: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    page: int = 1,
    page_size: int = 50,
    user_id: str | None = None,
) -> dict:
    """List general task runs for audit purposes."""
    query = """
    SELECT srv.run_id, srv.skill_id, srv.skill_version_id, srv.user_id, srv.status, gr.runtime_mode,
           gr.error_text, gr.error_stage, srv.duration_ms,
           srv.started_at, srv.ended_at, srv.created_at,
           s.skill_name, s.skill_code, NULLIF(BTRIM(u.display_name), '') AS operator_display_name
    FROM production_skill_runs_view srv
    LEFT JOIN general_runs gr ON gr.run_id = srv.run_id
    LEFT JOIN skills s ON s.skill_id = srv.skill_id
    LEFT JOIN users u ON u.user_id = srv.user_id
    """
    where_parts: list[str] = []
    params: list[str | int] = []

    where_parts.append(_GENERAL_AUDIT_RUN_FILTER)

    if status:
        where_parts.append("srv.status = %s")
        params.append(status)
    if skill_id:
        where_parts.append("srv.skill_id = %s")
        params.append(skill_id)
    if skill_version_id:
        where_parts.append("srv.skill_version_id = %s")
        params.append(skill_version_id)
    if date_from:
        where_parts.append("srv.created_at >= %s")
        params.append(_normalize_date_filter(date_from, is_end=False) or date_from)
    if date_to:
        where_parts.append("srv.created_at <= %s")
        params.append(_normalize_date_filter(date_to, is_end=True) or date_to)

    where_clause = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""

    base = ' FROM production_skill_runs_view srv LEFT JOIN general_runs gr ON gr.run_id = srv.run_id'
    order = " ORDER BY srv.created_at DESC, srv.run_id DESC"
    if result_status:
        from app.services.saved_run_status import filter_run_result_page

        candidates = fetch_all(conn, "SELECT srv.run_id,srv.status" + base + where_clause + order, tuple(params))
        total, facts = filter_run_result_page(conn, candidates, result_status=result_status, page=page, page_size=page_size,
            read_facts=lambda conn, ids: _read_general_audit_facts(conn, ids, user_id=user_id))
        # Apply the result ACL again to rows selected from report facts.
        result_ids = [run_id for run_id, fact in facts.items() if fact is not None]
        execution_ids = [run_id for run_id, fact in facts.items() if fact is None]
        page_where = 'srv.run_id=ANY(%s)'
        page_params = [execution_ids]
        if result_ids:
            permitted, read_params = _general_audit_result_read_where(conn, result_ids, user_id=user_id)
            page_where += f' OR (srv.run_id=ANY(%s) AND {permitted})'
            page_params.extend([result_ids, *read_params])
        rows = fetch_all(conn, query + where_clause + f' AND ({page_where})' + order, (*params, *page_params))
    else:
        count_row = fetch_one(conn, "SELECT COUNT(1) AS cnt" + base + where_clause, tuple(params))
        total = count_row["cnt"] if count_row else 0
        rows = fetch_all(conn, query + where_clause + order + " LIMIT %s OFFSET %s",
                         (*params, page_size, (page - 1) * page_size))
        facts = _read_general_audit_facts(conn, [row['run_id'] for row in rows], user_id=user_id)
    if user_id is not None:
        for row in rows:
            row['result_status_facts'] = facts.get(row['run_id'])

    from app.services.skill_run_router_service import _run_list_subjects
    subjects = _run_list_subjects(conn, [row['run_id'] for row in rows], mask_record_numbers=True)
    for row in rows:
        row['object_display_name'] = subjects.get(row['run_id'])
    return {"items": [dict(r) for r in rows], "total": total, "page": page, "page_size": page_size}


# ─── Review Document Access Audit ───────────────────────────────────


def list_review_document_access_audits(
    conn: Any,
    *,
    run_id: Optional[str] = None,
    user_id: Optional[str] = None,
    source_kind: Optional[str] = None,
    source_id: Optional[str] = None,
    access_type: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    page: int = 1,
    page_size: int = 50,
) -> dict:
    query = """
    FROM review_document_access_log rdal
    LEFT JOIN review_runs rr ON rr.run_id = rdal.run_id
    LEFT JOIN users u ON u.user_id = rdal.user_id
    LEFT JOIN files case_file
      ON rdal.source_kind = 'case' AND case_file.file_id = rdal.source_id
    LEFT JOIN kb_documents kd
      ON rdal.source_kind = 'kb' AND kd.doc_id = rdal.source_id
    LEFT JOIN files kb_file
      ON kb_file.file_id = kd.source_file_id
    """
    where_parts: list[str] = []
    params: list[str | int] = []

    if run_id:
        where_parts.append("rdal.run_id = %s")
        params.append(run_id)
    if user_id:
        where_parts.append("rdal.user_id = %s")
        params.append(user_id)
    if source_kind:
        where_parts.append("rdal.source_kind = %s")
        params.append(source_kind)
    if source_id:
        where_parts.append("rdal.source_id = %s")
        params.append(source_id)
    if access_type:
        where_parts.append("rdal.access_type = %s")
        params.append(access_type)
    if date_from:
        where_parts.append("rdal.created_at >= %s")
        params.append(_normalize_date_filter(date_from, is_end=False) or date_from)
    if date_to:
        where_parts.append("rdal.created_at <= %s")
        params.append(_normalize_date_filter(date_to, is_end=True) or date_to)

    where_clause = (" WHERE " + " AND ".join(where_parts)) if where_parts else ""

    count_row = fetch_one(conn, f"SELECT COUNT(1) AS cnt {query}{where_clause}", tuple(params))
    total = count_row["cnt"] if count_row else 0

    rows = fetch_all(
        conn,
        f"""
        SELECT
          rdal.access_id,
          rdal.run_id,
          rdal.user_id,
          u.display_name AS user_display_name,
          rdal.client_ip,
          rdal.user_agent,
          rdal.evidence_id,
          rdal.source_kind,
          rdal.source_id,
          rdal.source_chunk_id,
          rdal.requested_page_no,
          rdal.access_type,
          rdal.created_at,
          rr.status AS run_status,
          rr.case_id,
          CASE WHEN rdal.source_kind = 'case' THEN '病历原件'
               ELSE COALESCE(kb_file.original_name, kd.doc_title)
          END AS source_name,
          COALESCE(case_file.file_size_bytes, kb_file.file_size_bytes) AS source_file_size_bytes
        {query}{where_clause}
        ORDER BY rdal.created_at DESC
        LIMIT %s OFFSET %s
        """,
        tuple(params + [page_size, (page - 1) * page_size]),
    )

    return {
        "items": [dict(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }
