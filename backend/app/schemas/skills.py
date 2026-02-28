from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


ExecutionProfile = Literal["medical_strict", "general_flexible"]


class CreateSkillRequest(BaseModel):
    skill_name: str
    skill_code: str
    skill_category: str
    applicable_review_type: str
    execution_profile: ExecutionProfile = "medical_strict"


class CreateSkillVersionRequest(BaseModel):
    version_label: Optional[str] = None
    clinical_intent: Optional[str] = None
    logic_notes: Optional[str] = None
    contraindication_notes: Optional[str] = None
    input_schema: dict = Field(default_factory=dict)
    output_schema: dict = Field(default_factory=dict)
    rule_templates: list[dict] = Field(default_factory=list)
    risk_mapping_rules: list[dict] = Field(default_factory=list)


class CompileSkillRequest(BaseModel):
    version_id: str


class ValidateSkillRequest(BaseModel):
    version_id: str
    compiled_dsl: dict = Field(default_factory=dict)


class PublishSkillRequest(BaseModel):
    version_id: str
    release_note: Optional[str] = None


class RollbackSkillRequest(BaseModel):
    target_version: str
    rollback_reason: Optional[str] = None
