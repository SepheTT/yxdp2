from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, model_validator
from app.services.patient_record_qa_contract import ToolInput


class ArtifactMeta(BaseModel):
    """Minimal artifact payload embedded in chat responses / tool_result JSON.

    Shared shape across:
    - UiChatMessageResponse.artifact_metas (assistant persisted path)
    - toolInvocation.result JSON artifact_metas (run_skill path)
    - GET /sessions/{id}/artifacts list items are a superset of this model
    """

    artifact_id: str
    title: str
    content_type: Literal["markdown", "html", "code", "text"]
    current_version: int
    editable: bool
    source_type: Literal["ai_generated", "job_run"]


class CreateSessionRequest(BaseModel):
    title: str = ""
    model_name: Optional[str] = None
    default_skill_id: Optional[str] = None
    session_type: Literal["chat", "knowledge_query", "patient_record"] = "chat"


class UpdateSessionRequest(BaseModel):
    title: Optional[str] = None
    status: Optional[str] = None  # active | archived
    model_name: Optional[str] = None


class ComposerRecord(BaseModel):
    encounter_id: str = Field(min_length=1, max_length=120)
    version_id: str = Field(min_length=1, max_length=120)
    label: str = Field(min_length=1, max_length=500)


class SendMessageRequest(BaseModel):
    composer_skill_mode: Literal['prepare'] | None = None
    composer_intent: Literal['material_task'] | None = None
    composer_record: ComposerRecord | None = None
    patient_record_operation: Optional[ToolInput] = None
    patient_record_binding_revision: Optional[int] = Field(None, ge=1)
    patient_record_focus: List[str] = Field(default_factory=list)
    source_qa_mode: Optional[Literal["source_qa", "enhanced"]] = None
    content: str
    client_message_id: Optional[str] = None
    retry_source_message_id: Optional[str] = Field(None, max_length=120)
    controlled_output_mode: Optional[Literal["excerpt", "explanation"]] = None
    document_answer_mode: Literal["document_only", "model_general"] = "document_only"
    requested_skill_id: Optional[str] = None
    #: Exact published version the "在对话中使用" handoff opened with. It is only
    #: honoured together with ``requested_skill_id``; the host re-validates that
    #: it belongs to that Skill, is published and is runnable by this caller and
    #: refuses the turn otherwise rather than silently using the newest version.
    requested_skill_version_id: Optional[str] = None
    #: Host-owned turn that produced the persisted capability selection. The
    #: server consumes it atomically; it never trusts a client-supplied copy of
    #: the original task or source material.
    selection_source_turn_id: Optional[str] = Field(None, max_length=120)
    capability_selection_decision: Optional[Literal["native"]] = None
    file_ids: Optional[List[str]] = None
    referenced_file_ids: Optional[List[str]] = None
    selected_document_ids: List[str] = Field(default_factory=list, max_length=100)
    selected_collection_ids: List[str] = Field(default_factory=list, max_length=100)
    pinned_inputs: Optional[Dict[str, str]] = None

    @model_validator(mode="after")
    def validate_capability_selection_decision(self):
        if self.capability_selection_decision is not None and (
            not str(self.selection_source_turn_id or "").strip()
            or self.requested_skill_id is not None
            or self.requested_skill_version_id is not None
        ):
            raise ValueError("capability_selection_decision_invalid")
        return self


class FastAnswerRecentContextItem(BaseModel):
    model_config = {"extra": "forbid"}

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=4000)


class FastAnswerRequest(BaseModel):
    """Small, explicit request contract for direct KB answering.

    It intentionally has no Agent messages, tool results, receipts, or model
    planning fields. The path session id is authoritative; ``session_id`` must
    repeat it exactly so accidental cross-session submissions fail closed.
    """

    model_config = {"extra": "forbid"}

    question: str = Field(..., min_length=1, max_length=131072)
    selected_document_ids: List[str] = Field(default_factory=list, max_length=100)
    selected_collection_ids: List[str] = Field(default_factory=list, max_length=100)
    session_id: str = Field(..., min_length=1, max_length=120)
    recent_context: List[FastAnswerRecentContextItem] = Field(
        default_factory=list,
        max_length=4,
    )
    answer_mode: Literal["fast_answer", "evidence_first"] = "fast_answer"
    client_message_id: Optional[str] = Field(None, max_length=200)
    bypass_validated_replay: bool = False


class DocumentFeedbackStateRequest(BaseModel):
    reaction: Literal["up", "down", "none"]
    case_type: Optional[
        Literal[
            "missing_knowledge",
            "knowledge_claim_incorrect",
            "citation_mismatch",
            "source_structure_error",
            "answer_synthesis_error",
            "outside_document",
            "partial_answer",
            "wrong_answer",
            "no_answer",
        ]
    ] = None
    note: str = Field("", max_length=2000)


class CreateFreshDedicatedSkillTaskRequest(BaseModel):
    """Narrow selection handoff; parent result/evidence fields are forbidden."""

    model_config = {"extra": "forbid"}

    skill_id: str = Field(..., min_length=1, max_length=120)
    skill_version_id: str = Field(..., min_length=1, max_length=120)
    client_request_id: str = Field(..., min_length=1, max_length=128)
    original_request: str = Field(..., min_length=1, max_length=131072)
    file_ids: List[str] = Field(default_factory=list, max_length=100)
    referenced_file_ids: List[str] = Field(default_factory=list, max_length=100)
    selected_document_ids: List[str] = Field(default_factory=list, max_length=100)
    selected_collection_ids: List[str] = Field(default_factory=list, max_length=100)
    parent_run_id: str = Field(..., min_length=1, max_length=120)
    parent_session_id: str = Field(..., min_length=1, max_length=120)
    validated_target: Dict[str, Any]
    archive_existing_active: bool = False


class AIEditRequest(BaseModel):
    selected_text: str = Field(..., max_length=4000)
    instruction: str = Field(..., max_length=200)
    context_before: str = Field("", max_length=2000)
    context_after: str = Field("", max_length=2000)
    session_id: Optional[str] = None  # for audit


class ChatSessionResponse(BaseModel):
    session_id: str
    title: str
    user_id: str
    model_name: Optional[str] = None
    status: str
    message_count: int
    last_message_at: Optional[str] = None
    created_at: str
    updated_at: str
    # Response stays open for historical/internal session kinds. New public
    # sessions are constrained by CreateSessionRequest instead.
    session_type: Optional[str] = None
    pinned_skill_id: Optional[str] = None
    pinned_inputs_json: Optional[str] = None
    default_skill_id: Optional[str] = None
    default_skill_name: Optional[str] = None
    default_skill_status: Optional[Literal["active", "unavailable"]] = None
    source_qa_preferences: Optional[Dict[str, Any]] = None
    document_context_json: Optional[str] = None
    runtime_kind: Literal["legacy", "pi_v1"] = "legacy"
    runtime_lifecycle_state: Literal[
        "open", "resetting", "deleting", "lifecycle_failed"
    ] = "open"
    runtime_assigned_at: Optional[str] = None


class UpdateDefaultSkillRequest(BaseModel):
    """PATCH /chat/sessions/{id}/default-skill — skill_id=None to clear."""

    skill_id: Optional[str] = None


class ToolInvocationData(BaseModel):
    """v4 ToolInvocation — nested inside tool-invocation part."""

    model_config = {"populate_by_name": True}

    toolCallId: str = Field(..., alias="toolCallId")
    toolName: str = Field(..., alias="toolName")
    args: Dict = {}
    state: str = "call"  # "partial-call" | "call" | "result"
    result: Optional[str] = None


class UiMessagePart(BaseModel):
    """AI SDK v4 Message.parts union type."""

    model_config = {"populate_by_name": True}

    type: str  # "text" | "tool-invocation"
    text: Optional[str] = None
    toolInvocation: Optional[ToolInvocationData] = Field(None, alias="toolInvocation")


class UiChatMessageResponse(BaseModel):
    """Aligned with AI SDK v4 Message interface.

    content is required (string). parts is optional (v4.3+).
    createdAt is ISO string — frontend adapter converts to Date.
    """

    model_config = {"populate_by_name": True}

    id: str
    role: str
    content: str
    parts: List[UiMessagePart] = []
    createdAt: Optional[str] = Field(None, alias="createdAt")
    artifact_metas: Optional[List[ArtifactMeta]] = None
    messageType: Literal['skill_run_request', 'skill_run_card'] | None = None
    skillRunCard: Optional[Dict[str, Any]] = None
    composerRecord: Optional[Dict[str, str]] = None
