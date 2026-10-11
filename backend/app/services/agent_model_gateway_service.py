"""Exact-route Python model gateway for the Pi-backed Agent Runtime."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import uuid
from typing import Any, AsyncGenerator

from app.core.config import get_settings
from app.core.database import execute, fetch_one, get_conn
from app.llm.chat_stream import StreamEvent, stream_chat_completion_to_target
from app.llm.registry_runtime import ChatCompletionTarget
from app.services.agent_capability_grant_service import verify_model_grant
from app.services.agent_runtime_contracts import (
    canonical_domain_hash,
    synthetic_model_id_for_runtime_profile,
    validate_contract,
)
from app.services.authoring_model_governance import (
    route_change_descriptor,
    route_identity,
    route_is_qualified,
)
from app.services.default_agent_model_governance import (
    DEFAULT_AGENT_TASK,
    route_change_descriptor as default_agent_route_change_descriptor,
    route_is_qualified as default_agent_route_is_qualified,
)
from app.services.llm_registry_service import (
    GENERAL_CAPABILITY_AUTHORING_ROUTE,
    ProviderNotConfigured,
    assert_exact_resolved_provider,
    resolve_provider_for_exact_task_route,
    resolve_provider_for_model_name,
)

SYNTHETIC_PROVIDER = "yxdp-python-gateway"
SYNTHETIC_API = "yxdp-python-gateway-v1"


class AgentModelGatewayError(ValueError):
    def __init__(self, code: str, *, status_code: int = 409) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


DEFAULT_AGENT_MAX_TOKENS = 16_384


def _evaluation_capture_path(logical_call_id: str) -> Path | None:
    """Return an opt-in isolated-evaluation capture path.

    The setting is intentionally absent from normal configuration.  A dedicated
    evaluation runner may set it for its own backend process; no credential or
    HTTP header is ever included in the capture.
    """

    root = os.environ.get("AGENT_MODEL_EVALUATION_CAPTURE_DIR", "").strip()
    if not root:
        return None
    safe_id = "".join(ch for ch in logical_call_id if ch.isalnum() or ch in "-_")
    if not safe_id:
        return None
    directory = Path(root).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"{safe_id}.json"


def _write_evaluation_capture(path: Path | None, value: dict[str, Any]) -> None:
    if path is None:
        return
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, default=str) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


def _request_max_tokens(request: dict[str, Any]) -> int:
    options = request.get("options") or {}
    configured = options.get("maxTokens")
    if configured is not None:
        return int(configured)
    if request.get("task_name") == "default_agent_turn_v1":
        return DEFAULT_AGENT_MAX_TOKENS
    return 2000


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


def _session_task_name(conn, *, session_id: str, for_update: bool = False) -> str:
    row = fetch_one(
        conn,
        """
        SELECT session_id, runtime_profile
        FROM agent_session_bindings
        WHERE session_id = %s AND state = 'active'
        """ + (" FOR UPDATE" if for_update else ""),
        (session_id,),
    )
    if row is None:
        raise AgentModelGatewayError("agent_session_binding_inactive", status_code=403)
    return synthetic_model_id_for_runtime_profile(str(row.get("runtime_profile") or ""))


def _route_is_qualified(conn, resolved: Any, task_name: str) -> bool:
    if task_name == GENERAL_CAPABILITY_AUTHORING_ROUTE:
        return route_is_qualified(conn, resolved)
    if task_name == DEFAULT_AGENT_TASK:
        return default_agent_route_is_qualified(conn, resolved)
    raise AgentModelGatewayError("agent_model_task_invalid", status_code=403)


def _route_change_descriptor(conn, resolved: Any, task_name: str) -> dict[str, Any]:
    if task_name == DEFAULT_AGENT_TASK:
        return default_agent_route_change_descriptor(conn, resolved)
    return route_change_descriptor(conn, resolved)


def _resolve_current(conn, task_name: str, *, session_id: str | None = None) -> tuple[Any, dict[str, Any], bool]:
    selected = None
    if session_id and task_name == DEFAULT_AGENT_TASK:
        row = fetch_one(
            conn,
            """SELECT chat.model_name FROM agent_session_bindings binding
                 JOIN chat_sessions chat ON chat.session_id=binding.resource_id
                WHERE binding.session_id=%s AND binding.resource_kind='chat_session'""",
            (session_id,),
        )
        selected = str((row or {}).get("model_name") or "").strip() or None
    resolved = (
        resolve_provider_for_model_name(
            conn, model_name=selected, task_name=task_name, capability="chat",
        )
        if selected
        else resolve_provider_for_exact_task_route(
            conn, task_name=task_name, capability="chat",
        )
    )
    assert_exact_resolved_provider(task_name, resolved)
    return resolved, route_identity(conn, resolved), _route_is_qualified(conn, resolved, task_name)


def ensure_route_binding(conn, *, session_id: str) -> tuple[dict[str, Any], Any] | tuple[None, dict[str, Any]]:
    """Return the active binding+route or a credential-free deferred descriptor."""

    task_name = _session_task_name(conn, session_id=session_id, for_update=True)
    resolved, identity, qualified = _resolve_current(conn, task_name, session_id=session_id)
    active = fetch_one(
        conn,
        "SELECT * FROM agent_model_route_bindings WHERE session_id = %s AND task_name = %s AND state = 'active'",
        (session_id, task_name),
    )
    if active is None:
        if not qualified:
            raise ProviderNotConfigured("agent_runtime_model_unqualified")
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
                task_name,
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
        return None, _route_change_descriptor(conn, resolved, task_name)
    return active, resolved


def rebind_route(
    conn,
    *,
    session_id: str,
    expected_new_route_fingerprint: str,
) -> dict[str, Any]:
    task_name = _session_task_name(conn, session_id=session_id, for_update=True)
    resolved, identity, qualified = _resolve_current(conn, task_name, session_id=session_id)
    if not qualified:
        raise AgentModelGatewayError("agent_runtime_model_unqualified")
    if identity["route_fingerprint"] != expected_new_route_fingerprint:
        raise AgentModelGatewayError("agent_route_rebind_fingerprint_mismatch")
    active = fetch_one(
        conn,
        "SELECT * FROM agent_model_route_bindings WHERE session_id = %s AND task_name = %s AND state = 'active' FOR UPDATE",
        (session_id, task_name),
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
            task_name,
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


def _json_review_carrier_id(message: dict[str, Any]) -> str | None:
    if message["role"] != "assistant":
        return None
    content = message["content"]
    for item in content:
        if (item.get("type") != "toolCall" or item.get("name") != "document_source_quote"
                or "review_json" not in item.get("arguments", {})):
            continue
        args = item["arguments"]
        if (len(content) != 1 or set(args) != {"action", "review_json"}
                or args["action"] not in {"review", "stop"} or not isinstance(args["review_json"], str)
                or not isinstance(item.get("id"), str) or not item["id"]):
            raise AgentModelGatewayError("agent_json_review_carrier_invalid")
        return item["id"]
    return None


def _openai_messages(context: dict[str, Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    pending_review_id: str | None = None
    system_prompt = context.get("systemPrompt")
    if system_prompt:
        result.append({"role": "system", "content": system_prompt})
    for message in context.get("messages", []):
        role = message["role"]
        content = message["content"]
        if pending_review_id is not None:
            if (role != "toolResult" or message.get("toolCallId") != pending_review_id
                    or message.get("toolName") != "document_source_quote"):
                raise AgentModelGatewayError("agent_json_review_carrier_pair_invalid")
            # The isolated reviewer emitted JSON, not a provider tool call.
            # Its synthetic call exists only to dispatch Host validation in Pi.
            # Return the Host's public receipt as external context; replaying
            # the carrier would invent a thinking-mode tool continuation with
            # no provider reasoning_content. Keep the durable audit untouched.
            text = "".join(str(item.get("text") or "") for item in content)
            result.append({"role": "user", "content": "[HOST_ISOLATED_JSON_REVIEW_RESULT]\n" + text})
            pending_review_id = None
            continue
        pending_review_id = _json_review_carrier_id(message)
        if pending_review_id is not None:
            continue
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
        text = "".join(text_parts)
        if not text and not tool_calls:
            # A Host-rejected batch remains in the durable Harness audit as an
            # empty assistant entry. It is not a provider message: neither a
            # generated answer nor an executed tool call may be invented here.
            # Preserve the following Host correction and every real tool pair.
            continue
        converted: dict[str, Any] = {"role": "assistant", "content": text or None}
        if tool_calls:
            converted["tool_calls"] = tool_calls
        result.append(converted)
    if pending_review_id is not None:
        raise AgentModelGatewayError("agent_json_review_carrier_pair_invalid")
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
            "kind": (
                "default_agent_route_rebind"
                if request["task_name"] == DEFAULT_AGENT_TASK
                else "authoring_route_rebind"
            ),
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


def _dispatch_target(request: dict[str, Any], binding: dict[str, Any]) -> ChatCompletionTarget:
    """Resolve the same exact, frozen-capacity target for admission and dispatch."""
    source_context = {
        "source_kind": "agent_runtime_run",
        "source_id": request["run_id"],
        "run_id": request["run_id"],
    }
    with get_conn() as conn:
        resolved, dispatch_identity, qualified = _resolve_current(
            conn, str(request["task_name"]), session_id=str(request["session_id"]),
        )
        if not qualified:
            raise AgentModelGatewayError("agent_runtime_model_unqualified")
        from app.services.system_settings_service import get_effective_qwen36_thinking_mode

        if str(request['task_name']) == DEFAULT_AGENT_TASK:
            host = fetch_one(conn, 'SELECT frozen_target_json FROM agent_host_runs WHERE runtime_run_id=%s AND attempt_id=%s',
                (request['run_id'], request['attempt_id']))
            frozen = (host or {}).get('frozen_target_json') or {}
            frozen_capacity = frozen.get('model_capacity')
            if frozen_capacity:
                source_context['_runtime_capacity'] = frozen_capacity
            if hasattr(resolved, '__dataclass_fields__'):
                from dataclasses import replace
                capacity = None
                if frozen_capacity and frozen_capacity.get('O'):
                    capacity = dict(accepted_input_tokens=frozen_capacity['S'], effective_input_tokens=frozen_capacity['S'],
                        output_tokens=frozen_capacity['O'], source=frozen_capacity['capacity_source'])
                resolved = replace(resolved, model_capacity=capacity)
        thinking_mode, thinking_source = get_effective_qwen36_thinking_mode(
            conn, task_name=str(request["task_name"]),
        )
    settings = get_settings()
    target = ChatCompletionTarget(
        settings=settings,
        task_name=str(request["task_name"]),
        source_context=source_context,
        model_name=str(resolved.model_name),
        api_base=str(resolved.api_base),
        api_key=str(resolved.api_key),
        registry_mode="true",
        qwen36_thinking_mode=thinking_mode,
        qwen36_thinking_source=thinking_source,
        resolved=resolved,
        exact_route=True,
    )
    if dispatch_identity["route_fingerprint"] != str(binding["route_fingerprint"]):
        # The exact route changed after preflight but before dispatch. Do not
        # make an external provider call under a route the user did not bind.
        raise AgentModelGatewayError("agent_model_route_changed_before_dispatch")
    return target


def _admit_chat_input(request: dict[str, Any], target: ChatCompletionTarget) -> None:
    from app.llm.chat_stream import _build_payload
    from app.services.runtime_limits import admit_target_payload
    from app.services.tool_loop_budget import ToolLoopBudgetExceeded
    options = request.get("options") or {}
    payload, _ = _build_payload(
        target, messages=_openai_messages(request["context"]),
        tools=_openai_tools(request["context"]),
        temperature=options.get("temperature"), max_tokens=options.get("maxTokens"),
        parallel_tool_calls=options.get("parallelToolCalls"), tool_choice=options.get("toolChoice"),
    )
    try:
        admit_target_payload(target, payload)
    except ToolLoopBudgetExceeded as exc:
        if exc.reason != "input_cap":
            raise
        raise AgentModelGatewayError("agent_chat_input_too_large", status_code=413) from exc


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
    target = _dispatch_target(request, binding)
    options = request.get("options") or {}
    messages = _openai_messages(request["context"])
    tools = _openai_tools(request["context"])
    capture_path = _evaluation_capture_path(str(request["logical_call_id"]))
    capture: dict[str, Any] = {
        "schema_version": "agent-model-evaluation-capture/v1",
        "capture_point": "application dispatch immediately before registry transport; not raw provider HTTP bytes",
        "created_at": _iso_now(),
        "request": {
            "run_id": request["run_id"],
            "attempt_id": request["attempt_id"],
            "session_id": request["session_id"],
            "logical_call_id": request["logical_call_id"],
            "task_name": request["task_name"],
            "model_name": target.model_name,
            "provider_id": str(target.resolved.provider_id),
            "model_id": str(target.resolved.model_id),
            "config_version": int(target.resolved.config_version),
            "api_base": str(target.resolved.api_base),
            "messages": messages,
            "tools": tools,
            "temperature": options.get("temperature"),
            "max_tokens": _request_max_tokens(request),
            "parallel_tool_calls": options.get("parallelToolCalls"),
            "tool_choice": options.get("toolChoice"),
        },
        "response_events": [],
        "completed": False,
    }
    _write_evaluation_capture(capture_path, capture)
    transport_observation: dict[str, Any] | None = {} if capture_path is not None else None
    if transport_observation is not None:
        capture["transport_observation"] = transport_observation
    try:
        async for event in stream_chat_completion_to_target(
            target,
            messages=messages,
            tools=tools,
            temperature=options.get("temperature"),
            max_tokens=_request_max_tokens(request),
            parallel_tool_calls=options.get("parallelToolCalls"),
            tool_choice=options.get("toolChoice"),
            logical_call_id=request["logical_call_id"],
            emit_terminal_receipt=True,
            capture_response_shape=capture_path is not None,
            transport_observation=transport_observation,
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
                if capture_path is not None and isinstance(data.get("response_shape"), dict):
                    # Evaluation-only field distribution. It is deliberately
                    # excluded from the public model-stream receipt below.
                    capture["transport_response_shape"] = data["response_shape"]
                receipt = {
                    "schema_version": "agent-runtime.v1",
                    "logical_call_id": request["logical_call_id"],
                    "audit_call_id": data["audit_call_id"],
                    "request_hash": request_hash,
                    "provider_id": str(target.resolved.provider_id),
                    "model_id": str(target.resolved.model_id),
                    "model_name": target.model_name,
                    "config_version": int(target.resolved.config_version),
                    "task_name": request["task_name"],
                    **_binding_payload(binding),
                    "retry_index": 0,
                    "status": "cancelled" if data["stop_reason"] == "aborted" else ("failed" if data["stop_reason"] in {"error", "length"} else "succeeded"),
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
            capture["response_events"].append(payload)
            if payload["event"] == "model.terminal":
                capture["completed"] = True
            _write_evaluation_capture(capture_path, capture)
            yield payload
    except BaseException as exc:
        capture["capture_error"] = {"type": type(exc).__name__, "message": str(exc)}
        _write_evaluation_capture(capture_path, capture)
        raise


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
        expected_task_name = _session_task_name(conn, session_id=request["session_id"])
        if (
            request.get("task_name") != expected_task_name
            or (request.get("model") or {}).get("id") != expected_task_name
        ):
            raise AgentModelGatewayError("agent_runtime_model_identity_mismatch", status_code=403)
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
    if request["task_name"] == DEFAULT_AGENT_TASK and binding is not None:
        _admit_chat_input(request, _dispatch_target(request, binding))
    return {"request_hash": request_hash, "binding": binding, "route": value}
