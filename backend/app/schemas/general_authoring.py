from __future__ import annotations

import json
import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, RootModel, field_validator, model_validator


AuthoringObjectType = Literal["skill", "workflow"]
AuthoringRuntimeMode = Literal["default", "deep_agent"]
ResourceRole = Literal["reference", "sample", "data_source"]


class AuthoringFieldOption(BaseModel):
    model_config = {"extra": "forbid"}

    label: str = Field(min_length=1, max_length=120)
    value: str = Field(min_length=1, max_length=200)


class AuthoringField(BaseModel):
    model_config = {"extra": "forbid"}

    key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    label: str = Field(min_length=1, max_length=80)
    type: Literal["text", "number", "textarea", "select", "date", "switch"]
    required: bool = False
    description: str | None = Field(default=None, max_length=300)
    options: list[AuthoringFieldOption] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def validate_options(self) -> "AuthoringField":
        if self.type == "select" and not self.options:
            raise ValueError("select field requires options")
        if self.type != "select" and self.options:
            raise ValueError("only select fields may declare options")
        return self


class ResultContract(BaseModel):
    model_config = {"extra": "forbid"}

    kind: Literal["text", "json", "file"]
    description: str = Field(min_length=1, max_length=500)
    required_keys: list[str] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def validate_required_keys(self) -> "ResultContract":
        normalized = [item.strip() for item in self.required_keys if item.strip()]
        if len(normalized) != len(set(normalized)):
            raise ValueError("result_contract.required_keys must be unique")
        if self.kind == "json" and not normalized:
            raise ValueError("json result_contract requires required_keys")
        if self.kind != "json" and normalized:
            raise ValueError("required_keys is only valid for json results")
        self.required_keys = normalized
        return self


class AuthoringInputSchema(BaseModel):
    model_config = {"extra": "forbid"}

    source: Literal["prompt_editor"] = "prompt_editor"
    fields: list[AuthoringField] = Field(min_length=1, max_length=32)

    @model_validator(mode="after")
    def validate_fields(self) -> "AuthoringInputSchema":
        keys = [field.key for field in self.fields]
        if len(keys) != len(set(keys)):
            raise ValueError("input_schema field keys must be unique")
        if not any(field.required for field in self.fields):
            raise ValueError("input_schema requires at least one required field")
        return self


class AuthoringOutputSchema(BaseModel):
    model_config = {"extra": "forbid"}

    source: Literal["prompt_editor"] = "prompt_editor"
    fields: list[AuthoringField] = Field(default_factory=list, max_length=32)
    model_config_values: dict[str, Any] = Field(default_factory=dict, alias="model_config")
    result_contract: ResultContract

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
    display_name: str | None = Field(default=None, max_length=255)
    doc_id: str | None = None
    collection_id: str | None = None
    version_policy: Literal["live_bound_document"] | None = None
    readable: bool | None = None
    index_status: str | None = Field(default=None, max_length=80)
    searchable: bool | None = None


class BundleFile(BaseModel):
    model_config = {"extra": "forbid"}

    path: str = Field(min_length=1, max_length=240)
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


class SkillDraftSpec(BaseModel):
    model_config = {"extra": "forbid"}

    runtime_mode: AuthoringRuntimeMode
    input_schema: AuthoringInputSchema
    output_schema: AuthoringOutputSchema
    prompt_template: str | None = Field(default=None, max_length=8000)
    knowledge_policy: KnowledgePolicy | None = None
    system_prompt: str | None = Field(default=None, max_length=8000)
    execution_protocol: Literal["code_block_v1", "tool_runtime_v1"] | None = None
    bundle_files: list[BundleFile] = Field(default_factory=list, max_length=32)
    external_operations: list[AuthoringExternalOperation] = Field(
        default_factory=list, max_length=50
    )

    @model_validator(mode="after")
    def validate_external_operations(self) -> "SkillDraftSpec":
        """Same runtime rule the version gate and the runtime assembly apply.

        Duplicated here only so an ineligible draft is refused while it is still
        a draft; the host re-derives eligibility from the live rows at Apply, so
        a candidate that got past this could still never reach a live system.
        """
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
    def validate_runtime_shape(self) -> "SkillDraftSpec":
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
            if not self.bundle_files:
                raise ValueError("deep_agent skill requires at least one bundle file")
            total_bytes = sum(len(item.content.encode("utf-8")) for item in self.bundle_files)
            if total_bytes > 1_048_576:
                raise ValueError("deep_agent bundle exceeds 1 MiB")
        return self


class WorkflowInputField(BaseModel):
    model_config = {"extra": "forbid"}

    key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    label: str = Field(min_length=1, max_length=80)
    type: Literal["text", "number", "boolean", "file"]
    required: bool = False
    description: str | None = Field(default=None, max_length=300)


class WorkflowDraftSpec(BaseModel):
    model_config = {"extra": "forbid"}

    input_schema: list[WorkflowInputField] = Field(min_length=1, max_length=32)
    output_schema: list[AuthoringField] = Field(default_factory=list, max_length=32)
    workflow_definition: dict[str, Any]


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
    purpose: str = Field(min_length=1, max_length=300)
    required: bool = False
    default: str | None = Field(default=None, max_length=2000)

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
#: reuse these, so a hand-written candidate can never carry a longer name or a
#: bigger environment list than the natural-language tools allow.
AuthoringDisplayName = Annotated[str, Field(min_length=1, max_length=120)]
AuthoringDescription = Annotated[str, Field(min_length=1, max_length=1000)]
AuthoringEnvironmentList = Annotated[
    list[EnvironmentRequirement], Field(default_factory=list, max_length=32)
]
AuthoringResourceList = Annotated[list[AuthoringResource], Field(default_factory=list, max_length=8)]


class GeneralAuthoringModelDraft(BaseModel):
    """Strict output contract for the authoring model.

    Host-owned identity, ACL, readiness and model provenance are deliberately not
    part of this model-facing schema.
    """

    model_config = {"extra": "forbid"}

    schema_version: Literal["general_authoring_draft_v1"]
    object_type: AuthoringObjectType
    display_name: AuthoringDisplayName
    description: AuthoringDescription
    skill_spec: SkillDraftSpec | None = None
    workflow_spec: WorkflowDraftSpec | None = None
    environment_requirements: AuthoringEnvironmentList

    @model_validator(mode="after")
    def validate_object_spec(self) -> "GeneralAuthoringModelDraft":
        if self.object_type == "skill":
            if self.skill_spec is None or self.workflow_spec is not None:
                raise ValueError("skill draft requires only skill_spec")
        elif self.workflow_spec is None or self.skill_spec is not None:
            raise ValueError("workflow draft requires only workflow_spec")
        return self


class GenerateAuthoringDraftRequest(BaseModel):
    model_config = {"extra": "forbid"}

    request_id: str = Field(min_length=8, max_length=96, pattern=r"^[A-Za-z0-9_-]+$")
    object_type: AuthoringObjectType
    description: str = Field(min_length=1, max_length=8000)
    resources: list[AuthoringResource] = Field(default_factory=list, max_length=8)


class UpdateAuthoringDraftRequest(BaseModel):
    model_config = {"extra": "forbid"}

    revision: int = Field(ge=1)
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, min_length=1, max_length=1000)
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
    message: str = Field(min_length=1, max_length=8000)
    message_timestamp_ms: int = Field(strict=True, ge=0, le=9_007_199_254_740_991)


# ---------------------------------------------------------------------------
# Workflow Planner / Node Builder (initial generation)
# ---------------------------------------------------------------------------

WorkflowNodeType = Literal[
    "start_input", "knowledge_retrieval", "llm", "skill", "condition", "output"
]


class _LinearWorkflowPlanNode(BaseModel):
    """A non-condition node declares only its linear successors."""

    model_config = {"extra": "forbid"}

    client_ref: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    type: Literal["start_input", "knowledge_retrieval", "llm", "skill", "output"]
    purpose: str = Field(min_length=1, max_length=300)
    next_refs: list[str] = Field(max_length=4)


class _ConditionWorkflowPlanNode(BaseModel):
    """A condition declares exactly the two frozen branch handles."""

    model_config = {"extra": "forbid"}

    client_ref: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    type: Literal["condition"]
    purpose: str = Field(min_length=1, max_length=300)
    branches: dict[Literal["yes", "no"], str]

    @model_validator(mode="after")
    def validate_branches(self) -> "_ConditionWorkflowPlanNode":
        if set(self.branches) != {"yes", "no"}:
            raise ValueError("condition nodes require both yes and no branches")
        return self


class WorkflowPlanNode(
    RootModel[
        Annotated[
            _LinearWorkflowPlanNode | _ConditionWorkflowPlanNode,
            Field(discriminator="type"),
        ]
    ]
):
    """Discriminated planner node; routing fields cannot be omitted or mixed."""

    @property
    def client_ref(self) -> str:
        return self.root.client_ref

    @property
    def type(self) -> WorkflowNodeType:
        return self.root.type

    @property
    def purpose(self) -> str:
        return self.root.purpose

    @property
    def next_refs(self) -> list[str]:
        return list(getattr(self.root, "next_refs", []))

    @property
    def branches(self) -> dict[Literal["yes", "no"], str]:
        return dict(getattr(self.root, "branches", {}))


class WorkflowPlan(BaseModel):
    model_config = {"extra": "forbid"}

    display_name: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=1000)
    summary: str = Field(min_length=1, max_length=1000)
    input_schema: list[WorkflowInputField] = Field(min_length=1, max_length=32)
    output_schema: list[AuthoringField] = Field(default_factory=list, max_length=32)
    nodes: list[WorkflowPlanNode] = Field(min_length=2, max_length=20)

    @model_validator(mode="after")
    def validate_graph_shape(self) -> "WorkflowPlan":
        refs = [node.client_ref for node in self.nodes]
        if len(refs) != len(set(refs)):
            raise ValueError("plan client_ref values must be unique")
        known = set(refs)
        for node in self.nodes:
            for target in list(node.next_refs) + list(node.branches.values()):
                if target not in known:
                    raise ValueError(f"plan references unknown node: {target}")
                if target == node.client_ref:
                    raise ValueError("a plan node cannot point at itself")
        starts = [node for node in self.nodes if node.type == "start_input"]
        outputs = [node for node in self.nodes if node.type == "output"]
        if len(starts) != 1:
            raise ValueError("plan requires exactly one start_input node")
        if len(outputs) != 1:
            raise ValueError("plan requires exactly one output node")
        return self


class WorkflowValueRef(BaseModel):
    model_config = {"extra": "forbid"}

    node_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    path: str = Field(pattern=r"^\$(?:\.[A-Za-z_][A-Za-z0-9_]{0,63}){0,8}$")

    @model_validator(mode="before")
    @classmethod
    def normalize_gateway_json_object(cls, value: Any) -> Any:
        # Some OpenAI-compatible gateways stringify a nested object even when
        # its tool schema says `type: object`.  Parse only a JSON object here;
        # the typed model and host graph validator still own all semantics.
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
            except (TypeError, ValueError):
                return value
            return parsed if isinstance(parsed, dict) else value
        return value


class WorkflowStartNodeData(BaseModel):
    model_config = {"extra": "forbid"}

    label: str = Field(default="", max_length=120)
    fields: list[WorkflowInputField] = Field(min_length=1, max_length=32)


class WorkflowKnowledgeNodeData(BaseModel):
    model_config = {"extra": "forbid"}

    label: str = Field(default="", max_length=120)
    query_ref: WorkflowValueRef
    doc_ids: list[str] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def validate_doc_ids(self) -> "WorkflowKnowledgeNodeData":
        if len(self.doc_ids) != len(set(self.doc_ids)):
            raise ValueError("knowledge node doc_ids must be unique")
        return self


class WorkflowLlmNodeData(BaseModel):
    model_config = {"extra": "forbid"}

    label: str = Field(default="", max_length=120)
    prompt_template: str = Field(min_length=1, max_length=8000)
    input_refs: dict[str, WorkflowValueRef] = Field(min_length=1, max_length=32)


class WorkflowSkillNodeData(BaseModel):
    model_config = {"extra": "forbid"}

    label: str = Field(default="", max_length=120)
    skill_id: str = Field(min_length=1, max_length=160)
    skill_name: str = Field(default="", max_length=120)
    input_mapping: dict[str, WorkflowValueRef] = Field(min_length=1, max_length=32)


class WorkflowConditionNodeData(BaseModel):
    model_config = {"extra": "forbid"}

    label: str = Field(default="", max_length=120)
    left: WorkflowValueRef
    operator: Literal["exists", "equals", "not_equals", "contains", "gt", "gte", "lt", "lte"]
    right: str | int | float | bool | WorkflowValueRef


class WorkflowOutputField(BaseModel):
    model_config = {"extra": "forbid"}

    key: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    label: str = Field(min_length=1, max_length=80)
    sources: list[WorkflowValueRef] = Field(min_length=1, max_length=20)
    required: bool
    primary: bool


class WorkflowOutputNodeData(BaseModel):
    model_config = {"extra": "forbid"}

    label: str = Field(default="", max_length=120)
    fields: list[WorkflowOutputField] = Field(min_length=1, max_length=32)


WorkflowNodeData = (
    WorkflowStartNodeData
    | WorkflowKnowledgeNodeData
    | WorkflowLlmNodeData
    | WorkflowSkillNodeData
    | WorkflowConditionNodeData
    | WorkflowOutputNodeData
)


class WorkflowNodeBuildResult(BaseModel):
    """One node payload with a model-facing schema for all six frozen types."""

    model_config = {"extra": "forbid"}

    client_ref: str = Field(min_length=1, max_length=64)
    type: WorkflowNodeType
    data: WorkflowNodeData

    @model_validator(mode="before")
    @classmethod
    def normalize_gateway_node_shape(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        normalized = dict(value)
        data = normalized.get("data")
        if isinstance(data, str):
            try:
                parsed = json.loads(data)
            except (TypeError, ValueError):
                parsed = data
            if isinstance(parsed, dict):
                normalized["data"] = parsed
                data = parsed
        extras = set(normalized) - {"client_ref", "type", "data"}
        if extras and ("data" not in normalized or data == {}):
            normalized["data"] = {key: normalized.pop(key) for key in sorted(extras)}
        return normalized

    @model_validator(mode="after")
    def validate_data_matches_type(self) -> "WorkflowNodeBuildResult":
        expected = {
            "start_input": WorkflowStartNodeData,
            "knowledge_retrieval": WorkflowKnowledgeNodeData,
            "llm": WorkflowLlmNodeData,
            "skill": WorkflowSkillNodeData,
            "condition": WorkflowConditionNodeData,
            "output": WorkflowOutputNodeData,
        }
        if not isinstance(self.data, expected[self.type]):
            raise ValueError(f"node data does not match type {self.type}")
        return self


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


class CreateAuthoringSessionRequest(BaseModel):
    model_config = {"extra": "forbid"}

    request_id: str = Field(min_length=8, max_length=96, pattern=r"^[A-Za-z0-9_-]+$")
    object_type: AuthoringObjectType
    operation: Literal["create", "revise"] = "create"
    description: str = Field(default="", max_length=8000)
    resources: list[AuthoringResource] = Field(default_factory=list, max_length=8)
    collections: list[AuthoringCollection] = Field(default_factory=list, max_length=8)
    base: AuthoringSessionBase | None = None

    @model_validator(mode="after")
    def validate_operation(self) -> "CreateAuthoringSessionRequest":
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
    message: str = Field(min_length=1, max_length=8000)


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
    apply_request_id: str = Field(min_length=8, max_length=96, pattern=r"^[A-Za-z0-9_-]+$")
