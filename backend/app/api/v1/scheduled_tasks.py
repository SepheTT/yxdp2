"""Scheduled Tasks API: CRUD, manual trigger, pause/resume, cron preview."""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import get_is_admin, require_role
from app.core.database import get_conn
from app.schemas.auth import CurrentUser

router = APIRouter(prefix="/scheduled-tasks", tags=["scheduled-tasks"])


# ─── Request schemas ────────────────────────────────────────────────


class CreateTaskRequest(BaseModel):
    task_name: str = Field(..., min_length=1, max_length=100)
    skill_id: str
    #: Exact published version the "创建定时任务" handoff pre-selected. The service
    #: validates it through the same runtime policy the scheduler worker uses,
    #: so an unreachable or unpublished version is refused at creation time.
    skill_version_id: Optional[str] = None
    input_text: str = ""
    trigger_type: str = Field("cron", pattern=r"^(cron|interval|run_at)$")
    cron_expression: Optional[str] = None
    interval_seconds: Optional[int] = None
    run_at: Optional[str] = None
    network_enabled: bool = False
    timeout_seconds: int = Field(600, ge=1, le=3600)
    overlap_policy: str = Field("skip", pattern=r"^(skip|allow)$")
    max_retries: int = Field(0, ge=0, le=5)
    retry_delay_seconds: int = Field(60, ge=10, le=600)
    notify_on: str = Field("failure", pattern=r"^(always|failure|never)$")


class UpdateTaskRequest(BaseModel):
    task_name: Optional[str] = Field(None, min_length=1, max_length=100)
    skill_id: Optional[str] = None
    input_text: Optional[str] = None
    trigger_type: Optional[str] = Field(None, pattern=r"^(cron|interval|run_at)$")
    cron_expression: Optional[str] = None
    interval_seconds: Optional[int] = None
    run_at: Optional[str] = None
    network_enabled: Optional[bool] = None
    timeout_seconds: Optional[int] = Field(None, ge=1, le=3600)
    max_retries: Optional[int] = Field(None, ge=0, le=5)
    retry_delay_seconds: Optional[int] = Field(None, ge=10, le=600)
    notify_on: Optional[str] = Field(None, pattern=r"^(always|failure|never)$")


class PreviewCronRequest(BaseModel):
    cron_expression: str


# ─── Endpoints ──────────────────────────────────────────────────────


@router.post("")
def api_create_task(
    req: CreateTaskRequest,
    current_user: CurrentUser = Depends(require_role("member")),
    is_admin: bool = Depends(get_is_admin),
):
    if req.network_enabled and not is_admin:
        raise HTTPException(403, "联网执行仅限管理员")

    from app.services.scheduled_task_service import create_scheduled_task
    with get_conn() as conn:
        try:
            task = create_scheduled_task(
                conn,
                current_user.user_id,
                task_name=req.task_name,
                skill_id=req.skill_id,
                skill_version_id=req.skill_version_id,
                trigger_type=req.trigger_type,
                cron_expression=req.cron_expression,
                interval_seconds=req.interval_seconds,
                run_at=req.run_at,
                input_text=req.input_text,
                network_enabled=req.network_enabled,
                timeout_seconds=req.timeout_seconds,
                overlap_policy=req.overlap_policy,
                max_retries=req.max_retries,
                retry_delay_seconds=req.retry_delay_seconds,
                notify_on=req.notify_on,
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc))
    return task


@router.get("")
def api_list_tasks(
    status: Optional[str] = None,
    skill_id: Optional[str] = None,
    keyword: Optional[str] = None,
    limit: int = 20,
    offset: int = 0,
    current_user: CurrentUser = Depends(require_role("member")),
):
    from app.services.scheduled_task_service import list_scheduled_tasks
    with get_conn() as conn:
        return list_scheduled_tasks(
            conn, current_user.user_id,
            status=status, skill_id=skill_id, keyword=keyword,
            limit=min(limit, 100), offset=offset,
        )


@router.get("/selectable-skills")
def api_selectable_skills(
    skill_id: Optional[str] = None,
    skill_version_id: Optional[str] = None,
    current_user: CurrentUser = Depends(require_role("member")),
):
    if (skill_id is None) != (skill_version_id is None) or skill_id == "" or skill_version_id == "":
        raise HTTPException(422, "请同时指定能力及其版本。")
    from app.services.scheduled_task_service import list_selectable_skills
    with get_conn() as conn:
        return list_selectable_skills(conn, current_user.user_id, skill_id=skill_id, skill_version_id=skill_version_id)


@router.post("/preview-cron")
def api_preview_cron(req: PreviewCronRequest):
    from app.services.scheduled_task_service import preview_cron
    try:
        return preview_cron(req.cron_expression)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.get("/{task_id}")
def api_get_task(
    task_id: str,
    archived: bool = False,
    current_user: CurrentUser = Depends(require_role("member")),
):
    from app.services.scheduled_task_service import get_scheduled_task_detail
    with get_conn() as conn:
        try:
            return get_scheduled_task_detail(conn, task_id, current_user.user_id,
                                             role=current_user.role, archived=archived)
        except ValueError as exc:
            raise HTTPException(404, str(exc))
        except PermissionError as exc:
            raise HTTPException(403, str(exc))


@router.patch("/{task_id}")
def api_update_task(
    task_id: str,
    req: UpdateTaskRequest,
    current_user: CurrentUser = Depends(require_role("member")),
    is_admin: bool = Depends(get_is_admin),
):
    if req.network_enabled and not is_admin:
        raise HTTPException(403, "联网执行仅限管理员")

    from app.services.scheduled_task_service import update_scheduled_task
    with get_conn() as conn:
        try:
            updates = req.dict(exclude_unset=True)
            return update_scheduled_task(conn, task_id, current_user.user_id, **updates)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        except PermissionError as exc:
            raise HTTPException(403, str(exc))


@router.delete("/{task_id}", status_code=204)
def api_delete_task(
    task_id: str,
    current_user: CurrentUser = Depends(require_role("member")),
):
    from app.services.scheduled_task_service import delete_scheduled_task
    with get_conn() as conn:
        try:
            delete_scheduled_task(conn, task_id, current_user.user_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc))
        except PermissionError as exc:
            raise HTTPException(403, str(exc))


@router.post("/{task_id}/run")
def api_trigger_task(
    task_id: str,
    current_user: CurrentUser = Depends(require_role("member")),
):
    from app.services.scheduled_task_service import trigger_task
    with get_conn() as conn:
        try:
            return trigger_task(conn, task_id, current_user.user_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc))
        except PermissionError as exc:
            raise HTTPException(403, str(exc))


@router.post("/{task_id}/pause")
def api_pause_task(
    task_id: str,
    current_user: CurrentUser = Depends(require_role("member")),
):
    from app.services.scheduled_task_service import pause_task
    with get_conn() as conn:
        try:
            return pause_task(conn, task_id, current_user.user_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc))
        except PermissionError as exc:
            raise HTTPException(403, str(exc))


@router.post("/{task_id}/resume")
def api_resume_task(
    task_id: str,
    current_user: CurrentUser = Depends(require_role("member")),
):
    from app.services.scheduled_task_service import resume_task
    with get_conn() as conn:
        try:
            return resume_task(conn, task_id, current_user.user_id)
        except ValueError as exc:
            raise HTTPException(404, str(exc))
        except PermissionError as exc:
            raise HTTPException(403, str(exc))
