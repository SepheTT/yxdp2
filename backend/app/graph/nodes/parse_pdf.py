from __future__ import annotations

from pathlib import Path

from app.parsing.docling_parser import parse_pdf_to_text
from app.graph.state import GraphState


def parse_pdf(state: GraphState) -> GraphState:
    files = state.get("files", [])
    texts: list[str] = []
    for file_item in files:
        path = Path(file_item["stored_path"])
        texts.append(parse_pdf_to_text(path))

    context = state.get("patient_context", {})
    manual_notes = context.get("manual_notes") or ""
    texts.append(f"manual_notes: {manual_notes}")

    state["parsed_text"] = "\n".join(texts)
    return state
