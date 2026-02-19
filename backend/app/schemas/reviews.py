from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, Field

ReviewType = Literal[
    "stroke_medication_review",
    "pneumonia_medication_review",
    "ppi_medication_review",
    "antibiotic_medication_review",
]

RunStatus = Literal["queued", "running", "success", "failed", "blocked"]
FinalOutcome = Literal["normal", "insufficient_info"]
FindingType = Literal["reasonable", "unreasonable", "to_verify", "insufficient_info"]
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


class CreateReviewRequest(BaseModel):
    case_name: str
    patient_id_masked: str
    file_ids: list[str]
    source_type: Literal["outpatient", "inpatient", "other"] = "other"
    visit_date: Optional[date] = None
    review_types: list[ReviewType]
    patient_context: PatientContext = Field(default_factory=PatientContext)
    runtime_options: RuntimeOptions = Field(default_factory=RuntimeOptions)


class RetryReviewRequest(BaseModel):
    reason: str = "manual_retry"


class ReviewListItem(BaseModel):
    run_id: str
    case_name: str
    patient_id_masked: str
    review_types: list[ReviewType]
    status: RunStatus
    final_outcome: FinalOutcome
    created_at: str
    duration_ms: Optional[int] = None
    operator: str = "system"


class EvidenceItem(BaseModel):
    evidence_id: str
    doc_title: str
    doc_version: Optional[str] = None
    page_no: Optional[int] = None
    paragraph_id: Optional[str] = None
    quote_text: str
    retrieval_score: Optional[float] = None


class FindingItem(BaseModel):
    finding_id: str
    finding_type: FindingType
    risk_level: Optional[RiskLevel] = None
    trigger_conditions: list[str] = Field(default_factory=list)
    reasoning_path: Optional[str] = None
    recommendation: Optional[str] = None
    confidence_score: Optional[float] = None
    blocked: bool = False
    evidence: list[EvidenceItem] = Field(default_factory=list)


class ReviewDetailResponse(BaseModel):
    run_id: str
    status: RunStatus
    final_outcome: FinalOutcome
    overall_risk_level: Optional[RiskLevel] = None
    overall_summary: Optional[str] = None
    model_info: str
    skill_versions_used: list[str]
    kb_snapshot_id: Optional[str] = None
    findings: list[FindingItem]


class ExportFormat(BaseModel):
    format: Literal["pdf", "markdown"] = "markdown"
