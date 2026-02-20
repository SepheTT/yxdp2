from __future__ import annotations

from typing import Any, Optional

from app.core.config import get_settings
from app.retrieval.pg_fts import ensure_pg_schema, pg_available, search_retrieval_chunks_fts, upsert_retrieval_chunks
from app.retrieval.vector_qdrant import search_semantic_remote, upsert_semantic_chunks


def stack_enabled() -> bool:
    settings = get_settings()
    return settings.retrieval_stack == "pg_qdrant"


def stack_available() -> bool:
    settings = get_settings()
    return bool(stack_enabled() and pg_available() and settings.qdrant_url and settings.vector_backend == "qdrant")


def ensure_stack_ready() -> bool:
    if not stack_enabled():
        return False
    pg_ok = ensure_pg_schema()
    settings = get_settings()
    qdrant_ok = bool(settings.vector_backend == "qdrant" and settings.qdrant_url)
    return bool(pg_ok and qdrant_ok)


def _merge_hybrid_hits(lexical_hits: list[dict], semantic_hits: list[dict], *, top_k: int) -> list[dict]:
    merged: dict[str, dict[str, Any]] = {}

    def _merge(items: list[dict], score_key: str, rrf_weight: float) -> None:
        for rank, item in enumerate(items):
            chunk_id = item.get("chunk_id")
            if not chunk_id:
                continue
            entry = merged.get(str(chunk_id), dict(item))
            entry.setdefault("_lexical_score", 0.0)
            entry.setdefault("_semantic_score", 0.0)
            entry.setdefault("_rrf", 0.0)
            entry[score_key] = max(float(entry.get(score_key, 0.0)), float(item.get(score_key, 0.0)))
            entry["_rrf"] = float(entry.get("_rrf", 0.0)) + rrf_weight / float(rank + 1)

            # Fill missing text/metadata from either side.
            for field in ("text", "doc_title", "doc_version", "page_no", "paragraph_id", "source_scope", "doc_id", "run_id"):
                if entry.get(field) in {None, ""} and item.get(field) not in {None, ""}:
                    entry[field] = item.get(field)
            merged[str(chunk_id)] = entry

    _merge(lexical_hits, "_lexical_score", rrf_weight=1.0)
    _merge(semantic_hits, "_semantic_score", rrf_weight=1.0)

    ranked: list[dict[str, Any]] = []
    for entry in merged.values():
        lexical = float(entry.get("_lexical_score", 0.0))
        semantic = float(entry.get("_semantic_score", 0.0))
        rrf = float(entry.get("_rrf", 0.0))
        entry["retrieval_score"] = 0.55 * lexical + 0.35 * semantic + 0.10 * rrf
        ranked.append(entry)

    ranked.sort(key=lambda item: float(item.get("retrieval_score", 0.0)), reverse=True)
    return ranked[:top_k]


def index_kb_chunks(chunks: list[dict[str, Any]]) -> int:
    if not chunks:
        return 0
    ensure_pg_schema()
    upsert_retrieval_chunks(chunks)
    upsert_semantic_chunks(chunks)
    return len(chunks)


def index_case_chunks(*, run_id: str, chunks: list[dict[str, Any]], doc_title: str = "uploaded_case") -> int:
    if not run_id or not chunks:
        return 0
    ensure_pg_schema()

    payload: list[dict[str, Any]] = []
    for chunk in chunks:
        raw_chunk_id = str(chunk.get("chunk_id") or "").strip()
        text = str(chunk.get("text") or "").strip()
        if not raw_chunk_id or not text:
            continue
        chunk_id = f"{run_id}::{raw_chunk_id}"
        payload.append(
            {
                "chunk_id": chunk_id,
                "source_scope": "case",
                "run_id": run_id,
                "doc_id": None,
                "doc_title": doc_title,
                "doc_version": "uploaded",
                "page_no": chunk.get("page_no"),
                "paragraph_id": chunk.get("paragraph_id"),
                "text": text,
            }
        )

    if not payload:
        return 0

    upsert_retrieval_chunks(payload)
    upsert_semantic_chunks(payload)
    return len(payload)


def search_case_hybrid(*, run_id: str, query: str, top_k: int = 40) -> list[dict[str, Any]]:
    if not run_id:
        return []
    candidate_limit = min(max(top_k * 5, 40), 260)
    lexical = search_retrieval_chunks_fts(
        query,
        source_scope="case",
        run_id=run_id,
        limit=candidate_limit,
    )
    semantic = search_semantic_remote(
        query=query,
        source_scope="case",
        run_id=run_id,
        limit=candidate_limit,
    )
    return _merge_hybrid_hits(lexical, semantic, top_k=top_k)


def search_kb_hybrid(*, query: str, doc_ids: list[str], top_k: int = 40) -> list[dict[str, Any]]:
    clean_doc_ids = [str(item).strip() for item in doc_ids if str(item).strip()]
    if not clean_doc_ids:
        return []
    candidate_limit = min(max(top_k * 5, 40), 360)
    lexical = search_retrieval_chunks_fts(
        query,
        source_scope="kb",
        doc_ids=clean_doc_ids,
        limit=candidate_limit,
    )
    semantic = search_semantic_remote(
        query=query,
        source_scope="kb",
        doc_ids=clean_doc_ids,
        limit=candidate_limit,
    )
    return _merge_hybrid_hits(lexical, semantic, top_k=top_k)


def require_stack_or_raise() -> None:
    settings = get_settings()
    if not stack_enabled():
        return
    if ensure_stack_ready():
        return
    if settings.retrieval_strict:
        raise RuntimeError("RETRIEVAL_STACK=pg_qdrant but external stack is not ready (PG/Qdrant)")


def choose_retrieval_path() -> str:
    settings = get_settings()
    if stack_enabled() and ensure_stack_ready():
        return "pg_qdrant"
    if stack_enabled() and settings.retrieval_strict:
        return "blocked"
    return "legacy_local"
