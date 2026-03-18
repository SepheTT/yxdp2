"""Adapter: CoreMessage (DB rows) ↔ UiChatMessageResponse (AI SDK v4 Message)."""

from __future__ import annotations

import json
import uuid
from typing import Any, Optional


def core_to_ui_messages(core_messages: list[dict[str, Any]], *, artifacts_enabled: bool = False) -> list[dict[str, Any]]:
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
            tool_call_id = pending_tool_call.get("tool_call_id") or pending_tool_call.get("message_id", str(uuid.uuid4()))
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

        # Regular text message — handle artifact placeholder
        content = row.get("content", "")
        artifact_raw = row.get("artifact_json")
        if artifact_raw:
            if artifacts_enabled:
                from app.services.chat_artifact_service import restore_artifact_in_content
                content = restore_artifact_in_content(content, artifact_raw)
            else:
                # Flag off: restore as plain text (no XML tags, no iframe)
                from app.services.chat_artifact_service import restore_artifact_as_plaintext
                content = restore_artifact_as_plaintext(content, artifact_raw)
        has_artifact = bool(artifact_raw) and artifacts_enabled
        text_part = {"type": "text", "text": content}

        if ui_messages and ui_messages[-1]["role"] == role:
            # Merge into existing message
            ui_messages[-1]["parts"].append(text_part)
            ui_messages[-1]["content"] += content
            if has_artifact:
                ui_messages[-1]["hasArtifact"] = True
        else:
            msg: dict[str, Any] = {
                "id": row.get("message_id", str(uuid.uuid4())),
                "role": role,
                "content": content,
                "parts": [text_part],
                "createdAt": row.get("created_at"),
            }
            if has_artifact:
                msg["hasArtifact"] = True
            ui_messages.append(msg)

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

    pending_tool_calls: list[dict] = []

    for row in core_history:
        role = row.get("role", "user")
        content = row.get("content", "")
        msg_type = row.get("message_type", "text")

        # Always summarize artifacts in LLM history regardless of feature flag.
        # Prevents context bloat (50k→4k cap) and prompt injection via crafted content.
        artifact_raw = row.get("artifact_json")
        if artifact_raw:
            from app.services.chat_artifact_service import artifact_to_summary
            content = artifact_to_summary(content, artifact_raw)

        if msg_type == "tool_call":
            # Buffer tool_call, emit as assistant message with tool_calls
            tool_call_id = row.get("tool_call_id") or row.get("message_id", "")
            tool_name = row.get("tool_name", "unknown")
            tool_args = row.get("tool_args_json") or "{}"
            pending_tool_calls.append({
                "id": tool_call_id,
                "type": "function",
                "function": {"name": tool_name, "arguments": tool_args},
            })
            continue

        if msg_type == "tool_result":
            # Flush pending tool_calls as assistant message, then add tool result
            if pending_tool_calls:
                messages.append({
                    "role": "assistant",
                    "content": None,
                    "tool_calls": pending_tool_calls,
                })
                # Add tool result for each pending call
                tool_call_id = row.get("tool_call_id") or (
                    pending_tool_calls[-1]["id"] if pending_tool_calls else ""
                )
                pending_tool_calls = []
            else:
                tool_call_id = row.get("tool_call_id", "")

            messages.append({
                "role": "tool",
                "tool_call_id": tool_call_id,
                "content": content,
            })
            continue

        # Flush any orphaned tool_calls
        if pending_tool_calls:
            messages.append({
                "role": "assistant",
                "content": None,
                "tool_calls": pending_tool_calls,
            })
            pending_tool_calls = []

        if role in ("user", "assistant", "system"):
            msg_content = content or ""
            # Annotate historical user messages that had attachments
            has_attachments = False
            if role == "user":
                att_ids = row.get("attachment_ids_json")
                if att_ids:
                    try:
                        ids_list = json.loads(att_ids)
                        if ids_list:
                            has_attachments = True
                            msg_content += f"\n[此消息附带了 {len(ids_list)} 个文件]"
                    except (json.JSONDecodeError, TypeError):
                        pass
            # Include message if it has content or attachments
            if msg_content or has_attachments:
                messages.append({"role": role, "content": msg_content})

    if new_user_text:
        messages.append({"role": "user", "content": new_user_text})

    return messages
