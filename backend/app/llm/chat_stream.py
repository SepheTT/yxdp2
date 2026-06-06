"""Async streaming LLM client for chat completions with tool calling support."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, AsyncGenerator, Dict, List, Optional

import httpx

from app.core.config import get_settings
from app.llm.output_sanitizer import sanitize_llm_text
from app.llm.request_options import apply_llm_request_options, qwen36_thinking_metadata
from app.llm.registry_runtime import (
    AuditWriteFailed,
    new_logical_call_id,
    record_chat_completion_attempt,
    request_hash,
    resolve_chat_completion_target,
)

logger = logging.getLogger(__name__)

_MOCK_TEXT = "这是一条模拟回复。系统当前处于 Mock 模式，实际 LLM 未被调用。如需真实响应，请关闭 LLM_MOCK_MODE。"


@dataclass
class StreamEvent:
    """Event yielded by stream_chat_completion."""
    type: str  # "text" | "tool_call_start" | "tool_call_delta" | "tool_call_done"
    data: Any = None


@dataclass
class _ToolCallAccumulator:
    """Accumulates incremental tool_call deltas from the SSE stream."""
    id: str = ""
    name: str = ""
    arguments: str = ""
    started: bool = False


def _get_safe_text(raw: str, *, strip_think: bool = True) -> str:
    """Return only text safe to show the user from a streaming raw buffer."""
    return sanitize_llm_text(raw, strip_think=strip_think)


async def stream_chat_completion(
    messages: List[Dict[str, Any]],
    model: Optional[str] = None,
    temperature: Optional[float] = None,
    max_tokens: int = 2000,
    tools: Optional[List[Dict[str, Any]]] = None,
    task_name: str = "chat",
    source_context: Optional[Dict[str, Any]] = None,
) -> AsyncGenerator[StreamEvent, None]:
    """Stream chat completion from OpenAI-compatible API.

    Yields StreamEvent objects:
    - type="text": data is a text token string
    - type="tool_call_start": data is {"id": str, "name": str}
    - type="tool_call_delta": data is {"id": str, "delta": str}
    - type="tool_call_done": data is {"id": str, "name": str, "args": dict}

    In mock mode, yields text events character by character.
    """
    settings = get_settings()

    if settings.llm_mock_mode or not settings.llm_enabled:
        for char in _MOCK_TEXT:
            yield StreamEvent(type="text", data=char)
            await asyncio.sleep(0.02)
        return

    target = resolve_chat_completion_target(
        task_name=task_name,
        model_override=model,
        source_context=source_context,
        settings=settings,
    )
    payload: Dict[str, Any] = {
        "model": target.model_name,
        "messages": messages,
        "temperature": temperature if temperature is not None else settings.llm_temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    apply_llm_request_options(
        payload,
        model_name=target.model_name,
        qwen36_thinking_mode=target.qwen36_thinking_mode,
        reasoning_split=settings.llm_reasoning_split,
        legacy_enable_thinking=getattr(settings, "llm_enable_thinking", False),
    )
    generation_params = {
        "temperature": payload.get("temperature"),
        "qwen36_thinking_mode": target.qwen36_thinking_mode,
        "qwen36_thinking_source": target.qwen36_thinking_source,
        **qwen36_thinking_metadata(
            model_name=target.model_name,
            qwen36_thinking_mode=target.qwen36_thinking_mode,
            qwen36_thinking_source=target.qwen36_thinking_source,
        ),
    }

    headers = {"Authorization": f"Bearer {target.api_key}"} if target.api_key else {}
    logical_call_id = new_logical_call_id()
    req_hash = request_hash(payload)
    status_code: int | None = None
    started = time.monotonic()

    # Track tool_calls being accumulated (keyed by index)
    tc_accumulators: Dict[int, _ToolCallAccumulator] = {}

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(settings.chat_stream_timeout_seconds, connect=10.0)) as client:
            async with client.stream("POST", target.url, json=payload, headers=headers) as resp:
                status_code = resp.status_code
                resp.raise_for_status()

                raw_buffer = ""
                yielded_len = 0

                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = line[6:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                        choice = chunk.get("choices", [{}])[0]
                        delta = choice.get("delta", {})

                        # --- Text content ---
                        content = delta.get("content")
                        if content:
                            raw_buffer += content
                            safe = _get_safe_text(
                                raw_buffer,
                                strip_think=settings.llm_reasoning_split,
                            )
                            if len(safe) > yielded_len:
                                delta_text = safe[yielded_len:]
                                yielded_len = len(safe)
                                yield StreamEvent(type="text", data=delta_text)

                        # --- Tool calls ---
                        tool_calls = delta.get("tool_calls")
                        if tool_calls:
                            for tc_delta in tool_calls:
                                idx = tc_delta.get("index", 0)
                                if idx not in tc_accumulators:
                                    tc_accumulators[idx] = _ToolCallAccumulator()
                                acc = tc_accumulators[idx]

                                # First chunk: has id and function.name
                                tc_id = tc_delta.get("id")
                                if tc_id:
                                    acc.id = tc_id
                                func = tc_delta.get("function", {})
                                if func.get("name"):
                                    acc.name = func["name"]

                                # Emit start event on first encounter
                                if acc.id and acc.name and not acc.started:
                                    acc.started = True
                                    yield StreamEvent(
                                        type="tool_call_start",
                                        data={"id": acc.id, "name": acc.name},
                                    )

                                # Accumulate arguments
                                args_delta = func.get("arguments", "")
                                if args_delta:
                                    acc.arguments += args_delta
                                    if acc.started:
                                        yield StreamEvent(
                                            type="tool_call_delta",
                                            data={"id": acc.id, "delta": args_delta},
                                        )

                    except (json.JSONDecodeError, IndexError, KeyError):
                        continue

                # Flush remaining safe text
                if raw_buffer:
                    safe = _get_safe_text(
                        raw_buffer,
                        strip_think=settings.llm_reasoning_split,
                    )
                    if len(safe) > yielded_len:
                        yield StreamEvent(type="text", data=safe[yielded_len:])
        record_chat_completion_attempt(
            target,
            logical_call_id=logical_call_id,
            retry_index=0,
            request_hash_value=req_hash,
            status_code=status_code,
            elapsed_ms=int((time.monotonic() - started) * 1000),
            usage={},
            error=None,
            generation_params=generation_params,
        )
    except AuditWriteFailed:
        raise
    except Exception as exc:
        record_chat_completion_attempt(
            target,
            logical_call_id=logical_call_id,
            retry_index=0,
            request_hash_value=req_hash,
            status_code=status_code,
            elapsed_ms=int((time.monotonic() - started) * 1000),
            usage={},
            error=exc,
            generation_params=generation_params,
        )
        raise

    # Emit tool_call_done for all accumulated tool calls
    for acc in tc_accumulators.values():
        if acc.id and acc.name:
            try:
                args_dict = json.loads(acc.arguments) if acc.arguments else {}
            except json.JSONDecodeError:
                args_dict = {"_raw": acc.arguments}
            yield StreamEvent(
                type="tool_call_done",
                data={"id": acc.id, "name": acc.name, "args": args_dict},
            )
