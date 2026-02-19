from __future__ import annotations


def chunk_text(text: str, chunk_size: int = 500, overlap: int = 80) -> list[dict]:
    text = (text or "").strip()
    if not text:
        return []

    chunks: list[dict] = []
    start = 0
    idx = 0
    while start < len(text):
        end = min(len(text), start + chunk_size)
        chunk = text[start:end]
        chunks.append(
            {
                "chunk_id": f"chunk_{idx}",
                "page_no": 1,
                "paragraph_id": f"p{idx + 1}",
                "text": chunk,
            }
        )
        idx += 1
        if end == len(text):
            break
        start = max(0, end - overlap)
    return chunks
