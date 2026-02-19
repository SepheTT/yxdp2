from __future__ import annotations

from app.graph.state import GraphState
from app.parsing.chunker import chunk_pages, chunk_text


def chunk_and_index(state: GraphState) -> GraphState:
    parsed_pages = state.get("parsed_pages", [])
    if parsed_pages:
        chunks = chunk_pages(parsed_pages, chunk_size=500, overlap=80, chunk_prefix="case")
    else:
        chunks = chunk_text(state.get("parsed_text", ""))

    manual_notes = (state.get("patient_context", {}) or {}).get("manual_notes", "")
    if isinstance(manual_notes, str) and manual_notes.strip():
        chunks.append(
            {
                "chunk_id": f"case_manual_{len(chunks)}",
                "page_no": 0,
                "paragraph_id": "manual_notes",
                "text": manual_notes.strip(),
            }
        )

    state["chunks"] = chunks

    if not chunks:
        state.setdefault("flags", {})["insufficient_info"] = True
    return state
