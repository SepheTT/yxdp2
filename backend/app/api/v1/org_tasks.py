"""协作任务中心 API。

    - 可选执行人：GET  /tasks/members
    - 统计：      GET  /tasks/stats
    - 列表/创建： GET/POST /tasks
    - 详情：      GET  /tasks/{task_id}
    - 状态流转：  POST /tasks/{task_id}/accept|submissions|cancel
    - 验收产物：  POST /tasks/{task_id}/submissions/{submission_id}/review

业务状态机在 services/org_task_service.py；本文件只做参数校验与权限入口。
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services import org_task_service as service

router = APIRouter(prefix="/tasks", tags=["tasks"])

MAX_ATTACHMENTS = 20


class Attachment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=255)
    url: str = Field(min_length=1, max_length=1000)
    size: int = Field(default=0, ge=0)


class TaskCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=255)
    content: str = Field(default="", max_length=20000)
    assignee_ids: list[str] = Field(min_length=1, max_length=service.MAX_ASSIGNEES)
    due_at: datetime | None = None

    @field_validator("title")
    @classmethod
    def _nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("任务标题不能为空")
        return value.strip()

    @field_validator("assignee_ids")
    @classmethod
    def _assignees(cls, value: list[str]) -> list[str]:
        cleaned = list(dict.fromkeys(item.strip() for item in value))
        if any(not item or len(item) > 40 for item in cleaned):
            raise ValueError("执行人 ID 无效")
        return cleaned


class SubmissionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(default="", max_length=20000)
    attachments: list[Attachment] = Field(default_factory=list, max_length=MAX_ATTACHMENTS)

    @model_validator(mode="after")
    def _payload(self):
        self.content = self.content.strip()
        if not self.content and not self.attachments:
            raise ValueError("请填写产物说明或上传产物文件")
        return self


class ReviewBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(pattern="^(approve|reject)$")
    comment: str = Field(default="", max_length=2000)

    @model_validator(mode="after")
    def _reason(self):
        self.comment = self.comment.strip()
        if self.action == "reject" and not self.comment:
            raise ValueError("驳回时必须填写原因")
        return self


@router.get("/members")
def list_members(keyword: str = Query("", max_length=100),
                 user: CurrentUser = Depends(require_role("member")), conn=Depends(get_db)):
    return ok(service.candidate_members(conn, user_id=user.user_id, keyword=keyword))


@router.get("/stats")
def task_stats(scope: str = Query("assigned", pattern="^(assigned|created)$"),
               user: CurrentUser = Depends(require_role("member")), conn=Depends(get_db)):
    return ok(service.task_stats(conn, user_id=user.user_id, scope=scope))


@router.get("")
def list_tasks(scope: str = Query("assigned", pattern="^(assigned|created)$"), status: str | None = None,
               keyword: str = Query("", max_length=100), page: int = Query(1, ge=1),
               page_size: int = Query(20, ge=1, le=100),
               user: CurrentUser = Depends(require_role("member")), conn=Depends(get_db)):
    items, total = service.list_tasks(conn, user_id=user.user_id, scope=scope, status=status,
                                      keyword=keyword, offset=(page - 1) * page_size, limit=page_size)
    return ok({"items": items, "total": total, "page": page, "page_size": page_size})


@router.post("")
def create_task(body: TaskCreateBody, user: CurrentUser = Depends(require_role("member")),
                conn=Depends(get_db)):
    if body.due_at is not None and body.due_at.tzinfo is None:
        raise HTTPException(422, "截止日期必须带时区")
    return ok(service.create_task(conn, user_id=user.user_id, title=body.title, content=body.content,
                                  assignee_ids=body.assignee_ids, due_at=body.due_at))


@router.get("/{task_id}")
def get_task(task_id: str, user: CurrentUser = Depends(require_role("member")), conn=Depends(get_db)):
    return ok(service.task_detail(conn, task_id=task_id, user_id=user.user_id))


@router.post("/{task_id}/accept")
def accept_task(task_id: str, user: CurrentUser = Depends(require_role("member")), conn=Depends(get_db)):
    return ok(service.accept_task(conn, task_id=task_id, user_id=user.user_id))


@router.post("/{task_id}/submissions")
def submit_artifact(task_id: str, body: SubmissionBody,
                    user: CurrentUser = Depends(require_role("member")), conn=Depends(get_db)):
    return ok(service.submit_artifact(
        conn, task_id=task_id, user_id=user.user_id, content=body.content,
        attachments=[item.model_dump() for item in body.attachments]))


@router.post("/{task_id}/submissions/{submission_id}/review")
def review_submission(task_id: str, submission_id: str, body: ReviewBody,
                      user: CurrentUser = Depends(require_role("member")), conn=Depends(get_db)):
    return ok(service.review_submission(conn, task_id=task_id, submission_id=submission_id,
                                        user_id=user.user_id, action=body.action, comment=body.comment))


@router.post("/{task_id}/cancel")
def cancel_task(task_id: str, user: CurrentUser = Depends(require_role("member")), conn=Depends(get_db)):
    return ok(service.cancel_task(conn, task_id=task_id, user_id=user.user_id))
