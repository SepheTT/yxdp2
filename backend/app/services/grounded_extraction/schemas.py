from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


LocatorSpace = Literal[
    "case_page",
    "case_manual_note",
    "document_ir_block",
    "document_ir_cell",
    "document_ir_table_matrix",
    "document_ir_flow_graph",
    "runtime_file_unit",
]
FactType = Literal[
    "medication",
    "lab",
    "diagnosis",
    "recommendation",
    "condition",
    "exception",
    "custom",
]


class SourceLocator(BaseModel):
    model_config = ConfigDict(extra="forbid")

    locator_space: LocatorSpace
    source_id: str
    source_version: str
    unit_id: str
    source_text_hash: str
    page_no: int | None = None
    page_semantics: Literal["physical_page", "logical_partition", "manual_note", "runtime_unit"]
    structural_path: str | None = None
    file_id: str | None = None
    file_sha256: str | None = None
    run_id: str | None = None
    case_id: str | None = None
    parse_run_id: str | None = None
    document_ir_hash: str | None = None
    runtime_source_key: str | None = None
    parser_version: str | None = None


class SourceUnit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    unit_id: str
    text: str
    text_hash: str
    locator: SourceLocator
    eligible: bool = True
    exclusion_reason: str | None = None

    @model_validator(mode="after")
    def locator_matches_unit(self) -> "SourceUnit":
        if self.locator.unit_id != self.unit_id:
            raise ValueError("locator_unit_mismatch")
        if self.locator.source_text_hash != self.text_hash:
            raise ValueError("locator_text_hash_mismatch")
        return self


class GroundedSourceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    locator: SourceLocator
    quote_text: str
    quote_hash: str
    raw_start_offset: int
    raw_end_offset: int
    normalized_match_hash: str


class GroundedFact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fact_id: str
    fact_type: FactType
    value: dict[str, Any]
    status: Literal["verified", "review_required", "rejected"]
    alignment_status: Literal["exact", "fuzzy", "unaligned", "ambiguous", "source_drift"]
    source_refs: list[GroundedSourceRef] = Field(default_factory=list)
    conflict_group_id: str | None = None
    reason_codes: list[str] = Field(default_factory=list)


class ExtractorDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    engine: Literal["current", "langextract"]
    engine_version: str
    model_registry_snapshot: dict[str, Any] = Field(default_factory=dict)
    prompt_hash: str
    schema_hash: str
    extraction_passes: int = 1


class CoverageSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    eligible_units: int
    processed_units: int
    failed_units: int
    eligible_chars: int
    processed_chars: int
    complete: bool


class GroundedFactSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["grounded_fact_set/v1"] = "grounded_fact_set/v1"
    source_scope: dict[str, Any]
    extractor: ExtractorDescriptor
    coverage: CoverageSummary
    facts: list[GroundedFact] = Field(default_factory=list)
    unresolved: list[dict[str, Any]] = Field(default_factory=list)
    warnings: list[dict[str, Any]] = Field(default_factory=list)


class ExtractionCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fact_type: FactType
    extraction_text: str
    attributes: dict[str, str | list[str]] = Field(default_factory=dict)
    alignment_status: str = "unaligned"
    char_start: int | None = None
    char_end: int | None = None
