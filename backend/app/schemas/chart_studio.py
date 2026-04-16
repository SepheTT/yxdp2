from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field


class UpdateAuthoringRequest(BaseModel):
    section_schema: Optional[dict[str, Any]] = None
    facts_contract: Optional[dict[str, Any]] = None
    report_template: Optional[dict[str, Any]] = None
    authoring_meta: Optional[dict[str, Any]] = None
    input_schema: Optional[dict[str, Any]] = None
    event_trigger: Optional[dict[str, Any]] = None
    reasoning_schema: Optional[dict[str, Any]] = None
    clinical_intent: Optional[str] = None
    logic_notes: Optional[str] = None
    required_case_views: Optional[list[str]] = None


class ValidateAuthoringRequest(BaseModel):
    section_schema: Optional[dict[str, Any]] = None
    facts_contract: Optional[dict[str, Any]] = None
    report_template: Optional[dict[str, Any]] = None
    input_schema: Optional[dict[str, Any]] = None
    event_trigger: Optional[dict[str, Any]] = None
    reasoning_schema: Optional[dict[str, Any]] = None


class GenerateDraftRequest(BaseModel):
    clinical_intent: str = ""
    skill_description: str = ""
    focus_areas: list[str] = Field(default_factory=list)
    target_department: Optional[str] = None


class ImportCheckpointsRequest(BaseModel):
    mode: str  # "preview" | "confirm"
    source_format: str  # "markdown" | "json"
    file_name: str = ""
    content: str
    conflict_strategy: str = "append"  # "append" | "replace_standard"
    base_version_id: Optional[str] = None  # required for confirm


class CreateChartSkillRequest(BaseModel):
    skill_name: str
    skill_code: str
    applicable_review_type: Optional[str] = None
    clinical_mode: str = "clinical_case"
    preset_bundle_id: Optional[str] = None
    clinical_intent: Optional[str] = None
