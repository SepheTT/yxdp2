from __future__ import annotations

from typing import Any, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, Field


ExecutionProfile = Literal["general_flexible"]
SkillScope = Literal["case", "general"]
SkillKind = Literal["prompt", "package", "workflow"]
DomainEngine = Literal["general", "clinical"]
EntryShellPolicy = Literal["auto", "chat", "general_run", "case_workspace"]
AgentProductCategory = Literal[
    "medication_review",
    "clinical_quality",
    "knowledge_assistance",
    "content_creation",
    "data_analysis",
    "workflow_automation",
    "general_productivity",
    "other",
]


class AgentProductProfile(BaseModel):
    """Typed response projection; writes still use the stable-code validator."""

    model_config = {"extra": "forbid"}

    schema_version: Literal["agent_product_profile_v1"]
    agent_enabled: bool
    display_name: Optional[str] = None
    short_description: Optional[str] = None
    use_cases: Optional[list[str]] = None
    product_category: Optional[AgentProductCategory] = None
    tags: Optional[list[str]] = None


class UpdateAgentProductProfileRequest(BaseModel):
    model_config = {"extra": "forbid"}

    profile: Any
    approval_token_id: Optional[str] = None


class CreateSkillRequest(BaseModel):
    skill_name: str
    skill_code: str
    skill_category: str
    applicable_review_type: str
    execution_profile: ExecutionProfile = "general_flexible"
    skill_scope: Optional[SkillScope] = None
    capability_type: Optional[str] = None
    skill_kind: Optional[SkillKind] = None
    domain_engine: Optional[DomainEngine] = None
    capability_family: Optional[str] = None
    domain_profile: Optional[dict[str, Any]] = None
    default_launch_contract: Optional[dict[str, Any]] = None


RuntimeMode = Literal["default", "deep_agent", "workflow"]
ExecutionProtocol = Literal["code_block_v1", "tool_runtime_v1"]
RuntimeAdapter = Literal[
    "prompt",
    "tool_runtime",
    "deep_agent",
    "workflow",
    "clinical_event",
    "consult",
    "research",
    "compliance",
]


class CreateSkillVersionRequest(BaseModel):
    version_label: Optional[str] = None
    clinical_intent: Optional[str] = None
    logic_notes: Optional[str] = None
    contraindication_notes: Optional[str] = None
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] = Field(default_factory=dict)
    skill_config: dict[str, Any] = Field(default_factory=dict)
    section_schema: Optional[dict[str, Any]] = None
    facts_contract: Optional[dict[str, Any]] = None
    report_template: Optional[dict[str, Any]] = None
    authoring_meta: Optional[dict[str, Any]] = None
    rule_templates: list[dict] = Field(default_factory=list)
    risk_mapping_rules: list[dict] = Field(default_factory=list)
    runtime_mode: RuntimeMode = "default"
    execution_protocol: ExecutionProtocol = "code_block_v1"
    agent_policy: Optional[dict] = None
    workflow_definition: Optional[dict[str, Any]] = None
    package_id: Optional[str] = None
    runtime_adapter: Optional[RuntimeAdapter] = None
    runtime_bundle: Optional[dict[str, Any]] = None
    authoring_bundle: Optional[dict[str, Any]] = None
    launch_contract: Optional[dict[str, Any]] = None
    entry_shell_policy: Optional[EntryShellPolicy] = None
    output_object_types: Optional[list[str]] = None
    tool_runtime_tools: Optional[Any] = None


class CompileSkillRequest(BaseModel):
    version_id: str


class ValidateSkillRequest(BaseModel):
    version_id: str
    compiled_dsl: dict = Field(default_factory=dict)


class PublishSkillRequest(BaseModel):
    version_id: str
    release_note: Optional[str] = None
    approval_token_id: Optional[str] = None
    workspace_review_run_id: UUID | None = None
    workspace_review_digest: str | None = Field(default=None, max_length=64)


class RollbackSkillRequest(BaseModel):
    target_version: str
    rollback_reason: Optional[str] = None


class UpdateDefaultAgentAutoSelectRequest(BaseModel):
    model_config = {"extra": "forbid"}

    enabled: bool
