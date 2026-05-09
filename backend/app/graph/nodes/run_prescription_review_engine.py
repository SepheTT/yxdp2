from __future__ import annotations

from typing import Any

from app.graph.state import GraphState
from app.skills_runtime.prescription_review_engine.engine import run_ppi_rule_engine


def _block(state: GraphState, *, message: str, **extra: Any) -> GraphState:
    state.setdefault("flags", {})["blocked"] = True
    error = {
        "node": "run_prescription_review_engine",
        "message": message,
        "error_type": message,
    }
    error.update(extra)
    state.setdefault("errors", []).append(error)
    return state


def run_prescription_review_engine(state: GraphState) -> GraphState:
    """Run deterministic PPI table-batch rule screening."""
    table_patient_facts = state.get("table_patient_facts") or []
    if not table_patient_facts:
        return _block(state, message="table_patient_facts_missing")

    try:
        findings, summary = run_ppi_rule_engine(state)
    except Exception as exc:  # noqa: BLE001 - graph node must fail closed
        return _block(
            state,
            message="prescription_review_engine_failed",
            detail=f"{type(exc).__name__}: {str(exc)[:180]}",
        )

    state["findings"] = findings
    state["per_patient_summary"] = summary
    return state
