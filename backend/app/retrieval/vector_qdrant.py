from __future__ import annotations

import math
import re

EMBED_DIM = 256


def _tokenize(text: str) -> list[str]:
    if not text:
        return []
    lowered = text.lower()
    latin = re.findall(r"[a-z0-9]+", lowered)
    cjk_chars = re.findall(r"[\u4e00-\u9fff]", lowered)
    cjk_bigrams = [f"{cjk_chars[idx]}{cjk_chars[idx + 1]}" for idx in range(len(cjk_chars) - 1)]
    return latin + cjk_chars + cjk_bigrams


def _embed(text: str) -> list[float]:
    vector = [0.0] * EMBED_DIM
    for token in _tokenize(text):
        idx = hash(token) % EMBED_DIM
        vector[idx] += 1.0

    norm = math.sqrt(sum(x * x for x in vector))
    if norm <= 1e-12:
        return vector
    return [x / norm for x in vector]


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


def search_semantic(chunks: list[dict], query: str, limit: int = 5) -> list[dict]:
    query = (query or "").strip()
    if not chunks:
        return []
    if not query:
        return [dict(item, _semantic_score=0.0) for item in chunks[:limit]]

    query_vec = _embed(query)
    scored: list[dict] = []
    for item in chunks:
        score = _cosine(query_vec, _embed(item.get("text", "")))
        enriched = dict(item)
        enriched["_semantic_score"] = float(score)
        scored.append(enriched)

    scored.sort(key=lambda x: x.get("_semantic_score", 0.0), reverse=True)
    return scored[:limit]
