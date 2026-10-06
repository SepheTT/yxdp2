from typing import Any, Literal
from pydantic import BaseModel, Field, ConfigDict, model_validator


class IdentityMutation(BaseModel):
    action: Literal['extract', 'edit', 'precheck', 'confirm', 'preference']
    operation_id: str = Field(min_length=1, max_length=160)
    reason: str = Field(default='', max_length=4000)
    patch: dict[str, Any] | None = None
    reviewer_kind: Literal['human', 'claude_delegate'] = 'human'
    uncertainties: list[str] = Field(default_factory=list, max_length=100)
    preferences_revision: int | None = Field(default=None, ge=0)
    hospital_id: str | None = Field(default=None, max_length=160)
    enabled: bool = True


class SourceVersionMutation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal['stage', 'publish', 'undo', 'family', 'exclude']
    operation_id: str = Field(min_length=1, max_length=160)
    reason: str = Field(min_length=1, max_length=4000)
    target_file_id: str | None = None
    target_revision: int | None = Field(default=None, ge=0)
    enabled: bool = True


class IdentityPrecheckItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_id: str | None = Field(default=None, min_length=1)
    doc_id: str | None = Field(default=None, min_length=1)
    expected_revision: int = Field(ge=0)
    operation_id: str = Field(min_length=1, max_length=160)
    reason: str = Field(min_length=1, max_length=4000)
    patch: dict[str, Any] | None = None
    uncertainties: list[str] = Field(default_factory=list, max_length=100)


    @model_validator(mode='after')
    def exactly_one_resource(self):
        if bool(self.file_id) == bool(self.doc_id):
            raise ValueError('exactly one file_id or unbacked doc_id required')
        return self


class IdentityPrecheckBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reviewer_kind: Literal['claude_delegate'] = 'claude_delegate'
    items: list[IdentityPrecheckItem] = Field(min_length=1, max_length=49)
