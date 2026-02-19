from __future__ import annotations

from app.graph.state import GraphState
from app.tools.bind_evidence import bind_evidence


def bind_evidence_node(state: GraphState) -> GraphState:
    flags = state.setdefault("flags", {})

    for finding in state.get("findings", []):
        candidates = finding.pop("_evidence_candidates", [])
        evidence = bind_evidence(finding=finding, evidence_chunks=candidates)
        finding["evidence"] = evidence

        if finding.get("finding_type") != "insufficient_info" and len(evidence) == 0:
            finding["blocked"] = True
            flags["blocked"] = True

    return state
