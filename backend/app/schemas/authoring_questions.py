"""Creation-only questionnaire. Public writes never accept host receipts."""
from __future__ import annotations

import json
from typing import Annotated, Literal
from pydantic import BaseModel, Field, model_validator
from app.schemas.authoring_light import CoreAnswer, Topic

Text = Annotated[str, Field(strict=True, max_length=262144)]
Id = Annotated[str, Field(strict=True, min_length=1, max_length=128, pattern=r'^[A-Za-z0-9_.:-]+$')]
Digest = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
ItemKind = Literal['aspect', 'field', 'scenario', 'condition', 'source', 'relationship',
                   'calculation', 'representation', 'expression', 'rule', 'parameter', 'dispute', 'inventory']


class Strict(BaseModel):
    model_config = {'extra': 'forbid'}

    @model_validator(mode='after')
    def valid_text(self):
        raw = json.dumps(self.model_dump(), ensure_ascii=False)
        try:
            size = len(raw.encode('utf-8'))
        except UnicodeEncodeError as exc:
            raise ValueError('questionnaire_invalid_utf8') from exc
        if '\\u0000' in raw or size > 8 * 1024 * 1024:
            raise ValueError('questionnaire_capacity_exceeded')
        return self


class QuestionnaireMarker(Strict):
    schema_version: Literal['authoring_questions/v1', 'authoring_questions/v2', 'authoring_questions/v3'] = 'authoring_questions/v1'
    original_requirement: Text


class RegisteredItem(Strict):
    id: Id
    kind: ItemKind
    label: str = Field(strict=True, min_length=1, max_length=1000)
    roles: list[Literal['time', 'summary']] = Field(default_factory=list, max_length=2)
    aspect_ids: list[Id] = Field(default_factory=list, max_length=100)
    scenario_ids: list[Id] = Field(default_factory=list, max_length=100)
    field_ids: list[Id] = Field(default_factory=list, max_length=100)
    related_ids: list[Id] = Field(default_factory=list, max_length=100)


class AnswerSource(Strict):
    kind: Literal['author_text', 'source_text', 'assistant_suggestion']
    # Each source witnesses one exact answer fragment/parameter, never an entire attachment.
    fragment: Text
    original_text: Text
    origin_candidate_id: Id | None = None
    file_id: Id | None = None
    document_id: str | None = None
    parse_run_id: str | None = None
    document_ir_hash: str | None = None
    item_id: str | None = Field(default=None, max_length=300)
    item_hash: Digest | None = None
    context_item_ids: list[str] = Field(default_factory=list, max_length=100)
    context_hash: Digest | None = None
    # Author attests having checked the required premise/header/footnote relationships.
    context_checked: bool = Field(default=False, strict=True)
    applicability: Text = ''


class DraftAnswer(Strict):
    text: Text = ''
    requested_disposition: Literal['author', 'source', 'not_applicable', 'reference', 'pending'] = 'author'
    scope: Text = ''
    premise: Text = ''
    reason: Text = ''
    impact: Text = ''
    pending_reason: Text = ''
    responsibility: Text = ''
    empty_inventory_reason: Text = ''
    labels: list[str] = Field(default_factory=list, max_length=30)
    sources: list[AnswerSource] = Field(default_factory=list, max_length=100)
    reference_question_id: Id | None = None
    dependency_question_ids: list[Id] = Field(default_factory=list, max_length=100)


class RegistrationScope(Strict):
    state: Literal['unresolved', 'selected', 'not_applicable'] = 'unresolved'
    reason: Text = ''
    impact: Text = ''


class RegistrationRow(RegisteredItem):
    scope: RegistrationScope = Field(default_factory=RegistrationScope)


class ImpactCase(Strict):
    gap_types: list[Literal['missing', 'unread', 'unreadable', 'conflict', 'invalid', 'ambiguous']] = Field(min_length=1, max_length=6)
    fragment: Text


class SharedDecisionInput(Strict):
    decision_id: Id
    template_id: Id
    answer: DraftAnswer
    dependency_decision_ids: list[Id] = Field(default_factory=list, max_length=100)
    dependencies_complete: bool = Field(default=False, strict=True)
    # A structural premise, never inferred from the answer's prose.
    empty_inventory_kinds: list[ItemKind] = Field(default_factory=list, max_length=13)
    impact_cases: list[ImpactCase] = Field(default_factory=list, max_length=6)


class SharedDecision(SharedDecisionInput):
    content_revision: int = Field(ge=1, strict=True)


class GroupMemberInput(Strict):
    question_id: Id
    decision_id: Id
    replaces_resolution_ref: str | None = Field(default=None, max_length=300)
    replace_independent: bool = Field(default=False, strict=True)


class GroupDraft(Strict):
    group_id: Id
    family_id: Id
    members: list[GroupMemberInput] = Field(default_factory=list, max_length=20000)


class ResolutionBinding(Strict):
    resolution_kind: Literal['direct', 'shared', 'not_applicable']
    confirmation_id: str | None = None
    group_confirmation_id: Id | None = None
    decision_id: Id | None = None
    content_revision: int | None = Field(default=None, ge=1)
    member_hash: Digest | None = None


class GroupConfirmation(Strict):
    group_confirmation_id: Id
    group_id: Id
    family_id: Id
    confirmed_by: str
    confirmed_at: str
    request_id: Id
    source_revision: int
    required_manifest_hash: Digest
    group_members_hash: Digest
    group_readback_hash: Digest
    decision_bundle_hash: Digest
    decision_snapshots: list[SharedDecision]
    dependency_bindings: dict[str, dict]
    members: list[dict]
    exceptions: list[dict]
    scope_snapshot: list[dict]
    displayed_coverage_snapshot: list[dict]
    source_context_attestations: dict[str, str]
    source_context_snapshot: dict[str, list[dict]]
    body_patch_hash: Digest
    payload_hash: Digest


class ConfirmQuestionGroupRequest(Strict):
    expected_revision: int = Field(ge=0, strict=True)
    request_id: Id
    family_id: Id
    group_members_hash: Digest
    group_readback_hash: Digest
    decision_bundle_hash: Digest
    targets_before_hash: Digest
    displayed_coverage_hash: Digest
    acknowledges_displayed_scope: bool = Field(strict=True)
    source_context_attestations: dict[str, Digest] = Field(default_factory=dict, max_length=2000)

    @model_validator(mode='after')
    def explicit_action(self):
        if not self.acknowledges_displayed_scope:
            raise ValueError('questionnaire_scope_acknowledgement_required')
        return self


class QuestionnaireEdit(Strict):
    action: Literal['add_item', 'rename_item', 'request_remove', 'answer', 'add_question', 'source_ambiguity', 'requirement',
                    'upgrade_groups', 'register_items', 'set_item_scope', 'save_group', 'request_item_update',
                    'upgrade_light', 'core_answer', 'supplement', 'light_material']
    core_answer: CoreAnswer | None = None
    topic: Topic | None = None
    item_id: Id | None = None
    kind: ItemKind | None = None
    label: str | None = Field(default=None, min_length=1, max_length=4000)
    roles: list[Literal['time', 'summary']] = Field(default_factory=list, max_length=2)
    aspect_ids: list[Id] = Field(default_factory=list, max_length=100)
    scenario_ids: list[Id] = Field(default_factory=list, max_length=100)
    field_ids: list[Id] = Field(default_factory=list, max_length=100)
    related_ids: list[Id] = Field(default_factory=list, max_length=100)
    question_id: Id | None = None
    answer: DraftAnswer | None = None
    text: Text | None = None
    reason: Text = ''
    registration_scope: RegistrationScope | None = None
    registration_rows: list[RegistrationRow] = Field(default_factory=list, max_length=2000)
    registration_row: RegistrationRow | None = None
    group: GroupDraft | None = None
    decisions: list[SharedDecisionInput] = Field(default_factory=list, max_length=2000)
    dependencies_complete: bool = Field(default=False, strict=True)
    dependency_decision_ids: list[Id] = Field(default_factory=list, max_length=100)
    impact_cases: list[ImpactCase] = Field(default_factory=list, max_length=6)


class QuestionnaireState(QuestionnaireMarker):
    skeleton_version: Literal['generic_judgement_questions/v1'] = 'generic_judgement_questions/v1'
    items: list[RegisteredItem] = Field(default_factory=list, max_length=2000)
    answers: dict[str, DraftAnswer] = Field(default_factory=dict, max_length=20000)
    custom_questions: list[dict] = Field(default_factory=list, max_length=2000)
    scope_requests: list[dict] = Field(default_factory=list, max_length=2000)
    retired_items: list[dict] = Field(default_factory=list, max_length=2000)
    confirmations: list[dict] = Field(default_factory=list, max_length=20000)
    invalidations: list[dict] = Field(default_factory=list, max_length=20000)
    edit_receipts: dict[str, dict] = Field(default_factory=dict, max_length=20000)
    shape_receipt: dict | None = None
    shared_decisions: dict[str, SharedDecision] = Field(default_factory=dict, max_length=20000)
    group_drafts: dict[str, GroupDraft] = Field(default_factory=dict, max_length=2000)
    group_confirmations: list[GroupConfirmation] = Field(default_factory=list, max_length=20000)
    resolution_bindings: dict[str, ResolutionBinding] = Field(default_factory=dict, max_length=20000)
    registration_scopes: dict[str, dict] = Field(default_factory=dict, max_length=2000)
    direct_dependencies: dict[str, dict] = Field(default_factory=dict, max_length=20000)
    direct_impacts: dict[str, list[ImpactCase]] = Field(default_factory=dict, max_length=20000)
    scope_change_history: list[dict] = Field(default_factory=list, max_length=2000)
    legacy_confirmation_receipt_count: int = Field(default=0, ge=0, strict=True)
    migrated_scope_bindings: dict[str, Digest] = Field(default_factory=dict, max_length=20000)
    core_answers: dict[str, CoreAnswer] = Field(default_factory=dict, max_length=10)
    core_confirmations: list[dict] = Field(default_factory=list, max_length=20000)
    supplements: dict[Topic, Text] = Field(default_factory=dict, max_length=8)
    supplement_confirmations: list[dict] = Field(default_factory=list, max_length=20000)
    light_material: Literal['', 'record', 'report', 'prescription', 'other'] = ''
    record_core_defaults: bool = False


class ConfirmQuestionRequest(Strict):
    expected_revision: int = Field(ge=0, strict=True)
    request_id: Id
    disposition: Literal['author', 'source', 'not_applicable', 'reference', 'scope_change']
    answer_hash: Digest
    readback_hash: Digest
    source_hash: Digest
    target_before_hash: Digest


class CompleteQuestionnaireRequest(Strict):
    expected_revision: int = Field(ge=0, strict=True)
    request_id: Id
    readback_hash: Digest
