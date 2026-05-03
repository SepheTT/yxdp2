from __future__ import annotations

import traceback

from app.core.config import get_settings
from app.graph.state import GraphState
from app.qc_report.compiler import compile_report_from_state
from app.qc_report.inputs import is_chart_qc_state

_COMPILER_INPUT_MODES = {"new_shadow", "new_primary"}


def _warning(exc: Exception) -> dict[str, str]:
    return {
        "kind": "compiler_shadow_failure",
        "stage": "compile_report_from_state",
        "message": str(exc),
        "exception_type": type(exc).__name__,
        "traceback": traceback.format_exc(),
    }


def compile_chart_qc_report(state: GraphState) -> GraphState:
    if get_settings().chart_qc_compiler not in _COMPILER_INPUT_MODES or not is_chart_qc_state(state):
        return state
    if not state.get("report_inputs"):
        return state
    try:
        state["compiled_report"] = compile_report_from_state(state)
    except Exception as exc:  # noqa: BLE001 - compiler shadow failures are warning-only
        state.setdefault("warnings", []).append(_warning(exc))
    return state
