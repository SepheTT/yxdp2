from __future__ import annotations

import json
import logging
import time
from copy import deepcopy
from contextlib import nullcontext
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from typing import Any, Callable, Optional

from app.core.config import get_settings
from app.retrieval.deadline import RetrievalDeadlineExceeded
from app.retrieval.pg_fts import pg_available, search_retrieval_chunks_fts, upsert_retrieval_chunks
from app.retrieval.query_priority_terms import prioritize_candidates
from app.retrieval.vector_qdrant import (
    search_document_source_semantic_remote,
    search_distilled_semantic_remote,
    search_semantic_remote,
    upsert_semantic_chunks,
)
from app.services.document_semantic_context import hard_context_allows
from app.services.document_search_text import formula_query_variants


logger = logging.getLogger(__name__)

def stack_enabled() -> bool:
    """PG is always available; check Qdrant configuration."""
    return True


def stack_available() -> bool:
    settings = get_settings()
    return bool(pg_available() and settings.qdrant_url and settings.vector_backend == "qdrant")


def ensure_stack_ready() -> bool:
    pg_ok = pg_available()
    settings = get_settings()
    qdrant_ok = bool(settings.vector_backend == "qdrant" and settings.qdrant_url)
    return bool(pg_ok and qdrant_ok)


def _merge_hybrid_hits(
    lexical_hits: list[dict], semantic_hits: list[dict], *, top_k: int,
    rank_only_fusion: bool = False,
) -> list[dict]:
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
            for field in (
                "text",
                "doc_title",
                "doc_version",
                "page_no",
                "paragraph_id",
                "source_scope",
                "doc_id",
                "file_id",
                "run_id",
                "case_id",
                "case_version",
            ):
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
        # Controlled KB Chat must remain useful without the optional reranker.
        # Raw lexical and semantic scores have different scales: adding them
        # can discard a channel's best hit before the reranker ever sees it.
        # Reuse the existing reciprocal ranks; other callers keep their policy.
        entry["retrieval_score"] = (
            rrf if rank_only_fusion else 0.55 * lexical + 0.35 * semantic + 0.10 * rrf
        )
        entry["_rrf_score"] = rrf
        ranked.append(entry)

    ranked.sort(key=lambda item: float(item.get("retrieval_score", 0.0)), reverse=True)
    return ranked[:top_k]


# D9/D15: how many (doc_id, run_id) pairs go into one index call. Grouping is a
# filter-execution detail only — every batch asks for the *full* global
# candidate limit and the union is re-truncated by one global key, so batching
# can never change which candidates survive.
KB_VERSION_PAIR_BATCH_SIZE = 64


def _resolve_kb_version_scope(conn: Any, doc_ids: list[str]):
    from app.services.document_version_scope_service import resolve_document_version_scope
    from app.services.document_source_version_service import _HISTORY_CONTEXT

    if not doc_ids:
        from app.services.document_version_scope_service import DocumentVersionScope

        return DocumentVersionScope()
    if conn is not None:
        return resolve_document_version_scope(conn, doc_ids, historical_doc_ids=_HISTORY_CONTEXT.get())
    from app.core.database import get_conn

    with get_conn() as owned:
        return resolve_document_version_scope(owned, doc_ids, historical_doc_ids=_HISTORY_CONTEXT.get())


def _pair_batches(pairs: tuple[tuple[str, str], ...]) -> list[list[tuple[str, str]]]:
    items = list(pairs)
    return [
        items[index : index + KB_VERSION_PAIR_BATCH_SIZE]
        for index in range(0, len(items), KB_VERSION_PAIR_BATCH_SIZE)
    ] or []


def _triple_batches(
    triples: tuple[tuple[str, str, str], ...],
) -> list[list[tuple[str, str, str]]]:
    items = list(triples)
    return [
        items[index : index + KB_VERSION_PAIR_BATCH_SIZE]
        for index in range(0, len(items), KB_VERSION_PAIR_BATCH_SIZE)
    ] or []


def _lifecycle_batches(
    scopes: tuple[tuple[str, str, str, str], ...],
) -> list[list[tuple[str, str, str, str]]]:
    items = list(scopes)
    return [
        items[index : index + KB_VERSION_PAIR_BATCH_SIZE]
        for index in range(0, len(items), KB_VERSION_PAIR_BATCH_SIZE)
    ] or []


def _dedupe_by_chunk_id(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for hit in hits:
        chunk_id = str(hit.get("chunk_id") or "")
        if not chunk_id or chunk_id in merged:
            continue
        merged[chunk_id] = hit
    return list(merged.values())


def _grouped_lexical_candidates(
    query: str,
    *,
    scope: Any,
    candidate_limit: int,
    require_searchable: bool,
    prioritize_query_terms: bool,
    query_facet_ranking: bool,
    query_title_context: bool = False,
    query_facet_doc_ids: list[str],
    conn: Any | None,
    deadline_monotonic: float | None,
) -> list[dict[str, Any]]:
    """Union of exact lexical scope shapes, truncated by the global key (D15).

    PostgreSQL accepts each scope as a few array parameters. Query one complete
    shape so frequency-based admission has one corpus and one scoring cap;
    Qdrant's transport batching must not multiply SQL statistics/scoring work.
    """
    from app.retrieval.pg_fts import lexical_candidate_sort_key

    if scope.is_empty():
        return []
    collected: list[dict[str, Any]] = []
    try:
        for batch in ([list(scope.canonical_triples)] if scope.canonical_triples else []):
            collected.extend(
                search_retrieval_chunks_fts(
                    query,
                    source_scope="kb",
                    doc_projection_triples=batch,
                    limit=candidate_limit,
                    require_searchable=require_searchable,
                    prioritize_query_terms=prioritize_query_terms,
                    query_facet_ranking=query_facet_ranking,
                    **({"query_title_context": True} if query_title_context else {}),
                    query_facet_doc_ids=query_facet_doc_ids,
                    conn=conn,
                    deadline_monotonic=deadline_monotonic,
                )
            )
        for batch in ([list(scope.lifecycle_scopes)] if scope.lifecycle_scopes else []):
            collected.extend(
                search_retrieval_chunks_fts(
                    query,
                    source_scope="kb",
                    lifecycle_scopes=batch,
                    limit=candidate_limit,
                    require_searchable=require_searchable,
                    prioritize_query_terms=prioritize_query_terms,
                    query_facet_ranking=query_facet_ranking,
                    **({"query_title_context": True} if query_title_context else {}),
                    query_facet_doc_ids=query_facet_doc_ids,
                    conn=conn,
                    deadline_monotonic=deadline_monotonic,
                )
            )
        projected_pairs = {
            (doc_id, run_id) for doc_id, run_id, _projection_id in scope.canonical_triples
        }
        unprojected_pairs = [pair for pair in scope.canonical_pairs if pair not in projected_pairs]
        for batch in ([unprojected_pairs] if unprojected_pairs else []):
            collected.extend(
                search_retrieval_chunks_fts(
                    query,
                    source_scope="kb",
                    doc_run_pairs=batch,
                    limit=candidate_limit,
                    require_searchable=require_searchable,
                    prioritize_query_terms=prioritize_query_terms,
                    query_facet_ranking=query_facet_ranking,
                    **({"query_title_context": True} if query_title_context else {}),
                    query_facet_doc_ids=query_facet_doc_ids,
                    conn=conn,
                    deadline_monotonic=deadline_monotonic,
                )
            )
        if scope.legacy_doc_ids:
            collected.extend(
                search_retrieval_chunks_fts(
                    query,
                    source_scope="kb",
                    legacy_doc_ids=list(scope.legacy_doc_ids),
                    limit=candidate_limit,
                    require_searchable=require_searchable,
                    prioritize_query_terms=prioritize_query_terms,
                    query_facet_ranking=query_facet_ranking,
                    **({"query_title_context": True} if query_title_context else {}),
                    query_facet_doc_ids=query_facet_doc_ids,
                    conn=conn,
                    deadline_monotonic=deadline_monotonic,
                )
            )
    except Exception as exc:
        # A later batch cannot erase earlier completed SQL snapshots. The
        # provider retains these hits with explicit degraded-stage telemetry;
        # gateway scope/evidence validation still decides whether to admit them.
        completed = _dedupe_by_chunk_id(collected)
        completed.sort(key=lexical_candidate_sort_key)
        exc.lexical_candidates = completed[:candidate_limit]
        raise
    deduped = _dedupe_by_chunk_id(collected)
    deduped.sort(key=lexical_candidate_sort_key)
    return deduped[:candidate_limit]


def _grouped_semantic_candidates(
    query: str,
    *,
    scope: Any,
    candidate_limit: int,
    require_searchable: bool,
    deadline_monotonic: float | None,
    query_vector: list[float] | None = None,
    query_vector_is_authoritative: bool = False,
    retrieval_trace: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Union of per-batch semantic candidates, truncated by (score, chunk_id)."""
    if scope.is_empty():
        return []
    collected: list[dict[str, Any]] = []
    base_kwargs: dict[str, Any] = {
        "query": query,
        "source_scope": "kb",
        "limit": candidate_limit,
        "require_searchable": require_searchable,
        "deadline_monotonic": deadline_monotonic,
    }
    if query_vector_is_authoritative:
        base_kwargs.update({"query_vector": query_vector, "query_vector_is_authoritative": True})
    if retrieval_trace is not None:
        base_kwargs["retrieval_trace"] = retrieval_trace
    for batch in _triple_batches(scope.canonical_triples):
        collected.extend(search_semantic_remote(**base_kwargs, doc_projection_triples=batch))
    for batch in _lifecycle_batches(scope.lifecycle_scopes):
        collected.extend(search_semantic_remote(**base_kwargs, lifecycle_scopes=batch))
    projected_pairs = {
        (doc_id, run_id) for doc_id, run_id, _projection_id in scope.canonical_triples
    }
    for batch in _pair_batches(
        tuple(pair for pair in scope.canonical_pairs if pair not in projected_pairs)
    ):
        collected.extend(search_semantic_remote(**base_kwargs, doc_run_pairs=batch))
    if scope.legacy_doc_ids:
        collected.extend(
            search_semantic_remote(**base_kwargs, legacy_doc_ids=list(scope.legacy_doc_ids))
        )
    deduped = _dedupe_by_chunk_id(collected)
    deduped.sort(
        key=lambda hit: (-float(hit.get("_semantic_score") or 0.0), str(hit.get("chunk_id") or ""))
    )
    return deduped[:candidate_limit]


def index_kb_chunks(chunks: list[dict[str, Any]]) -> int:
    if not chunks:
        return 0
    expected = len(chunks)
    fts_count = upsert_retrieval_chunks(chunks, raise_on_error=True)
    if fts_count != expected:
        raise RuntimeError(f"PG FTS indexed {fts_count}/{expected} KB chunks")
    vec_count = upsert_semantic_chunks(chunks, raise_on_error=True)
    settings = get_settings()
    if settings.vector_backend == "qdrant" and settings.qdrant_url and vec_count != expected:
        raise RuntimeError(f"Qdrant indexed {vec_count}/{expected} KB chunks")
    return len(chunks)


def index_case_chunks(
    *,
    case_id: str = "",
    case_version: int | None = None,
    run_id: str = "",
    chunks: list[dict[str, Any]],
    doc_title: str = "uploaded_case",
) -> int:
    case_key = str(case_id or "").strip()
    run_key = str(run_id or "").strip()
    if (not case_key and not run_key) or not chunks:
        return 0

    normalized_case_version = None
    if case_version is not None:
        try:
            normalized_case_version = max(1, int(case_version))
        except (TypeError, ValueError):
            normalized_case_version = None

    payload: list[dict[str, Any]] = []
    for chunk in chunks:
        raw_chunk_id = str(chunk.get("chunk_id") or "").strip()
        text = str(chunk.get("text") or "").strip()
        if not raw_chunk_id or not text:
            continue
        if case_key and normalized_case_version is not None:
            chunk_id = f"{case_key}::v{normalized_case_version}::{raw_chunk_id}"
        elif case_key:
            chunk_id = f"{case_key}::{raw_chunk_id}"
        else:
            chunk_id = f"{run_key}::{raw_chunk_id}"
        payload.append(
            {
                "chunk_id": chunk_id,
                "source_scope": "case",
                "run_id": run_key or None,
                "case_id": case_key or None,
                "case_version": normalized_case_version,
                "doc_id": None,
                "doc_title": chunk.get("doc_title") or doc_title,
                "doc_version": "uploaded",
                "page_no": chunk.get("page_no"),
                "paragraph_id": chunk.get("paragraph_id"),
                "file_id": chunk.get("file_id"),
                "text": text,
            }
        )

    if not payload:
        return 0

    upsert_retrieval_chunks(payload)
    upsert_semantic_chunks(payload)
    return len(payload)


def search_case_hybrid(
    *,
    case_id: str = "",
    case_version: int | None = None,
    run_id: str = "",
    query: str,
    top_k: int = 40,
) -> list[dict[str, Any]]:
    case_key = str(case_id or "").strip()
    run_key = str(run_id or "").strip()
    if not case_key and not run_key:
        return []
    candidate_limit = min(max(top_k * 5, 40), 260)
    lexical = search_retrieval_chunks_fts(
        query,
        source_scope="case",
        run_id=run_key or None,
        case_id=case_key or None,
        case_version=case_version,
        limit=candidate_limit,
    )
    semantic = search_semantic_remote(
        query=query,
        source_scope="case",
        run_id=run_key or None,
        case_id=case_key or None,
        case_version=case_version,
        limit=candidate_limit,
    )
    return _merge_hybrid_hits(lexical, semantic, top_k=top_k)


def search_document_source_hybrid(
    *,
    run_ids: list[str],
    query: str,
    top_k: int = 40,
    conn: Any | None = None,
    query_vector: list[float] | None = None,
    query_vector_is_authoritative: bool = False,
    query_embedding_status: str | None = None,
    deadline_monotonic: float | None = None,
    semantic_enabled: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Hybrid search over only the explicitly eligible source parse runs."""
    exact_run_ids = list(
        dict.fromkeys(str(value or "").strip() for value in run_ids if str(value or "").strip())
    )
    if not exact_run_ids:
        return [], {
            "retrieval_mode": "lexical_only",
            "semantic_ready": False,
            "embedding_status": "no_runs",
        }
    candidate_limit = min(max(top_k * 5, 40), 360)
    lexical = search_retrieval_chunks_fts(
        query,
        source_scope="document_source",
        run_ids=exact_run_ids,
        limit=candidate_limit,
        conn=conn,
        deadline_monotonic=deadline_monotonic,
    )
    if not semantic_enabled:
        return lexical[:top_k], {
            "retrieval_mode": "lexical_only",
            "semantic_ready": False,
            "embedding_status": "skipped_supplemental_lexical",
        }
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        return lexical, {
            "retrieval_mode": "lexical_only",
            "semantic_ready": False,
            "embedding_status": "retrieval_deadline_exceeded",
        }
    source_semantic_kwargs: dict[str, Any] = {
        "query": query,
        "run_ids": exact_run_ids,
        "limit": candidate_limit,
        "conn": conn,
        "deadline_monotonic": deadline_monotonic,
    }
    if query_vector_is_authoritative:
        source_semantic_kwargs.update({
            "query_vector": query_vector,
            "query_vector_is_authoritative": True,
            "query_embedding_status": query_embedding_status,
        })
    semantic, semantic_meta = search_document_source_semantic_remote(
        **source_semantic_kwargs
    )
    return _merge_hybrid_hits(lexical, semantic, top_k=top_k), semantic_meta


from app.services.document_source_version_service import source_qualified_retrieval


@source_qualified_retrieval
def search_kb_hybrid(
    *,
    query: str,
    doc_ids: list[str],
    doc_run_pairs: list[tuple[str, str]] | None = None,
    doc_projection_triples: list[tuple[str, str, str]] | None = None,
    lifecycle_scopes: list[tuple[str, str, str, str]] | None = None,
    top_k: int = 40,
    require_searchable: bool = True,
    conn: Any | None = None,
    candidate_postprocessor: (
        Callable[[str, list[dict[str, Any]], int], list[dict[str, Any]]] | None
    ) = None,
    candidate_pool_multiplier: int = 5,
    defer_candidate_selection: bool = False,
    deferred_candidate_limit: int | None = None,
    prioritize_query_terms: bool = False,
    query_facet_ranking: bool = False,
    query_title_context: bool = False,
    query_facet_doc_ids: list[str] | None = None,
    query_vector: list[float] | None = None,
    query_vector_is_authoritative: bool = False,
    query_embedding_status: str | None = None,
    deadline_monotonic: float | None = None,
    semantic_enabled: bool = True,
    rank_only_fusion: bool = False,
    retrieval_trace: dict[str, Any] | None = None,
    parallel_retrieval: bool = False,
    lexical_conn: Any | None = None,
    lexical_deadline_monotonic: float | None = None,
    _lexical_cache: dict | None = None,
) -> list[dict[str, Any]]:
    requested_lifecycle_scopes = list(lifecycle_scopes or [])
    exact_lifecycle_scopes = list(
        dict.fromkeys(
            (
                str(doc).strip(),
                str(tier).strip().lower().replace("-", "_"),
                str(identity).strip(),
                str(lifecycle_hash).strip(),
            )
            for doc, tier, identity, lifecycle_hash in requested_lifecycle_scopes
            if str(doc).strip()
            and str(tier).strip().lower().replace("-", "_")
            in {"approved_derived", "seed"}
            and str(identity).strip()
            and str(lifecycle_hash).strip()
        )
    )
    if requested_lifecycle_scopes and len(exact_lifecycle_scopes) != len(
        dict.fromkeys(tuple(item) for item in requested_lifecycle_scopes)
    ):
        return []
    requested_triples = list(doc_projection_triples or [])
    exact_triples = list(
        dict.fromkeys(
            (str(doc).strip(), str(run).strip(), str(projection).strip())
            for doc, run, projection in requested_triples
            if str(doc).strip() and str(run).strip() and str(projection).strip()
        )
    )
    if requested_triples and len(exact_triples) != len(
        dict.fromkeys(tuple(item) for item in requested_triples)
    ):
        return []
    requested_pairs = list(doc_run_pairs or [])
    exact_pairs = list(
        dict.fromkeys(
            (str(doc).strip(), str(run).strip())
            for doc, run in requested_pairs
            if str(doc).strip() and str(run).strip()
        )
    )
    if requested_pairs and len(exact_pairs) != len(
        dict.fromkeys(tuple(item) for item in requested_pairs)
    ):
        return []
    exact_doc_ids = [doc_id for doc_id, _run_id, _projection_id in exact_triples]
    exact_doc_ids.extend(doc_id for doc_id, _run_id in exact_pairs)
    exact_doc_ids.extend(
        doc_id for doc_id, _tier, _identity, _lifecycle_hash in exact_lifecycle_scopes
    )
    clean_doc_ids = list(dict.fromkeys(exact_doc_ids)) if exact_doc_ids else list(
        dict.fromkeys(str(item).strip() for item in doc_ids if str(item).strip())
    )
    if not clean_doc_ids:
        return []
    candidate_limit = min(
        max(top_k * max(1, int(candidate_pool_multiplier)), 40),
        360,
    )
    if defer_candidate_selection and deferred_candidate_limit is not None:
        candidate_limit = min(
            candidate_limit,
            max(top_k, int(deferred_candidate_limit)),
        )
    distilled_doc_ids: list[str] = []
    ordinary_doc_ids = clean_doc_ids
    version_by_doc: dict[str, dict[str, Any]] = {}
    strict_meta: dict[str, Any] | None = None
    exact_scope = None
    if exact_triples or exact_pairs or exact_lifecycle_scopes:
        from app.services.document_version_scope_service import (
            ApprovedDerivedScope,
            CanonicalDocumentScope,
            DocumentVersionScope,
            SeedScope,
        )

        # Targeted derivation and pinned raw-document chat pass an immutable
        # source pair. Do not resolve a newer active pointer a second time.
        exact_scope = DocumentVersionScope(
            canonical_pairs=tuple(
                exact_pairs
                or [(doc_id, run_id) for doc_id, run_id, _projection_id in exact_triples]
            ),
            canonical_scopes=tuple(
                CanonicalDocumentScope(doc_id, run_id, projection_id)
                for doc_id, run_id, projection_id in exact_triples
            ),
            approved_derived_scopes=tuple(
                ApprovedDerivedScope(doc_id, identity, lifecycle_hash)
                for doc_id, tier, identity, lifecycle_hash in exact_lifecycle_scopes
                if tier == "approved_derived"
            ),
            seed_scopes=tuple(
                SeedScope(doc_id, identity, lifecycle_hash)
                for doc_id, tier, identity, lifecycle_hash in exact_lifecycle_scopes
                if tier == "seed"
            ),
        )
    elif (
        conn is not None
        and (
            deadline_monotonic is None
            or time.monotonic() < deadline_monotonic
        )
    ):
        from app.core.database import fetch_all
        from app.services.document_distillation_lifecycle_service import projected_kb_doc_id

        distilled_rows = fetch_all(
            conn,
            """SELECT doc_id,index_status,is_searchable
               FROM kb_documents
               WHERE doc_id = ANY(%s) AND source_channel = 'distillation'""",
            (clean_doc_ids,),
        )
        requested_distilled_set = {
            str(row.get("doc_id") or "")
            for row in distilled_rows
            if str(row.get("doc_id") or "")
        }
        versions = fetch_all(
            conn,
            """SELECT version_id,parse_run_id
               FROM distilled_document_versions
               WHERE lifecycle_status='current'""",
        ) if requested_distilled_set else []
        for version in versions:
            doc_id = projected_kb_doc_id(str(version.get("version_id") or ""))
            if doc_id in requested_distilled_set:
                version_by_doc[doc_id] = version
        searchable_rows = {
            str(row.get("doc_id") or "")
            for row in distilled_rows
            if row.get("index_status") == "success" and bool(row.get("is_searchable"))
        }
        distilled_doc_ids = [
            doc_id for doc_id in clean_doc_ids
            if doc_id in version_by_doc and doc_id in searchable_rows
        ]
        ordinary_doc_ids = [doc_id for doc_id in clean_doc_ids if doc_id not in requested_distilled_set]

    lexical_doc_ids = ordinary_doc_ids + distilled_doc_ids
    # D9: resolve every document's active version *before* touching an index, so
    # canonical documents are queried as exact (doc_id, run_id) pairs and
    # legacy/derived ones as doc_id + run_id IS NULL. Nothing here is doc-only.
    lexical_scope = exact_scope or _resolve_kb_version_scope(conn, lexical_doc_ids)

    def read_lexical(sql_conn, sql_deadline):
        # The LinearRAG wrapper establishes a lexical safety net, then may
        # request hybrid rescue with precisely the same lexical inputs. Cache
        # only completed raw candidates inside that one wrapper invocation;
        # fusion, enrichment and source eligibility rechecks still run normally.
        key = (query, tuple(lexical_scope.canonical_triples),
               tuple(lexical_scope.canonical_pairs), tuple(lexical_scope.lifecycle_scopes),
               tuple(lexical_scope.legacy_doc_ids), candidate_limit, require_searchable,
               bool(prioritize_query_terms), bool(query_facet_ranking), bool(query_title_context),
               tuple(query_facet_doc_ids or []))
        if _lexical_cache is not None and key in _lexical_cache:
            return deepcopy(_lexical_cache[key])
        from app.retrieval.pg_fts import lexical_candidate_sort_key

        hits = []
        if lexical_doc_ids:
            variants = formula_query_variants(query)
            literal_count = 0
            try:
                for index, variant in enumerate(variants):
                    hits.extend(_grouped_lexical_candidates(
                        variant, scope=lexical_scope, candidate_limit=candidate_limit,
                        require_searchable=require_searchable,
                        prioritize_query_terms=bool(prioritize_query_terms),
                        query_facet_ranking=bool(query_facet_ranking),
                        **({"query_title_context": True} if query_title_context else {}),
                        query_facet_doc_ids=list(query_facet_doc_ids or []),
                        conn=sql_conn, deadline_monotonic=sql_deadline,
                    ))
                    if index == 0:
                        literal_count = len(hits)
            except Exception as exc:
                if len(variants) > 1:
                    hits.extend(getattr(exc, "lexical_candidates", []))
                    merged = _dedupe_by_chunk_id(hits)
                    exc.lexical_candidates = (sorted(merged, key=lexical_candidate_sort_key)[:candidate_limit]
                                              if len(merged) > literal_count else merged)
                raise
            if len(variants) > 1:
                hits = _dedupe_by_chunk_id(hits)
                # An equivalent query returning only the original hits must
                # preserve the original channel's order and rank scores.
                if len(hits) > literal_count:
                    hits = sorted(hits, key=lexical_candidate_sort_key)[:candidate_limit]
        if _lexical_cache is not None:
            _lexical_cache[key] = deepcopy(hits)
        return hits

    trace = retrieval_trace if retrieval_trace is not None else {}
    trace.setdefault("semantic_attempted", False)
    # Source QA arrives with its single embedding already attempted. Resolve
    # every scope before forking. Only the ordinary Qdrant reader is submitted:
    # it accepts immutable scope/vector values and never receives a DB handle.
    # Legacy distilled retrieval owns SQL and keeps its existing serial path.
    parallel = bool(parallel_retrieval and query_vector_is_authoritative
                    and deadline_monotonic is not None and not distilled_doc_ids)
    if parallel:
        ordinary_scope = exact_scope or _resolve_kb_version_scope(conn, ordinary_doc_ids)
        semantic_trace: dict[str, Any] = {}
        lexical = []
        semantic = []
        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="kb-semantic")
        future = None
        try:
            if semantic_enabled and ordinary_doc_ids and time.monotonic() < deadline_monotonic:
                trace["semantic_attempted"] = True
                future = executor.submit(
                    _grouped_semantic_candidates, query, scope=ordinary_scope,
                    candidate_limit=candidate_limit, require_searchable=require_searchable,
                    deadline_monotonic=deadline_monotonic, query_vector=query_vector,
                    query_vector_is_authoritative=True, retrieval_trace=semantic_trace,
                )
            lexical_started = time.monotonic()
            sql_conn = lexical_conn if lexical_conn is not None else conn
            sql_deadline = min(deadline_monotonic, lexical_deadline_monotonic or deadline_monotonic)
            sql_budget = getattr(sql_conn, "_budget", None)
            try:
                if time.monotonic() >= sql_deadline:
                    raise RetrievalDeadlineExceeded("lexical_sql")
                with sql_budget.in_stage("lexical_sql") if sql_budget is not None else nullcontext():
                    lexical = read_lexical(sql_conn, sql_deadline)
                if time.monotonic() >= sql_deadline:
                    trace["lexical_deadline_exceeded"] = True
                    trace["lexical_failure_stage"] = "lexical_sql"
            except RetrievalDeadlineExceeded as exc:
                lexical = getattr(exc, "lexical_candidates", [])
                trace["lexical_deadline_exceeded"] = True
                trace["lexical_failure_stage"] = "lexical_sql"
            except Exception as exc:
                logger.exception("Lexical retrieval failed; retaining semantic results")
                lexical = getattr(exc, "lexical_candidates", [])
                trace["lexical_error"] = type(exc).__name__
                trace["lexical_failure_stage"] = "lexical_sql"
            finally:
                trace["lexical_ms"] = round((time.monotonic() - lexical_started) * 1000, 1)
            if future is not None:
                # With lexical hits, preserve the caller's hydration reserve.
                # If lexical found nothing, semantic can use the full budget.
                semantic_wait_deadline = sql_deadline if lexical else deadline_monotonic
                try:
                    semantic = future.result(timeout=max(0.0, semantic_wait_deadline - time.monotonic()))
                except (FutureTimeout, RetrievalDeadlineExceeded):
                    trace["qdrant_timed_out"] = True
                except Exception as exc:
                    trace["semantic_error"] = type(exc).__name__
                finally:
                    # Never expose a trace dict still being mutated by an I/O
                    # worker after the caller's deadline. HTTP itself is bounded
                    # by that same absolute deadline; it has no database access.
                    if future.done():
                        trace.update(dict(semantic_trace))
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
        trace["parallel_retrieval"] = True
        trace["lexical_deadline_monotonic"] = sql_deadline
    else:
        lexical_started = time.monotonic()
        budget = getattr(conn, "_budget", None)
        try:
            with budget.in_stage("lexical_sql") if budget is not None else nullcontext():
                lexical = read_lexical(conn, deadline_monotonic)
        except RetrievalDeadlineExceeded as exc:
            trace["lexical_deadline_exceeded"] = True
            trace["lexical_failure_stage"] = "lexical_sql"
            lexical = getattr(exc, "lexical_candidates", [])
            if not lexical:
                raise
        except Exception as exc:
            trace["lexical_error"] = type(exc).__name__
            trace["lexical_failure_stage"] = "lexical_sql"
            lexical = getattr(exc, "lexical_candidates", [])
        finally:
            trace["lexical_ms"] = round((time.monotonic() - lexical_started) * 1000, 1)

        semantic: list[dict[str, Any]] = []
        try:
            if (
                semantic_enabled
                and ordinary_doc_ids
                and (
                    deadline_monotonic is None
                    or time.monotonic() < deadline_monotonic
                )
            ):
                trace["semantic_attempted"] = True
                ordinary_scope = exact_scope or _resolve_kb_version_scope(conn, ordinary_doc_ids)
                semantic.extend(
                    _grouped_semantic_candidates(
                        query,
                        scope=ordinary_scope,
                        candidate_limit=candidate_limit,
                        require_searchable=require_searchable,
                        deadline_monotonic=deadline_monotonic,
                        query_vector=query_vector if query_vector_is_authoritative else None,
                        query_vector_is_authoritative=query_vector_is_authoritative,
                        **({"retrieval_trace": retrieval_trace} if retrieval_trace is not None else {}),
                    )
                )
            if (
                semantic_enabled
                and distilled_doc_ids
                and conn is not None
                and (
                    deadline_monotonic is None
                    or time.monotonic() < deadline_monotonic
                )
            ):
                distilled_semantic_kwargs: dict[str, Any] = {
                    "query": query,
                    "doc_ids": distilled_doc_ids,
                    "limit": candidate_limit,
                    "deadline_monotonic": deadline_monotonic,
                }
                if query_vector_is_authoritative:
                    distilled_semantic_kwargs.update({
                        "query_vector": query_vector,
                        "query_vector_is_authoritative": True,
                        "query_embedding_status": query_embedding_status,
                    })
                strict_hits, strict_meta = search_distilled_semantic_remote(
                    conn,
                    **distilled_semantic_kwargs,
                )
                for hit in strict_hits:
                    allowed, _ = hard_context_allows(query, str(hit.get("text") or ""))
                    if allowed:
                        semantic.append(hit)
        except RetrievalDeadlineExceeded:
            # Preserve any ordinary semantic block that completed before a later
            # distilled block exhausted the shared deadline.
            pass


    ranked = _merge_hybrid_hits(
        lexical,
        semantic,
        rank_only_fusion=rank_only_fusion,
        top_k=(
            candidate_limit
            if candidate_postprocessor is not None or defer_candidate_selection
            else top_k
        ),
    )
    if candidate_postprocessor is not None and not defer_candidate_selection:
        ranked = candidate_postprocessor(query, ranked, top_k)
    if distilled_doc_ids:
        distilled_set = set(distilled_doc_ids)
        distilled_mode = str((strict_meta or {}).get("retrieval_mode") or "lexical_only")
        embedding_status = str((strict_meta or {}).get("embedding_status") or "not_started")
        for hit in ranked:
            if str(hit.get("doc_id") or "") in distilled_set:
                hit["_retrieval_mode"] = distilled_mode
                hit["_embedding_status"] = embedding_status
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        # Distilled lexical rows require lifecycle/provenance hydration. If
        # there is no budget left, fail those rows closed and retain only
        # ordinary KB rows already bounded by the exact readable doc scope.
        distilled_set = set(distilled_doc_ids)
        return [
            hit
            for hit in ranked
            if str(hit.get("doc_id") or "") not in distilled_set
        ]
    if exact_lifecycle_scopes:
        # Exact typed lifecycle rows have already been constrained in both
        # readers. The legacy distillation hydrator uses a different version /
        # projection-asset contract and must not reclassify these rows.
        return ranked
    if not ranked:
        return []
    if conn is None:
        return ranked
    try:
        return enrich_kb_search_hits(
            conn,
            ranked,
            version_by_doc=version_by_doc,
            distilled_doc_ids=set(distilled_doc_ids),
            deadline_monotonic=deadline_monotonic,
        )
    except RetrievalDeadlineExceeded:
        distilled_set = set(distilled_doc_ids)
        return [
            hit
            for hit in ranked
            if str(hit.get("doc_id") or "") not in distilled_set
        ]


def enrich_kb_search_hits(
    conn: Any,
    hits: list[dict[str, Any]],
    *,
    version_by_doc: dict[str, dict[str, Any]] | None = None,
    distilled_doc_ids: set[str] | None = None,
    deadline_monotonic: float | None = None,
) -> list[dict[str, Any]]:
    """Attach exact projection evidence identities and fail V2 assets closed."""
    if not hits:
        return []
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        return []
    from app.core.database import fetch_all
    from app.services.document_distillation_lifecycle_service import projected_kb_doc_id
    from app.services.document_distillation_skill_projection_service import projection_asset_id

    doc_ids = list(dict.fromkeys(str(hit.get("doc_id") or "") for hit in hits if hit.get("doc_id")))
    if distilled_doc_ids is None:
        distilled_rows = fetch_all(
            conn,
            """SELECT doc_id,index_status,is_searchable
               FROM kb_documents
               WHERE doc_id = ANY(%s) AND source_channel='distillation'""",
            (doc_ids,),
        ) if doc_ids else []
        distilled_set = {str(row.get("doc_id") or "") for row in distilled_rows}
        eligible_distilled_set = {
            str(row.get("doc_id") or "")
            for row in distilled_rows
            if row.get("index_status") == "success" and bool(row.get("is_searchable"))
        }
    else:
        distilled_set = set(distilled_doc_ids)
        eligible_distilled_set = set(distilled_doc_ids)
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        return [
            hit
            for hit in hits
            if str(hit.get("doc_id") or "") not in distilled_set
        ]
    versions = dict(version_by_doc or {})
    unresolved = eligible_distilled_set - set(versions)
    if unresolved:
        for version in fetch_all(
            conn,
            "SELECT version_id,parse_run_id FROM distilled_document_versions WHERE lifecycle_status='current'",
        ):
            doc_id = projected_kb_doc_id(str(version.get("version_id") or ""))
            if doc_id in unresolved:
                versions[doc_id] = version
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        return [
            hit
            for hit in hits
            if str(hit.get("doc_id") or "") not in distilled_set
        ]
    wanted_assets = {
        projection_asset_id(str(hit.get("chunk_id") or ""))
        for hit in hits
        if str(hit.get("doc_id") or "") in versions and versions[str(hit.get("doc_id") or "")].get("parse_run_id")
    }
    asset_rows = fetch_all(
        conn,
        """SELECT projection_asset_id,version_id,metadata_json
           FROM document_projection_assets
           WHERE projection_asset_id = ANY(%s)""",
        (list(wanted_assets),),
    ) if wanted_assets else []
    assets = {str(row.get("projection_asset_id") or ""): row for row in asset_rows}
    enriched: list[dict[str, Any]] = []
    for hit in hits:
        doc_id = str(hit.get("doc_id") or "")
        chunk_id = str(hit.get("chunk_id") or "")
        if doc_id not in distilled_set:
            enriched.append(
                {
                    **hit,
                    "source_chunk_id": chunk_id or hit.get("source_chunk_id"),
                    "ref_id": hit.get("ref_id"),
                    "version_id": hit.get("version_id"),
                    "source_type": hit.get("source_type") or "paragraph",
                }
            )
            continue
        if doc_id not in eligible_distilled_set:
            continue
        version = versions.get(doc_id)
        if not version:
            continue
        ref_id = projection_asset_id(chunk_id)
        asset = assets.get(ref_id)
        if version.get("parse_run_id") and (
            not asset or str(asset.get("version_id") or "") != str(version.get("version_id") or "")
        ):
            continue
        metadata = {}
        if asset:
            raw = asset.get("metadata_json")
            if isinstance(raw, dict):
                metadata = raw
            elif raw:
                try:
                    metadata = json.loads(raw)
                except (TypeError, ValueError):
                    metadata = {}
        projection_kind = str(metadata.get("projection_kind") or "")
        enriched.append(
            {
                **hit,
                "source_chunk_id": chunk_id,
                "ref_id": ref_id if asset else None,
                "version_id": version.get("version_id"),
                "source_type": "table" if projection_kind.startswith("table_") else "paragraph",
            }
        )
    return enriched


@source_qualified_retrieval
def search_kb_linearrag_with_meta(
    *,
    query: str,
    doc_ids: list[str],
    top_k: int = 40,
    domain: str = "medical",
    mode: str = "live",
    conn: Any = None,
    resolved_scope: Any = None,
    deadline_monotonic: float | None = None,
    prioritize_query_terms: bool = False,
    query_facet_ranking: bool = False,
    query_facet_doc_ids: list[str] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """LinearRAG KB retrieval with metadata.

    Args:
        domain: 'medical' (default) or 'general'.
        mode: 'live' (default), 'shadow' (run graph but return hybrid only), 'off'.
        conn: optional DB connection. If None, one connection owns the whole request.
        resolved_scope: optional immutable scope already resolved by the v3
            gateway. Supplying it prevents graph readers and hybrid rescue from
            observing a different active projection mid-request.
        deadline_monotonic: optional absolute request deadline. Legacy callers
            that omit it retain the prior unbounded wrapper behavior.

    Returns: (hits, meta) where meta = {"fallback_reason": str | None, ...}
    """
    import time as _time

    # Open once and recurse with the owned connection. In particular, the
    # general router must not open one connection for graph readiness and a
    # second connection for activation after an activation pointer switch.
    if conn is None:
        from app.core.database import get_conn as _get_conn

        with _get_conn() as owned:
            return search_kb_linearrag_with_meta(
                query=query,
                doc_ids=doc_ids,
                top_k=top_k,
                domain=domain,
                mode=mode,
                conn=owned,
                resolved_scope=resolved_scope,
                deadline_monotonic=deadline_monotonic,
                prioritize_query_terms=prioritize_query_terms,
                query_facet_ranking=query_facet_ranking,
                query_facet_doc_ids=query_facet_doc_ids,
            )

    from app.retrieval.linearrag.entity_activation import activate_entities
    from app.retrieval.linearrag.passage_retrieval import retrieve_passages
    from app.retrieval.linearrag.query_router import should_use_linearrag

    def _deadline_expired() -> bool:
        return (
            deadline_monotonic is not None
            and _time.monotonic() >= deadline_monotonic
        )

    lexical_baseline: list[dict[str, Any]] = []

    def _deadline_result() -> tuple[list[dict[str, Any]], dict[str, Any]]:
        return list(lexical_baseline), {
            "fallback_reason": "retrieval_deadline_exceeded",
            "deadline_exceeded": True,
            "retrieval_mode": "lexical_only" if lexical_baseline else "none",
        }

    if _deadline_expired():
        return _deadline_result()
    if not doc_ids:
        return [], {"fallback_reason": "no_doc_ids"}

    # This is the only active-pointer resolution in the wrapper. A gateway
    # request supplies its already-frozen scope; legacy direct callers receive
    # the v2-compatible resolver result here.
    scope = resolved_scope or _resolve_kb_version_scope(conn, doc_ids)
    if _deadline_expired():
        return _deadline_result()

    lexical_cache: dict = {}

    def _hybrid_fallback(*, semantic_enabled: bool = True) -> list[dict[str, Any]]:
        if _deadline_expired():
            return []
        exact_triples = list(getattr(scope, "canonical_triples", ()) or ())
        exact_pairs = list(getattr(scope, "canonical_pairs", ()) or ())
        exact_lifecycle_scopes = list(getattr(scope, "lifecycle_scopes", ()) or ())
        exact_doc_ids = list(getattr(scope, "legacy_doc_ids", ()) or ())
        if exact_triples or exact_lifecycle_scopes:
            return search_kb_hybrid(
                query=query,
                doc_ids=[
                    *[doc_id for doc_id, _run_id, _projection_id in exact_triples],
                    *[
                        doc_id
                        for doc_id, _tier, _identity, _lifecycle_hash
                        in exact_lifecycle_scopes
                    ],
                ],
                doc_run_pairs=exact_pairs,
                doc_projection_triples=exact_triples,
                lifecycle_scopes=exact_lifecycle_scopes,
                top_k=top_k,
                conn=conn,
                deadline_monotonic=deadline_monotonic,
                semantic_enabled=semantic_enabled,
                _lexical_cache=lexical_cache,
                prioritize_query_terms=prioritize_query_terms,
                query_facet_ranking=query_facet_ranking,
                query_facet_doc_ids=query_facet_doc_ids,
                candidate_postprocessor=(
                    prioritize_candidates if prioritize_query_terms else None
                ),
            )
        if exact_pairs:
            return search_kb_hybrid(
                query=query,
                doc_ids=[doc_id for doc_id, _run_id in exact_pairs],
                doc_run_pairs=exact_pairs,
                top_k=top_k,
                conn=conn,
                deadline_monotonic=deadline_monotonic,
                semantic_enabled=semantic_enabled,
                _lexical_cache=lexical_cache,
                prioritize_query_terms=prioritize_query_terms,
                query_facet_ranking=query_facet_ranking,
                query_facet_doc_ids=query_facet_doc_ids,
                candidate_postprocessor=(
                    prioritize_candidates if prioritize_query_terms else None
                ),
            )
        # Legacy direct callers remain compatible. v3 gateway scopes never use
        # this branch because projection-less/null-run evidence fails closed.
        return search_kb_hybrid(
            query=query,
            doc_ids=exact_doc_ids or doc_ids,
            top_k=top_k,
            conn=conn,
            deadline_monotonic=deadline_monotonic,
            semantic_enabled=semantic_enabled,
            _lexical_cache=lexical_cache,
            prioritize_query_terms=prioritize_query_terms,
            query_facet_ranking=query_facet_ranking,
            query_facet_doc_ids=query_facet_doc_ids,
            candidate_postprocessor=(
                prioritize_candidates if prioritize_query_terms else None
            ),
        )

    # Always establish a cheap, scope-pinned lexical safety net before graph
    # activation or semantic embedding. Later deadline exits may return only
    # this baseline, but never fabricate or expose an unvalidated partial row.
    lexical_baseline = _hybrid_fallback(semantic_enabled=False)
    if _deadline_expired():
        return _deadline_result()

    # ── Domain-aware NER + routing ──
    if _deadline_expired():
        return _deadline_result()
    if domain == "medical":
        from app.retrieval.linearrag.medical_ner import extract_entities
        query_entities = extract_entities(query)
        router_decision = should_use_linearrag(query, query_entities, domain="medical")
    else:
        from app.retrieval.linearrag.ner_strategy import get_ner_strategy
        _ner = get_ner_strategy(domain)
        query_entities = _ner.extract_entities(query)
        # For general, check if any doc has a ready trigraph
        has_trigraph = _has_trigraph_data(
            conn, doc_ids, domain, resolved_scope=scope
        )
        router_decision = should_use_linearrag(
            query, query_entities, domain="general", has_trigraph_data=has_trigraph,
        )
    if _deadline_expired():
        return _deadline_result()

    if not router_decision.use_linearrag:
        hybrid_hits = _hybrid_fallback()
        if _deadline_expired():
            return _deadline_result()
        return hybrid_hits, {
            "fallback_reason": f"router_rejected:{router_decision.reason}",
        }

    # ── Graph retrieval ──
    def _do_graph(c: Any) -> tuple[list[dict], dict]:
        t0 = _time.monotonic()
        try:
            if _deadline_expired():
                return _deadline_result()
            activated, embed_status = activate_entities(
                c, query=query, doc_ids=doc_ids, domain=domain,
                resolved_scope=scope,
                deadline_monotonic=deadline_monotonic,
            )
            if embed_status == "deadline_timeout" or _deadline_expired():
                return _deadline_result()

            if not activated:
                if embed_status == "timeout":
                    reason = "activation_timeout"
                elif embed_status == "error":
                    reason = "activation_error"
                else:
                    reason = "no_activated_entities"
                fallback_hits = _hybrid_fallback()
                if _deadline_expired():
                    return _deadline_result()
                return fallback_hits, {"fallback_reason": reason}

            if _deadline_expired():
                return _deadline_result()
            hits = retrieve_passages(
                c,
                activated_entities=activated,
                doc_ids=doc_ids,
                top_k=top_k,
                resolved_scope=scope,
            )
            if _deadline_expired():
                return _deadline_result()
            if not hits:
                fallback_hits = _hybrid_fallback()
                if _deadline_expired():
                    return _deadline_result()
                return fallback_hits, {"fallback_reason": "empty_passages"}
            hits = enrich_kb_search_hits(
                c,
                hits,
                deadline_monotonic=deadline_monotonic,
            )
            if _deadline_expired():
                return _deadline_result()
            if not hits:
                fallback_hits = _hybrid_fallback()
                if _deadline_expired():
                    return _deadline_result()
                return fallback_hits, {"fallback_reason": "strict_filter_empty"}

            # General domain: merge graph + hybrid results
            if domain == "general":
                hybrid_hits = _hybrid_fallback()
                if _deadline_expired():
                    return _deadline_result()
                merged = _dedupe_merge_graph_hybrid(hits, hybrid_hits, max_total=top_k)
                return merged, {"fallback_reason": None}

            merged = _dedupe_merge_graph_hybrid(
                hits,
                lexical_baseline,
                max_total=top_k,
            )
            return merged, {
                "fallback_reason": None,
                "medical_graph_hit_count": len(hits),
                "lexical_safety_net_count": len(lexical_baseline),
                "graph_lexical_merged": True,
                "merged_candidate_count": len(merged),
            }

        except Exception:
            if _deadline_expired():
                return _deadline_result()
            fallback_hits = _hybrid_fallback()
            if _deadline_expired():
                return _deadline_result()
            return fallback_hits, {"fallback_reason": "activation_error"}

    # Shadow mode: run graph path but return hybrid results, record comparison
    if mode == "shadow" and domain == "general":
        if _deadline_expired():
            return _deadline_result()
        t0 = _time.monotonic()
        hybrid_hits = _hybrid_fallback()
        if _deadline_expired():
            return _deadline_result()
        hybrid_ms = (_time.monotonic() - t0) * 1000

        shadow_meta: dict[str, Any] = {
            "mode": "shadow",
            "domain": domain,
            "router_decision": {
                "use_linearrag": router_decision.use_linearrag,
                "reason": router_decision.reason,
            },
        }

        # Run graph path in background for comparison
        try:
            t1 = _time.monotonic()
            graph_hits, _ = _do_graph(conn)
            if _deadline_expired():
                return _deadline_result()
            graph_ms = (_time.monotonic() - t1) * 1000

            hybrid_ids = {h.get("chunk_id") for h in hybrid_hits if h.get("chunk_id")}
            graph_ids = {h.get("chunk_id") for h in graph_hits if h.get("chunk_id")}
            shadow_meta.update({
                "graph_hits_count": len(graph_hits),
                "hybrid_hits_count": len(hybrid_hits),
                "overlap_count": len(hybrid_ids & graph_ids),
                "graph_unique_in_top10": len(
                    [h for h in graph_hits[:10] if h.get("chunk_id") not in hybrid_ids]
                ),
                "latency_graph_ms": round(graph_ms, 1),
                "latency_hybrid_ms": round(hybrid_ms, 1),
            })
        except Exception:
            shadow_meta["graph_error"] = True

        return hybrid_hits, {
            "fallback_reason": None,
            "linearrag_general_shadow": shadow_meta,
        }

    # Live mode
    result = _do_graph(conn)
    if _deadline_expired():
        return _deadline_result()
    return result


def _has_trigraph_data(
    conn: Any,
    doc_ids: list[str],
    domain: str,
    *,
    resolved_scope: Any = None,
) -> bool:
    """Check if any doc in the set has a non-empty graph matching the domain.

    Accepts an optional open connection. When absent, the helper opens a short-lived
    connection so the general-domain router still works via the public API.
    """
    if not doc_ids:
        return False
    from app.core.database import fetch_one, get_conn
    from app.services.trigraph_orchestrator import _normalize_domain

    from app.services.document_version_scope_service import linearrag_projection_filter

    scope = resolved_scope or _resolve_kb_version_scope(conn, doc_ids)
    graph_filter, graph_params = linearrag_projection_filter(scope, alias="te")
    placeholders = ",".join(["%s"] * len(doc_ids))

    def _query(c: Any) -> bool:
        # D14 named gate: `graph_status='success'` on the document is not enough
        # — a canonical document must also have graph rows for the parse run its
        # pointer currently names, or the router would send the query to a graph
        # built from a superseded version.
        row = fetch_one(
            c,
            f"""SELECT 1 AS ok FROM kb_documents d
                 WHERE d.doc_id IN ({placeholders})
                   AND d.graph_status = 'success' AND d.graph_entity_count > 0
                   AND COALESCE(d.graph_domain, 'medical') = %s
                   AND EXISTS (
                         SELECT 1 FROM trigraph_entities te
                          WHERE te.doc_id = d.doc_id
                            AND {graph_filter}
                       )
                 LIMIT 1""",
            (*doc_ids, _normalize_domain(domain), *graph_params),
        )
        return bool(row)

    if conn is not None:
        return _query(conn)

    with get_conn() as c:
        return _query(c)


def _dedupe_merge_graph_hybrid(
    graph_hits: list[dict],
    hybrid_hits: list[dict],
    *,
    max_total: int,
) -> list[dict]:
    """Deduplicate and merge graph + hybrid results.

    Graph hits get a slight boost (1.05x) to prefer structured matches.
    Dedup by chunk_id, keeping the higher-scored version.
    """
    seen: dict[str, dict] = {}

    for hit in graph_hits:
        cid = hit.get("chunk_id") or id(hit)
        boosted = dict(hit)
        boosted["retrieval_score"] = float(hit.get("retrieval_score", 0)) * 1.05
        seen[cid] = boosted

    for hit in hybrid_hits:
        cid = hit.get("chunk_id") or id(hit)
        if cid not in seen or float(hit.get("retrieval_score", 0)) > seen[cid].get("retrieval_score", 0):
            seen[cid] = hit

    merged = sorted(seen.values(), key=lambda h: float(h.get("retrieval_score", 0)), reverse=True)
    return merged[:max_total]


def search_kb_linearrag(
    *,
    query: str,
    doc_ids: list[str],
    top_k: int = 40,
    deadline_monotonic: float | None = None,
) -> list[dict[str, Any]]:
    """LinearRAG KB retrieval (simple interface). Output compatible with search_kb_hybrid()."""
    hits, _ = search_kb_linearrag_with_meta(
        query=query,
        doc_ids=doc_ids,
        top_k=top_k,
        deadline_monotonic=deadline_monotonic,
    )
    return hits


def require_stack_or_raise() -> None:
    """Verify PG connection at startup. Must succeed."""
    if ensure_stack_ready():
        return
    settings = get_settings()
    if settings.retrieval_strict:
        raise RuntimeError("RETRIEVAL_STACK=pg_qdrant but external stack is not ready (PG/Qdrant)")


def choose_retrieval_path() -> str:
    if ensure_stack_ready():
        return "pg_qdrant"
    settings = get_settings()
    if settings.retrieval_strict:
        return "blocked"
    return "pg_qdrant"
