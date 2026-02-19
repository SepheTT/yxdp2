from __future__ import annotations

from typing import Optional

from app.retrieval.hybrid_search import hybrid_retrieve


def search_chunks(query: str, chunks: list[dict], filters: Optional[dict] = None) -> list[dict]:
    _ = filters
    return hybrid_retrieve(chunks, query)
