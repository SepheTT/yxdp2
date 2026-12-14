from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.authoring_form import RUN_FIELD_LIMIT, RunField, WritableAuthoringFormInput


class WorkspaceRequest(BaseModel):
    model_config = {'extra': 'forbid'}


class WorkspaceCreate(WorkspaceRequest):
    create_request_id: UUID
    adapter_key: str | None = Field(default=None, min_length=1, max_length=64)
    form: WritableAuthoringFormInput


class WorkspaceSection(WorkspaceRequest):
    key: str | None = Field(default=None, pattern=r'^[A-Za-z][A-Za-z0-9_]{0,39}$')
    title: str = Field(min_length=1, max_length=40)
    source_quotes: list[str] = Field(min_length=1, max_length=20)
    priority_sources: list[str] = Field(default_factory=list, max_length=30)
    # Checked with the form (normalize_writing_section_date_slices); empty when the author lists none.
    date_slices: list[dict] = Field(default_factory=list, max_length=3)


class WorkspaceMaterial(WorkspaceRequest):
    adapter_key: str = Field(min_length=1, max_length=64)
    material_id: UUID
    material_revision: str = Field(min_length=1, max_length=128)
    source_revision: UUID | None = None
    source_kind: str | None = Field(default=None, max_length=64)


class WorkspaceMark(WorkspaceRequest):
    mark_id: UUID
    run_id: UUID
    unit_id: str | None = Field(default=None, max_length=160)
    unit_digest: str = Field(pattern=r'^[a-f0-9]{64}$')
    text: str = Field(min_length=1, max_length=2000)


class WorkspaceChoice(WorkspaceRequest):
    mark_id: UUID
    choice: Literal['skip', 'self'] | None = None
    before: str | None = Field(default=None, min_length=1, max_length=4000)
    step: int | None = Field(default=None, ge=1, le=4, strict=True)
    self_text: str | None = Field(default=None, max_length=8000)
    operation: Literal['replace', 'append', 'insert'] | None = None
    placement: Literal['inline', 'line'] | None = None
    base_version_id: UUID | None = None
    target: str | None = Field(default=None, min_length=1, max_length=160)
    anchor_id: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')


class WorkspaceReferenceDelta(WorkspaceRequest):
    add_file_ids: list[UUID] = Field(default_factory=list, max_length=100)
    remove_file_ids: list[UUID] = Field(default_factory=list, max_length=100)


class WorkspaceMaterialNote(WorkspaceRequest):
    action: Literal['change', 'missing', 'scope']
    text: str = Field(min_length=1, max_length=2000)


class WorkspaceReviewChoice(WorkspaceRequest):
    mark_id: UUID
    route: Literal['requirements', 'execution', 'materials', 'saved']
    item_key: str | None = Field(default=None, max_length=250)
    material_note: WorkspaceMaterialNote | None = None


class WorkspaceRecheckChoice(WorkspaceRequest):
    key: str = Field(min_length=1, max_length=320)
    evidence_digest: str = Field(pattern=r'^[a-f0-9]{64}$')
    choice: Literal['fixed', 'unfixed', 'undecided', 'seen']


class WorkspaceBase(WorkspaceRequest):
    version_id: UUID
    run_id: UUID


class WorkspaceAction(WorkspaceRequest):
    action: str = Field(min_length=1, max_length=64)
    request_id: UUID
    expected_workspace_revision: int = Field(ge=0, strict=True)
    base: WorkspaceBase | None = None
    payload: dict[str, object] = Field(default_factory=dict)


class WorkspaceUpdate(WorkspaceRequest):
    expected_workspace_revision: int = Field(ge=0, strict=True)
    form: WritableAuthoringFormInput | None = None
    pending_input_file_ids: list[UUID] | None = Field(default=None, max_length=100)
    shape: dict[str, object] | None = None
    materials: dict[Literal['primary', 'secondary'], WorkspaceMaterial | None] | None = None
    marks: list[WorkspaceMark] | None = Field(default=None, max_length=30)
    choices: list[WorkspaceChoice] | None = Field(default=None, max_length=30)
    review_choice: WorkspaceReviewChoice | None = None
    recheck_choice: WorkspaceRecheckChoice | None = None
    feedback_run_id: UUID | None = None
    reference_delta: WorkspaceReferenceDelta | None = None
    review_run_id: UUID | None = None
    report_blueprint: dict[str, object] | None = None
    cancel_reserved_key: UUID | None = None
    # The author's run-time questions and the trial answers (services/run_fields.py).
    run_fields: list[RunField] | None = Field(default=None, max_length=RUN_FIELD_LIMIT)
    run_values: dict[str, str] | None = Field(default=None, max_length=RUN_FIELD_LIMIT)
    # Suggested questions the author adopted or declined; they are no longer offered.
    settled_run_questions: list[Annotated[str, Field(min_length=1, max_length=30)]] | None = Field(
        default=None, max_length=RUN_FIELD_LIMIT)


class WorkspaceRun(WorkspaceRequest):
    request_key: UUID
    expected_workspace_revision: int = Field(ge=0, strict=True)
    purpose: Literal['initial', 'revision', 'material', 'secondary', 'repeat']
    base_version_id: UUID | None = None
    base_run_id: UUID | None = None
    expected_impact_digest: str | None = Field(default=None, min_length=64, max_length=64)
