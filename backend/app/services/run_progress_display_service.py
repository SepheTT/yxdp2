"""Run progress display service — sanitize, format, and guard event payloads.

All functions are best-effort: callers wrap in try/except and fallback to raw event.
No DB access, no file I/O, no heavy computation — pure string/dict transforms only.

Two public entry points:
- sanitize_progress_event(event) → public event dict
- is_rounds_visible(event_type) → bool (for rounds/detailed mode filtering)
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

# ── Payload allowlist per tool ───────────────────────────────────

_TOOL_PAYLOAD_ALLOWLIST: dict[str, set[str]] = {
    "read_file": {"tool", "path", "offset", "max_chars", "chars_read"},
    "write_file": {"tool", "path", "mode", "append", "overwrite", "chars_written"},
    "list_files": {"tool", "path", "recursive", "max_entries", "entries_count"},
    "execute_command": {"tool", "cwd", "command_preview", "timeout_seconds", "exit_code"},
}

# Fields always allowed in payload (non-tool events)
_GLOBAL_PAYLOAD_ALLOWLIST = {
    "round", "iteration", "exec_count", "language", "backend", "start_ms",
    "max_tokens", "duration_ms", "ok", "exit_code", "tool",
    "name", "path", "size_bytes", "artifacts",  # artifact_collected
    "summary_confidence", "new_outputs",
}

# ── Display limits ───────────────────────────────────────────────

_DETAIL_MAX = 160
_COMMAND_PREVIEW_MAX = 160
_PATH_MAX = 160
_PAYLOAD_HARD_LIMIT_BYTES = 4096
_PAYLOAD_TARGET_BYTES = 2048

# ── Sensitive patterns ───────────────────────────────────────────

_SENSITIVE_RE = re.compile(
    r"(token|api_key|password|secret|authorization)\s*[:=]\s*\S+",
    re.IGNORECASE,
)

# ── Rounds-visible event types (strictly round-level / terminal) ──

_ROUNDS_VISIBLE = {
    "queued",
    "started",
    "llm_round_started",
    "llm_wait",
    "completed",
    "failed",
    "final_answer",
}


def is_rounds_visible(event_type: str) -> bool:
    """Check if an event should be visible in rounds (summary) mode.

    Rounds mode only shows round-level and terminal events.
    No file/command-level detail events (tool_call_*, execute_*, sandbox_ready, artifact_collected).
    """
    return event_type in _ROUNDS_VISIBLE


def resolve_effective_mode(*, requested_mode: str, is_admin: bool) -> str:
    """Resolve the effective progress detail mode.

    Rules:
    - non-admin → always 'rounds'
    - admin + requested 'detailed' → 'detailed'
    - admin + anything else (including empty/missing) → 'rounds'
    """
    if not is_admin:
        return "rounds"
    if requested_mode == "detailed":
        return "detailed"
    return "rounds"


# ── Truncation helpers ───────────────────────────────────────────


def _truncate(s: str, max_len: int) -> str:
    if len(s) <= max_len:
        return s
    return s[: max_len - 3] + "..."


def _truncate_path(path: str) -> str:
    return _truncate(path, _PATH_MAX)


def _sanitize_command(cmd: str) -> str:
    """Truncate and redact sensitive values from command string."""
    sanitized = _SENSITIVE_RE.sub(r"\1=***", cmd)
    return _truncate(sanitized, _COMMAND_PREVIEW_MAX)


# ── Payload sanitizer ────────────────────────────────────────────


def _sanitize_payload(event_type: str, raw_payload: dict[str, Any]) -> dict[str, Any]:
    """Filter payload to allowlisted fields only. O(fields) complexity."""
    tool_name = raw_payload.get("tool", "")

    # Tool-specific allowlist
    if tool_name and tool_name in _TOOL_PAYLOAD_ALLOWLIST:
        allowed = _TOOL_PAYLOAD_ALLOWLIST[tool_name]
    else:
        allowed = _GLOBAL_PAYLOAD_ALLOWLIST

    result: dict[str, Any] = {}
    for key in allowed:
        if key in raw_payload:
            val = raw_payload[key]
            # Sanitize string values
            if isinstance(val, str):
                if key == "command_preview" or key == "cwd":
                    val = _sanitize_command(val)
                elif key == "path":
                    val = _truncate_path(val)
                elif len(val) > 500:
                    val = val[:497] + "..."
            result[key] = val

    return result


def _guard_payload_size(payload: dict[str, Any]) -> dict[str, Any]:
    """Ensure serialized payload stays under hard limit."""
    serialized = json.dumps(payload, ensure_ascii=False, default=str)
    if len(serialized) <= _PAYLOAD_HARD_LIMIT_BYTES:
        return payload

    # Progressive trimming
    if "new_outputs" in payload and isinstance(payload["new_outputs"], list):
        count = len(payload["new_outputs"])
        payload["new_outputs"] = payload["new_outputs"][:5]
        if count > 5:
            payload["new_outputs_total"] = count

    if "command_preview" in payload:
        payload["command_preview"] = _truncate(str(payload["command_preview"]), 80)

    # Final check
    serialized = json.dumps(payload, ensure_ascii=False, default=str)
    if len(serialized) <= _PAYLOAD_HARD_LIMIT_BYTES:
        return payload

    # Emergency: strip to bare minimum
    return {"trimmed": True, "tool": payload.get("tool", "")}


# ── Label/detail formatters ──────────────────────────────────────

_TOOL_LABELS = {
    "read_file": ("读取文件", "读取完成", "读取失败"),
    "write_file": ("写入文件", "写入完成", "写入失败"),
    "list_files": ("列出目录", "目录读取完成", "列出目录失败"),
    "execute_command": ("执行命令", "命令执行完成", "命令执行失败"),
}


def _format_tool_event(
    event_type: str,
    raw_payload: dict[str, Any],
    raw_detail: str,
) -> tuple[str, str]:
    """Format label/detail for tool_runtime_v1 events. Returns (label, detail)."""
    tool = raw_payload.get("tool", "")
    labels = _TOOL_LABELS.get(tool)

    if event_type == "tool_call_started":
        label = labels[0] if labels else tool
        # Build informative detail from payload
        if tool == "read_file":
            path = _truncate_path(str(raw_payload.get("path", "")))
            offset = raw_payload.get("offset")
            max_c = raw_payload.get("max_chars")
            if offset and max_c:
                detail = f"{path}（offset={offset}, max={max_c}）"
            else:
                detail = path
        elif tool == "write_file":
            path = _truncate_path(str(raw_payload.get("path", "")))
            mode = raw_payload.get("mode", "")
            append = raw_payload.get("append")
            if append or mode == "append":
                detail = f"{path}（append）"
            else:
                detail = path
        elif tool == "list_files":
            path = _truncate_path(str(raw_payload.get("path", "")))
            recursive = raw_payload.get("recursive")
            detail = f"{path}（recursive）" if recursive else path
        elif tool == "execute_command":
            cwd = str(raw_payload.get("cwd", ""))
            cmd = _sanitize_command(str(raw_payload.get("command_preview", "")))
            detail = f"cd {cwd} && {cmd}" if cwd and cwd != "/work" else cmd
        else:
            detail = raw_detail
        return label, _truncate(detail, _DETAIL_MAX)

    elif event_type == "tool_call_finished":
        label = labels[1] if labels else f"{tool} 完成"
        # Enrich with stats
        if tool == "read_file":
            path = _truncate_path(str(raw_payload.get("path", "")))
            chars = raw_payload.get("chars_read", "")
            detail = f"{path}（{chars} chars）" if chars else path
        elif tool == "write_file":
            path = _truncate_path(str(raw_payload.get("path", "")))
            chars = raw_payload.get("chars_written", "")
            mode = "append" if raw_payload.get("append") else ""
            parts = [path]
            if mode:
                parts.append(mode)
            if chars:
                parts.append(f"{chars} chars")
            detail = "（".join(parts[:1]) + ("（" + ", ".join(parts[1:]) + "）" if len(parts) > 1 else "")
        elif tool == "list_files":
            path = _truncate_path(str(raw_payload.get("path", "")))
            count = raw_payload.get("entries_count", "")
            detail = f"{path}（{count} 项）" if count else path
        elif tool == "execute_command":
            cmd = _sanitize_command(str(raw_payload.get("command_preview", "")))
            exit_code = raw_payload.get("exit_code", "")
            detail = f"{cmd}（exit={exit_code}）" if exit_code != "" else cmd
        else:
            detail = raw_detail
        return label, _truncate(detail, _DETAIL_MAX)

    elif event_type == "tool_call_failed":
        label = labels[2] if labels else f"{tool} 失败"
        # execute_command uses command_preview (must sanitize), others use path
        if tool == "execute_command":
            target = _sanitize_command(str(raw_payload.get("command_preview", "")))
        else:
            target = _truncate_path(str(raw_payload.get("path", "")))
        error = _truncate(raw_detail, 80) if raw_detail else ""
        detail = f"{target}：{error}" if target and error else (error or target)
        return label, _truncate(detail, _DETAIL_MAX)

    return raw_payload.get("tool", ""), raw_detail


def _format_code_block_event(
    event_type: str,
    raw_label: str,
    raw_detail: str,
    raw_payload: dict[str, Any],
) -> tuple[str, str]:
    """Format label/detail for code_block_v1 events. Returns (label, detail)."""
    if event_type == "llm_wait":
        iteration = raw_payload.get("iteration", "")
        exec_count = raw_payload.get("exec_count", 0)
        label = f"第 {iteration} 轮思考中" if iteration else raw_label
        detail = f"已执行 {exec_count} 步代码，等待模型响应" if exec_count else "等待模型响应"
        return label, detail

    if event_type == "execute":
        exec_count = raw_payload.get("exec_count", "")
        label = f"执行第 {exec_count} 步代码" if exec_count else raw_label
        # Keep existing detail (code summary) but clean it up
        detail = _truncate(raw_detail.strip(), _DETAIL_MAX) if raw_detail else "执行代码"
        return label, detail

    if event_type == "execute_done":
        exec_count = raw_payload.get("exec_count", "")
        label = f"第 {exec_count} 步执行完成" if exec_count else raw_label
        new_outputs = raw_payload.get("new_outputs")
        if new_outputs and isinstance(new_outputs, list) and len(new_outputs) > 0:
            if len(new_outputs) == 1:
                detail = f"本步生成 {new_outputs[0]}"
            else:
                detail = f"本步生成 {len(new_outputs)} 个输出文件"
        else:
            detail = "执行成功" if not raw_detail else _truncate(raw_detail, _DETAIL_MAX)
        return label, detail

    if event_type == "execute_failed":
        exec_count = raw_payload.get("exec_count", "")
        label = f"第 {exec_count} 步执行失败" if exec_count else raw_label
        detail = _truncate(raw_detail, _DETAIL_MAX) if raw_detail else "执行失败"
        return label, detail

    if event_type == "final_answer":
        return "生成最终结果", _truncate(raw_detail, _DETAIL_MAX) if raw_detail else "已完成"

    # Default: return as-is
    return raw_label, _truncate(raw_detail, _DETAIL_MAX) if raw_detail else ""


# ── Main entry point ─────────────────────────────────────────────


def sanitize_progress_event(event: dict[str, Any]) -> dict[str, Any]:
    """Sanitize and enrich a progress event for public consumption.

    Returns a new dict with sanitized label/detail/payload.
    Pure function, O(single event), no I/O.
    """
    event_type = str(event.get("event_type", ""))
    status = str(event.get("status", "running"))
    raw_label = str(event.get("label", ""))
    raw_detail = str(event.get("detail", ""))
    raw_payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}

    # 1. Sanitize payload (allowlist only)
    public_payload = _sanitize_payload(event_type, raw_payload)

    # 2. Format label/detail based on event source
    tool = raw_payload.get("tool")
    if tool and tool in _TOOL_LABELS:
        label, detail = _format_tool_event(event_type, raw_payload, raw_detail)
    elif event_type in ("llm_wait", "execute", "execute_done", "execute_failed", "final_answer", "plan"):
        label, detail = _format_code_block_event(event_type, raw_label, raw_detail, raw_payload)
    else:
        label = raw_label
        detail = _truncate(raw_detail, _DETAIL_MAX) if raw_detail else ""

    # 3. Guard payload size
    public_payload = _guard_payload_size(public_payload)

    return {
        "event_type": event_type,
        "status": status,
        "label": label,
        "detail": detail,
        "payload": public_payload,
    }
