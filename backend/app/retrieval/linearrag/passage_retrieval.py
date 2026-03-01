"""Stage 2: Passage Retrieval for LinearRAG.

Uses activated entities to find relevant KB chunks via contain edges,
then enriches with metadata from kb_chunks + kb_documents.
"""
from __future__ import annotations

from typing import Any

from app.core.database import fetch_all


def retrieve_passages(
    conn,
    *,
    activated_entities: dict[str, float],
    doc_ids: list[str],
    top_k: int = 40,
) -> list[dict]:
    """Retrieve passages using activated entities via contain edges.

    Returns hit dicts compatible with search_kb_hybrid() output format.
    Empty activated_entities returns [].
    """
    if not activated_entities or not doc_ids:
        return []

    entity_ids = list(activated_entities.keys())
    doc_placeholders = ",".join(["%s"] * len(doc_ids))
    eid_placeholders = ",".join(["%s"] * len(entity_ids))

    # Aggregate contain edges: entity -> chunk, sum activation scores weighted by edge weight
    rows = fetch_all(
        conn,
        f"""SELECT e.source_id AS chunk_id, e.entity_id, e.weight
            FROM trigraph_edges e
            WHERE e.edge_type = 'contain'
              AND e.doc_id IN ({doc_placeholders})
              AND e.entity_id IN ({eid_placeholders})""",
        (*doc_ids, *entity_ids),
    )

    if not rows:
        return []

    # Aggregate scores per chunk
    chunk_scores: dict[str, float] = {}
    for row in rows:
        chunk_id = str(row["chunk_id"])
        entity_id = str(row["entity_id"])
        edge_weight = float(row.get("weight") or 1.0)
        activation_score = activated_entities.get(entity_id, 0.0)
        chunk_scores[chunk_id] = chunk_scores.get(chunk_id, 0.0) + activation_score * edge_weight

    if not chunk_scores:
        return []

    # Sort by aggregated score, take top_k chunk_ids
    sorted_chunks = sorted(chunk_scores.items(), key=lambda x: x[1], reverse=True)[:top_k]
    top_chunk_ids = [cid for cid, _ in sorted_chunks]
    score_map = dict(sorted_chunks)

    # Fetch chunk text and document metadata
    chunk_placeholders = ",".join(["%s"] * len(top_chunk_ids))
    chunk_rows = fetch_all(
        conn,
        f"""SELECT c.kb_chunk_id, c.chunk_text, c.doc_id, c.page_no, c.paragraph_id,
                   d.doc_title, COALESCE(d.version_label, 'uploaded') AS doc_version
            FROM kb_chunks c
            JOIN kb_documents d ON c.doc_id = d.doc_id
            WHERE c.kb_chunk_id IN ({chunk_placeholders})""",
        tuple(top_chunk_ids),
    )

    # Build result ordered by score
    chunk_data: dict[str, dict] = {}
    for row in chunk_rows:
        cid = str(row["kb_chunk_id"])
        chunk_data[cid] = row

    hits: list[dict] = []
    for chunk_id, score in sorted_chunks:
        row = chunk_data.get(chunk_id)
        if not row:
            continue
        hits.append({
            "chunk_id": str(row["kb_chunk_id"]),
            "text": str(row.get("chunk_text") or ""),
            "doc_id": str(row.get("doc_id") or ""),
            "doc_title": str(row.get("doc_title") or ""),
            "doc_version": str(row.get("doc_version") or ""),
            "page_no": row.get("page_no"),
            "paragraph_id": row.get("paragraph_id"),
            "source_scope": "kb",
            "retrieval_score": score,
            "_lexical_score": 0.0,
            "_semantic_score": 0.0,
        })

    return hits
