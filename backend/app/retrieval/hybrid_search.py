from __future__ import annotations

from app.retrieval.bm25_pg import search_keyword
from app.retrieval.vector_qdrant import search_semantic


def hybrid_retrieve(chunks: list[dict], query: str, top_k: int = 5) -> list[dict]:
    keyword_hits = search_keyword(chunks, query, limit=top_k)
    semantic_hits = search_semantic(chunks, query, limit=top_k)

    seen: set[str] = set()
    merged: list[dict] = []
    for item in keyword_hits + semantic_hits:
        cid = item.get("chunk_id")
        if cid in seen:
            continue
        seen.add(cid)
        merged.append(item)
        if len(merged) >= top_k:
            break
    return merged
