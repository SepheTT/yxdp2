from __future__ import annotations

import math
import re


def _tokenize(text: str) -> list[str]:
    if not text:
        return []
    lowered = text.lower()
    latin = re.findall(r"[a-z0-9]+", lowered)
    cjk = re.findall(r"[\u4e00-\u9fff]", lowered)
    return latin + cjk


def _bm25_scores(docs: list[list[str]], query_tokens: list[str]) -> list[float]:
    if not docs or not query_tokens:
        return [0.0 for _ in docs]

    total_docs = len(docs)
    avg_len = sum(len(doc) for doc in docs) / max(1, total_docs)
    doc_freq: dict[str, int] = {}

    for tokens in docs:
        seen = set(tokens)
        for token in seen:
            doc_freq[token] = doc_freq.get(token, 0) + 1

    k1 = 1.2
    b = 0.75
    results: list[float] = []

    for tokens in docs:
        tf: dict[str, int] = {}
        for token in tokens:
            tf[token] = tf.get(token, 0) + 1
        doc_len = max(1, len(tokens))

        score = 0.0
        for token in query_tokens:
            freq = tf.get(token, 0)
            if freq == 0:
                continue
            df = doc_freq.get(token, 0)
            idf = math.log(1 + (total_docs - df + 0.5) / (df + 0.5))
            denom = freq + k1 * (1 - b + b * doc_len / max(1e-6, avg_len))
            score += idf * (freq * (k1 + 1)) / max(1e-9, denom)
        results.append(score)
    return results


def search_keyword(chunks: list[dict], query: str, limit: int = 5) -> list[dict]:
    query = (query or "").strip()
    if not chunks:
        return []

    query_tokens = _tokenize(query)
    docs = [_tokenize(item.get("text", "")) for item in chunks]
    bm25 = _bm25_scores(docs, query_tokens)
    lowered_query = query.lower()

    scored: list[dict] = []
    for idx, item in enumerate(chunks):
        text = item.get("text", "")
        phrase_boost = 0.0
        if lowered_query and lowered_query in text.lower():
            phrase_boost = 1.5
        score = bm25[idx] + phrase_boost
        enriched = dict(item)
        enriched["_lexical_score"] = float(score)
        scored.append(enriched)

    scored.sort(key=lambda x: x.get("_lexical_score", 0.0), reverse=True)
    return scored[:limit]
