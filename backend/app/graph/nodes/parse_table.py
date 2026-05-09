from __future__ import annotations

from pathlib import Path
from typing import Any

from app.graph.state import GraphState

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
    """PR5 topology stub for clinical_table_batch parsing.

    Real workbook parsing, merged-cell recovery, and cell provenance are Step 4.
    This node only proves the graph branch can carry a table-shaped payload.
    """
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

    state["expanded_table_sheet"] = {
        "schema_version": "table_sheet_stub_v1",
        "stub": True,
        "source_file_id": file_item.get("file_id") or file_item.get("source_file_id"),
        "source_file_name": name,
        "parser_preset": (state.get("preloaded_skill_config") or {}).get("parser_preset") or {},
        "sheets": [],
        "rows": [],
        "cell_provenance": [],
    }
    return state
