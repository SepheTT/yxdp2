from __future__ import annotations

from app.graph.state import GraphState


def synth_clinical_facts_for_table(state: GraphState) -> GraphState:
    """Build a minimal clinical_facts-compatible envelope for table-batch stubs."""
    table_patient_facts = state.get("table_patient_facts") or []
    state["clinical_decision_facts"] = {
        "source": "clinical_table_batch_stub",
        "patient_count": len(table_patient_facts),
        "parser_status": "stub_pending_step4",
        "table_patient_keys": [
            str(item.get("patient_key") or "")
            for item in table_patient_facts
            if isinstance(item, dict) and item.get("patient_key")
        ],
    }
    return state
