from __future__ import annotations

from app.graph.state import GraphState
from app.llm.integration import llm_extract_patient_facts
from app.tools.get_chunk import get_chunk
from app.tools.search_chunks import search_chunks


def extract_patient_facts(state: GraphState) -> GraphState:
    ctx = state.get("patient_context", {})
    parsed_text = state.get("parsed_text", "")
    chunks = state.get("chunks", [])

    tool_hits = search_chunks(query="主诉 过敏 合并症 用药", chunks=chunks, filters=None)
    first_hit = get_chunk(tool_hits[0]["chunk_id"], chunks) if tool_hits else None

    llm_input = {
        "patient_context": ctx,
        "parsed_text": parsed_text[:4000],
        "tool_results": {
            "search_chunk_ids": [item.get("chunk_id") for item in tool_hits[:5]],
            "first_chunk_preview": (first_hit or {}).get("text", "")[:200],
        },
    }

    llm_facts, llm_meta = llm_extract_patient_facts(llm_input)
    state.setdefault("llm_events", []).append(llm_meta)

    patient_facts = {
        "manual_notes": llm_facts.get("manual_notes"),
        "chief_complaint": llm_facts.get("chief_complaint"),
        "known_allergies": llm_facts.get("known_allergies"),
        "comorbidities": llm_facts.get("comorbidities", []),
        "text_length": llm_facts.get("text_length", len(parsed_text)),
    }

    missing_fields = list(llm_facts.get("missing_fields", []))

    patient_facts["missing_fields"] = missing_fields
    if missing_fields:
        state.setdefault("flags", {})["insufficient_info"] = True

    state["patient_facts"] = patient_facts
    return state
