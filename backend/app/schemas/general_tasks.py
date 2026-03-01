from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class GeneralTaskRequest(BaseModel):
    skill_id: Optional[str] = None  # None triggers auto-match in service layer
    input_text: str
    input_files: list[str] = Field(default_factory=list)
    options: dict = Field(default_factory=dict)


class GeneralTaskCreateResponse(BaseModel):
    run_id: str
    status: Literal["queued"] = "queued"
    engine_profile: Literal["general_flexible"] = "general_flexible"


class GeneralTaskDetailResponse(BaseModel):
    run_id: str
    skill_id: str
    status: Literal["queued", "running", "success", "failed"]
    engine_profile: Literal["general_flexible"] = "general_flexible"
    output: Optional[str] = None
    error: Optional[str] = None
    started_at: Optional[str] = None
    ended_at: Optional[str] = None
    duration_ms: Optional[int] = None
    created_at: str
