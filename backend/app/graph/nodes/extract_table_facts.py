from __future__ import annotations

from typing import Any

from app.graph.state import GraphState
from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts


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
    """Normalize parsed table rows into patient-level prescription facts."""
    sheet = state.get("expanded_table_sheet")
    if not isinstance(sheet, dict) or not sheet:
        return _block(state, message="expanded_table_sheet_missing")

    try:
        patients, metrics = build_table_patient_facts(sheet)
    except Exception as exc:  # noqa: BLE001 - graph node must fail closed
        return _block(
            state,
            message="table_patient_fact_extraction_failed",
            detail=f"{type(exc).__name__}: {str(exc)[:180]}",
        )
    if not patients:
        return _block(state, message="table_patient_facts_empty")

    state["table_patient_facts"] = patients
    rates = sheet.setdefault("parse_layer_pass_rate", {})
    if isinstance(rates, dict):
        rates.update(metrics)
    return state
