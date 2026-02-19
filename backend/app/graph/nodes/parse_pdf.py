from __future__ import annotations

from pathlib import Path

from app.parsing.docling_parser import parse_document
from app.graph.state import GraphState


def parse_pdf(state: GraphState) -> GraphState:
    files = state.get("files", [])
    texts: list[str] = []
    pages: list[dict] = []
    page_offset = 0
    for file_item in files:
        path = Path(file_item["stored_path"])
        parsed = parse_document(path)
        if parsed.text:
            texts.append(parsed.text)
        for page in parsed.pages:
            page_no = int(page.get("page_no") or 0)
            if page_no <= 0:
                continue
            pages.append(
                {
                    "page_no": page_offset + page_no,
                    "text": page.get("text", ""),
                    "source": page.get("source", "text_layer"),
                    "file_name": file_item.get("original_name"),
                }
            )
        page_offset += max(1, parsed.total_pages)

    context = state.get("patient_context", {})
    manual_notes = context.get("manual_notes") or ""
    if manual_notes.strip():
        texts.append(f"manual_notes: {manual_notes.strip()}")

    state["parsed_text"] = "\n".join(texts)
    state["parsed_pages"] = pages
    return state
