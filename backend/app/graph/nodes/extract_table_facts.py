from __future__ import annotations

from typing import Any

from app.graph.state import GraphState


def _block(state: GraphState, *, message: str, **extra: Any) -> GraphState:
    state.setdefault("flags", {})["blocked"] = True
    error = {
        "node": "extract_table_facts",
        "message": message,
        "error_type": message,
    }
    error.update(extra)
    state.setdefault("errors", []).append(error)
    return state


def extract_table_facts(state: GraphState) -> GraphState:
    """PR5 topology stub for table patient grouping and normalization."""
    sheet = state.get("expanded_table_sheet")
    if not isinstance(sheet, dict) or not sheet:
        return _block(state, message="expanded_table_sheet_missing")

    source_file_id = sheet.get("source_file_id")
    state["table_patient_facts"] = [
        {
            "patient_key": "stub_patient_1",
            "source_file_id": source_file_id,
            "source_file_name": sheet.get("source_file_name"),
            "row_count": 0,
            "fact_status": "stub_pending_parser",
            "normalized_fields": {},
        }
    ]
    return state
