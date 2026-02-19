from __future__ import annotations

from app.graph.state import GraphState


def extract_patient_facts(state: GraphState) -> GraphState:
    ctx = state.get("patient_context", {})
    parsed_text = state.get("parsed_text", "")

    patient_facts = {
        "manual_notes": ctx.get("manual_notes"),
        "chief_complaint": ctx.get("chief_complaint"),
        "known_allergies": ctx.get("known_allergies"),
        "comorbidities": ctx.get("comorbidities", []),
        "text_length": len(parsed_text),
    }

    missing_fields: list[str] = []
    if not ctx.get("manual_notes"):
        missing_fields.append("manual_notes")
    if not ctx.get("chief_complaint"):
        missing_fields.append("chief_complaint")

    patient_facts["missing_fields"] = missing_fields
    if missing_fields:
        state.setdefault("flags", {})["insufficient_info"] = True

    state["patient_facts"] = patient_facts
    return state
