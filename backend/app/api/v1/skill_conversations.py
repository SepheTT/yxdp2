"""分诊式智能体会话入口：一次提问 = 一次后台运行，进度走既有运行流。

不改变 chat / pinned / run_skill 的行为；路由与存储都是新增面。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services import skill_conversation_service as service

router = APIRouter(prefix="/skill-conversations", tags=["skill-conversations"])


class SkillConversationTurnCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skill_id: str = Field(..., min_length=1)
    skill_version_id: str | None = None
    encounter_id: str | None = None
    version_id: str | None = None
    content: str = ""
    inputs: dict[str, Any] = Field(default_factory=dict)
    input_files: list[str] = Field(default_factory=list)
    supplementary_files: list[dict[str, Any]] = Field(default_factory=list)


class SkillConversationTurnList(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skill_id: str = Field(..., min_length=1)
    encounter_id: str = ""
    version_id: str = ""


@router.post("/turns")
def create_turn(body: SkillConversationTurnCreate, user: CurrentUser = Depends(require_role("member")),
                conn=Depends(get_db)):
    return ok(service.accept_turn(conn, user, body.model_dump()))


@router.get("/turns")
def list_turns(skill_id: str, encounter_id: str = "", version_id: str = "",
               user: CurrentUser = Depends(require_role("member")), conn=Depends(get_db)):
    return ok(service.list_turns(conn, user, {
        "skill_id": skill_id,
        "encounter_id": encounter_id,
        "version_id": version_id,
    }))
