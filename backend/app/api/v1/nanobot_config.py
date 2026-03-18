"""Nanobot config management API."""
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.api.deps import require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok, fail

router = APIRouter(prefix="/nanobot/config", tags=["nanobot-config"])

_ERROR_MAP = {
    "CONFIG_DIR_NOT_SET": ("Nanobot config dir not configured", 501),
    "CONFIG_DIR_NOT_FOUND": ("Nanobot config dir not found", 404),
    "INVALID_ENV_KEY": ("Invalid env key format", 400),
    "INVALID_ENV_VALUE": ("Invalid env value (contains newline)", 400),
}


class UpdateEnvRequest(BaseModel):
    key: str
    value: str


class UpdateAgentMdRequest(BaseModel):
    content: str


def _handle_error(e: ValueError):
    code = str(e)
    msg, status = _ERROR_MAP.get(code, ("Operation failed", 500))
    return JSONResponse(status_code=status, content=fail(msg, code))


@router.get("")
def get_config(current_user: CurrentUser = Depends(require_role("admin"))):
    from app.services.nanobot_config_service import get_config_snapshot
    try:
        return ok(get_config_snapshot())
    except ValueError as e:
        return _handle_error(e)


@router.put("/env")
def update_env(req: UpdateEnvRequest, current_user: CurrentUser = Depends(require_role("admin"))):
    from app.services.nanobot_config_service import update_env_var
    try:
        update_env_var(req.key, req.value)
        return ok({"updated": True, "key": req.key})
    except ValueError as e:
        return _handle_error(e)


@router.put("/agent")
def update_agent(req: UpdateAgentMdRequest, current_user: CurrentUser = Depends(require_role("admin"))):
    from app.services.nanobot_config_service import update_agent_md
    try:
        update_agent_md(req.content)
        return ok({"updated": True})
    except ValueError as e:
        return _handle_error(e)


@router.post("/reload")
def reload_config(current_user: CurrentUser = Depends(require_role("admin"))):
    """Restart nanobot container to apply config changes."""
    from app.services.nanobot_admin_service import restart_nanobot
    try:
        return ok(restart_nanobot())
    except ValueError as e:
        code = str(e)
        msg = "Container not found" if code == "CONTAINER_NOT_FOUND" else "Failed to restart"
        status = 404 if code == "CONTAINER_NOT_FOUND" else 502
        return JSONResponse(status_code=status, content=fail(msg, code))
