"""Internal Agent Runtime model and authorization gateway."""

from __future__ import annotations

import hmac
import json
import logging
import time
from typing import Any, AsyncGenerator, Literal

from fastapi import APIRouter, Body, Header, HTTPException
from fastapi.responses import JSONResponse, StreamingResponse

from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn
from app.services.agent_capability_grant_service import AgentGrantError, rotate_resume_grant
from app.services.agent_completion_service import AgentCompletionError, verify_completion
from app.services.agent_default_finalizer_service import (
    AgentAssistantFinalizationError,
    finalize_default_agent_assistant,
    get_default_agent_finalization_context,
    _tool_rows,
    capability_status_for_finalization,
)
from app.services.agent_model_gateway_service import (
    AgentModelGatewayError,
    preflight_model_request,
    rebind_route,
    stream_model,
)
from app.services.agent_runtime_contracts import AgentRuntimeContractError
from app.services.agent_runtime_node_client import AgentRuntimeNodeClient, AgentRuntimeNodeError
from app.services.agent_runtime_async_tool_service import (
    ASYNC_TOOL_NAMES,
    AgentAsyncToolError,
    accept_async_tool,
    get_async_tool_status,
    request_async_tool_cancel,
)
from app.services.agent_runtime_phase6_host_service import (
    AgentHostPolicyError,
    create_default_host_run_from_binding,
    create_host_run,
    start_host_round,
    initial_selected_skill_call,
)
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
from app.services.agent_controlled_excerpt_tool_service import (
    composable_completion_preflight_context,
    controlled_no_tool_recovery_context,
)

router = APIRouter(prefix="/internal/agent-runtime/v1", include_in_schema=False)
logger = logging.getLogger(__name__)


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
    if isinstance(exc, AgentAssistantFinalizationError):
        return HTTPException(status_code=exc.status_code, detail={"code": exc.code})
    if isinstance(exc, AgentRuntimeContractError):
        return HTTPException(status_code=422, detail={"code": "agent_runtime_contract_invalid"})
    if isinstance(exc, AgentAsyncToolError):
        return HTTPException(status_code=exc.status_code, detail={"code": exc.code})
    if isinstance(exc, AgentHostPolicyError):
        return HTTPException(status_code=exc.status_code, detail={"code": exc.code})
    return HTTPException(status_code=503, detail={"code": str(exc)[:160] or "agent_runtime_gateway_unavailable"})


def _grant_token(value: str | None) -> str:
    token = str(value or "")
    if not token:
        raise HTTPException(status_code=403, detail={"code": "agent_grant_token_required"})
    return token


async def _sse(events: AsyncGenerator[dict[str, Any], None]) -> AsyncGenerator[bytes, None]:
    async for event in events:
        yield f"data: {json.dumps(event, ensure_ascii=False, separators=(',', ':'))}\n\n".encode("utf-8")


@router.post("/runs/{run_id}/measure-next-input")
def measure_next_input(
    run_id: str,
    body: dict[str, Any] = Body(...),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Read-only relay to the Node owner; it validates the complete identity.

    No model call, tool execution, database write, fallback, or retry occurs.
    Node computation keeps its short inner timeout; the worker separately bounds
    the whole relay by the accepted tool's remaining deadline.
    """
    _service_auth(authorization)
    client = None
    started_at_ms = time.time_ns() // 1_000_000
    started = time.monotonic()
    status = 200
    try:
        client = AgentRuntimeNodeClient(timeout_seconds=2.0)
        return client.measure_next_input(run_id, body)
    except AgentRuntimeNodeError as exc:
        status = exc.status_code or 503
        raise HTTPException(status_code=exc.status_code or 503, detail={"code": exc.code}) from exc
    finally:
        if client is not None:
            client.close()
        logger.info(
            "agent_input_measurement_relay run=%s invocation=%s started_at_ms=%d elapsed_ms=%d status=%d",
            run_id, str(body.get("invocation_id") or "")[:128], started_at_ms,
            round((time.monotonic() - started) * 1000), status,
        )


@router.get("/ready")
def readiness(
    runtime_profile: Literal["effect_probe_v1", "authoring_revision_v1", "default_agent_v1"],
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
    runtime_profile: Literal["effect_probe_v1", "authoring_revision_v1", "default_agent_v1"],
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
) -> dict[str, Any]:
    _service_auth(authorization)
    with get_conn() as conn:
        result = get_session_execution_profile(conn, session_id=session_id)
    if result is None:
        raise HTTPException(status_code=404, detail={"code": "agent_session_binding_not_found"})
    return result


@router.post("/default-agent/controlled-excerpt-enrollments")
def controlled_excerpt_enrollment(
    body: dict[str, Any] = Body(...),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Service-authenticated test/operations enrollment; Chat clients cannot self-bind."""

    _service_auth(authorization)
    chat_session_id = str(body.get("chat_session_id") or "").strip()
    actor_user_id = str(body.get("actor_user_id") or "").strip()
    file_id = str(body.get("file_id") or "").strip()
    if not chat_session_id or not actor_user_id or not file_id or set(body) != {
        "chat_session_id", "actor_user_id", "file_id"
    }:
        raise HTTPException(status_code=422, detail={"code": "controlled_excerpt_enrollment_invalid"})
    try:
        from app.services.agent_controlled_excerpt_contract_service import (
            enroll_controlled_publication_contract,
        )
        from app.services.agent_runtime_contracts import canonical_sha256

        with get_conn() as conn:
            actor = fetch_one(
                conn,
                "SELECT role,is_active FROM users WHERE user_id=%s",
                (actor_user_id,),
            )
            if not actor or actor.get("is_active") is not True:
                raise HTTPException(status_code=403, detail={"code": "actor_not_authenticated"})
            contract = enroll_controlled_publication_contract(
                conn,
                chat_session_id=chat_session_id,
                actor_user_id=actor_user_id,
                file_id=file_id,
                is_admin=str(actor.get("role") or "").lower() == "admin",
            )
            conn.commit()
        return {
            "chat_session_id": chat_session_id,
            "contract_version": str(contract["contract_version"]),
            "contract_hash": canonical_sha256(contract),
            "state": str(contract["state"]),
        }
    except HTTPException:
        raise
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/tools/invoke")
async def tool_invoke(
    body: dict[str, Any] = Body(...),
    authorization: str | None = Header(default=None),
    x_agent_grant_token: str | None = Header(default=None),
) -> Any:
    _service_auth(authorization)
    try:
        with get_conn() as conn:
            is_async = str(body.get("tool_name") or "") in ASYNC_TOOL_NAMES
            if is_async:
                receipt = accept_async_tool(
                    conn,
                    body=body,
                    grant_token=_grant_token(x_agent_grant_token),
                    allow_async=bool(get_settings().agent_runtime_enabled),
                )
            else:
                receipt = invoke_tool(
                    conn,
                    body=body,
                    grant_token=_grant_token(x_agent_grant_token),
                )
            conn.commit()
            if is_async:
                from app.services.agent_default_tool_executor_service import enqueue_agent_runtime_tool_job

                await enqueue_agent_runtime_tool_job(str(body["invocation_id"]))
                return JSONResponse(status_code=202, content=receipt)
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


@router.get("/tool-invocations/{invocation_id}")
def tool_invocation_status(
    invocation_id: str,
    authorization: str | None = Header(default=None),
) -> Any:
    _service_auth(authorization)
    try:
        with get_conn() as conn:
            status_code, payload = get_async_tool_status(conn, invocation_id=invocation_id)
        return JSONResponse(status_code=status_code, content=payload)
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/tool-invocations/{invocation_id}/cancel")
def tool_invocation_cancel(
    invocation_id: str,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _service_auth(authorization)
    try:
        with get_conn() as conn:
            result = request_async_tool_cancel(conn, invocation_id=invocation_id)
            conn.commit()
        return result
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


@router.post("/runs/{run_id}/host/start")
def host_start(
    run_id: str,
    body: dict[str, Any] = Body(...),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    from app.services.agent_material_prepare_policy import discovery_only, DISCOVERY_TOOLS
    _service_auth(authorization)
    full = {"attempt_id", "capability_state", "orchestration_state", "runtime_counters", "frozen_target"}
    if set(body) not in ({"attempt_id"}, full):
        raise HTTPException(status_code=422, detail={"code": "agent_host_start_schema_invalid"})
    if set(body) == full and not all(isinstance(body[field], dict) for field in (
        "capability_state", "orchestration_state", "runtime_counters", "frozen_target",
    )):
        raise HTTPException(status_code=422, detail={"code": "agent_host_start_schema_invalid"})
    try:
        with get_conn() as conn:
            if set(body) == {"attempt_id"}:
                row = create_default_host_run_from_binding(
                    conn, runtime_run_id=run_id, attempt_id=str(body["attempt_id"]),
                    allow_default_agent=bool(get_settings().agent_runtime_enabled),
                )
            else:
                row = create_host_run(
                    conn,
                    runtime_run_id=run_id,
                    attempt_id=str(body["attempt_id"]),
                    capability_state=dict(body["capability_state"]),
                    orchestration_state=dict(body["orchestration_state"]),
                    runtime_counters=dict(body["runtime_counters"]),
                    frozen_target=dict(body["frozen_target"]),
                    allow_default_agent=bool(get_settings().agent_runtime_enabled),
                )
            initial_call = initial_selected_skill_call(conn, row)
            conn.commit()
        return {
            **({"initial_tool_call": initial_call} if initial_call else {}),
            **({'material_prepare_tools': sorted(DISCOVERY_TOOLS)}
               if discovery_only(row['frozen_target_json']) else {}),
            "schema_version": "agent-runtime.v1",
            "run_id": run_id,
            "attempt_id": str(row["attempt_id"]),
            "state": str(row["state"]),
            "state_version": int(row["state_version"]),
            "current_round": int(row["current_round"]),
        }
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/runs/{run_id}/host/rounds/{round_number}/start")
def host_round_start(
    run_id: str,
    round_number: int,
    body: dict[str, Any] = Body(...),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _service_auth(authorization)
    body_keys = set(body)
    if body_keys not in (
        {"attempt_id", "request_hash"},
        {"attempt_id", "request_hash", "payload_hash", "input_bytes"},
    ):
        raise HTTPException(status_code=422, detail={"code": "agent_host_round_schema_invalid"})
    try:
        with get_conn() as conn:
            result = start_host_round(
                conn,
                runtime_run_id=run_id,
                attempt_id=str(body["attempt_id"]),
                round_number=round_number,
                request_hash=str(body["request_hash"]),
                payload_hash=(
                    str(body["payload_hash"])
                    if "payload_hash" in body
                    else None
                ),
                input_bytes=(
                    int(body["input_bytes"])
                    if "input_bytes" in body
                    and isinstance(body["input_bytes"], int)
                    and not isinstance(body["input_bytes"], bool)
                    else None
                ),
            )
            conn.commit()
        return result
    except Exception as exc:
        # start_host_round's transaction/host lock has ended. Persist only the
        # observed guard on the existing turn, without reversing a terminal turn.
        if isinstance(exc, AgentHostPolicyError) and exc.limit_hit is not None:
            try:
                with get_conn() as audit_conn:
                    execute(audit_conn, """UPDATE chat_agent_turns SET dispatch_context_json=jsonb_set(
                        dispatch_context_json,'{runtime_limit_hits}',
                        COALESCE(dispatch_context_json->'runtime_limit_hits','[]'::jsonb) || %s::jsonb)
                        WHERE runtime_run_id=%s AND state<>'terminal'""", (json.dumps([exc.limit_hit]), run_id))
                    audit_conn.commit()
            except Exception:
                logger.warning('agent host limit projection could not be persisted')
        raise _map_error(exc) from exc


@router.post("/runs/{run_id}/finalize-assistant")
def finalize_assistant(
    run_id: str,
    body: dict[str, Any] = Body(...),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _service_auth(authorization)
    try:
        with get_conn() as conn:
            try:
                receipt = finalize_default_agent_assistant(
                    conn,
                    run_id=run_id,
                    body=body,
                    allow_default_agent=bool(get_settings().agent_runtime_enabled),
                )
            except AgentAssistantFinalizationError:
                # Integrity failures deliberately transition the Host to
                # lifecycle_blocked before raising.  Persist that safety state
                # instead of letting the connection context roll it back.
                conn.commit()
                raise
            else:
                conn.commit()
        return receipt
    except Exception as exc:
        raise _map_error(exc) from exc


@router.get("/runs/{run_id}/finalization-context")
def finalization_context(
    run_id: str,
    attempt_id: str,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _service_auth(authorization)
    try:
        with get_conn() as conn:
            return get_default_agent_finalization_context(
                conn,
                run_id=run_id,
                attempt_id=attempt_id,
                allow_default_agent=bool(get_settings().agent_runtime_enabled),
            )
    except Exception as exc:
        raise _map_error(exc) from exc


@router.get("/runs/{run_id}/controlled-no-tool-recovery")
def controlled_no_tool_recovery(
    run_id: str,
    attempt_id: str,
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    _service_auth(authorization)
    try:
        with get_conn() as conn:
            host = fetch_one(
                conn,
                """SELECT frozen_target_json,current_round,attempt_id,state,capability_state_json
                     FROM agent_host_runs WHERE runtime_run_id=%s""",
                (run_id,),
            )
            if (
                host is None or str(host.get("attempt_id") or "") != attempt_id
                or host.get("state") not in {"active", "finalizing"}
                or not isinstance(host.get("frozen_target_json"), dict)
            ):
                raise AgentAssistantFinalizationError(
                    "agent_finalizer_host_binding_invalid", status_code=409
                )
            rows = _tool_rows(conn, run_id, attempt_id)
            capability_status = capability_status_for_finalization(
                conn, rows=rows, run_id=run_id, attempt_id=attempt_id,
                capability_executed=bool(
                    (host.get("capability_state_json") or {}).get("capability_executed")
                ),
                native_path_user_selected=bool(
                    (host.get("capability_state_json") or {}).get("native_path_user_selected")
                ),
            )
            selection_required = bool(
                capability_status and capability_status.get("kind") in {"selection_required", "selection_unresolved"}
                and isinstance(host["frozen_target_json"].get("composable_qfo_contract"), dict)
                and host["frozen_target_json"].get("controlled_publication_contract") is None
            )
            return {
                "schema_version": "agent-runtime.v1",
                "run_id": run_id,
                "attempt_id": attempt_id,
                "controlled_no_tool_recovery": None if selection_required else controlled_no_tool_recovery_context(
                    conn,
                    run_id=run_id,
                    attempt_id=attempt_id,
                    frozen_target=dict(host["frozen_target_json"]),
                    current_round=int(host["current_round"]),
                    tool_rows=[
                        row for row in rows
                        if row.get("tool_name") == "document_source_quote"
                    ],
                ),
            }
    except Exception as exc:
        raise _map_error(exc) from exc


@router.post("/runs/{run_id}/composable-completion-preflight")
def composable_completion_preflight(
    run_id: str,
    body: dict[str, Any] = Body(...),
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    """Freeze the exact no-tool candidate for an isolated semantic review."""

    _service_auth(authorization)
    if set(body) != {"attempt_id", "candidate_text", "candidate_text_hash"}:
        raise HTTPException(
            status_code=422,
            detail={"code": "agent_composable_completion_preflight_schema_invalid"},
        )
    try:
        with get_conn() as conn:
            host = fetch_one(
                conn,
                """SELECT frozen_target_json,current_round,attempt_id,state,capability_state_json
                     FROM agent_host_runs WHERE runtime_run_id=%s""",
                (run_id,),
            )
            attempt_id = str(body.get("attempt_id") or "")
            if (
                host is None or str(host.get("attempt_id") or "") != attempt_id
                or host.get("state") not in {"active", "finalizing"}
                or not isinstance(host.get("frozen_target_json"), dict)
            ):
                raise AgentAssistantFinalizationError(
                    "agent_finalizer_host_binding_invalid", status_code=409
                )
            rows = _tool_rows(conn, run_id, attempt_id)
            capability_status = capability_status_for_finalization(
                conn, rows=rows, run_id=run_id, attempt_id=attempt_id,
                capability_executed=bool(
                    (host.get("capability_state_json") or {}).get("capability_executed")
                ),
                native_path_user_selected=bool(
                    (host.get("capability_state_json") or {}).get("native_path_user_selected")
                ),
            )
            # The finalizer replaces any candidate with fixed Host selection
            # text; no free-form prose is allowed through this control path.
            selection_required = bool(
                capability_status and capability_status.get("kind") in {"selection_required", "selection_unresolved"}
                and isinstance(host["frozen_target_json"].get("composable_qfo_contract"), dict)
                and host["frozen_target_json"].get("controlled_publication_contract") is None
            )
            context = None if selection_required else composable_completion_preflight_context(
                conn=conn,
                run_id=run_id,
                attempt_id=attempt_id,
                frozen_target=dict(host["frozen_target_json"]),
                candidate_text=str(body.get("candidate_text") or ""),
                candidate_text_hash=str(body.get("candidate_text_hash") or ""),
                current_round=int(host["current_round"]),
                tool_rows=[
                    row for row in rows
                    if row.get("tool_name") == "document_source_quote"
                ],
            )
            if context is not None:
                persisted_state = context.pop("_host_preflight_state")
                saved = fetch_one(
                    conn,
                    """UPDATE agent_host_rounds
                          SET response_json=response_json || jsonb_build_object(
                              'composable_completion_preflight', %s::jsonb
                          )
                        WHERE runtime_run_id=%s AND round=%s
                        RETURNING runtime_run_id""",
                    (
                        json.dumps(persisted_state, ensure_ascii=False, separators=(",", ":")),
                        run_id,
                        int(host["current_round"]),
                    ),
                )
                if saved is None:
                    raise AgentAssistantFinalizationError(
                        "agent_composable_completion_preflight_round_missing", status_code=409
                    )
            return {
                "schema_version": "agent-runtime.v1",
                "run_id": run_id,
                "attempt_id": attempt_id,
                "composable_completion_preflight": context,
            }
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
