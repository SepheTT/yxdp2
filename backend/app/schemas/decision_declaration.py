"""Pointer to the sole rule file; no editable rule body in version configuration."""
from typing import Literal
from pydantic import BaseModel, Field


class DecisionRulesDeclaration(BaseModel):
    model_config = {'extra': 'forbid', 'strict': True}
    schema_version: str = Field(min_length=1)
    path: Literal['rules/decision.json']
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    executor_version: str = Field(min_length=1)
