from __future__ import annotations

import json
import re
import shutil
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote


READ_ROOTS = ("/input", "/skill", "/work", "/output")
WRITE_ROOTS = ("/work", "/output")
SAFE_SQL_FUNCTIONS = {
    "abs",
    "avg",
    "coalesce",
    "count",
    "date",
    "datetime",
    "ifnull",
    "instr",
    "length",
    "lower",
    "ltrim",
    "max",
    "min",
    "nullif",
    "replace",
    "round",
    "rtrim",
    "substr",
    "sum",
    "time",
    "total",
    "trim",
    "typeof",
    "upper",
}
MAX_REQUEST_BYTES = 2 * 1024 * 1024
MAX_JSON_FILE_BYTES = 4 * 1024 * 1024
MAX_ROWS_HARD = 100
MAX_FIELD_CHARS_HARD = 1000
MAX_ERRORS_HARD = 50
MAX_RESPONSE_CHARS = 220_000


class ToolError(Exception):
    def __init__(self, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra


def _runtime_path(raw: Any, *, roots: tuple[str, ...], must_exist: bool = True) -> Path:
    value = str(raw or "").strip()
    if not value.startswith("/"):
        raise ToolError("path_invalid", "path must be absolute")
    if "\x00" in value:
        raise ToolError("path_invalid", "path contains NUL")
    path = Path(value)
    try:
        resolved = path.resolve(strict=must_exist)
    except FileNotFoundError as exc:
        raise ToolError("file_not_found", f"file not found: {value}") from exc
    except OSError as exc:
        raise ToolError("path_invalid", str(exc)[:200]) from exc
    for root in roots:
        root_path = Path(root).resolve(strict=False)
        try:
            if resolved == root_path or resolved.is_relative_to(root_path):
                return resolved
        except AttributeError:
            if resolved == root_path or str(resolved).startswith(str(root_path) + "/"):
                return resolved
    raise ToolError("path_not_allowed", f"path must stay under {', '.join(roots)}")


def _read_json(path: Path, *, max_bytes: int = MAX_REQUEST_BYTES) -> dict[str, Any]:
    try:
        if path.stat().st_size > max_bytes:
            raise ToolError("request_too_large", f"request exceeds {max_bytes} bytes")
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ToolError("invalid_json", f"invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ToolError("invalid_json", "request must be a JSON object")
    return data


def _write_response(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True), encoding="utf-8")


def _single_readonly_statement(sql: Any) -> str:
    text = str(sql or "").strip()
    if not text:
        raise ToolError("readonly_sql_required", "sql is required")
    if "\x00" in text:
        raise ToolError("readonly_sql_required", "sql contains NUL")
    trimmed = text.rstrip()
    if trimmed.endswith(";"):
        trimmed = trimmed[:-1].rstrip()
    if ";" in trimmed:
        raise ToolError("readonly_sql_required", "only one SQL statement is allowed")
    lowered = trimmed.lstrip().lower()
    if re.match(r"^with\s+recursive\b", lowered, flags=re.IGNORECASE):
        raise ToolError("recursive_cte_not_supported", "WITH RECURSIVE is not supported")
    if not (re.match(r"^select\b", lowered, flags=re.IGNORECASE) or re.match(r"^with\b", lowered, flags=re.IGNORECASE)):
        raise ToolError("readonly_sql_required", "only SELECT or non-recursive WITH ... SELECT is allowed")
    return trimmed


def _coerce_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(parsed, maximum))


def _sqlite_uri(path: Path, *, immutable_snapshot: bool) -> str:
    uri = "file:" + quote(str(path), safe="/") + "?mode=ro"
    if immutable_snapshot:
        uri += "&immutable=1"
    return uri


def _sqlite_open_path(path: Path, *, immutable_snapshot: bool) -> tuple[Path, Path | None]:
    if immutable_snapshot:
        return path, None

    snapshot_dir = _runtime_path(
        f"{WRITE_ROOTS[0]}/.yxdp2_tool_sqlite_snapshot_{uuid.uuid4().hex}",
        roots=WRITE_ROOTS,
        must_exist=False,
    )
    try:
        snapshot_dir.mkdir(parents=True, exist_ok=False)
        target = snapshot_dir / path.name
        shutil.copy2(path, target)
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = Path(str(path) + suffix)
            if sidecar.exists():
                shutil.copy2(sidecar, snapshot_dir / (path.name + suffix))
    except OSError as exc:
        shutil.rmtree(snapshot_dir, ignore_errors=True)
        raise ToolError("sqlite_snapshot_failed", str(exc)[:300]) from exc
    return target, snapshot_dir


def _set_readonly_authorizer(conn: sqlite3.Connection) -> None:
    sqlite_recursive = getattr(sqlite3, "SQLITE_RECURSIVE", None)
    allowed = {
        getattr(sqlite3, "SQLITE_SELECT", -1),
        getattr(sqlite3, "SQLITE_READ", -1),
    }
    function_code = getattr(sqlite3, "SQLITE_FUNCTION", -1)

    def authorizer(action_code: int, arg1: str | None, arg2: str | None, _db: str | None, _source: str | None) -> int:
        if sqlite_recursive is not None and action_code == sqlite_recursive:
            return sqlite3.SQLITE_DENY
        if action_code in allowed:
            return sqlite3.SQLITE_OK
        if action_code == function_code:
            func_name = str(arg1 or arg2 or "").lower()
            if func_name in SAFE_SQL_FUNCTIONS:
                return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    conn.set_authorizer(authorizer)


def _jsonable_value(value: Any, *, max_chars: int) -> tuple[Any, bool]:
    truncated = False
    if value is None or isinstance(value, (bool, int, float)):
        return value, truncated
    if isinstance(value, bytes):
        text = value.hex()
    else:
        text = str(value)
    if len(text) > max_chars:
        text = text[:max_chars] + "...[truncated]"
        truncated = True
    return text, truncated


def _fit_response(payload: dict[str, Any]) -> dict[str, Any]:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    if len(encoded) <= MAX_RESPONSE_CHARS:
        return payload
    rows = payload.get("rows")
    delivery = payload.setdefault("delivery", {})
    delivery["response_rows_omitted"] = len(rows) if isinstance(rows, list) else 0
    delivery["response_chars_limit"] = MAX_RESPONSE_CHARS
    if isinstance(rows, list):
        payload["truncated"] = True
        while rows and len(json.dumps(payload, ensure_ascii=False, sort_keys=True)) > MAX_RESPONSE_CHARS:
            rows.pop()
        payload["row_count"] = len(rows)
        delivery["response_rows_omitted"] -= len(rows)
    if len(json.dumps(payload, ensure_ascii=False, sort_keys=True)) > MAX_RESPONSE_CHARS:
        delivery["response_rows_omitted"] += len(payload.get("rows") or [])
        payload["rows"] = []
        payload["row_count"] = 0
        payload["truncated"] = True
        payload["warning"] = "response_too_large_rows_omitted"
    return payload


def _query_sqlite_readonly(request: dict[str, Any]) -> dict[str, Any]:
    db_path = _runtime_path(request.get("path"), roots=READ_ROOTS)
    sql = _single_readonly_statement(request.get("sql"))
    max_rows = _coerce_int(request.get("max_rows"), default=50, minimum=1, maximum=MAX_ROWS_HARD)
    max_field_chars = _coerce_int(
        request.get("max_field_chars"),
        default=500,
        minimum=1,
        maximum=MAX_FIELD_CHARS_HARD,
    )
    timeout_ms = _coerce_int(request.get("timeout_ms"), default=25_000, minimum=100, maximum=30_000)
    deadline = time.monotonic() + (timeout_ms / 1000.0)
    snapshot_dir: Path | None = None

    try:
        open_path, snapshot_dir = _sqlite_open_path(
            db_path,
            immutable_snapshot=bool(request.get("immutable_snapshot")),
        )
        conn = sqlite3.connect(
            _sqlite_uri(open_path, immutable_snapshot=bool(request.get("immutable_snapshot"))),
            uri=True,
        )
    except sqlite3.Error as exc:
        if snapshot_dir is not None:
            shutil.rmtree(snapshot_dir, ignore_errors=True)
        raise ToolError("sqlite_open_failed", str(exc)[:300]) from exc
    try:
        _set_readonly_authorizer(conn)

        def progress_handler() -> int:
            return 1 if time.monotonic() > deadline else 0

        conn.set_progress_handler(progress_handler, 10_000)
        cur = conn.execute(sql)
        columns = [str(item[0]) for item in (cur.description or [])]
        raw_rows = cur.fetchmany(max_rows + 1)
        more_rows = len(raw_rows) > max_rows
        truncated = more_rows
        raw_rows = raw_rows[:max_rows]
        fields_truncated = 0
        rows: list[list[Any]] = []
        for raw_row in raw_rows:
            row: list[Any] = []
            for value in raw_row:
                json_value, value_truncated = _jsonable_value(value, max_chars=max_field_chars)
                truncated = truncated or value_truncated
                fields_truncated += int(value_truncated)
                row.append(json_value)
            rows.append(row)
        return _fit_response(
            {
                "ok": True,
                "columns": columns,
                "rows": rows,
                "row_count": len(rows),
                "truncated": truncated,
                "delivery": {"row_limit": max_rows, "has_more_rows": more_rows,
                    "field_chars_limit": max_field_chars, "fields_truncated": fields_truncated},
            }
        )
    except sqlite3.OperationalError as exc:
        message = str(exc)
        lower = message.lower()
        if "interrupted" in lower:
            raise ToolError("query_timeout", "query timed out") from exc
        if "no such table" in lower:
            raise ToolError("table_not_found", message[:300]) from exc
        if "not authorized" in lower:
            raise ToolError("readonly_sql_required", message[:300]) from exc
        if "unable to open database file" in lower or "file is not a database" in lower:
            raise ToolError("sqlite_open_failed", message[:300]) from exc
        raise ToolError("sqlite_query_failed", message[:300]) from exc
    except sqlite3.DatabaseError as exc:
        message = str(exc)
        code = "readonly_sql_required" if "not authorized" in message.lower() else "sqlite_query_failed"
        raise ToolError(code, message[:300]) from exc
    finally:
        conn.close()
        if snapshot_dir is not None:
            shutil.rmtree(snapshot_dir, ignore_errors=True)


def _load_json_document(path: Path) -> Any:
    try:
        if path.stat().st_size > MAX_JSON_FILE_BYTES:
            raise ToolError("json_file_too_large", f"{path} exceeds {MAX_JSON_FILE_BYTES} bytes")
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ToolError("invalid_json", f"invalid JSON: {exc}") from exc


def _json_path(parts: Any) -> str:
    out = "$"
    for part in parts:
        if isinstance(part, int):
            out += f"[{part}]"
        elif re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", str(part)):
            out += "." + str(part)
        else:
            out += "[" + json.dumps(str(part), ensure_ascii=False) + "]"
    return out


def _validate_json_schema(request: dict[str, Any]) -> dict[str, Any]:
    data_path = _runtime_path(request.get("data_path"), roots=READ_ROOTS)
    schema_path = _runtime_path(request.get("schema_path"), roots=READ_ROOTS)
    try:
        import jsonschema
    except Exception as exc:  # noqa: BLE001
        raise ToolError("jsonschema_not_installed", str(exc)[:200]) from exc
    data = _load_json_document(data_path)
    schema = _load_json_document(schema_path)
    max_errors = _coerce_int(request.get("max_errors"), default=20, minimum=1, maximum=MAX_ERRORS_HARD)
    try:
        validator_cls = jsonschema.validators.validator_for(schema)
        validator_cls.check_schema(schema)
        validator = validator_cls(schema)
    except jsonschema.SchemaError as exc:
        raise ToolError("invalid_schema", exc.message[:300]) from exc
    errors = []
    for err in sorted(validator.iter_errors(data), key=lambda item: list(item.absolute_path)):
        errors.append({"path": _json_path(err.absolute_path), "message": err.message[:300]})
        if len(errors) >= max_errors:
            break
    return {
        "ok": not errors,
        "error_count": len(errors),
        "errors": errors,
        "truncated": len(errors) >= max_errors,
    }


def _dispatch(request: dict[str, Any]) -> dict[str, Any]:
    operation = str(request.get("operation") or "").strip()
    if operation == "query_sqlite_readonly":
        return _query_sqlite_readonly(request)
    if operation == "validate_json_schema":
        return _validate_json_schema(request)
    raise ToolError("unknown_operation", f"unknown operation: {operation}")


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[1] == "--self-test":
        print(json.dumps({"ok": True, "helper": "tool_runtime_helper"}))
        return 0
    if len(argv) != 3:
        print("usage: tool_runtime_helper.py <request.json> <response.json>", file=sys.stderr)
        return 2
    try:
        request_path = _runtime_path(argv[1], roots=("/work",), must_exist=True)
        response_path = _runtime_path(argv[2], roots=WRITE_ROOTS, must_exist=False)
        request = _read_json(request_path)
        payload = _dispatch(request)
    except ToolError as exc:
        payload = {"ok": False, "error": exc.code, "message": exc.message, **exc.extra}
    except Exception as exc:  # noqa: BLE001
        payload = {"ok": False, "error": "helper_failed", "message": str(exc)[:300]}
    try:
        response_path = _runtime_path(argv[2], roots=WRITE_ROOTS, must_exist=False)
        _write_response(response_path, payload)
    except Exception as exc:  # noqa: BLE001
        print(f"failed to write response: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
