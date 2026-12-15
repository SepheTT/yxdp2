"""Async OpenAI-compatible streaming with an exact-route Agent Gateway mode."""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any, AsyncGenerator, Dict, List, Optional

import httpx
from app.llm.usage import cached_prompt_tokens

from app.llm.provider_quota import CHAT_WAIT_SECONDS, circuit, provider_identity, check_response, quota_code, ProviderQuotaExhausted, wait_blocked

from app.core.config import get_settings
from app.llm.output_sanitizer import sanitize_llm_text
from app.llm.request_options import apply_llm_request_options, qwen36_thinking_metadata
from app.llm.chat_messages import normalize_chat_messages
from app.llm.registry_runtime import (
    AuditWriteFailed,
    ChatCompletionTarget,
    new_logical_call_id,
    record_chat_completion_attempt,
    request_hash,
    resolve_chat_completion_target,
    resolve_exact_chat_completion_target,
)

_MOCK_TEXT = "这是一条模拟回复。系统当前处于 Mock 模式，实际 LLM 未被调用。如需真实响应，请关闭 LLM_MOCK_MODE。"
_CONTEXT_MARKERS = (
    "context length",
    "context window",
    "maximum context",
    "too many tokens",
    "input is too long",
    "prompt is too long",
    "max context",
)
_CONTEXT_FINISH_REASONS = frozenset({
    "context_length",
    "context_length_exceeded",
    "context_window_exceeded",
    "input_too_long",
    "prompt_too_long",
})


@dataclass
class StreamEvent:
    type: str
    data: Any = None


@dataclass
class _ToolCallAccumulator:
    id: str = ""
    name: str = ""
    arguments: str = ""
    started: bool = False


class StreamProtocolError(RuntimeError):
    pass


def _get_safe_text(raw: str, *, strip_think: bool = True) -> str:
    return sanitize_llm_text(raw, strip_think=strip_think)


def _usage(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    result: dict[str, Any] = {}
    for source, target in (
        ("prompt_tokens", "prompt_tokens"),
        ("completion_tokens", "completion_tokens"),
        ("total_tokens", "total_tokens"),
    ):
        value = raw.get(source)
        if isinstance(value, int) and value >= 0:
            result[target] = value
    cached = cached_prompt_tokens(raw)
    if cached is not None:
        result["prompt_tokens_details"] = {"cached_tokens": cached}
    return result


def _count_response_field(shape: dict[str, Any], field: str, value: Any) -> None:
    """Opt-in diagnostics only. Never make previously ignored fields fatal."""
    if value is None:
        return
    if not isinstance(value, str):
        shape["unexpected_field_shapes"] += 1
        return
    shape[field + "_chunks"] += 1
    try:
        size = len(value.encode("utf-8"))
    except UnicodeError:
        # JSON permits escaped lone surrogates. They are not valid UTF-8;
        # do not normalize them or pretend their byte length was measured.
        shape["uncountable_string_fields"] += 1
        return
    shape[field + "_utf8_bytes"] += size


def _observe_fields(shape: dict[str, Any], location: str, value: Any) -> None:
    """Record decoded field shape before sanitization; never keep field text."""
    if not isinstance(value, dict):
        return
    for key, item in value.items():
        path = location + "." + key
        try:
            path.encode("utf-8")
        except UnicodeError:
            path = ascii(path)
            if path not in shape["unmeasurable_paths"]:
                shape["unmeasurable_paths"].append(path)
        entry = shape["fields"].setdefault(path, {"chunks": 0, "utf8_bytes": 0, "types": []})
        entry["chunks"] += 1
        kind = type(item).__name__
        if kind not in entry["types"]:
            entry["types"].append(kind)
        try:
            size = len(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            if entry["utf8_bytes"] is not None:
                entry["utf8_bytes"] += size
        except (UnicodeError, TypeError, ValueError):
            entry["utf8_bytes"] = None
            if path not in shape["unmeasurable_paths"]:
                shape["unmeasurable_paths"].append(path)


def _tool_observation(accumulators: dict[int, _ToolCallAccumulator]) -> list[dict[str, Any]]:
    result = []
    for index, item in accumulators.items():
        try:
            parsed = json.loads(item.arguments)
            status = "object" if isinstance(parsed, dict) else "non_object"
        except (ValueError, TypeError):
            status = "invalid_or_incomplete"
        result.append({"index": index, "id": item.id, "name": item.name,
                       "arguments": item.arguments, "json_status": status, "started": item.started})
    return result


def _context_overflow(error: BaseException) -> bool:
    parts = [str(error)]
    if isinstance(error, httpx.HTTPStatusError) and error.response is not None:
        try:
            parts.append(error.response.text)
        except Exception:
            pass
    text = " ".join(parts).lower().replace("_", " ").replace("-", " ")
    return any(marker in text for marker in _CONTEXT_MARKERS)


def _stop_reason(finish_reason: str | None, error: BaseException | None) -> tuple[str, str | None]:
    if error is not None:
        if isinstance(error, ProviderQuotaExhausted): return "error", error.code
        if _context_overflow(error):
            return "error", "agent_context_overflow_v1"
        return "error", "agent_model_stream_error"
    if finish_reason in {"tool_calls", "tool_use"}:
        return "toolUse", None
    if finish_reason in _CONTEXT_FINISH_REASONS:
        return "error", "agent_context_overflow_v1"
    if finish_reason == "length":
        return "length", None
    if finish_reason in {None, "stop"}:
        return "stop", None
    return "error", "agent_model_stream_error"


def _build_payload(
    target: ChatCompletionTarget,
    *,
    messages: List[Dict[str, Any]],
    temperature: Optional[float],
    max_tokens: int,
    tools: Optional[List[Dict[str, Any]]],
    parallel_tool_calls: Optional[bool] = None,
    tool_choice: Optional[str] = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    settings = target.settings
    payload: dict[str, Any] = {
        "model": target.model_name,
        "messages": normalize_chat_messages(messages),
        "temperature": temperature if temperature is not None else settings.llm_temperature,
        "max_tokens": max_tokens,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = tool_choice or "auto"
        if parallel_tool_calls is not None:
            payload["parallel_tool_calls"] = bool(parallel_tool_calls)
    apply_llm_request_options(
        payload,
        model_name=target.model_name,
        qwen36_thinking_mode=target.qwen36_thinking_mode,
        reasoning_split=settings.llm_reasoning_split,
        legacy_enable_thinking=getattr(settings, "llm_enable_thinking", False),
    )
    metadata = {
        "temperature": payload.get("temperature"),
        "qwen36_thinking_mode": target.qwen36_thinking_mode,
        "qwen36_thinking_source": target.qwen36_thinking_source,
        **qwen36_thinking_metadata(
            model_name=target.model_name,
            qwen36_thinking_mode=target.qwen36_thinking_mode,
            qwen36_thinking_source=target.qwen36_thinking_source,
        ),
    }
    return payload, metadata


async def stream_chat_completion_to_target(
    target: ChatCompletionTarget,
    *,
    messages: List[Dict[str, Any]],
    temperature: Optional[float] = None,
    max_tokens: int = 2000,
    tools: Optional[List[Dict[str, Any]]] = None,
    parallel_tool_calls: Optional[bool] = None,
    tool_choice: Optional[str] = None,
    logical_call_id: str | None = None,
    emit_terminal_receipt: bool = False,
    capture_response_shape: bool = False,
    transport_observation: dict[str, Any] | None = None,
) -> AsyncGenerator[StreamEvent, None]:
    """Stream one already-resolved target. This function never resolves or retries."""

    payload, generation_params = _build_payload(
        target,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        tools=tools,
        parallel_tool_calls=parallel_tool_calls,
        tool_choice=tool_choice,
    )
    from app.services.runtime_limits import admit_target_payload
    generation_params["runtime_capacity"] = admit_target_payload(target, payload)
    from app.services.material_blocks.run_budget import ACTIVE, BudgetExceeded
    material_budget = ACTIVE.get()
    reserved = material_budget.reserve(payload, outer=False) if material_budget else None
    from app.services.runtime_limits import reserve_pool, record_pool_usage
    pool_reservation = reserve_pool(target, payload,
        tokens=generation_params["runtime_capacity"]['input_estimate']['estimated_prompt_tokens'])
    headers = {"Authorization": f"Bearer {target.api_key}"} if target.api_key else {}
    call_id = logical_call_id or new_logical_call_id()
    req_hash = request_hash(payload)
    status_code: int | None = None
    started = time.monotonic()
    response_headers_ms: int | None = None
    first_data_ms: int | None = None
    data_chunks = 0
    upstream_request_id: str | None = None
    finish_reason: str | None = None
    usage: dict[str, Any] = {}
    accumulators: dict[int, _ToolCallAccumulator] = {}
    terminal_error: BaseException | None = None
    stream_error: BaseException | None = None
    tool_parse_error: BaseException | None = None
    reasoning_tokens: int | None = None
    audit_call_id: str | None = None
    shape = ({
        "schema_version": "decoded-stream-response-shape/v2",
        "parsed_sse_chunks": 0,
        "content_chunks": 0, "content_utf8_bytes": 0,
        "reasoning_content_chunks": 0, "reasoning_content_utf8_bytes": 0,
        "tool_arguments_chunks": 0, "tool_arguments_utf8_bytes": 0,
        "unexpected_field_shapes": 0, "uncountable_string_fields": 0,
        "scope": "parsed delta field counters, not raw HTTP bytes or reasoning text",
        "fields": {}, "unmeasurable_paths": [], "reasoning_usage_tokens": None,
    } if capture_response_shape else None)
    raw_buffer = ""
    saw_done = False
    probe_token = None

    def finish_observation(error: BaseException | None) -> None:
        # Keep provider termination separate from transport and tool parsing.
        # This compact audit survives even when optional diagnostics are off.
        generation_params["stream_outcome"] = {
            "provider_finish_reason": finish_reason,
            "saw_done": saw_done,
            "stream_error_type": type(stream_error).__name__ if stream_error is not None else None,
            "tool_parse_error_type": type(tool_parse_error).__name__ if tool_parse_error is not None else None,
            "reasoning_tokens": reasoning_tokens,
            "response_headers_ms": response_headers_ms,
            "first_data_ms": first_data_ms,
            "data_chunks": data_chunks,
            "upstream_request_id": upstream_request_id,
            "transport_stage": "before_response_headers" if response_headers_ms is None else "before_first_data" if first_data_ms is None else "streaming",
        }
        if shape is None:
            return
        shape.update({"provider_finish_reason": finish_reason, "saw_done": saw_done,
                      "stream_completed": error is None,
                      "exit_kind": type(error).__name__ if error is not None else "completed",
                      "standard_tool_calls": _tool_observation(accumulators)})
        try:
            shape["content_before_sanitizer_utf8_bytes"] = len(raw_buffer.encode("utf-8"))
            shape["content_after_sanitizer_utf8_bytes"] = len(_get_safe_text(
                raw_buffer, strip_think=target.settings.llm_reasoning_split).encode("utf-8"))
        except UnicodeError:
            shape["uncountable_string_fields"] += 1
        complete = error is None and shape["unexpected_field_shapes"] == 0 and shape["uncountable_string_fields"] == 0 and not shape["unmeasurable_paths"]
        shape["observation_complete"] = complete
        shape["measurement_complete"] = complete
        if transport_observation is not None:
            transport_observation["response_shape"] = shape

    try:
        breaker = circuit(target.settings)
        provider = provider_identity(target.resolved, target.api_base)
        wait_budget = 0 if wait_blocked() else CHAT_WAIT_SECONDS
        if material_budget:
            wait_budget = min(wait_budget, material_budget.remaining())
        probe_token = await breaker.wait_or_admit_async(provider, wait_budget)
        timeout = httpx.Timeout(target.settings.chat_stream_timeout_seconds, connect=10.0)
        if material_budget:
            try:
                remaining = material_budget.remaining()
            except BudgetExceeded as exc:
                raise httpx.ReadTimeout('llm_call_deadline') from exc
            if remaining <= 0:
                raise httpx.ReadTimeout('llm_call_deadline')
            timeout = httpx.Timeout(min(target.settings.chat_stream_timeout_seconds, remaining), connect=min(10.0, remaining))
        async with httpx.AsyncClient(timeout=timeout) as client:
            if shape is not None and transport_observation is not None:
                # This is the final transport JSON object after request_options.
                # No headers, credentials, reasoning text or new request is added.
                transport_observation["request"] = {
                    "capture_point": "final JSON argument immediately before HTTP client.stream; not wire bytes",
                    "payload_hash": req_hash,
                    "keys": sorted(payload),
                    "parameters": {key: payload[key] for key in (
                        "model", "temperature", "max_tokens", "stream", "stream_options",
                        "parallel_tool_calls", "tool_choice", "enable_thinking", "thinking", "reasoning_effort",
                    ) if key in payload},
                    "messages_hash": request_hash({"messages": payload["messages"]}),
                    "tools_hash": request_hash({"tools": payload.get("tools")}),
                    "payload_json_utf8_bytes": len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")),
                }
            async with client.stream("POST", target.url, json=payload, headers=headers) as response:
                status_code = response.status_code
                response_headers_ms = int((time.monotonic() - started) * 1000)
                if status_code < 400 and probe_token is not None:
                    token, probe_token = probe_token, None
                    await asyncio.shield(asyncio.to_thread(breaker.success, provider, token))
                request_id = getattr(response, "headers", {}).get("x-request-id", "")
                if request_id and len(request_id) <= 128 and all(ch.isalnum() or ch in "-_.:" for ch in request_id):
                    upstream_request_id = request_id
                if status_code >= 400:
                    # Streaming responses have no .text until read. Preserve
                    # the actual provider rejection for the existing bounded
                    # audit preview and context-overflow classification.
                    await response.aread()
                    await asyncio.to_thread(check_response, response, breaker, provider)
                response.raise_for_status()
                raw_buffer = ""
                yielded_len = 0
                saw_done = False
                async for line in response.aiter_lines():
                    if not line or line.startswith(":") or line.startswith("event:"):
                        continue
                    if not line.startswith("data: "):
                        raise StreamProtocolError("agent_model_stream_unknown_sse_line")
                    if first_data_ms is None:
                        first_data_ms = int((time.monotonic() - started) * 1000)
                    data_chunks += 1
                    data = line[6:].strip()
                    if data == "[DONE]":
                        saw_done = True
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError as exc:
                        raise StreamProtocolError("agent_model_stream_malformed_json") from exc
                    if not isinstance(chunk, dict):
                        raise StreamProtocolError("agent_model_stream_chunk_not_object")
                    raw_usage = chunk.get("usage")
                    details = raw_usage.get("completion_tokens_details") if isinstance(raw_usage, dict) else None
                    reported_reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else None
                    if type(reported_reasoning) is int and reported_reasoning >= 0:
                        reasoning_tokens = reported_reasoning
                    if shape is not None:
                        shape["parsed_sse_chunks"] += 1
                        _observe_fields(shape, "chunk", chunk)
                        raw_usage = chunk.get("usage")
                        if isinstance(raw_usage, dict):
                            _observe_fields(shape, "usage", raw_usage)
                            details = raw_usage.get("completion_tokens_details")
                            if isinstance(details, dict) and isinstance(details.get("reasoning_tokens"), int):
                                shape["reasoning_usage_tokens"] = details["reasoning_tokens"]
                    if chunk.get("error") is not None:
                        code = quota_code(chunk)
                        if code:
                            await asyncio.to_thread(breaker.trip, provider, code)
                            raise ProviderQuotaExhausted(code, status_code)
                        # Classify context overflow in memory, then discard the
                        # provider message: SSE errors can echo patient input.
                        observed = StreamProtocolError(json.dumps(chunk["error"], ensure_ascii=False)[:500])
                        if _context_overflow(observed):
                            raise StreamProtocolError("context length exceeded")
                        raise StreamProtocolError("agent_model_provider_error")
                    usage.update(_usage(chunk.get("usage")))
                    choices = chunk.get("choices", [])
                    if not isinstance(choices, list):
                        raise StreamProtocolError("agent_model_stream_choices_invalid")
                    if not choices:
                        continue
                    choice = choices[0]
                    if not isinstance(choice, dict):
                        raise StreamProtocolError("agent_model_stream_choice_invalid")
                    if shape is not None:
                        _observe_fields(shape, "choice", choice)
                        _observe_fields(shape, "delta", choice.get("delta"))
                        _observe_fields(shape, "message", choice.get("message"))
                    if choice.get("finish_reason") is not None:
                        finish_reason = str(choice["finish_reason"])
                    delta = choice.get("delta", {})
                    if not isinstance(delta, dict):
                        raise StreamProtocolError("agent_model_stream_delta_invalid")
                    if shape is not None:
                        _count_response_field(shape, "content", delta.get("content"))
                        _count_response_field(shape, "reasoning_content", delta.get("reasoning_content"))
                    content = delta.get("content")
                    if content is not None and not isinstance(content, str):
                        raise StreamProtocolError("agent_model_stream_content_invalid")
                    if content:
                        raw_buffer += content
                        safe = _get_safe_text(raw_buffer, strip_think=target.settings.llm_reasoning_split)
                        if len(safe) > yielded_len:
                            yield StreamEvent("text", safe[yielded_len:])
                            yielded_len = len(safe)
                    tool_calls = delta.get("tool_calls")
                    if tool_calls is not None and not isinstance(tool_calls, list):
                        raise StreamProtocolError("agent_model_stream_tool_calls_invalid")
                    for tool_delta in tool_calls or []:
                        if not isinstance(tool_delta, dict):
                            raise StreamProtocolError("agent_model_stream_tool_call_invalid")
                        index = tool_delta.get("index", 0)
                        if not isinstance(index, int) or index < 0:
                            raise StreamProtocolError("agent_model_stream_tool_index_invalid")
                        accumulator = accumulators.setdefault(index, _ToolCallAccumulator())
                        tool_id = tool_delta.get("id")
                        function = tool_delta.get("function") or {}
                        if not isinstance(function, dict):
                            raise StreamProtocolError("agent_model_stream_tool_function_invalid")
                        if tool_id:
                            accumulator.id = str(tool_id)
                        if function.get("name"):
                            accumulator.name = str(function["name"])
                        if accumulator.id and accumulator.name and not accumulator.started:
                            accumulator.started = True
                            yield StreamEvent("tool_call_start", {"id": accumulator.id, "name": accumulator.name})
                        arguments = function.get("arguments", "")
                        if shape is not None:
                            _count_response_field(shape, "tool_arguments", function.get("arguments"))
                        if not isinstance(arguments, str):
                            raise StreamProtocolError("agent_model_stream_tool_arguments_invalid")
                        if arguments:
                            accumulator.arguments += arguments
                            if accumulator.started:
                                yield StreamEvent("tool_call_delta", {"id": accumulator.id, "delta": arguments})
                if raw_buffer:
                    safe = _get_safe_text(raw_buffer, strip_think=target.settings.llm_reasoning_split)
                    if len(safe) > yielded_len:
                        yield StreamEvent("text", safe[yielded_len:])
                if not saw_done and finish_reason is None:
                    raise StreamProtocolError("agent_model_stream_missing_terminal")
    except (GeneratorExit, asyncio.CancelledError) as exc:
        if probe_token is not None:
            token, probe_token = probe_token, None
            await asyncio.shield(asyncio.to_thread(breaker.release_probe, provider, token))
        stream_error = exc
        finish_observation(exc)
        try:
            record_chat_completion_attempt(
                target,
                logical_call_id=call_id,
                retry_index=0,
                request_hash_value=req_hash,
                status_code=status_code,
                elapsed_ms=int((time.monotonic() - started) * 1000),
                usage=usage,
                error=exc,
                generation_params=generation_params,
            )
        finally:
            raise
    except AuditWriteFailed as exc:
        finish_observation(exc)
        raise
    except Exception as exc:
        terminal_error = exc
    finally:
        if probe_token is not None:
            await asyncio.shield(asyncio.to_thread(breaker.release_probe, provider, probe_token))

    if terminal_error is None and finish_reason in _CONTEXT_FINISH_REASONS:
        terminal_error = StreamProtocolError(f"context length exceeded:{finish_reason}")
    elif terminal_error is None and finish_reason not in {None, "stop", "tool_calls", "tool_use", "length"}:
        terminal_error = StreamProtocolError(f"agent_model_stream_finish_reason_unknown:{finish_reason}")
    stream_error = terminal_error

    completed_tool_calls: list[dict[str, Any]] = []
    if terminal_error is None:
        try:
            for accumulator in accumulators.values():
                if not accumulator.id or not accumulator.name:
                    raise StreamProtocolError("agent_model_stream_incomplete_tool_call")
                arguments = json.loads(accumulator.arguments) if accumulator.arguments else {}
                if not isinstance(arguments, dict):
                    raise StreamProtocolError("agent_model_stream_tool_arguments_not_object")
                completed_tool_calls.append({"id": accumulator.id, "name": accumulator.name, "args": arguments})
        except Exception as exc:
            tool_parse_error = exc
            terminal_error = exc

    # A partial JSON document is a consequence of provider length, not a
    # replacement for it. Real stream errors still take precedence and both
    # facts remain in the audit. Never complete a tool from a length response.
    stop_reason, error_code = _stop_reason(
        finish_reason, stream_error if finish_reason == "length" else terminal_error,
    )
    elapsed_ms = int((time.monotonic() - started) * 1000)
    finish_observation(terminal_error)
    if stop_reason == "length" and terminal_error is None:
        terminal_error = StreamProtocolError("agent_model_output_truncated")
    if material_budget:
        material_budget.reconcile(reserved, usage)
    record_pool_usage(pool_reservation, usage)
    audit_call_id = record_chat_completion_attempt(
        target,
        logical_call_id=call_id,
        retry_index=0,
        request_hash_value=req_hash,
        status_code=status_code,
        elapsed_ms=elapsed_ms,
        usage=usage,
        error=terminal_error if isinstance(terminal_error, Exception) else None,
        generation_params=generation_params,
    )

    if terminal_error is None:
        for tool_call in completed_tool_calls:
            yield StreamEvent("tool_call_done", tool_call)

    if isinstance(terminal_error, ProviderQuotaExhausted):
        raise terminal_error
    if emit_terminal_receipt:
        if not audit_call_id:
            raise AuditWriteFailed("agent runtime model audit receipt missing")
        yield StreamEvent(
            "terminal_receipt",
            {
                "logical_call_id": call_id,
                "audit_call_id": audit_call_id,
                "request_hash": req_hash,
                "stop_reason": stop_reason,
                "error_code": error_code,
                "usage": usage,
                "elapsed_ms": elapsed_ms,
                **({"response_shape": shape} if shape is not None else {}),
            },
        )
        return
    if terminal_error is not None:
        raise terminal_error


async def stream_chat_completion_exact(
    *,
    messages: List[Dict[str, Any]],
    task_name: str,
    source_context: Dict[str, Any],
    temperature: Optional[float] = None,
    max_tokens: int = 2000,
    tools: Optional[List[Dict[str, Any]]] = None,
    logical_call_id: str | None = None,
) -> AsyncGenerator[StreamEvent, None]:
    target = resolve_exact_chat_completion_target(task_name=task_name, source_context=source_context)
    async for event in stream_chat_completion_to_target(
        target,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        tools=tools,
        logical_call_id=logical_call_id,
        emit_terminal_receipt=True,
    ):
        yield event


async def stream_chat_completion(
    messages: List[Dict[str, Any]],
    model: Optional[str] = None,
    temperature: Optional[float] = None,
    max_tokens: int = 2000,
    tools: Optional[List[Dict[str, Any]]] = None,
    task_name: str = "chat",
    source_context: Optional[Dict[str, Any]] = None,
) -> AsyncGenerator[StreamEvent, None]:
    settings = get_settings()
    if settings.llm_mock_mode or not settings.llm_enabled:
        for char in _MOCK_TEXT:
            yield StreamEvent("text", char)
            await asyncio.sleep(0.02)
        return
    target = resolve_chat_completion_target(
        task_name=task_name,
        model_override=model,
        source_context=source_context,
        settings=settings,
    )
    async for event in stream_chat_completion_to_target(
        target,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
        tools=tools,
    ):
        yield event
