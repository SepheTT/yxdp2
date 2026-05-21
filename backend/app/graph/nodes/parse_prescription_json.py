from __future__ import annotations

from typing import Any

from app.graph.state import GraphState
from app.skills_runtime.prescription_review_engine.json_parser import parse_prescription_json_payload


_INLINE_JSON_KEYS = (
    "prescription_json",
    "ppi_single_json",
    "prescription_json_payload",
    "input_json",
    "payload",
)


def _block(state: GraphState, *, message: str, **extra: Any) -> GraphState:
    state.setdefault("flags", {})["blocked"] = True
    error = {
        "node": "parse_prescription_json",
        "message": message,
        "error_type": message,
    }
    error.update(extra)
    state.setdefault("errors", []).append(error)
    return state


def _candidate_payloads(state: GraphState) -> list[Any]:
    runtime_options = state.get("runtime_options") if isinstance(state.get("runtime_options"), dict) else {}
    candidates: list[Any] = []

    for key in _INLINE_JSON_KEYS:
        if key in runtime_options:
            candidates.append(runtime_options.get(key))

    skill_context = runtime_options.get("skill_run_context")
    if isinstance(skill_context, dict):
        inline_input = skill_context.get("inline_input")
        if isinstance(inline_input, dict):
            for key in _INLINE_JSON_KEYS:
                if key in inline_input:
                    candidates.append(inline_input.get(key))
        for key in _INLINE_JSON_KEYS:
            if key in skill_context:
                candidates.append(skill_context.get(key))

    return candidates


def _payload_from_state(state: GraphState) -> Any:
    for candidate in _candidate_payloads(state):
        if isinstance(candidate, (dict, list)):
            return candidate
        if str(candidate or "").strip():
            return candidate
    return None


def parse_prescription_json(state: GraphState) -> GraphState:
    """Parse inline PPI-Single JSON into row records with field provenance."""
    payload = _payload_from_state(state)
    if payload is None:
        return _block(state, message="prescription_json_payload_required")

    try:
        sheet = parse_prescription_json_payload(payload)
    except Exception as exc:  # noqa: BLE001 - graph node must fail closed
        return _block(
            state,
            message="prescription_json_parse_failed",
            detail=f"{type(exc).__name__}: {str(exc)[:180]}",
        )

    diagnostics = sheet.get("parser_diagnostics") if isinstance(sheet, dict) else {}
    if not sheet.get("rows"):
        return _block(state, message="prescription_json_no_drug_rows")
    if isinstance(diagnostics, dict) and diagnostics.get("required_column_hit_count") != diagnostics.get("required_column_count"):
        return _block(
            state,
            message="prescription_json_required_fields_missing",
            mapped_column_keys=diagnostics.get("mapped_column_keys") or [],
        )
    for warning in sheet.get("parser_warnings") or []:
        if isinstance(warning, dict):
            state.setdefault("warnings", []).append({"node": "parse_prescription_json", **warning})

    state["expanded_table_sheet"] = sheet
    return state
