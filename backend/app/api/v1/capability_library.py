from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.deps import get_current_user, get_db
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from pydantic import BaseModel, Field

from app.services.capability_library_service import (
    get_capability_editor, get_skill_tag, list_capability_library, set_skill_tag,
)

router = APIRouter(prefix="/capability-library", tags=["capability-library"])


@router.get('/{skill_id}/editor')
def get_capability_editor_endpoint(skill_id: str, version_id: str | None = Query(None, min_length=1),
                                  conn=Depends(get_db), current_user: CurrentUser = Depends(get_current_user)):
    try:
        return ok(get_capability_editor(conn, skill_id=skill_id, version_id=version_id, subject=_subject(current_user)))
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


def _subject(current_user: CurrentUser) -> dict:
    return {
        "user_id": current_user.user_id,
        "role": current_user.role,
        "department": current_user.department,
        "is_department_head": current_user.is_department_head,
        "is_clinical_reviewer": current_user.is_clinical_reviewer,
    }


@router.get("")
def get_capability_library(
    presentation: Literal["all", "agent", "skill"] = Query(default="all"),
    kind: Literal["all", "skill", "workflow"] = Query(default="all"),
    relation: Literal["all", "created", "installed", "system", "shared"] = Query(default="all"),
    lifecycle: Literal["active", "draft", "published", "archived"] = Query(default="active"),
    sort: Literal["updated_at", "seq"] = Query(default="updated_at"),
    q: str | None = Query(default=None, max_length=120),
    category: str | None = Query(default=None, max_length=64),
    processing_target: Literal["病历", "表格", "文档", "文字"] | None = Query(default=None),
    agent_group_id: str | None = Query(default=None, max_length=40),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=24, ge=1, le=48),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    return ok(list_capability_library(
        conn,
        subject=_subject(current_user),
        presentation=presentation,
        kind=kind,
        relation=relation,
        lifecycle=lifecycle,
        sort=sort,
        query=q,
        category=category,
        processing_target=processing_target,
        agent_group_id=agent_group_id,
        page=page,
        page_size=page_size,
    ))


class SkillTagUpdate(BaseModel):
    tag: str = Field(default="", max_length=40)


def _tag_error(exc: Exception) -> HTTPException:
    if isinstance(exc, LookupError):
        return HTTPException(404, "技能不存在")
    if isinstance(exc, PermissionError):
        return HTTPException(403, "只有技能创建人或管理员可以修改标签")
    return HTTPException(422, "标签最多 40 个字")


@router.get("/{skill_id}/tag")
def get_skill_tag_endpoint(skill_id: str, conn=Depends(get_db),
                           current_user: CurrentUser = Depends(get_current_user)):
    try:
        return ok(get_skill_tag(conn, skill_id=skill_id, subject=_subject(current_user)))
    except (LookupError, PermissionError) as exc:
        raise _tag_error(exc) from exc


@router.patch("/{skill_id}/tag")
def set_skill_tag_endpoint(skill_id: str, body: SkillTagUpdate, conn=Depends(get_db),
                           current_user: CurrentUser = Depends(get_current_user)):
    """Hospital capability-card label; an empty string clears it. Not versioned."""
    try:
        return ok(set_skill_tag(conn, skill_id=skill_id, tag=body.tag, subject=_subject(current_user)))
    except (LookupError, PermissionError, ValueError) as exc:
        raise _tag_error(exc) from exc

