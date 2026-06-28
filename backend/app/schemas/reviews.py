from __future__ import annotations

from datetime import date, datetime
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field

# Deprecated: prefer skill_ids for new code paths.
# Kept for backward compatibility with graph internals and legacy API callers.
ReviewType = Literal[
    "stroke_medication_review",
    "pneumonia_medication_review",
    "ppi_medication_review",
    "antibiotic_medication_review",
    "medication_analysis_case_review",
    "chart_qc_case_review",
    "followup_plan",
]

RunStatus = Literal["enqueueing", "queued", "running", "success", "failed", "blocked", "cancelled", "partial_failed"]
CaseSkillRunStatus = Literal["pending", "running", "succeeded", "failed", "cancelled"]
FinalOutcome = Literal["normal", "insufficient_info", "blocked"]
FindingType = Literal[
    "issue", "needs_plan", "ok", "insufficient",
    # Legacy values kept for backward compatibility
    "reasonable", "unreasonable", "to_verify", "insufficient_info",
]
RiskLevel = Literal["high", "medium", "low"]


class PatientContext(BaseModel):
    chief_complaint: Optional[str] = None
    known_allergies: Optional[str] = None
    comorbidities: list[str] = Field(default_factory=list)
    manual_notes: Optional[str] = None


class RuntimeOptions(BaseModel):
    strict_mode: bool = True
    evidence_detail_level: Literal["brief", "full"] = "full"
    allow_insufficient_judgement: bool = True
    allow_case_only: bool = False
    rebuild_medical_record_map: bool = False
    strict_high_risk_gate: bool = True
    cross_bucket_dedup: bool = True
    selected_skill_ids: list[str] = Field(default_factory=list)
    skill_run_context: dict = Field(default_factory=dict)
    debug_override_reason: Optional[str] = None
    debug_override_authorized: bool = False
    debug_override_actor: Optional[str] = None
    debug_override_source: Optional[str] = None
    debug_override_requested_at: Optional[str] = None


class CreateReviewRequest(BaseModel):
    case_name: str
    patient_id_masked: str
    file_ids: list[str]
    source_type: Literal["outpatient", "inpatient", "other"] = "other"
    visit_date: Optional[date] = None
    skill_ids: list[str] = Field(default_factory=list)
    review_types: Optional[list[str]] = None  # deprecated — kept for backward compat
    patient_context: PatientContext = Field(default_factory=PatientContext)
    runtime_options: RuntimeOptions = Field(default_factory=RuntimeOptions)


class RetryReviewRequest(BaseModel):
    reason: str = "manual_retry"


class CaseSkillRunResponse(BaseModel):
    case_skill_run_id: str
    review_run_id: str
    skill_id: Optional[str] = None
    skill_version_id: Optional[str] = None
    version_label: Optional[str] = None
    capability_type: str
    status: CaseSkillRunStatus
    sequence_no: int
    attempt_no: int
    is_active: bool
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    error_text: Optional[str] = None
    catalog_hash: Optional[str] = None


class RetryCaseSkillRunRequest(BaseModel):
    reason: Optional[str] = None


class RetryCaseSkillRunResponse(BaseModel):
    previous_case_skill_run_id: str
    new_case_skill_run_id: str
    status: Literal["pending"] = "pending"
    attempt_no: int


class SkillProgressEvent(BaseModel):
    event_type: Literal[
        "skill_started",
        "skill_succeeded",
        "skill_failed",
        "skill_cancelled",
        "skill_retry_enqueued",
        "worker_heartbeat",
    ]
    case_skill_run_id: Optional[str] = None
    skill_id: Optional[str] = None
    capability_type: Optional[str] = None
    attempt_no: Optional[int] = None
    sequence_no: Optional[int] = None
    error_text: Optional[str] = None


class ReviewListItem(BaseModel):
    run_id: str
    runner_scope: Optional[str] = None
    primary_skill_id: Optional[str] = None
    skill_name: str = ""
    skill_code: str = ""
    case_name: str
    display_title: str = ""
    display_subtitle: str = ""
    patient_id_masked: str
    review_types: list[ReviewType]
    status: RunStatus
    final_outcome: FinalOutcome
    created_at: str
    duration_ms: Optional[int] = None
    operator: str = "system"
    engine_profile: str = "medical_strict"


class EvidenceItem(BaseModel):
    evidence_id: str
    doc_title: str
    doc_version: Optional[str] = None
    page_no: Optional[int] = None
    paragraph_id: Optional[str] = None
    quote_text: str
    source_scope: Optional[str] = None
    source_kind: Optional[str] = None
    source_id: Optional[str] = None
    source_chunk_id: Optional[str] = None
    retrieval_score: Optional[float] = None


class FindingItem(BaseModel):
    finding_id: str
    finding_type: FindingType
    medication_name: Optional[str] = None
    conclusion_text: Optional[str] = None
    citation_summary: list[str] = Field(default_factory=list)
    risk_level: Optional[RiskLevel] = None
    trigger_conditions: Optional[Union[Dict[str, Any], List[Union[str, Dict[str, Any]]]]] = None
    dedupe_key: Optional[str] = None
    target_medications: list[str] = Field(default_factory=list)
    reasoning_path: Optional[str] = None
    recommendation: Optional[str] = None
    confidence_score: Optional[float] = None
    blocked: bool = False
    evidence: list[EvidenceItem] = Field(default_factory=list)


class DoctorReportItem(BaseModel):
    finding_id: str
    finding_type: str
    risk_level: Optional[RiskLevel] = None
    problem: str
    reason: str
    plain_reason: Optional[str] = None
    recommendation: str
    case_condition: Optional[str] = None
    regimen: Optional[str] = None
    guideline_clause: Optional[str] = None
    conflict_point: Optional[str] = None
    dedupe_key: Optional[str] = None
    target_medications: list[str] = Field(default_factory=list)
    case_evidence: list[str] = Field(default_factory=list)
    kb_evidence: list[str] = Field(default_factory=list)


class DoctorReport(BaseModel):
    headline: str
    counts: dict[str, int] = Field(default_factory=dict)
    items: list[DoctorReportItem] = Field(default_factory=list)
    markdown: str


class SkillVersionBundleItem(BaseModel):
    review_type: Optional[str] = None
    skill_id: Optional[str] = None
    skill_version_id: Optional[str] = None
    version_label: Optional[str] = None
    capability_type: Optional[str] = None
    row_source: Optional[str] = None


class ReviewDetailResponse(BaseModel):
    run_id: str
    case_name: Optional[str] = None
    patient_id_masked: Optional[str] = None
    review_types: list[ReviewType] = Field(default_factory=list)
    status: RunStatus
    final_outcome: FinalOutcome
    overall_risk_level: Optional[RiskLevel] = None
    overall_summary: Optional[str] = None
    errors: list[dict] = Field(default_factory=list)
    warnings: list[dict] = Field(default_factory=list)
    model_info: str
    skill_versions_used: list[str]
    skill_version_bundle: list[SkillVersionBundleItem] = Field(default_factory=list)
    kb_snapshot_id: Optional[str] = None
    findings: list[FindingItem]
    doctor_report: Optional[DoctorReport] = None
    engine_profile: str = "medical_strict"


class AggregatedFindingItem(BaseModel):
    """P1-1: Single source of truth for aggregated finding schema.

    Used for persistence (aggregated_findings_json) and doctor report rendering.
    """
    model_config = ConfigDict(extra="ignore")

    rule_id: str = ""
    finding_id: str = ""
    finding_type: str = "insufficient"
    risk_level: Optional[RiskLevel] = "low"
    medication_name: Optional[str] = None
    target_medication: Optional[str] = None
    target_medications: list[str] = Field(default_factory=list)
    conclusion: Optional[str] = None
    conclusion_text: Optional[str] = None
    reasoning_path: Optional[str] = None
    recommendation: Optional[str] = None
    missing_fact: Optional[str] = None
    confidence_score: Optional[float] = None
    blocked: bool = False
    trigger_conditions: Optional[Union[Dict[str, Any], List[Union[str, Dict[str, Any]]]]] = None
    payload: dict[str, Any] = Field(default_factory=dict)
    evidence: list[dict] = Field(default_factory=list)
    case_evidence: list[str] = Field(default_factory=list)
    kb_evidence: list[str] = Field(default_factory=list)
    dedupe_key: Optional[str] = None
    title: Optional[str] = None
    review_type: Optional[str] = None
    source_unit: Optional[str] = None
    source_unit_idx: Optional[int] = None
    checkpoint_id: Optional[str] = None
    checkpoint_severity: Optional[str] = None
    status: Optional[str] = None
    verifier_status: Optional[str] = None
    suppressed_reason: Optional[str] = None
    pre_suppress_finding_type: Optional[str] = None
    suppressed_original_reasoning_path: Optional[str] = None
    suppressed_original_conclusion: Optional[str] = None
    suppressed_original_recommendation: Optional[str] = None
    suppressed_by_rule_gate: Optional[bool] = None
    catalog_id_at_run: Optional[str] = None
    catalog_version_at_run: Optional[str] = None
    catalog_hash_at_run: Optional[str] = None
    facts_contract_id_at_run: Optional[str] = None
    report_template_id_at_run: Optional[str] = None


class ExportFormat(BaseModel):
    format: Literal["pdf", "markdown", "doctor_markdown"] = "markdown"
