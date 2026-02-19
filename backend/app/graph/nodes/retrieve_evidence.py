from __future__ import annotations

from app.graph.state import GraphState
from app.llm.integration import llm_rerank_evidence
from app.tools.search_chunks import search_chunks


def retrieve_evidence(state: GraphState) -> GraphState:
    chunks = state.get("chunks", [])
    trace: list[dict] = []

    for finding in state.get("findings", []):
        query = " ".join(finding.get("trigger_conditions", []))
        hits = search_chunks(query=query, chunks=chunks, filters=None)

        rerank_input = {
            "finding_id": finding.get("finding_id"),
            "finding_type": finding.get("finding_type"),
            "query": query,
            "candidates": [
                {
                    "chunk_id": item.get("chunk_id"),
                    "page_no": item.get("page_no"),
                    "paragraph_id": item.get("paragraph_id"),
                    "text": item.get("text", "")[:300],
                }
                for item in hits
            ],
        }
        rerank_output, llm_meta = llm_rerank_evidence(rerank_input)
        state.setdefault("llm_events", []).append(llm_meta)

        selected_ids = set(rerank_output.get("selected_chunk_ids", []))
        selected_hits = [item for item in hits if item.get("chunk_id") in selected_ids]
        if not selected_hits:
            selected_hits = hits[:2]

        finding["_evidence_candidates"] = selected_hits
        trace.append(
            {
                "finding_id": finding["finding_id"],
                "query": query,
                "candidate_chunk_ids": [item.get("chunk_id") for item in selected_hits],
                "rerank_rationale": rerank_output.get("rationale", ""),
            }
        )

    if not trace:
        state.setdefault("flags", {})["insufficient_info"] = True

    state["retrieval_trace"] = trace
    return state
