from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.blueprint.compiler import _FAIL_MODE_VALUES, _SUPPORTED_OPS, _VALUE_REQUIRED_OPS
from app.blueprint.mappings import FACT_NAME_MAP, SECTION_NAME_MAP
from app.services.skill_normalizer.registry import (
    authoring_hint_review_types,
    canonical_method_types,
    domain_variant_review_types,
    nl_authoring_supported_review_types,
)

ALLOWED_SECTION_NAMES = tuple(SECTION_NAME_MAP.keys())
ALLOWED_FACT_NAMES = tuple(FACT_NAME_MAP.keys())
ALLOWED_FACT_PATHS = tuple(dict.fromkeys(FACT_NAME_MAP.values()).keys())
ALLOWED_OPS = tuple(sorted(_SUPPORTED_OPS))
ALLOWED_SOURCE_TYPES = ("guideline_doc", "hospital_protocol", "clinical_experience")
ALLOWED_REVIEW_TYPES = authoring_hint_review_types()
ALLOWED_METHOD_TYPES = canonical_method_types()
ALLOWED_DOMAIN_VARIANTS = domain_variant_review_types()
ALLOWED_PERSIST_REVIEW_TYPES = nl_authoring_supported_review_types()
REVIEW_TYPE_SOURCES = (
    "auto_inferred",
    "author_hint",
    "candidate_pending_confirmation",
    "undetermined",
)


def _clean_optional_text(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _clean_string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw_items = [value]
    elif isinstance(value, list):
        raw_items = value
    else:
        raw_items = [value]

    cleaned: list[str] = []
    for item in raw_items:
        text = str(item).strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned


class IntentTuple(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_goal: Optional[str] = None
    applicable_population: Optional[str] = None
    judgment_criteria: Optional[List[str]] = None
    information_sources: Optional[List[str]] = None
    output_requirements: Optional[str] = None
    evidence_basis: Optional[str] = None

    @field_validator(
        "task_goal",
        "applicable_population",
        "output_requirements",
        "evidence_basis",
        mode="before",
    )
    @classmethod
    def _normalize_text_fields(cls, value: Any) -> Optional[str]:
        return _clean_optional_text(value)

    @field_validator("judgment_criteria", "information_sources", mode="before")
    @classmethod
    def _normalize_list_fields(cls, value: Any) -> Optional[List[str]]:
        items = _clean_string_list(value)
        return items or None


class SourceSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str
    doc_ids: List[str] = Field(default_factory=list)

    @field_validator("type", mode="before")
    @classmethod
    def _normalize_type(cls, value: Any) -> str:
        text = str(value or "").strip()
        if text not in ALLOWED_SOURCE_TYPES:
            raise ValueError(f"unsupported source type: {text}")
        return text

    @field_validator("doc_ids", mode="before")
    @classmethod
    def _normalize_doc_ids(cls, value: Any) -> List[str]:
        return _clean_string_list(value)


class BoundSourceDoc(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_id: str = Field(min_length=1)
    doc_title: str = Field(min_length=1)
    doc_type: str = Field(min_length=1)
    parse_status: str = Field(min_length=1)
    visibility_scope: Optional[str] = None
    kb_tier: Optional[str] = None
    department_id: Optional[str] = None
    reference_excerpt: str = ""

    @field_validator(
        "doc_id",
        "doc_title",
        "doc_type",
        "parse_status",
        "visibility_scope",
        "kb_tier",
        "department_id",
        "reference_excerpt",
        mode="before",
    )
    @classmethod
    def _normalize_doc_fields(cls, value: Any) -> Optional[str]:
        return _clean_optional_text(value)


class BoundSource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str
    doc_ids: list[str] = Field(default_factory=list)
    mode: Literal["production_source", "clinical_experience"]
    docs: List[BoundSourceDoc] = Field(default_factory=list)
    combined_reference_excerpt: str = ""

    @field_validator("combined_reference_excerpt", mode="before")
    @classmethod
    def _normalize_excerpt(cls, value: Any) -> str:
        return str(value or "").strip()


class StructuredPrecondition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1)
    op: str = Field(min_length=1)
    value: Any = None
    on_high_confidence_fail: str = "na"
    on_low_confidence_fail: str = "skipped"
    reason_code: str = "precondition_not_met"

    @field_validator("path", mode="before")
    @classmethod
    def _validate_path(cls, value: Any) -> str:
        text = str(value or "").strip()
        if text not in ALLOWED_FACT_PATHS:
            raise ValueError(f"unsupported fact path: {text}")
        return text

    @field_validator("op", mode="before")
    @classmethod
    def _validate_op(cls, value: Any) -> str:
        text = str(value or "").strip()
        if text not in _SUPPORTED_OPS:
            raise ValueError(f"unsupported op: {text}")
        return text

    @field_validator("on_high_confidence_fail", "on_low_confidence_fail", mode="before")
    @classmethod
    def _validate_fail_modes(cls, value: Any) -> str:
        text = str(value or "").strip()
        if text not in _FAIL_MODE_VALUES:
            raise ValueError(f"unsupported fail mode: {text}")
        return text

    @field_validator("reason_code", mode="before")
    @classmethod
    def _normalize_reason_code(cls, value: Any) -> str:
        return str(value or "precondition_not_met").strip() or "precondition_not_met"

    @model_validator(mode="after")
    def _require_value_for_value_ops(self) -> "StructuredPrecondition":
        if self.op in _VALUE_REQUIRED_OPS and self.value is None:
            raise ValueError(f"structured precondition op '{self.op}' requires value")
        return self


class ClinicalLineDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    judge: str = Field(min_length=1)
    applies_when: List[Union[str, StructuredPrecondition]] = Field(default_factory=list)
    pass_when: List[str] = Field(default_factory=list)
    needs_plan_when: List[str] = Field(default_factory=list)
    issue_when: List[str] = Field(default_factory=list)
    ignore: List[str] = Field(default_factory=list)
    sections_required: List[str] = Field(default_factory=list)
    sections_optional: List[str] = Field(default_factory=list)
    facts_required: List[str] = Field(default_factory=list)
    facts_optional: List[str] = Field(default_factory=list)
    source_anchor: Optional[str] = None

    @field_validator("name", "judge", "source_anchor", mode="before")
    @classmethod
    def _normalize_text(cls, value: Any) -> Optional[str]:
        return _clean_optional_text(value)

    @field_validator(
        "pass_when",
        "needs_plan_when",
        "issue_when",
        "ignore",
        "sections_required",
        "sections_optional",
        "facts_required",
        "facts_optional",
        mode="before",
    )
    @classmethod
    def _normalize_lists(cls, value: Any) -> List[str]:
        return _clean_string_list(value)

    @field_validator("sections_required", "sections_optional")
    @classmethod
    def _validate_sections(cls, values: List[str]) -> List[str]:
        for item in values:
            if item not in ALLOWED_SECTION_NAMES:
                raise ValueError(f"unsupported section name: {item}")
        return values

    @field_validator("facts_required", "facts_optional")
    @classmethod
    def _validate_facts(cls, values: List[str]) -> List[str]:
        for item in values:
            if item not in ALLOWED_FACT_NAMES:
                raise ValueError(f"unsupported fact name: {item}")
        return values


class BlueprintDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    blueprint_version: str = "1.0"
    review_goal: str = Field(min_length=1)
    applies_to_include: str = ""
    applies_to_exclude: str = ""
    clinical_lines: List[ClinicalLineDraft]
    method_type: Optional[str] = None
    domain_variant: Optional[str] = None
    legacy_review_type: Optional[str] = None
    applicable_review_type: Optional[str] = None
    review_type_source: Literal[
        "auto_inferred",
        "author_hint",
        "candidate_pending_confirmation",
        "undetermined",
    ] = "undetermined"
    candidate_review_types: List[str] = Field(default_factory=list)
    needs_review_type_confirmation: bool = False

    @field_validator("blueprint_version", "review_goal", mode="before")
    @classmethod
    def _normalize_required_fields(cls, value: Any) -> Optional[str]:
        return _clean_optional_text(value)

    @field_validator("applies_to_include", "applies_to_exclude", mode="before")
    @classmethod
    def _normalize_scope_fields(cls, value: Any) -> str:
        return str(value or "").strip()

    @field_validator("method_type", "domain_variant", "legacy_review_type", "applicable_review_type", mode="before")
    @classmethod
    def _normalize_optional_type_fields(cls, value: Any) -> Optional[str]:
        return _clean_optional_text(value)

    @field_validator("candidate_review_types", mode="before")
    @classmethod
    def _normalize_review_type_list(cls, value: Any) -> List[str]:
        return _clean_string_list(value)

    @model_validator(mode="after")
    def _validate_review_type_fields(self) -> "BlueprintDraft":
        if self.method_type and self.method_type not in ALLOWED_METHOD_TYPES:
            raise ValueError(f"unsupported method_type: {self.method_type}")
        if self.domain_variant and self.domain_variant not in ALLOWED_DOMAIN_VARIANTS:
            raise ValueError(f"unsupported domain_variant: {self.domain_variant}")
        if self.legacy_review_type and self.legacy_review_type not in ALLOWED_REVIEW_TYPES:
            raise ValueError(f"unsupported legacy_review_type: {self.legacy_review_type}")
        if self.applicable_review_type and self.applicable_review_type not in ALLOWED_REVIEW_TYPES:
            raise ValueError(f"unsupported applicable_review_type: {self.applicable_review_type}")
        for item in self.candidate_review_types:
            if item not in ALLOWED_REVIEW_TYPES:
                raise ValueError(f"unsupported candidate_review_type: {item}")
        if self.method_type is None and self.applicable_review_type in ALLOWED_METHOD_TYPES:
            self.method_type = self.applicable_review_type
        if self.method_type == "medication_analysis_case_review":
            if self.domain_variant and self.domain_variant in ALLOWED_PERSIST_REVIEW_TYPES:
                self.applicable_review_type = self.domain_variant
            else:
                self.applicable_review_type = "medication_analysis_case_review"
            if self.domain_variant and self.legacy_review_type is None:
                self.legacy_review_type = self.domain_variant
        elif self.method_type == "chart_qc_case_review":
            self.applicable_review_type = "chart_qc_case_review"
            self.domain_variant = None
            self.legacy_review_type = self.legacy_review_type or "chart_qc_case_review"
        elif self.method_type in ALLOWED_METHOD_TYPES:
            self.applicable_review_type = self.method_type
            self.domain_variant = None
            self.legacy_review_type = self.legacy_review_type or self.method_type
        if self.review_type_source == "candidate_pending_confirmation":
            self.needs_review_type_confirmation = True
        elif self.review_type_source in ("auto_inferred", "author_hint"):
            self.needs_review_type_confirmation = False
            self.candidate_review_types = []
        elif self.review_type_source == "undetermined":
            self.method_type = None
            self.domain_variant = None
            self.legacy_review_type = None
            self.applicable_review_type = None
            self.candidate_review_types = []
            self.needs_review_type_confirmation = False
        return self


class WarningItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1)
    detail: Optional[str] = None
    missing_items: List[str] = Field(default_factory=list)

    @field_validator("code", "detail", mode="before")
    @classmethod
    def _normalize_warning_text(cls, value: Any) -> Optional[str]:
        return _clean_optional_text(value)

    @field_validator("missing_items", mode="before")
    @classmethod
    def _normalize_missing_items(cls, value: Any) -> List[str]:
        return _clean_string_list(value)


class MappingCoverage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    section_roles_mapped: List[str] = Field(default_factory=list)
    fact_paths_mapped: List[str] = Field(default_factory=list)
    section_roles_missing: List[str] = Field(default_factory=list)
    fact_paths_missing: List[str] = Field(default_factory=list)

    @field_validator(
        "section_roles_mapped",
        "fact_paths_mapped",
        "section_roles_missing",
        "fact_paths_missing",
        mode="before",
    )
    @classmethod
    def _normalize_mapping_lists(cls, value: Any) -> List[str]:
        return _clean_string_list(value)


class DegradedMarker(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1)
    severity: Literal["red", "yellow", "none"]
    message: str = Field(min_length=1)
    affected_line_name: Optional[str] = None

    @field_validator("code", "message", "affected_line_name", mode="before")
    @classmethod
    def _normalize_marker_text(cls, value: Any) -> Optional[str]:
        return _clean_optional_text(value)


class PreviewDict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trigger_conditions: List[str] = Field(default_factory=list)
    judgment_points: List[str] = Field(default_factory=list)
    required_sections: List[str] = Field(default_factory=list)
    output_format: str = Field(min_length=1)
    evidence_requirement: str = Field(min_length=1)
    degraded_markers: List[DegradedMarker] = Field(default_factory=list)

    @field_validator(
        "trigger_conditions",
        "judgment_points",
        "required_sections",
        mode="before",
    )
    @classmethod
    def _normalize_preview_lists(cls, value: Any) -> List[str]:
        return _clean_string_list(value)

    @field_validator("output_format", "evidence_requirement", mode="before")
    @classmethod
    def _normalize_preview_text(cls, value: Any) -> str:
        return str(value or "").strip()


__all__ = [
    "ALLOWED_DOMAIN_VARIANTS",
    "ALLOWED_FACT_NAMES",
    "ALLOWED_FACT_PATHS",
    "ALLOWED_METHOD_TYPES",
    "ALLOWED_OPS",
    "ALLOWED_PERSIST_REVIEW_TYPES",
    "ALLOWED_REVIEW_TYPES",
    "ALLOWED_SECTION_NAMES",
    "ALLOWED_SOURCE_TYPES",
    "BlueprintDraft",
    "BoundSource",
    "BoundSourceDoc",
    "ClinicalLineDraft",
    "DegradedMarker",
    "IntentTuple",
    "MappingCoverage",
    "PreviewDict",
    "SourceSpec",
    "StructuredPrecondition",
    "WarningItem",
]
