"""Async streaming LLM client for chat completions with tool calling support."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Dict, List, Optional

import httpx

from app.core.config import get_settings
from app.llm.client import _chat_completions_url

logger = logging.getLogger(__name__)

_THINK_RE = re.compile(r"<think>[\s\S]*?</think>")
# Kimi-k2.5 / similar models sometimes emit internal tool-call tokens in content
_INTERNAL_TOOL_CALL_RE = re.compile(
    r"<\|tool_calls_section_begin\|>[\s\S]*?(?:<\|tool_calls_section_end\|>|$)"
)
_INTERNAL_TOOL_TAGS_RE = re.compile(
    r"<\|(?:tool_call_begin|tool_call_end|tool_call_argument_begin|tool_call_argument_end"
    r"|tool_calls_section_begin|tool_calls_section_end|tool_sep)[^>]*\|>"
)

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


def _get_safe_text(raw: str) -> str:
    """Strip completed <think>...</think> blocks, internal tool-call tokens,
    then truncate at any unclosed <think> or tool_calls tag.
    Returns only text safe to show the user."""
    cleaned = _THINK_RE.sub("", raw)
    # Strip complete internal tool-call sections
    cleaned = _INTERNAL_TOOL_CALL_RE.sub("", cleaned)
    # Strip any remaining individual internal tool tags
    cleaned = _INTERNAL_TOOL_TAGS_RE.sub("", cleaned)
    idx = cleaned.find("<think>")
    if idx != -1:
        cleaned = cleaned[:idx]
    # Truncate at unclosed internal tool-call section
    idx2 = cleaned.find("<|tool_calls_section_begin|>")
    if idx2 != -1:
        cleaned = cleaned[:idx2]
    return cleaned


async def stream_chat_completion(
    messages: List[Dict[str, Any]],
    model: Optional[str] = None,
    temperature: Optional[float] = None,
    max_tokens: int = 2000,
    tools: Optional[List[Dict[str, Any]]] = None,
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

    url = _chat_completions_url(settings.llm_api_base)
    payload: Dict[str, Any] = {
        "model": model or settings.llm_model_name,
        "messages": messages,
        "temperature": temperature if temperature is not None else settings.llm_temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    headers = {"Authorization": f"Bearer {settings.llm_api_key}"}

    # Track tool_calls being accumulated (keyed by index)
    tc_accumulators: Dict[int, _ToolCallAccumulator] = {}

    async with httpx.AsyncClient(timeout=httpx.Timeout(settings.chat_stream_timeout_seconds, connect=10.0)) as client:
        async with client.stream("POST", url, json=payload, headers=headers) as resp:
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
                        if not settings.llm_reasoning_split:
                            yield StreamEvent(type="text", data=content)
                        else:
                            raw_buffer += content
                            safe = _get_safe_text(raw_buffer)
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
            if settings.llm_reasoning_split and raw_buffer:
                safe = _get_safe_text(raw_buffer)
                if len(safe) > yielded_len:
                    yield StreamEvent(type="text", data=safe[yielded_len:])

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
