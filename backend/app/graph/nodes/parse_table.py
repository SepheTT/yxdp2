from __future__ import annotations

from pathlib import Path
from typing import Any

from app.core.storage import require_local_path
from app.graph.state import GraphState
from app.skills_runtime.prescription_review_engine.table_parser import parse_table_file

_TABLE_FILE_SUFFIXES = {".xlsx", ".xls", ".csv"}


def _block(state: GraphState, *, message: str, **extra: Any) -> GraphState:
    state.setdefault("flags", {})["blocked"] = True
    error = {
        "node": "parse_table",
        "message": message,
        "error_type": message,
    }
    error.update(extra)
    state.setdefault("errors", []).append(error)
    return state


def parse_table(state: GraphState) -> GraphState:
    """Parse a run-scoped prescription table into row records with cell provenance."""
    files = state.get("files") or []
    if len(files) != 1:
        return _block(state, message="table_batch_single_file_required", file_count=len(files))

    file_item = files[0] or {}
    name = str(
        file_item.get("original_name")
        or file_item.get("file_name")
        or file_item.get("name")
        or file_item.get("path")
        or ""
    )
    suffix = Path(name).suffix.lower()
    if suffix not in _TABLE_FILE_SUFFIXES:
        return _block(state, message="table_batch_file_type_required", file_name=name)

    try:
        path = require_local_path(file_item)
        parser_preset = (state.get("preloaded_skill_config") or {}).get("parser_preset") or {}
        source_file_id = str(file_item.get("file_id") or file_item.get("source_file_id") or "").strip()
        if not source_file_id:
            return _block(state, message="table_batch_file_id_required", file_name=name)
        sheet = parse_table_file(path, file_id=source_file_id, file_name=name, parser_preset=parser_preset)
    except Exception as exc:  # noqa: BLE001 - graph node must fail closed
        return _block(
            state,
            message="table_batch_parse_failed",
            file_name=name,
            detail=f"{type(exc).__name__}: {str(exc)[:180]}",
        )

    diagnostics = sheet.get("parser_diagnostics") if isinstance(sheet, dict) else {}
    if not sheet.get("rows"):
        return _block(state, message="table_batch_no_data_rows", file_name=name)
    if isinstance(diagnostics, dict) and diagnostics.get("required_column_hit_count") != diagnostics.get("required_column_count"):
        return _block(
            state,
            message="table_batch_required_columns_missing",
            file_name=name,
            mapped_column_keys=diagnostics.get("mapped_column_keys") or [],
        )
    for warning in sheet.get("parser_warnings") or []:
        if isinstance(warning, dict):
            state.setdefault("warnings", []).append({"node": "parse_table", **warning})

    state["expanded_table_sheet"] = sheet
    return state
