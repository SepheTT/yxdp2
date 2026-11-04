from __future__ import annotations

import json
import shlex
import subprocess
import uuid
from hashlib import sha256
from importlib import resources
from typing import Any

from app.services.tool_runtime.registry import Realm, ToolBuilder, ToolDispatchResult, ToolSpec
from app.services.tool_runtime.sandbox_tool_redaction import redact_sqlite_readonly_args
from app.services.tool_runtime.sandbox_tool_display import runtime_filename_only


QUERY_SQLITE_READONLY_TOOL_NAME = "query_sqlite_readonly"
VALIDATE_JSON_SCHEMA_TOOL_NAME = "validate_json_schema"
FILE_TOOL_NAMES = (
    QUERY_SQLITE_READONLY_TOOL_NAME,
    VALIDATE_JSON_SCHEMA_TOOL_NAME,
)

_HELPER_RESPONSE_MAX_CHARS = 256 * 1024
_HELPER_EXECUTE_TIMEOUT_SECONDS = 30
_TOOL_ARG_ALLOWLIST: dict[str, set[str]] = {
    QUERY_SQLITE_READONLY_TOOL_NAME: {"path", "sql", "max_rows", "immutable_snapshot"},
    VALIDATE_JSON_SCHEMA_TOOL_NAME: {"data_path", "schema_path", "max_errors"},
}


QUERY_SQLITE_READONLY_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": QUERY_SQLITE_READONLY_TOOL_NAME,
        "description": (
            "Run a controlled read-only SELECT query against a SQLite database already "
            "available inside the sandbox, usually under /input."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Absolute sandbox path to the SQLite database, e.g. /input/case.sqlite.",
                },
                "sql": {
                    "type": "string",
                    "description": "A single SELECT or non-recursive WITH ... SELECT statement.",
                },
                "max_rows": {
                    "type": "integer",
                    "default": 50,
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Maximum rows to return.",
                },
                "immutable_snapshot": {
                    "type": "boolean",
                    "default": False,
                    "description": "Only true for confirmed single-file immutable SQLite snapshots.",
                },
            },
            "required": ["path", "sql"],
            "additionalProperties": False,
        },
    },
}


VALIDATE_JSON_SCHEMA_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": VALIDATE_JSON_SCHEMA_TOOL_NAME,
        "description": "Validate a JSON file in the sandbox against a JSON Schema file.",
        "parameters": {
            "type": "object",
            "properties": {
                "data_path": {
                    "type": "string",
                    "description": "Absolute sandbox path to the JSON data file.",
                },
                "schema_path": {
                    "type": "string",
                    "description": "Absolute sandbox path to the JSON Schema file.",
                },
                "max_errors": {
                    "type": "integer",
                    "default": 20,
                    "minimum": 1,
                    "maximum": 50,
                    "description": "Maximum validation errors to return.",
                },
            },
            "required": ["data_path", "schema_path"],
            "additionalProperties": False,
        },
    },
}


def build_file_tool_specs(
    *,
    sqlite_tools_enabled: bool = False,
    validation_tools_enabled: bool = False,
) -> list[ToolSpec]:
    specs: list[ToolSpec] = []
    if sqlite_tools_enabled:
        specs.append(
            ToolSpec(
                name=QUERY_SQLITE_READONLY_TOOL_NAME,
                realm=Realm.SANDBOX,
                access="read",
                side_effect=False,
                mints_evidence=False,
            )
        )
    if validation_tools_enabled:
        specs.append(
            ToolSpec(
                name=VALIDATE_JSON_SCHEMA_TOOL_NAME,
                realm=Realm.SANDBOX,
                access="read",
                side_effect=False,
                mints_evidence=False,
            )
        )
    return specs


def build_file_tool_catalog(
    *,
    sqlite_tools_enabled: bool = False,
    validation_tools_enabled: bool = False,
) -> dict[str, ToolBuilder]:
    catalog: dict[str, ToolBuilder] = {}
    if sqlite_tools_enabled:
        catalog[QUERY_SQLITE_READONLY_TOOL_NAME] = ToolBuilder(
            schema=QUERY_SQLITE_READONLY_SCHEMA,
            build_executor=lambda _run_ctx, dispatch_ctx: (
                lambda args: _file_tool_executor(QUERY_SQLITE_READONLY_TOOL_NAME, args, dispatch_ctx=dispatch_ctx)
            ),
            redact_args=lambda args: redact_file_tool_args(QUERY_SQLITE_READONLY_TOOL_NAME, args),
            redact_result=lambda payload: redact_file_tool_trace_payload(
                QUERY_SQLITE_READONLY_TOOL_NAME,
                payload,
            ),
            display_projection=display_query_sqlite_readonly,
        )
    if validation_tools_enabled:
        catalog[VALIDATE_JSON_SCHEMA_TOOL_NAME] = ToolBuilder(
            schema=VALIDATE_JSON_SCHEMA_SCHEMA,
            build_executor=lambda _run_ctx, dispatch_ctx: (
                lambda args: _file_tool_executor(VALIDATE_JSON_SCHEMA_TOOL_NAME, args, dispatch_ctx=dispatch_ctx)
            ),
            redact_result=lambda payload: redact_file_tool_trace_payload(
                VALIDATE_JSON_SCHEMA_TOOL_NAME,
                payload,
            ),
            display_projection=display_validate_json_schema,
        )
    return catalog


def display_query_sqlite_readonly(args: dict[str, Any], payload: dict[str, Any] | None = None) -> dict[str, str]:
    payload = payload if isinstance(payload, dict) else {}
    path = str(args.get("path") or "").strip()
    filename = runtime_filename_only(path) or "SQLite"
    if payload and not payload.get("ok"):
        return {
            "display_title": "SQLite 查询不可用",
            "display_summary": str(payload.get("error") or "查询失败"),
        }
    row_count = payload.get("row_count")
    if isinstance(row_count, int):
        return {"display_title": "查询 SQLite", "display_summary": f"{filename} · {row_count} 行"}
    return {"display_title": "查询 SQLite", "display_summary": filename}


def display_validate_json_schema(args: dict[str, Any], payload: dict[str, Any] | None = None) -> dict[str, str]:
    payload = payload if isinstance(payload, dict) else {}
    data_path = str(args.get("data_path") or "").strip()
    filename = runtime_filename_only(data_path) or "JSON"
    if payload and not payload.get("ok"):
        error_count = payload.get("error_count")
        if isinstance(error_count, int):
            return {"display_title": "校验 JSON 未通过", "display_summary": f"{filename} · {error_count} 个错误"}
        return {"display_title": "校验 JSON 不可用", "display_summary": str(payload.get("error") or "校验失败")}
    return {"display_title": "校验 JSON", "display_summary": filename}


def redact_file_tool_trace_payload(tool_name: str, payload: dict[str, Any]) -> dict[str, Any]:
    if tool_name == QUERY_SQLITE_READONLY_TOOL_NAME:
        return {
            key: value
            for key, value in payload.items()
            if key in {"ok", "error", "message", "columns", "row_count", "truncated", "warning"}
        }
    if tool_name == VALIDATE_JSON_SCHEMA_TOOL_NAME:
        redacted = {
            key: value
            for key, value in payload.items()
            if key in {"ok", "error", "message", "error_count", "truncated"}
        }
        if isinstance(payload.get("errors"), list):
            redacted["error_paths"] = [
                str(item.get("path") or "")
                for item in payload.get("errors", [])[:10]
                if isinstance(item, dict)
            ]
        return redacted
    return payload


def redact_file_tool_args(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    if tool_name == QUERY_SQLITE_READONLY_TOOL_NAME:
        return redact_sqlite_readonly_args(args)
    return dict(args or {})


def _helper_source() -> str:
    return resources.files("app.services.tool_runtime.assets").joinpath("tool_runtime_helper.py").read_text(encoding="utf-8")


def _helper_runtime_path(source: str) -> str:
    digest = sha256(source.encode("utf-8")).hexdigest()[:16]
    return f"/work/.yxdp2_tool_runtime_helper_{digest}.py"


def _cleanup_paths(session: Any, paths: list[str]) -> None:
    safe_paths = [path for path in paths if path.startswith("/work/.yxdp2_tool_")]
    if not safe_paths:
        return
    command = "rm -f " + " ".join(shlex.quote(path) for path in safe_paths)
    try:
        session.execute_command(command, timeout=5)
    except Exception:
        return


def _sanitized_tool_args(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    allowed = _TOOL_ARG_ALLOWLIST.get(tool_name, set())
    return {key: value for key, value in dict(args or {}).items() if key in allowed}


def _file_tool_executor(tool_name: str, args: dict[str, Any], *, dispatch_ctx: Any) -> ToolDispatchResult:
    session = dispatch_ctx.require_session(f"tool:{tool_name}")
    request_id = uuid.uuid4().hex
    response_path = f"/work/.yxdp2_tool_response_{request_id}.json"
    request_path = f"/work/.yxdp2_tool_request_{request_id}.json"
    helper_path = ""
    try:
        helper = _helper_source()
        helper_path = _helper_runtime_path(helper)
        ok_helper, helper_error = session.write_text_file(helper_path, helper, append=False)
        if not ok_helper:
            return ToolDispatchResult({"ok": False, "error": "helper_write_failed", "message": helper_error})

        request_payload = {**_sanitized_tool_args(tool_name, args or {}), "operation": tool_name}
        ok_request, request_error = session.write_text_file(
            request_path,
            json.dumps(request_payload, ensure_ascii=False, sort_keys=True),
            append=False,
        )
        if not ok_request:
            return ToolDispatchResult({"ok": False, "error": "request_write_failed", "message": request_error})

        command = "python3 {helper} {request} {response}".format(
            helper=shlex.quote(helper_path),
            request=shlex.quote(request_path),
            response=shlex.quote(response_path),
        )
        try:
            exit_code, _stdout, stderr = session.execute_command(command, timeout=_HELPER_EXECUTE_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            return ToolDispatchResult(
                {
                    "ok": False,
                    "error": "query_timeout" if tool_name == QUERY_SQLITE_READONLY_TOOL_NAME else "helper_timeout",
                    "message": "helper command timed out",
                }
            )
        except Exception as exc:  # noqa: BLE001
            return ToolDispatchResult({"ok": False, "error": "helper_execution_failed", "message": str(exc)[:300]})

        ok_response, raw_response = session.read_text_file(response_path, max_chars=_HELPER_RESPONSE_MAX_CHARS)
        if not ok_response:
            if exit_code != 0:
                return ToolDispatchResult(
                    {
                        "ok": False,
                        "error": "helper_no_response",
                        "message": (stderr or raw_response or "helper failed without response")[:300],
                        "exit_code": exit_code,
                    }
                )
            return ToolDispatchResult({"ok": False, "error": "helper_no_response", "message": raw_response[:300]})
        try:
            parsed = json.loads(raw_response)
        except json.JSONDecodeError as exc:
            return ToolDispatchResult(
                {
                    "ok": False,
                    "error": "helper_invalid_response",
                    "message": str(exc)[:300],
                }
            )
        if not isinstance(parsed, dict):
            return ToolDispatchResult({"ok": False, "error": "helper_invalid_response", "message": "response must be an object"})
        if exit_code != 0 and parsed.get("ok") is not False:
            parsed = {
                "ok": False,
                "error": "helper_failed",
                "message": (stderr or "helper exited non-zero")[:300],
                "exit_code": exit_code,
            }
        if tool_name == QUERY_SQLITE_READONLY_TOOL_NAME and parsed.get('ok'):
            from app.services.runtime_limit_visibility import safe_sqlite_delivery_hits as sqlite_delivery_hits
            entries = sqlite_delivery_hits(parsed)
            if entries:
                parsed['limit_hits'] = entries
        return ToolDispatchResult(parsed)
    finally:
        cleanup = [request_path, response_path]
        if helper_path:
            cleanup.append(helper_path)
        _cleanup_paths(session, cleanup)
