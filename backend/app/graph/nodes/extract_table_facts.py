from __future__ import annotations

from typing import Any

from app.graph.state import GraphState
from app.skills_runtime.prescription_review_engine.facts import build_table_patient_facts

PPI_REVIEW_TYPE = "ppi_medication_review"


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


def _clinical_dictionaries_from_state(state: GraphState) -> dict[str, Any] | None:
    authoring_bundle = state.get("skill_authoring_bundle")
    if not isinstance(authoring_bundle, dict):
        return None
    review_bundle = authoring_bundle.get(PPI_REVIEW_TYPE)
    if not isinstance(review_bundle, dict):
        return None
    dictionaries = review_bundle.get("clinical_dictionaries")
    return dictionaries if isinstance(dictionaries, dict) else None


def extract_table_facts(state: GraphState, conn=None) -> GraphState:
    """Normalize parsed table rows into patient-level prescription facts."""
    sheet = state.get("expanded_table_sheet")
    if not isinstance(sheet, dict) or not sheet:
        return _block(state, message="expanded_table_sheet_missing")

    try:
        ref = state.get("terminology_ref")
        snapshot = None
        if ref is not None:
            from app.services.terminology_store import resolve_snapshot

            snapshot = resolve_snapshot(conn, ref)
        patients, metrics = build_table_patient_facts(
            sheet,
            clinical_dictionaries=_clinical_dictionaries_from_state(state),
            terminology_snapshot=snapshot,
            legacy=ref is None,
        )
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
