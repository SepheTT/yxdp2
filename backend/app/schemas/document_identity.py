from typing import Any, Literal
from pydantic import BaseModel, Field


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
