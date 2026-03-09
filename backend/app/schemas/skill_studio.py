from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field


class StudioToolInvocation(BaseModel):
    toolCallId: str
    toolName: str
    args: dict[str, Any] = Field(default_factory=dict)
    state: str
    result: Any | None = None


class StudioTextPart(BaseModel):
    type: Literal["text"]
    text: str = ""


class StudioToolInvocationPart(BaseModel):
    type: Literal["tool-invocation"]
    toolInvocation: StudioToolInvocation


StudioPart = Annotated[
    StudioTextPart | StudioToolInvocationPart,
    Field(discriminator="type"),
]


class StudioMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = ""
    parts: list[StudioPart] = Field(default_factory=list)


class StudioAICreateRequest(BaseModel):
    messages: list[StudioMessage]
    creation_token: str | None = None
    file_ids: list[str] = Field(default_factory=list)
