from __future__ import annotations

from app.graph.state import GraphState
from app.tools.search_chunks import search_chunks


def retrieve_evidence(state: GraphState) -> GraphState:
    chunks = state.get("chunks", [])
    trace: list[dict] = []

    for finding in state.get("findings", []):
        query = " ".join(finding.get("trigger_conditions", []))
        hits = search_chunks(query=query, chunks=chunks, filters=None)
        finding["_evidence_candidates"] = hits
        trace.append(
            {
                "finding_id": finding["finding_id"],
                "query": query,
                "candidate_chunk_ids": [item.get("chunk_id") for item in hits],
            }
        )

    if not trace:
        state.setdefault("flags", {})["insufficient_info"] = True

    state["retrieval_trace"] = trace
    return state
