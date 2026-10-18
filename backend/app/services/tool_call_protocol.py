"""Shared protocol boundary for OpenAI-compatible function tool calls.

The validator intentionally runs before assistant tool calls enter message
history or any tool is dispatched.  Invalid batches are rejected atomically;
raw malformed arguments are never retained on the exception.
"""
from __future__ import annotations

import json
from typing import Any


_VALIDATED_MARKER = "_tool_call_protocol_validated"
WRITE_FILE_RECOVERY_MAX_CONTENT_CHARS = 4_000


class ToolCallProtocolError(RuntimeError):
    """Sanitized, retryable model-protocol failure for one tool-call batch."""

    code = "tool_call_protocol_error"
    retryable = True

    def __init__(
        self,
        reason_code: str,
        message: str,
        *,
        content: str = "",
        finish_reason: str | None = None,
        sse_done_seen: bool | None = None,
        tool_index: int | None = None,
        tool_name: str | None = None,
        arguments_length: int | None = None,
        usage: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(f"{reason_code}: {message}")
        self.reason_code = reason_code
        self.content = content
        self.finish_reason = finish_reason
        self.sse_done_seen = sse_done_seen
        self.tool_index = tool_index
        self.tool_name = tool_name
        self.arguments_length = arguments_length
        self.usage = usage or {}

    def audit_metadata(self) -> dict[str, Any]:
        """Return bounded metadata only; never include raw arguments/content."""

        return {
            "code": self.code,
            "reason_code": self.reason_code,
            "retryable": self.retryable,
            "finish_reason": self.finish_reason,
            "sse_done_seen": self.sse_done_seen,
            "tool_index": self.tool_index,
            "tool_name": self.tool_name,
            "arguments_length": self.arguments_length,
        }


class ToolCallProtocolExhaustedError(RuntimeError):
    """Terminal generic-runtime failure after bounded protocol recovery."""

    code = "tool_call_protocol_exhausted"
    error_stage = "execution"

    def __init__(self, message: str, *, partial_trace: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.partial_trace = partial_trace


def _safe_tool_name(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value[:128] or None


def _arguments_length(value: Any) -> int | None:
    if value is None:
        return 0
    if isinstance(value, str):
        return len(value)
    return None


def _incomplete_json(value: str, error: json.JSONDecodeError) -> bool:
    tail = value.rstrip()[error.pos:]
    return (not tail or error.msg.startswith('Unterminated string')
            or tail in ('t', 'tr', 'tru', 'f', 'fa', 'fal', 'fals', 'n', 'nu', 'nul'))


def _raise_protocol_error(
    reason_code: str,
    message: str,
    *,
    content: str,
    finish_reason: str | None,
    sse_done_seen: bool | None,
    tool_index: int | None = None,
    tool_name: str | None = None,
    arguments: Any = None,
    usage: dict[str, Any] | None = None,
) -> None:
    raise ToolCallProtocolError(
        reason_code,
        message,
        content=content,
        finish_reason=finish_reason,
        sse_done_seen=sse_done_seen,
        tool_index=tool_index,
        tool_name=tool_name,
        arguments_length=_arguments_length(arguments),
        usage=usage,
    )


def validate_tool_call_response(response: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize a complete assistant response atomically.

    Missing, null, and empty-string arguments preserve the existing runtime
    compatibility contract by becoming the canonical JSON string ``"{}"``.
    Every other non-empty arguments value must be a JSON object.  A fresh
    response dict is returned so callers never mutate provider-owned data.
    """

    if response.get(_VALIDATED_MARKER) is True:
        return response

    content = str(response.get("content") or "")
    raw_finish_reason = response.get("finish_reason")
    finish_reason = str(raw_finish_reason) if raw_finish_reason is not None else None
    raw_done = response.get("sse_done_seen")
    sse_done_seen = bool(raw_done) if raw_done is not None else None
    raw_tool_calls = response.get("tool_calls")
    usage = response.get("usage") if isinstance(response.get("usage"), dict) else {}

    if raw_tool_calls is None or raw_tool_calls == []:
        normalized_response = dict(response)
        normalized_response["tool_calls"] = None
        normalized_response["parsed_tool_args"] = []
        normalized_response[_VALIDATED_MARKER] = True
        return normalized_response

    if not isinstance(raw_tool_calls, list):
        _raise_protocol_error(
            "tool_call_batch_not_list",
            "tool_calls must be a list",
            content=content,
            finish_reason=finish_reason,
            sse_done_seen=sse_done_seen,
            usage=usage,
        )

    if finish_reason == "length":
        # The last call is the one cut off; its name (never its arguments)
        # lets the retry ask for a smaller call of that tool.
        last = raw_tool_calls[-1] if raw_tool_calls and isinstance(raw_tool_calls[-1], dict) else {}
        function = last.get("function") if isinstance(last.get("function"), dict) else {}
        _raise_protocol_error(
            "tool_call_incomplete_finish_reason",
            "tool-call response ended because the generation length limit was reached",
            content=content,
            finish_reason=finish_reason,
            sse_done_seen=sse_done_seen,
            tool_name=str(function.get("name") or "")[:128] or None,
            usage=usage,
        )

    normalized_calls: list[dict[str, Any]] = []
    parsed_args: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for index, raw_call in enumerate(raw_tool_calls):
        if not isinstance(raw_call, dict):
            _raise_protocol_error(
                "tool_call_not_object",
                "tool call must be an object",
                content=content,
                finish_reason=finish_reason,
                sse_done_seen=sse_done_seen,
                tool_index=index,
                usage=usage,
            )

        call_id = str(raw_call.get("id") or "").strip()
        if not call_id:
            _raise_protocol_error(
                "tool_call_id_missing",
                "tool call id is required",
                content=content,
                finish_reason=finish_reason,
                sse_done_seen=sse_done_seen,
                tool_index=index,
                usage=usage,
            )
        if call_id in seen_ids:
            _raise_protocol_error(
                "tool_call_id_duplicate",
                "tool call ids must be unique within a batch",
                content=content,
                finish_reason=finish_reason,
                sse_done_seen=sse_done_seen,
                tool_index=index,
                usage=usage,
            )
        seen_ids.add(call_id)

        call_type = str(raw_call.get("type") or "function").strip()
        if call_type != "function":
            _raise_protocol_error(
                "tool_call_type_invalid",
                "tool call type must be function",
                content=content,
                finish_reason=finish_reason,
                sse_done_seen=sse_done_seen,
                tool_index=index,
                usage=usage,
            )

        function = raw_call.get("function")
        if not isinstance(function, dict):
            _raise_protocol_error(
                "tool_call_function_missing",
                "tool call function object is required",
                content=content,
                finish_reason=finish_reason,
                sse_done_seen=sse_done_seen,
                tool_index=index,
                usage=usage,
            )

        tool_name = _safe_tool_name(function.get("name"))
        if tool_name is None:
            _raise_protocol_error(
                "tool_call_name_missing",
                "tool function name is required",
                content=content,
                finish_reason=finish_reason,
                sse_done_seen=sse_done_seen,
                tool_index=index,
                usage=usage,
            )

        raw_arguments = function.get("arguments")
        if raw_arguments is None or raw_arguments == "":
            canonical_arguments = "{}"
            parsed = {}
        else:
            if not isinstance(raw_arguments, str):
                _raise_protocol_error(
                    "tool_call_arguments_not_string",
                    "tool function arguments must be a JSON string",
                    content=content,
                    finish_reason=finish_reason,
                    sse_done_seen=sse_done_seen,
                    tool_index=index,
                    tool_name=tool_name,
                    arguments=raw_arguments,
                    usage=usage,
                )
            try:
                parsed = json.loads(raw_arguments)
            except json.JSONDecodeError as exc:
                _raise_protocol_error(
                    ("tool_call_incomplete_finish_reason"
                     if not finish_reason and sse_done_seen and _incomplete_json(raw_arguments, exc)
                     else "tool_call_arguments_invalid_json"),
                    "tool function arguments are not valid JSON",
                    content=content,
                    finish_reason=finish_reason,
                    sse_done_seen=sse_done_seen,
                    tool_index=index,
                    tool_name=tool_name,
                    arguments=raw_arguments,
                    usage=usage,
                )
            if not isinstance(parsed, dict):
                _raise_protocol_error(
                    "tool_call_arguments_not_object",
                    "tool function arguments must decode to a JSON object",
                    content=content,
                    finish_reason=finish_reason,
                    sse_done_seen=sse_done_seen,
                    tool_index=index,
                    tool_name=tool_name,
                    arguments=raw_arguments,
                    usage=usage,
                )
            canonical_arguments = raw_arguments

        normalized_calls.append(
            {
                "id": call_id,
                "type": "function",
                "function": {
                    "name": tool_name,
                    "arguments": canonical_arguments,
                },
            }
        )
        parsed_args.append(parsed)

    normalized_response = dict(response)
    normalized_response["tool_calls"] = normalized_calls
    normalized_response["parsed_tool_args"] = parsed_args
    normalized_response[_VALIDATED_MARKER] = True
    return normalized_response


def build_tool_call_protocol_nudge(error: ToolCallProtocolError) -> str:
    """Build a bounded correction prompt without echoing malformed arguments."""

    lines = [
        "上一轮工具调用参数不完整或不是有效 JSON。请重新发出一个较小、完整、合法的工具调用。",
        "不要重复上一轮的损坏参数。",
    ]
    if error.reason_code == "tool_call_incomplete_finish_reason" and error.tool_name == "append_table_rows":
        lines.insert(
            1,
            "上一轮 append_table_rows 输出被上游截断，整批未保存。"
            "请分多次提交：每批只提交1至2项，理由精简，只写判断所需要点；之前已保存的项不要重发。",
        )
    if error.tool_name == "write_file":
        lines.insert(
            1,
            "下一轮只能发出一个 write_file 调用，content 不得超过 "
            f"{WRITE_FILE_RECOVERY_MAX_CONTENT_CHARS} 个字符：首次写入使用 append=false，"
            "后续分块使用 append=true；只提交当前小块，不要一次提交整份文件或脚本。",
        )
    return "\n".join(lines)
