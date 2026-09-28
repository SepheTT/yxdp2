"""Tri-Graph offline builder for LinearRAG.

Builds entity nodes and contain/mention edges for a single KB document.
Idempotent: deletes existing data before inserting.
"""
from __future__ import annotations

from app.services.document_figure_text_access import exclude_figure_text_sql

import re
import uuid
from typing import Any

from app.core.database import execute, fetch_all
from app.retrieval.linearrag.drug_normalizer import get_canonical_for_entity
from app.retrieval.linearrag.medical_ner import extract_entities


def build_trigraph_for_document(
    conn,
    *,
    doc_id: str,
    domain: str = "medical",
    parse_run_id: str | None = None,
    projection_id: str | None = None,
    projection_write_token: str | None = None,
) -> dict[str, int]:
    """Build Tri-Graph for a single KB document.

    Args:
        domain: 'medical' uses existing medical NER; 'general' uses GeneralNerStrategy.
        parse_run_id: canonical version this graph projects. When given, both the
            delete and the read are scoped to that run, so a new version cannot
            wipe the graph the currently active version is still serving (D14).
        projection_id: exact retrieval projection owning the graph. Canonical
            v3 graph builds require it; a parse-only graph is not citeable.
        projection_write_token: lease-epoch token stamped on every graph row.

    Idempotent within its scope.
    Returns: {"entities": N, "contain_edges": M, "mention_edges": K}
    """
    run_key = str(parse_run_id or "").strip()
    projection_key = str(projection_id or "").strip()
    if projection_key and not run_key:
        raise ValueError("projection_scope_requires_parse_run")
    if run_key:
        if not projection_key:
            raise ValueError("projection_scope_missing")
        # Projection-scoped rebuild: a repair of the same parse run must not
        # delete the active projection's graph while the new graph is staged.
        execute(
            conn,
            "DELETE FROM trigraph_edges WHERE doc_id = %s AND parse_run_id = %s AND projection_id = %s",
            (doc_id, run_key, projection_key),
        )
        execute(
            conn,
            "DELETE FROM trigraph_entities WHERE doc_id = %s AND parse_run_id = %s AND projection_id = %s",
            (doc_id, run_key, projection_key),
        )
        chunks = fetch_all(
            conn,
            f"""SELECT kb_chunk_id, COALESCE(evidence_text, chunk_text) AS chunk_text, chunk_order
                 FROM kb_chunks
                WHERE doc_id = %s AND parse_run_id = %s AND projection_id = %s
                  AND {exclude_figure_text_sql("source_ref_json")}
                ORDER BY chunk_order""",
            (doc_id, run_key, projection_key),
        )
    else:
        # Legacy/derived document with no canonical parse run: its graph rows are
        # the null-run rows, and only those may be replaced.
        execute(
            conn,
            "DELETE FROM trigraph_edges WHERE doc_id = %s AND parse_run_id IS NULL AND projection_id IS NULL",
            (doc_id,),
        )
        execute(
            conn,
            "DELETE FROM trigraph_entities WHERE doc_id = %s AND parse_run_id IS NULL AND projection_id IS NULL",
            (doc_id,),
        )
        chunks = fetch_all(
            conn,
            """SELECT kb_chunk_id, COALESCE(evidence_text, chunk_text) AS chunk_text, chunk_order
                 FROM kb_chunks
                WHERE doc_id = %s AND parse_run_id IS NULL AND projection_id IS NULL
                ORDER BY chunk_order""",
            (doc_id,),
        )
    if not chunks:
        return {"entities": 0, "contain_edges": 0, "mention_edges": 0}

    # 3. Extract entities from all chunks, deduplicate within document
    # Key: (lower(text), type) -> entity_id
    entity_map: dict[tuple[str, str], str] = {}
    # Key -> canonical_name (DRUG only, None for others)
    entity_canonical: dict[tuple[str, str], str | None] = {}
    # chunk_id -> list of entity keys
    chunk_entity_keys: dict[str, list[tuple[str, str]]] = {}

    # Select NER strategy based on domain
    if domain == "medical":
        _ner_extract = extract_entities
    else:
        from app.retrieval.linearrag.ner_strategy import get_ner_strategy
        _ner_strategy = get_ner_strategy(domain)
        _ner_extract = _ner_strategy.extract_entities

    for chunk in chunks:
        chunk_id = str(chunk.get("kb_chunk_id") or "")
        chunk_text = str(chunk.get("chunk_text") or "")
        if not chunk_text.strip():
            continue

        ents = _ner_extract(chunk_text)
        keys: list[tuple[str, str]] = []
        for ent in ents:
            key = (ent.text.lower(), ent.type)
            if key not in entity_map:
                entity_map[key] = str(uuid.uuid4())
                entity_canonical[key] = get_canonical_for_entity(ent.text, ent.type)
            keys.append(key)
        chunk_entity_keys[chunk_id] = keys

    if not entity_map:
        return {"entities": 0, "contain_edges": 0, "mention_edges": 0}

    # 4. Insert entities (with canonical_name for DRUG entities)
    now_iso = _utc_now()
    for (ent_text, ent_type), entity_id in entity_map.items():
        canonical = entity_canonical.get((ent_text, ent_type))
        execute(
            conn,
            """INSERT INTO trigraph_entities(entity_id, entity_text, entity_type, doc_id, canonical_name,
                 parse_run_id, projection_id, projection_write_token, created_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (entity_id, ent_text, ent_type, doc_id, canonical, run_key or None, projection_key or None,
             str(projection_write_token or "") or None, now_iso),
        )

    # 5. Build contain edges: chunk <-> entity
    contain_count = 0
    for chunk_id, keys in chunk_entity_keys.items():
        seen_edges: set[str] = set()
        for key in keys:
            entity_id = entity_map[key]
            if entity_id in seen_edges:
                continue
            seen_edges.add(entity_id)
            edge_id = str(uuid.uuid4())
            execute(
                conn,
                """INSERT INTO trigraph_edges(edge_id, source_id, entity_id, edge_type, doc_id, weight,
                     parse_run_id, projection_id, projection_write_token, created_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (edge_id, chunk_id, entity_id, "contain", doc_id, 1.0, run_key or None, projection_key or None,
                 str(projection_write_token or "") or None, now_iso),
            )
            contain_count += 1

    # 6. Build mention edges: sentence <-> entity
    mention_count = 0
    for chunk in chunks:
        chunk_id = str(chunk.get("kb_chunk_id") or "")
        chunk_text = str(chunk.get("chunk_text") or "")
        if not chunk_text.strip():
            continue

        sentences = _split_sentences(chunk_text)
        for s_idx, sentence in enumerate(sentences):
            if not sentence.strip():
                continue
            sentence_id = f"{chunk_id}::s{s_idx}"
            ents = _ner_extract(sentence)
            seen_edges: set[str] = set()
            for ent in ents:
                key = (ent.text.lower(), ent.type)
                entity_id = entity_map.get(key)
                if not entity_id or entity_id in seen_edges:
                    continue
                seen_edges.add(entity_id)
                edge_id = str(uuid.uuid4())
                execute(
                    conn,
                    """INSERT INTO trigraph_edges(edge_id, source_id, entity_id, edge_type, doc_id, weight,
                         parse_run_id, projection_id, projection_write_token, created_at)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (edge_id, sentence_id, entity_id, "mention", doc_id, 1.0, run_key or None, projection_key or None,
                     str(projection_write_token or "") or None, now_iso),
                )
                mention_count += 1

    return {"entities": len(entity_map), "contain_edges": contain_count, "mention_edges": mention_count}


def _split_sentences(text: str) -> list[str]:
    """Split text by Chinese/English sentence boundaries."""
    parts = re.split(r"[。！？；\n]+", text)
    return [p.strip() for p in parts if p.strip()]


def _utc_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
