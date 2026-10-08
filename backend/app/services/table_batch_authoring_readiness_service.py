from __future__ import annotations

import hashlib
import uuid
from typing import Any

from app.core.database import dumps_json, execute, fetch_all, fetch_one, loads_json, utc_now_iso
from app.graph.profile_router import run_engine_workflow
from app.schemas.auth import CurrentUser
from app.services.review_service import _build_workflow_state, _resolve_selected_skill_snapshots


_TABLE_BATCH_RUNTIME_ADAPTER = "clinical_table_batch"
_TABLE_BATCH_REPORT_SCHEMA_VERSION = "table_batch_report_v2"


def _as_record(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        parsed = loads_json(value, {})
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _as_records(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def is_package_backed_table_batch_version(version: dict[str, Any] | None) -> bool:
    if not version:
        return False
    return (
        str(version.get("runtime_adapter") or "").strip() == _TABLE_BATCH_RUNTIME_ADAPTER
        and bool(str(version.get("package_id") or "").strip())
    )


def table_batch_readiness_summary(conn: Any, version: dict[str, Any] | None) -> dict[str, Any] | None:
    if not is_package_backed_table_batch_version(version):
        return None

    run_id = str((version or {}).get("last_dryrun_run_id") or "").strip()
    dryrun: dict[str, Any] | None = None
    if run_id:
        dryrun = fetch_one(
            conn,
            """
            SELECT run_id, skill_version_id, method_compile_hash, fixture_set_hash,
                   dryrun_status, approved_at, approved_by, updated_at
              FROM method_dryrun_runs
             WHERE run_id = %s
            """,
            (run_id,),
        )

    method_compile_hash = str((version or {}).get("method_compile_hash") or "").strip()
    dryrun_approved = bool(
        dryrun
        and str(dryrun.get("skill_version_id") or "") == str((version or {}).get("skill_version_id") or "")
        and str(dryrun.get("method_compile_hash") or "") == method_compile_hash
        and str(dryrun.get("dryrun_status") or "") == "approved"
        and dryrun.get("approved_at")
        and str(dryrun.get("fixture_set_hash") or "").strip()
    )
    return {
        "kind": "table_batch_method_dryrun",
        "required": True,
        "approved": dryrun_approved,
        "run_id": run_id or None,
        "status": str((dryrun or {}).get("dryrun_status") or "not_run"),
        "approved_at": (dryrun or {}).get("approved_at"),
        "fixture_set_hash": str((dryrun or {}).get("fixture_set_hash") or ""),
        "method_compile_hash": method_compile_hash,
    }


def get_table_batch_authoring_readiness_report(
    conn: Any,
    *,
    skill_id: str,
    run_id: str,
) -> dict[str, Any]:
    run = fetch_one(
        conn,
        """
        SELECT run_id, status, error_text, result_schema_version, analysis_result_json,
               created_at, ended_at
          FROM review_runs
         WHERE run_id = %s
           AND primary_skill_id = %s
           AND run_purpose = 'authoring_dryrun'
        """,
        (run_id, skill_id),
    )
    if not run:
        raise ValueError("table_batch_dryrun_not_found")

    analysis = _as_record(run.get("analysis_result_json"))
    report = _as_record(analysis.get("table_batch_report"))
    if str(run.get("result_schema_version") or "") != _TABLE_BATCH_REPORT_SCHEMA_VERSION:
        raise ValueError("table_batch_readiness_report_schema_mismatch")
    if str(report.get("schema_version") or "") != "v2":
        raise ValueError("table_batch_readiness_report_missing")

    dryrun = fetch_one(
        conn,
        """
        SELECT run_id, skill_version_id, method_compile_hash, fixture_set_hash,
               dryrun_status, approved_at, approved_by, updated_at
          FROM method_dryrun_runs
         WHERE run_id = %s
        """,
        (run_id,),
    ) or {}
    return {
        "run_id": str(run.get("run_id") or ""),
        "status": str(run.get("status") or ""),
        "error_text": str(run.get("error_text") or ""),
        "result_schema_version": str(run.get("result_schema_version") or ""),
        "created_at": run.get("created_at"),
        "ended_at": run.get("ended_at"),
        "dryrun_status": str(dryrun.get("dryrun_status") or ""),
        "approved_at": dryrun.get("approved_at"),
        "fixture_set_hash": str(dryrun.get("fixture_set_hash") or ""),
        "summary": _as_record(report.get("summary")),
        "human_facing_views": _as_record(report.get("human_facing_views")),
        "report": report,
    }


def _bound_reference_doc_ids(conn: Any, skill_id: str) -> list[str]:
    return [row["doc_id"] for row in _bound_reference_docs(conn, skill_id)]


def _bound_reference_docs(conn: Any, skill_id: str) -> list[dict[str, Any]]:
    """Bound reference documents plus their structure-capability warnings.

    D14: `index_status='success'` stays the readiness judgement — a document
    whose OCR degraded is still readable body text. But a *table* authoring task
    depends on structure, and `ready_with_warnings` explicitly means the table
    structure was never verified, so that has to be visible to the caller
    instead of being flattened into "indexed".
    """
    rows = fetch_all(
        conn,
        """
        SELECT d.doc_id, d.availability_state, d.ingest_warning_codes_json
          FROM skill_kb_bindings skb
          JOIN kb_documents d ON d.doc_id = skb.doc_id
         WHERE skb.skill_id = %s
           AND skb.enabled IS TRUE
           AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
           AND d.index_status = 'success'
        ORDER BY skb.priority DESC, skb.created_at DESC
        """,
        (skill_id,),
    )
    docs: list[dict[str, Any]] = []
    for row in rows:
        doc_id = str(row.get("doc_id") or "").strip()
        if not doc_id:
            continue
        warnings = loads_json(row.get("ingest_warning_codes_json"), []) or []
        docs.append(
            {
                "doc_id": doc_id,
                "availability_state": row.get("availability_state"),
                "warning_codes": [str(code) for code in warnings if str(code or "").strip()],
            }
        )
    return docs


def structure_capability_warnings(conn: Any, skill_id: str) -> list[dict[str, Any]]:
    """Bound documents whose table structure is not verified (D12.2 fail-closed).

    A table-batch authoring readiness report must not claim the tables are
    usable when the parse ran body-only.
    """
    blocking = {"ocr_not_authorized", "table_structure_unverified", "coverage_degraded"}
    return [
        doc
        for doc in _bound_reference_docs(conn, skill_id)
        if blocking.intersection(doc["warning_codes"])
    ]


def _fixture_set_hash(file_row: dict[str, Any], version: dict[str, Any]) -> str:
    payload = {
        "file_id": str(file_row.get("file_id") or ""),
        "file_sha256": str(file_row.get("file_sha256") or ""),
        "method_compile_hash": str(version.get("method_compile_hash") or ""),
    }
    raw = dumps_json(payload).encode("utf-8")
    return f"sha256:{hashlib.sha256(raw).hexdigest()}"


def _insert_authoring_review_run(
    conn: Any,
    *,
    skill: dict[str, Any],
    version: dict[str, Any],
    file_id: str,
    reference_doc_ids: list[str],
    user: CurrentUser,
) -> str:
    skill_id = str(skill.get("skill_id") or "")
    run_id = f"run-table-batch-readiness-{uuid.uuid4().hex}"
    case_id = f"case-table-batch-readiness-{uuid.uuid4().hex}"
    now = utc_now_iso()
    department = str(user.department or skill.get("department_id") or "pharmacy")
    selected_snapshots = _resolve_selected_skill_snapshots(conn, [skill_id], force_v1=True)
    runtime_options = {
        "_user_id": user.user_id,
        "selected_skill_ids": [skill_id],
        "strict_mode": True,
        "allow_case_only": True,
        "allow_insufficient_judgement": True,
        "skill_run_context": {
            "source": "table_batch_authoring_readiness",
            "primary_skill_id": skill_id,
            "skill_version_id": str(version.get("skill_version_id") or ""),
            "kb_scope": {"doc_ids": reference_doc_ids},
            "data_source_scope": {"source": "uploaded_table"},
        },
    }
    from app.services.review_service import _freeze_review_kb_scope
    _freeze_review_kb_scope(conn, runtime_options, reference_doc_ids)
    execute(
        conn,
        """
        INSERT INTO review_cases(
          case_id, case_name, patient_id_masked, source_type,
          patient_context_json, case_status, case_version, owner_user_id, department_id, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            case_id,
            "Table-batch authoring readiness",
            "TABLE-BATCH-READINESS",
            "table_upload",
            dumps_json({"source": "table_batch_authoring_readiness"}),
            "active",
            1,
            user.user_id,
            department,
            now,
        ),
    )
    execute(
        conn,
        """
        INSERT INTO review_case_files(case_file_id, case_id, file_id, file_order, created_at)
        VALUES (%s, %s, %s, %s, %s)
        """,
        (f"case-file-table-batch-readiness-{uuid.uuid4().hex}", case_id, file_id, 0, now),
    )
    execute(
        conn,
        """
        INSERT INTO review_runs(
          run_id, case_id, review_types_json, skill_ids_json, selected_skills_json,
          runner_scope, primary_skill_id, status, final_outcome, runtime_options_json,
          engine_profile, case_snapshot_version, owner_user_id, visibility_scope,
          department_id, approval_status, run_purpose, created_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            run_id,
            case_id,
            dumps_json([str(skill.get("applicable_review_type") or "ppi_medication_review")]),
            dumps_json([skill_id]),
            dumps_json(selected_snapshots),
            "case",
            skill_id,
            "running",
            "normal",
            dumps_json(runtime_options),
            str(skill.get("execution_profile") or "medical_strict"),
            1,
            user.user_id,
            "user",
            department,
            "none",
            "authoring_dryrun",
            now,
        ),
    )
    return run_id


def run_table_batch_authoring_readiness(
    conn: Any,
    *,
    skill_id: str,
    file_id: str,
    user: CurrentUser,
) -> dict[str, Any]:
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise ValueError("skill_not_found")

    version = fetch_one(
        conn,
        """
        SELECT *
          FROM skill_versions
         WHERE skill_id = %s
         ORDER BY created_at DESC, skill_version_id DESC
         LIMIT 1
        """,
        (skill_id,),
    )
    if not is_package_backed_table_batch_version(version):
        raise ValueError("table_batch_package_version_required")

    file_row = fetch_one(conn, "SELECT * FROM files WHERE file_id = %s", (file_id,))
    if not file_row:
        raise ValueError("test_file_not_found")

    reference_doc_ids = _bound_reference_doc_ids(conn, skill_id)
    if not reference_doc_ids:
        raise ValueError("reference_kb_required")
    # D12.2: this readiness path certifies *table* extraction. A reference
    # document parsed body-only has no verified table structure, so approving
    # against it would certify a capability that was never exercised.
    degraded = structure_capability_warnings(conn, skill_id)
    if degraded:
        raise ValueError(
            "reference_kb_table_structure_unverified:"
            + ",".join(doc["doc_id"] for doc in degraded)
        )

    run_id = _insert_authoring_review_run(
        conn,
        skill=skill,
        version=version,
        file_id=file_id,
        reference_doc_ids=reference_doc_ids,
        user=user,
    )
    state = _build_workflow_state(conn, run_id)
    final_state = run_engine_workflow(str(skill.get("execution_profile") or "medical_strict"), conn, state)
    if str(final_state.get("status") or "") != "success":
        raise ValueError("table_batch_readiness_workflow_failed")

    run = fetch_one(
        conn,
        """
        SELECT result_schema_version, analysis_result_json
          FROM review_runs
         WHERE run_id = %s
        """,
        (run_id,),
    ) or {}
    if str(run.get("result_schema_version") or "") != _TABLE_BATCH_REPORT_SCHEMA_VERSION:
        raise ValueError("table_batch_readiness_report_schema_mismatch")
    analysis = _as_record(run.get("analysis_result_json"))
    report = _as_record(analysis.get("table_batch_report"))
    if str(report.get("schema_version") or "") != "v2":
        raise ValueError("table_batch_readiness_report_missing")

    fixture_hash = _fixture_set_hash(file_row, version)
    summary = _as_record(report.get("summary"))
    rules = _as_record(summary.get("rules_triggered"))
    approved_at = utc_now_iso()
    assertion_payload = {
        "status": "approved",
        "result_schema_version": _TABLE_BATCH_REPORT_SCHEMA_VERSION,
        "total_patients": summary.get("total_patients"),
        "total_prescriptions": summary.get("total_prescriptions"),
        "rules_triggered": rules,
    }
    execute(
        conn,
        """
        INSERT INTO method_dryrun_runs(
          run_id, skill_version_id, catalog_id, catalog_version, catalog_hash,
          facts_contract_id, report_template_id, method_compile_hash, fixture_set_hash,
          provider_id, model_id, llm_seed_support, dryrun_status,
          blocking_reasons_json, assertion_payload_json, approved_at, approved_by,
          approval_reason, created_at, updated_at
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW(), NOW())
        ON CONFLICT (run_id) DO UPDATE SET
          dryrun_status = EXCLUDED.dryrun_status,
          assertion_payload_json = EXCLUDED.assertion_payload_json,
          approved_at = EXCLUDED.approved_at,
          approved_by = EXCLUDED.approved_by,
          approval_reason = EXCLUDED.approval_reason,
          updated_at = NOW()
        """,
        (
            run_id,
            str(version.get("skill_version_id") or ""),
            str(version.get("catalog_id") or ""),
            str(version.get("catalog_version") or ""),
            str(version.get("catalog_hash") or ""),
            str(version.get("facts_contract_id") or ""),
            str(version.get("report_template_id") or ""),
            str(version.get("method_compile_hash") or ""),
            fixture_hash,
            "deterministic",
            "clinical_table_batch_runtime",
            "not_applicable",
            "approved",
            dumps_json([]),
            dumps_json(assertion_payload),
            approved_at,
            user.user_id,
            "package-backed table-batch authoring readiness run passed",
        ),
    )
    execute(
        conn,
        """
        UPDATE skill_versions
           SET last_dryrun_run_id = %s,
               dryrun_approved_at = %s
         WHERE skill_version_id = %s
        """,
        (run_id, approved_at, str(version.get("skill_version_id") or "")),
    )
    return {
        "run_id": run_id,
        "skill_version_id": str(version.get("skill_version_id") or ""),
        "approved": True,
        "approved_at": approved_at,
        "fixture_set_hash": fixture_hash,
        "result_schema_version": _TABLE_BATCH_REPORT_SCHEMA_VERSION,
        "summary": assertion_payload,
        "issue_patient_count": len(_as_records(_as_record(report.get("human_facing_views")).get("issue_only_table"))),
    }
