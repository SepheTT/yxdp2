"""Rich artifact manifest validation for Default Agent outputs.

C5-mini keeps the manifest as a display declaration. The durable content path
must still be a normal session artifact that can be opened or downloaded.
"""
from __future__ import annotations

import json
import math
import posixpath
import re
from typing import Any, Callable, Optional, TypedDict

from app.services import session_artifact_service as sas

SCHEMA_VERSION = "yxdp2.rich_artifact.v1"
PRODUCER = "default_agent"
SIDECAR_PATH = "artifact_manifest.json"

MAX_MANIFEST_BYTES = 64 * 1024
MAX_TABLE_COLUMNS = 24
MAX_TABLE_ROWS = 500
MAX_TABLE_CELL_CHARS = 1000
MAX_CHART_POINTS = 200
MAX_TITLE_CHARS = 120
MAX_ID_CHARS = 80
MAX_CATEGORY_CHARS = 120
MAX_SERIES_CHARS = 80

_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")

SidecarContentLoader = Callable[[dict[str, Any]], Optional[str]]
ArtifactDownloadableChecker = Callable[[dict[str, Any]], bool]


class RichArtifactSidecarSplit(TypedDict):
    manifest_content: Optional[str]
    sidecar_artifact: Optional[dict[str, Any]]
    user_artifacts: list[dict[str, Any]]
    hidden_sidecar_paths: list[str]
    errors: list[dict[str, Any]]


class RichArtifactValidationResult(TypedDict):
    valid: bool
    entries: list[dict[str, Any]]
    primary_id: Optional[str]
    hidden_sidecar_paths: list[str]
    errors: list[dict[str, Any]]
    metrics: dict[str, Any]


def split_rich_artifact_sidecar(
    *,
    raw_artifacts: list[dict[str, Any]],
    read_sidecar_content: Optional[SidecarContentLoader] = None,
) -> RichArtifactSidecarSplit:
    """Separate the internal rich-artifact sidecar from user-visible artifacts.

    The bridge should receive `user_artifacts`, never the raw list containing
    `/output/artifact_manifest.json`.
    """
    user_artifacts: list[dict[str, Any]] = []
    hidden_paths: list[str] = []
    errors: list[dict[str, Any]] = []
    sidecar: Optional[dict[str, Any]] = None
    manifest_content: Optional[str] = None

    for artifact in raw_artifacts or []:
        if not isinstance(artifact, dict):
            continue
        raw_path = _artifact_effective_path(artifact)
        normalized = normalize_output_path(raw_path)
        if normalized == SIDECAR_PATH:
            hidden_paths.append(normalized)
            if sidecar is not None:
                errors.append(_error("sidecar_duplicate", normalized, "multiple artifact manifests found"))
                continue
            sidecar = artifact
            manifest_content = _extract_inline_content(artifact)
            if manifest_content is None and read_sidecar_content is not None:
                try:
                    manifest_content = read_sidecar_content(artifact)
                except Exception as exc:  # pragma: no cover - defensive contract boundary
                    errors.append(_error("sidecar_content_read_failed", normalized, str(exc)))
            if manifest_content is None:
                errors.append(_error("sidecar_content_missing", normalized, "manifest content was not provided"))
            continue
        user_artifacts.append(artifact)

    return {
        "manifest_content": manifest_content,
        "sidecar_artifact": sidecar,
        "user_artifacts": user_artifacts,
        "hidden_sidecar_paths": hidden_paths,
        "errors": errors,
    }


def parse_rich_artifact_manifest(
    *,
    conn: Any = None,
    session_id: str,
    run_id: str,
    manifest_content: Optional[str],
    sidecar_artifact: Optional[dict[str, Any]],
    raw_artifacts: list[dict[str, Any]],
    tool_result_data: dict[str, Any],
    artifact_metas: list[dict[str, Any]],
    artifact_rows: Optional[list[dict[str, Any]]] = None,
    resolve_artifact_content: Optional[Callable[[dict[str, Any]], str]] = None,
    is_artifact_downloadable: Optional[ArtifactDownloadableChecker] = None,
    sidecar_errors: Optional[list[dict[str, Any]]] = None,
) -> RichArtifactValidationResult:
    """Validate a rich artifact manifest against durable session artifacts.

    This helper intentionally receives `manifest_content` from
    `split_rich_artifact_sidecar(...)`; it must not rediscover the sidecar in
    `tool_result_data["artifacts"]`.
    """
    errors: list[dict[str, Any]] = list(sidecar_errors or [])
    entries: list[dict[str, Any]] = []
    hidden_paths: list[str] = []
    if sidecar_artifact:
        normalized_sidecar = normalize_output_path(_artifact_effective_path(sidecar_artifact))
        if normalized_sidecar:
            hidden_paths.append(normalized_sidecar)

    if not manifest_content:
        errors.append(_error("manifest_missing", SIDECAR_PATH, "rich artifact manifest is missing"))
        return _result(False, entries, None, hidden_paths, errors, {})

    if len(manifest_content.encode("utf-8")) > MAX_MANIFEST_BYTES:
        errors.append(_error("sidecar_oversized", SIDECAR_PATH, "manifest exceeds 64 KiB"))
        return _result(False, entries, None, hidden_paths, errors, {})

    try:
        manifest = json.loads(manifest_content)
    except json.JSONDecodeError as exc:
        errors.append(_error("manifest_json_invalid", SIDECAR_PATH, str(exc)))
        return _result(False, entries, None, hidden_paths, errors, {})

    if not isinstance(manifest, dict):
        errors.append(_error("manifest_shape_invalid", SIDECAR_PATH, "manifest must be an object"))
        return _result(False, entries, None, hidden_paths, errors, {})

    if manifest.get("schema_version") != SCHEMA_VERSION:
        errors.append(_error("schema_version_unsupported", SIDECAR_PATH, "unsupported rich artifact schema"))
    if manifest.get("producer") != PRODUCER:
        errors.append(_error("producer_unsupported", SIDECAR_PATH, "producer must be default_agent"))

    raw_entries = manifest.get("artifacts")
    if not isinstance(raw_entries, list) or not raw_entries:
        errors.append(_error("artifacts_missing", SIDECAR_PATH, "manifest requires artifact entries"))
        return _result(False, entries, None, hidden_paths, errors, {})

    raw_paths = {
        path
        for path in (normalize_output_path(_artifact_effective_path(a)) for a in raw_artifacts or [] if isinstance(a, dict))
        if path and path != SIDECAR_PATH
    }
    rows = artifact_rows if artifact_rows is not None else _load_artifact_rows(conn, session_id)
    meta_ids = {
        str(meta.get("artifact_id") or "")
        for meta in artifact_metas or []
        if isinstance(meta, dict) and meta.get("artifact_id")
    }

    seen_ids: set[str] = set()
    declared_primary_ids: list[str] = []
    renderer_counts: dict[str, int] = {}

    for raw in raw_entries:
        if not isinstance(raw, dict):
            errors.append(_error("entry_shape_invalid", None, "artifact entry must be an object"))
            continue
        entry_errors: list[dict[str, Any]] = []
        base = _validate_base(raw, seen_ids, entry_errors)
        if base is None:
            errors.extend(entry_errors)
            continue
        artifact_id = base["id"]
        seen_ids.add(artifact_id)
        if base["role"] == "primary":
            declared_primary_ids.append(artifact_id)

        validated = _validate_typed_entry(
            raw,
            base,
            session_id=session_id,
            run_id=run_id,
            raw_paths=raw_paths,
            artifact_rows=rows,
            meta_ids=meta_ids,
            conn=conn,
            resolve_artifact_content=resolve_artifact_content,
            is_artifact_downloadable=is_artifact_downloadable,
        )
        if validated["entry"] is None:
            errors.extend(validated["errors"])
            continue
        entries.append(validated["entry"])
        renderer = str(validated["entry"].get("renderer") or "")
        renderer_counts[renderer] = renderer_counts.get(renderer, 0) + 1

    primary_id = _select_primary_id(manifest, entries, declared_primary_ids, errors)
    if primary_id is None and entries:
        errors.append(_error("primary_missing", None, "no valid primary rich artifact selected"))

    metrics = {
        "entry_count": len(entries),
        "declared_entry_count": len(raw_entries),
        "renderer_counts": renderer_counts,
        "hidden_sidecar_count": len(hidden_paths),
    }
    return _result(not errors, entries, primary_id, hidden_paths, errors, metrics)


def normalize_output_path(value: Any) -> Optional[str]:
    raw = str(value or "").strip().replace("\\", "/")
    if not raw:
        return None
    while raw.startswith("/"):
        raw = raw[1:]
    if raw == "output" or raw.startswith("output/"):
        raw = raw[len("output/"):] if raw.startswith("output/") else ""
    if not raw:
        return None
    normalized = posixpath.normpath(raw)
    if normalized in {"", "."}:
        return None
    if normalized.startswith("../") or normalized == ".." or "/../" in normalized:
        return None
    if normalized.startswith("/"):
        return None
    return normalized


def _validate_base(
    raw: dict[str, Any],
    seen_ids: set[str],
    errors: list[dict[str, Any]],
) -> Optional[dict[str, Any]]:
    artifact_id = str(raw.get("id") or "").strip()
    if not artifact_id or len(artifact_id) > MAX_ID_CHARS or not _ID_RE.fullmatch(artifact_id):
        errors.append(_error("artifact_id_invalid", artifact_id or None, "artifact id is invalid"))
        return None
    if artifact_id in seen_ids:
        errors.append(_error("duplicate_entry_id", artifact_id, "artifact id is duplicated"))
        return None
    role = str(raw.get("role") or "").strip()
    if role not in {"primary", "supporting"}:
        errors.append(_error("role_invalid", artifact_id, "role must be primary or supporting"))
        return None
    title = str(raw.get("title") or "").strip()
    if not title or len(title) > MAX_TITLE_CHARS:
        errors.append(_error("title_invalid", artifact_id, "title is required and must be <= 120 chars"))
        return None
    return {"id": artifact_id, "role": role, "title": title}


def _validate_typed_entry(
    raw: dict[str, Any],
    base: dict[str, Any],
    *,
    session_id: str,
    run_id: str,
    raw_paths: set[str],
    artifact_rows: list[dict[str, Any]],
    meta_ids: set[str],
    conn: Any,
    resolve_artifact_content: Optional[Callable[[dict[str, Any]], str]],
    is_artifact_downloadable: Optional[ArtifactDownloadableChecker],
) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    artifact_type = str(raw.get("artifact_type") or "").strip()
    renderer = str(raw.get("renderer") or "").strip()
    expected_renderer = {
        "document": "document.v1",
        "table": "table.v1",
        "chart": "chart.v1",
        "file": "file.v1",
    }.get(artifact_type)
    if not expected_renderer or renderer != expected_renderer:
        return {"entry": None, "errors": [_error("renderer_unsupported", base["id"], "artifact type and renderer do not match")]}

    source = raw.get("source")
    if not isinstance(source, dict):
        return {"entry": None, "errors": [_error("source_invalid", base["id"], "source must be an object")]}

    entry = {
        **base,
        "artifact_type": artifact_type,
        "renderer": renderer,
    }

    if artifact_type == "document":
        row = _validate_path_source(
            source,
            base["id"],
            session_id=session_id,
            run_id=run_id,
            raw_paths=raw_paths,
            artifact_rows=artifact_rows,
            meta_ids=meta_ids,
            require_previewable=True,
            require_readable=True,
            require_downloadable=False,
            conn=conn,
            resolve_artifact_content=resolve_artifact_content,
            is_artifact_downloadable=is_artifact_downloadable,
        )
        if row["error"]:
            return {"entry": None, "errors": [row["error"]]}
        entry["source"] = _path_source(row["path"], row["row"])
        entry["capabilities"] = _capabilities_for("document")
        return {"entry": entry, "errors": errors}

    if artifact_type == "file":
        row = _validate_path_source(
            source,
            base["id"],
            session_id=session_id,
            run_id=run_id,
            raw_paths=raw_paths,
            artifact_rows=artifact_rows,
            meta_ids=meta_ids,
            require_previewable=False,
            require_readable=False,
            require_downloadable=True,
            conn=conn,
            resolve_artifact_content=resolve_artifact_content,
            is_artifact_downloadable=is_artifact_downloadable,
        )
        if row["error"]:
            return {"entry": None, "errors": [row["error"]]}
        entry["source"] = _path_source(row["path"], row["row"])
        entry["capabilities"] = _capabilities_for("file")
        return {"entry": entry, "errors": errors}

    fallback = raw.get("fallback")
    fallback_row = _validate_fallback(
        fallback,
        base["id"],
        session_id=session_id,
        run_id=run_id,
        raw_paths=raw_paths,
        artifact_rows=artifact_rows,
        meta_ids=meta_ids,
        conn=conn,
        resolve_artifact_content=resolve_artifact_content,
        is_artifact_downloadable=is_artifact_downloadable,
    )
    if fallback_row["error"]:
        return {"entry": None, "errors": [fallback_row["error"]]}
    entry["fallback"] = _path_source(fallback_row["path"], fallback_row["row"])

    if artifact_type == "table":
        if source.get("kind") != "inline":
            return {"entry": None, "errors": [_error("table_source_invalid", base["id"], "table.v1 requires inline spec")]}
        spec = _validate_table_spec(source.get("spec"), base["id"])
        if spec["errors"]:
            return {"entry": None, "errors": spec["errors"]}
        entry["source"] = {"kind": "inline", "spec": spec["spec"]}
        entry["capabilities"] = _capabilities_for("table")
        return {"entry": entry, "errors": errors}

    if artifact_type == "chart":
        if source.get("kind") != "inline":
            return {"entry": None, "errors": [_error("chart_source_invalid", base["id"], "chart.v1 requires inline spec")]}
        spec = _validate_chart_spec(source.get("spec"), base["id"])
        if spec["errors"]:
            return {"entry": None, "errors": spec["errors"]}
        entry["source"] = {"kind": "inline", "spec": spec["spec"]}
        entry["capabilities"] = _capabilities_for("chart")
        return {"entry": entry, "errors": errors}

    return {"entry": None, "errors": [_error("artifact_type_unsupported", base["id"], "unsupported artifact type")]}


def _validate_table_spec(spec: Any, artifact_id: str) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    if not isinstance(spec, dict):
        return {"spec": None, "errors": [_error("table_shape_invalid", artifact_id, "table spec must be an object")]}
    columns = spec.get("columns")
    rows = spec.get("rows")
    if not isinstance(columns, list) or not columns or len(columns) > MAX_TABLE_COLUMNS:
        errors.append(_error("table_shape_invalid", artifact_id, "table columns must be 1-24 items"))
        return {"spec": None, "errors": errors}
    if not isinstance(rows, list) or len(rows) > MAX_TABLE_ROWS:
        errors.append(_error("table_shape_invalid", artifact_id, "table rows must be <= 500 items"))
        return {"spec": None, "errors": errors}

    normalized_columns: list[dict[str, str]] = []
    keys: set[str] = set()
    for column in columns:
        if not isinstance(column, dict):
            errors.append(_error("table_shape_invalid", artifact_id, "column must be an object"))
            continue
        key = str(column.get("key") or "").strip()
        label = str(column.get("label") or "").strip()
        value_type = str(column.get("type") or "text").strip()
        if not key or key in keys:
            errors.append(_error("table_shape_invalid", artifact_id, "column keys must be unique"))
            continue
        if value_type not in {"text", "number", "date"}:
            errors.append(_error("table_shape_invalid", artifact_id, "column type is invalid"))
            continue
        keys.add(key)
        normalized_columns.append({"key": key, "label": label or key, "type": value_type})

    normalized_rows: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            errors.append(_error("table_shape_invalid", artifact_id, "row must be an object"))
            continue
        extra = set(str(k) for k in row.keys()) - keys
        if extra:
            errors.append(_error("table_shape_invalid", artifact_id, "row contains undeclared columns"))
            continue
        normalized_row: dict[str, Any] = {}
        for key, value in row.items():
            if isinstance(value, str) and len(value) > MAX_TABLE_CELL_CHARS:
                errors.append(_error("table_shape_invalid", artifact_id, "cell text is too long"))
                continue
            if isinstance(value, (int, float)) and not isinstance(value, bool) and not math.isfinite(float(value)):
                errors.append(_error("table_shape_invalid", artifact_id, "numeric table values must be finite"))
                continue
            if isinstance(value, (str, int, float, bool)) or value is None:
                normalized_row[str(key)] = value
            else:
                errors.append(_error("table_shape_invalid", artifact_id, "cell value type is invalid"))
        normalized_rows.append(normalized_row)

    if errors:
        return {"spec": None, "errors": errors}
    return {"spec": {"columns": normalized_columns, "rows": normalized_rows}, "errors": []}


def _validate_chart_spec(spec: Any, artifact_id: str) -> dict[str, Any]:
    if not isinstance(spec, dict):
        return {"spec": None, "errors": [_error("chart_encoding_invalid", artifact_id, "chart spec must be an object")]}
    chart_kind = str(spec.get("chart_kind") or "").strip()
    data = spec.get("data")
    encoding = spec.get("encoding")
    if chart_kind not in {"bar", "pie", "line"}:
        return {"spec": None, "errors": [_error("chart_encoding_invalid", artifact_id, "chart kind is invalid")]}
    if not isinstance(data, list) or not data or len(data) > MAX_CHART_POINTS:
        return {"spec": None, "errors": [_error("chart_encoding_invalid", artifact_id, "chart data must be 1-200 points")]}
    if not isinstance(encoding, dict):
        return {"spec": None, "errors": [_error("chart_encoding_invalid", artifact_id, "chart encoding is required")]}

    required = ("category", "value") if chart_kind == "pie" else ("x", "y")
    for key in required:
        if not isinstance(encoding.get(key), str) or not str(encoding.get(key)).strip():
            return {"spec": None, "errors": [_error("chart_encoding_invalid", artifact_id, f"missing encoding.{key}")]}

    normalized_data: list[dict[str, Any]] = []
    numeric_key = str(encoding["value"] if chart_kind == "pie" else encoding["y"])
    label_key = str(encoding["category"] if chart_kind == "pie" else encoding["x"])
    series_key = str(encoding.get("series") or "")
    for point in data:
        if not isinstance(point, dict):
            return {"spec": None, "errors": [_error("chart_encoding_invalid", artifact_id, "data point must be an object")]}
        value = point.get(numeric_key)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(float(value)):
            return {"spec": None, "errors": [_error("chart_encoding_invalid", artifact_id, "numeric chart values must be finite numbers")]}
        if chart_kind == "pie" and float(value) < 0:
            return {"spec": None, "errors": [_error("chart_encoding_invalid", artifact_id, "pie chart values must be non-negative")]}
        label = str(point.get(label_key) or "").strip()
        if not label or len(label) > MAX_CATEGORY_CHARS:
            return {"spec": None, "errors": [_error("chart_encoding_invalid", artifact_id, "chart label is invalid")]}
        normalized_point = dict(point)
        if series_key:
            series_label = str(point.get(series_key) or "").strip()
            if len(series_label) > MAX_SERIES_CHARS:
                return {"spec": None, "errors": [_error("chart_encoding_invalid", artifact_id, "series label is too long")]}
        normalized_data.append(normalized_point)

    return {
        "spec": {
            "chart_kind": chart_kind,
            "data": normalized_data,
            "encoding": {k: v for k, v in encoding.items() if isinstance(v, str) and v.strip()},
        },
        "errors": [],
    }


def _validate_fallback(
    fallback: Any,
    artifact_id: str,
    **kwargs: Any,
) -> dict[str, Any]:
    if not isinstance(fallback, dict) or fallback.get("kind") != "path":
        return {"row": None, "path": None, "error": _error("fallback_missing", artifact_id, "fallback path is required")}
    return _validate_path_source(
        fallback,
        artifact_id,
        require_previewable=True,
        require_readable=True,
        require_downloadable=False,
        **kwargs,
    )


def _validate_path_source(
    source: dict[str, Any],
    artifact_id: str,
    *,
    session_id: str,
    run_id: str,
    raw_paths: set[str],
    artifact_rows: list[dict[str, Any]],
    meta_ids: set[str],
    require_previewable: bool,
    require_readable: bool,
    require_downloadable: bool,
    conn: Any,
    resolve_artifact_content: Optional[Callable[[dict[str, Any]], str]],
    is_artifact_downloadable: Optional[ArtifactDownloadableChecker],
) -> dict[str, Any]:
    if source.get("kind") != "path":
        return {"row": None, "path": None, "error": _error("path_source_invalid", artifact_id, "path source is required")}
    path = normalize_output_path(source.get("path"))
    if not path:
        return {"row": None, "path": None, "error": _error("path_outside_output", artifact_id, "path is invalid or outside output")}
    if path == SIDECAR_PATH:
        return {"row": None, "path": None, "error": _error("path_is_internal_sidecar", artifact_id, "manifest sidecar cannot be content")}
    if raw_paths and path not in raw_paths:
        return {"row": None, "path": None, "error": _error("artifact_path_missing", artifact_id, "path was not collected from this run")}
    row = _find_artifact_row(
        artifact_rows,
        session_id=session_id,
        run_id=run_id,
        path=path,
        meta_ids=meta_ids,
    )
    if row is None:
        return {"row": None, "path": path, "error": _error("artifact_row_missing", artifact_id, "matching session artifact row is missing")}
    if require_previewable and not sas.is_artifact_previewable(row):
        return {"row": None, "path": path, "error": _error("fallback_unreadable", artifact_id, "artifact is not previewable")}
    if require_readable:
        content = _resolve_row_content(row, conn=conn, resolver=resolve_artifact_content)
        if not str(content or "").strip():
            return {"row": None, "path": path, "error": _error("fallback_unreadable", artifact_id, "artifact content is empty")}
    if require_downloadable:
        if is_artifact_downloadable is None:
            return {
                "row": None,
                "path": path,
                "error": _error(
                    "file_download_check_missing",
                    artifact_id,
                    "file artifact downloadability checker is required",
                ),
            }
        if not is_artifact_downloadable(row):
            return {"row": None, "path": path, "error": _error("file_not_downloadable", artifact_id, "artifact is not downloadable")}
    return {"row": row, "path": path, "error": None}


def _find_artifact_row(
    rows: list[dict[str, Any]],
    *,
    session_id: str,
    run_id: str,
    path: str,
    meta_ids: set[str],
) -> Optional[dict[str, Any]]:
    if not meta_ids:
        return None
    for row in rows or []:
        if session_id and str(row.get("session_id") or session_id) != session_id:
            continue
        if str(row.get("source_type") or "job_run") != "job_run":
            continue
        if str(row.get("source_run_id") or "") != run_id:
            continue
        if normalize_output_path(row.get("source_artifact_path")) != path:
            continue
        if meta_ids and str(row.get("artifact_id") or "") not in meta_ids:
            continue
        return row
    return None


def _select_primary_id(
    manifest: dict[str, Any],
    entries: list[dict[str, Any]],
    declared_primary_ids: list[str],
    errors: list[dict[str, Any]],
) -> Optional[str]:
    valid_ids = {str(entry.get("id")) for entry in entries}
    manifest_primary = str(manifest.get("primary_artifact_id") or "").strip()
    if manifest_primary:
        if manifest_primary in valid_ids:
            return manifest_primary
        errors.append(_error("primary_missing", manifest_primary, "primary_artifact_id does not reference a valid entry"))
        return None
    valid_primary_ids = [entry_id for entry_id in declared_primary_ids if entry_id in valid_ids]
    if len(valid_primary_ids) == 1:
        return valid_primary_ids[0]
    if len(valid_primary_ids) > 1:
        errors.append(_error("duplicate_primary", None, "multiple primary artifacts are valid"))
    return None


def _load_artifact_rows(conn: Any, session_id: str) -> list[dict[str, Any]]:
    if conn is None:
        return []
    return sas.list_session_artifact_rows(conn, session_id)


def _resolve_row_content(
    row: dict[str, Any],
    *,
    conn: Any,
    resolver: Optional[Callable[[dict[str, Any]], str]],
) -> str:
    if resolver is not None:
        return resolver(row)
    if "content_text" in row and row.get("content_text") is not None:
        return str(row.get("content_text") or "")
    if conn is None:
        return ""
    version = sas.get_version_row(conn, str(row.get("artifact_id")), int(row.get("current_version") or 1))
    if not version:
        return ""
    return sas.resolve_content(conn, version)


def _path_source(path: str, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "path",
        "path": path,
        "artifact_id": row.get("artifact_id"),
        "content_type": row.get("content_type"),
        "title": row.get("title") or path,
    }


def _capabilities_for(artifact_type: str) -> dict[str, Any]:
    if artifact_type == "table":
        return {"copy": "data", "download": "fallback", "edit": "none", "export": ["csv", "json"], "viewSource": True}
    if artifact_type == "chart":
        return {"copy": "data", "download": "image", "edit": "none", "export": ["png", "svg", "json"], "viewSource": True}
    if artifact_type == "file":
        return {"copy": "none", "download": "fallback", "edit": "none", "export": [], "viewSource": False}
    return {"copy": "rendered", "download": "fallback", "edit": "fallback", "export": ["pdf", "docx"], "viewSource": True}


def _artifact_effective_path(artifact: dict[str, Any]) -> str:
    return str(artifact.get("path") or artifact.get("name") or "").strip()


def _extract_inline_content(artifact: dict[str, Any]) -> Optional[str]:
    for key in ("content", "content_text", "text", "data"):
        value = artifact.get(key)
        if isinstance(value, str):
            return value
    return None


def _error(code: str, target: Optional[str], message: str) -> dict[str, Any]:
    return {"code": code, "target": target, "message": message}


def _result(
    valid: bool,
    entries: list[dict[str, Any]],
    primary_id: Optional[str],
    hidden_sidecar_paths: list[str],
    errors: list[dict[str, Any]],
    metrics: dict[str, Any],
) -> RichArtifactValidationResult:
    return {
        "valid": valid,
        "entries": entries,
        "primary_id": primary_id,
        "hidden_sidecar_paths": hidden_sidecar_paths,
        "errors": errors,
        "metrics": metrics,
    }
