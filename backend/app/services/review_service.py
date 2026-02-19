from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Optional

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.graph.state import GraphState
from app.graph.workflow import ReviewWorkflow
from app.schemas.reviews import CreateReviewRequest, ReviewType


def _assert_review_types(review_types: list[str]) -> None:
    valid: set[str] = {
        "stroke_medication_review",
        "pneumonia_medication_review",
        "ppi_medication_review",
        "antibiotic_medication_review",
    }
    if not review_types:
        raise ValueError("review_types cannot be empty")
    unsupported = [item for item in review_types if item not in valid]
    if unsupported:
        raise ValueError(f"unsupported review_types: {unsupported}")


def _load_files(conn: sqlite3.Connection, file_ids: list[str]) -> list[dict]:
    files: list[dict] = []
    for file_id in file_ids:
        row = fetch_one(conn, "SELECT * FROM files WHERE file_id = ?", (file_id,))
        if not row:
            raise ValueError(f"file_id not found: {file_id}")
        files.append(row)
    return files


def create_review(conn: sqlite3.Connection, payload: CreateReviewRequest) -> tuple[str, str]:
    _assert_review_types(payload.review_types)
    _load_files(conn, payload.file_ids)

    now = utc_now_iso()
    case_id = str(uuid.uuid4())
    run_id = str(uuid.uuid4())

    execute(
        conn,
        """
        INSERT INTO review_cases(case_id, case_name, patient_id_masked, source_type, visit_date, patient_context_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            case_id,
            payload.case_name,
            payload.patient_id_masked,
            payload.source_type,
            payload.visit_date.isoformat() if payload.visit_date else None,
            dumps_json(payload.patient_context.model_dump()),
            now,
        ),
    )

    for file_id in payload.file_ids:
        execute(
            conn,
            "INSERT INTO review_case_files(case_file_id, case_id, file_id, created_at) VALUES (?, ?, ?, ?)",
            (str(uuid.uuid4()), case_id, file_id, now),
        )

    execute(
        conn,
        """
        INSERT INTO review_runs(
          run_id, case_id, review_types_json, status, final_outcome, runtime_options_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            case_id,
            dumps_json(payload.review_types),
            "queued",
            "normal",
            dumps_json(payload.runtime_options.model_dump()),
            now,
        ),
    )

    state = _build_workflow_state(conn, run_id)
    final_state = ReviewWorkflow(conn).run(state)

    conn.commit()
    return run_id, final_state["status"]


def retry_review(conn: sqlite3.Connection, run_id: str) -> tuple[str, str]:
    base = fetch_one(conn, "SELECT * FROM review_runs WHERE run_id = ?", (run_id,))
    if not base:
        raise ValueError("run not found")

    case = fetch_one(conn, "SELECT * FROM review_cases WHERE case_id = ?", (base["case_id"],))
    files = fetch_all(conn, "SELECT file_id FROM review_case_files WHERE case_id = ?", (base["case_id"],))

    payload = CreateReviewRequest(
        case_name=case["case_name"],
        patient_id_masked=case["patient_id_masked"],
        file_ids=[item["file_id"] for item in files],
        source_type=case["source_type"] or "other",
        visit_date=case["visit_date"],
        review_types=loads_json(base["review_types_json"], []),
        patient_context=loads_json(case["patient_context_json"], {}),
        runtime_options=loads_json(base["runtime_options_json"], {}),
    )

    return create_review(conn, payload)


def _build_workflow_state(conn: sqlite3.Connection, run_id: str) -> GraphState:
    run = fetch_one(conn, "SELECT * FROM review_runs WHERE run_id = ?", (run_id,))
    case = fetch_one(conn, "SELECT * FROM review_cases WHERE case_id = ?", (run["case_id"],))
    case_files = fetch_all(
        conn,
        """
        SELECT f.*
        FROM review_case_files rcf
        JOIN files f ON f.file_id = rcf.file_id
        WHERE rcf.case_id = ?
        """,
        (run["case_id"],),
    )

    return GraphState(
        run_id=run_id,
        case_id=run["case_id"],
        review_types=loads_json(run["review_types_json"], []),
        runtime_options=loads_json(run["runtime_options_json"], {}),
        patient_context=loads_json(case["patient_context_json"], {}),
        files=case_files,
        llm_events=[],
        errors=[],
        flags={"insufficient_info": False, "blocked": False},
    )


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


def list_reviews(
    conn: sqlite3.Connection,
    *,
    status: Optional[str] = None,
    review_type: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    keyword: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> dict:
    where_clauses: list[str] = []
    params: list[str] = []

    if status:
        where_clauses.append("rr.status = ?")
        params.append(status)
    if review_type:
        where_clauses.append("rr.review_types_json LIKE ?")
        params.append(f'%"{review_type}"%')
    if date_from:
        where_clauses.append("rr.created_at >= ?")
        params.append(_normalize_date_filter(date_from, is_end=False) or date_from)
    if date_to:
        where_clauses.append("rr.created_at <= ?")
        params.append(_normalize_date_filter(date_to, is_end=True) or date_to)
    if keyword:
        where_clauses.append("(rr.run_id LIKE ? OR rc.case_name LIKE ? OR rc.patient_id_masked LIKE ?)")
        like_value = f"%{keyword}%"
        params.extend([like_value, like_value, like_value])

    where_sql = f" WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
    base_sql = """
    FROM review_runs rr
    JOIN review_cases rc ON rc.case_id = rr.case_id
    """

    total_row = fetch_one(conn, f"SELECT COUNT(1) AS total {base_sql}{where_sql}", tuple(params))
    total = int(total_row["total"]) if total_row and total_row.get("total") is not None else 0

    offset = (page - 1) * page_size
    rows = fetch_all(
        conn,
        f"""
        SELECT rr.run_id, rr.review_types_json, rr.status, rr.final_outcome, rr.created_at,
               rr.duration_ms, rc.case_name, rc.patient_id_masked
        {base_sql}
        {where_sql}
        ORDER BY rr.created_at DESC
        LIMIT ? OFFSET ?
        """,
        tuple([*params, page_size, offset]),
    )

    for row in rows:
        row["review_types"] = loads_json(row.pop("review_types_json"), [])
        row["operator"] = "system"
    return {
        "items": rows,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def get_review_detail(conn: sqlite3.Connection, run_id: str) -> Optional[dict]:
    run = fetch_one(conn, "SELECT * FROM review_runs WHERE run_id = ?", (run_id,))
    if not run:
        return None

    findings = fetch_all(
        conn,
        "SELECT * FROM findings WHERE run_id = ? ORDER BY created_at ASC",
        (run_id,),
    )

    for finding in findings:
        evidence = fetch_all(
            conn,
            "SELECT * FROM evidence_links WHERE finding_id = ? ORDER BY created_at ASC",
            (finding["finding_id"],),
        )
        finding["trigger_conditions"] = loads_json(finding.pop("trigger_conditions_json"), [])
        finding["blocked"] = bool(finding.get("blocked"))
        finding["evidence"] = evidence

    audit = fetch_one(
        conn,
        "SELECT * FROM audit_runs WHERE run_id = ? ORDER BY created_at DESC LIMIT 1",
        (run_id,),
    )

    return {
        "run_id": run_id,
        "status": run["status"],
        "final_outcome": run["final_outcome"],
        "overall_risk_level": run["overall_risk_level"],
        "overall_summary": run["overall_summary"],
        "model_info": get_settings().default_model_name,
        "skill_versions_used": loads_json(audit["skill_version_bundle_json"], []) if audit else [],
        "kb_snapshot_id": audit["kb_snapshot_id"] if audit else None,
        "findings": findings,
    }


def export_review_markdown(conn: sqlite3.Connection, run_id: str) -> str:
    detail = get_review_detail(conn, run_id)
    if not detail:
        raise ValueError("run not found")

    lines = [
        f"# Review Report {run_id}",
        "",
        f"- Status: {detail['status']}",
        f"- Final Outcome: {detail['final_outcome']}",
        f"- Overall Risk: {detail.get('overall_risk_level')}",
        f"- Summary: {detail.get('overall_summary')}",
        "",
        "## Findings",
    ]

    for finding in detail["findings"]:
        lines.append(f"### {finding['finding_id']} ({finding['finding_type']})")
        lines.append(f"- Risk: {finding.get('risk_level')}")
        lines.append(f"- Recommendation: {finding.get('recommendation')}")
        lines.append("- Evidence:")
        evidence = finding.get("evidence", [])
        if not evidence:
            lines.append("  - none")
        for item in evidence:
            lines.append(
                f"  - {item.get('doc_title')} p.{item.get('page_no')} {item.get('paragraph_id')}: {item.get('quote_text')}"
            )
        lines.append("")

    report_text = "\n".join(lines)
    report_path = get_settings().reports_dir / f"{run_id}.md"
    Path(report_path).write_text(report_text, encoding="utf-8")
    return report_text
