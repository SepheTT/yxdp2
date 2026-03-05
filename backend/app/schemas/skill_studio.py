from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class StudioMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class StudioAICreateRequest(BaseModel):
    messages: list[StudioMessage]
    creation_token: str | None = None
