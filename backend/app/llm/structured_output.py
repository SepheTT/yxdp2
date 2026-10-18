from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


class ExtractPatientFactsResult(BaseModel):
    manual_notes: Optional[str] = None
    chief_complaint: Optional[str] = None
    known_allergies: Optional[str] = None
    comorbidities: List[str] = Field(default_factory=list)
    text_length: int = 0
    missing_fields: List[str] = Field(default_factory=list)


class EvidenceRerankResult(BaseModel):
    selected_chunk_ids: List[str] = Field(default_factory=list)
    rationale: str = ""


class ReportGenerationResult(BaseModel):
    overall_summary: str
    overall_risk_level: Literal["high", "medium", "low"]


class FindingAssessmentResult(BaseModel):
    finding_type: Literal[
        "issue", "needs_plan", "ok", "insufficient",
        # Legacy values accepted during migration
        "reasonable", "unreasonable", "to_verify", "insufficient_info",
    ] = "needs_plan"
    risk_level: Literal["high", "medium", "low"] = "medium"
    reasoning_path: str = ""
    recommendation: str = ""
    confidence_score: float = 0.7


class SkillCompileResult(BaseModel):
    compiled_at: str
    intent: Optional[str] = None
    rules: List[Dict[str, Any]] = Field(default_factory=list)
    risk_mapping: List[Dict[str, Any]] = Field(default_factory=list)


# --- Phase 1: Map-Reduce document understanding ---


class MedicationItem(BaseModel):
    name: str
    dose: Optional[str] = None
    frequency: Optional[str] = None
    route: Optional[str] = None
    start: Optional[str] = None
    stop: Optional[str] = None
    source: Optional[str] = None


class MedicationChange(BaseModel):
    drug_name: str
    change_type: Literal["started", "stopped", "dose_changed", "switched", "added"] = "started"
    time: Optional[str] = None
    reason: Optional[str] = None
    source_quote: Optional[str] = None


class AdverseEvent(BaseModel):
    event: str
    time: Optional[str] = None
    severity: Optional[str] = None
    related_drug: Optional[str] = None
    action_taken: Optional[str] = None
    source_quote: Optional[str] = None


class LabResult(BaseModel):
    item: str
    value: Optional[str] = None
    unit: Optional[str] = None
    time: Optional[str] = None


class CourseEvent(BaseModel):
    time: Optional[str] = None
    event: str


class ExtractSegmentFactsResult(BaseModel):
    diagnoses: List[str] = Field(default_factory=list)
    medications: List[MedicationItem] = Field(default_factory=list)
    medication_changes: List[MedicationChange] = Field(default_factory=list)
    adverse_events: List[AdverseEvent] = Field(default_factory=list)
    lab_results: List[LabResult] = Field(default_factory=list)
    vitals: List[Dict[str, Any]] = Field(default_factory=list)
    procedures: List[str] = Field(default_factory=list)
    course_events: List[CourseEvent] = Field(default_factory=list)
    allergies: Optional[str] = None
    comorbidities: List[str] = Field(default_factory=list)
    chief_complaint: Optional[str] = None
    discharge_medications: List[MedicationItem] = Field(default_factory=list)
    followup_plan: Optional[str] = None


# --- Phase 2: Skill-driven LLM reasoning ---


class SkillFinding(BaseModel):
    rule_id: str = ""
    finding_type: Literal[
        "issue", "needs_plan", "ok", "insufficient",
        # Legacy values accepted during migration
        "reasonable", "unreasonable", "to_verify", "insufficient_info",
    ] = "needs_plan"
    risk_level: Literal["high", "medium", "low"] = "medium"
    target_medication: Optional[str] = None
    target_medications: List[str] = Field(default_factory=list)
    reasoning_path: str = ""
    recommendation: str = ""
    evidence_queries: List[str] = Field(default_factory=list)
    evidence_spans: List[str] = Field(default_factory=list)
    dedupe_key: Optional[str] = None
    confidence_score: float = 0.7


class SkillReasoningResult(BaseModel):
    findings: List[SkillFinding] = Field(default_factory=list)


class StrategyReviewResult(BaseModel):
    strategy_summary: str = ""
    revisions: List[Dict[str, Any]] = Field(default_factory=list)
