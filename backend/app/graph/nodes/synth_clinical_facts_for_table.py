from __future__ import annotations

from app.graph.state import GraphState


def synth_clinical_facts_for_table(state: GraphState) -> GraphState:
    """Build a clinical-facts envelope for table-batch deterministic screening."""
    table_patient_facts = state.get("table_patient_facts") or []
    prescription_count = sum(
        len(item.get("prescriptions") or [])
        for item in table_patient_facts
        if isinstance(item, dict)
    )
    state["clinical_decision_facts"] = {
        "source": "clinical_table_batch",
        "patient_count": len(table_patient_facts),
        "prescription_count": prescription_count,
        "parser_status": "normalized",
        "table_patient_keys": [
            str(item.get("patient_key") or item.get("patient_id") or "")
            for item in table_patient_facts
            if isinstance(item, dict) and (item.get("patient_key") or item.get("patient_id"))
        ],
    }
    return state
