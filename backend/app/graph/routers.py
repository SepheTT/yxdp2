from __future__ import annotations

from app.graph.state import GraphState


def should_block(state: GraphState) -> bool:
    return bool(state.get("flags", {}).get("blocked", False))


def is_insufficient_only(state: GraphState) -> bool:
    findings = state.get("findings", [])
    if not findings:
        return True
    return all(f.get("finding_type") in ("insufficient", "insufficient_info") for f in findings)


def compute_final_outcome(state: GraphState) -> str:
    if state.get("flags", {}).get("blocked", False):
        return "blocked"
    if state.get("flags", {}).get("insufficient_info") or is_insufficient_only(state):
        return "insufficient_info"
    return "normal"
