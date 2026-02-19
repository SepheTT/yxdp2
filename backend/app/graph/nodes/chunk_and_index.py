from __future__ import annotations

from app.graph.state import GraphState
from app.parsing.chunker import chunk_text


def chunk_and_index(state: GraphState) -> GraphState:
    chunks = chunk_text(state.get("parsed_text", ""))
    state["chunks"] = chunks

    if not chunks:
        state.setdefault("flags", {})["insufficient_info"] = True
    return state
