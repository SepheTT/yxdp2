from __future__ import annotations

import json
import time
from typing import Any, Callable, Optional

from app.core.config import get_settings
from app.retrieval.pg_fts import ensure_pg_schema, pg_available, search_retrieval_chunks_fts, upsert_retrieval_chunks
from app.retrieval.vector_qdrant import (
    search_document_source_semantic_remote,
    search_distilled_semantic_remote,
    search_semantic_remote,
    upsert_semantic_chunks,
)
from app.services.document_semantic_context import hard_context_allows


def stack_enabled() -> bool:
    """PG is always available; check Qdrant configuration."""
    return True


def stack_available() -> bool:
    settings = get_settings()
    return bool(pg_available() and settings.qdrant_url and settings.vector_backend == "qdrant")


def ensure_stack_ready() -> bool:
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
        entry["retrieval_score"] = 0.55 * lexical + 0.35 * semantic + 0.10 * rrf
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

    if not doc_ids:
        from app.services.document_version_scope_service import DocumentVersionScope

        return DocumentVersionScope()
    if conn is not None:
        return resolve_document_version_scope(conn, doc_ids)
    from app.core.database import get_conn

    with get_conn() as owned:
        return resolve_document_version_scope(owned, doc_ids)


def _pair_batches(pairs: tuple[tuple[str, str], ...]) -> list[list[tuple[str, str]]]:
    items = list(pairs)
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
    conn: Any | None,
    deadline_monotonic: float | None,
) -> list[dict[str, Any]]:
    """Union of per-batch lexical candidates, truncated by the global key (D15)."""
    from app.retrieval.pg_fts import lexical_candidate_sort_key

    if scope.is_empty():
        return []
    collected: list[dict[str, Any]] = []
    for batch in _pair_batches(scope.canonical_pairs):
        collected.extend(
            search_retrieval_chunks_fts(
                query,
                source_scope="kb",
                doc_run_pairs=batch,
                limit=candidate_limit,
                require_searchable=require_searchable,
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
                conn=conn,
                deadline_monotonic=deadline_monotonic,
            )
        )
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
    for batch in _pair_batches(scope.canonical_pairs):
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
    if not ensure_pg_schema():
        raise RuntimeError("retrieval_chunks schema is not available")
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
    ensure_pg_schema()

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


def search_kb_hybrid(
    *,
    query: str,
    doc_ids: list[str],
    doc_run_pairs: list[tuple[str, str]] | None = None,
    top_k: int = 40,
    require_searchable: bool = True,
    conn: Any | None = None,
    candidate_postprocessor: (
        Callable[[str, list[dict[str, Any]], int], list[dict[str, Any]]] | None
    ) = None,
    candidate_pool_multiplier: int = 5,
    query_vector: list[float] | None = None,
    query_vector_is_authoritative: bool = False,
    query_embedding_status: str | None = None,
    deadline_monotonic: float | None = None,
    semantic_enabled: bool = True,
) -> list[dict[str, Any]]:
    exact_pairs = list(
        dict.fromkeys(
            (str(doc).strip(), str(run).strip())
            for doc, run in (doc_run_pairs or [])
            if str(doc).strip() and str(run).strip()
        )
    )
    clean_doc_ids = (
        list(dict.fromkeys(doc_id for doc_id, _run_id in exact_pairs))
        if exact_pairs
        else [str(item).strip() for item in doc_ids if str(item).strip()]
    )
    if not clean_doc_ids:
        return []
    candidate_limit = min(
        max(top_k * max(1, int(candidate_pool_multiplier)), 40),
        360,
    )
    distilled_doc_ids: list[str] = []
    ordinary_doc_ids = clean_doc_ids
    version_by_doc: dict[str, dict[str, Any]] = {}
    strict_meta: dict[str, Any] | None = None
    exact_scope = None
    if exact_pairs:
        from app.services.document_version_scope_service import DocumentVersionScope

        # Targeted derivation and pinned raw-document chat pass an immutable
        # source pair. Do not resolve a newer active pointer a second time.
        exact_scope = DocumentVersionScope(canonical_pairs=tuple(exact_pairs))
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
    lexical = (
        _grouped_lexical_candidates(
            query,
            scope=lexical_scope,
            candidate_limit=candidate_limit,
            require_searchable=require_searchable,
            conn=conn,
            deadline_monotonic=deadline_monotonic,
        )
        if lexical_doc_ids
        else []
    )

    semantic: list[dict[str, Any]] = []
    if (
        semantic_enabled
        and
        ordinary_doc_ids
        and (
            deadline_monotonic is None
            or time.monotonic() < deadline_monotonic
        )
    ):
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
            )
        )
    if (
        semantic_enabled
        and
        distilled_doc_ids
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

    ranked = _merge_hybrid_hits(
        lexical,
        semantic,
        top_k=candidate_limit if candidate_postprocessor is not None else top_k,
    )
    if candidate_postprocessor is not None:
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
    return enrich_kb_search_hits(
        conn,
        ranked,
        version_by_doc=version_by_doc,
        distilled_doc_ids=set(distilled_doc_ids),
        deadline_monotonic=deadline_monotonic,
    ) if conn is not None else ranked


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


def search_kb_linearrag_with_meta(
    *,
    query: str,
    doc_ids: list[str],
    top_k: int = 40,
    domain: str = "medical",
    mode: str = "live",
    conn: Any = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """LinearRAG KB retrieval with metadata.

    Args:
        domain: 'medical' (default) or 'general'.
        mode: 'live' (default), 'shadow' (run graph but return hybrid only), 'off'.
        conn: optional DB connection. If None, a fresh connection is opened.

    Returns: (hits, meta) where meta = {"fallback_reason": str | None, ...}
    """
    import time as _time

    from app.retrieval.linearrag.entity_activation import activate_entities
    from app.retrieval.linearrag.passage_retrieval import retrieve_passages
    from app.retrieval.linearrag.query_router import should_use_linearrag

    if not doc_ids:
        return [], {"fallback_reason": "no_doc_ids"}

    # ── Domain-aware NER + routing ──
    if domain == "medical":
        from app.retrieval.linearrag.medical_ner import extract_entities
        query_entities = extract_entities(query)
        router_decision = should_use_linearrag(query, query_entities, domain="medical")
    else:
        from app.retrieval.linearrag.ner_strategy import get_ner_strategy
        _ner = get_ner_strategy(domain)
        query_entities = _ner.extract_entities(query)
        # For general, check if any doc has a ready trigraph
        has_trigraph = _has_trigraph_data(conn, doc_ids, domain) if conn else False
        router_decision = should_use_linearrag(
            query, query_entities, domain="general", has_trigraph_data=has_trigraph,
        )

    if not router_decision.use_linearrag:
        hybrid_hits = search_kb_hybrid(query=query, doc_ids=doc_ids, top_k=top_k, conn=conn)
        return hybrid_hits, {
            "fallback_reason": f"router_rejected:{router_decision.reason}",
        }

    # ── Graph retrieval ──
    from app.core.database import get_conn as _get_conn

    def _do_graph(c: Any) -> tuple[list[dict], dict]:
        t0 = _time.monotonic()
        try:
            activated, embed_status = activate_entities(
                c, query=query, doc_ids=doc_ids, domain=domain,
            )

            if not activated:
                if embed_status == "timeout":
                    reason = "activation_timeout"
                elif embed_status == "error":
                    reason = "activation_error"
                else:
                    reason = "no_activated_entities"
                return search_kb_hybrid(query=query, doc_ids=doc_ids, top_k=top_k, conn=c), {"fallback_reason": reason}

            hits = retrieve_passages(c, activated_entities=activated, doc_ids=doc_ids, top_k=top_k)
            if not hits:
                return search_kb_hybrid(query=query, doc_ids=doc_ids, top_k=top_k, conn=c), {"fallback_reason": "empty_passages"}
            hits = enrich_kb_search_hits(c, hits)
            if not hits:
                return search_kb_hybrid(query=query, doc_ids=doc_ids, top_k=top_k, conn=c), {"fallback_reason": "strict_filter_empty"}

            # General domain: merge graph + hybrid results
            if domain == "general":
                hybrid_hits = search_kb_hybrid(query=query, doc_ids=doc_ids, top_k=top_k, conn=c)
                merged = _dedupe_merge_graph_hybrid(hits, hybrid_hits, max_total=top_k)
                return merged, {"fallback_reason": None}

            return hits, {"fallback_reason": None}

        except Exception:
            return search_kb_hybrid(query=query, doc_ids=doc_ids, top_k=top_k, conn=c), {"fallback_reason": "activation_error"}

    # Shadow mode: run graph path but return hybrid results, record comparison
    if mode == "shadow" and domain == "general":
        t0 = _time.monotonic()
        hybrid_hits = search_kb_hybrid(query=query, doc_ids=doc_ids, top_k=top_k, conn=conn)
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
            if conn:
                graph_hits, _ = _do_graph(conn)
            else:
                with _get_conn() as c:
                    graph_hits, _ = _do_graph(c)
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
    if conn:
        return _do_graph(conn)
    with _get_conn() as c:
        return _do_graph(c)


def _has_trigraph_data(conn: Any, doc_ids: list[str], domain: str) -> bool:
    """Check if any doc in the set has a non-empty graph matching the domain.

    Accepts an optional open connection. When absent, the helper opens a short-lived
    connection so the general-domain router still works via the public API.
    """
    if not doc_ids:
        return False
    from app.core.database import fetch_one, get_conn
    from app.services.trigraph_orchestrator import _normalize_domain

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
                            AND ((d.active_parse_run_id IS NOT NULL
                                  AND te.parse_run_id = d.active_parse_run_id)
                                 OR (d.active_parse_run_id IS NULL
                                     AND te.parse_run_id IS NULL))
                       )
                 LIMIT 1""",
            (*doc_ids, _normalize_domain(domain)),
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


def search_kb_linearrag(*, query: str, doc_ids: list[str], top_k: int = 40) -> list[dict[str, Any]]:
    """LinearRAG KB retrieval (simple interface). Output compatible with search_kb_hybrid()."""
    hits, _ = search_kb_linearrag_with_meta(query=query, doc_ids=doc_ids, top_k=top_k)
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
