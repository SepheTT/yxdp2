from __future__ import annotations


def search_keyword(chunks: list[dict], query: str, limit: int = 5) -> list[dict]:
    q = (query or "").lower().strip()
    ranked = sorted(
        chunks,
        key=lambda c: (q in c.get("text", "").lower(), len(c.get("text", ""))),
        reverse=True,
    )
    return ranked[:limit]
