from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel


class BindKbRequest(BaseModel):
    document_ids: list[str]
    binding_scope: Literal["specific_skill", "global"] = "specific_skill"


class UploadKbMetadata(BaseModel):
    doc_type: Literal["guideline", "paper", "consensus", "other"] = "guideline"
    version_label: Optional[str] = None
    effective_date: Optional[date] = None
