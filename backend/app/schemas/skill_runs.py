from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, StrictStr, StrictBool, model_validator

# Single source of a batch's object count, for table batches and record batches alike: the API,
# input coercion, budget, both iteration nodes and the ledger constraint all read this value.
BATCH_OBJECT_MAX = 300


class EncounterInput(BaseModel):
    model_config = {"extra": "forbid"}

    encounter_id: StrictStr = Field(min_length=1, max_length=160)
    version_id: StrictStr = Field(min_length=1, max_length=160)


class SupplementaryFileInput(BaseModel):
    model_config = {"extra": "forbid"}
    file_id: StrictStr = Field(min_length=1, max_length=160)
    role: Literal["patient_data", "reference"]
    association_confirmed: StrictBool | None = None

    @model_validator(mode="after")
    def validate_role(self):
        if self.file_id != self.file_id.strip():
            raise ValueError("SUPPLEMENT_FILE_ID_INVALID")
        if self.role == "patient_data" and self.association_confirmed is not True:
            raise ValueError("SUPPLEMENT_ASSOCIATION_CONFIRMATION_REQUIRED")
        if self.role == "reference" and self.association_confirmed is not None:
            raise ValueError("SUPPLEMENT_REFERENCE_ASSOCIATION_INVALID")
        return self


class SkillRunKbScope(BaseModel):
    collection_ids: list[str] = Field(default_factory=list)
    doc_ids: list[str] = Field(default_factory=list)


class SkillRunRuleScope(BaseModel):
    collection_ids: list[str] = Field(default_factory=list)
    rule_ids: list[str] = Field(default_factory=list)


class SkillRunDataSourceScope(BaseModel):
    table_ids: list[str] = Field(default_factory=list)


class SkillRunRuntimeOptions(BaseModel):
    stream: bool = False
    safe_mode: bool = False
    options: dict[str, Any] = Field(default_factory=dict)


class ChatRunOrigin(BaseModel):
    model_config = {"extra": "forbid"}
    session_id: StrictStr = Field(min_length=1, max_length=120)
    client_request_id: StrictStr = Field(min_length=36, max_length=36)
    user_text: StrictStr = Field(max_length=131072)
    selection_source_turn_id: StrictStr | None = Field(None, min_length=1, max_length=120)
    # A table child may use a registered wrapper as its actual launch target.
    requested_skill_id: StrictStr | None = Field(None, min_length=1, max_length=160)
    requested_version_id: StrictStr | None = Field(None, min_length=1, max_length=160)

    @model_validator(mode="after")
    def valid_request_id(self):
        if bool(self.requested_skill_id) != bool(self.requested_version_id):
            raise ValueError('chat_launch_requested_target_incomplete')
        from uuid import UUID
        if str(UUID(self.client_request_id)) != self.client_request_id:
            raise ValueError("chat_launch_request_id_invalid")
        return self


class SkillRunCreateRequest(BaseModel):
    chat_origin: ChatRunOrigin | None = None
    skill_id: str
    #: Optional exact published version pin.  The publish handoff ("立即运行")
    #: opens a specific version, so the run entry must execute *that* version
    #: rather than whatever is currently published.  The host re-validates that
    #: it belongs to this Skill, is published and is reachable by the caller
    #: (``resolve_runtime_policy(explicit_version_id=...)``); a version the
    #: caller may not run is refused, never silently downgraded to the latest.
    skill_version_id: Optional[str] = None
    skill_ids: list[str] = Field(default_factory=list)
    case_id: Optional[str] = None
    input_files: list[str] = Field(default_factory=list)
    supplementary_files: list[SupplementaryFileInput] = Field(default_factory=list, max_length=3)
    general_input: dict[str, Any] = Field(default_factory=dict)
    input_text: Optional[str] = None
    kb_scope: SkillRunKbScope = Field(default_factory=SkillRunKbScope)
    rule_scope: SkillRunRuleScope = Field(default_factory=SkillRunRuleScope)
    data_source_scope: SkillRunDataSourceScope = Field(default_factory=SkillRunDataSourceScope)
    runtime_options: SkillRunRuntimeOptions = Field(default_factory=SkillRunRuntimeOptions)


class SkillRunCreateResponse(BaseModel):
    run_id: str
    runner_scope: Literal["case", "general"]
    status: str
    primary_skill_id: str


class BatchCheckCreateRequest(BaseModel):
    chat_origin: ChatRunOrigin | None = None
    client_request_id: StrictStr | None = Field(default=None, min_length=36, max_length=36)
    model_config = {"extra": "forbid"}
    skill_id: StrictStr = Field(min_length=1, max_length=160)
    skill_version_id: StrictStr = Field(min_length=1, max_length=160)
    encounters: list[EncounterInput] = Field(min_length=1, max_length=BATCH_OBJECT_MAX)
    focus: StrictStr = Field(default="", max_length=4000)
    general_input: dict[str, Any] = Field(default_factory=dict)
    trial: StrictBool = False

    @model_validator(mode="after")
    def unique_encounters(self):
        if self.client_request_id is not None:
            from uuid import UUID
            if str(UUID(self.client_request_id)) != self.client_request_id:
                raise ValueError('batch_request_id_invalid')
        if len({item.encounter_id for item in self.encounters}) != len(self.encounters):
            raise ValueError('BATCH_DUPLICATE_ENCOUNTER')
        return self


class SkillRunDetailResponse(BaseModel):
    result_view_source: Literal["author", "legacy"] | None = None
    capability_name: str | None = None
    task_display_name: str | None = None
    capability_skill_id: str | None = None
    capability_version_id: str | None = None
    capability_version_label: str | None = None
    capability_version_number: int | None = None
    material_encounters: list[dict[str, str]] | None = None
    material_file_id: str | None = None
    material_encounter_id: str | None = None
    material_record_version_id: str | None = None
    operator_display_name: str | None = None
    object_display_name: str | None = None
    skill_id: str | None = None
    skill_version_id: str | None = None
    wrapper_skill_id: str | None = None
    wrapper_version_id: str | None = None
    run_id: str
    runner_scope: Literal["case", "general"]
    status: str
    final_outcome: Optional[str] = None
    primary_skill_id: Optional[str] = None
    skill_scope: Optional[Literal["case", "general"]] = None
    ability_kind: Optional[Literal["skill", "workflow"]] = None
    capability_type: Optional[str] = None
    result_schema_version: Optional[str] = None
    case_snapshot_version: Optional[int] = None
    analysis_result: Optional[dict[str, Any]] = None
    derived_views: Optional[dict[str, Any]] = None
    derived_views_status: Optional[str] = None
    error: Optional[str] = None
    error_stage: Optional[str] = None
    created_at: Optional[str] = None
    started_at: Optional[str] = None
    ended_at: Optional[str] = None
    duration_ms: Optional[int] = None
    warnings: list[Any] = Field(default_factory=list)
    events: list[dict[str, Any]] = Field(default_factory=list)
