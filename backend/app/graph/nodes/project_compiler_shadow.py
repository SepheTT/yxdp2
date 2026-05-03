from __future__ import annotations

import traceback
from typing import Any

from app.core.config import get_settings
from app.graph.state import GraphState
from app.qc_report.inputs import is_chart_qc_state
from app.qc_report.projection import project_shadow_report

_COMPILER_INPUT_MODES = {"new_shadow", "new_primary"}


def _warning(exc: Exception) -> dict[str, str]:
    return {
        "kind": "compiler_shadow_failure",
        "stage": "project_compiler_shadow",
        "message": str(exc),
        "exception_type": type(exc).__name__,
        "traceback": traceback.format_exc(),
    }


def project_compiler_shadow(state: GraphState, conn: Any) -> GraphState:
    if get_settings().chart_qc_compiler not in _COMPILER_INPUT_MODES or not is_chart_qc_state(state):
        return state
    payload = state.get("compiled_report")
    if not payload:
        return state
    try:
        state["compiler_shadow"] = project_shadow_report(payload, conn)
    except Exception as exc:  # noqa: BLE001 - compiler shadow failures are warning-only
        state.setdefault("warnings", []).append(_warning(exc))
    return state
