from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, Field


class CreateRuleCollectionRequest(BaseModel):
    collection_name: str
    capability_type: Optional[str] = None
    scope: str = "case"
    description: Optional[str] = None


class ImportRuleCandidateFileRequest(BaseModel):
    file_id: str
    sheet_name: Optional[str] = None
    column_mapping: dict[str, str] = Field(default_factory=dict)
    defaults: dict[str, Any] = Field(default_factory=dict)


class PublishRuleCandidatesRequest(BaseModel):
    candidate_row_ids: list[str] = Field(default_factory=list)


class ReviewRuleCandidateRowsRequest(BaseModel):
    candidate_row_ids: list[str] = Field(default_factory=list)
    review_status: str
    review_note: Optional[str] = None


class SignRuleCollectionRequest(BaseModel):
    clinical_reviewer_confirmed: bool = False
