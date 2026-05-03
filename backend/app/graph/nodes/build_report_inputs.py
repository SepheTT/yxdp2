from __future__ import annotations

import traceback

from app.core.config import get_settings
from app.graph.state import GraphState
from app.qc_report.inputs import build_report_inputs_from_state, is_chart_qc_state

_COMPILER_INPUT_MODES = {"new_shadow", "new_primary"}


def _warning(exc: Exception) -> dict[str, str]:
    return {
        "kind": "compiler_shadow_failure",
        "stage": "build_report_inputs",
        "message": str(exc),
        "exception_type": type(exc).__name__,
        "traceback": traceback.format_exc(),
    }


def build_report_inputs(state: GraphState) -> GraphState:
    if get_settings().chart_qc_compiler not in _COMPILER_INPUT_MODES or not is_chart_qc_state(state):
        return state
    try:
        state["report_inputs"] = build_report_inputs_from_state(state)
    except Exception as exc:  # noqa: BLE001 - compiler shadow failures are warning-only
        state.setdefault("warnings", []).append(_warning(exc))
    return state
