"""FileX binding administration and the signed-in user's credential exchange."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from starlette.exceptions import HTTPException

from app.api.deps import get_current_user, get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services.filex_binding_service import (
    FilexBindingError,
    clear_filex_binding,
    get_filex_token,
    save_filex_binding,
)

logger = logging.getLogger(__name__)
_NO_STORE = {"Cache-Control": "no-store"}


class FilexBindingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: SecretStr = Field(min_length=1, max_length=4096)

    @field_validator("token")
    @classmethod
    def validate_token(cls, value: SecretStr) -> SecretStr:
        if any(not "!" <= char <= "~" for char in value.get_secret_value()):
            raise ValueError("FileX 令牌格式无效")
        return value


class _FilexRoute(APIRoute):
    def get_route_handler(self):
        route_handler = super().get_route_handler()

        async def handle(request: Request):
            try:
                response = await route_handler(request)
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), **_NO_STORE}
                raise
            except RequestValidationError:
                # FastAPI's default validation error includes rejected input.
                response = JSONResponse(status_code=422, content={"detail": "请检查 FileX 令牌格式"})
            except FilexBindingError as exc:
                response = JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})
            except Exception as exc:
                # Exception text and tracebacks from HTTP or database libraries
                # must not expose credential input or encryption material.
                logger.error("FileX credential request failed (%s)", type(exc).__name__)
                response = JSONResponse(status_code=500, content={"detail": "暂时无法处理办公文档凭据"})
            response.headers.update(_NO_STORE)
            return response

        return handle


router = APIRouter(route_class=_FilexRoute)


def _require_saas_session(user: CurrentUser) -> CurrentUser:
    if user.auth_method != "jwt":
        raise HTTPException(401, "请登录后使用办公文档管理")
    return user


@router.get("/auth/filex-credential", tags=["auth"])
def filex_credential(
    current_user: CurrentUser = Depends(get_current_user),
    conn=Depends(get_db),
):
    user = _require_saas_session(current_user)
    return ok({"token": get_filex_token(conn, user.user_id)})


@router.put("/users/{user_id}/filex-binding", tags=["users"])
def put_filex_binding(
    user_id: str,
    payload: FilexBindingRequest,
    request: Request,
    current_user: CurrentUser = Depends(require_role("admin")),
    conn=Depends(get_db),
):
    _require_saas_session(current_user)
    save_filex_binding(conn, user_id, payload.token.get_secret_value(), origin=request.headers.get("origin"))
    return ok({"has_filex_binding": True})


@router.delete("/users/{user_id}/filex-binding", tags=["users"])
def delete_filex_binding(
    user_id: str,
    current_user: CurrentUser = Depends(require_role("admin")),
    conn=Depends(get_db),
):
    _require_saas_session(current_user)
    clear_filex_binding(conn, user_id)
    return ok({"has_filex_binding": False})
