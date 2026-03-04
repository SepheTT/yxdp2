"""Adapter: CoreMessage (DB rows) ↔ UiChatMessageResponse (AI SDK v4 Message)."""

from __future__ import annotations

import json
import uuid
from typing import Any, Optional


def core_to_ui_messages(core_messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert CoreMessage DB rows to UiChatMessageResponse dicts.

    Merging rules:
    - Consecutive same-role messages merge into one UiChatMessageResponse with multiple parts.
    - tool_call + following tool_result merge into a single tool-invocation part with state="result".
    - content field = concatenation of all text parts (v4 Message required field).
    """
    ui_messages: list[dict[str, Any]] = []
    pending_tool_call: Optional[dict] = None

    for row in core_messages:
        role = row["role"]
        msg_type = row.get("message_type", "text")

        if msg_type == "tool_call":
            # Buffer tool_call, will merge with following tool_result
            pending_tool_call = row
            continue

        if msg_type == "tool_result" and pending_tool_call:
            # Merge with pending tool_call into a tool-invocation part
            tool_call_id = pending_tool_call.get("message_id", str(uuid.uuid4()))
            tool_name = pending_tool_call.get("tool_name", "unknown")
            try:
                args = json.loads(pending_tool_call.get("tool_args_json") or "{}")
            except (json.JSONDecodeError, TypeError):
                args = {}
            result_text = row.get("content", "")

            part = {
                "type": "tool-invocation",
                "toolInvocation": {
                    "toolCallId": tool_call_id,
                    "toolName": tool_name,
                    "args": args,
                    "state": "result",
                    "result": result_text,
                },
            }

            # Append to last assistant message or create new one
            if ui_messages and ui_messages[-1]["role"] == "assistant":
                ui_messages[-1]["parts"].append(part)
            else:
                ui_messages.append({
                    "id": tool_call_id,
                    "role": "assistant",
                    "content": "",
                    "parts": [part],
                    "createdAt": pending_tool_call.get("created_at"),
                })
            pending_tool_call = None
            continue

        # Flush any orphan tool_call as text
        if pending_tool_call:
            _flush_as_text(ui_messages, pending_tool_call)
            pending_tool_call = None

        # Regular text message
        text_part = {"type": "text", "text": row.get("content", "")}

        if ui_messages and ui_messages[-1]["role"] == role:
            # Merge into existing message
            ui_messages[-1]["parts"].append(text_part)
            ui_messages[-1]["content"] += row.get("content", "")
        else:
            ui_messages.append({
                "id": row.get("message_id", str(uuid.uuid4())),
                "role": role,
                "content": row.get("content", ""),
                "parts": [text_part],
                "createdAt": row.get("created_at"),
            })

    # Flush trailing tool_call
    if pending_tool_call:
        _flush_as_text(ui_messages, pending_tool_call)

    return ui_messages


def _flush_as_text(ui_messages: list[dict], row: dict) -> None:
    """Flush a buffered tool_call row as a text part (fallback)."""
    text_part = {"type": "text", "text": row.get("content", "")}
    if ui_messages and ui_messages[-1]["role"] == row["role"]:
        ui_messages[-1]["parts"].append(text_part)
        ui_messages[-1]["content"] += row.get("content", "")
    else:
        ui_messages.append({
            "id": row.get("message_id", str(uuid.uuid4())),
            "role": row["role"],
            "content": row.get("content", ""),
            "parts": [text_part],
            "createdAt": row.get("created_at"),
        })


def build_core_messages_for_llm(
    system_prompt: str,
    core_history: list[dict[str, Any]],
    new_user_text: str,
) -> list[dict[str, str]]:
    """Build OpenAI-compatible messages[] for LLM call."""
    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})

    for row in core_history:
        role = row.get("role", "user")
        content = row.get("content", "")
        if role in ("user", "assistant", "system") and content:
            messages.append({"role": role, "content": content})

    if new_user_text:
        messages.append({"role": "user", "content": new_user_text})

    return messages
