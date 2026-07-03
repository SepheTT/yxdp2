"""Adapter protocol and V0 adapter implementations for the external facade."""
from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from app.core.database import dumps_json, execute, fetch_one, utc_now_iso
from app.core.storage import FileResolverError, require_local_path, resolve_legacy_stored_path
from app.external.projection import (
    ARTIFACT_JSON_RESULT_SHAPE,
    CASE_REVIEW_REPORT_SCHEMA_VERSION,
    INTERNAL_RESULT_PROJECTION_DENYLIST,
    is_case_review_actionable_finding,
)
from app.external.record_findings_projection import (
    CLINICAL_PRESCRIPTION_REVIEW_ADAPTER_KIND,
    project_prescription_review_to_record_findings,
    validate_prescription_review_input,
)
from app.services.chart_qc_0519_result_policy import normalize_chart_qc_0519_public_detail
from app.services.general_task_service import EXTERNAL_GENERAL_SKILL_OPTION_DENYLIST, create_general_task

logger = logging.getLogger(__name__)

ARTIFACT_JSON_MAX_BYTES = 5 * 1024 * 1024


def _loads_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(str(value))
    except (json.JSONDecodeError, TypeError):
        return default


@dataclass(frozen=True)
class AdapterRunRef:
    kind: str
    run_id: str

    def to_json(self) -> str:
        return dumps_json({"kind": self.kind, "run_id": self.run_id})


@dataclass(frozen=True)
class AdapterSyncResult:
    status: str
    result_json: dict[str, Any] | None = None
    error_json: dict[str, Any] | None = None
    completed_at: Any | None = None


@dataclass(frozen=True)
class AdapterCancelResult:
    cancelled: bool
    internal_status: str | None = None


class ExternalSkillAdapter(Protocol):
    adapter_kind: str

    def submit_or_run(self, conn: Any, run_row: dict[str, Any], artifacts: list[dict[str, Any]]) -> AdapterRunRef:
        ...

    def sync_status(self, conn: Any, run_row: dict[str, Any]) -> AdapterSyncResult:
        ...

    def request_cancel(self, conn: Any, run_row: dict[str, Any]) -> AdapterCancelResult:
        ...


def _public_internal_error(message: str) -> dict[str, str]:
    return {"code": "INTERNAL_RUN_FAILED", "message": message}


def _public_internal_blocked(message: str) -> dict[str, str]:
    return {"code": "INTERNAL_RUN_BLOCKED", "message": message}


def _general_payload_from_external(run_row: dict[str, Any]) -> dict[str, Any]:
    request = _loads_json(run_row.get("request_json"), {})
    if not isinstance(request, dict):
        request = {}
    input_payload = request.get("input") if isinstance(request.get("input"), dict) else {}
    options = request.get("options") if isinstance(request.get("options"), dict) else {}
    input_text = (
        input_payload.get("input_text")
        or input_payload.get("question")
        or input_payload.get("prompt")
        or ""
    )
    if not input_text and input_payload:
        input_text = json.dumps(input_payload, ensure_ascii=False)
    sanitized_options = {
        str(key): value
        for key, value in options.items()
        if not str(key).startswith("_") and str(key) not in EXTERNAL_GENERAL_SKILL_OPTION_DENYLIST
    }
    return {
        "skill_id": run_row.get("skill_id"),
        "input_text": str(input_text or ""),
        "input_files": [],
        "options": sanitized_options,
    }


def _public_general_result(general: dict[str, Any]) -> dict[str, Any]:
    output_object = _loads_json(general.get("output_object_json"), None)
    if isinstance(output_object, dict):
        return _strip_internal_result_keys(output_object)
    return {"output": general.get("output") or ""}


def _artifact_json_contract(run_row: dict[str, Any]) -> dict[str, str] | None:
    output_schema = _loads_json(run_row.get("output_schema_json"), {})
    if not isinstance(output_schema, dict):
        return None
    if str(output_schema.get("result_shape") or "").strip() != ARTIFACT_JSON_RESULT_SHAPE:
        return None
    artifact_path = str(output_schema.get("result_artifact_path") or "").strip()
    schema_version = str(output_schema.get("result_schema_version") or "").strip()
    return {
        "result_artifact_path": artifact_path,
        "result_schema_version": schema_version,
    }


def _artifact_error(code: str, message: str) -> dict[str, str]:
    return {"code": code, "message": message}


def _find_output_artifact(general: dict[str, Any], artifact_path: str) -> dict[str, Any] | None:
    artifacts = _loads_json(general.get("output_artifacts_json"), [])
    if not isinstance(artifacts, list):
        return None
    for artifact in artifacts:
        if isinstance(artifact, dict) and str(artifact.get("path") or "").strip() == artifact_path:
            return artifact
    return None


def _artifact_file_path(run_id: str, artifact: dict[str, Any]) -> Path | None:
    artifact_stored_path = str(artifact.get("stored_path") or "").strip()
    if artifact_stored_path:
        try:
            path = resolve_legacy_stored_path(artifact_stored_path)
        except FileResolverError:
            path = None
        if path and path.is_file():
            return path
    relative_path = str(artifact.get("path") or "").strip()
    if not relative_path:
        return None
    try:
        from app.services.general_agent_runtime_service import _get_artifacts_dir

        fallback = _get_artifacts_dir() / run_id / relative_path
    except Exception:
        logger.warning("Failed to reconstruct general artifact path", exc_info=True)
        return None
    return fallback if fallback.is_file() else None


def _public_artifact_json_result(general: dict[str, Any], run_row: dict[str, Any], run_id: str) -> tuple[dict[str, Any] | None, dict[str, str] | None]:
    contract = _artifact_json_contract(run_row)
    if not contract:
        return None, _artifact_error("RESULT_ARTIFACT_SCHEMA_MISMATCH", "artifact_json output schema is incomplete")
    artifact_path = contract.get("result_artifact_path") or ""
    expected_schema_version = contract.get("result_schema_version") or ""
    if not artifact_path or not expected_schema_version:
        return None, _artifact_error("RESULT_ARTIFACT_SCHEMA_MISMATCH", "artifact_json output schema is incomplete")
    artifact = _find_output_artifact(general, artifact_path)
    if not artifact:
        return None, _artifact_error("RESULT_ARTIFACT_MISSING", f"result artifact not found: {artifact_path}")
    path = _artifact_file_path(run_id, artifact)
    if not path:
        return None, _artifact_error("RESULT_ARTIFACT_MISSING", f"result artifact file is not readable: {artifact_path}")
    try:
        size_bytes = path.stat().st_size
    except OSError:
        return None, _artifact_error("RESULT_ARTIFACT_MISSING", f"result artifact file is not readable: {artifact_path}")
    if size_bytes > ARTIFACT_JSON_MAX_BYTES:
        return None, _artifact_error("RESULT_ARTIFACT_TOO_LARGE", "result artifact JSON exceeds 5MB")
    try:
        raw_text = path.read_text(encoding="utf-8")
        parsed = json.loads(raw_text)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, _artifact_error("RESULT_ARTIFACT_INVALID_JSON", "result artifact is not valid UTF-8 JSON")
    if not isinstance(parsed, dict):
        return None, _artifact_error("RESULT_ARTIFACT_NOT_OBJECT", "result artifact JSON must be an object")
    projected = _strip_internal_result_keys(parsed)
    if not isinstance(projected, dict) or not projected:
        return None, _artifact_error("RESULT_ARTIFACT_EMPTY", "result artifact JSON object is empty")
    actual_schema_version = str(projected.get("schema_version") or "").strip()
    if actual_schema_version != expected_schema_version:
        return None, _artifact_error(
            "RESULT_ARTIFACT_SCHEMA_MISMATCH",
            "result artifact schema_version does not match exposure contract",
        )
    return projected, None


def _strip_internal_result_keys(value: Any) -> Any:
    if isinstance(value, dict):
        projected: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            if key_str.startswith("_") or key_str in INTERNAL_RESULT_PROJECTION_DENYLIST:
                continue
            projected[key_str] = _strip_internal_result_keys(item)
        return projected
    if isinstance(value, list):
        return [_strip_internal_result_keys(item) for item in value]
    return value


class GeneralJsonSkillAdapter:
    adapter_kind = "general_json_skill"

    def submit_or_run(self, conn: Any, run_row: dict[str, Any], artifacts: list[dict[str, Any]]) -> AdapterRunRef:
        if artifacts:
            raise ValueError("general_json_skill does not accept file artifacts")
        runtime_options = _loads_json(run_row.get("runtime_options_json"), {})
        if isinstance(runtime_options, dict) and runtime_options.get("kb_doc_ids"):
            raise ValueError("general_json_skill does not support kb_doc_ids in V0")
        payload = _general_payload_from_external(run_row)
        result = create_general_task(
            conn,
            payload,
            user_id=str(run_row.get("facade_user_id") or "system"),
            is_admin=False,
            external_run_id=str(run_row.get("external_run_id") or ""),
            skill_version_id=str(run_row.get("skill_version_id") or ""),
        )
        run_id = str(result.get("run_id") or "")
        if not run_id:
            raise RuntimeError("general task did not return run_id")
        return AdapterRunRef(kind="general_run", run_id=run_id)

    def sync_status(self, conn: Any, run_row: dict[str, Any]) -> AdapterSyncResult:
        ref = _loads_json(run_row.get("internal_run_ref_json"), {})
        if not isinstance(ref, dict) or ref.get("kind") != "general_run" or not ref.get("run_id"):
            return AdapterSyncResult(
                status="failed",
                error_json=_public_internal_error("missing internal general run reference"),
                completed_at=utc_now_iso(),
            )
        general = fetch_one(
            conn,
            """
            SELECT run_id, status, output, output_object_json, output_file_id,
                   output_file_name, output_artifacts_json, error_text, ended_at
            FROM general_runs
            WHERE run_id = %s
            """,
            (ref["run_id"],),
        )
        if not general:
            return AdapterSyncResult(
                status="failed",
                error_json=_public_internal_error("internal general run not found"),
                completed_at=utc_now_iso(),
            )
        status = str(general.get("status") or "")
        if status in {"queued", "running"}:
            return AdapterSyncResult(status="running")
        if status == "success":
            if _artifact_json_contract(run_row):
                result, error = _public_artifact_json_result(general, run_row, str(ref["run_id"]))
                if error:
                    return AdapterSyncResult(
                        status="failed",
                        error_json=error,
                        completed_at=general.get("ended_at") or utc_now_iso(),
                    )
            else:
                result = _public_general_result(general)
            return AdapterSyncResult(status="succeeded", result_json=result, completed_at=general.get("ended_at"))
        if status == "cancelled":
            return AdapterSyncResult(status="cancelled", completed_at=general.get("ended_at") or utc_now_iso())
        return AdapterSyncResult(
            status="failed",
            error_json=_public_internal_error(str(general.get("error_text") or "internal general run failed")),
            completed_at=general.get("ended_at") or utc_now_iso(),
        )

    def request_cancel(self, conn: Any, run_row: dict[str, Any]) -> AdapterCancelResult:
        ref = _loads_json(run_row.get("internal_run_ref_json"), {})
        if not isinstance(ref, dict) or ref.get("kind") != "general_run" or not ref.get("run_id"):
            return AdapterCancelResult(cancelled=False)
        run_id = str(ref["run_id"])
        now = utc_now_iso()
        execute(
            conn,
            "UPDATE general_runs SET cancel_requested_at = COALESCE(cancel_requested_at, %s) WHERE run_id = %s",
            (now, run_id),
        )
        updated = fetch_one(
            conn,
            """
            UPDATE general_runs
            SET status = 'cancelled',
                ended_at = COALESCE(ended_at, %s),
                error_text = COALESCE(error_text, %s)
            WHERE run_id = %s
              AND status IN ('queued', 'running')
            RETURNING status
            """,
            (now, "external_cancel", run_id),
        )
        return AdapterCancelResult(cancelled=bool(updated), internal_status="cancelled" if updated else None)


def _unlink_imported_file(file_row: dict[str, Any]) -> None:
    try:
        require_local_path(file_row).unlink(missing_ok=True)
    except (FileResolverError, OSError):
        logger.warning("Failed to clean imported external facade file", exc_info=True)


class GeneralFileSkillAdapter(GeneralJsonSkillAdapter):
    adapter_kind = "general_file_skill"

    def submit_or_run(self, conn: Any, run_row: dict[str, Any], artifacts: list[dict[str, Any]]) -> AdapterRunRef:
        if not artifacts:
            raise ValueError("general_file_skill requires file artifacts")
        if len(artifacts) > 5:
            raise ValueError("general_file_skill accepts at most 5 file artifacts")
        runtime_options = _loads_json(run_row.get("runtime_options_json"), {})
        if isinstance(runtime_options, dict) and runtime_options.get("kb_doc_ids"):
            raise ValueError("general_file_skill does not support kb_doc_ids in V0")
        imported_files: list[dict[str, Any]] = []
        try:
            for artifact in artifacts:
                imported_files.append(_import_external_artifact_as_file(conn, run_row, artifact))
            imported_file_ids = [
                str(item.get("file_id") or "").strip()
                for item in imported_files
                if str(item.get("file_id") or "").strip()
            ]
            payload = _general_payload_from_external(run_row)
            request_options = payload.get("options") if isinstance(payload.get("options"), dict) else {}

            from app.services.general_task_service import submit_external_general_file_task

            result = submit_external_general_file_task(
                conn,
                tenant_id=str(run_row.get("tenant_id") or ""),
                facade_user_id=str(run_row.get("facade_user_id") or ""),
                external_run_id=str(run_row.get("external_run_id") or ""),
                exposure_id=str(run_row.get("exposure_id") or ""),
                skill_id=str(run_row.get("skill_id") or ""),
                skill_version_id=str(run_row.get("skill_version_id") or ""),
                input_text=str(payload.get("input_text") or ""),
                imported_file_ids=imported_file_ids,
                request_options=request_options,
            )
        except Exception:
            imported_file_ids = [
                str(imported_file.get("file_id") or "").strip()
                for imported_file in imported_files
                if str(imported_file.get("file_id") or "").strip()
            ]
            if imported_file_ids:
                try:
                    execute(
                        conn,
                        """
                        UPDATE files
                        SET lifecycle_status = 'deleted'
                        WHERE file_id = ANY(%s)
                          AND source_channel = 'external_facade'
                        """,
                        (imported_file_ids,),
                    )
                except Exception:
                    logger.warning("Failed to soft-delete imported external facade files", exc_info=True)
            for imported_file in imported_files:
                _unlink_imported_file(imported_file)
            raise
        run_id = str(result.get("run_id") or "")
        if not run_id:
            raise RuntimeError("general file task did not return run_id")
        return AdapterRunRef(kind="general_run", run_id=run_id)


def _normalize_string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item or "").strip() for item in value if str(item or "").strip()]


def _case_review_request_options(run_row: dict[str, Any], runtime_options: dict[str, Any]) -> dict[str, Any]:
    request = _loads_json(run_row.get("request_json"), {})
    if not isinstance(request, dict):
        request = {}
    input_payload = request.get("input") if isinstance(request.get("input"), dict) else {}
    options = request.get("options") if isinstance(request.get("options"), dict) else {}
    patient_context = input_payload.get("patient_context")
    if not isinstance(patient_context, dict):
        patient_context = options.get("patient_context") if isinstance(options.get("patient_context"), dict) else {}
    client_reference_id = str(options.get("client_reference_id") or input_payload.get("client_reference_id") or "").strip()
    case_name = str(input_payload.get("case_name") or options.get("case_name") or client_reference_id or "").strip()
    patient_id_masked = str(input_payload.get("patient_id_masked") or options.get("patient_id_masked") or "").strip()
    return {
        "case_name": case_name or f"external case {run_row.get('external_run_id')}",
        "patient_id_masked": patient_id_masked or f"external:{str(run_row.get('external_run_id') or '')[-8:]}",
        "patient_context": patient_context,
        "client_reference_id": client_reference_id,
        "runtime_options": runtime_options,
        "skill_version_id": str(run_row.get("skill_version_id") or "").strip(),
    }


def _case_review_kb_docs_required(conn: Any, run_row: dict[str, Any]) -> bool:
    skill_version_id = str(run_row.get("skill_version_id") or "").strip()
    if not skill_version_id:
        return True
    try:
        row = fetch_one(
            conn,
            "SELECT launch_contract_json FROM skill_versions WHERE skill_version_id = %s LIMIT 1",
            (skill_version_id,),
        )
    except Exception:
        logger.warning("Failed to load skill launch contract for external case review", exc_info=True)
        return True
    launch_contract = _loads_json((row or {}).get("launch_contract_json"), {})
    return not (isinstance(launch_contract, dict) and launch_contract.get("needs_kb_docs") is False)


def _import_external_artifact_as_file(conn: Any, run_row: dict[str, Any], artifact: dict[str, Any]) -> dict[str, Any]:
    from app.services.external_skill_facade_service import _external_artifact_root, _resolve_artifact_path
    from app.services.upload_service import register_copied_file

    reused = _reusable_imported_artifact_file(conn, run_row, artifact)
    if reused:
        return reused

    storage_key = str(artifact.get("storage_key") or "").strip()
    source_path = _resolve_artifact_path(_external_artifact_root(), storage_key)
    imported = register_copied_file(
        conn,
        source_path=source_path,
        original_name=str(artifact.get("original_name") or f"{artifact.get('artifact_id')}.pdf"),
        user_id=str(run_row.get("facade_user_id") or "system"),
        owner_user_id=str(run_row.get("facade_user_id") or "system"),
        source_channel="external_facade",
        visibility_scope="user",
    )
    linked = fetch_one(
        conn,
        """
        UPDATE external_run_artifacts
        SET imported_file_id = %s
        WHERE artifact_id = %s
          AND external_run_id = %s
          AND (imported_file_id IS NULL OR imported_file_id = %s)
        RETURNING artifact_id
        """,
        (
            imported.get("file_id"),
            artifact.get("artifact_id"),
            run_row.get("external_run_id"),
            imported.get("file_id"),
        ),
    )
    if not linked:
        execute(
            conn,
            """
            UPDATE files
            SET lifecycle_status = 'deleted'
            WHERE file_id = %s
              AND source_channel = 'external_facade'
            """,
            (imported.get("file_id"),),
        )
        _unlink_imported_file(imported)
        raise ValueError("external artifact import link could not be recorded")
    return imported


def _reusable_imported_artifact_file(conn: Any, run_row: dict[str, Any], artifact: dict[str, Any]) -> dict[str, Any] | None:
    imported_file_id = str(artifact.get("imported_file_id") or "").strip()
    if not imported_file_id:
        return None
    row = fetch_one(
        conn,
        """
        SELECT f.file_id, f.original_name, f.stored_path, f.storage_backend, f.storage_key,
               f.storage_status, f.storage_last_checked_at, f.file_sha256, f.file_size_bytes,
               f.visibility_scope, f.owner_user_id, f.folder_id, f.source_channel, f.lifecycle_status
        FROM files f
        JOIN external_run_artifacts a ON a.imported_file_id = f.file_id
        WHERE f.file_id = %s
          AND a.artifact_id = %s
          AND a.external_run_id = %s
          AND f.owner_user_id = %s
          AND f.source_channel = 'external_facade'
          AND f.lifecycle_status = 'active'
        LIMIT 1
        """,
        (
            imported_file_id,
            artifact.get("artifact_id"),
            run_row.get("external_run_id"),
            run_row.get("facade_user_id"),
        ),
    )
    if not row:
        raise ValueError("external artifact imported file is not reusable")
    try:
        file_path = require_local_path(row)
    except FileResolverError as exc:
        raise ValueError("external artifact imported file is missing on disk") from exc
    if not file_path.is_file():
        raise ValueError("external artifact imported file is missing on disk")
    return dict(row)


def _project_external_evidence(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    projected: list[dict[str, Any]] = []
    for item in evidence or []:
        if not isinstance(item, dict):
            continue
        projected.append(
            {
                key: item.get(key)
                for key in (
                    "doc_title",
                    "doc_version",
                    "page_no",
                    "paragraph_id",
                    "quote_text",
                    "source_scope",
                    "source_kind",
                    "source_subkind",
                    "retrieval_score",
                )
                if item.get(key) is not None
            }
        )
    return projected


def _project_external_findings(findings: list[dict[str, Any]], *, actionable_only: bool = False) -> list[dict[str, Any]]:
    projected: list[dict[str, Any]] = []
    for finding in findings or []:
        if not isinstance(finding, dict):
            continue
        if actionable_only and not is_case_review_actionable_finding(finding):
            continue
        item = {
            key: finding.get(key)
            for key in (
                "rule_id",
                "checkpoint_id",
                "source_unit_id",
                "source_unit_label",
                "finding_type",
                "risk_level",
                "medication_name",
                "conclusion_text",
                "citation_summary",
                "trigger_conditions",
                "target_medications",
                "reasoning_path",
                "recommendation",
                "confidence_score",
                "blocked",
            )
            if finding.get(key) is not None
        }
        item["evidence"] = _project_external_evidence(finding.get("evidence") or [])
        projected.append(item)
    return projected


_RULE_RESULT_STATUS_LABELS = {
    "pass": "通过",
    "issue": "不通过",
    "needs_plan": "需制定计划",
    "insufficient_info": "证据不足",
    "review_needed": "需复核",
    "na": "不适用",
    "skipped": "跳过",
    "error": "执行异常",
}


def _public_rule_result_value(status: str) -> str:
    if status == "pass":
        return "1"
    if status in {"issue", "needs_plan"}:
        return "0"
    return "NULL"


def _public_rule_result_status(value: Any) -> str:
    status = str(value or "").strip().lower()
    if status == "insufficient":
        return "insufficient_info"
    if status in _RULE_RESULT_STATUS_LABELS:
        return status
    return "error"


def _public_bool(value: Any, *, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None or value == "":
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    normalized = str(value).strip().lower()
    if normalized in {"true", "1", "yes", "y"}:
        return True
    if normalized in {"false", "0", "no", "n"}:
        return False
    return default


def _first_text(*values: Any) -> str:
    for value in values:
        if value is None:
            continue
        text = str(value).strip()
        if text:
            return text
    return ""


def _parent_rule_code(rule_code: str) -> str:
    parts = [part for part in str(rule_code or "").strip().split(".") if part]
    if len(parts) >= 2:
        return ".".join(parts[:2])
    return ""


def _checkpoint_id_from_finding(finding: dict[str, Any]) -> str:
    for key in ("_checkpoint_id", "checkpoint_id", "rule_code"):
        value = str(finding.get(key) or "").strip()
        if value:
            return value
    for condition in finding.get("trigger_conditions") or []:
        if not isinstance(condition, dict):
            continue
        value = str(condition.get("checkpoint_id") or condition.get("rule_code") or "").strip()
        if value:
            return value
    return ""


def _evidence_by_checkpoint(findings: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    evidence_by_cp: dict[str, list[dict[str, Any]]] = {}
    for finding in findings or []:
        if not isinstance(finding, dict):
            continue
        checkpoint_id = _checkpoint_id_from_finding(finding)
        if not checkpoint_id:
            continue
        projected_evidence = _project_external_evidence(finding.get("evidence") or [])
        if projected_evidence:
            evidence_by_cp.setdefault(checkpoint_id, []).extend(projected_evidence)
    return evidence_by_cp


def _project_external_rule_results(detail: dict[str, Any]) -> list[dict[str, Any]]:
    trace = detail.get("trace") if isinstance(detail, dict) else None
    unit_outcomes = trace.get("unit_outcomes") if isinstance(trace, dict) else None
    if not isinstance(unit_outcomes, list):
        return []

    evidence_by_cp = _evidence_by_checkpoint(detail.get("findings") or [])
    projected: list[dict[str, Any]] = []
    for outcome in unit_outcomes:
        if not isinstance(outcome, dict):
            continue
        metadata = outcome.get("checkpoint_metadata")
        if not isinstance(metadata, dict):
            metadata = {}
        checkpoint_id = str(outcome.get("checkpoint_id") or metadata.get("rule_code") or "").strip()
        public_status = _public_rule_result_status(outcome.get("status"))
        rule_code = str(outcome.get("rule_code") or metadata.get("rule_code") or checkpoint_id).strip()
        rule_name = str(
            outcome.get("rule_name")
            or metadata.get("rule_name")
            or outcome.get("checkpoint_text")
            or ""
        ).strip()
        rule_group_code = _first_text(
            outcome.get("evaluation_id"),
            metadata.get("evaluation_id"),
            outcome.get("evaluationId"),
            metadata.get("evaluationId"),
            outcome.get("rule_group_code"),
            metadata.get("rule_group_code"),
            _parent_rule_code(rule_code),
            outcome.get("unit_id"),
            rule_code or checkpoint_id,
        )
        rule_group_name = _first_text(
            outcome.get("evaluation_name"),
            metadata.get("evaluation_name"),
            outcome.get("evaluationName"),
            metadata.get("evaluationName"),
            outcome.get("rule_group_name"),
            metadata.get("rule_group_name"),
            outcome.get("unit_name"),
        )
        standard_id = _first_text(
            outcome.get("standard_id"),
            metadata.get("standard_id"),
            outcome.get("standardId"),
            metadata.get("standardId"),
            rule_code,
            checkpoint_id,
        )
        standard_name = _first_text(
            outcome.get("standard_name"),
            metadata.get("standard_name"),
            outcome.get("standardName"),
            metadata.get("standardName"),
            rule_name,
        )
        rule_title = _first_text(
            outcome.get("rule_title"),
            metadata.get("rule_title"),
            outcome.get("source_name"),
            metadata.get("source_name"),
        )
        reason = _first_text(outcome.get("reason"), outcome.get("rationale"))
        conclusion = _first_text(
            outcome.get("conclusion"),
            outcome.get("conclusion_text"),
            _RULE_RESULT_STATUS_LABELS[public_status],
        )
        source_row_id = _first_text(outcome.get("source_row_id"), metadata.get("source_row_id"))
        item: dict[str, Any] = {
            "rule_id": outcome.get("rule_id") or metadata.get("rule_id") or rule_code or checkpoint_id,
            "rule_code": rule_code or checkpoint_id,
            "rule_name": rule_name,
            "rule_title": rule_title,
            "evaluationId": rule_group_code,
            "evaluationName": rule_group_name,
            "standardId": standard_id,
            "standardName": standard_name,
            "result": _public_rule_result_value(public_status),
            "reason": reason,
            "conclusion": conclusion,
            "standardOriginalId": source_row_id or None,
            "unit_id": outcome.get("unit_id"),
            "unit_name": outcome.get("unit_name"),
            "status": public_status,
            "result_label": _RULE_RESULT_STATUS_LABELS[public_status],
            "raw_result": outcome.get("raw_result"),
            "source": outcome.get("source"),
            "confidence": outcome.get("confidence"),
            "clinician_visible": outcome.get("clinician_visible"),
            "severity": outcome.get("checkpoint_severity") or metadata.get("severity") or "一般缺陷",
            "deduct_points": outcome.get("deduct_points", metadata.get("deduct_points", 0)),
            "single_reject": _public_bool(outcome.get("single_reject", metadata.get("single_reject")), default=False),
            "evidence": evidence_by_cp.get(checkpoint_id) or evidence_by_cp.get(rule_code) or [],
        }
        for key in (
            "rule_group_code",
            "rule_group_name",
            "qc_category",
            "qc_lane",
            "scoring_source",
            "trigger_condition",
            "evidence_required",
            "evidence_fields",
            "applicable_when",
            "not_applicable_when",
            "requires_system_data",
            "source_row_id",
            "source_workbook",
            "rule_ref",
            "reference",
            "formal_rule_id",
        ):
            value = outcome.get(key, metadata.get(key))
            if value is not None:
                item[key] = value
        for key in ("rationale", "recommendation", "missing_required_inputs", "kb_query_hints"):
            value = outcome.get(key)
            if value not in (None, "", []):
                item[key] = value
        for key in ("original_status", "conversion_policy"):
            value = outcome.get(key)
            if value not in (None, ""):
                item[key] = value
        projected.append({key: value for key, value in item.items() if value is not None})
    return projected


def _chart_qc_0603_rule_id(code: str) -> str:
    normalized = "_".join(part for part in str(code or "").strip().split(".") if part)
    return f"chart_qc_0603_rule_{normalized}" if normalized else ""


def _project_chart_qc_0603_evidence(evidence_refs: Any) -> list[dict[str, Any]]:
    if not isinstance(evidence_refs, list):
        return []
    projected: list[dict[str, Any]] = []
    for evidence in evidence_refs:
        if not isinstance(evidence, dict):
            continue
        item = {
            "source_kind": evidence.get("source_kind"),
            "doc_id": evidence.get("doc_id"),
            "page_no": evidence.get("page") or evidence.get("page_no"),
            "quote_text": evidence.get("quote") or evidence.get("quote_text"),
            "validated": evidence.get("validated"),
        }
        projected.append({key: value for key, value in item.items() if value is not None})
    return projected


def _project_chart_qc_0603_rule_results(chart_qc_0603_result: Any) -> list[dict[str, Any]]:
    if not isinstance(chart_qc_0603_result, dict):
        return []
    raw_results = chart_qc_0603_result.get("results")
    if not isinstance(raw_results, list):
        return []

    projected: list[dict[str, Any]] = []
    for raw in raw_results:
        if not isinstance(raw, dict):
            continue
        code = _first_text(raw.get("code"), raw.get("rule_code"))
        if not code:
            continue
        public_status = _public_rule_result_status(raw.get("status"))
        rule_id = _first_text(raw.get("rule_id"), _chart_qc_0603_rule_id(code), code)
        rule_title = _first_text(raw.get("rule_title"), raw.get("rule_name"), code)
        rule_group_code = _first_text(raw.get("rule_group_code"), _parent_rule_code(code))
        rule_group_name = _first_text(raw.get("rule_group_name"))
        summary = _first_text(raw.get("summary"), raw.get("reasoning"), _RULE_RESULT_STATUS_LABELS[public_status])
        item: dict[str, Any] = {
            "id": code,
            "rule_id": rule_id,
            "rule_code": code,
            "rule_name": rule_title,
            "rule_title": rule_title,
            "evaluationId": rule_group_code,
            "evaluationName": rule_group_name,
            "standardId": code,
            "standardName": rule_title,
            "result": _public_rule_result_value(public_status),
            "reason": summary,
            "conclusion": summary,
            "status": public_status,
            "result_label": _RULE_RESULT_STATUS_LABELS[public_status],
            "raw_result": raw.get("status"),
            "source": raw.get("source"),
            "confidence": raw.get("confidence"),
            "rule_requirement": raw.get("rule_requirement"),
            "reasoning": raw.get("reasoning"),
            "problem_items": raw.get("problem_items"),
            "evidence": _project_chart_qc_0603_evidence(raw.get("evidence_refs")),
        }
        projected.append({key: value for key, value in item.items() if value not in (None, "")})
    return projected


def _project_external_doctor_report(report: Any, *, actionable_only: bool = False) -> dict[str, Any] | None:
    if not isinstance(report, dict):
        return None
    projected = {
        key: report.get(key)
        for key in ("headline", "counts")
        if report.get(key) is not None
    }
    items: list[dict[str, Any]] = []
    for raw_item in report.get("items") or []:
        if not isinstance(raw_item, dict):
            continue
        if actionable_only and not is_case_review_actionable_finding(raw_item):
            continue
        items.append(
            {
                key: raw_item.get(key)
                for key in (
                    "finding_type",
                    "risk_level",
                    "problem",
                    "reason",
                    "plain_reason",
                    "recommendation",
                    "case_condition",
                    "regimen",
                    "guideline_clause",
                    "conflict_point",
                    "target_medications",
                    "case_evidence",
                    "kb_evidence",
                )
                if raw_item.get(key) is not None
            }
        )
    projected["items"] = items
    return projected


def _project_external_artifacts(artifacts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    projected: list[dict[str, Any]] = []
    for artifact in artifacts or []:
        if not isinstance(artifact, dict):
            continue
        projected.append(
            {
                key: artifact.get(key)
                for key in ("artifact_kind", "title", "status")
                if artifact.get(key) is not None
            }
        )
    return projected


class CaseReviewPdfAdapter:
    adapter_kind = "case_review_pdf"

    def submit_or_run(self, conn: Any, run_row: dict[str, Any], artifacts: list[dict[str, Any]]) -> AdapterRunRef:
        if len(artifacts) != 1:
            raise ValueError("case_review_pdf requires exactly one PDF artifact")
        runtime_options = _loads_json(run_row.get("runtime_options_json"), {})
        if not isinstance(runtime_options, dict):
            runtime_options = {}
        selected_skill_ids = _normalize_string_list(runtime_options.get("selected_skill_ids"))
        if not selected_skill_ids and run_row.get("skill_id"):
            selected_skill_ids = [str(run_row.get("skill_id"))]
        kb_doc_ids = _normalize_string_list(runtime_options.get("kb_doc_ids"))
        if not kb_doc_ids and _case_review_kb_docs_required(conn, run_row):
            raise ValueError("case_review_pdf requires kb_doc_ids")
        if not str(run_row.get("skill_version_id") or "").strip():
            raise ValueError("case_review_pdf requires skill_version_id")

        artifact = artifacts[0]
        imported_file = _import_external_artifact_as_file(conn, run_row, artifact)
        request_options = _case_review_request_options(run_row, runtime_options)

        from app.services.review_service import submit_external_review

        result = asyncio.run(
            submit_external_review(
                conn,
                tenant_id=str(run_row.get("tenant_id") or ""),
                facade_user_id=str(run_row.get("facade_user_id") or ""),
                external_run_id=str(run_row.get("external_run_id") or ""),
                exposure_id=str(run_row.get("exposure_id") or ""),
                selected_skill_ids=selected_skill_ids,
                kb_doc_ids=kb_doc_ids,
                artifact_file_id=str(imported_file.get("file_id") or ""),
                artifact_id=str(artifact.get("artifact_id") or ""),
                mode=str(run_row.get("mode") or ""),
                idempotency_key=str(run_row.get("idempotency_key") or "") or None,
                request_options=request_options,
            )
        )
        run_id = str(result.get("run_id") or "")
        if not run_id:
            raise RuntimeError("review helper did not return run_id")
        return AdapterRunRef(kind="review_run", run_id=run_id)

    def sync_status(self, conn: Any, run_row: dict[str, Any]) -> AdapterSyncResult:
        ref = _loads_json(run_row.get("internal_run_ref_json"), {})
        if not isinstance(ref, dict) or ref.get("kind") != "review_run" or not ref.get("run_id"):
            return AdapterSyncResult(
                status="failed",
                error_json=_public_internal_error("missing internal review run reference"),
                completed_at=utc_now_iso(),
            )
        review = fetch_one(
            conn,
            """
            SELECT run_id, status, final_outcome, overall_risk_level, overall_summary,
                   error_text, warning_text, owner_user_id, ended_at,
                   result_schema_version, analysis_result_json
            FROM review_runs
            WHERE run_id = %s
            """,
            (ref["run_id"],),
        )
        if not review:
            return AdapterSyncResult(
                status="failed",
                error_json=_public_internal_error("internal review run not found"),
                completed_at=utc_now_iso(),
            )
        status = str(review.get("status") or "")
        if status in {"enqueueing", "queued", "running"}:
            return AdapterSyncResult(status="running")
        if status == "success":
            from app.services.review_service import get_review_detail

            detail = get_review_detail(
                conn,
                str(review["run_id"]),
                current_user_id=str(review.get("owner_user_id") or "system"),
                current_user_role="member",
            ) or {}
            detail = normalize_chart_qc_0519_public_detail(detail)
            actionable_findings = _project_external_findings(detail.get("findings") or [], actionable_only=True)
            rule_results = _project_external_rule_results(detail)
            analysis = _loads_json(review.get("analysis_result_json"), {})
            chart_qc_0603_result = (
                analysis.get("chart_qc_0603_result") if isinstance(analysis, dict) else None
            )
            chart_qc_0603_rule_results = _project_chart_qc_0603_rule_results(chart_qc_0603_result)
            if chart_qc_0603_rule_results:
                rule_results = chart_qc_0603_rule_results
            result = {
                "schema_version": CASE_REVIEW_REPORT_SCHEMA_VERSION,
                "final_outcome": review.get("final_outcome"),
                "overall_risk_level": review.get("overall_risk_level"),
                "overall_summary": review.get("overall_summary"),
                "counts": (
                    chart_qc_0603_result.get("counts")
                    if isinstance(chart_qc_0603_result, dict) and isinstance(chart_qc_0603_result.get("counts"), dict)
                    else (detail.get("doctor_report") or {}).get("counts")
                    if isinstance(detail.get("doctor_report"), dict)
                    else {}
                ),
                "doctor_report": _project_external_doctor_report(detail.get("doctor_report"), actionable_only=True),
                "actionable_findings": actionable_findings,
                # Backward-compatible alias. External case review V1 no longer returns pass/na rows here.
                "findings": actionable_findings,
                "rule_results": rule_results,
                "artifacts": _project_external_artifacts(detail.get("artifacts") or []),
            }
            return AdapterSyncResult(status="succeeded", result_json=result, completed_at=review.get("ended_at"))
        if status == "cancelled":
            return AdapterSyncResult(status="cancelled", completed_at=review.get("ended_at") or utc_now_iso())
        if status == "blocked":
            return AdapterSyncResult(
                status="failed",
                error_json=_public_internal_blocked(str(review.get("overall_summary") or review.get("error_text") or "internal review blocked")),
                completed_at=review.get("ended_at") or utc_now_iso(),
            )
        return AdapterSyncResult(
            status="failed",
            error_json=_public_internal_error(str(review.get("error_text") or "internal review failed")),
            completed_at=review.get("ended_at") or utc_now_iso(),
        )

    def request_cancel(self, conn: Any, run_row: dict[str, Any]) -> AdapterCancelResult:
        ref = _loads_json(run_row.get("internal_run_ref_json"), {})
        if not isinstance(ref, dict) or ref.get("kind") != "review_run" or not ref.get("run_id"):
            return AdapterCancelResult(cancelled=False)
        run_id = str(ref["run_id"])
        now = utc_now_iso()
        execute(
            conn,
            "UPDATE review_runs SET cancel_requested_at = COALESCE(cancel_requested_at, %s) WHERE run_id = %s",
            (now, run_id),
        )
        updated = fetch_one(
            conn,
            """
            UPDATE review_runs
            SET status = 'cancelled',
                ended_at = COALESCE(ended_at, %s),
                error_text = COALESCE(error_text, %s)
            WHERE run_id = %s
              AND status IN ('enqueueing', 'queued')
            RETURNING status
            """,
            (now, "external_cancel", run_id),
        )
        try:
            from app.core.config import get_settings
            from app.services.review_service import _abort_review_workflow_job

            asyncio.run(_abort_review_workflow_job(get_settings().redis_url, run_id))
        except Exception:
            logger.exception("External facade review cancel abort request failed", extra={"review_run_id": run_id})
        return AdapterCancelResult(cancelled=bool(updated), internal_status="cancelled" if updated else None)


class ClinicalTableBatchAdapter(CaseReviewPdfAdapter):
    adapter_kind = "clinical_table_batch"

    def submit_or_run(self, conn: Any, run_row: dict[str, Any], artifacts: list[dict[str, Any]]) -> AdapterRunRef:
        if len(artifacts) != 1:
            raise ValueError("clinical_table_batch requires exactly one table artifact")
        return super().submit_or_run(conn, run_row, artifacts)

    def sync_status(self, conn: Any, run_row: dict[str, Any]) -> AdapterSyncResult:
        ref = _loads_json(run_row.get("internal_run_ref_json"), {})
        if not isinstance(ref, dict) or ref.get("kind") != "review_run" or not ref.get("run_id"):
            return AdapterSyncResult(
                status="failed",
                error_json=_public_internal_error("missing internal review run reference"),
                completed_at=utc_now_iso(),
            )
        review = fetch_one(
            conn,
            """
            SELECT run_id, status, result_schema_version, analysis_result_json,
                   error_text, overall_summary, ended_at
            FROM review_runs
            WHERE run_id = %s
            """,
            (ref["run_id"],),
        )
        if not review:
            return AdapterSyncResult(
                status="failed",
                error_json=_public_internal_error("internal review run not found"),
                completed_at=utc_now_iso(),
            )
        status = str(review.get("status") or "")
        if status in {"enqueueing", "queued", "running"}:
            return AdapterSyncResult(status="running")
        if status == "success":
            analysis = _loads_json(review.get("analysis_result_json"), {})
            report = analysis.get("table_batch_report") if isinstance(analysis, dict) else None
            if not isinstance(report, dict) or str(report.get("schema_version") or "") != "v2":
                return AdapterSyncResult(
                    status="failed",
                    error_json=_public_internal_error("table batch report is missing"),
                    completed_at=review.get("ended_at") or utc_now_iso(),
                )
            result = {
                "result_schema_version": str(review.get("result_schema_version") or "table_batch_report_v2"),
                "summary": _strip_internal_result_keys(report.get("summary") or {}),
                "human_facing_views": _strip_internal_result_keys(report.get("human_facing_views") or {}),
                "table_batch_report": _strip_internal_result_keys(report),
            }
            return AdapterSyncResult(status="succeeded", result_json=result, completed_at=review.get("ended_at"))
        if status == "cancelled":
            return AdapterSyncResult(status="cancelled", completed_at=review.get("ended_at") or utc_now_iso())
        if status == "blocked":
            return AdapterSyncResult(
                status="failed",
                error_json=_public_internal_blocked(str(review.get("overall_summary") or review.get("error_text") or "internal review blocked")),
                completed_at=review.get("ended_at") or utc_now_iso(),
            )
        return AdapterSyncResult(
            status="failed",
            error_json=_public_internal_error(str(review.get("error_text") or "internal review failed")),
            completed_at=review.get("ended_at") or utc_now_iso(),
        )


class ClinicalPrescriptionReviewAdapter(CaseReviewPdfAdapter):
    adapter_kind = CLINICAL_PRESCRIPTION_REVIEW_ADAPTER_KIND

    def submit_or_run(self, conn: Any, run_row: dict[str, Any], artifacts: list[dict[str, Any]]) -> AdapterRunRef:
        if artifacts:
            raise ValueError("clinical_prescription_review does not accept file artifacts")
        runtime_options = _loads_json(run_row.get("runtime_options_json"), {})
        if not isinstance(runtime_options, dict):
            runtime_options = {}
        request = _loads_json(run_row.get("request_json"), {})
        if not isinstance(request, dict):
            request = {}
        input_payload = request.get("input") if isinstance(request.get("input"), dict) else {}
        validation_errors = validate_prescription_review_input(input_payload)
        if validation_errors:
            raise ValueError(str(validation_errors[0].get("message") or "invalid prescription review input"))

        selected_skill_ids = _normalize_string_list(runtime_options.get("selected_skill_ids"))
        if not selected_skill_ids and run_row.get("skill_id"):
            selected_skill_ids = [str(run_row.get("skill_id"))]
        kb_doc_ids = _normalize_string_list(runtime_options.get("kb_doc_ids"))
        if not kb_doc_ids:
            raise ValueError("clinical_prescription_review requires kb_doc_ids")
        if not str(run_row.get("skill_version_id") or "").strip():
            raise ValueError("clinical_prescription_review requires skill_version_id")

        from app.services.review_service import submit_external_prescription_json_review

        result = asyncio.run(
            submit_external_prescription_json_review(
                conn,
                tenant_id=str(run_row.get("tenant_id") or ""),
                facade_user_id=str(run_row.get("facade_user_id") or ""),
                external_run_id=str(run_row.get("external_run_id") or ""),
                exposure_id=str(run_row.get("exposure_id") or ""),
                selected_skill_ids=selected_skill_ids,
                skill_version_id=str(run_row.get("skill_version_id") or ""),
                kb_doc_ids=kb_doc_ids,
                prescription_json=input_payload,
                mode=str(run_row.get("mode") or ""),
                idempotency_key=str(run_row.get("idempotency_key") or "") or None,
                request_options={
                    "runtime_options": runtime_options,
                    "job_id": input_payload.get("job_id"),
                    "user_id": input_payload.get("user_id"),
                },
            )
        )
        run_id = str(result.get("run_id") or "")
        if not run_id:
            raise RuntimeError("prescription review helper did not return run_id")
        return AdapterRunRef(kind="review_run", run_id=run_id)

    def sync_status(self, conn: Any, run_row: dict[str, Any]) -> AdapterSyncResult:
        ref = _loads_json(run_row.get("internal_run_ref_json"), {})
        if not isinstance(ref, dict) or ref.get("kind") != "review_run" or not ref.get("run_id"):
            return AdapterSyncResult(
                status="failed",
                error_json=_public_internal_error("missing internal review run reference"),
                completed_at=utc_now_iso(),
            )
        review = fetch_one(
            conn,
            """
            SELECT run_id, status, result_schema_version, analysis_result_json,
                   error_text, overall_summary, ended_at
            FROM review_runs
            WHERE run_id = %s
            """,
            (ref["run_id"],),
        )
        if not review:
            return AdapterSyncResult(
                status="failed",
                error_json=_public_internal_error("internal review run not found"),
                completed_at=utc_now_iso(),
            )
        status = str(review.get("status") or "")
        if status in {"enqueueing", "queued", "running"}:
            return AdapterSyncResult(status="running")
        if status == "success":
            analysis = _loads_json(review.get("analysis_result_json"), {})
            if not isinstance(analysis, dict):
                analysis = {}
            request = _loads_json(run_row.get("request_json"), {})
            input_payload = request.get("input") if isinstance(request, dict) and isinstance(request.get("input"), dict) else {}
            result = project_prescription_review_to_record_findings(
                analysis,
                input_payload,
                {
                    **run_row,
                    "ended_at": review.get("ended_at"),
                    "completed_at": review.get("ended_at"),
                },
            )
            return AdapterSyncResult(status="succeeded", result_json=result, completed_at=review.get("ended_at"))
        if status == "cancelled":
            return AdapterSyncResult(status="cancelled", completed_at=review.get("ended_at") or utc_now_iso())
        if status == "blocked":
            return AdapterSyncResult(
                status="failed",
                error_json=_public_internal_blocked(str(review.get("overall_summary") or review.get("error_text") or "internal review blocked")),
                completed_at=review.get("ended_at") or utc_now_iso(),
            )
        return AdapterSyncResult(
            status="failed",
            error_json=_public_internal_error(str(review.get("error_text") or "internal review failed")),
            completed_at=review.get("ended_at") or utc_now_iso(),
        )


_ADAPTERS: dict[str, ExternalSkillAdapter] = {
    GeneralJsonSkillAdapter.adapter_kind: GeneralJsonSkillAdapter(),
    GeneralFileSkillAdapter.adapter_kind: GeneralFileSkillAdapter(),
    CaseReviewPdfAdapter.adapter_kind: CaseReviewPdfAdapter(),
    ClinicalTableBatchAdapter.adapter_kind: ClinicalTableBatchAdapter(),
    ClinicalPrescriptionReviewAdapter.adapter_kind: ClinicalPrescriptionReviewAdapter(),
}


def get_adapter(adapter_kind: str) -> ExternalSkillAdapter | None:
    return _ADAPTERS.get(str(adapter_kind or ""))
