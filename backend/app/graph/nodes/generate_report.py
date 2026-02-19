from __future__ import annotations

from app.graph.routers import compute_final_outcome
from app.graph.state import GraphState


def generate_report(state: GraphState) -> GraphState:
    findings = state.get("findings", [])
    blocked = bool(state.get("flags", {}).get("blocked", False))

    if blocked:
        summary = "检测到无证据结论，结果已阻断。"
    elif not findings:
        summary = "未命中规则，建议人工复核。"
    else:
        summary = f"共生成 {len(findings)} 条点评结论。"

    report = {
        "final_outcome": compute_final_outcome(state),
        "overall_summary": summary,
        "overall_risk_level": "high" if blocked else "medium",
        "findings": findings,
    }

    state["report"] = report
    return state
