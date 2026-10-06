from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel


class BindKbRequest(BaseModel):
    document_ids: list[str]
    binding_scope: Literal["specific_skill", "global"] = "specific_skill"


class UploadKbMetadata(BaseModel):
    # Historical metadata schema retained for compatibility; /kb/documents
    # currently accepts these fields as multipart Form values.
    doc_type: Literal["guideline", "paper", "consensus", "policy", "other", "drug_label"] = "guideline"
    version_label: Optional[str] = None
    effective_date: Optional[date] = None


# ─── PR-K: KB Flex Binding Schemas ───────────────────────────────────


class BindExistingDocRequest(BaseModel):
    doc_id: str
    binding_scope: Literal["specific_skill", "global"] = "specific_skill"
    enabled: bool = True
    priority: int = 0
    binding_role: Optional[Literal["reference", "sample"]] = None  # None = reference


class UpdateBindingRequest(BaseModel):
    enabled: Optional[bool] = None
    priority: Optional[int] = None


class KbBindingMutationResult(BaseModel):
    binding_id: str
    skill_id: str
    doc_id: str
    binding_scope: str
    enabled: bool
    priority: int
    binding_role: Optional[str] = None
    created_at: str
