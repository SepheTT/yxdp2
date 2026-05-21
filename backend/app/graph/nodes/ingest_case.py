from __future__ import annotations

import logging
import sys

from app.graph.state import GraphState

_logger = logging.getLogger(__name__)


REVIEW_TYPE_SET = {
    "stroke_medication_review",
    "pneumonia_medication_review",
    "ppi_medication_review",
    "antibiotic_medication_review",
    "medication_analysis_case_review",
    "pharma_education_case_review",
    "chart_qc_case_review",
    "followup_plan",
}


def ingest_case(state: GraphState) -> GraphState:
    flags = state.setdefault("flags", {})
    errors = state.setdefault("errors", [])

    rt = state.get("review_types")
    msg = (
        f"[INGEST_DEBUG] run_id={state.get('run_id')} "
        f"review_types={rt!r} "
        f"set={sorted(REVIEW_TYPE_SET)} "
        f"set_len={len(REVIEW_TYPE_SET)} "
        f"chart_qc_in_set={'chart_qc_case_review' in REVIEW_TYPE_SET} "
        f"module_file={__file__}"
    )
    _logger.warning(msg)
    print(msg, flush=True, file=sys.stderr)

    if not state.get("files") and state.get("runtime_adapter") != "clinical_prescription_json":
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
