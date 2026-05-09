from __future__ import annotations

from typing import Any

from app.graph.state import GraphState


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
    """PR5 topology stub for the PPI/table-batch rule engine.

    The real five-dimension PPI parser and rule engine land in Step 4. Until
    then, the node intentionally emits no clinical finding.
    """
    table_patient_facts = state.get("table_patient_facts") or []
    if not table_patient_facts:
        return _block(state, message="table_patient_facts_missing")

    state["findings"] = []
    state["per_patient_summary"] = {
        "schema_version": "per_patient_summary_stub_v1",
        "stub": True,
        "patient_count": len(table_patient_facts),
        "patients": [
            {
                "patient_key": str(item.get("patient_key") or f"stub_patient_{idx}"),
                "rule_hit_count": 0,
                "summary_status": "stub_pending_engine",
            }
            for idx, item in enumerate(table_patient_facts, start=1)
            if isinstance(item, dict)
        ],
    }
    return state
