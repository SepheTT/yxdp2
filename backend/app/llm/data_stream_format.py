"""AI SDK v4 Data Stream Protocol helpers.

Format: each line is `TYPE_CODE:JSON_VALUE\n`
  0: text delta
  2: data part (custom data)
  d: finish signal

Header: x-vercel-ai-data-stream: v1
"""

from __future__ import annotations

import json


def format_text_delta(text: str) -> str:
    return f"0:{json.dumps(text)}\n"


def format_data_part(data: list[dict]) -> str:
    return f"2:{json.dumps(data)}\n"


def format_finish(
    finish_reason: str = "stop",
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
) -> str:
    payload = {
        "finishReason": finish_reason,
        "usage": {"promptTokens": prompt_tokens, "completionTokens": completion_tokens},
    }
    return f"d:{json.dumps(payload)}\n"


def data_stream_headers() -> dict[str, str]:
    return {
        "Content-Type": "text/plain; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
        "Connection": "keep-alive",
        "x-vercel-ai-data-stream": "v1",
    }
