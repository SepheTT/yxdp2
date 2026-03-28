from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_db, require_role
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.schemas.general_tasks import GeneralTaskRequest
from app.services.general_task_service import create_general_task, get_general_task
from app.services.general_run_event_service import list_general_run_events

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/general-tasks", tags=["general-tasks"])


def _require_general_engine() -> None:
    """Feature flag gate — same pattern as market.py _require_feature_flag."""
    if not get_settings().feature_general_engine:
        raise HTTPException(status_code=404, detail="general engine feature is disabled")


@router.post("", dependencies=[Depends(_require_general_engine)])
def create_task_endpoint(
    payload: GeneralTaskRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = create_general_task(
            conn, payload.model_dump(),
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except ValueError as exc:
        msg = str(exc)
        code = msg.upper()
        if "not found" in msg.lower():
            raise HTTPException(status_code=404, detail=msg) from exc
        if code == "DEEP_AGENT_DISABLED":
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "deep_agent_disabled",
                    "message": "该技能需要代码执行能力，当前处于安全模式，无法运行。请关闭安全模式后重试。",
                },
            ) from exc
        if code == "NO_BOUND_FILES":
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "no_bound_files",
                    "message": "该技能未绑定任何文件，无法执行",
                },
            ) from exc
        if code == "RUNTIME_NOT_READY":
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "runtime_not_ready",
                    "message": "该技能运行时未就绪，请联系管理员检查 preflight 状态",
                },
            ) from exc
        raise HTTPException(status_code=422, detail=msg) from exc
    return ok(result)


@router.get("/{run_id}", dependencies=[Depends(_require_general_engine)])
def get_task_endpoint(
    run_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    # Phase 2: unified object access check
    from app.services.object_access_policy import check_object_read_access
    acl_error = check_object_read_access(
        conn, table_name="general_runs", id_column="run_id", id_value=run_id,
        user_id=current_user.user_id, role=current_user.role, owner_column="user_id",
    )
    if acl_error == "not_found":
        raise HTTPException(status_code=404, detail="general task not found")
    if acl_error:
        raise HTTPException(status_code=403, detail="access denied")

    result = get_general_task(conn, run_id)
    if not result:
        raise HTTPException(status_code=404, detail="general task not found")
    return ok(result)


@router.get("/{run_id}/events", dependencies=[Depends(_require_general_engine)])
def get_task_events_endpoint(
    run_id: str,
    after_seq: int = 0,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    from app.services.object_access_policy import check_object_read_access
    acl_error = check_object_read_access(
        conn, table_name="general_runs", id_column="run_id", id_value=run_id,
        user_id=current_user.user_id, role=current_user.role, owner_column="user_id",
    )
    if acl_error == "not_found":
        raise HTTPException(status_code=404, detail="general task not found")
    if acl_error:
        raise HTTPException(status_code=403, detail="access denied")
    return ok({"items": list_general_run_events(conn, run_id, after_seq=after_seq)})
