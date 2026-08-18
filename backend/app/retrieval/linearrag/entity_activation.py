"""Stage 1: Entity Activation for LinearRAG.

Activates trigraph entities matching the query via exact/substring/semantic matching,
then propagates activation through mention co-occurrence edges.
"""
from __future__ import annotations

import logging
import time
from typing import Any

from app.core.database import fetch_all
from app.retrieval.linearrag import BACKFILL_EMPTY_SENTINEL
from app.retrieval.linearrag.drug_normalizer import extract_drug_aliases_from_query, normalize_query_drug_terms
from app.retrieval.linearrag.medical_ner import extract_entities
from app.services.document_version_scope_service import (
    DocumentVersionScope,
    linearrag_projection_filter,
    resolve_document_version_scope,
)

logger = logging.getLogger(__name__)

# Hard budget: max 32 candidate entities for semantic matching, 2s hard timeout
_SEMANTIC_CANDIDATE_LIMIT = 32
_EMBEDDING_TIMEOUT_SECONDS = 2.0


def _deadline_expired(deadline_monotonic: float | None) -> bool:
    return (
        deadline_monotonic is not None
        and time.monotonic() >= deadline_monotonic
    )


def _embedding_timeout_seconds(
    deadline_monotonic: float | None,
) -> float | None:
    if deadline_monotonic is None:
        return _EMBEDDING_TIMEOUT_SECONDS
    remaining = deadline_monotonic - time.monotonic()
    if remaining <= 0:
        return None
    return min(_EMBEDDING_TIMEOUT_SECONDS, remaining)


def activate_entities(
    conn,
    *,
    query: str,
    doc_ids: list[str],
    max_rounds: int = 4,
    activation_threshold: float = 0.5,
    domain: str = "medical",
    resolved_scope: DocumentVersionScope | None = None,
    deadline_monotonic: float | None = None,
) -> tuple[dict[str, float], str | None]:
    """Activate trigraph entities matching the query.

    Args:
        domain: 'medical' uses medical NER + drug canonicalization;
                'general' uses GeneralNerStrategy and skips drug normalisation.

    Returns: (activated_entities {entity_id: score}, embed_status)
    embed_status: None=normal | "timeout" | "deadline_timeout" | "error"
    """
    if _deadline_expired(deadline_monotonic):
        return {}, "deadline_timeout"
    if not query or not query.strip() or not doc_ids:
        return {}, None

    # Step 1: NER on query
    if domain == "medical":
        query_entities = extract_entities(query)
    else:
        from app.retrieval.linearrag.ner_strategy import get_ner_strategy
        query_entities = get_ner_strategy(domain).extract_entities(query)
    if _deadline_expired(deadline_monotonic):
        return {}, "deadline_timeout"

    query_terms = list({ent.text.lower() for ent in query_entities})

    # DRUG canonicalization (medical only)
    if domain == "medical":
        canonical_terms = normalize_query_drug_terms(query_entities)
        for ct in canonical_terms:
            ct_lower = ct.lower()
            if ct_lower not in set(query_terms):
                query_terms.append(ct_lower)
        # Alias-map fallback: scan raw query for drug aliases NER missed
        alias_canonical = extract_drug_aliases_from_query(query)
        for ac in alias_canonical:
            ac_lower = ac.lower()
            if ac_lower not in set(query_terms):
                query_terms.append(ac_lower)
    if not query_terms:
        # Use raw query tokens as fallback
        query_terms = [query.strip().lower()]
    if _deadline_expired(deadline_monotonic):
        return {}, "deadline_timeout"

    # D14: entities are read from each document's *active* parse run only, so a
    # staged rebuild cannot activate entities that no reader can cite yet.
    scope = resolved_scope or resolve_document_version_scope(conn, doc_ids)
    if _deadline_expired(deadline_monotonic):
        return {}, "deadline_timeout"
    if scope.is_empty():
        return {}, None
    version_filter, version_params = linearrag_projection_filter(
        scope, alias="trigraph_entities"
    )

    # Step 2: Exact match (on entity_text AND canonical_name)
    activated: dict[str, float] = {}
    for term in query_terms:
        if _deadline_expired(deadline_monotonic):
            return {}, "deadline_timeout"
        rows = fetch_all(
            conn,
            f"""SELECT entity_id, entity_text, entity_type
                FROM trigraph_entities
                WHERE {version_filter}
                  AND (lower(entity_text) = %s OR lower(canonical_name) = %s)""",
            (*version_params, term, term),
        )
        for row in rows:
            eid = str(row["entity_id"])
            activated[eid] = max(activated.get(eid, 0.0), 1.0)
        if _deadline_expired(deadline_monotonic):
            return {}, "deadline_timeout"

    # Step 3: Substring match (if exact match found nothing)
    if not activated:
        for term in query_terms:
            if _deadline_expired(deadline_monotonic):
                return {}, "deadline_timeout"
            like_pattern = f"%{term}%"
            rows = fetch_all(
                conn,
                f"""SELECT entity_id, entity_text, entity_type
                    FROM trigraph_entities
                    WHERE {version_filter}
                      AND (lower(entity_text) LIKE %s OR lower(canonical_name) LIKE %s)""",
                (*version_params, like_pattern, like_pattern),
            )
            for row in rows:
                eid = str(row["entity_id"])
                activated[eid] = max(activated.get(eid, 0.0), 0.8)
            if _deadline_expired(deadline_monotonic):
                return {}, "deadline_timeout"

    # Step 4: Semantic fallback (if still nothing)
    embed_status: str | None = None
    if not activated:
        embed_status = _semantic_activation(
            conn,
            query=query,
            doc_ids=doc_ids,
            activated=activated,
            scope=scope,
            deadline_monotonic=deadline_monotonic,
        )
        if embed_status == "deadline_timeout" or _deadline_expired(deadline_monotonic):
            return {}, "deadline_timeout"

    # Step 5: Iterative propagation through mention co-occurrence
    if activated:
        activated = _propagate_activation(
            conn, activated=activated, doc_ids=doc_ids,
            max_rounds=max_rounds, decay=0.6, scope=scope,
            deadline_monotonic=deadline_monotonic,
        )
        if _deadline_expired(deadline_monotonic):
            return {}, "deadline_timeout"

    # Filter by threshold
    result = {eid: score for eid, score in activated.items() if score >= activation_threshold}
    return result, embed_status


def _semantic_activation(
    conn,
    *,
    query: str,
    doc_ids: list[str],
    activated: dict[str, float],
    scope: Any | None = None,
    deadline_monotonic: float | None = None,
) -> str | None:
    """Try semantic matching via embeddings. Returns embed_status.

    Hard budget enforced: passes timeout=2s directly to embed_texts which sets
    the httpx socket-level timeout — no background threads, no resource leak.
    Hash-embedding detection: if embed_texts silently fell back to _hash_embed,
    we detect it and skip activation (avoids false semantic matches).
    """
    if _deadline_expired(deadline_monotonic):
        return "deadline_timeout"
    scope = scope if scope is not None else resolve_document_version_scope(conn, doc_ids)
    if _deadline_expired(deadline_monotonic):
        return "deadline_timeout"
    if scope.is_empty():
        return None
    version_filter, version_params = linearrag_projection_filter(
        scope, alias="trigraph_entities"
    )

    # Fetch candidate entities (limited, exclude backfill sentinels)
    candidates = fetch_all(
        conn,
        f"""SELECT entity_id, entity_text
            FROM trigraph_entities
            WHERE {version_filter}
              AND entity_type != %s
            LIMIT %s""",
        (*version_params, BACKFILL_EMPTY_SENTINEL, _SEMANTIC_CANDIDATE_LIMIT),
    )
    if _deadline_expired(deadline_monotonic):
        return "deadline_timeout"
    if not candidates:
        return None

    try:
        from app.llm.embedding import embed_texts

        candidate_texts = [str(c["entity_text"]) for c in candidates]
        all_texts = [query] + candidate_texts

        # Pass the smaller of LinearRAG's 2s cap and the request's current
        # remaining budget directly to the HTTP layer.
        # This cancels the request at the socket level — no background thread,
        # no lingering connection, no resource leak.
        embedding_timeout = _embedding_timeout_seconds(deadline_monotonic)
        if embedding_timeout is None:
            return "deadline_timeout"
        try:
            embeddings = embed_texts(all_texts, timeout=embedding_timeout)
        except Exception as exc:
            # httpx.TimeoutException (or subclass) → "timeout"
            import httpx
            if isinstance(exc, httpx.TimeoutException):
                logger.debug("Embedding HTTP timeout (%.1fs budget), skipping semantic activation",
                             embedding_timeout)
                return (
                    "deadline_timeout"
                    if deadline_monotonic is not None
                    and embedding_timeout < _EMBEDDING_TIMEOUT_SECONDS
                    else "timeout"
                )
            raise

        if _deadline_expired(deadline_monotonic):
            return "deadline_timeout"

        if len(embeddings) != len(all_texts):
            return "error"

        # Detect hash-embedding fallback: compare query embedding against
        # deterministic _hash_embed output. If identical, embedding service
        # was unavailable and results are meaningless for semantic matching.
        if _is_hash_embedding(query, embeddings[0]):
            logger.debug("Detected hash-embedding fallback, skipping semantic activation")
            return "error"

        query_emb = embeddings[0]
        for i, candidate in enumerate(candidates):
            cand_emb = embeddings[i + 1]
            sim = _cosine_similarity(query_emb, cand_emb)
            if sim >= 0.6:
                eid = str(candidate["entity_id"])
                activated[eid] = max(activated.get(eid, 0.0), sim)

        if _deadline_expired(deadline_monotonic):
            activated.clear()
            return "deadline_timeout"

        return None

    except Exception:
        logger.debug("Embedding semantic activation failed", exc_info=True)
        return "error"


def _is_hash_embedding(text: str, embedding: list[float]) -> bool:
    """Detect if an embedding is a deterministic hash fallback.

    Compares the first 8 dimensions against _hash_embed output. If they match
    exactly, the embedding service was unavailable and embed_texts fell back.
    """
    try:
        from app.llm.embedding import _hash_embed

        dim = len(embedding)
        hash_emb = _hash_embed(text, dim=dim)
        # Compare first 8 dims (sufficient for detection, avoids full comparison cost)
        check_dims = min(8, dim)
        return all(abs(embedding[i] - hash_emb[i]) < 1e-9 for i in range(check_dims))
    except Exception:
        return False


def _propagate_activation(
    conn,
    *,
    activated: dict[str, float],
    doc_ids: list[str],
    max_rounds: int,
    decay: float,
    scope: Any | None = None,
    deadline_monotonic: float | None = None,
) -> dict[str, float]:
    """Propagate activation through mention co-occurrence edges."""
    if _deadline_expired(deadline_monotonic):
        return activated
    scope = scope if scope is not None else resolve_document_version_scope(conn, doc_ids)
    if _deadline_expired(deadline_monotonic):
        return activated
    if scope.is_empty():
        return activated
    version_filter, version_params = linearrag_projection_filter(scope, alias="e1")

    for round_idx in range(max_rounds):
        if _deadline_expired(deadline_monotonic):
            break
        round_decay = decay ** (round_idx + 1)
        new_activations: dict[str, float] = {}

        current_ids = list(activated.keys())
        if not current_ids:
            break

        eid_placeholders = ",".join(["%s"] * len(current_ids))

        # Find co-occurring entities via mention edges sharing the same source_id
        rows = fetch_all(
            conn,
            f"""SELECT DISTINCT e2.entity_id, e1.entity_id AS source_entity_id
                FROM trigraph_edges e1
                JOIN trigraph_edges e2 ON e1.source_id = e2.source_id
                    AND e1.edge_type = 'mention' AND e2.edge_type = 'mention'
                    AND e1.entity_id != e2.entity_id
                    AND e2.doc_id = e1.doc_id
                    AND e2.parse_run_id IS NOT DISTINCT FROM e1.parse_run_id
                    AND e2.projection_id IS NOT DISTINCT FROM e1.projection_id
                WHERE {version_filter}
                    AND e1.entity_id IN ({eid_placeholders})""",
            (*version_params, *current_ids),
        )
        if _deadline_expired(deadline_monotonic):
            break

        for row in rows:
            neighbor_id = str(row["entity_id"])
            source_eid = str(row["source_entity_id"])
            source_score = activated.get(source_eid, 0.0)
            propagated = source_score * round_decay
            if propagated > new_activations.get(neighbor_id, 0.0):
                new_activations[neighbor_id] = propagated

        # Merge new activations
        added = False
        for eid, score in new_activations.items():
            if eid not in activated or score > activated[eid]:
                activated[eid] = score
                added = True

        if not added:
            break

    return activated


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two vectors."""
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(x * x for x in b) ** 0.5
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)
