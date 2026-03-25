"""Adapter: CoreMessage (DB rows) ↔ UiChatMessageResponse (AI SDK v4 Message)."""

from __future__ import annotations

import json
import uuid
from typing import Any, Optional

from app.llm.output_sanitizer import sanitize_llm_text, strip_internal_tool_markup


def _sanitize_display_text(role: str, content: str) -> str:
    if role != "assistant":
        return content
    return sanitize_llm_text(content, strip_think=True)


def _sanitize_tool_payload_text(content: str) -> str:
    return strip_internal_tool_markup(content)


def core_to_ui_messages(core_messages: list[dict[str, Any]], *, artifacts_enabled: bool = False) -> list[dict[str, Any]]:
    """Convert CoreMessage DB rows to UiChatMessageResponse dicts.

    Merging rules:
    - tool_call + tool_result are matched by tool_call_id (not by adjacency)
    - Matched pairs become a single tool-invocation part with state="result"
    - Unmatched tool_calls become pending tool-invocation with state="call"
    - Unmatched tool_results are rendered as text (graceful degradation)
    - Consecutive same-role text messages merge into one UiChatMessageResponse
    """
    # Build lookup: tool_call_id → tool_result row (for non-adjacent matching)
    result_by_tcid: dict[str, dict] = {}
    matched_result_ids: set[str] = set()
    for row in core_messages:
        if row.get("message_type") == "tool_result" and row.get("tool_call_id"):
            result_by_tcid[row["tool_call_id"]] = row

    # Also build adjacency index for legacy data (no tool_call_id)
    # Map index of tool_call → index of next tool_result (if adjacent)
    adjacent_result: dict[int, int] = {}
    for i, row in enumerate(core_messages):
        if row.get("message_type") == "tool_call" and not row.get("tool_call_id"):
            if i + 1 < len(core_messages) and core_messages[i + 1].get("message_type") == "tool_result":
                adjacent_result[i] = i + 1

    ui_messages: list[dict[str, Any]] = []

    for idx, row in enumerate(core_messages):
        role = row["role"]
        msg_type = row.get("message_type", "text")

        if msg_type == "tool_call":
            tool_call_id = row.get("tool_call_id") or row.get("message_id", str(uuid.uuid4()))
            tool_name = row.get("tool_name", "unknown")
            try:
                args = json.loads(row.get("tool_args_json") or "{}")
            except (json.JSONDecodeError, TypeError):
                args = {}

            # Match tool_result: by tool_call_id (new data) or adjacency (legacy data)
            result_row = None
            if row.get("tool_call_id"):
                result_row = result_by_tcid.get(row["tool_call_id"])
            elif idx in adjacent_result:
                result_row = core_messages[adjacent_result[idx]]

            if result_row:
                matched_result_ids.add(result_row.get("message_id", ""))
                result_content = _sanitize_tool_payload_text(
                    result_row.get("content") or result_row.get("tool_result_json") or ""
                )
                part = {
                    "type": "tool-invocation",
                    "toolInvocation": {
                        "toolCallId": tool_call_id,
                        "toolName": tool_name,
                        "args": args,
                        "state": "result",
                        "result": result_content,
                    },
                }
            else:
                # No result yet — pending
                part = {
                    "type": "tool-invocation",
                    "toolInvocation": {
                        "toolCallId": tool_call_id,
                        "toolName": tool_name,
                        "args": args,
                        "state": "call",
                    },
                }

            if ui_messages and ui_messages[-1]["role"] == "assistant":
                ui_messages[-1]["parts"].append(part)
            else:
                ui_messages.append({
                    "id": tool_call_id,
                    "role": "assistant",
                    "content": "",
                    "parts": [part],
                    "createdAt": row.get("created_at"),
                })
            continue

        if msg_type == "tool_result":
            # Skip if already matched with a tool_call above
            if row.get("message_id", "") in matched_result_ids:
                continue
            # Unmatched tool_result — render as text (graceful degradation)
            msg_type = "text"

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
        content = _sanitize_display_text(role, content)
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

    return ui_messages


def _truncate_tool_content_for_replay(content: str, max_chars: int = 4000) -> str:
    """Truncate tool_result content during history replay to prevent context bloat."""
    if len(content) <= max_chars:
        return content
    try:
        from app.api.v1.chat import _truncate_tool_result
        return _truncate_tool_result(content, max_chars)
    except ImportError:
        return content[:max_chars - 10] + "\n...[截断]"


def build_core_messages_for_llm(
    system_prompt: str,
    core_history: list[dict[str, Any]],
    new_user_text: str,
) -> list[dict[str, str]]:
    """Build OpenAI-compatible messages[] for LLM call.

    When chat_orchestration_v2 is enabled:
    - Assistant text preceding tool_calls is merged into the tool_calls message content
    - Tool results are truncated to prevent context bloat across turns
    """
    from app.core.config import get_settings
    orch_v2 = get_settings().chat_orchestration_v2

    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})

    # Build tool_call_id → tool_result index (same approach as core_to_ui_messages)
    _result_by_tcid: dict[str, dict] = {}
    for row in core_history:
        if row.get("message_type") == "tool_result" and row.get("tool_call_id"):
            _result_by_tcid[row["tool_call_id"]] = row
    # Adjacent fallback for legacy data without tool_call_id
    _adjacent_result_idx: dict[int, int] = {}
    for i, row in enumerate(core_history):
        if row.get("message_type") == "tool_call" and not row.get("tool_call_id"):
            if i + 1 < len(core_history) and core_history[i + 1].get("message_type") == "tool_result":
                _adjacent_result_idx[i] = i + 1
    _matched_result_ids: set[str] = set()

    pending_assistant_text: Optional[str] = None

    for idx, row in enumerate(core_history):
        role = row.get("role", "user")
        content = row.get("content", "")
        msg_type = row.get("message_type", "text")

        # Always summarize artifacts in LLM history regardless of feature flag.
        artifact_raw = row.get("artifact_json")
        if artifact_raw:
            from app.services.chat_artifact_service import artifact_to_summary
            content = artifact_to_summary(content, artifact_raw)

        if msg_type == "tool_call":
            tool_call_id = row.get("tool_call_id") or row.get("message_id", "")
            tool_name = row.get("tool_name", "unknown")
            tool_args = row.get("tool_args_json") or "{}"

            # Find matching result (by tool_call_id or adjacency)
            result_row = None
            if row.get("tool_call_id"):
                result_row = _result_by_tcid.get(row["tool_call_id"])
            elif idx in _adjacent_result_idx:
                result_row = core_history[_adjacent_result_idx[idx]]

            tc_entry = {
                "id": tool_call_id,
                "type": "function",
                "function": {"name": tool_name, "arguments": tool_args},
            }

            if result_row:
                _matched_result_ids.add(result_row.get("message_id", ""))
                # Emit paired assistant(tool_calls) + tool(result) immediately
                merged_content = pending_assistant_text if orch_v2 else None
                messages.append({
                    "role": "assistant",
                    "content": merged_content,
                    "tool_calls": [tc_entry],
                })
                pending_assistant_text = None
                result_content = _sanitize_tool_payload_text(
                    result_row.get("content") or result_row.get("tool_result_json") or ""
                )
                if orch_v2:
                    result_content = _truncate_tool_content_for_replay(result_content)
                messages.append({
                    "role": "tool",
                    "tool_call_id": tool_call_id,
                    "content": result_content,
                })
            else:
                # No result — skip this tool_call in LLM replay (pending execution)
                pass
            continue

        if msg_type == "tool_result":
            # Skip if already matched above
            if row.get("message_id", "") in _matched_result_ids:
                continue
            # Unmatched result — skip (should not happen with proper data)
            continue

        if role == "assistant" and orch_v2:
            # Buffer assistant text — may merge with following tool_calls
            if pending_assistant_text is not None:
                messages.append({"role": "assistant", "content": pending_assistant_text})
            pending_assistant_text = _sanitize_display_text(role, content)
            continue

        if role in ("user", "assistant", "system"):
            # Flush any pending assistant text first
            if pending_assistant_text is not None:
                messages.append({"role": "assistant", "content": pending_assistant_text})
                pending_assistant_text = None

            msg_content = content or ""
            if role == "assistant":
                msg_content = _sanitize_display_text(role, msg_content)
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
            if msg_content or has_attachments:
                messages.append({"role": role, "content": msg_content})

    # EOF flush
    if pending_assistant_text is not None:
        messages.append({"role": "assistant", "content": pending_assistant_text})

    if new_user_text:
        messages.append({"role": "user", "content": new_user_text})

    return messages
