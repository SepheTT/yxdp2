from __future__ import annotations

from app.graph.routers import compute_final_outcome
from app.graph.state import GraphState
from app.llm.integration import llm_generate_report


def generate_report(state: GraphState) -> GraphState:
    findings = state.get("findings", [])
    blocked = bool(state.get("flags", {}).get("blocked", False))
    final_outcome = compute_final_outcome(state)

    llm_input = {
        "blocked": blocked,
        "final_outcome": final_outcome,
        "findings": [
            {
                "finding_id": item.get("finding_id"),
                "finding_type": item.get("finding_type"),
                "risk_level": item.get("risk_level"),
                "has_evidence": bool(item.get("evidence")),
            }
            for item in findings
        ],
    }
    llm_result, llm_meta = llm_generate_report(llm_input)
    state.setdefault("llm_events", []).append(llm_meta)

    report = {
        "final_outcome": final_outcome,
        "overall_summary": llm_result.get("overall_summary", "报告生成完成"),
        "overall_risk_level": llm_result.get("overall_risk_level", "medium"),
        "findings": findings,
    }

    if blocked:
        report["overall_risk_level"] = "high"

    state["report"] = report
    return state
