from __future__ import annotations

from typing import Any


def _copy_args(args: dict[str, Any]) -> dict[str, Any]:
    return dict(args or {})


def redact_write_file_args(args: dict[str, Any]) -> dict[str, Any]:
    redacted = _copy_args(args)
    content = redacted.get("content")
    if isinstance(content, str):
        redacted["content"] = {"chars": len(content)}
    return redacted


def redact_execute_command_args(args: dict[str, Any]) -> dict[str, Any]:
    redacted = _copy_args(args)
    command = redacted.get("command")
    if isinstance(command, str) and len(command) > 500:
        redacted["command"] = command[:500]
        redacted["command_chars"] = len(command)
        redacted["command_truncated"] = True
    return redacted


def redact_sqlite_readonly_args(args: dict[str, Any]) -> dict[str, Any]:
    redacted = _copy_args(args)
    sql = redacted.get("sql")
    if isinstance(sql, str) and len(sql) > 200:
        redacted["sql"] = sql[:200]
        redacted["sql_chars"] = len(sql)
        redacted["sql_truncated"] = True
    return redacted
