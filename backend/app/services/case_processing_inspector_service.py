from __future__ import annotations

import json
import logging
import time
from typing import Any, Literal, Optional

from app.core.database import fetch_all, fetch_one, loads_json
from app.retrieval.pg_fts import get_retrieval_chunks_table
from app.services.document_section_service import compute_section_schema_hash
from app.services.review_access_policy import check_review_read_access
from app.services.review_evidence_preview_service import record_review_document_access

logger = logging.getLogger(__name__)

TERMINAL_RUN_STATUSES = {"success", "partial_failed", "failed", "blocked", "cancelled"}
ACTIVE_RUN_STATUSES = {"queued", "enqueueing", "running", "cancel_requested"}
SYSTEM_OWNERS = {"default", "system", "legacy_default"}


class CaseProcessingInspectorError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def _elapsed_ms(start: float) -> int:
    return int((time.perf_counter() - start) * 1000)


def _log_access(
    *,
    endpoint: str,
    run_id: str,
    tab: str,
    status: str,
    started_at: float,
    payload: dict[str, Any],
) -> None:
    try:
        size = len(json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"))
    except Exception:
        size = 0
    logger.info(
        "case_processing_inspector",
        extra={
            "endpoint": endpoint,
            "run_id": run_id,
            "tab": tab,
            "status": status,
            "duration_ms": _elapsed_ms(started_at),
            "payload_size_bytes": size,
        },
    )


def _is_terminal(status: str | None) -> bool:
    return str(status or "").strip().lower() in TERMINAL_RUN_STATUSES


def _is_active(status: str | None) -> bool:
    return str(status or "").strip().lower() in ACTIVE_RUN_STATUSES


def _page_bounds(page: int, page_size: int, *, max_page_size: int = 50) -> tuple[int, int, int]:
    safe_page = max(1, int(page or 1))
    safe_page_size = min(max(1, int(page_size or 20)), max_page_size)
    return safe_page, safe_page_size, (safe_page - 1) * safe_page_size


def _normalize_status(value: str | None, *, active_fallback: str = "pending") -> str:
    normalized = str(value or "").strip().lower()
    if normalized in {"pending", "running", "queued", "enqueueing", "cancel_requested"}:
        return active_fallback
    if normalized in {"partial", "partial_failed"}:
        return "ready_partial"
    if normalized in {"failed", "blocked"}:
        return "failed"
    if normalized in {"success", "succeeded", "ready"}:
        return "ready"
    if normalized == "cancelled":
        return "ready_empty"
    return active_fallback


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _safe_json_summary(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        fields: list[dict[str, Any]] = []
        for key, child in value.items():
            item: dict[str, Any] = {"key": str(key)}
            if isinstance(child, list):
                item["type"] = "list"
                item["count"] = len(child)
            elif isinstance(child, dict):
                item["type"] = "object"
                item["count"] = len(child)
            elif child is None:
                item["type"] = "null"
                item["count"] = 0
            else:
                item["type"] = type(child).__name__
                item["count"] = 1
            fields.append(item)
        return {"type": "object", "field_count": len(value), "fields": fields[:40]}
    if isinstance(value, list):
        return {"type": "list", "count": len(value)}
    if value is None:
        return {"type": "null", "count": 0}
    return {"type": type(value).__name__, "count": 1}


def _pharmacy_core_summary(patient_facts: Any) -> dict[str, Any]:
    if not isinstance(patient_facts, dict):
        return {"status": "missing"}
    pharmacy_core = patient_facts.get("pharmacy_core")
    if not isinstance(pharmacy_core, dict):
        return {"status": "missing"}

    patient_basics = _as_dict(pharmacy_core.get("patient_basics"))
    encounter_context = _as_dict(pharmacy_core.get("encounter_context"))
    medication_orders = _as_list(pharmacy_core.get("medication_orders"))
    key_labs = _as_list(pharmacy_core.get("key_labs"))
    missingness = _as_list(pharmacy_core.get("missingness"))

    phase_counts: dict[str, int] = {}
    for order in medication_orders:
        if not isinstance(order, dict):
            continue
        phase = str(order.get("phase") or "unknown").strip() or "unknown"
        phase_counts[phase] = phase_counts.get(phase, 0) + 1

    missingness_keys: list[str] = []
    for item in missingness:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        if key:
            missingness_keys.append(key)

    return {
        "status": "ready",
        "schema_version": str(pharmacy_core.get("schema_version") or ""),
        "medication_order_count": len(medication_orders),
        "key_lab_count": len(key_labs),
        "missingness_count": len(missingness),
        "missingness_keys": missingness_keys[:20],
        "orders_without_source_refs": sum(
            1
            for order in medication_orders
            if isinstance(order, dict) and not _as_list(order.get("source_refs"))
        ),
        "key_labs_without_source_refs": sum(
            1
            for lab in key_labs
            if isinstance(lab, dict) and not _as_list(lab.get("source_refs"))
        ),
        "phase_counts": phase_counts,
        "patient_basics_presence": {
            "age_years": patient_basics.get("age_years") is not None,
            "sex": bool(str(patient_basics.get("sex") or "").strip())
            and str(patient_basics.get("sex") or "").strip() != "unknown",
            "weight_kg": patient_basics.get("weight_kg") is not None,
        },
        "encounter_context_presence": {
            "admission_time": bool(str(encounter_context.get("admission_time") or "").strip()),
            "discharge_time": bool(str(encounter_context.get("discharge_time") or "").strip()),
            "encounter_phase": bool(str(encounter_context.get("encounter_phase") or "").strip())
            and str(encounter_context.get("encounter_phase") or "").strip() != "unknown",
        },
    }


def _extract_document_sections(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if not isinstance(value, dict):
        return []
    direct = value.get("sections")
    if isinstance(direct, list):
        return direct
    scan_summary = value.get("scan_summary")
    if isinstance(scan_summary, dict) and isinstance(scan_summary.get("sections"), list):
        return scan_summary["sections"]
    return []


def _text_preview(value: Any, limit: int = 420) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "..."


def _selected_skill_snapshot(run: dict[str, Any]) -> dict[str, Any]:
    selected = loads_json(run.get("selected_skills_json"), [])
    if not isinstance(selected, list):
        selected = []
    qc_skill_id = str(run.get("qc_skill_id") or run.get("primary_skill_id") or "").strip()
    if qc_skill_id:
        for item in selected:
            if isinstance(item, dict) and str(item.get("skill_id") or "") == qc_skill_id:
                return dict(item)
    for item in selected:
        if isinstance(item, dict):
            return dict(item)
    snapshot = loads_json(run.get("skill_snapshot_json"), {})
    if isinstance(snapshot, dict):
        return snapshot
    return {}


def _skill_version_row(conn: Any, run: dict[str, Any]) -> dict[str, Any] | None:
    snapshot = _selected_skill_snapshot(run)
    version_id = str(snapshot.get("skill_version_id") or "").strip()
    skill_id = str(run.get("qc_skill_id") or snapshot.get("skill_id") or run.get("primary_skill_id") or "").strip()
    if version_id:
        return fetch_one(
            conn,
            """
            SELECT sv.skill_version_id, sv.version_label, sv.section_schema_json,
                   sv.facts_contract_json, s.skill_id, s.skill_name, s.skill_code,
                   s.capability_type, s.skill_scope
              FROM skill_versions sv
              JOIN skills s ON s.skill_id = sv.skill_id
             WHERE sv.skill_version_id = %s
             LIMIT 1
            """,
            (version_id,),
        )
    if skill_id:
        return fetch_one(
            conn,
            """
            SELECT sv.skill_version_id, sv.version_label, sv.section_schema_json,
                   sv.facts_contract_json, s.skill_id, s.skill_name, s.skill_code,
                   s.capability_type, s.skill_scope
              FROM skill_versions sv
              JOIN skills s ON s.skill_id = sv.skill_id
             WHERE s.skill_id = %s
             ORDER BY sv.is_published DESC, sv.created_at DESC
             LIMIT 1
            """,
            (skill_id,),
        )
    return None


def _json_dict(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        parsed = loads_json(value, None)
        if isinstance(parsed, dict):
            return parsed
    return None


def _snapshot_candidates(run: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    selected = _selected_skill_snapshot(run)
    if selected:
        candidates.append(selected)
    skill_snapshot = _json_dict(run.get("skill_snapshot_json"))
    if skill_snapshot:
        candidates.append(skill_snapshot)

    for root in list(candidates):
        for key in (
            "skill_snapshot",
            "skill_version",
            "skill_version_snapshot",
            "skill_version_meta",
            "version",
            "version_meta",
            "authoring_bundle",
            "authoring_bundle_json",
        ):
            nested = _json_dict(root.get(key))
            if nested:
                candidates.append({**root, **nested})
    return candidates


def _snapshot_object(candidate: dict[str, Any], *keys: str) -> dict[str, Any] | None:
    for key in keys:
        value = _json_dict(candidate.get(key))
        if value is not None:
            return value
    return None


def _section_schema_from_snapshot(run: dict[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
    candidates = _snapshot_candidates(run)
    for candidate in candidates:
        section_schema = _snapshot_object(candidate, "section_schema", "section_schema_json")
        facts_contract = _snapshot_object(candidate, "facts_contract", "facts_contract_json")
        if not isinstance(section_schema, dict):
            continue
        selected = _selected_skill_snapshot(run)
        row = {
            "skill_version_id": candidate.get("skill_version_id") or selected.get("skill_version_id"),
            "version_label": candidate.get("version_label") or selected.get("version_label"),
            "section_schema_json": json.dumps(section_schema, ensure_ascii=False),
            "facts_contract_json": json.dumps(facts_contract, ensure_ascii=False) if isinstance(facts_contract, dict) else None,
            "skill_id": candidate.get("skill_id") or selected.get("skill_id") or run.get("qc_skill_id") or run.get("primary_skill_id"),
            "skill_name": candidate.get("skill_name") or selected.get("skill_name"),
            "skill_code": candidate.get("skill_code") or selected.get("skill_code"),
            "capability_type": candidate.get("capability_type") or selected.get("capability_type"),
            "skill_scope": candidate.get("skill_scope") or selected.get("skill_scope"),
            "snapshot_fallback": True,
        }
        return compute_section_schema_hash(section_schema, facts_contract if isinstance(facts_contract, dict) else None), row
    return None, None


def _section_schema_hash_for_run(conn: Any, run: dict[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
    row = _skill_version_row(conn, run)
    if row:
        section_schema = loads_json(row.get("section_schema_json"), None)
        facts_contract = loads_json(row.get("facts_contract_json"), None)
        if isinstance(section_schema, dict):
            return compute_section_schema_hash(section_schema, facts_contract if isinstance(facts_contract, dict) else None), row
    snapshot_hash, snapshot_row = _section_schema_from_snapshot(run)
    if snapshot_hash:
        return snapshot_hash, snapshot_row
    return None, row


def _ensure_review_access(
    conn: Any,
    *,
    run_id: str,
    user_id: str,
    role: str,
    department: Optional[str],
    is_department_head: bool,
) -> None:
    acl_error = check_review_read_access(
        conn,
        run_id=run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
    )
    if acl_error == "run_not_found":
        raise CaseProcessingInspectorError(404, "run_not_found")
    if acl_error:
        raise CaseProcessingInspectorError(403, "access_denied")


def _load_run_context(
    conn: Any,
    *,
    run_id: str,
    user_id: str,
    role: str,
    department: Optional[str],
    is_department_head: bool,
) -> dict[str, Any]:
    _ensure_review_access(
        conn,
        run_id=run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
    )
    row = fetch_one(
        conn,
        """
        SELECT
          rr.run_id,
          rr.case_id,
          rr.review_types_json,
          rr.runner_scope,
          rr.primary_skill_id,
          rr.status AS run_status,
          rr.final_outcome,
          rr.error_text AS run_error_text,
          rr.warning_text,
          rr.started_at AS run_started_at,
          rr.ended_at AS run_ended_at,
          rr.cancel_requested_at,
          rr.duration_ms,
          rr.created_at AS run_created_at,
          rr.owner_user_id,
          rr.visibility_scope,
          rr.department_id,
          rr.selected_skills_json,
          rr.skill_snapshot_json,
          rr.trace_json,
          rc.case_name,
          rc.patient_id_masked,
          rc.source_type,
          rc.visit_date,
          rc.case_status,
          rc.case_version,
          qr.qc_run_id,
          qr.qc_run_id AS case_skill_run_id,
          qr.skill_id AS qc_skill_id,
          qr.capability_type AS qc_capability_type,
          qr.status AS qc_status,
          qr.sequence_no AS qc_sequence_no,
          qr.attempt_no AS qc_attempt_no,
          qr.source_file_id AS qc_source_file_id,
          qr.execution_path,
          qr.started_at AS qc_started_at,
          qr.completed_at AS qc_completed_at,
          qr.error_text AS qc_error_text
        FROM review_runs rr
        LEFT JOIN review_cases rc ON rc.case_id = rr.case_id
        LEFT JOIN LATERAL (
          SELECT *
            FROM qc_run
           WHERE review_run_id = rr.run_id
             AND COALESCE(is_active, TRUE) IS TRUE
           ORDER BY
             CASE
               WHEN rr.primary_skill_id IS NOT NULL
                AND skill_id = rr.primary_skill_id THEN 0
               ELSE 1
             END,
             sequence_no ASC,
             attempt_no ASC,
             qc_run_id ASC
           LIMIT 1
        ) qr ON TRUE
        WHERE rr.run_id = %s
        LIMIT 1
        """,
        (run_id,),
    )
    if not row:
        raise CaseProcessingInspectorError(404, "run_not_found")
    return row


def _can_view_raw_phi(run: dict[str, Any], *, user_id: str, role: str) -> bool:
    if role == "admin":
        return True
    owner = str(run.get("owner_user_id") or "").strip()
    if owner in SYSTEM_OWNERS:
        return False
    return bool(owner and owner == user_id)


def _require_raw_phi(run: dict[str, Any], *, user_id: str, role: str) -> None:
    if not _can_view_raw_phi(run, user_id=user_id, role=role):
        raise CaseProcessingInspectorError(403, "raw_phi_access_denied")


def _record_access(
    conn: Any,
    *,
    run_id: str,
    user_id: str,
    client_ip: str | None,
    user_agent: str | None,
    access_type: str,
    source_kind: str = "case",
    source_id: str | None = None,
    source_chunk_id: str | None = None,
    requested_page_no: int | None = None,
    evidence_id: str | None = None,
) -> None:
    record_review_document_access(
        conn,
        run_id=run_id,
        user_id=user_id,
        client_ip=client_ip,
        user_agent=user_agent,
        evidence_id=evidence_id,
        source_kind=source_kind,
        source_id=source_id or run_id,
        source_chunk_id=source_chunk_id,
        requested_page_no=requested_page_no,
        access_type=access_type,  # type: ignore[arg-type]
    )


def _list_case_files(conn: Any, *, case_id: str) -> list[dict[str, Any]]:
    return fetch_all(
        conn,
        """
        SELECT
          rcf.case_file_id,
          rcf.file_order,
          rcf.created_at AS bound_at,
          f.file_id,
          f.original_name,
          f.file_size_bytes,
          f.file_sha256,
          f.storage_status,
          f.created_at AS uploaded_at,
          sf.source_file_id,
          sf.display_name,
          sf.mime_type,
          sf.page_count,
          COUNT(pp.pdf_page_id)::int AS parsed_page_count
        FROM review_case_files rcf
        JOIN files f ON f.file_id = rcf.file_id
        LEFT JOIN source_file sf ON sf.storage_file_id = f.file_id
        LEFT JOIN pdf_page pp ON pp.source_file_id = sf.source_file_id
        WHERE rcf.case_id = %s
        GROUP BY rcf.case_file_id, rcf.file_order, rcf.created_at,
                 f.file_id, f.original_name, f.file_size_bytes, f.file_sha256,
                 f.storage_status, f.created_at, sf.source_file_id, sf.display_name,
                 sf.mime_type, sf.page_count
        ORDER BY COALESCE(rcf.file_order, 9999), rcf.created_at ASC, f.file_id ASC
        """,
        (case_id,),
    )


def _primary_case_file_id(conn: Any, *, case_id: str) -> str | None:
    row = fetch_one(
        conn,
        """
        SELECT f.file_id
          FROM review_case_files rcf
          JOIN files f ON f.file_id = rcf.file_id
         WHERE rcf.case_id = %s
         ORDER BY COALESCE(rcf.file_order, 9999), rcf.created_at ASC, f.file_id ASC
         LIMIT 1
        """,
        (case_id,),
    )
    return str((row or {}).get("file_id") or "").strip() or None


def _count_case_chunks(conn: Any, *, run_id: str, case_id: str, case_version: int) -> int:
    table = get_retrieval_chunks_table()
    try:
        row = fetch_one(
            conn,
            f"""
            SELECT COUNT(1)::int AS count
              FROM {table}
             WHERE source_scope = 'case'
               AND run_id = %s
            """,
            (run_id,),
        )
    except Exception:
        logger.warning("case_processing_chunk_count_failed", extra={"run_id": run_id}, exc_info=True)
        return 0
    return int((row or {}).get("count") or 0)


def _count_table(conn: Any, query: str, params: tuple[Any, ...]) -> int:
    row = fetch_one(conn, query, params)
    return int((row or {}).get("count") or 0)


def _tab_status_for_count(*, count: int, run_status: str, empty_terminal: str = "ready_empty") -> str:
    if count > 0:
        return "ready"
    if _is_active(run_status):
        return "pending"
    return empty_terminal


def get_case_processing_summary(
    conn: Any,
    run_id: str,
    *,
    user_id: str,
    role: str,
    department: Optional[str],
    is_department_head: bool,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    run = _load_run_context(
        conn,
        run_id=run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
    )
    files = _list_case_files(conn, case_id=str(run.get("case_id") or ""))
    _record_access(
        conn,
        run_id=run_id,
        user_id=user_id,
        client_ip=client_ip,
        user_agent=user_agent,
        access_type="case_processing_summary",
        source_kind="case",
        source_id=str((files[0] if files else {}).get("file_id") or run_id),
    )
    page_count = sum(int(row.get("parsed_page_count") or 0) for row in files)
    case_id = str(run.get("case_id") or "")
    case_version = int(run.get("case_version") or 1)
    chunk_count = _count_case_chunks(conn, run_id=run_id, case_id=case_id, case_version=case_version)
    findings_count = _count_table(conn, "SELECT COUNT(1)::int AS count FROM findings WHERE run_id = %s", (run_id,))
    evidence_count = _count_table(
        conn,
        """
        SELECT COUNT(1)::int AS count
          FROM evidence_links ev
          JOIN findings f ON f.finding_id = ev.finding_id
         WHERE f.run_id = %s
        """,
        (run_id,),
    )
    audit_count = _count_table(conn, "SELECT COUNT(1)::int AS count FROM audit_runs WHERE run_id = %s", (run_id,))

    structured = fetch_one(
        conn,
        """
        SELECT source_run_id, structured_status, error_text, updated_at
          FROM case_structured_facts
         WHERE case_id = %s
         LIMIT 1
        """,
        (case_id,),
    )
    if structured:
        structured_status = _normalize_status(str(structured.get("structured_status") or ""), active_fallback="pending")
    else:
        structured_status = "pending" if _is_active(run.get("run_status")) else "ready_empty"

    section_schema_hash, skill_version = _section_schema_hash_for_run(conn, run)
    document_sections_status = "not_applicable"
    document_sections_count = 0
    section_row: dict[str, Any] | None = None
    diagnostic_rows: list[dict[str, Any]] = []
    if section_schema_hash:
        section_row = fetch_one(
            conn,
            """
            SELECT section_status, source_run_id, sections_json, error_text, updated_at
              FROM case_document_sections
             WHERE case_id = %s
               AND section_schema_hash = %s
               AND source_run_id = %s
             LIMIT 1
            """,
            (case_id, section_schema_hash, run_id),
        )
        if section_row:
            document_sections_status = _normalize_status(
                str(section_row.get("section_status") or ""),
                active_fallback="pending",
            )
            if document_sections_status == "ready":
                bundle = loads_json(section_row.get("sections_json"), {})
                document_sections_count = len(_extract_document_sections(bundle))
        else:
            diagnostic_rows = fetch_all(
                conn,
                """
                SELECT section_schema_hash, source_run_id, section_status, updated_at
                  FROM case_document_sections
                 WHERE case_id = %s
                 ORDER BY updated_at DESC
                 LIMIT 8
                """,
                (case_id,),
            )
            document_sections_status = "pending" if _is_active(run.get("run_status")) else "ready_empty"

    chart_documents = _count_table(
        conn,
        """
        SELECT COUNT(DISTINCT cd.chart_document_id)::int AS count
          FROM chart_document cd
          JOIN source_file sf ON sf.source_file_id = cd.source_file_id
          JOIN review_case_files rcf ON rcf.file_id = sf.storage_file_id
         WHERE rcf.case_id = %s
        """,
        (case_id,),
    )
    chart_sections = _count_table(
        conn,
        """
        SELECT COUNT(DISTINCT cs.chart_section_id)::int AS count
          FROM chart_section cs
          JOIN chart_document cd ON cd.chart_document_id = cs.chart_document_id
          JOIN source_file sf ON sf.source_file_id = cd.source_file_id
          JOIN review_case_files rcf ON rcf.file_id = sf.storage_file_id
         WHERE rcf.case_id = %s
        """,
        (case_id,),
    )
    capability_type = (
        str(run.get("qc_capability_type") or "")
        or str((skill_version or {}).get("capability_type") or "")
        or str(_selected_skill_snapshot(run).get("capability_type") or "")
        or None
    )
    payload = {
        "run": {
            "run_id": run_id,
            "status": run.get("run_status"),
            "final_outcome": run.get("final_outcome"),
            "cancel_requested_at": run.get("cancel_requested_at"),
            "created_at": run.get("run_created_at"),
            "started_at": run.get("run_started_at"),
            "ended_at": run.get("run_ended_at"),
            "duration_ms": run.get("duration_ms"),
            "execution_path": run.get("execution_path"),
            "case_skill_run_id": run.get("case_skill_run_id"),
            "qc_run_id": run.get("qc_run_id"),
            "qc_status": run.get("qc_status"),
            "owner_user_id": run.get("owner_user_id"),
            "can_view_raw_phi": _can_view_raw_phi(run, user_id=user_id, role=role),
        },
        "case": {
            "case_id": run.get("case_id"),
            "case_name": run.get("case_name"),
            "patient_id_masked": run.get("patient_id_masked"),
            "case_version": run.get("case_version"),
            "visit_date": run.get("visit_date"),
        },
        "skill": {
            "skill_id": run.get("qc_skill_id") or (skill_version or {}).get("skill_id") or _selected_skill_snapshot(run).get("skill_id"),
            "skill_name": (skill_version or {}).get("skill_name") or _selected_skill_snapshot(run).get("skill_name"),
            "skill_code": (skill_version or {}).get("skill_code") or _selected_skill_snapshot(run).get("skill_code"),
            "skill_version_id": (skill_version or {}).get("skill_version_id") or _selected_skill_snapshot(run).get("skill_version_id"),
            "version_label": (skill_version or {}).get("version_label") or _selected_skill_snapshot(run).get("version_label"),
            "capability_type": capability_type,
            "skill_missing": skill_version is None or bool((skill_version or {}).get("snapshot_fallback")),
            "snapshot_fallback": bool((skill_version or {}).get("snapshot_fallback")),
        },
        "files": [
            {
                "file_id": row.get("file_id"),
                "source_file_id": row.get("source_file_id"),
                "original_name": row.get("original_name"),
                "file_size_bytes": row.get("file_size_bytes"),
                "file_sha256": row.get("file_sha256"),
                "storage_status": row.get("storage_status"),
                "page_count": row.get("page_count"),
                "parsed_page_count": row.get("parsed_page_count"),
            }
            for row in files
        ],
        "tabs": {
            "files": {"status": _tab_status_for_count(count=len(files), run_status=str(run.get("run_status") or "")), "count": len(files)},
            "pages": {"status": _tab_status_for_count(count=page_count, run_status=str(run.get("run_status") or "")), "count": page_count},
            "chunks": {"status": _tab_status_for_count(count=chunk_count, run_status=str(run.get("run_status") or "")), "count": chunk_count},
            "structured_facts": {
                "status": structured_status,
                "source_run_id": (structured or {}).get("source_run_id"),
                "is_current_run_source": bool(structured and structured.get("source_run_id") == run_id),
                "error_text": (structured or {}).get("error_text"),
                "updated_at": (structured or {}).get("updated_at"),
            },
            "document_sections": {
                "status": document_sections_status,
                "count": document_sections_count,
                "section_schema_hash": section_schema_hash,
                "source_run_id": (section_row or {}).get("source_run_id"),
                "diagnostic_rows": diagnostic_rows,
                "error_text": (section_row or {}).get("error_text"),
                "updated_at": (section_row or {}).get("updated_at"),
            },
            "chart_assets": {
                "status": "ready" if chart_documents or chart_sections else ("not_applicable" if capability_type != "chart_qc" else _tab_status_for_count(count=0, run_status=str(run.get("run_status") or ""))),
                "documents": chart_documents,
                "sections": chart_sections,
            },
            "evidence": {
                "status": _tab_status_for_count(count=findings_count, run_status=str(run.get("run_status") or ""), empty_terminal="ready_empty"),
                "findings": findings_count,
                "evidence_links": evidence_count,
            },
            "audit": {
                "status": _tab_status_for_count(count=audit_count, run_status=str(run.get("run_status") or ""), empty_terminal="not_started"),
                "events": _count_table(conn, "SELECT COUNT(1)::int AS count FROM review_run_events WHERE run_id = %s", (run_id,)),
                "audit_runs": audit_count,
            },
        },
        "refresh": {
            "mode": "manual",
            "run_status": run.get("run_status"),
            "is_terminal": _is_terminal(run.get("run_status")),
        },
    }
    _log_access(endpoint="summary", run_id=run_id, tab="summary", status="ok", started_at=started, payload=payload)
    return payload


def get_case_processing_pages(
    conn: Any,
    run_id: str,
    *,
    user_id: str,
    role: str,
    department: Optional[str],
    is_department_head: bool,
    file_id: str | None = None,
    page: int = 1,
    page_size: int = 20,
    q: str | None = None,
    compare_raw_ocr: bool = False,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    run = _load_run_context(
        conn,
        run_id=run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
    )
    _require_raw_phi(run, user_id=user_id, role=role)
    safe_page, safe_page_size, offset = _page_bounds(page, page_size)
    files = _list_case_files(conn, case_id=str(run.get("case_id") or ""))
    source_file_ids = [str(row.get("source_file_id") or "") for row in files if row.get("source_file_id")]
    if file_id:
        source_file_ids = [
            str(row.get("source_file_id") or "")
            for row in files
            if str(row.get("file_id") or "") == file_id or str(row.get("source_file_id") or "") == file_id
        ]
    source_file_ids = [item for item in source_file_ids if item]
    selected_file_ids = [
        str(row.get("file_id") or "")
        for row in files
        if row.get("file_id")
        and (
            not source_file_ids
            or str(row.get("source_file_id") or "") in source_file_ids
            or str(row.get("file_id") or "") == str(file_id or "")
        )
    ]
    if not source_file_ids:
        payload = {
            "status": "not_started" if not files else ("pending" if _is_active(run.get("run_status")) else "ready_empty"),
            "items": [],
            "total": 0,
            "page": safe_page,
            "page_size": safe_page_size,
            "files": files,
        }
        _log_access(endpoint="pages", run_id=run_id, tab="pages", status="empty", started_at=started, payload=payload)
        return payload

    q_text = str(q or "").strip()
    where = ["pp.source_file_id = ANY(%s)"]
    params: list[Any] = [source_file_ids]
    if q_text:
        where.append("(COALESCE(pp.raw_text, '') ILIKE %s OR COALESCE(pp.ocr_text, '') ILIKE %s)")
        like = f"%{q_text}%"
        params.extend([like, like])
    where_sql = " AND ".join(where)
    total = _count_table(conn, f"SELECT COUNT(1)::int AS count FROM pdf_page pp WHERE {where_sql}", tuple(params))
    rows = fetch_all(
        conn,
        f"""
        SELECT
          pp.pdf_page_id,
          pp.source_file_id,
          pp.page_number,
          pp.text_source,
          LENGTH(COALESCE(pp.raw_text, ''))::int AS raw_text_len,
          LENGTH(COALESCE(pp.ocr_text, ''))::int AS ocr_text_len,
          CASE
            WHEN lower(COALESCE(pp.text_source, '')) LIKE '%%ocr%%'
              THEN COALESCE(pp.ocr_text, pp.raw_text, '')
            ELSE COALESCE(pp.raw_text, pp.ocr_text, '')
          END AS main_text,
          pp.raw_text,
          pp.ocr_text,
          sf.storage_file_id AS file_id,
          sf.display_name
        FROM pdf_page pp
        JOIN source_file sf ON sf.source_file_id = pp.source_file_id
        WHERE {where_sql}
        ORDER BY pp.source_file_id ASC, pp.page_number ASC
        LIMIT %s OFFSET %s
        """,
        tuple([*params, safe_page_size, offset]),
    )
    access_type = "page_text_compare" if compare_raw_ocr else "page_text"
    first_page_no = int(rows[0].get("page_number") or 0) if rows else None
    first_file_id = (
        (rows[0].get("file_id") if rows else None)
        or (selected_file_ids[0] if selected_file_ids else None)
        or source_file_ids[0]
    )
    _record_access(
        conn,
        run_id=run_id,
        user_id=user_id,
        client_ip=client_ip,
        user_agent=user_agent,
        access_type=access_type,
        source_kind="case",
        source_id=str(first_file_id),
        requested_page_no=first_page_no,
    )
    items: list[dict[str, Any]] = []
    for row in rows:
        item = {
            "pdf_page_id": row.get("pdf_page_id"),
            "file_id": row.get("file_id"),
            "source_file_id": row.get("source_file_id"),
            "display_name": row.get("display_name"),
            "page_number": row.get("page_number"),
            "text_source": row.get("text_source"),
            "raw_text_len": row.get("raw_text_len"),
            "ocr_text_len": row.get("ocr_text_len"),
            "main_text": row.get("main_text") or "",
        }
        if compare_raw_ocr:
            item["raw_text"] = row.get("raw_text") or ""
            item["ocr_text"] = row.get("ocr_text") or ""
        items.append(item)
    payload = {
        "status": _tab_status_for_count(count=total, run_status=str(run.get("run_status") or "")),
        "items": items,
        "total": total,
        "page": safe_page,
        "page_size": safe_page_size,
        "compare_raw_ocr": compare_raw_ocr,
    }
    _log_access(endpoint="pages", run_id=run_id, tab="pages", status="ok", started_at=started, payload=payload)
    return payload


def get_case_processing_document_sections(
    conn: Any,
    run_id: str,
    *,
    user_id: str,
    role: str,
    department: Optional[str],
    is_department_head: bool,
    section_type: str | None = None,
    page: int = 1,
    page_size: int = 20,
    q: str | None = None,
    include_text: bool = False,
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    run = _load_run_context(
        conn,
        run_id=run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
    )
    if include_text:
        _require_raw_phi(run, user_id=user_id, role=role)
    safe_page, safe_page_size, offset = _page_bounds(page, page_size)
    section_schema_hash, _skill_version = _section_schema_hash_for_run(conn, run)
    case_id = str(run.get("case_id") or "")
    if not section_schema_hash:
        payload = {
            "status": "not_applicable",
            "items": [],
            "total": 0,
            "page": safe_page,
            "page_size": safe_page_size,
            "section_schema_hash": None,
            "diagnostic_rows": [],
            "message": "当前 skill 未配置 section schema，文书分段不适用。",
        }
        _log_access(endpoint="document-sections", run_id=run_id, tab="sections", status="not_applicable", started_at=started, payload=payload)
        return payload
    row = fetch_one(
        conn,
        """
        SELECT case_id, section_schema_hash, case_version, sections_json,
               scan_summary_json, source_run_id, section_status, error_text,
               created_at, updated_at
          FROM case_document_sections
         WHERE case_id = %s
           AND section_schema_hash = %s
           AND source_run_id = %s
         LIMIT 1
        """,
        (case_id, section_schema_hash, run_id),
    )
    diagnostics = fetch_all(
        conn,
        """
        SELECT section_schema_hash, source_run_id, section_status, updated_at
          FROM case_document_sections
         WHERE case_id = %s
         ORDER BY updated_at DESC
         LIMIT 8
        """,
        (case_id,),
    )
    if not row:
        payload = {
            "status": "pending" if _is_active(run.get("run_status")) else "ready_empty",
            "items": [],
            "total": 0,
            "page": safe_page,
            "page_size": safe_page_size,
            "section_schema_hash": section_schema_hash,
            "diagnostic_rows": diagnostics,
            "message": "本 run/schema 未生成文书分段。",
        }
        _log_access(endpoint="document-sections", run_id=run_id, tab="sections", status="empty", started_at=started, payload=payload)
        return payload
    status = _normalize_status(str(row.get("section_status") or ""), active_fallback="pending")
    if status == "failed":
        payload = {
            "status": "failed",
            "items": [],
            "total": 0,
            "page": safe_page,
            "page_size": safe_page_size,
            "section_schema_hash": section_schema_hash,
            "source_run_id": row.get("source_run_id"),
            "diagnostic_rows": diagnostics,
            "error_text": row.get("error_text"),
        }
        _log_access(endpoint="document-sections", run_id=run_id, tab="sections", status="failed", started_at=started, payload=payload)
        return payload
    bundle_raw = loads_json(row.get("sections_json"), {})
    sections = _extract_document_sections(bundle_raw)
    normalized_q = str(q or "").strip().lower()
    normalized_section_type = str(section_type or "").strip()
    filtered: list[dict[str, Any]] = []
    for idx, raw in enumerate(sections):
        if not isinstance(raw, dict):
            continue
        item_section_type = str(raw.get("section_type") or "")
        if normalized_section_type and item_section_type != normalized_section_type:
            continue
        haystack = " ".join(
            str(raw.get(key) or "")
            for key in ("section_type", "instance_name", "text", "evidence")
        ).lower()
        if normalized_q and normalized_q not in haystack:
            continue
        text = str(raw.get("text") or "")
        shaped = {
            "index": idx,
            "section_type": item_section_type,
            "instance_name": raw.get("instance_name"),
            "checklist_category": raw.get("checklist_category"),
            "semantic_roles": raw.get("semantic_roles") or [],
            "pages": raw.get("pages") or [],
            "char_count": raw.get("char_count") if raw.get("char_count") is not None else len(text),
            "text_preview": _text_preview(text or raw.get("text_preview") or raw.get("instance_name") or raw.get("evidence")),
            "evidence": raw.get("evidence"),
        }
        if include_text:
            shaped["text"] = text
        filtered.append(shaped)
    page_items = filtered[offset:offset + safe_page_size]
    if include_text or page_items:
        primary_file_id = _primary_case_file_id(conn, case_id=case_id)
        _record_access(
            conn,
            run_id=run_id,
            user_id=user_id,
            client_ip=client_ip,
            user_agent=user_agent,
            access_type="section_inspect",
            source_kind="case",
            source_id=primary_file_id or case_id,
            source_chunk_id=f"{case_id}:{section_schema_hash}",
        )
    payload = {
        "status": "ready" if filtered else "ready_empty",
        "items": page_items,
        "total": len(filtered),
        "page": safe_page,
        "page_size": safe_page_size,
        "section_schema_hash": section_schema_hash,
        "source_run_id": row.get("source_run_id"),
        "is_current_run_source": row.get("source_run_id") == run_id,
        "scan_summary": loads_json(row.get("scan_summary_json"), None),
        "diagnostic_rows": diagnostics,
        "include_text": include_text,
    }
    _log_access(endpoint="document-sections", run_id=run_id, tab="sections", status="ok", started_at=started, payload=payload)
    return payload


def get_case_processing_structured_facts(
    conn: Any,
    run_id: str,
    *,
    user_id: str,
    role: str,
    department: Optional[str],
    is_department_head: bool,
    mode: Literal["summary", "full"] = "summary",
    client_ip: str | None = None,
    user_agent: str | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    run = _load_run_context(
        conn,
        run_id=run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
    )
    full = mode == "full"
    if full:
        _require_raw_phi(run, user_id=user_id, role=role)
    row = fetch_one(
        conn,
        """
        SELECT case_id, case_version, patient_facts_json, clinical_facts_json,
               source_run_id, structured_status, error_text, created_at, updated_at
          FROM case_structured_facts
         WHERE case_id = %s
         LIMIT 1
        """,
        (str(run.get("case_id") or ""),),
    )
    if not row:
        payload = {
            "status": "pending" if _is_active(run.get("run_status")) else "ready_empty",
            "mode": mode,
            "source_run_id": None,
            "is_current_run_source": False,
            "patient_facts_summary": {"type": "missing", "count": 0},
            "clinical_facts_summary": {"type": "missing", "count": 0},
            "pharmacy_core_summary": {"status": "missing"},
        }
        _log_access(endpoint="structured-facts", run_id=run_id, tab="facts", status="empty", started_at=started, payload=payload)
        return payload
    status = _normalize_status(str(row.get("structured_status") or ""), active_fallback="pending")
    patient_facts = loads_json(row.get("patient_facts_json"), None)
    clinical_facts = loads_json(row.get("clinical_facts_json"), None)
    grounded_fact_set = (
        patient_facts.get("grounded_fact_set")
        if isinstance(patient_facts, dict) and isinstance(patient_facts.get("grounded_fact_set"), dict)
        else None
    )
    grounded_facts = (
        grounded_fact_set.get("facts")
        if isinstance(grounded_fact_set, dict) and isinstance(grounded_fact_set.get("facts"), list)
        else []
    )
    grounded_fact_summary = None
    if grounded_fact_set is not None:
        status_counts: dict[str, int] = {}
        for fact in grounded_facts:
            if not isinstance(fact, dict):
                continue
            fact_status = str(fact.get("status") or "unknown")
            status_counts[fact_status] = status_counts.get(fact_status, 0) + 1
        grounded_fact_summary = {
            "schema_version": grounded_fact_set.get("schema_version"),
            "coverage": grounded_fact_set.get("coverage"),
            "fact_count": len(grounded_facts),
            "status_counts": status_counts,
        }
    payload = {
        "status": status,
        "mode": mode,
        "case_id": row.get("case_id"),
        "case_version": row.get("case_version"),
        "source_run_id": row.get("source_run_id"),
        "is_current_run_source": row.get("source_run_id") == run_id,
        "warning": None if row.get("source_run_id") == run_id else "这些结构化事实来自后续/其他 run，不保证等同于当前 run 执行时使用的事实。",
        "structured_status": row.get("structured_status"),
        "error_text": row.get("error_text"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
        "patient_facts_summary": _safe_json_summary(patient_facts),
        "clinical_facts_summary": _safe_json_summary(clinical_facts),
        "pharmacy_core_summary": _pharmacy_core_summary(patient_facts),
        "extraction_engine": (
            str(patient_facts.get("extraction_engine") or "current")
            if isinstance(patient_facts, dict)
            else "current"
        ),
        "grounded_fact_summary": grounded_fact_summary,
    }
    if full:
        primary_file_id = _primary_case_file_id(conn, case_id=str(row.get("case_id") or run.get("case_id") or ""))
        _record_access(
            conn,
            run_id=run_id,
            user_id=user_id,
            client_ip=client_ip,
            user_agent=user_agent,
            access_type="structured_facts_full",
            source_kind="case",
            source_id=primary_file_id or str(row.get("case_id") or run_id),
            source_chunk_id=str(row.get("case_id") or "") or None,
        )
        payload["patient_facts"] = patient_facts
        payload["clinical_facts"] = clinical_facts
        payload["grounded_fact_set"] = grounded_fact_set
    _log_access(endpoint="structured-facts", run_id=run_id, tab="facts", status="ok", started_at=started, payload=payload)
    return payload


def _evidence_scope_clause(source_scope: str | None) -> tuple[str, list[Any]]:
    normalized = str(source_scope or "").strip().lower()
    if normalized == "case":
        return (
            "AND (ev.source_scope = 'case' OR ev.source_kind IN ('case', 'chart', 'chart_document', 'chart_section', 'table_cell'))",
            [],
        )
    if normalized == "kb":
        return "AND (ev.source_scope = 'kb' OR ev.source_kind = 'kb')", []
    return "", []


def get_case_processing_evidence(
    conn: Any,
    run_id: str,
    *,
    user_id: str,
    role: str,
    department: Optional[str],
    is_department_head: bool,
    finding_id: str | None = None,
    source_scope: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    started = time.perf_counter()
    run = _load_run_context(
        conn,
        run_id=run_id,
        user_id=user_id,
        role=role,
        department=department,
        is_department_head=is_department_head,
    )
    safe_page, safe_page_size, offset = _page_bounds(page, page_size)
    scope_sql, scope_params = _evidence_scope_clause(source_scope)
    where = ["f.run_id = %s"]
    params: list[Any] = [run_id]
    if finding_id:
        where.append("f.finding_id = %s")
        params.append(finding_id)
    if scope_sql:
        where.append(
            f"""
            EXISTS (
              SELECT 1
                FROM evidence_links ev
               WHERE ev.finding_id = f.finding_id
                 {scope_sql}
            )
            """
        )
        params.extend(scope_params)
    where_sql = " AND ".join(where)
    total = _count_table(conn, f"SELECT COUNT(1)::int AS count FROM findings f WHERE {where_sql}", tuple(params))
    findings = fetch_all(
        conn,
        f"""
        SELECT f.finding_id, f.finding_type, f.risk_level, f.reasoning_path,
               f.recommendation, f.confidence_score, f.blocked, f.case_skill_run_id,
               f.capability_type, f.source, f.evidence_status, f.severity,
               f.title, f.payload_json, f.created_at
          FROM findings f
         WHERE {where_sql}
         ORDER BY
           CASE f.severity
             WHEN 'critical' THEN 1
             WHEN 'high' THEN 2
             WHEN 'medium' THEN 3
             WHEN 'low' THEN 4
             ELSE 99
           END,
           f.created_at ASC
         LIMIT %s OFFSET %s
        """,
        tuple([*params, safe_page_size, offset]),
    )
    finding_ids = [str(row.get("finding_id") or "") for row in findings if row.get("finding_id")]
    evidence_by_finding: dict[str, list[dict[str, Any]]] = {fid: [] for fid in finding_ids}
    if finding_ids:
        ev_where = ["ev.finding_id = ANY(%s)"]
        ev_params: list[Any] = [finding_ids]
        ev_scope_sql, ev_scope_params = _evidence_scope_clause(source_scope)
        if ev_scope_sql:
            ev_where.append(ev_scope_sql.removeprefix("AND "))
            ev_params.extend(ev_scope_params)
        evidence_rows = fetch_all(
            conn,
            f"""
            SELECT ev.evidence_id, ev.finding_id, ev.doc_title, ev.doc_version,
                   ev.page_no, ev.paragraph_id, ev.quote_text, ev.source_scope,
                   ev.source_kind, ev.source_subkind, ev.source_id, ev.source_chunk_id,
                   -- D11: the inspector links straight into evidence preview, so
                   -- it has to hand over the parse version the row was anchored
                   -- to rather than letting the preview re-resolve "active".
                   ev.source_parse_run_id,
                   ev.chart_document_id, ev.chart_section_id, ev.kb_chunk_id,
                   ev.anchor_owner_kind, ev.anchor_owner_id, ev.retrieval_score,
                   ev.is_cross_domain, ev.provenance_json, ev.created_at
              FROM evidence_links ev
             WHERE {" AND ".join(ev_where)}
             ORDER BY ev.finding_id, ev.page_no NULLS LAST, ev.created_at ASC
            """,
            tuple(ev_params),
        )
        for row in evidence_rows:
            source_kind = str(row.get("source_kind") or row.get("source_scope") or "").strip()
            source_id = str(row.get("source_id") or "").strip()
            evidence_id = str(row.get("evidence_id") or "")
            item = dict(row)
            item["document_source_meta_url"] = (
                f"/api/v1/skill-runs/{run_id}/document-sources/{source_kind}/{source_id}/meta"
                if source_kind in {"kb", "case", "table_cell"} and source_id
                else None
            )
            item["document_source_download_url"] = (
                f"/api/v1/skill-runs/{run_id}/document-sources/{source_kind}/{source_id}/download"
                if source_kind in {"kb", "case"} and source_id
                else None
            )
            item["kb_chunk_preview_url"] = (
                f"/api/v1/skill-runs/{run_id}/evidence-links/{evidence_id}/kb-chunk-preview"
                if source_kind == "kb" and evidence_id
                else None
            )
            evidence_by_finding.setdefault(str(row.get("finding_id") or ""), []).append(item)
    items: list[dict[str, Any]] = []
    for row in findings:
        item = dict(row)
        item["blocked"] = bool(item.get("blocked"))
        item["payload"] = loads_json(item.pop("payload_json", None), {})
        item["evidence"] = evidence_by_finding.get(str(row.get("finding_id") or ""), [])
        items.append(item)
    payload = {
        "status": _tab_status_for_count(count=total, run_status=str(run.get("run_status") or "")),
        "items": items,
        "total": total,
        "page": safe_page,
        "page_size": safe_page_size,
        "source_scope": source_scope,
        "finding_id": finding_id,
    }
    _log_access(endpoint="evidence", run_id=run_id, tab="evidence", status="ok", started_at=started, payload=payload)
    return payload
