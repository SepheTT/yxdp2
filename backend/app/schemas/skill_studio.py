from __future__ import annotations

from typing import Annotated, Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field


class StudioToolInvocation(BaseModel):
    toolCallId: str
    toolName: str
    args: Dict[str, Any] = Field(default_factory=dict)
    state: str
    result: Optional[Any] = None


class StudioTextPart(BaseModel):
    type: Literal["text"]
    text: str = ""


class StudioToolInvocationPart(BaseModel):
    type: Literal["tool-invocation"]
    toolInvocation: StudioToolInvocation


StudioPart = Annotated[
    Union[StudioTextPart, StudioToolInvocationPart],
    Field(discriminator="type"),
]


class StudioMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = ""
    parts: List[StudioPart] = Field(default_factory=list)


class StudioAICreateRequest(BaseModel):
    messages: List[StudioMessage]
    creation_token: Optional[str] = None
    file_ids: List[str] = Field(default_factory=list)
