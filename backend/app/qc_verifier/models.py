"""Typed payloads for the Chart QC catalog verifier."""
from __future__ import annotations

from typing import Any, Literal, TypedDict


QcType = Literal["form_qc", "content_qc", "cross_document_qc"]
SubjectType = Literal["document", "section", "bundle", "case"]
Status = Literal["pass", "fail", "na", "blocked"]
VerifierStatus = Literal["confirmed", "needs_review", "suppressed"]


class VerifierCandidate(TypedDict, total=False):
    candidate_id: str
    rule_code: str
    qc_type: QcType
    subject_type: SubjectType
    subject_ref: str | None
    chart_document_id: str | None
    chart_section_id: str | None
    source_file_id: str | None
    bundle_fingerprint: str | None
    candidate_title: str | None
    candidate_detail: str | None
    reasoning_path: str | None
    recommendation: str | None
    confidence: float | None
    checker_outcome: Literal["pass", "fail", "na", "blocked"] | None
    evidence_quotes: list[dict[str, Any]]
    source_finding: dict[str, Any] | None


class VerifierFinding(TypedDict, total=False):
    verifier_row_id: str
    source_candidate_id: str | None
    source_finding_id: str | None
    rule_code: str
    rule_name: str | None
    rule_summary: str | None
    severity: str | None
    qc_type: QcType
    subject_type: SubjectType
    subject_ref: str | None
    chart_document_id: str | None
    chart_section_id: str | None
    source_file_id: str | None
    bundle_fingerprint: str | None
    status: Status
    verifier_status: VerifierStatus
    suppressed_reason: str | None
    finding_title: str | None
    finding_detail: str | None
    recommended_action: str | None
    confidence: float | None
    evidence_anchors: list[dict[str, Any]]
    step_results: list[dict[str, Any]]
    finding_fingerprint: str
    created_at: str | None
    warnings: list[dict[str, Any]]
