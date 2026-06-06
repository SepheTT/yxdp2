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


class ChartQc0603EvidenceRef(BaseModel):
    source_kind: Literal["document_quote", "medical_record_map"] = "document_quote"
    doc_id: Optional[str] = None
    quote: Optional[str] = None
    inventory_label: Optional[str] = None
    page: Optional[int] = None
    note: Optional[str] = None


class ChartQc0603ProblemItem(BaseModel):
    label: str = ""
    detail: str = ""
    missing_target: Optional[str] = None
    claimed_absent_term: Optional[str] = None
    evidence_refs: List[ChartQc0603EvidenceRef] = Field(default_factory=list)

    @field_validator("evidence_refs", mode="before")
    @classmethod
    def _coerce_evidence_refs(cls, value: Any) -> Any:
        return _coerce_chart_qc_0603_evidence_refs(value)


class ChartQc0603RuleResult(BaseModel):
    code: str = ""
    status: Literal["pass", "issue", "na", "review_needed"] = "review_needed"
    summary: str = ""
    reasoning: str = ""
    missing_target: Optional[str] = None
    claimed_absent_term: Optional[str] = None
    problem_items: List[ChartQc0603ProblemItem] = Field(default_factory=list)
    evidence_refs: List[ChartQc0603EvidenceRef] = Field(default_factory=list)
    confidence: float = 0.5

    @field_validator("problem_items", mode="before")
    @classmethod
    def _coerce_problem_items(cls, value: Any) -> Any:
        if value in (None, ""):
            return []
        if isinstance(value, list):
            return [_coerce_chart_qc_0603_problem_item(item) for item in value]
        if isinstance(value, str):
            return [_coerce_chart_qc_0603_problem_item(value)]
        if isinstance(value, dict):
            if any(key in value for key in ("label", "detail", "evidence_refs")):
                return [value]
            return [
                _coerce_chart_qc_0603_problem_item({"label": str(label), "detail": str(detail)})
                for label, detail in value.items()
            ]
        return []

    @field_validator("evidence_refs", mode="before")
    @classmethod
    def _coerce_evidence_refs(cls, value: Any) -> Any:
        return _coerce_chart_qc_0603_evidence_refs(value)


class ChartQc0603ReviewResult(BaseModel):
    results: List[ChartQc0603RuleResult] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _coerce_top_level_result(cls, value: Any) -> Any:
        if isinstance(value, dict) and "results" not in value:
            if any(key in value for key in ("code", "status", "summary", "reasoning")):
                return {"results": [value]}
            normalized = []
            for code, result in value.items():
                if isinstance(result, dict):
                    normalized.append({"code": str(code), **result})
            if normalized:
                return {"results": normalized}
        return value

    @field_validator("results", mode="before")
    @classmethod
    def _coerce_results(cls, value: Any) -> Any:
        if value in (None, ""):
            return []
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            if any(key in value for key in ("code", "status", "summary", "reasoning")):
                return [value]
            normalized = []
            for code, result in value.items():
                if isinstance(result, dict):
                    normalized.append({"code": str(code), **result})
                else:
                    normalized.append({"code": str(code), "status": "review_needed", "summary": str(result)})
            return normalized
        return []


class ChartQc0603MapDocument(BaseModel):
    doc_id: str = ""
    doc_type: str = ""
    title: str = ""
    start_page: Optional[int] = None
    start_line: Optional[int] = None
    end_page: Optional[int] = None
    end_line: Optional[int] = None
    evidence_quote: str = ""
    confidence: float = 0.5
    uncertain_reason: Optional[str] = None

    @field_validator("doc_id", "doc_type", "title", "evidence_quote", mode="before")
    @classmethod
    def _coerce_text_fields(cls, value: Any) -> Any:
        if value is None:
            return ""
        return str(value)


class ChartQc0603MapFact(BaseModel):
    fact_key: str = ""
    label: str = ""
    value: Any = None
    value_text: str = ""
    doc_id: Optional[str] = None
    page: Optional[int] = None
    line: Optional[int] = None
    evidence_quote: str = ""
    confidence: float = 0.5
    uncertain_reason: Optional[str] = None

    @field_validator("fact_key", "label", "value_text", "doc_id", "evidence_quote", mode="before")
    @classmethod
    def _coerce_text_fields(cls, value: Any) -> Any:
        if value is None:
            return ""
        return str(value)


class ChartQc0603MapTimelineEvent(BaseModel):
    event_key: str = ""
    label: str = ""
    time_text: str = ""
    doc_id: Optional[str] = None
    page: Optional[int] = None
    line: Optional[int] = None
    evidence_quote: str = ""
    confidence: float = 0.5
    uncertain_reason: Optional[str] = None

    @field_validator("event_key", "label", "time_text", "doc_id", "evidence_quote", mode="before")
    @classmethod
    def _coerce_text_fields(cls, value: Any) -> Any:
        if value is None:
            return ""
        return str(value)


class ChartQc0603MapBuilderResult(BaseModel):
    documents: List[ChartQc0603MapDocument] = Field(default_factory=list)
    document_inventory: List[Dict[str, Any]] = Field(default_factory=list)
    possible_case_features: Dict[str, Any] = Field(default_factory=dict)
    case_features: Dict[str, Any] = Field(default_factory=dict)
    extracted_facts: List[ChartQc0603MapFact] = Field(default_factory=list)
    qc_ready_facts: List[ChartQc0603MapFact] = Field(default_factory=list)
    timeline: List[ChartQc0603MapTimelineEvent] = Field(default_factory=list)
    warnings: List[Dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _coerce_common_wrappers(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return {}
        for key in ("medical_record_map", "map", "result"):
            nested = value.get(key)
            if isinstance(nested, dict) and any(
                field in nested
                for field in ("documents", "document_inventory", "extracted_facts", "qc_ready_facts", "timeline")
            ):
                merged = {**nested}
                for passthrough in ("warnings",):
                    if passthrough in value and passthrough not in merged:
                        merged[passthrough] = value[passthrough]
                return merged
        return value

    @field_validator("documents", mode="before")
    @classmethod
    def _coerce_documents(cls, value: Any) -> Any:
        if value in (None, ""):
            return []
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            return [
                {"doc_id": str(key), **item} if isinstance(item, dict) else {"doc_id": str(key), "title": str(item)}
                for key, item in value.items()
            ]
        return []

    @field_validator("document_inventory", mode="before")
    @classmethod
    def _coerce_document_inventory(cls, value: Any) -> Any:
        if value in (None, ""):
            return []
        if isinstance(value, list):
            normalized = []
            for item in value:
                if isinstance(item, dict):
                    normalized.append(item)
                    continue
                text = str(item or "").strip()
                if text:
                    normalized.append(
                        {
                            "label": text,
                            "status": "uncertain",
                            "confidence": 0.5,
                            "uncertain_reason": "LLM 以字符串返回文书清单项，已降级为不确定。",
                        }
                    )
            return normalized
        if isinstance(value, dict):
            normalized = []
            for key, item in value.items():
                if isinstance(item, dict):
                    normalized.append({"label": str(key), **item})
                else:
                    normalized.append({"label": str(key), "status": str(item), "confidence": 0.5})
            return normalized
        text = str(value or "").strip()
        if text:
            return [{"label": text, "status": "uncertain", "confidence": 0.5}]
        return []

    @field_validator("extracted_facts", "qc_ready_facts", "timeline", mode="before")
    @classmethod
    def _coerce_named_items(cls, value: Any) -> Any:
        if value in (None, ""):
            return []
        if isinstance(value, list):
            return value
        if isinstance(value, dict):
            normalized = []
            for key, item in value.items():
                if isinstance(item, dict):
                    normalized.append({"fact_key": str(key), "event_key": str(key), **item})
                else:
                    normalized.append({"fact_key": str(key), "event_key": str(key), "value": item, "value_text": str(item)})
            return normalized
        return []

    @field_validator("warnings", mode="before")
    @classmethod
    def _coerce_warnings(cls, value: Any) -> Any:
        if value in (None, ""):
            return []
        if isinstance(value, list):
            normalized = []
            for item in value:
                if isinstance(item, dict):
                    normalized.append(item)
                    continue
                text = str(item or "").strip()
                if text:
                    normalized.append({"code": "llm_warning", "message": text})
            return normalized
        if isinstance(value, dict):
            return [value]
        text = str(value or "").strip()
        if text:
            return [{"code": "llm_warning", "message": text}]
        return []


def _coerce_chart_qc_0603_evidence_refs(value: Any) -> Any:
    if value in (None, ""):
        return []
    if isinstance(value, list):
        return [
            item
            for item in (_coerce_chart_qc_0603_evidence_ref(item) for item in value)
            if item is not None
        ]
    if isinstance(value, str):
        return [_coerce_chart_qc_0603_evidence_ref(value)]
    if isinstance(value, dict):
        return [value]
    return []


def _coerce_chart_qc_0603_evidence_ref(value: Any) -> dict[str, Any] | None:
    if value in (None, ""):
        return None
    if isinstance(value, dict):
        normalized = dict(value)
        for alias in ("source_kin", "sourceKind", "kind", "type", "source"):
            if "source_kind" not in normalized and alias in normalized:
                normalized["source_kind"] = normalized.get(alias)
        for alias in ("document_id", "documentId", "doc", "section_id", "sectionId"):
            if "doc_id" not in normalized and alias in normalized:
                normalized["doc_id"] = normalized.get(alias)
        for alias in ("quote_text", "quoteText", "evidence_quote", "evidenceQuote", "text"):
            if "quote" not in normalized and alias in normalized:
                normalized["quote"] = normalized.get(alias)
        for alias in ("inventory", "inventoryLabel", "label", "document_label", "documentLabel"):
            if "inventory_label" not in normalized and alias in normalized:
                normalized["inventory_label"] = normalized.get(alias)

        raw_kind = str(normalized.get("source_kind") or "").strip().lower()
        raw_kind = raw_kind.replace("-", "_").replace(" ", "_")
        if raw_kind in {
            "",
            "document",
            "doc",
            "text",
            "quote",
            "document_text",
            "document_quote",
            "ocr_quote",
            "section_quote",
        }:
            normalized["source_kind"] = "document_quote"
        elif raw_kind in {
            "map",
            "medical_map",
            "medical_record_map",
            "inventory",
            "document_inventory",
            "record_map",
        }:
            normalized["source_kind"] = "medical_record_map"
        elif raw_kind not in {"document_quote", "medical_record_map"}:
            if normalized.get("inventory_label") and not normalized.get("quote"):
                normalized["source_kind"] = "medical_record_map"
            else:
                normalized["source_kind"] = "document_quote"
        return normalized
    if isinstance(value, str):
        return {"source_kind": "document_quote", "quote": value}
    return {"source_kind": "document_quote", "quote": str(value)}


def _coerce_chart_qc_0603_problem_item(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        label = str(value.get("label") or value.get("name") or value.get("title") or value.get("detail") or "").strip()
        detail = str(value.get("detail") or value.get("description") or label).strip()
        refs = _coerce_chart_qc_0603_evidence_refs(value.get("evidence_refs"))
        return {
            **value,
            "label": label or detail,
            "detail": detail or label,
            "evidence_refs": refs,
        }
    text = str(value or "").strip()
    return {"label": text, "detail": text, "evidence_refs": []}


class StrategyReviewResult(BaseModel):
    strategy_summary: str = ""
    revisions: List[Dict[str, Any]] = Field(default_factory=list)
