"""Persisted, incomplete form inputs; host generation fields are never writable."""
from __future__ import annotations

import copy
from typing import Annotated, Literal, Union
from uuid import UUID

from pydantic import BaseModel, Field, TypeAdapter, ValidationError, field_validator, model_serializer, model_validator
from pydantic_core import PydanticCustomError
from app.schemas.workflow_cards import WorkflowCards, Key
from app.schemas.decision import Decision
from app.schemas.author_shape import BatchReportRequirement, AuthorShape, ShapeConfirmation
from app.schemas.authoring_assist import ManualMaterialItem
from app.schemas.authoring_light import CoreSuggestion
from app.schemas.authoring_questions import QuestionnaireMarker, QuestionnaireState, QuestionnaireEdit
from app.schemas.general_authoring import AuthoringTableColumns
from app.schemas.authoring_writing import (
    CreationIntent, INVALID_WRITING_DATE_SLICES, INVALID_WRITING_SOURCE_PRIORITIES, TaskIntentSuggestion,
    WritingDateSlices, WritingRequirements, WritingSectionSuggestion, WritingSourcePriorities,
    normalize_writing_section_date_slices, normalize_writing_section_source_priorities,
    projected_writing_output,
)

FormAssetRole = Literal['input_sample', 'output_sample', 'template', 'reference', 'script', 'readme']
FormState = Literal['editing', 'generated', 'applied', 'published', 'archived']
RawText = Annotated[str, Field(strict=True, max_length=262144)]
FileId = Annotated[str, Field(strict=True, min_length=1, max_length=200, pattern=r'^[^\s\x00]+$')]


class FormAsset(BaseModel):
    model_config = {'extra': 'forbid'}
    file_id: FileId
    role: FormAssetRole


class FormAssetOperation(BaseModel):
    model_config = {'extra': 'forbid'}
    operation_id: str = Field(min_length=1, max_length=128, strict=True)
    action: Literal['add', 'replace', 'delete']
    file_id: FileId | None = None
    target_ref: str | None = Field(default=None, min_length=1, max_length=128)
    before_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    confirmed: bool = Field(default=False, strict=True)

    @model_validator(mode='after')
    def validate_operation(self):
        if self.action == 'add':
            valid = self.file_id and self.target_ref is None and self.before_sha256 is None
        else:
            valid = self.target_ref and self.before_sha256 and self.confirmed and (self.file_id if self.action == 'replace' else self.file_id is None)
        if not valid:
            raise ValueError('asset_operation_confirmation_invalid')
        return self


class CommonFormInput(BaseModel):
    model_config = {'extra': 'forbid'}
    name: str = Field(default='未命名能力', strict=True, max_length=200)
    purpose: RawText = ''
    input: RawText = ''
    checks: RawText = ''
    steps: RawText = ''
    output: RawText = ''
    basis: RawText = ''
    notes: RawText = ''
    assets: list[FormAsset] = Field(default_factory=list, max_length=32)
    basis_file_ids: list[FileId] = Field(default_factory=list, max_length=100)
    authoring_entry: AuthoringEntry | None = None

    @model_validator(mode='after')
    def validate_saved_input(self):
        # Save allows missing required generation fields and binary references.
        raw = [getattr(self, k) for k in ('name', 'purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes')]
        if self.authoring_entry is not None:
            import json
            raw.append(json.dumps(self.authoring_entry.model_dump(), ensure_ascii=False))
        # PostgreSQL JSONB cannot represent U+0000; reject rather than lose text
        # or let an otherwise valid request fail inside the database.
        if any('\x00' in value for value in raw):
            raise ValueError('form_text_invalid_character')
        try:
            size = sum(len(v.encode('utf-8')) for v in raw)
        except UnicodeEncodeError as exc:
            raise ValueError('form_text_invalid_utf8') from exc
        if size > 1048576:
            raise ValueError('form_text_too_large')
        ids = [a.file_id for a in self.assets]
        if len(ids) != len(set(ids)) or len(self.basis_file_ids) != len(set(self.basis_file_ids)):
            raise ValueError('form_duplicate_file_reference')
        return self


class FormExternalOperation(BaseModel):
    model_config = {'extra': 'forbid'}
    connection_id: FileId
    operation_id: FileId


class DecisionQuestion(BaseModel):
    model_config = {'extra': 'forbid'}
    id: str = Field(strict=True, min_length=1, max_length=128)
    rule_id: str | None = Field(default=None, min_length=1, max_length=128)
    path: str | None = Field(default=None, min_length=1, max_length=512)
    topic: str | None = Field(default=None, max_length=128)
    related_rule_ids: list[str] = Field(default_factory=list, max_length=256)
    kind: Literal['business', 'missing', 'format'] = 'business'
    question: str = Field(strict=True, min_length=1, max_length=4000)
    quote: str = Field(default='', strict=True, max_length=4000)
    options: list[str] = Field(default_factory=list, max_length=30)
    status: Literal['open', 'answered', 'skipped'] = 'open'
    answer: str | None = Field(default=None, min_length=1, max_length=4000)

    @model_validator(mode='after')
    def validate_question(self):
        if not (self.rule_id or self.path):
            raise ValueError('请指明问题对应的规则或位置')
        if (self.status == 'answered') != bool(self.answer and self.answer.strip()):
            raise ValueError('已回答的问题需要填写答案；未回答的问题不能携带答案')
        return self


class DecisionConfirmation(BaseModel):
    model_config = {'extra': 'forbid'}
    rules_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    questions_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    confirmed_by: str = Field(min_length=1)
    confirmed_at: str = Field(min_length=1)


class SaveDecisionRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    decision: Decision | None = None
    questions: list[DecisionQuestion] = Field(default_factory=list, max_length=256)


class AnswerDecisionQuestionRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    status: Literal['answered', 'skipped']
    answer: str | None = Field(default=None, min_length=1, max_length=4000)


class ConfirmDecisionRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    rules_hash: str = Field(pattern=r'^[0-9a-f]{64}$')


class ReviewDecisionChapterRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    chapter_id: str = Field(min_length=1, max_length=4000)
    content_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    reviewed: bool = Field(strict=True)


RUN_FIELD_LIMIT = 5


class RunField(BaseModel):
    """One question the author asks the user before every run; the host binds the answer verbatim."""
    model_config = {'extra': 'forbid'}
    # Host-generated; a public write may omit it for a new row (see services/run_fields.py).
    key: str | None = Field(default=None, pattern=r'^ask_[0-9a-f]{8}$')
    label: str = Field(strict=True, min_length=1, max_length=30, pattern=r'^[^\r\n\x00]*$')
    example: str = Field(default='', strict=True, max_length=60, pattern=r'^[^\r\n\x00]*$')
    required: bool = Field(default=True, strict=True)
    yes_no: bool = Field(default=False, strict=True)
    # A pasted name list the host looks up item by item; ``list_section`` is the
    # title of the report section that evaluates each hit (author's choice).
    name_list: bool = Field(default=False, strict=True)
    list_section: str = Field(default='', strict=True, max_length=40, pattern=r'^[^\r\n\x00]*$')

    @model_validator(mode='after')
    def validate_text(self):
        self.label, self.example = self.label.strip(), self.example.strip()
        self.list_section = self.list_section.strip()
        if not self.label:
            raise ValueError('run_field_label_required')
        if self.yes_no:
            self.example = ''
        if self.name_list and (self.yes_no or not self.list_section):
            raise ValueError('run_field_name_list_invalid')
        if not self.name_list and self.list_section:
            raise ValueError('run_field_name_list_invalid')
        return self

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        # Questions saved before name lists existed keep their exact shape and comparisons.
        value = handler(self)
        if not value.get('name_list'):
            value.pop('name_list', None)
            value.pop('list_section', None)
        return value


def validate_run_fields(fields: list[RunField]) -> list[RunField]:
    labels = [field.label for field in fields]
    keys = [field.key for field in fields if field.key is not None]
    if len(set(labels)) != len(labels) or len(set(keys)) != len(keys):
        raise ValueError('run_field_duplicate')
    if sum(field.name_list for field in fields) > 1:
        raise ValueError('run_field_name_list_duplicate')
    return fields


class AuthoringFormInput(CommonFormInput):
    mode: Literal['ability'] = 'ability'
    processing: Literal['material', 'table', 'encounter', 'document'] = 'material'
    record_variant: Literal['general_record_check', 'medication_review'] = 'general_record_check'
    focus_scope_label: str = Field(default='', strict=True, max_length=100, pattern=r'^[^\r\n\x00]*$')
    table_columns: AuthoringTableColumns | None = None
    asset_operations: list[FormAssetOperation] = Field(default_factory=list, max_length=256)
    operation: FormExternalOperation | None = None
    # The whole prose of a version the form did not build, edited as one text.
    # Absent (not empty) on ordinary forms, so their saved JSON and hashes stay unchanged.
    body: RawText | None = None
    show_normal_items: bool = Field(default=False, strict=True)
    # The result shape and the author's confirmation of it; absent on older forms.
    batch_report: BatchReportRequirement | None = None
    author_shape: AuthorShape | None = None
    author_shape_confirmation: ShapeConfirmation | None = None
    decision: Decision | None = None
    questions: list[DecisionQuestion] = Field(default_factory=list, max_length=256)
    decision_confirmation: DecisionConfirmation | None = None
    decision_chapter_reviews: dict[str, str] = Field(default_factory=dict, max_length=256)
    authoring_questions: QuestionnaireState | None = None
    creation_intent: CreationIntent | None = None
    writing_section_requirements: WritingRequirements | None = None
    writing_section_source_priorities: WritingSourcePriorities | None = None
    writing_section_date_slices: WritingDateSlices | None = None
    # Questions asked at run time; absent (not empty) when none, so saved JSON and hashes stay unchanged.
    run_fields: list[RunField] = Field(default_factory=list, max_length=RUN_FIELD_LIMIT)

    @model_validator(mode='before')
    @classmethod
    def preserve_confirmed_show(cls, value):
        # Old confirmations hashed the old default. Fill it before parsing so a
        # load/save round-trip does not change their shape or confirmation.
        if isinstance(value, dict) and value.get('author_shape_confirmation'):
            shape = value.get('author_shape')
            if isinstance(shape, dict) and 'show' not in shape:
                return {**value, 'author_shape': {**shape, 'show': 'problems_only'}}
        return value

    @model_validator(mode='after')
    def validate_body(self):
        writing = self.creation_intent is not None and self.creation_intent.kind == 'writing'
        if self.writing_section_source_priorities is not None:
            keys = [section.key for section in self.author_shape.sections] if self.author_shape is not None and writing else []
            try:
                self.writing_section_source_priorities = normalize_writing_section_source_priorities(
                    self.writing_section_source_priorities, keys) or None
            except ValueError as exc:
                raise PydanticCustomError(INVALID_WRITING_SOURCE_PRIORITIES, INVALID_WRITING_SOURCE_PRIORITIES) from exc
        if self.writing_section_date_slices is not None:
            keys = [section.key for section in self.author_shape.sections] if self.author_shape is not None and writing else []
            try:
                self.writing_section_date_slices = normalize_writing_section_date_slices(
                    self.writing_section_date_slices, keys) or None
            except ValueError as exc:
                raise PydanticCustomError(INVALID_WRITING_DATE_SLICES, INVALID_WRITING_DATE_SLICES) from exc
        if writing:
            # A describe suggestion can place prose requirements in any of the
            # seven columns. Writing has one editable home for extra wording;
            # move these bytes before clearing the checking-only columns.
            additions = [value for value in (self.checks, self.steps) if value.strip()]
            if additions:
                self.notes = '\n\n'.join(([self.notes] if self.notes else []) + additions)
            self.checks = self.steps = ''
            self.output = projected_writing_output(self.author_shape, self.writing_section_requirements)
            if len(self.notes) > 262144 or len(self.output) > 262144:
                raise ValueError('form_text_too_large')
            # Derived text must pass the same validation on the very first save
            # as it will after a reload, including total bytes and raw sources.
            self.validate_saved_input()
        for value in (self.writing_section_requirements or {}).values():
            if '\x00' in value:
                raise ValueError('form_text_invalid_character')
            try:
                value.encode('utf-8')
            except UnicodeEncodeError as exc:
                raise ValueError('form_text_invalid_utf8') from exc
        if self.writing_section_requirements is not None:
            try:
                prose_size = sum(len(getattr(self, key).encode('utf-8')) for key in ('name', 'purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes'))
                if self.authoring_entry is not None:
                    import json
                    prose_size += len(json.dumps(self.authoring_entry.model_dump(), ensure_ascii=False).encode('utf-8'))
                requirements_size = sum(len(value.encode('utf-8')) for value in self.writing_section_requirements.values())
            except UnicodeEncodeError as exc:
                raise ValueError('form_text_invalid_utf8') from exc
            if len(self.output) > 262144 or prose_size + requirements_size > 1048576:
                raise ValueError('form_text_too_large')
        if len({q.id for q in self.questions}) != len(self.questions):
            raise ValueError('规则问题编号不能重复')
        validate_run_fields(self.run_fields)
        if any(field.key is None for field in self.run_fields):
            raise ValueError('run_field_key_required')
        if self.body is not None:
            if '\x00' in self.body:
                raise ValueError('form_text_invalid_character')
            try:
                self.body.encode('utf-8')
            except UnicodeEncodeError as exc:
                raise ValueError('form_text_invalid_utf8') from exc
        return self

    @model_serializer(mode='wrap')
    def omit_absent_body(self, handler):
        data = handler(self)
        if self.body is None:
            data.pop('body', None)
        if self.operation is None:
            data.pop('operation', None)
        if not self.show_normal_items:
            data.pop('show_normal_items', None)
        if not self.focus_scope_label:
            data.pop('focus_scope_label', None)
        if not self.table_columns:
            data.pop('table_columns', None)
        for key in ('author_shape', 'author_shape_confirmation', 'batch_report', 'authoring_questions', 'creation_intent',
                    'writing_section_requirements', 'writing_section_source_priorities',
                    'writing_section_date_slices'):
            if getattr(self, key) is None:
                data.pop(key, None)
        if self.authoring_entry is None:
            data.pop('authoring_entry', None)
        if self.decision is None:
            data.pop('decision', None)
        else:
            data['decision'] = self.decision.model_dump(mode='json', by_alias=True, exclude_none=True)
        if not self.questions:
            data.pop('questions', None)
        if self.decision_confirmation is None:
            data.pop('decision_confirmation', None)
        if not self.decision_chapter_reviews:
            data.pop('decision_chapter_reviews', None)
        if not self.run_fields:
            data.pop('run_fields', None)
        return data


class BatchFlowSuggestion(BaseModel):
    model_config = {'extra': 'forbid'}
    object_kind: Literal['table', 'encounter']
    grouping: Literal['row', 'group', 'unspecified'] = 'unspecified'
    child_query: str = Field(default='', max_length=4000)
    summary_requirement: str = Field(default='', max_length=16000)
    unsupported_reason: str = Field(default='', max_length=4000)


class BatchFlowPlan(BatchFlowSuggestion):
    original_text: RawText
    confirmed_original_text: RawText | None = None
    child_skill_id: FileId | None = None
    child_version_id: FileId | None = None
    confirmed: bool = False


    @model_validator(mode='before')
    @classmethod
    def ignore_retired_summary_fields(cls, value):
        if isinstance(value, dict):
            return {key: item for key, item in value.items() if key not in {'summary_scope', 'single_section_edits'}}
        return value


class MaterialInputSuggestion(BaseModel):
    """Optional evidence of how the author wants to provide one main input."""
    model_config = {'extra': 'forbid'}
    source: Literal['selected', 'per_run', 'undecided'] | None = None
    source_quote: str | None = Field(default=None, min_length=1, max_length=4000)
    granularity: Literal['parts_then_merge', 'whole', 'undecided'] | None = None
    granularity_quote: str | None = Field(default=None, min_length=1, max_length=4000)

    @model_serializer(mode='wrap')
    def omit_unspecified(self, handler):
        return {key: value for key, value in handler(self).items() if value is not None}


class EntrySuggestion(BaseModel):
    """Saved UI suggestion, never an execution or confirmation declaration."""
    model_config = {'extra': 'forbid'}
    processing: Literal['material', 'table', 'encounter', 'document']
    multi_step: bool
    name: str = Field(default='', max_length=200)
    batch_plan: BatchFlowSuggestion | None = None
    empty_sections: list[Literal['purpose', 'input', 'checks', 'steps', 'output', 'basis', 'notes']] = Field(default_factory=list, max_length=7)
    fallback: bool = False
    fallback_reason: Literal['quote_unlocated', 'model_failed'] | None = None
    task_intent: TaskIntentSuggestion | None = None
    writing_sections: list[WritingSectionSuggestion] = Field(default_factory=list, max_length=20)
    material_input: MaterialInputSuggestion | None = None

    @model_serializer(mode='wrap')
    def omit_absent_suggestions(self, handler):
        data = handler(self)
        if self.task_intent is None:
            data.pop('task_intent', None)
        if not self.writing_sections:
            data.pop('writing_sections', None)
        if self.material_input is None:
            data.pop('material_input', None)
        return data


class AuthoringEntry(BaseModel):
    model_config = {'extra': 'forbid'}
    original_text: RawText = ''
    route: Literal['material', 'table', 'encounter', 'document', 'batch', 'workflow'] | None = None
    suggestion: EntrySuggestion | None = None

    @model_validator(mode='after')
    def validate_text(self):
        import json
        raw = json.dumps(self.model_dump(), ensure_ascii=False)
        def texts(value):
            if isinstance(value, str):
                yield value
            elif isinstance(value, dict):
                for item in value.values():
                    yield from texts(item)
            elif isinstance(value, list):
                for item in value:
                    yield from texts(item)
        if any('\x00' in value for value in texts(self.model_dump())):
            raise ValueError('form_text_invalid_character')
        try:
            if len(raw.encode('utf-8')) > 1048576:
                raise ValueError('form_text_too_large')
        except UnicodeEncodeError as exc:
            raise ValueError('form_text_invalid_utf8') from exc
        return self


class WorkflowFormInput(CommonFormInput):
    mode: Literal['workflow']
    cards: WorkflowCards
    batch_plan: BatchFlowPlan | None = None

    @model_serializer(mode='wrap')
    def omit_absent_plan(self, handler):
        data = handler(self)
        if self.authoring_entry is None:
            data.pop('authoring_entry', None)
        if self.batch_plan is None:
            data.pop('batch_plan', None)
        return data

    @model_validator(mode='after')
    def validate_card_text(self):
        import json
        raw = json.dumps(self.cards.model_dump(), ensure_ascii=False)
        if '\\u0000' in raw or len(raw.encode('utf-8')) > 1048576:
            raise ValueError('form_cards_text_invalid')
        return self


AuthoringForm = Union[AuthoringFormInput, WorkflowFormInput]


class WritableAuthoringFormInput(AuthoringFormInput):
    # Receipts, stable IDs and the denominator are never deserialised as public writes.
    authoring_questions: QuestionnaireMarker | None = None


WritableAuthoringForm = Union[WritableAuthoringFormInput, WorkflowFormInput]


def parse_form(value) -> AuthoringForm:
    # Missing mode in existing JSONB records retains the ability contract.
    return TypeAdapter(AuthoringForm).validate_python(value)


class CreateAuthoringFormRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    create_request_id: UUID
    form: WritableAuthoringForm = Field(default_factory=WritableAuthoringFormInput)
    authoring_flow: Literal['questions_v1'] | None = None


class AdoptRecordQuestionnaireRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)


class UpdateAuthoringFormRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    form: WritableAuthoringForm
    preview_run_id: FileId | None = None
    request_id: str | None = Field(default=None, min_length=1, max_length=128, pattern=r'^[A-Za-z0-9_.:-]+$')
    questionnaire_edits: list[QuestionnaireEdit] | None = Field(default=None, max_length=2000)


class ReopenAuthoringFormRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    create_request_id: UUID
    skill_id: FileId
    version_id: FileId


class CheckScopeOverride(BaseModel):
    model_config = {'extra': 'forbid'}
    scope_text: str = Field(min_length=1)
    scope_mode: Literal['each', 'group']
    requires: str | None = None
    tools: list[str] = Field(default_factory=list)


class PrepareAuthoringFormRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    retry_checks: bool = False
    scope_overrides: dict[str, CheckScopeOverride] | None = None
    no_concern_reference_check_ids: list[str] | None = Field(default=None, max_length=100)
    # An empty selection removes the optional requirement for that check.
    no_concern_requires_tools: dict[str, list[Literal['check_drug_interactions', 'read_drug_label']]] | None = None


class BridgeTargetReceiptRef(BaseModel):
    model_config = {'extra':'forbid'}
    scope_key: str = Field(pattern=r'^[0-9a-f]{64}$')
    hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    receipt_hash: str = Field(pattern=r'^[0-9a-f]{64}$')


class BridgeTarget(BaseModel):
    model_config = {'extra': 'forbid'}
    source_id: FileId | None = None
    mode: Literal['exact_names', 'all', 'author_scope'] | None = None
    exact_names: list[Annotated[str, Field(strict=True, min_length=1, max_length=1000)]] = Field(default_factory=list, max_length=1000)
    sample_version_ids: list[UUID] = Field(default_factory=list, max_length=20)
    scope_proposal_hash: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    scope_receipt_refs: dict[UUID,BridgeTargetReceiptRef] | None = None

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        value = handler(self)
        if value.get('scope_proposal_hash') is None:
            value.pop('scope_proposal_hash', None)
        if value.get('scope_receipt_refs') is None:
            value.pop('scope_receipt_refs', None)
        return value

    @model_validator(mode='after')
    def author_scope(self):
        if self.scope_receipt_refs is not None and (self.mode!='author_scope'
                or not set(self.scope_receipt_refs)<=set(self.sample_version_ids)):
            raise ValueError('bridge_target_scope_receipt_invalid')
        if self.mode == 'author_scope':
            if not self.source_id or not self.scope_proposal_hash or self.exact_names:
                raise ValueError('bridge_target_scope_invalid')
        elif self.scope_proposal_hash is not None:
            raise ValueError('bridge_target_scope_invalid')
        return self


class BridgeColumn(BaseModel):
    model_config = {'extra': 'forbid'}
    id: FileId
    title: str = Field(strict=True, min_length=1, max_length=500)
    purpose: RawText
    aspect_ids: list[FileId] = Field(min_length=1, max_length=100)
    document_types: list[Annotated[str, Field(strict=True, min_length=1, max_length=100)]] | None = Field(
        default=None, min_length=1, max_length=12)

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        return {key:value for key, value in handler(self).items() if value is not None}

    @model_validator(mode='after')
    def distinct_document_types(self):
        values = self.document_types
        if values is not None and (len(values) != len(set(values)) or any(not value.strip() for value in values)):
            raise ValueError('bridge_column_document_types_invalid')
        return self


class BridgeReferenceRole(BaseModel):
    model_config = {'extra': 'forbid'}
    aspect_id: FileId
    file_id: FileId
    role: Literal['standard', 'supplement']


class BridgeReferenceScope(BaseModel):
    model_config = {'extra': 'forbid'}
    proposal_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    selected_ids: list[Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]] = Field(max_length=10000)
    by_aspect: dict[str,list[str]] | None = None

    @model_serializer(mode='wrap')
    def serialize(self,handler):
        return {k:v for k,v in handler(self).items() if v is not None}

    @model_validator(mode='after')
    def unique(self):
        if len(self.selected_ids) != len(set(self.selected_ids)):
            raise ValueError('bridge_duplicate_choice')
        if self.by_aspect is not None and (any(len(v)!=len(set(v)) for v in self.by_aspect.values())
                or set(self.selected_ids)!={s for v in self.by_aspect.values() for s in v}):
            raise ValueError('bridge_reference_scope_union_invalid')
        return self


class BridgeMaterialSelection(BaseModel):
    model_config = {'extra':'forbid'}
    proposal_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    selected_ids: list[str] = Field(default_factory=list, max_length=200)

    @model_validator(mode='after')
    def unique(self):
        if len(set(self.selected_ids)) != len(self.selected_ids) or any(not x.strip() for x in self.selected_ids):
            raise ValueError('bridge_material_selection_invalid')
        return self


class BridgeConfirmation(BaseModel):
    """Only author choices. Sources, runtime config and receipts are host owned."""
    model_config = {'extra': 'forbid'}
    checkpoint_id: UUID
    capabilities_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    target: BridgeTarget = Field(default_factory=BridgeTarget)
    # None means not yet confirmed; [] is an explicit choice of no background/columns.
    background_source_ids: list[FileId] | None = Field(default=None, max_length=100)
    background_mode: Literal['all', 'author_relevant'] | None = None
    columns: list[BridgeColumn] | None = Field(default=None, max_length=100)
    label_categories: dict[FileId, Literal['no_concern', 'issue', 'manual_required']] = Field(default_factory=dict, max_length=30)
    reference_roles: list[BridgeReferenceRole] = Field(default_factory=list, max_length=1000)
    reference_scope: BridgeReferenceScope | None = None
    material_selection: BridgeMaterialSelection | None = None
    object_unit: Literal['source_row', 'calculation_segment'] | None = None
    calculation_plan: dict | None = None

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        value = handler(self)
        if value.get('background_mode') is None:
            value.pop('background_mode',None)
        if value.get('reference_scope') is None:
            value.pop('reference_scope',None)
        if value.get('material_selection') is None:
            value.pop('material_selection',None)
        if value.get('calculation_plan') is None:
            value.pop('calculation_plan', None)
        return value

    @model_validator(mode='after')
    def validate_choices(self):
        import json
        raw = json.dumps(self.model_dump(mode='json'), ensure_ascii=False)
        try:
            size = len(raw.encode('utf-8'))
        except UnicodeEncodeError as exc:
            raise ValueError('bridge_text_invalid') from exc
        if '\\u0000' in raw or size > 1048576:
            raise ValueError('bridge_text_invalid_or_too_large')
        target = self.target
        groups = [target.exact_names, target.sample_version_ids, self.background_source_ids or [],
                  [c.id for c in self.columns or []], [(r.aspect_id, r.file_id) for r in self.reference_roles]]
        if any(len(v) != len(set(v)) for v in groups) or any(len(c.aspect_ids) != len(set(c.aspect_ids)) for c in self.columns or []):
            raise ValueError('bridge_duplicate_choice')
        # In all mode names are retained UI choices only. The compiler never
        # emits their filter; switching back to exact revalidates the sample.
        return self


class SaveBridgeRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    expected_bridge_revision: int = Field(ge=0, strict=True)
    request_id: UUID
    confirmation: BridgeConfirmation
    # Explicit preference changes use the existing save action; absent means
    # an ordinary confirmation save and preserves the historical payload.
    source_id: FileId | None = None

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        value = handler(self)
        if 'source_id' not in self.model_fields_set:
            value.pop('source_id', None)
        return value


class StartBridgeGenerationRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    expected_bridge_revision: int = Field(ge=0, strict=True)


class SuggestBridgeReferencesRequest(BaseModel):
    model_config = {'extra':'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    expected_bridge_revision: int = Field(ge=0, strict=True)
    request_id: UUID


class SuggestBridgeMaterialsRequest(BaseModel):
    model_config = {'extra':'forbid'}
    expected_revision: int = Field(ge=0)
    expected_bridge_revision: int = Field(ge=0)
    request_id: UUID
    confirmation: BridgeConfirmation
    manual_item: ManualMaterialItem | None = None


class BridgeManualTargetClass(BaseModel):
    model_config = {'extra': 'forbid', 'strict': True}
    class_name: str = Field(min_length=1, max_length=300)
    author_quote: str = Field(min_length=1, max_length=20000)


class BridgeManualTargetScope(BaseModel):
    model_config = {'extra': 'forbid', 'strict': True}
    source_id: FileId
    author_quote: str = Field(min_length=1, max_length=20000)
    field_values: dict[str, list[str]] = Field(max_length=20)
    target_class: BridgeManualTargetClass | None = None


class SuggestBridgeTargetsRequest(SuggestBridgeReferencesRequest):
    manual_scope: BridgeManualTargetScope | None = None
    source_id: FileId | None = None

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        value = handler(self)
        for field in ('source_id', 'manual_scope'):
            if value.get(field) is None:
                value.pop(field, None)
        return value


class PreviewBridgeRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    confirmation: BridgeConfirmation
    # A view pointer, never part of the global author confirmation.
    sample_version_id: UUID | None = None


class GenerateAuthoringFormRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    prepared_hash: str
    checks_review_hash: str
    review_mode: Literal['organized', 'raw_only'] = 'organized'


class BeginAuthoringFormAnalysisRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    expected_revision: int = Field(ge=0, strict=True)
    request_id: str = Field(strict=True, min_length=1, max_length=128)
    targets: list[str] | None = Field(default=None, min_length=1, max_length=26)
    mode: Literal['ability', 'workflow'] = 'ability'


class AnalyzeAuthoringFormTargetRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    target_id: str = Field(strict=True, min_length=1, max_length=128,
        pattern=r'^(purpose|input|checks|steps|output|basis|notes|step:[A-Za-z][A-Za-z0-9_]{0,63})$')
    attempt_id: str = Field(strict=True, min_length=1, max_length=128)


class DraftFormFromTextRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    # Hard transport cap only; the service returns a readable code above the per-section size.
    text: str = Field(strict=True, max_length=1048576)


class DraftLightFromTextRequest(DraftFormFromTextRequest):
    suggest_standard_sources: bool = False


class FormDescribeSections(BaseModel):
    """Verbatim spans copied from the author's text; the host locates and joins them."""
    purpose: list[str] = Field(default_factory=list)
    input: list[str] = Field(default_factory=list)
    checks: list[str] = Field(default_factory=list)
    steps: list[str] = Field(default_factory=list)
    output: list[str] = Field(default_factory=list)
    basis: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class FormPreparationSuggestion(BaseModel):
    kind: Literal['daily_timeline', 'cross_record_grouping', 'fixed_calculation',
                  'scope', 'time', 'group', 'dose', 'comparison', 'missing']
    quote: str = Field(min_length=1, max_length=4000)


class FormDescribeOutput(BaseModel):
    """Model suggestion only; section text, coverage and the name limit are host-owned."""
    processing: Literal['material', 'table', 'encounter', 'document']
    multi_step: bool
    name: str
    sections: FormDescribeSections = Field(default_factory=FormDescribeSections)
    batch_plan: BatchFlowSuggestion | None = None
    task_intent: TaskIntentSuggestion | None = None
    writing_sections: list[WritingSectionSuggestion] = Field(default_factory=list, max_length=20)
    material_input: MaterialInputSuggestion | None = None


class WorkspaceMaterialOrganization(BaseModel):
    model_config = {'extra': 'forbid'}
    kind: Literal['one_file', 'document_parts', 'files_separate', 'files_together', 'ambiguous']
    quote: str = Field(min_length=1, max_length=4000)


class WorkspaceChainStep(BaseModel):
    model_config = {'extra': 'forbid'}
    text: str = Field(min_length=1, max_length=16000)
    source: Literal['private', 'published']
    input: Literal['main_file', 'previous_result']


class WorkspaceStepChain(BaseModel):
    """An editable proposal for the author to confirm."""
    model_config = {'extra': 'forbid'}
    steps: list[WorkspaceChainStep] = Field(default_factory=list)
    clarification_question: str | None = Field(default=None, max_length=300)
    unsupported_reason: str | None = Field(default=None, max_length=300)
    unassigned_quotes: list[Annotated[str, Field(min_length=1, max_length=4000)]] = Field(default_factory=list, max_length=8)


class RunQuestionSuggestion(BaseModel):
    """Something the author's text says the user supplies at each run; a suggestion until the author adopts it."""
    label: str = Field(min_length=1, max_length=30, pattern=r'^[^\r\n\x00]*$')
    source_quote: str = Field(min_length=1, max_length=4000)
    name_list: bool = False
    list_section: str = Field(default='', max_length=40, pattern=r'^[^\r\n\x00]*$')


def _without_extra_keys(row, errors):
    """Copy of ``row`` minus exactly the keys pydantic reported as extra_forbidden."""
    row = copy.deepcopy(row)
    for error in errors:
        node, loc = row, error['loc']
        for part in loc[:-1]:
            if isinstance(node, dict) and part in node:
                node = node[part]
            elif isinstance(node, list) and isinstance(part, int) and 0 <= part < len(node):
                node = node[part]
            elif not (isinstance(node, dict) and node.get('key') == part):  # a union tag such as answer.C3
                node = None
                break
        if isinstance(node, dict):
            node.pop(loc[-1], None)
    return row


class WorkspaceDescribeOutput(FormDescribeOutput):
    """The same understanding call can also suggest source-bound rule fields."""
    check_suggestions: list[CoreSuggestion] = Field(default_factory=list, max_length=10)
    preparations: list[FormPreparationSuggestion] = Field(default_factory=list, max_length=10)
    material_organization: WorkspaceMaterialOrganization | None = None
    step_chain: WorkspaceStepChain | None = None
    run_questions: list[RunQuestionSuggestion] = Field(default_factory=list, max_length=RUN_FIELD_LIMIT)

    @field_validator('run_questions', mode='before')
    @classmethod
    def keep_valid_run_questions(cls, value):
        # An optional suggestion must never fail (and retry) the whole understanding call.
        kept = []
        for item in value if isinstance(value, list) else []:
            try:
                kept.append(RunQuestionSuggestion.model_validate(item))
            except ValidationError:
                continue
        return kept[:RUN_FIELD_LIMIT]

    @field_validator('check_suggestions', mode='before')
    @classmethod
    def keep_valid_check_suggestions(cls, value):
        # Optional candidates: a row whose only fault is an invented field is kept without that field;
        # any other fault drops the row. Never repairs a value, never fails the whole call.
        kept = []
        for row in value if isinstance(value, list) else []:
            try:
                kept.append(CoreSuggestion.model_validate(row))
                continue
            except ValidationError as exc:
                errors = exc.errors()
            if not all(error['type'] == 'extra_forbidden' for error in errors):
                continue
            try:
                kept.append(CoreSuggestion.model_validate(_without_extra_keys(row, errors)))
            except ValidationError:
                continue
        return kept[:10]
