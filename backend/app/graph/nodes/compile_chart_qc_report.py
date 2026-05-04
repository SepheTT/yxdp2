from __future__ import annotations

import traceback

from app.core.config import get_settings
from app.graph.state import GraphState
from app.qc_report.compiler import compile_report_from_state
from app.qc_report.inputs import is_chart_qc_state

_COMPILER_INPUT_MODES = {"new_shadow", "new_primary"}


def _is_primary_mode() -> bool:
    return get_settings().chart_qc_compiler == "new_primary"


def _warning(exc: Exception) -> dict[str, str]:
    return {
        "kind": "compiler_shadow_failure",
        "stage": "compile_report_from_state",
        "message": str(exc),
        "exception_type": type(exc).__name__,
        "traceback": traceback.format_exc(),
    }


def _block_primary_failure(state: GraphState, *, reason: str, exc: Exception | None = None) -> None:
    state.setdefault("flags", {})["blocked"] = True
    state["status"] = "blocked"
    state["final_outcome"] = "blocked"
    payload = {
        "kind": "compiler_primary_failure",
        "stage": "compile_report_from_state",
        "reason": reason,
    }
    if exc is not None:
        payload.update(
            {
                "message": str(exc),
                "exception_type": type(exc).__name__,
                "traceback": traceback.format_exc(),
            }
        )
    state.setdefault("warnings", []).append(payload)
    state.setdefault("errors", []).append(
        {
            "node": "compile_chart_qc_report",
            "code": "compiler_primary_failure",
            "message": reason if exc is None else str(exc),
        }
    )
    state["report"] = {
        "final_outcome": "blocked",
        "overall_summary": "病历质控 new_primary compiler 未能生成主线报告，任务阻断。",
        "overall_risk_level": "high",
        "findings": [],
    }


def compile_chart_qc_report(state: GraphState) -> GraphState:
    if get_settings().chart_qc_compiler not in _COMPILER_INPUT_MODES or not is_chart_qc_state(state):
        return state
    if not state.get("report_inputs"):
        if _is_primary_mode():
            _block_primary_failure(state, reason="report_inputs_missing")
        return state
    try:
        state["compiled_report"] = compile_report_from_state(state)
    except Exception as exc:  # noqa: BLE001 - compiler shadow failures are warning-only
        if _is_primary_mode():
            _block_primary_failure(state, reason="compile_exception", exc=exc)
        else:
            state.setdefault("warnings", []).append(_warning(exc))
    return state
