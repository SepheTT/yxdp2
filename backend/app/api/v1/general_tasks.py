from __future__ import annotations

import logging

from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException

import secrets

from app.api.deps import get_db, get_user_id
from app.core.config import get_settings
from app.schemas.common import ok
from app.schemas.general_tasks import GeneralTaskRequest
from app.services.general_task_service import create_general_task, get_general_task

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/general-tasks", tags=["general-tasks"])


def _require_general_engine() -> None:
    """Feature flag gate — same pattern as market.py _require_feature_flag."""
    if not get_settings().feature_general_engine:
        raise HTTPException(status_code=404, detail="general engine feature is disabled")


def _check_admin_token(token: Optional[str]) -> bool:
    """Return True if admin token is valid, False otherwise (non-throwing)."""
    if not token:
        return False
    expected = get_settings().admin_token
    if not expected:
        return False
    return secrets.compare_digest(token, expected)


@router.post("", dependencies=[Depends(_require_general_engine)])
def create_task_endpoint(
    payload: GeneralTaskRequest,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    x_admin_token: Optional[str] = Header(None, alias="X-Admin-Token"),
):
    try:
        result = create_general_task(
            conn, payload.model_dump(),
            user_id=user_id,
            is_admin=_check_admin_token(x_admin_token),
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
    user_id: str = Depends(get_user_id),
    x_admin_token: Optional[str] = Header(None, alias="X-Admin-Token"),
):
    result = get_general_task(conn, run_id)
    if not result:
        raise HTTPException(status_code=404, detail="general task not found")
    # Owner check: only the run creator or admin can view results
    is_admin = _check_admin_token(x_admin_token)
    run_owner = result.get("user_id", "system")
    if not is_admin and run_owner != user_id:
        raise HTTPException(status_code=403, detail="access denied")
    return ok(result)
