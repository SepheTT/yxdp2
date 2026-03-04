"""Async streaming LLM client for chat completions."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import AsyncGenerator, Optional

import httpx

from app.core.config import get_settings
from app.llm.client import _chat_completions_url

logger = logging.getLogger(__name__)

_THINK_RE = re.compile(r"<think>[\s\S]*?</think>")

_MOCK_TEXT = "这是一条模拟回复。系统当前处于 Mock 模式，实际 LLM 未被调用。如需真实响应，请关闭 LLM_MOCK_MODE。"


def _get_safe_text(raw: str) -> str:
    """Strip completed <think>...</think> blocks, then truncate at any
    unclosed <think> tag.  Returns only text safe to show the user."""
    cleaned = _THINK_RE.sub("", raw)
    # If an unclosed <think> remains in cleaned, truncate there.
    idx = cleaned.find("<think>")
    if idx != -1:
        cleaned = cleaned[:idx]
    return cleaned


async def stream_chat_completion(
    messages: list[dict],
    model: Optional[str] = None,
    temperature: Optional[float] = None,
    max_tokens: int = 2000,
) -> AsyncGenerator[str, None]:
    """Stream chat completion tokens from OpenAI-compatible API.

    In mock mode, yields mock text character by character.
    """
    settings = get_settings()

    if settings.llm_mock_mode or not settings.llm_enabled:
        for char in _MOCK_TEXT:
            yield char
            await asyncio.sleep(0.02)
        return

    url = _chat_completions_url(settings.llm_api_base)
    payload = {
        "model": model or settings.llm_model_name,
        "messages": messages,
        "temperature": temperature if temperature is not None else settings.llm_temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }
    headers = {"Authorization": f"Bearer {settings.llm_api_key}"}

    async with httpx.AsyncClient(timeout=httpx.Timeout(settings.chat_stream_timeout_seconds, connect=10.0)) as client:
        async with client.stream("POST", url, json=payload, headers=headers) as resp:
            resp.raise_for_status()
            # For reasoning_split: accumulate full text, strip <think> blocks,
            # and only yield the delta of the cleaned text.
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
                    delta = chunk.get("choices", [{}])[0].get("delta", {})
                    content = delta.get("content")
                    if not content:
                        continue

                    if not settings.llm_reasoning_split:
                        yield content
                        continue

                    # Reasoning split mode: strip <think>...</think> and
                    # yield only the new portion of safe-to-output text.
                    raw_buffer += content
                    safe = _get_safe_text(raw_buffer)

                    if len(safe) > yielded_len:
                        delta_text = safe[yielded_len:]
                        yielded_len = len(safe)
                        yield delta_text

                except (json.JSONDecodeError, IndexError, KeyError):
                    continue

            # Flush any remaining safe text after stream ends
            if settings.llm_reasoning_split and raw_buffer:
                safe = _get_safe_text(raw_buffer)
                if len(safe) > yielded_len:
                    yield safe[yielded_len:]
