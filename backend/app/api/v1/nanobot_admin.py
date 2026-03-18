"""Nanobot admin API — container status + restart."""
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from app.api.deps import require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok, fail

router = APIRouter(prefix="/nanobot", tags=["nanobot-admin"])

# 固定错误码映射（不透传 ValueError 文本）
_ERROR_MAP = {
    "CONTAINER_NOT_FOUND": ("Container not found", 404),
    "RESTART_FAILED": ("Failed to restart container", 502),
}


@router.get("/status")
def nanobot_status(current_user: CurrentUser = Depends(require_role("admin"))):
    from app.services.nanobot_admin_service import get_nanobot_status
    return ok(get_nanobot_status())


@router.post("/restart")
def nanobot_restart(current_user: CurrentUser = Depends(require_role("admin"))):
    from app.services.nanobot_admin_service import restart_nanobot
    try:
        return ok(restart_nanobot())
    except ValueError as e:
        error_code = str(e)
        message, status = _ERROR_MAP.get(error_code, ("Operation failed", 502))
        return JSONResponse(status_code=status, content=fail(message, error_code))
