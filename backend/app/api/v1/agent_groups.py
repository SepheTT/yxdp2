"""智能体组管理 API（病历管理 →「智能体组」）。"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_db
from app.api.v1.patient_records import _writer
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services import agent_group_service as service

router = APIRouter(prefix="/agent-groups", tags=["agent-groups"])


class GroupUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(..., min_length=1, max_length=255)
    description: str = Field("", max_length=10000)
    status: Literal[1, 2] = 1
    agent_ids: list[str] = Field(default_factory=list, max_length=100)


class GroupMove(BaseModel):
    model_config = ConfigDict(extra="forbid")
    direction: Literal["up", "down"]


@router.get("")
def list_groups(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
                name: str | None = None, status: int | None = None,
                user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.list_groups(conn, user, name=name, status=status, page=page, page_size=page_size))


@router.post("")
def create_group(body: GroupUpsert, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.save_group(conn, user, body.model_dump()))


@router.get("/{group_id}")
def get_group(group_id: str, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.get_group(conn, user, group_id))


@router.put("/{group_id}")
def update_group(group_id: str, body: GroupUpsert, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    return ok(service.save_group(conn, user, body.model_dump(), group_id))


@router.post("/{group_id}/move")
def move_group(group_id: str, body: GroupMove, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    service.move_group(conn, user, group_id, body.direction)
    return ok({"message": "排序已更新"})


@router.delete("/{group_id}")
def delete_group(group_id: str, user: CurrentUser = Depends(_writer), conn=Depends(get_db)):
    service.delete_group(conn, user, group_id)
    return ok({"deleted": True})
