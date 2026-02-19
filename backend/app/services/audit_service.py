from __future__ import annotations

from typing import Optional

from app.core.database import fetch_all, loads_json


def list_audits(conn, status: Optional[str] = None, skill_id: Optional[str] = None) -> list[dict]:
    _ = skill_id
    query = """
    SELECT rr.run_id, rr.case_id, rr.status, rr.started_at, rr.ended_at,
           ar.skill_version_bundle_json, ar.kb_snapshot_id, ar.model_name,
           ar.prompt_hash, ar.retrieval_trace_json, ar.insufficient_judgement_count,
           ar.evidence_link_rate, ar.error_type,
           (SELECT COUNT(1) FROM findings f WHERE f.run_id = rr.run_id) AS finding_count
    FROM review_runs rr
    LEFT JOIN audit_runs ar ON ar.run_id = rr.run_id
    """
    params: list[str] = []
    if status:
        query += " WHERE rr.status = ?"
        params.append(status)

    query += " ORDER BY rr.created_at DESC"
    rows = fetch_all(conn, query, tuple(params))

    for row in rows:
        row["skill_version"] = loads_json(row.pop("skill_version_bundle_json"), [])
        trace = loads_json(row.pop("retrieval_trace_json"), [])
        row["retrieval_trace_id"] = trace[0]["finding_id"] if trace else None
    return rows
