from __future__ import annotations

import copy
import json
import re
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, Field, ValidationInfo, RootModel, field_validator, model_validator, model_serializer


from app.schemas.decision_declaration import DecisionRulesDeclaration
from app.schemas.author_shape import BatchReportRequirement, AuthorShape
from app.schemas.authoring_writing import (
    CreationIntent, WRITING_FIELDS, WritingDateSlices, WritingRequirements, WritingSourcePriorities,
    normalize_writing_section_date_slices, normalize_writing_section_source_priorities,
)
from app.core.general_authoring_limits import AUTHORING_MAX_MESSAGE_CHARS, validate_authoring_message
from app.services.per_check_packet_contract import PacketCheckFields, PacketExecution, LocalRule, ObjectScope, CHECK_FIELDS
from app.services.check_runner.contract import CheckDeclaration as RunnerCheckDeclaration, ScopeDeclaration, CheckRunnerMarker

from app.services.check_items_contract import normalize_required_reference_tools

RequiredReferenceTools = Annotated[list[Literal['check_drug_interactions', 'read_drug_label']],
    Field(min_length=1), AfterValidator(normalize_required_reference_tools)]

AuthoringMessage = Annotated[str, AfterValidator(validate_authoring_message), Field(max_length=AUTHORING_MAX_MESSAGE_CHARS)]


AuthoringObjectType = Literal["skill", "workflow"]
AuthoringRuntimeMode = Literal["default", "deep_agent"]
ResourceRole = Literal["reference", "sample", "data_source"]


class AuthoringFieldOption(BaseModel):
    model_config = {"extra": "forbid"}

    label: str = Field(min_length=1)
    value: str = Field(min_length=1)


FIELD_TEXT_MAX = 500
# Same value as services/run_fields.LIST_MAX.
NAME_LIST_MAX = 5000


class AuthoringField(BaseModel):
    model_config = {"extra": "forbid"}

    key: str = Field(min_length=1, max_length=4000)
    label: str = Field(min_length=1)
    type: Literal["text", "number", "textarea", "select", "date", "switch", "encounter"]
    required: bool = False
    description: str | None = Field(default=None)
    options: list[AuthoringFieldOption] = Field(default_factory=list)
    decision_input: str | None = None
    step: Literal['any'] | int | None = None
    format: Literal['datetime-local'] | None = None
    # Rule-owned user inputs: text length cap and the run form section.
    # Only a declared name list (below) may raise the cap to NAME_LIST_MAX.
    maxLength: int | None = Field(default=None, ge=1, le=NAME_LIST_MAX)
    ui_section: Literal['evaluation', 'costs'] | None = None
    # Author-declared questions answered by the user before each run (services/run_fields.py).
    example: str | None = Field(default=None, max_length=60)
    asked_at_run: Literal[True] | None = None
    name_list: Literal[True] | None = None
    list_section: str | None = Field(default=None, min_length=1, max_length=40)

    @model_validator(mode="after")
    def validate_options(self) -> "AuthoringField":
        if not self.decision_input and (len(self.key) > 64 or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', self.key)):
            raise ValueError('field key must be an identifier')
        if self.type == "select" and not self.options:
            raise ValueError("select field requires options")
        if self.type != "select" and self.options:
            raise ValueError("only select fields may declare options")
        if self.maxLength is not None and self.maxLength > FIELD_TEXT_MAX and not self.name_list:
            raise ValueError("only a name list may exceed the text length cap")
        if (self.name_list is None) != (self.list_section is None) or self.name_list and (
                self.type != 'textarea' or self.asked_at_run is not True):
            raise ValueError("name list fields are asked-at-run textareas with an evaluation section")
        return self

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        value = handler(self)
        for key in ('decision_input', 'step', 'format', 'maxLength', 'ui_section', 'example', 'asked_at_run',
                    'name_list', 'list_section'):
            if value.get(key) is None:
                value.pop(key, None)
        return value


class AuthoringOutputField(AuthoringField):
    type: Literal["text", "number", "textarea", "select", "date", "switch"]


class OrganizedTableCheck(PacketCheckFields):
    # New content must not change coercion of the existing v1 DTO fields.
    model_config = {'extra':'forbid', 'strict': False}
    label: str = Field(min_length=1)
    instruction: str = Field(min_length=1)
    source_quote: str = Field(min_length=1)
    supplemental_source_quotes: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list, max_length=100)
    scope_text: str = Field(default='每组', min_length=1)
    scope_mode: Literal['each', 'group'] = 'group'
    tools: list[str] = Field(default_factory=list)
    no_concern_requires_tools: RequiredReferenceTools | None = None
    no_concern_basis_roles: list[Literal['object_original','reference_original']] = Field(default_factory=lambda: ['object_original'])

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        value = handler(self)
        if not value.get('supplemental_source_quotes'):
            value.pop('supplemental_source_quotes', None)
        for key in (*CHECK_FIELDS, 'no_concern_requires_tools', 'scope_text', 'scope_mode', 'tools'):
            if value.get(key) is None or (key in ('scope_text', 'scope_mode', 'tools') and key not in self.model_fields_set):
                value.pop(key, None)
        return value

    @model_validator(mode='after')
    def validate_no_concern_roles(self):
        if self.no_concern_basis_roles not in (['object_original'], ['object_original','reference_original']):
            raise ValueError('check_items_table_roles_invalid')
        return self


class TableCheckOrganizeItem(BaseModel):
    """Model-authored checklist only; packet content belongs to the host."""
    model_config = {'extra': 'ignore'}
    label: str = Field(min_length=1)
    instruction: str = Field(min_length=1)
    source_quote: str
    supplemental_source_quotes: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list, max_length=100)
    scope_text: str = Field(default='每组', min_length=1)
    scope_mode: Literal['each', 'group'] = 'group'
    tools: list[str] = Field(default_factory=list)
    no_concern_requires_tools: RequiredReferenceTools | None = None
    no_concern_basis_roles: list[Literal['object_original','reference_original']] = Field(default_factory=lambda: ['object_original'])

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        value = handler(self)
        if not value.get('supplemental_source_quotes'):
            value.pop('supplemental_source_quotes', None)
        for key in ('scope_text', 'scope_mode', 'tools', 'no_concern_requires_tools'):
            if key not in self.model_fields_set or value.get(key) is None:
                value.pop(key, None)
        return value

    @model_validator(mode='after')
    def validate_no_concern_roles(self):
        if self.no_concern_basis_roles not in (['object_original'], ['object_original','reference_original']):
            raise ValueError('check_items_table_roles_invalid')
        return self


class TableChecksOrganizeOutput(BaseModel):
    """Organizing step output only; ids and minimum basis roles are host-assigned."""
    model_config = {'extra':'forbid'}
    turn_type: Literal['checks','ask']
    assistant_text: str = ''
    checks: list[TableCheckOrganizeItem] = Field(default_factory=list)
    shared_source_quotes: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list, max_length=100)


class CheckLabelsOutput(RootModel[list[Annotated[str, Field(min_length=1, max_length=12)]]]):
    """Names only: the host owns the numbered checklist and all original spans."""


class CheckDeclaration(PacketCheckFields):
    model_config = {'extra':'forbid', 'strict': False}
    check_id: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_.-]{0,99}$')
    label: str = Field(min_length=1)
    instruction: str = Field(min_length=1)
    source_quote: str | None = None
    supplemental_source_quotes: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list, max_length=100)
    assessed_basis_roles: list[Literal['object_original','reference_original']]
    scope_basis_roles: list[Literal['object_original','reference_original']]
    no_concern_requires_tools: RequiredReferenceTools | None = None
    no_concern_basis_roles: list[Literal['object_original','reference_original']] | None = None

    @model_serializer(mode='wrap')
    def serialize(self,handler):
        value=handler(self)
        if not value.get('supplemental_source_quotes'):
            value.pop('supplemental_source_quotes', None)
        for key in ('source_quote','no_concern_basis_roles', 'no_concern_requires_tools', *CHECK_FIELDS):
            if value.get(key) is None: value.pop(key,None)
        return value


from app.services.result_display import ResultDisplay, is_check_contract


class ResultContract(BaseModel):
    model_config = {"extra": "forbid"}

    kind: Literal["text", "json", "file", "patient_record_report", "table_review_report", "check_runner_report"]
    description: str = Field(min_length=1)
    required_keys: list[str] = Field(default_factory=list)
    export_formats: list[Literal["xlsx"]] | None = None
    schema_version: Literal['check_items/v1', 'check_runner/v1'] | None = None
    skill_rule_basis: Literal['author_check_quote/v1', 'author_check_quote/v2'] | None = None
    object_collection: Literal['medication_entries', 'table_objects', 'record_source_rows'] | None = None
    source_rows: dict[str, Any] | None = None
    scopes: list[ScopeDeclaration] | None = None
    result_scope: Literal['issues', 'all'] | None = None
    display: ResultDisplay | None = Field(default=None, description="检查结果展示规矩；缺省详列问题、需人工与没查成，正常、不适用和范围外只计数。")
    checks: list[CheckDeclaration] | list[RunnerCheckDeclaration] | None = Field(default=None,min_length=1,max_length=100)

    @model_serializer(mode="wrap")
    def serialize(self, handler):
        result = handler(self)
        if not self.export_formats:
            result.pop('export_formats', None)
        for key in ('schema_version','skill_rule_basis','object_collection','source_rows','checks','scopes','result_scope','display'):
            if result.get(key) is None:
                result.pop(key,None)
        return result

    @model_validator(mode="after")
    def validate_required_keys(self, info: ValidationInfo) -> "ResultContract":
        if self.source_rows is not None:
            from app.services.packet_fact_preparation import SourceRows
            self.source_rows = SourceRows.model_validate(self.source_rows).model_dump()
        normalized = [item.strip() for item in self.required_keys if item.strip()]
        if len(normalized) != len(set(normalized)):
            raise ValueError("result_contract.required_keys must be unique")
        if self.kind == "json" and not normalized:
            raise ValueError("json result_contract requires required_keys")
        if self.kind != "json" and normalized:
            raise ValueError("required_keys is only valid for json results")
        self.required_keys = normalized
        if is_check_contract(self.model_dump()):
            self.display = self.display or ResultDisplay()
        if self.schema_version == 'check_runner/v1':
            from app.services.check_runner.contract import is_marker, validate_contract
            if not is_marker((info.context or {}).get('check_runner')):
                raise ValueError('check_runner_marker_mismatch')
            if self.result_scope is None:
                self.result_scope = 'issues'
            validate_contract(self.model_dump())
            return self
        if self.result_scope is not None or self.scopes is not None or self.kind == 'check_runner_report' or any(isinstance(c, RunnerCheckDeclaration) for c in (self.checks or [])):
            raise ValueError('check_runner_marker_mismatch')
        if self.schema_version is not None:
            from app.services.check_items_contract import validate_declaration
            validate_declaration(self.model_dump())
        elif self.kind == 'table_review_report' or self.object_collection is not None or self.checks is not None:
            raise ValueError('check_items_schema_required')
        if self.export_formats and self.schema_version is None and (self.kind != "json" or set(normalized) != {"columns", "rows"}):
            raise ValueError("table export requires json columns and rows")
        return self


class AuthoringTableColumn(BaseModel):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}

    label: str = Field(strict=True, min_length=1, max_length=80, pattern=r"^[^\x00\t\r\n]+$")
    required: bool = Field(strict=True)


def _unique_table_columns(columns: list[AuthoringTableColumn]) -> list[AuthoringTableColumn]:
    if len({column.label.casefold() for column in columns}) != len(columns):
        raise ValueError("表格列名不能重复")
    return columns


AuthoringTableColumns = Annotated[list[AuthoringTableColumn], Field(max_length=100), AfterValidator(_unique_table_columns)]


class AuthoringInputSchema(BaseModel):
    model_config = {"extra": "forbid"}

    source: Literal["prompt_editor"] = "prompt_editor"
    fields: list[AuthoringField] = Field(min_length=1)
    table_columns: AuthoringTableColumns | None = None

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        value = handler(self)
        if not value.get('table_columns'):
            value.pop('table_columns', None)
        return value

    @model_validator(mode="after")
    def validate_fields(self) -> "AuthoringInputSchema":
        keys = [field.key for field in self.fields]
        if len(keys) != len(set(keys)):
            raise ValueError("input_schema field keys must be unique")
        if sum(field.type == "encounter" for field in self.fields) > 1:
            raise ValueError("only one encounter input may be declared")
        return self


class AuthoringOutputSchema(BaseModel):
    model_config = {"extra": "forbid"}

    source: Literal["prompt_editor"] = "prompt_editor"
    fields: list[AuthoringOutputField] = Field(default_factory=list)
    model_config_values: dict[str, Any] = Field(default_factory=dict, alias="model_config")
    result_contract: ResultContract
    batch_report: BatchReportRequirement | None = None
    table_input_policy: dict[str, Any] | None = None
    author_shape: AuthorShape | None = None
    decision_rules: DecisionRulesDeclaration | None = None

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        value = handler(self)
        if value.get('batch_report') is None:
            value.pop('batch_report', None)
        if value.get('decision_rules') is None:
            value.pop('decision_rules', None)
        if value.get('author_shape') is None:
            value.pop('author_shape', None)
        return value

    @model_validator(mode="after")
    def validate_output_fields(self) -> "AuthoringOutputSchema":
        if any(field.type == "encounter" for field in self.fields):
            raise ValueError("encounter is input only")
        return self

    @field_validator("model_config_values")
    @classmethod
    def validate_model_config_values(cls, value: dict[str, Any]) -> dict[str, Any]:
        unknown = set(value) - {"temperature", "max_tokens"}
        if unknown:
            raise ValueError(f"model_config contains unsupported keys: {sorted(unknown)}")
        if "temperature" in value:
            temperature = float(value["temperature"])
            if not 0 <= temperature <= 2:
                raise ValueError("temperature must be between 0 and 2")
        if "max_tokens" in value:
            max_tokens = int(value["max_tokens"])
            if not 200 <= max_tokens <= 4096:
                raise ValueError("max_tokens must be between 200 and 4096")
        return value


class KnowledgePolicy(BaseModel):
    model_config = {"extra": "forbid"}

    use_bound_references_when_relevant: Literal[True]


class AuthoringResource(BaseModel):
    model_config = {"extra": "forbid"}

    file_id: str = Field(min_length=1, max_length=160)
    role: ResourceRole
    display_name: str | None = Field(default=None)
    doc_id: str | None = None
    collection_id: str | None = None
    version_policy: Literal["live_bound_document"] | None = None
    readable: bool | None = None
    index_status: str | None = Field(default=None)
    searchable: bool | None = None


class BundleFile(BaseModel):
    model_config = {"extra": "forbid"}

    path: str = Field(min_length=1)
    content: str = Field(max_length=262_144)


class AuthoringExternalOperation(BaseModel):
    """One managed external operation this Skill may call.

    Ids only.  The address, the auth method and the request contract belong to
    the information centre's connection, and the host re-resolves both ids
    against the live catalog at every turn, at Apply and at publish — so a model
    can name an operation but can never describe one.
    """

    model_config = {"extra": "forbid"}

    connection_id: str = Field(min_length=1, max_length=160)
    operation_id: str = Field(min_length=1, max_length=160)


class EvidenceRequirement(BaseModel):
    model_config = {"extra": "forbid"}
    item: str = Field(min_length=1, max_length=120)
    require: Literal["source_text", "record"] = "record"


class SkillDraftSpec(BaseModel):
    model_config = {"extra": "forbid"}

    check_runner: CheckRunnerMarker | None = None
    runtime_mode: AuthoringRuntimeMode
    input_schema: AuthoringInputSchema
    output_schema: AuthoringOutputSchema
    prompt_template: str | None = Field(default=None)
    knowledge_policy: KnowledgePolicy | None = None
    evidence_requirements: list[EvidenceRequirement] = Field(default_factory=list, max_length=100)
    conclusion_terms: list[str] = Field(default_factory=list, max_length=100)
    conclusion_format: dict[str, Any] | None = None
    evidence_required: bool = Field(default=False, strict=True)
    system_prompt: str | None = Field(default=None)
    execution_protocol: Literal["code_block_v1", "tool_runtime_v1"] | None = None
    bundle_files: list[BundleFile] = Field(default_factory=list, max_length=32)
    template: dict[str, Any] | None = None
    material_plan: dict[str, Any] | None = None
    creation_intent: CreationIntent | None = None
    record_reading_contract: Literal['skill_loop_v1', 'bound_document_v1', 'bound_document_items_v1', 'bound_document_items_per_object_v1'] | None = None
    writing_section_requirements: WritingRequirements | None = None
    writing_section_source_priorities: WritingSourcePriorities | None = None
    writing_section_date_slices: WritingDateSlices | None = None
    object_scope: ObjectScope | None = None
    packet_execution: dict[str, Any] | None = None
    packet_runtime: dict[str, Any] | None = None
    answer_contract: dict[str, Any] | None = None
    judgement_policy: dict[str, Any] | None = None
    background_selection: dict[str, Any] | None = None
    shared_instructions: str | None = None
    local_rules: list[LocalRule] | None = None
    tool_runtime_tools: list[str] = Field(default_factory=list, max_length=32)
    external_operations: list[AuthoringExternalOperation] = Field(
        default_factory=list, max_length=50
    )

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        value = handler(self)
        for key in ('packet_execution', 'packet_runtime', 'answer_contract', 'judgement_policy', 'background_selection',
                    'shared_instructions', 'local_rules', 'object_scope', 'check_runner', *WRITING_FIELDS):
            if value.get(key) is None:
                value.pop(key, None)
        return value

    @field_validator('packet_execution')
    @classmethod
    def validate_packet_execution(cls, value):
        from app.services.per_check_packet_contract import PacketExecution
        return PacketExecution.model_validate(value).model_dump() if value is not None else None

    @field_validator('output_schema', mode='before')
    @classmethod
    def validate_result_marker(cls, value, info: ValidationInfo):
        marker = info.data.get('check_runner')
        return AuthoringOutputSchema.model_validate(value, context={**(info.context or {}),
            'check_runner': marker.model_dump() if marker is not None else None})

    @model_validator(mode="before")
    @classmethod
    def drop_stale_check_runner_marker(cls, value: Any) -> Any:
        """The marker follows its contract: an edit that removes the contract also removes the marker.

        The reverse is never inferred; a check_runner contract still requires the marker set by authoring.
        """
        if isinstance(value, dict) and value.get('check_runner') is not None:
            contract = ((value.get('output_schema') or {}).get('result_contract') or {}) if isinstance(value.get('output_schema'), dict) else {}
            if contract.get('schema_version') != 'check_runner/v1' and contract.get('kind') != 'check_runner_report':
                value = {k: v for k, v in value.items() if k != 'check_runner'}
        return value

    @model_validator(mode="before")
    @classmethod
    def normalize_patient_record_output(cls, value: Any) -> Any:
        from app.services.patient_record_result_contract import normalize_result_contract

        if isinstance(value, dict) and isinstance(value.get("output_schema"), dict):
            value = copy.deepcopy(value)
            normalize_result_contract(value.get("input_schema"), value["output_schema"])
        return value

    @model_validator(mode="after")
    def validate_external_operations(self) -> "SkillDraftSpec":
        """Same runtime rule the version gate and the runtime assembly apply.

        Duplicated here only so an ineligible draft is refused while it is still
        a draft; the host re-derives eligibility from the live rows at Apply, so
        a candidate that got past this could still never reach a live system.
        """
        from app.services.evidence_floor_service import validate_evidence_config
        validate_evidence_config(self.model_dump())
        if not self.external_operations:
            return self
        if self.runtime_mode == "deep_agent" and self.execution_protocol != "tool_runtime_v1":
            raise ValueError(
                "external_operations require runtime_mode=default or deep_agent+tool_runtime_v1"
            )
        seen = {
            (item.connection_id, item.operation_id) for item in self.external_operations
        }
        if len(seen) != len(self.external_operations):
            raise ValueError("external_operations must be unique")
        return self

    @model_validator(mode="after")
    def validate_runtime_shape(self, info: ValidationInfo) -> "SkillDraftSpec":
        if self.background_selection is not None:
            from app.services.packet_material_selection import BackgroundSelection
            if (self.packet_execution or {}).get('mode') != 'per_check_packet/v2':
                raise ValueError('background_selection_v2_required')
            self.background_selection = BackgroundSelection.model_validate(self.background_selection).model_dump()
        v2_fields = ('packet_runtime', 'answer_contract', 'judgement_policy')
        if any(getattr(self, key) is not None for key in v2_fields):
            if (self.packet_execution or {}).get('mode') != 'per_check_packet/v2' or any(getattr(self, key) is None for key in v2_fields):
                raise ValueError('packet_v2_explicit_content_required')
            from app.services.packet_v2_contract import RuntimeConfig, AnswerContract, JudgementPolicy
            for key, model in zip(v2_fields, (RuntimeConfig, AnswerContract, JudgementPolicy)):
                setattr(self, key, model.model_validate(getattr(self, key)).model_dump())
        from app.services.runtime_capability_catalog_service import normalize_runtime_declarations
        from app.services.material_blocks.templates import normalize_material_config
        config = normalize_material_config({'template':self.template, 'material_plan':self.material_plan},
            self.input_schema.model_dump(), runtime_mode=self.runtime_mode, execution_protocol=self.execution_protocol or '', authoring=True)
        self.template = config.get('template')
        self.material_plan = config.get('material_plan')
        if self.writing_section_source_priorities is not None:
            shape = self.output_schema.author_shape
            writing = self.creation_intent is not None and self.creation_intent.kind == 'writing'
            keys = [section.key for section in shape.sections] if shape is not None and writing else []
            self.writing_section_source_priorities = normalize_writing_section_source_priorities(
                self.writing_section_source_priorities, keys) or None
        if self.writing_section_date_slices is not None:
            shape = self.output_schema.author_shape
            writing = self.creation_intent is not None and self.creation_intent.kind == 'writing'
            keys = [section.key for section in shape.sections] if shape is not None and writing else []
            self.writing_section_date_slices = normalize_writing_section_date_slices(
                self.writing_section_date_slices, keys) or None
        packet_config = {}
        for key in WRITING_FIELDS:
            value = getattr(self, key)
            if value is not None:
                packet_config[key] = value.model_dump() if isinstance(value, BaseModel) else value
        if self.output_schema.result_contract.kind == 'table_review_report' and self.output_schema.result_contract.schema_version == 'check_items/v1':
            from app.services.check_items_contract import TABLE_MARKER
            packet_config['table_review_contract'] = TABLE_MARKER
        if self.check_runner is not None:
            packet_config['check_runner'] = self.check_runner.model_dump()
        if self.object_scope is not None:
            packet_config['object_scope'] = self.object_scope.model_dump()
            from app.services.check_items_contract import PER_OBJECT_MARKER
            packet_config['record_reading_contract'] = PER_OBJECT_MARKER
        if self.packet_execution is not None:
            packet_config['packet_execution'] = self.packet_execution
        if self.shared_instructions is not None:
            packet_config['shared_instructions'] = self.shared_instructions
        if self.local_rules is not None:
            packet_config['local_rules'] = [r.model_dump() for r in self.local_rules]
        if self.material_plan is not None:
            packet_config['material_plan'] = self.material_plan
        for key in ('packet_runtime', 'answer_contract', 'judgement_policy', 'background_selection'):
            if getattr(self, key) is not None:
                packet_config[key] = getattr(self, key)
        normalized = normalize_runtime_declarations(
            input_schema=self.input_schema.model_dump(), output_schema=self.output_schema.model_dump(by_alias=True),
            runtime_mode=self.runtime_mode, execution_protocol=self.execution_protocol or "",
            tools=self.tool_runtime_tools, evidence_required=self.evidence_required,
            material_plan=self.material_plan, template=self.template,
            skill_config=packet_config, logic_notes=self.system_prompt, bundle_files=[f.model_dump() for f in self.bundle_files],
            external_operations=[o.model_dump() for o in self.external_operations],
        )
        self.tool_runtime_tools = (normalized or {}).get("enabled_tools", [])
        if self.runtime_mode == "default":
            if not (self.prompt_template or "").strip():
                raise ValueError("default skill requires prompt_template")
            if self.system_prompt or self.execution_protocol or self.bundle_files:
                raise ValueError("default skill cannot contain deep-agent fields")
            if self.output_schema.result_contract.kind == "file":
                raise ValueError("default skill cannot declare file result")
        else:
            if not (self.system_prompt or "").strip():
                raise ValueError("deep_agent skill requires system_prompt")
            if self.execution_protocol not in {"code_block_v1", "tool_runtime_v1"}:
                raise ValueError("deep_agent skill requires execution_protocol")
            if self.prompt_template:
                raise ValueError("deep_agent skill cannot contain prompt_template")
            if not self.bundle_files and not (info.context or {}).get("inherited_bundle"):
                raise ValueError("deep_agent skill requires at least one bundle file")
            total_bytes = sum(len(item.content.encode("utf-8")) for item in self.bundle_files)
            if total_bytes > 1_048_576:
                raise ValueError("deep_agent bundle exceeds 1 MiB")
        return self


#: Secret-shaped default values.  Names are not enough: a variable called
#: ``UPSTREAM_HEADER`` whose default is ``Bearer eyJ...`` is still a leaked secret,
#: and it must never reach Redis, a diff or a Version.
_SECRET_VALUE_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"-----BEGIN [A-Z ]*CERTIFICATE-----"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{12,}", re.IGNORECASE),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"),  # JWT
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bxox[abpors]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bASIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"\bxapp-[0-9]-[A-Za-z0-9-]{10,}"),
    re.compile(r"(?i)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token)\b\s*[:=]\s*\S{6,}"),
    re.compile(r"://[^/\s:@]+:[^/\s@]{4,}@"),  # credentials embedded in a URL
)


def looks_like_secret_value(value: str | None) -> bool:
    text = str(value or "")
    if not text.strip():
        return False
    return any(pattern.search(text) for pattern in _SECRET_VALUE_PATTERNS)


class EnvironmentRequirement(BaseModel):
    model_config = {"extra": "forbid"}

    name: str = Field(pattern=r"^[A-Z][A-Z0-9_]{0,63}$")
    purpose: str = Field(min_length=1)
    required: bool = False
    default: str | None = Field(default=None)

    @field_validator("name")
    @classmethod
    def reject_sensitive_names(cls, value: str) -> str:
        if any(
            marker in value
            for marker in ("SECRET", "TOKEN", "PASSWORD", "PASSWD", "API_KEY", "APIKEY", "PRIVATE_KEY", "CREDENTIAL")
        ):
            raise ValueError("secret environment requirements are not supported")
        return value

    @model_validator(mode="after")
    def reject_secret_shaped_default(self) -> "EnvironmentRequirement":
        if looks_like_secret_value(self.default):
            raise ValueError(
                f"environment default for {self.name} looks like a secret value and is not supported"
            )
        return self


#: The editable business envelope every authoring candidate shares, declared
#: once.  Both the model-facing draft contract and the manual-submit contract
#: reuse these, so manual and model candidates share the same required fields
#: and resource guards. Prose length is guidance, never a validity gate.
AuthoringDisplayName = Annotated[str, Field(min_length=1)]
AuthoringDescription = Annotated[str, Field(min_length=1)]
AuthoringEnvironmentList = Annotated[
    list[EnvironmentRequirement], Field(default_factory=list, max_length=32)
]
AuthoringResourceList = Annotated[list[AuthoringResource], Field(default_factory=list, max_length=8)]
AuthoringOptionalNotes = Annotated[
    list[Annotated[str, Field(min_length=1)]],
    Field(default_factory=list,
          description="草稿的可选细节、默认值及待补资料备注，不阻塞构建；构建决策缺失时应返回 ask。"),
]


class GeneralAuthoringModelDraft(BaseModel):
    """Strict output contract for the authoring model.

    Host-owned identity, ACL, readiness and model provenance are deliberately not
    part of this model-facing schema.
    """

    model_config = {"extra": "forbid"}

    schema_version: Literal["general_authoring_draft_v1"]
    object_type: Literal["skill"]
    turn_type: Literal["draft", "ask", "refuse"] = "draft"
    assistant_text: str = Field(default="")
    open_questions: AuthoringOptionalNotes
    display_name: str | None = Field(default=None, min_length=1)
    description: str | None = Field(default=None, min_length=1)
    skill_spec: SkillDraftSpec | None = None
    environment_requirements: AuthoringEnvironmentList = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_object_spec(self) -> "GeneralAuthoringModelDraft":
        if self.turn_type != "draft":
            if not self.assistant_text.strip():
                raise ValueError("ask/refuse requires assistant_text")
            if self.skill_spec is not None:
                raise ValueError("ask/refuse cannot carry a draft")
        elif self.skill_spec is None or not self.display_name or not self.description:
            raise ValueError("skill draft requires identity and skill_spec")
        if self.skill_spec and (self.skill_spec.template or {}).get('variant') == 'medication_review':
            from app.services.material_blocks.templates import MEDICATION_TOPIC_QUERY
            # Freeze the authoring purpose, never the runtime patient input.
            # Custom declared queries remain authoritative and reviewable.
            for block in (self.skill_spec.material_plan or {}).get('blocks', []):
                if block.get('block') == 'knowledge.topic_search' and block.get('params', {}).get('queries') == [MEDICATION_TOPIC_QUERY]:
                    block['params']['queries'] = [(str(self.description or '').strip() or MEDICATION_TOPIC_QUERY)[:300]]
        if any(not q.strip() for q in self.open_questions):
            raise ValueError("open questions must be nonempty")
        return self


class GenerateAuthoringDraftRequest(BaseModel):
    model_config = {"extra": "forbid"}

    request_id: str = Field(min_length=8, max_length=96, pattern=r"^[A-Za-z0-9_-]+$")
    object_type: AuthoringObjectType
    description: AuthoringMessage = Field(min_length=1)
    resources: list[AuthoringResource] = Field(default_factory=list, max_length=8)


class UpdateAuthoringDraftRequest(BaseModel):
    model_config = {"extra": "forbid"}

    revision: int = Field(ge=1)
    display_name: str | None = Field(default=None, min_length=1)
    description: str | None = Field(default=None, min_length=1)
    resources: list[AuthoringResource] | None = Field(default=None, max_length=8)
    environment_defaults: dict[str, str] | None = None


class RevisionRequest(BaseModel):
    model_config = {"extra": "forbid"}

    revision: int = Field(ge=1)


class AuthoringDraftResponse(BaseModel):
    model_config = {"extra": "allow"}

    draft_id: str
    request_id: str
    state: str
    revision: int


class ExperimentalAgentAuthoringDraftCreateRequest(BaseModel):
    model_config = {"extra": "forbid"}

    create_request_id: str = Field(pattern=r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
    candidate_snapshot: dict[str, Any]


class ExperimentalAgentAuthoringSessionCreateRequest(BaseModel):
    model_config = {"extra": "forbid"}

    request_id: str = Field(min_length=1, max_length=128)
    session_id: str = Field(min_length=1, max_length=128)


class ExperimentalAgentAuthoringRunCreateRequest(BaseModel):
    model_config = {"extra": "forbid"}

    run_id: str = Field(min_length=1, max_length=128)
    prepare_request_id: str = Field(min_length=1, max_length=128)
    message: AuthoringMessage = Field(min_length=1)
    message_timestamp_ms: int = Field(strict=True, ge=0, le=9_007_199_254_740_991)


# ---------------------------------------------------------------------------
# Session API
# ---------------------------------------------------------------------------


class AuthoringSessionBase(BaseModel):
    model_config = {"extra": "forbid"}

    skill_id: str = Field(min_length=1, max_length=160)
    version_id: str = Field(min_length=1, max_length=160)


class AuthoringCollection(BaseModel):
    """One existing 资料库 folder the author picked as a knowledge scope.

    ``collection_id`` is a ``library_folders.folder_id``.  There is no Workflow
    knowledge store: the folder's readable membership is expanded into canonical
    documents by the existing dependency resolver when the Version is frozen.
    """

    model_config = {"extra": "forbid"}

    collection_id: str = Field(min_length=1, max_length=160)


class SkillBriefOperation(BaseModel):
    model_config = {"extra": "forbid"}
    connection_id: str = Field(min_length=1, max_length=160)
    operation_id: str = Field(min_length=1, max_length=160)


class SkillBriefChild(BaseModel):
    model_config = {"extra": "forbid"}
    skill_id: str = Field(min_length=1)
    skill_version_id: str = Field(min_length=1)


class SkillBriefChoices(BaseModel):
    model_config = {"extra": "forbid"}
    object: Literal["single", "batch", "table", "question", "document"]
    source: Literal["records", "runtime", "bound", "undecided", "operation"]
    result: Literal["text", "json", "file", "report"]
    multiple_steps: bool = Field(default=False, strict=True)
    operation: SkillBriefOperation | None = None
    template_variant: Literal["medication_review", "general_record_check"] | None = None
    batch_child: SkillBriefChild | None = None


class SkillBriefEditRequest(BaseModel):
    model_config = {"extra": "forbid"}
    expected_revision: int = Field(ge=0)
    expected_brief_revision: int = Field(ge=1)
    raw_text: AuthoringMessage
    choices: SkillBriefChoices
    table_checks: list[dict[str, Any]] | None = None

    @model_validator(mode="after")
    def require_text_except_batch(self) -> "SkillBriefEditRequest":
        if self.choices.object != "batch" and not self.raw_text:
            raise ValueError("请先写下你的需求。")
        return self


class SkillBriefConfirmRequest(BaseModel):
    model_config = {"extra": "forbid"}
    expected_revision: int = Field(ge=0)
    expected_brief_revision: int = Field(ge=1)
    content_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    turn_id: str = Field(min_length=8, max_length=96, pattern=r"^[A-Za-z0-9_-]+$")


class CreateAuthoringSessionRequest(BaseModel):
    model_config = {"extra": "forbid"}

    request_id: str = Field(min_length=8, max_length=96, pattern=r"^[A-Za-z0-9_-]+$")
    object_type: AuthoringObjectType
    operation: Literal["create", "revise"] = "create"
    description: AuthoringMessage = Field(default="")
    resources: list[AuthoringResource] = Field(default_factory=list, max_length=8)
    collections: list[AuthoringCollection] = Field(default_factory=list, max_length=8)
    base: AuthoringSessionBase | None = None
    brief_choices: SkillBriefChoices | None = None

    @model_validator(mode="after")
    def validate_operation(self) -> "CreateAuthoringSessionRequest":
        if self.operation == "revise" and self.brief_choices is not None:
            raise ValueError("Brief is only available for new creation")
        if self.operation == "revise" and self.base is None:
            raise ValueError("revise sessions require a base version")
        if self.operation == "create" and self.base is not None:
            raise ValueError("create sessions must not carry a base version")
        if self.operation == "revise" and self.resources:
            # skill_kb_bindings are skill-level; a revise session inherits them read-only.
            raise ValueError("resource_change_requires_new_object")
        if self.operation == "revise" and self.collections:
            # A revise session may only keep the baseline's own knowledge scope;
            # widening it here would grow the published Skill's reach.
            raise ValueError("resource_change_requires_new_object")
        return self


class AuthoringTurnRequest(BaseModel):
    model_config = {"extra": "forbid"}

    turn_id: str = Field(min_length=8, max_length=96, pattern=r"^[A-Za-z0-9_-]+$")
    expected_revision: int = Field(ge=0)
    message: AuthoringMessage = Field(min_length=1)


class WorkflowV2DraftSpec(BaseModel):
    """The ``workflow_spec`` a ``general_workflow_v2`` candidate may carry.

    V2 keeps its whole contract inside the graph — the start step owns the run
    form and the output step owns the returned fields — so there is deliberately
    no second input/output schema here.  ``format`` is host-owned: it is checked
    against the session and rewritten, never taken as the candidate's word.
    """

    model_config = {"extra": "forbid"}

    format: Literal["general_workflow_v2"] | None = None
    workflow_definition: dict[str, Any]
    batch_report: 'BatchReportRequirement | None' = None
    table_input_policy: dict[str, Any] | None = None
    evidence_requirements: list[EvidenceRequirement] = Field(default_factory=list, max_length=100)
    conclusion_terms: list[str] = Field(default_factory=list, max_length=100)
    conclusion_format: dict[str, Any] | None = None

    @model_validator(mode="after")
    def validate_evidence(self):
        from app.services.evidence_floor_service import validate_evidence_config
        validate_evidence_config(self.model_dump())
        return self


class WorkflowV2ManualCandidate(BaseModel):
    """Strict contract for a hand-written / canvas ``PUT /candidate``.

    The graph validator only ever sees ``workflow_definition``, so without this
    the rest of the envelope — name, description, environment declarations and
    the resource plan — would reach Redis, the public session and the diff
    unvalidated.  Reusing :class:`EnvironmentRequirement` is the point: it is
    already the owner of "no secret-shaped default reaches Redis, a diff or a
    Version", and a manual submit must not be a way around it.
    """

    model_config = {"extra": "forbid"}

    object_type: Literal["workflow"]
    display_name: AuthoringDisplayName
    description: AuthoringDescription
    workflow_spec: WorkflowV2DraftSpec
    environment_requirements: AuthoringEnvironmentList
    resources: AuthoringResourceList
    open_questions: AuthoringOptionalNotes


class AuthoringCandidateRequest(BaseModel):
    model_config = {"extra": "forbid"}

    expected_revision: int = Field(ge=0)
    candidate: dict[str, Any]


class AuthoringRevisionRequest(BaseModel):
    model_config = {"extra": "forbid"}

    expected_revision: int = Field(ge=0)


class AuthoringApplyRequest(BaseModel):
    model_config = {"extra": "forbid"}

    expected_revision: int = Field(ge=0)
    brief_review_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    apply_request_id: str = Field(min_length=8, max_length=96, pattern=r"^[A-Za-z0-9_-]+$")


class BundleAssetOperationRequest(BaseModel):
    """Direct user request only; never part of SkillDraftSpec or model tools."""
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    operation_id: str = Field(min_length=1, max_length=128, strict=True)
    action: Literal['add', 'replace', 'delete']
    file_id: str | None = Field(default=None, min_length=1, max_length=200, strict=True)
    role: Literal['input_sample', 'output_sample', 'template', 'reference', 'script', 'readme'] | None = None
    target_ref: str | None = Field(default=None, min_length=1, max_length=128, strict=True)
    before_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$', strict=True)
    confirmed: bool = Field(default=False, strict=True)

    @model_validator(mode='after')
    def validate_operation(self):
        if self.action == 'add':
            valid = self.file_id and self.role and not self.target_ref and not self.before_sha256
        elif self.action == 'replace':
            valid = self.file_id and self.target_ref and self.before_sha256 and self.confirmed and self.role is None
        else:
            valid = self.target_ref and self.before_sha256 and self.confirmed and self.file_id is None and self.role is None
        if not valid:
            raise ValueError('asset_operation_confirmation_invalid')
        return self
