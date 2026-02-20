from __future__ import annotations

from app.graph.state import GraphState
from app.tools.run_rule import run_rule


def run_rule_engine(state: GraphState) -> GraphState:
    options = state.get("runtime_options", {})
    strict_mode = bool(options.get("strict_mode", True))
    findings = run_rule(
        review_types=state.get("review_types", []),
        patient_facts=state.get("patient_facts", {}),
        strict_mode=strict_mode,
        skill_dsl_bundle=state.get("skill_dsl_bundle"),
    )
    if not findings:
        state.setdefault("flags", {})["insufficient_info"] = True
    state["findings"] = findings
    return state
