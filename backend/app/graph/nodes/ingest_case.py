from __future__ import annotations

from app.graph.state import GraphState


REVIEW_TYPE_SET = {
    "stroke_medication_review",
    "pneumonia_medication_review",
    "ppi_medication_review",
    "antibiotic_medication_review",
    "medication_analysis_case_review",
    "chart_qc_case_review",
}


def ingest_case(state: GraphState) -> GraphState:
    flags = state.setdefault("flags", {})
    errors = state.setdefault("errors", [])

    if not state.get("files"):
        flags["blocked"] = True
        errors.append({"node": "ingest_case", "message": "missing uploaded files"})
        return state

    review_types = state.get("review_types", [])
    if not review_types:
        flags["blocked"] = True
        errors.append({"node": "ingest_case", "message": "review_types is required"})
        return state

    unsupported = [item for item in review_types if item not in REVIEW_TYPE_SET]
    if unsupported:
        flags["blocked"] = True
        errors.append({"node": "ingest_case", "message": f"unsupported review_types: {unsupported}"})

    return state
