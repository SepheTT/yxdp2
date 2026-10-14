from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

class StrictRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)

class HospitalRequest(StrictRequest):
    hospital_name: str = Field(min_length=1, max_length=120)
    approval_basis: str = Field(min_length=1, max_length=500)

class HospitalEditRequest(HospitalRequest):
    revision: int = Field(ge=1)

class DraftRequest(StrictRequest):
    revision: int = Field(ge=1)
    draft: dict

class CandidateRevision(StrictRequest):
    candidate_id: str
    revision: int = Field(ge=1)

class BatchRequest(StrictRequest):
    items: list[CandidateRevision] = Field(min_length=1, max_length=100)
    action: Literal['confirm', 'reject', 'ambiguous']
    reason: str = Field(min_length=1, max_length=500)
    scope_id: str | None = None
    scope_revision: int | None = Field(default=None, ge=1)
    concept_id: str | None = None
    override_public: bool = False

class PublishRequest(StrictRequest):
    revision: int = Field(ge=1)
    draft_hash: str = Field(min_length=64, max_length=64)

class ImportConfirmRequest(StrictRequest):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=False)
    revision: int = Field(ge=1)
    rows: list[list[str]] = Field(min_length=1, max_length=2000)
    adopt_rows: list[int] = Field(default_factory=list, max_length=2000)
