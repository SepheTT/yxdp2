from __future__ import annotations

import sqlite3

from app.graph.state import GraphState
from app.llm.integration import llm_rerank_evidence
from app.services.kb_service import list_retrieval_chunks_for_skills
from app.tools.search_chunks import search_chunks


def retrieve_evidence(state: GraphState, conn: sqlite3.Connection) -> GraphState:
    case_chunks = state.get("chunks", [])
    skill_ids = state.get("skill_ids_used", [])
    trace: list[dict] = []

    for finding in state.get("findings", []):
        query = " ".join(finding.get("trigger_conditions", []))
        kb_hits = list_retrieval_chunks_for_skills(conn, skill_ids, query=query, limit=1500)
        evidence_source = "kb" if kb_hits else "case"
        source_chunks = kb_hits if kb_hits else case_chunks
        hits = search_chunks(query=query, chunks=source_chunks, filters=None, top_k=30)

        rerank_input = {
            "finding_id": finding.get("finding_id"),
            "finding_type": finding.get("finding_type"),
            "evidence_source": evidence_source,
            "query": query,
            "candidates": [
                {
                    "chunk_id": item.get("chunk_id"),
                    "page_no": item.get("page_no"),
                    "paragraph_id": item.get("paragraph_id"),
                    "text": item.get("text", "")[:300],
                    "doc_title": item.get("doc_title"),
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
                "evidence_source": evidence_source,
                "candidate_chunk_ids": [item.get("chunk_id") for item in selected_hits],
                "rerank_rationale": rerank_output.get("rationale", ""),
            }
        )

    if not trace:
        state.setdefault("flags", {})["insufficient_info"] = True

    state["retrieval_trace"] = trace
    return state
