"""Exact-route Python model gateway for the Pi-backed Agent Runtime."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import uuid
from typing import Any, AsyncGenerator

from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn
from app.llm.chat_stream import StreamEvent, stream_chat_completion_to_target
from app.llm.registry_runtime import resolve_exact_chat_completion_target
from app.services.agent_capability_grant_service import verify_model_grant
from app.services.agent_runtime_contracts import canonical_domain_hash, validate_contract
from app.services.authoring_model_governance import (
    route_change_descriptor,
    route_identity,
    route_is_qualified,
)
from app.services.llm_registry_service import (
    GENERAL_CAPABILITY_AUTHORING_ROUTE,
    ProviderNotConfigured,
    assert_exact_resolved_provider,
    resolve_provider_for_exact_task_route,
)

SYNTHETIC_PROVIDER = "yxdp-python-gateway"
SYNTHETIC_MODEL = GENERAL_CAPABILITY_AUTHORING_ROUTE
SYNTHETIC_API = "yxdp-python-gateway-v1"


class AgentModelGatewayError(ValueError):
    def __init__(self, code: str, *, status_code: int = 409) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _handle_id(request: dict[str, Any]) -> str:
    preimage = f"agent-route-rebind:{request['run_id']}:{request['attempt_id']}:{request['logical_call_id']}"
    return "route_" + hashlib.sha256(preimage.encode("utf-8")).hexdigest()[:48]


def _binding_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "route_binding_id": str(row["route_binding_id"]),
        "route_binding_epoch": int(row["binding_epoch"]),
        "route_fingerprint": str(row["route_fingerprint"]),
    }


def _resolve_current(conn) -> tuple[Any, dict[str, Any], bool]:
    resolved = resolve_provider_for_exact_task_route(
        conn,
        task_name=SYNTHETIC_MODEL,
        capability="chat",
    )
    assert_exact_resolved_provider(SYNTHETIC_MODEL, resolved)
    return resolved, route_identity(conn, resolved), route_is_qualified(conn, resolved)


def ensure_route_binding(conn, *, session_id: str) -> tuple[dict[str, Any], Any] | tuple[None, dict[str, Any]]:
    """Return the active binding+route or a credential-free deferred descriptor."""

    session = fetch_one(
        conn,
        "SELECT session_id FROM agent_session_bindings WHERE session_id = %s AND state = 'active' FOR UPDATE",
        (session_id,),
    )
    if session is None:
        raise AgentModelGatewayError("agent_session_binding_inactive", status_code=403)
    resolved, identity, qualified = _resolve_current(conn)
    active = fetch_one(
        conn,
        "SELECT * FROM agent_model_route_bindings WHERE session_id = %s AND task_name = %s AND state = 'active'",
        (session_id, SYNTHETIC_MODEL),
    )
    if active is None:
        if not qualified:
            raise ProviderNotConfigured("authoring_model_unqualified")
        active = fetch_one(
            conn,
            """
            INSERT INTO agent_model_route_bindings (
              route_binding_id, session_id, task_name, binding_epoch, state,
              provider_id, model_id, model_name, api_base_fingerprint,
              technical_config_fingerprint, route_fingerprint, qualification_config_version
            ) VALUES (%s, %s, %s, 1, 'active', %s, %s, %s, %s, %s, %s, %s)
            RETURNING *
            """,
            (
                f"route_{uuid.uuid4().hex}",
                session_id,
                SYNTHETIC_MODEL,
                identity["provider_id"],
                identity["model_id"],
                identity["model_name"],
                identity["api_base_fingerprint"],
                identity["technical_config_fingerprint"],
                identity["route_fingerprint"],
                int(resolved.config_version),
            ),
        )
        if active is None:
            raise AgentModelGatewayError("agent_model_route_binding_insert_failed")
        return active, resolved
    if not qualified or str(active["route_fingerprint"]) != identity["route_fingerprint"]:
        return None, route_change_descriptor(conn, resolved)
    return active, resolved


def rebind_route(
    conn,
    *,
    session_id: str,
    expected_new_route_fingerprint: str,
) -> dict[str, Any]:
    session = fetch_one(
        conn,
        "SELECT session_id FROM agent_session_bindings WHERE session_id = %s AND state = 'active' FOR UPDATE",
        (session_id,),
    )
    if session is None:
        raise AgentModelGatewayError("agent_session_binding_inactive", status_code=403)
    resolved, identity, qualified = _resolve_current(conn)
    if not qualified:
        raise AgentModelGatewayError("authoring_model_unqualified")
    if identity["route_fingerprint"] != expected_new_route_fingerprint:
        raise AgentModelGatewayError("agent_route_rebind_fingerprint_mismatch")
    active = fetch_one(
        conn,
        "SELECT * FROM agent_model_route_bindings WHERE session_id = %s AND task_name = %s AND state = 'active' FOR UPDATE",
        (session_id, SYNTHETIC_MODEL),
    )
    if active is not None and str(active["route_fingerprint"]) == expected_new_route_fingerprint:
        return active
    next_epoch = int(active["binding_epoch"]) + 1 if active is not None else 1
    if active is not None:
        execute(
            conn,
            "UPDATE agent_model_route_bindings SET state = 'superseded', superseded_at = now() WHERE route_binding_id = %s AND state = 'active'",
            (active["route_binding_id"],),
        )
    row = fetch_one(
        conn,
        """
        INSERT INTO agent_model_route_bindings (
          route_binding_id, session_id, task_name, binding_epoch, state,
          provider_id, model_id, model_name, api_base_fingerprint,
          technical_config_fingerprint, route_fingerprint, qualification_config_version
        ) VALUES (%s, %s, %s, %s, 'active', %s, %s, %s, %s, %s, %s, %s)
        RETURNING *
        """,
        (
            f"route_{uuid.uuid4().hex}",
            session_id,
            SYNTHETIC_MODEL,
            next_epoch,
            identity["provider_id"],
            identity["model_id"],
            identity["model_name"],
            identity["api_base_fingerprint"],
            identity["technical_config_fingerprint"],
            identity["route_fingerprint"],
            int(resolved.config_version),
        ),
    )
    if row is None:
        raise AgentModelGatewayError("agent_route_rebind_failed")
    return row


def _openai_messages(context: dict[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    system_prompt = context.get("systemPrompt")
    if system_prompt:
        result.append({"role": "system", "content": system_prompt})
    for message in context.get("messages", []):
        role = message["role"]
        content = message["content"]
        if role == "user":
            if isinstance(content, list):
                content = "".join(str(item.get("text") or "") for item in content)
            result.append({"role": "user", "content": content})
            continue
        if role == "toolResult":
            text = "".join(str(item.get("text") or "") for item in content)
            result.append({"role": "tool", "tool_call_id": message["toolCallId"], "content": text})
            continue
        text_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        for item in content:
            if item["type"] == "text":
                text_parts.append(item["text"])
            elif item["type"] == "toolCall":
                tool_calls.append({
                    "id": item["id"],
                    "type": "function",
                    "function": {"name": item["name"], "arguments": json.dumps(item["arguments"], separators=(",", ":"))},
                })
        converted: dict[str, Any] = {"role": "assistant", "content": "".join(text_parts) or None}
        if tool_calls:
            converted["tool_calls"] = tool_calls
        result.append(converted)
    return result


def _openai_tools(context: dict[str, Any]) -> list[dict[str, Any]] | None:
    tools = context.get("tools")
    if not tools:
        return None
    return [
        {
            "type": "function",
            "function": {
                "name": item["name"],
                "description": item["description"],
                "parameters": item["parameters"],
            },
        }
        for item in tools
    ]


def _deferred_event(request: dict[str, Any], descriptor: dict[str, Any]) -> dict[str, Any]:
    event = {
        "schema_version": "agent-runtime.v1",
        "event": "model.deferred",
        "logical_call_id": request["logical_call_id"],
        "handle": {
            "kind": "authoring_route_rebind",
            "handle_id": _handle_id(request),
            "run_id": request["run_id"],
            "route_change_descriptor": descriptor,
        },
    }
    validate_contract("model-stream.schema.json", event)
    return event


def _usage_payload(usage: dict[str, Any]) -> dict[str, Any]:
    present = any(key in usage for key in ("prompt_tokens", "completion_tokens", "total_tokens"))
    return {
        "input_tokens": usage.get("prompt_tokens"),
        "output_tokens": usage.get("completion_tokens"),
        "total_tokens": usage.get("total_tokens"),
        "usage_unavailable": not present,
    }


async def stream_model(
    request: dict[str, Any],
    *,
    grant_token: str,
    expected_handle_id: str | None = None,
    prepared: dict[str, Any] | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    prepared = prepared or preflight_model_request(
        request,
        grant_token=grant_token,
        expected_handle_id=expected_handle_id,
    )
    request_hash = str(prepared["request_hash"])
    binding = prepared.get("binding")
    value = prepared["route"]
    if binding is None:
        yield _deferred_event(request, value)
        return
    target = resolve_exact_chat_completion_target(
        task_name=SYNTHETIC_MODEL,
        source_context={
            "source_kind": "agent_runtime_run",
            "source_id": request["run_id"],
            "run_id": request["run_id"],
        },
    )
    if target.resolved is None:
        raise AgentModelGatewayError("agent_model_route_changed_before_dispatch")
    with get_conn() as conn:
        dispatch_identity = route_identity(conn, target.resolved)
    if dispatch_identity["route_fingerprint"] != str(binding["route_fingerprint"]):
        # The exact route changed after preflight but before dispatch. Do not
        # make an external provider call under a route the user did not bind.
        raise AgentModelGatewayError("agent_model_route_changed_before_dispatch")
    options = request.get("options") or {}
    async for event in stream_chat_completion_to_target(
        target,
        messages=_openai_messages(request["context"]),
        tools=_openai_tools(request["context"]),
        temperature=options.get("temperature"),
        max_tokens=int(options.get("maxTokens") or 2000),
        logical_call_id=request["logical_call_id"],
        emit_terminal_receipt=True,
    ):
        if event.type == "text":
            payload = {
                "schema_version": "agent-runtime.v1",
                "event": "model.delta",
                "logical_call_id": request["logical_call_id"],
                "text": str(event.data),
            }
        elif event.type in {"tool_call_start", "tool_call_delta", "tool_call_done"}:
            mapping = {
                "tool_call_start": "model.tool_call_start",
                "tool_call_delta": "model.tool_call_delta",
                "tool_call_done": "model.tool_call_done",
            }
            payload = {
                "schema_version": "agent-runtime.v1",
                "event": mapping[event.type],
                "logical_call_id": request["logical_call_id"],
                **dict(event.data),
            }
        elif event.type == "terminal_receipt":
            data = dict(event.data)
            receipt = {
                "schema_version": "agent-runtime.v1",
                "logical_call_id": request["logical_call_id"],
                "audit_call_id": data["audit_call_id"],
                "request_hash": request_hash,
                "provider_id": str(target.resolved.provider_id),
                "model_id": str(target.resolved.model_id),
                "model_name": target.model_name,
                "config_version": int(target.resolved.config_version),
                "task_name": SYNTHETIC_MODEL,
                **_binding_payload(binding),
                "retry_index": 0,
                "status": "cancelled" if data["stop_reason"] == "aborted" else ("failed" if data["stop_reason"] == "error" else "succeeded"),
                "usage": _usage_payload(data["usage"]),
                "elapsed_ms": int(data["elapsed_ms"]),
                "created_at": _iso_now(),
            }
            receipt.pop("route_fingerprint", None)
            payload = {
                "schema_version": "agent-runtime.v1",
                "event": "model.terminal",
                "logical_call_id": request["logical_call_id"],
                "stop_reason": data["stop_reason"],
                "error_code": data["error_code"],
                "receipt": receipt,
            }
        else:
            raise AgentModelGatewayError("agent_model_internal_event_unknown")
        validate_contract("model-stream.schema.json", payload)
        yield payload


def preflight_model_request(
    request: dict[str, Any],
    *,
    grant_token: str,
    expected_handle_id: str | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    if settings.llm_mock_mode or not settings.llm_enabled:
        raise AgentModelGatewayError("agent_runtime_model_mock_mode_forbidden", status_code=503)
    validate_contract("model-gateway-request.schema.json", request)
    if expected_handle_id is not None and expected_handle_id != _handle_id(request):
        raise AgentModelGatewayError("agent_model_deferred_handle_mismatch")
    request_hash = canonical_domain_hash("model_request_hash", request)
    with get_conn() as conn:
        verify_model_grant(
            conn,
            run_id=request["run_id"],
            session_id=request["session_id"],
            attempt_id=request["attempt_id"],
            grant_id=request["grant_id"],
            grant_token=grant_token,
        )
        route_result = ensure_route_binding(conn, session_id=request["session_id"])
        conn.commit()
    binding, value = route_result
    return {"request_hash": request_hash, "binding": binding, "route": value}
