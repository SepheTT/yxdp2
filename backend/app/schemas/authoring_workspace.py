from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.authoring_form import WritableAuthoringFormInput


class WorkspaceRequest(BaseModel):
    model_config = {'extra': 'forbid'}


class WorkspaceCreate(WorkspaceRequest):
    create_request_id: UUID
    adapter_key: str = Field(min_length=1, max_length=64)
    form: WritableAuthoringFormInput


class WorkspaceSection(WorkspaceRequest):
    key: str | None = Field(default=None, pattern=r'^[A-Za-z][A-Za-z0-9_]{0,39}$')
    title: str = Field(min_length=1, max_length=40)
    source_quotes: list[str] = Field(min_length=1, max_length=20)


class WorkspaceMaterial(WorkspaceRequest):
    adapter_key: str = Field(min_length=1, max_length=64)
    material_id: UUID
    material_revision: UUID
    source_revision: UUID | None = None


class WorkspaceUpdate(WorkspaceRequest):
    expected_workspace_revision: int = Field(ge=0, strict=True)
    form: WritableAuthoringFormInput | None = None
    shape: dict[str, object] | None = None
    materials: dict[Literal['primary', 'secondary'], WorkspaceMaterial | None] | None = None


class WorkspaceRun(WorkspaceRequest):
    request_key: UUID
    expected_workspace_revision: int = Field(ge=0, strict=True)
    purpose: Literal['initial']
    base_version_id: UUID | None = None
    base_run_id: UUID | None = None
