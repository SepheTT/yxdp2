"""Internal Agent Runtime model and authorization gateway."""

from __future__ import annotations

import hmac
import json
from typing import Any, AsyncGenerator

from fastapi import APIRouter, Body, Header, HTTPException
from fastapi.responses import StreamingResponse

from app.core.config import get_settings
from app.core.database import get_conn
from app.services.agent_capability_grant_service import AgentGrantError, rotate_resume_grant
from app.services.agent_model_gateway_service import (
    AgentModelGatewayError,
    preflight_model_request,
    rebind_route,
    stream_model,
)
from app.services.agent_runtime_contracts import AgentRuntimeContractError
from app.services.agent_runtime_readiness_service import (
    agent_runtime_readiness,
    agent_runtime_recovery_readiness,
)

router = APIRouter(prefix="/internal/agent-runtime/v1", include_in_schema=False)


def _service_auth(authorization: str | None) -> None:
    expected = get_settings().agent_runtime_python_service_token
    supplied = ""
    if authorization and authorization.startswith("Bearer "):
        supplied = authorization[7:]
    if len(expected) < 32 or not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail={"code": "agent_runtime_service_auth_required"})


def _map_error(exc: Exception) -> HTTPException:
    if isinstance(exc, AgentModelGatewayError):
        return HTTPException(status_code=exc.status_code, detail={"code": exc.code})
    if isinstance(exc, AgentGrantError):
        return HTTPException(status_code=403, detail={"code": exc.code})
    if isinstance(exc, AgentRuntimeContractError):
        return HTTPException(status_code=422, detail={"code": "agent_runtime_contract_invalid"})
    return HTTPException(status_code=503, detail={"code": str(exc)[:160] or "agent_runtime_gateway_unavailable"})


def _grant_token(value: str | None) -> str:
    token = str(value or "")
    if not token:
        raise HTTPException(status_code=403, detail={"code": "agent_grant_token_required"})
    return token


async def _sse(events: AsyncGenerator[dict[str, Any], None]) -> AsyncGenerator[bytes, None]:
    async for event in events:
        yield f"data: {json.dumps(event, ensure_ascii=False, separators=(',', ':'))}\n\n".encode("utf-8")


@router.get("/ready")
def readiness(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _service_auth(authorization)
    result = agent_runtime_readiness()
    if not result["ready"]:
        raise HTTPException(status_code=503, detail=result)
    return result


@router.get("/recovery-ready")
def recovery_readiness(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    _service_auth(authorization)
    result = agent_runtime_recovery_readiness()
    if not result["ready"]:
        raise HTTPException(status_code=503, detail=result)
    return result


@router.post("/model/stream")
async def model_stream(
    body: dict[str, Any] = Body(...),
    authorization: str | None = Header(default=None),
    x_agent_grant_token: str | None = Header(default=None),
) -> StreamingResponse:
    _service_auth(authorization)
    token = _grant_token(x_agent_grant_token)
    try:
        prepared = preflight_model_request(body, grant_token=token)
    except Exception as exc:
        raise _map_error(exc) from exc
    return StreamingResponse(
        _sse(stream_model(body, grant_token=token, prepared=prepared)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/model/deferred/{handle_id}/fetch")
async def fetch_deferred(
    handle_id: str,
    body: dict[str, Any] = Body(...),
    authorization: str | None = Header(default=None),
    x_agent_grant_token: str | None = Header(default=None),
) -> StreamingResponse:
    _service_auth(authorization)
    token = _grant_token(x_agent_grant_token)
    try:
        prepared = preflight_model_request(body, grant_token=token, expected_handle_id=handle_id)
    except Exception as exc:
        raise _map_error(exc) from exc
    return StreamingResponse(
        _sse(stream_model(body, grant_token=token, expected_handle_id=handle_id, prepared=prepared)),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/model/deferred/{handle_id}/cancel")
def cancel_deferred(
    handle_id: str,
    body: dict[str, Any] = Body(...),
    authorization: str | None = Header(default=None),
    x_agent_grant_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _service_auth(authorization)
    try:
        preflight_model_request(
            body,
            grant_token=_grant_token(x_agent_grant_token),
            expected_handle_id=handle_id,
        )
    except Exception as exc:
        raise _map_error(exc) from exc
    return {"schema_version": "agent-runtime.v1", "handle_id": handle_id, "cancelled": True}


@router.post("/runs/{run_id}/resume-authorization")
def resume_authorization(
    run_id: str,
    body: dict[str, Any] = Body(...),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _service_auth(authorization)
    if set(body) != {"attempt_id", "parent_grant_id", "resume_request_id"}:
        raise HTTPException(status_code=422, detail={"code": "agent_resume_request_schema_invalid"})
    try:
        with get_conn() as conn:
            result = rotate_resume_grant(
                conn,
                run_id=run_id,
                attempt_id=str(body.get("attempt_id") or ""),
                parent_grant_id=str(body.get("parent_grant_id") or ""),
                requested_resume_id=str(body.get("resume_request_id") or ""),
            )
            conn.commit()
            return result
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/sessions/{session_id}/route-rebind")
def route_rebind(
    session_id: str,
    body: dict[str, Any] = Body(...),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _service_auth(authorization)
    if set(body) != {"expected_new_route_fingerprint"}:
        raise HTTPException(status_code=422, detail={"code": "agent_route_rebind_schema_invalid"})
    try:
        with get_conn() as conn:
            row = rebind_route(
                conn,
                session_id=session_id,
                expected_new_route_fingerprint=str(body.get("expected_new_route_fingerprint") or ""),
            )
            conn.commit()
        return {
            "schema_version": "agent-runtime.v1",
            "route_binding_id": str(row["route_binding_id"]),
            "route_binding_epoch": int(row["binding_epoch"]),
            "route_fingerprint": str(row["route_fingerprint"]),
        }
    except Exception as exc:
        raise _map_error(exc) from exc
