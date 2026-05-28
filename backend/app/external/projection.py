from __future__ import annotations

INTERNAL_RESULT_PROJECTION_DENYLIST = frozenset(
    {
        "general_run_id",
        "review_run_id",
        "run_id",
        "case_id",
        "file_id",
        "storage_key",
        "stored_path",
        "internal_error",
    }
)

CASE_REVIEW_REPORT_SCHEMA_VERSION = "case_review_report/v1"
RECORD_FINDINGS_SCHEMA_VERSION = "record_findings_v1"
ARTIFACT_JSON_RESULT_SHAPE = "artifact_json"
ARTIFACT_JSON_OUTPUT_SCHEMA_VERSION = "external-output/v1"
CASE_REVIEW_ACTIONABLE_FINDING_TYPES = frozenset(
    {
        "issue",
        "unreasonable",
        "needs_plan",
        "to_verify",
        "insufficient",
        "insufficient_info",
    }
)


def normalize_finding_type(value: object) -> str:
    return str(value or "").strip().lower()


def is_case_review_actionable_finding(finding: dict) -> bool:
    finding_type = normalize_finding_type(finding.get("finding_type"))
    return finding_type in CASE_REVIEW_ACTIONABLE_FINDING_TYPES or bool(finding.get("blocked"))


def external_output_schema_for_result_shape(
    result_shape: object,
    *,
    adapter_kind: str = "",
    result_artifact_path: object = None,
    result_schema_version: object = None,
) -> dict:
    shape = str(result_shape or "").strip()
    if shape == ARTIFACT_JSON_RESULT_SHAPE:
        schema = {
            "schema_version": ARTIFACT_JSON_OUTPUT_SCHEMA_VERSION,
            "result_shape": ARTIFACT_JSON_RESULT_SHAPE,
            "default_projection": ARTIFACT_JSON_RESULT_SHAPE,
            "includes_markdown": True,
            "fields": {
                "schema_version": "string",
                "warnings": "array<object>",
            },
        }
        artifact_path = str(result_artifact_path or "").strip()
        schema_version = str(result_schema_version or "").strip()
        if artifact_path:
            schema["result_artifact_path"] = artifact_path
        if schema_version:
            schema["result_schema_version"] = schema_version
        return schema
    if adapter_kind == "clinical_table_batch" or shape == "table_batch_report":
        return {
            "schema_version": "external-output/v1",
            "result_shape": "table_batch_report",
            "result_schema_version": "table_batch_report_v2",
            "default_projection": "table_batch_report",
            "includes_markdown": False,
            "fields": {
                "result_schema_version": "table_batch_report_v2",
                "summary": "object",
                "human_facing_views": "object",
                "table_batch_report": "object",
            },
        }
    if adapter_kind == "case_review_pdf" or shape == "case_review_report":
        return {
            "schema_version": "external-output/v1",
            "result_shape": "case_review_report",
            "result_schema_version": CASE_REVIEW_REPORT_SCHEMA_VERSION,
            "default_projection": "actionable_findings",
            "includes_markdown": False,
            "finding_filter": sorted(CASE_REVIEW_ACTIONABLE_FINDING_TYPES),
            "fields": {
                "schema_version": CASE_REVIEW_REPORT_SCHEMA_VERSION,
                "final_outcome": "string|null",
                "overall_risk_level": "string|null",
                "overall_summary": "string|null",
                "counts": "object",
                "actionable_findings": "array<object>",
                "findings": "array<object>; compatibility alias of actionable_findings",
                "rule_results": (
                    "array<object>; full checkpoint/rule results including pass, issue, na, "
                    "insufficient_info, skipped, and error; includes caller aliases "
                    "evaluationId/evaluationName/standardId/standardName/result/reason/conclusion"
                ),
                "doctor_report": "object|null; structured summary only, markdown omitted",
                "artifacts": "array<object>",
            },
        }
    if adapter_kind == "clinical_prescription_review" or shape == "record_findings":
        return {
            "schema_version": "external-output/v1",
            "result_shape": "record_findings",
            "result_schema_version": RECORD_FINDINGS_SCHEMA_VERSION,
            "default_projection": "record_findings",
            "includes_markdown": False,
            "fields": {
                "result_schema_version": RECORD_FINDINGS_SCHEMA_VERSION,
                "task_id": "string",
                "job_id": "string|null",
                "user_id": "string|null",
                "status": "accepted|processing|completed|failed|expired|cancelled",
                "progress": "integer",
                "record_count": "integer",
                "completed_count": "integer",
                "failed_count": "integer",
                "finding_count": "integer",
                "records": "array<object>; each record contains findings with conclusion, trigger_reason, actual, expected, violations, recommendation, action_recommendation, and evidence",
                "error_code": "string|null",
                "error_message": "string|null",
                "retryable": "boolean",
                "updated_at": "string|null",
            },
        }
    return {
        "schema_version": "external-output/v1",
        "result_shape": shape or None,
    }


def normalize_external_output_schema(raw: object, *, adapter_kind: str = "") -> dict:
    if isinstance(raw, dict):
        result_shape = raw.get("result_shape")
        if (
            adapter_kind in {"case_review_pdf", "clinical_table_batch", "clinical_prescription_review"}
            or result_shape in {"case_review_report", "table_batch_report", "record_findings", ARTIFACT_JSON_RESULT_SHAPE}
        ):
            normalized = external_output_schema_for_result_shape(
                result_shape,
                adapter_kind=adapter_kind,
                result_artifact_path=raw.get("result_artifact_path"),
                result_schema_version=raw.get("result_schema_version"),
            )
            # Preserve unknown metadata while letting the current contract fix the public shape.
            return {**raw, **normalized}
        return raw
    return external_output_schema_for_result_shape(None, adapter_kind=adapter_kind)
