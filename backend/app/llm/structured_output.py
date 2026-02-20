from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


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
    finding_type: Literal["reasonable", "unreasonable", "to_verify", "insufficient_info"] = "to_verify"
    risk_level: Literal["high", "medium", "low"] = "medium"
    reasoning_path: str = ""
    recommendation: str = ""
    confidence_score: float = 0.7


class SkillCompileResult(BaseModel):
    compiled_at: str
    intent: Optional[str] = None
    rules: List[Dict[str, Any]] = Field(default_factory=list)
    risk_mapping: List[Dict[str, Any]] = Field(default_factory=list)
