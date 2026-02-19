from __future__ import annotations

from app.retrieval.bm25_pg import search_keyword
from app.retrieval.vector_qdrant import search_semantic


def hybrid_retrieve(chunks: list[dict], query: str, top_k: int = 5) -> list[dict]:
    if not chunks or top_k <= 0:
        return []

    candidate_size = min(max(top_k * 6, 24), max(24, len(chunks)))
    keyword_hits = search_keyword(chunks, query, limit=candidate_size)
    semantic_hits = search_semantic(chunks, query, limit=candidate_size)

    merged: dict[str, dict] = {}

    def _merge(items: list[dict], score_key: str, rrf_weight: float) -> None:
        for rank, item in enumerate(items):
            chunk_id = item.get("chunk_id")
            if not chunk_id:
                continue

            entry = merged.get(chunk_id, dict(item))
            entry.setdefault("_lexical_score", 0.0)
            entry.setdefault("_semantic_score", 0.0)
            entry.setdefault("_rrf", 0.0)
            entry[score_key] = max(entry.get(score_key, 0.0), float(item.get(score_key, 0.0)))
            entry["_rrf"] = float(entry["_rrf"]) + rrf_weight / (rank + 1)
            merged[chunk_id] = entry

    _merge(keyword_hits, "_lexical_score", rrf_weight=1.0)
    _merge(semantic_hits, "_semantic_score", rrf_weight=1.0)

    for item in merged.values():
        lexical = float(item.get("_lexical_score", 0.0))
        semantic = float(item.get("_semantic_score", 0.0))
        rrf = float(item.get("_rrf", 0.0))
        item["retrieval_score"] = 0.55 * lexical + 0.35 * semantic + 0.10 * rrf

    ranked = sorted(merged.values(), key=lambda x: float(x.get("retrieval_score", 0.0)), reverse=True)
    return ranked[:top_k]
