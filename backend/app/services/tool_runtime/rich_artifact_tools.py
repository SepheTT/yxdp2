from __future__ import annotations

import json
import re
from pathlib import PurePosixPath
from typing import Any

from app.services.artifact_file_validation import validate_text_file_content_target
from app.services.rich_artifact_manifest import (
    MAX_CHART_POINTS,
    MAX_MANIFEST_BYTES,
    MAX_TABLE_CELL_CHARS,
    MAX_TABLE_COLUMNS,
    MAX_TABLE_ROWS,
    PRODUCER,
    SCHEMA_VERSION,
    SIDECAR_PATH,
    normalize_output_path,
)
from app.services.tool_runtime.registry import Realm, ToolBuilder, ToolDispatchResult, ToolSpec
from app.services.tool_runtime.sandbox_tool_display import runtime_filename_only


CREATE_RICH_ARTIFACT_TOOL_NAME = "create_rich_artifact"

_WRITE_FILE_MAX_CHARS = 256 * 1024
_SAFE_OUTPUT_PATH_RE = r"^(?:(?:/output/|output/)|(?=[^/]))(?!.*(?:^|/)\.\.(?:/|$))(?!.*(?:^|/)\.(?:/|$)).+"
_OUTPUT_PATH_RE = _SAFE_OUTPUT_PATH_RE
_TEXT_FALLBACK_RE = rf"{_SAFE_OUTPUT_PATH_RE}\.(md|markdown|txt)$"
_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")


def _chart_schema(kind: str, required_keys: tuple[str, ...], *, optional: tuple[str, ...] = ()) -> dict[str, Any]:
    properties = {
        key: {"type": "string", "minLength": 1}
        for key in [*required_keys, *optional]
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["chart_kind", "data", "encoding"],
        "properties": {
            "chart_kind": {"const": kind},
            "data": {"type": "array", "minItems": 1, "maxItems": MAX_CHART_POINTS},
            "encoding": {
                "type": "object",
                "additionalProperties": False,
                "required": list(required_keys),
                "properties": properties,
            },
        },
    }


CREATE_RICH_ARTIFACT_SCHEMA: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": CREATE_RICH_ARTIFACT_TOOL_NAME,
        "description": (
            "Create a Default Agent rich artifact by writing a durable /output fallback "
            "and the internal /output/artifact_manifest.json display declaration. "
            "Use for chart, table, document/report, or downloadable file outputs. "
            "For CSV, TSV, JSON, TXT, source data, or other text downloads, "
            "call this tool with artifact_type='file' instead of only calling write_file. "
            "For binary deliverables such as PPTX, DOCX, XLSX, or PDF, generate a real file "
            "first and pass file_path; do not pass file_content for those extensions. "
            "For charts, use bar for category comparison, pie for composition/share, "
            "and line for trends; line charts can include encoding.series for multi-group trends."
        ),
        "parameters": {
            "type": "object",
            "oneOf": [
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["artifact_type", "title", "fallback_path", "fallback_markdown"],
                    "properties": {
                        "artifact_type": {"const": "document"},
                        "title": {"type": "string", "minLength": 1, "maxLength": 120},
                        "fallback_path": {"type": "string", "pattern": _TEXT_FALLBACK_RE},
                        "fallback_markdown": {"type": "string", "minLength": 1},
                    },
                },
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["artifact_type", "title", "fallback_path", "fallback_markdown", "table"],
                    "properties": {
                        "artifact_type": {"const": "table"},
                        "title": {"type": "string", "minLength": 1, "maxLength": 120},
                        "fallback_path": {"type": "string", "pattern": _TEXT_FALLBACK_RE},
                        "fallback_markdown": {"type": "string", "minLength": 1},
                        "table": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["columns", "rows"],
                            "properties": {
                                "columns": {
                                    "type": "array",
                                    "minItems": 1,
                                    "maxItems": MAX_TABLE_COLUMNS,
                                    "items": {
                                        "type": "object",
                                        "additionalProperties": False,
                                        "required": ["key", "label"],
                                        "properties": {
                                            "key": {"type": "string", "minLength": 1, "maxLength": 80},
                                            "label": {"type": "string", "minLength": 1, "maxLength": 120},
                                            "type": {"enum": ["text", "number", "date"]},
                                        },
                                    },
                                },
                                "rows": {
                                    "type": "array",
                                    "maxItems": MAX_TABLE_ROWS,
                                    "items": {
                                        "type": "object",
                                        "additionalProperties": {"type": ["string", "number", "boolean", "null"]},
                                    },
                                },
                            },
                        },
                    },
                },
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["artifact_type", "title", "fallback_path", "fallback_markdown", "chart"],
                    "properties": {
                        "artifact_type": {"const": "chart"},
                        "title": {"type": "string", "minLength": 1, "maxLength": 120},
                        "fallback_path": {"type": "string", "pattern": _TEXT_FALLBACK_RE},
                        "fallback_markdown": {"type": "string", "minLength": 1},
                        "chart": {
                            "type": "object",
                            "additionalProperties": False,
                            "oneOf": [
                                _chart_schema("bar", ("x", "y"), optional=("series",)),
                                _chart_schema("line", ("x", "y"), optional=("series",)),
                                _chart_schema("pie", ("category", "value")),
                            ],
                        },
                    },
                },
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["artifact_type", "title"],
                    "properties": {
                        "artifact_type": {
                            "const": "file",
                            "description": "Use for downloadable deliverables. file_content is only for text files; binary formats must use file_path.",
                        },
                        "title": {"type": "string", "minLength": 1, "maxLength": 120},
                        "file_path": {
                            "type": "string",
                            "pattern": _OUTPUT_PATH_RE,
                            "description": "Existing /output file to publish as the downloadable artifact.",
                        },
                        "file_content": {
                            "type": "string",
                            "description": "Text file body to write in this call. Do not use for PPTX, DOCX, XLSX, PDF, or other binary formats.",
                        },
                        "output_path": {
                            "type": "string",
                            "pattern": _OUTPUT_PATH_RE,
                            "description": "Target /output path for file_content, for example /output/medication-details.csv.",
                        },
                    },
                    "anyOf": [
                        {"required": ["file_path"]},
                        {"required": ["file_content", "output_path"]},
                    ],
                },
            ],
        },
    },
}


def build_rich_artifact_tool_specs() -> list[ToolSpec]:
    return [
        ToolSpec(
            name=CREATE_RICH_ARTIFACT_TOOL_NAME,
            realm=Realm.SANDBOX,
            access="write",
            side_effect=True,
            mints_evidence=False,
        )
    ]


def build_rich_artifact_tool_catalog() -> dict[str, ToolBuilder]:
    return {
        CREATE_RICH_ARTIFACT_TOOL_NAME: ToolBuilder(
            schema=CREATE_RICH_ARTIFACT_SCHEMA,
            build_executor=lambda _run_ctx, dispatch_ctx: (
                lambda args: _create_rich_artifact(args, dispatch_ctx=dispatch_ctx)
            ),
            redact_args=redact_create_rich_artifact_args,
            display_projection=display_create_rich_artifact,
        )
    }


def redact_create_rich_artifact_args(args: dict[str, Any]) -> dict[str, Any]:
    redacted = dict(args or {})
    if isinstance(redacted.get("fallback_markdown"), str):
        redacted["fallback_markdown"] = {"chars": len(redacted["fallback_markdown"])}
    if isinstance(redacted.get("file_content"), str):
        redacted["file_content"] = {"chars": len(redacted["file_content"])}
    table = redacted.get("table")
    if isinstance(table, dict):
        table_copy = dict(table)
        rows = table_copy.get("rows")
        if isinstance(rows, list):
            table_copy["rows"] = {"row_count": len(rows)}
        redacted["table"] = table_copy
    elif isinstance(table, str):
        parsed_table = _coerce_object(table)
        rows = parsed_table.get("rows") if isinstance(parsed_table, dict) else None
        redacted["table"] = {"row_count": len(rows)} if isinstance(rows, list) else {"chars": len(table)}
    chart = redacted.get("chart")
    if isinstance(chart, dict):
        chart_copy = dict(chart)
        data = chart_copy.get("data")
        if isinstance(data, list):
            chart_copy["data"] = {"point_count": len(data)}
        redacted["chart"] = chart_copy
    elif isinstance(chart, str):
        parsed_chart = _coerce_object(chart)
        data = parsed_chart.get("data") if isinstance(parsed_chart, dict) else None
        redacted["chart"] = {"point_count": len(data)} if isinstance(data, list) else {"chars": len(chart)}
    return redacted


def display_create_rich_artifact(args: dict[str, Any], payload: dict[str, Any] | None = None) -> dict[str, str]:
    payload = payload if isinstance(payload, dict) else {}
    artifact_type = str(args.get("artifact_type") or payload.get("artifact_type") or "").strip()
    title = str(args.get("title") or payload.get("title") or "").strip()
    fallback = str(
        args.get("fallback_path")
        or args.get("file_path")
        or args.get("output_path")
        or payload.get("fallback_path")
        or payload.get("file_path")
        or ""
    ).strip()
    summary = " · ".join(part for part in (title, artifact_type, runtime_filename_only(fallback)) if part)
    return {"display_title": "创建 Artifact", "display_summary": summary or "生成可展示结果"}


def _create_rich_artifact(args: dict[str, Any], *, dispatch_ctx: Any) -> ToolDispatchResult:
    artifact_type = str((args or {}).get("artifact_type") or "").strip()
    if artifact_type == "document" and getattr(dispatch_ctx, "rich_document_primary_started", False):
        return ToolDispatchResult(
            {
                "ok": False,
                "error": "primary_rich_artifact_already_started",
                "message": "a live document draft is already active for this run",
            }
        )
    session = dispatch_ctx.require_session(f"tool:{CREATE_RICH_ARTIFACT_TOOL_NAME}")
    result = _build_rich_artifact_files(args)
    if not result["ok"]:
        return ToolDispatchResult(result)

    required_path = result.pop("_requires_existing_path", None)
    if required_path and not _runtime_file_exists(session, required_path):
        return ToolDispatchResult(
            {
                "ok": False,
                "error": "file_not_found",
                "message": "file_path must reference an existing /output file",
                "path": required_path,
            }
        )

    writes = result.pop("_writes")
    pre_existing = {path: _runtime_file_exists(session, path) for path, _content in writes}
    for path, existed in pre_existing.items():
        if existed and normalize_output_path(path) != SIDECAR_PATH:
            return ToolDispatchResult(
                {
                    "ok": False,
                    "error": "file_already_exists",
                    "message": "output path already exists; use file_path to publish an existing file",
                    "path": path,
                }
            )

    written_paths: list[str] = []
    for path, content in writes:
        ok, err = session.write_text_file(path, content, append=False)
        if not ok:
            _rollback_new_files(session, written_paths, pre_existing)
            return ToolDispatchResult(
                {
                    "ok": False,
                    "error": "write_failed",
                    "message": err or "failed to write rich artifact file",
                    "path": path,
                }
            )
        written_paths.append(path)
    if artifact_type == "document":
        dispatch_ctx.rich_document_primary_published = True
    return ToolDispatchResult(result)


def _build_rich_artifact_files(args: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(args, dict):
        return _error("args_invalid", "arguments must be an object")

    artifact_type = str(args.get("artifact_type") or "").strip()
    title = str(args.get("title") or "").strip()
    if artifact_type not in {"document", "table", "chart", "file"}:
        return _error("artifact_type_invalid", "artifact_type must be document, table, chart, or file")
    if not title or len(title) > 120:
        return _error("title_invalid", "title is required and must be <= 120 chars")

    if artifact_type == "file":
        return _build_file_artifact(args, title=title)

    fallback_content = str(args.get("fallback_markdown") or "")
    if not fallback_content.strip():
        return _error("fallback_missing", "fallback_markdown is required")
    if len(fallback_content) > _WRITE_FILE_MAX_CHARS:
        return _error("fallback_too_large", f"fallback_markdown exceeds {_WRITE_FILE_MAX_CHARS} chars")
    fallback = _normalize_text_fallback_path(args.get("fallback_path"))
    if not fallback["ok"]:
        return fallback

    rel_path = fallback["path"]
    entry_id = _entry_id(title, artifact_type, rel_path)
    renderer = f"{artifact_type}.v1"
    entry: dict[str, Any] = {
        "id": entry_id,
        "role": "primary",
        "title": title,
        "artifact_type": artifact_type,
        "renderer": renderer,
    }

    if artifact_type == "document":
        entry["source"] = {"kind": "path", "path": rel_path}
    elif artifact_type == "table":
        table = _normalize_table_spec(args.get("table"))
        if not table["ok"]:
            return table
        entry["source"] = {"kind": "inline", "spec": table["spec"]}
        entry["fallback"] = {"kind": "path", "path": rel_path, "required": True}
    elif artifact_type == "chart":
        chart = _normalize_chart_spec(args.get("chart"))
        if not chart["ok"]:
            return chart
        entry["source"] = {"kind": "inline", "spec": chart["spec"]}
        entry["fallback"] = {"kind": "path", "path": rel_path, "required": True}

    manifest = _manifest(entry_id, entry)
    manifest_json = json.dumps(manifest, ensure_ascii=False, separators=(",", ":"))
    if len(manifest_json.encode("utf-8")) > MAX_MANIFEST_BYTES:
        return _error("manifest_too_large", f"manifest exceeds {MAX_MANIFEST_BYTES} bytes")

    return {
        "ok": True,
        "artifact_type": artifact_type,
        "title": title,
        "fallback_path": f"/output/{rel_path}",
        "manifest_path": f"/output/{SIDECAR_PATH}",
        "renderer": renderer,
        "entry_id": entry_id,
        "content_chars": len(fallback_content),
        "_writes": [
            (f"/output/{rel_path}", fallback_content),
            (f"/output/{SIDECAR_PATH}", manifest_json),
        ],
    }


def _build_file_artifact(args: dict[str, Any], *, title: str) -> dict[str, Any]:
    raw_path = args.get("file_path") or args.get("output_path")
    normalized = _normalize_output_path(raw_path)
    if not normalized["ok"]:
        return normalized
    rel_path = normalized["path"]
    if rel_path == SIDECAR_PATH:
        return _error("path_is_internal_sidecar", "artifact_manifest.json is internal")

    writes: list[tuple[str, str]] = []
    file_content = args.get("file_content")
    requires_existing_path = False
    if args.get("file_path"):
        if file_content is not None:
            return _error("file_args_invalid", "use either file_path or file_content/output_path")
        requires_existing_path = True
    else:
        if not isinstance(file_content, str):
            return _error("file_content_missing", "file_content is required with output_path")
        if len(file_content) > _WRITE_FILE_MAX_CHARS:
            return _error("file_too_large", f"file_content exceeds {_WRITE_FILE_MAX_CHARS} chars")
        target_validation = validate_text_file_content_target(rel_path)
        if not target_validation.valid:
            return _error(target_validation.reason, "file_content may only create text-like output files")
        writes.append((f"/output/{rel_path}", file_content))

    entry_id = _entry_id(title, "file", rel_path)
    entry = {
        "id": entry_id,
        "role": "primary",
        "title": title,
        "artifact_type": "file",
        "renderer": "file.v1",
        "source": {"kind": "path", "path": rel_path},
    }
    manifest_json = json.dumps(_manifest(entry_id, entry), ensure_ascii=False, separators=(",", ":"))
    if len(manifest_json.encode("utf-8")) > MAX_MANIFEST_BYTES:
        return _error("manifest_too_large", f"manifest exceeds {MAX_MANIFEST_BYTES} bytes")
    writes.append((f"/output/{SIDECAR_PATH}", manifest_json))
    result = {
        "ok": True,
        "artifact_type": "file",
        "title": title,
        "file_path": f"/output/{rel_path}",
        "manifest_path": f"/output/{SIDECAR_PATH}",
        "renderer": "file.v1",
        "entry_id": entry_id,
        "_writes": writes,
    }
    if requires_existing_path:
        result["_requires_existing_path"] = f"/output/{rel_path}"
    return result


def _runtime_file_exists(session: Any, runtime_path: str) -> bool:
    rel_path = normalize_output_path(runtime_path)
    if not rel_path:
        return False
    ok, entries, _err = session.list_directory("/output", recursive=True, max_entries=5000)
    if not ok:
        return False
    return any(
        isinstance(entry, dict)
        and entry.get("type") == "file"
        and normalize_output_path(entry.get("path")) == rel_path
        for entry in entries
    )


def _rollback_new_files(session: Any, written_paths: list[str], pre_existing: dict[str, bool]) -> None:
    delete_runtime_file = getattr(session, "delete_runtime_file", None)
    if not callable(delete_runtime_file):
        return
    for path in reversed(written_paths):
        if pre_existing.get(path):
            continue
        try:
            delete_runtime_file(path)
        except Exception:
            pass


def _manifest(primary_id: str, entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "producer": PRODUCER,
        "primary_artifact_id": primary_id,
        "artifacts": [entry],
    }


def _normalize_output_path(value: Any) -> dict[str, Any]:
    raw = str(value or "").strip().replace("\\", "/")
    if raw.startswith("/") and not raw.startswith("/output/"):
        return _error("path_outside_output", "path must be under /output")
    if not raw.startswith("/output/") and not raw.startswith("output/"):
        raw = f"output/{raw}"
    normalized = normalize_output_path(raw)
    if not normalized:
        return _error("path_outside_output", "path is invalid or outside /output")
    return {"ok": True, "path": normalized}


def _normalize_text_fallback_path(value: Any) -> dict[str, Any]:
    normalized = _normalize_output_path(value)
    if not normalized["ok"]:
        return normalized
    path = normalized["path"]
    if path == SIDECAR_PATH:
        return _error("path_is_internal_sidecar", "artifact_manifest.json is internal")
    if PurePosixPath(path).suffix.lower() not in {".md", ".markdown", ".txt"}:
        return _error("fallback_ext_unsupported", "document/table/chart fallback must be .md, .markdown, or .txt")
    return normalized


def _normalize_table_spec(value: Any) -> dict[str, Any]:
    value = _coerce_object(value)
    if not isinstance(value, dict):
        return _error("table_shape_invalid", "table must be an object")
    columns = value.get("columns")
    rows = value.get("rows")
    if not isinstance(columns, list) or not columns or len(columns) > MAX_TABLE_COLUMNS:
        return _error("table_shape_invalid", "table columns must be 1-24 items")
    if not isinstance(rows, list) or len(rows) > MAX_TABLE_ROWS:
        return _error("table_shape_invalid", "table rows must be <= 500 items")

    keys: set[str] = set()
    normalized_columns: list[dict[str, str]] = []
    for column in columns:
        if not isinstance(column, dict):
            return _error("table_shape_invalid", "column must be an object")
        key = str(column.get("key") or "").strip()
        label = str(column.get("label") or "").strip()
        value_type = str(column.get("type") or "text").strip()
        if not key or len(key) > 80 or key in keys:
            return _error("table_shape_invalid", "column keys must be unique and <= 80 chars")
        if not label or len(label) > 120:
            return _error("table_shape_invalid", "column label is required and must be <= 120 chars")
        if value_type not in {"text", "number", "date"}:
            return _error("table_shape_invalid", "column type is invalid")
        keys.add(key)
        normalized_columns.append({"key": key, "label": label, "type": value_type})

    normalized_rows: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            return _error("table_shape_invalid", "row must be an object")
        if set(row.keys()) - keys:
            return _error("table_shape_invalid", "row contains undeclared columns")
        normalized_row: dict[str, Any] = {}
        for key, cell in row.items():
            if isinstance(cell, str):
                if len(cell) > MAX_TABLE_CELL_CHARS:
                    return _error("table_shape_invalid", "cell text is too long")
                normalized_row[str(key)] = cell
            elif isinstance(cell, bool) or cell is None:
                normalized_row[str(key)] = cell
            elif isinstance(cell, (int, float)):
                if cell != cell or cell in {float("inf"), float("-inf")}:
                    return _error("table_shape_invalid", "numeric table values must be finite")
                normalized_row[str(key)] = cell
            else:
                return _error("table_shape_invalid", "cell value type is invalid")
        normalized_rows.append(normalized_row)
    return {"ok": True, "spec": {"columns": normalized_columns, "rows": normalized_rows}}


def _normalize_chart_spec(value: Any) -> dict[str, Any]:
    value = _coerce_object(value)
    if not isinstance(value, dict):
        return _error("chart_encoding_invalid", "chart must be an object")
    chart_kind = str(value.get("chart_kind") or "").strip()
    data = value.get("data")
    encoding = value.get("encoding")
    if chart_kind not in {"bar", "pie", "line"}:
        return _error("chart_encoding_invalid", "chart_kind must be bar, pie, or line")
    if not isinstance(data, list) or not data or len(data) > MAX_CHART_POINTS:
        return _error("chart_encoding_invalid", "chart data must be 1-200 points")
    if not isinstance(encoding, dict):
        return _error("chart_encoding_invalid", "chart encoding is required")

    label_key = str(encoding.get("category" if chart_kind == "pie" else "x") or "").strip()
    numeric_key = str(encoding.get("value" if chart_kind == "pie" else "y") or "").strip()
    if not label_key or not numeric_key:
        return _error("chart_encoding_invalid", "chart encoding is missing required keys")

    normalized_data: list[dict[str, Any]] = []
    for point in data:
        if not isinstance(point, dict):
            return _error("chart_encoding_invalid", "data point must be an object")
        value = point.get(numeric_key)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return _error("chart_encoding_invalid", "numeric chart values must be JSON numbers")
        if value != value or value in {float("inf"), float("-inf")}:
            return _error("chart_encoding_invalid", "numeric chart values must be finite")
        if chart_kind == "pie" and value < 0:
            return _error("chart_encoding_invalid", "pie chart values must be non-negative")
        label = str(point.get(label_key) or "").strip()
        if not label or len(label) > 120:
            return _error("chart_encoding_invalid", "chart label is invalid")
        normalized_data.append(dict(point))

    normalized_encoding = {
        key: str(val).strip()
        for key, val in encoding.items()
        if key in {"x", "y", "series", "category", "value"} and str(val or "").strip()
    }
    return {
        "ok": True,
        "spec": {
            "chart_kind": chart_kind,
            "data": normalized_data,
            "encoding": normalized_encoding,
        },
    }


def _entry_id(title: str, artifact_type: str, path: str) -> str:
    raw = f"{PurePosixPath(path).stem}-{artifact_type}".lower()
    slug = re.sub(r"[^a-z0-9._-]+", "-", raw).strip("-._")
    if not slug:
        slug = f"{artifact_type}-artifact"
    slug = slug[:80].strip("-._") or f"{artifact_type}-artifact"
    return slug if _ID_RE.fullmatch(slug) else f"{artifact_type}-artifact"


def _coerce_object(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    raw = value.strip()
    if not raw:
        return value
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return value
    return parsed if isinstance(parsed, dict) else value


def _error(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": code, "message": message, **extra}
