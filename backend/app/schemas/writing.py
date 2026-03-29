"""Schemas for AI Writing endpoints."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class WritingDraftResponse(BaseModel):
    user_id: str
    title: str
    content: str
    character_count: int
    generation: int
    created_at: str
    updated_at: str


class UpdateWritingDraftRequest(BaseModel):
    title: Optional[str] = Field(None, max_length=120)
    content: Optional[str] = Field(None, max_length=200000)
    expected_generation: Optional[int] = Field(None, ge=0)


class WritingComposeRequest(BaseModel):
    prompt: str = Field(..., max_length=2000)
    current_content: Optional[str] = Field(None, max_length=200000)
    title: Optional[str] = Field(None, max_length=120)
    mode: Literal["generate", "continue"] = "generate"


class ClearWritingDraftResponse(BaseModel):
    ok: bool = True
