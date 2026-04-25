from __future__ import annotations

from typing import Any, Literal, TypedDict


COMPILER_VERSION = "chart_qc_report_compiler_v1"
SHADOW_SCHEMA_VERSION = "chart_qc_v2_phase_d_shadow"

QcType = Literal["form_qc", "content_qc", "cross_document_qc"]
SubjectType = Literal["document", "section", "bundle", "case"]
Status = Literal["pass", "fail", "na", "blocked"]
VerifierStatus = Literal["confirmed", "needs_review", "suppressed"]


class ReportInputs(TypedDict, total=False):
    review_run_id: str
    qc_run_id: str
    catalog_hash: str | None
    case_id: str | None
    review_types: list[str]
    findings: list[dict[str, Any]]
    aggregated_findings: list[dict[str, Any]]
    missing_facts_raw: dict[str, Any]
    chart_assets: dict[str, Any]
    findings_subject: dict[str, dict[str, Any]]
    evidence_anchors: dict[str, dict[str, Any]]
    findings_index: dict[str, dict[str, Any]]
    coverage: dict[str, Any]
    unknown_documents: list[dict[str, Any]]
    catalog_shadow: dict[str, Any] | None
    compiler_version: str
    warnings: list[dict[str, Any]]


class ReportPayload(TypedDict, total=False):
    compiler_version: str
    catalog_hash: str | None
    review_run_id: str
    case_id: str | None
    review_types: list[str]
    qc_run_id: str
    qc_findings: list[dict[str, Any]]
    qc_evidence: list[dict[str, Any]]
    qc_finding_targets: list[dict[str, Any]]
    findings_subject: dict[str, dict[str, Any]]
    evidence_anchors: dict[str, dict[str, Any]]
    findings_index: dict[str, dict[str, Any]]
    coverage: dict[str, Any]
    unknown_documents: list[dict[str, Any]]
    summary: dict[str, Any]
    warnings: list[dict[str, Any]]
