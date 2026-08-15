"""Internal Agent Runtime model and authorization gateway."""

from __future__ import annotations

import hmac
import json
from typing import Any, AsyncGenerator, Literal

from fastapi import APIRouter, Body, Header, HTTPException
from fastapi.responses import StreamingResponse

from app.core.config import get_settings
from app.core.database import get_conn
from app.services.agent_capability_grant_service import AgentGrantError, rotate_resume_grant
from app.services.agent_completion_service import AgentCompletionError, verify_completion
from app.services.agent_model_gateway_service import (
    AgentModelGatewayError,
    preflight_model_request,
    rebind_route,
    stream_model,
)
from app.services.agent_runtime_contracts import AgentRuntimeContractError
from app.services.agent_session_binding_service import get_session_execution_profile
from app.services.agent_runtime_readiness_service import (
    agent_runtime_receipt_recovery_readiness,
    agent_runtime_readiness,
    agent_runtime_recovery_readiness,
)
from app.services.agent_tool_gateway_service import (
    AgentToolGatewayError,
    get_tool_receipt,
    invoke_tool,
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
    if isinstance(exc, AgentToolGatewayError):
        return HTTPException(status_code=exc.status_code, detail={"code": exc.code})
    if isinstance(exc, AgentCompletionError):
        return HTTPException(status_code=exc.status_code, detail={"code": exc.code})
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
def readiness(
    runtime_profile: Literal["effect_probe_v1", "authoring_revision_v1"],
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _service_auth(authorization)
    result = agent_runtime_readiness(runtime_profile)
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


@router.get("/receipt-recovery-ready")
def receipt_recovery_readiness(
    runtime_profile: Literal["effect_probe_v1", "authoring_revision_v1"],
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _service_auth(authorization)
    result = agent_runtime_receipt_recovery_readiness(runtime_profile)
    if not result["ready"]:
        raise HTTPException(status_code=503, detail=result)
    return result


@router.get("/sessions/{session_id}/execution-profile")
def session_execution_profile(
    session_id: str,
    authorization: str | None = Header(default=None),
) -> dict[str, str]:
    _service_auth(authorization)
    with get_conn() as conn:
        result = get_session_execution_profile(conn, session_id=session_id)
    if result is None:
        raise HTTPException(status_code=404, detail={"code": "agent_session_binding_not_found"})
    return result


@router.post("/tools/invoke")
def tool_invoke(
    body: dict[str, Any] = Body(...),
    authorization: str | None = Header(default=None),
    x_agent_grant_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _service_auth(authorization)
    try:
        with get_conn() as conn:
            receipt = invoke_tool(
                conn,
                body=body,
                grant_token=_grant_token(x_agent_grant_token),
            )
            conn.commit()
            return receipt
    except HTTPException:
        raise
    except Exception as exc:
        raise _map_error(exc) from exc


@router.get("/tool-invocations/{invocation_id}/receipt")
def tool_receipt_lookup(
    invocation_id: str,
    run_id: str,
    attempt_id: str,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _service_auth(authorization)
    try:
        with get_conn() as conn:
            receipt = get_tool_receipt(
                conn,
                invocation_id=invocation_id,
                run_id=run_id,
                attempt_id=attempt_id,
            )
        if receipt is None:
            raise HTTPException(status_code=404, detail={"code": "agent_tool_receipt_not_found"})
        return receipt
    except HTTPException:
        raise
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/completions/verify")
def completion_verify(
    body: dict[str, Any] = Body(...),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _service_auth(authorization)
    try:
        with get_conn() as conn:
            receipt = verify_completion(conn, body=body)
            conn.commit()
            return receipt
    except Exception as exc:
        raise _map_error(exc) from exc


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
