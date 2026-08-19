"""AI SDK v4 Data Stream Protocol helpers.

Format: each line is `TYPE_CODE:JSON_VALUE\n`
  0: text delta
  2: data part (custom data)
  9: tool call (complete)
  a: tool result
  b: tool call streaming start
  c: tool call delta (args text)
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


def format_tool_call(tool_call_id: str, tool_name: str, args: dict) -> str:
    """9: tool_call — notify frontend a complete tool call was made."""
    return f"9:{json.dumps({'toolCallId': tool_call_id, 'toolName': tool_name, 'args': args})}\n"


def format_tool_result(tool_call_id: str, result: str) -> str:
    """a: tool_result — send tool execution result to frontend."""
    return f"a:{json.dumps({'toolCallId': tool_call_id, 'result': result})}\n"


def format_tool_call_streaming_start(tool_call_id: str, tool_name: str) -> str:
    """b: tool_call_streaming_start — signal start of a streaming tool call."""
    return f"b:{json.dumps({'toolCallId': tool_call_id, 'toolName': tool_name})}\n"


def format_tool_call_delta(tool_call_id: str, args_text_delta: str) -> str:
    """c: tool_call_delta — incremental args text for a streaming tool call."""
    return f"c:{json.dumps({'toolCallId': tool_call_id, 'argsTextDelta': args_text_delta})}\n"


def format_keepalive() -> str:
    """2: keepalive — prevent client/proxy timeout during long tool execution."""
    return f'2:{json.dumps([{"type": "keepalive"}])}\n'


def format_run_progress(
    tool_call_id: str,
    run_id: str,
    events: list[dict],
    *,
    activity: dict | None = None,
) -> str:
    """2: custom data part for incremental run_skill progress events."""
    payload = {
        "type": "run_progress",
        "toolCallId": tool_call_id,
        "runId": run_id,
        "events": events,
    }
    if activity is not None:
        payload["activity"] = activity
    return format_data_part(
        [payload]
    )


def format_knowledge_grounding(
    *,
    message_id: str,
    knowledge_grounding: dict,
) -> str:
    """2: host-qualified KB sources bound to one persisted Chat message."""
    return format_data_part([
        {
            "type": "knowledge_grounding",
            "message_id": message_id,
            "knowledge_grounding": knowledge_grounding,
        }
    ])


def format_artifact_preview_event(
    *,
    phase: str,
    tool_call_id: str,
    run_id: str,
    preview_id: str,
    title: str,
    content_type: str,
    language: str,
    artifact_path: str,
    source: str = "default_agent",
    can_auto_open: bool | None = None,
    artifact_id: str | None = None,
    message: str | None = None,
    renderer: str | None = None,
    seq: int | None = None,
    append_markdown: str | None = None,
    status: str | None = None,
    projection_mode: str | None = None,
    rich_primary_id: str | None = None,
    rich_artifacts: list[dict] | None = None,
) -> str:
    """2: artifact preview event.

    Existing preview phases are metadata-only. Narrow C3 document live draft may
    include transient appendMarkdown deltas; callers must not persist them.
    """
    payload: dict = {
        "type": "artifact_preview",
        "phase": phase,
        "toolCallId": tool_call_id,
        "runId": run_id,
        "previewId": preview_id,
        "source": source,
        "title": title,
        "contentType": content_type,
        "language": language,
        "artifactPath": artifact_path,
    }
    if can_auto_open is not None:
        payload["canAutoOpen"] = bool(can_auto_open)
    if artifact_id:
        payload["artifactId"] = artifact_id
    if message:
        payload["message"] = message
    if renderer:
        payload["renderer"] = renderer
    if seq is not None:
        payload["seq"] = int(seq)
    if append_markdown is not None:
        payload["appendMarkdown"] = append_markdown
    if status:
        payload["status"] = status
    if projection_mode:
        payload["projectionMode"] = projection_mode
    if rich_primary_id:
        payload["richPrimaryId"] = rich_primary_id
    if rich_artifacts is not None:
        payload["richArtifacts"] = rich_artifacts
    return format_data_part([payload])


def data_stream_headers() -> dict[str, str]:
    return {
        "Content-Type": "text/plain; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
        "Connection": "keep-alive",
        "x-vercel-ai-data-stream": "v1",
    }
