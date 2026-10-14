from __future__ import annotations

import json
import re
import time
from typing import Any, Optional

try:
    import psycopg
    from psycopg.rows import dict_row
except Exception:  # pragma: no cover - optional runtime dependency
    psycopg = None
    dict_row = None

import logging

from app.retrieval.deadline import RetrievalDeadlineExceeded
from app.core.config import get_settings
from app.services.document_ingest_contract import (
    LEXICAL_ANALYZER_VERSION,
    analyze_search_text,
)
from app.retrieval.query_priority_terms import (
    select_lexical_anchor_facets,
    select_lexical_dimension_facets,
    select_lexical_entity_facets,
    select_lexical_query_facets,
    select_lexical_query_terms,
)

logger = logging.getLogger(__name__)


def lexical_terms(text: str, *, limit: int | None = None) -> list[str]:
    """Return the deterministic lexical contract shared by writes and queries."""
    terms = analyze_search_text(text).split()
    deduped: list[str] = []
    seen: set[str] = set()
    for term in terms:
        if not term or term in seen:
            continue
        seen.add(term)
        deduped.append(term)
        if limit is not None and len(deduped) >= max(0, int(limit)):
            break
    return deduped


def pg_available() -> bool:
    settings = get_settings()
    return bool(psycopg is not None and settings.pg_dsn.strip())


def _connect():
    settings = get_settings()
    if psycopg is None:
        raise RuntimeError("psycopg is not installed")
    return psycopg.connect(
        settings.pg_dsn,
        connect_timeout=max(1, int(settings.pg_timeout_seconds)),
        row_factory=dict_row,
    )


def _schema_name() -> str:
    raw = str(get_settings().pg_schema or "public").strip()
    if not raw:
        return "public"
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", raw):
        return "public"
    return raw


def _table_name() -> str:
    return f"{_schema_name()}.retrieval_chunks"


def get_retrieval_chunks_table() -> str:
    """Return the schema-qualified retrieval_chunks table name."""
    return _table_name()


_schema_verified = False


def ensure_pg_schema(conn: Any | None = None) -> bool:
    global _schema_verified
    if _schema_verified:
        return True
    if not pg_available():
        return False

    table_name = _table_name()
    schema_sql = f"""
    CREATE SCHEMA IF NOT EXISTS {_schema_name()};

    CREATE TABLE IF NOT EXISTS {table_name} (
      chunk_id TEXT PRIMARY KEY,
      source_scope TEXT NOT NULL,
      run_id TEXT,
      case_id TEXT,
      case_version INTEGER,
      doc_id TEXT,
      doc_title TEXT,
      doc_version TEXT,
      page_no INTEGER,
      paragraph_id TEXT,
      chunk_text TEXT NOT NULL,
      chunk_tsv tsvector NOT NULL,
      created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
      updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );

    CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_scope_run ON {table_name}(source_scope, run_id);
    CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_scope_doc ON {table_name}(source_scope, doc_id);
    CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_doc ON {table_name}(doc_id);
    CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_tsv ON {table_name} USING GIN(chunk_tsv);
    """

    # PR1-library: add unified library columns (idempotent)
    library_cols_sql = f"""
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS case_id TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS case_version INTEGER;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS visibility_scope TEXT DEFAULT 'user';
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS owner_user_id TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS file_id TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS folder_id TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS lifecycle_status TEXT DEFAULT 'active';
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS is_searchable BOOLEAN DEFAULT FALSE;
    CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_owner_scope ON {table_name}(visibility_scope, owner_user_id);
    CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_lifecycle ON {table_name}(lifecycle_status);
    CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_file ON {table_name}(file_id) WHERE file_id IS NOT NULL;
    CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_scope_case ON {table_name}(source_scope, case_id, case_version);
    -- Document IR convergence (D10): the full builder text hash (never the
    -- truncated chunk_text) plus the lease-epoch token that owns the write.
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS text_hash TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS projection_write_token TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS projection_id TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS structure_annotation_id TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS source_unit_id TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS semantic_parent_id TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS child_order_in_parent INTEGER;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS window_index INTEGER;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS window_count INTEGER;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS evidence_text TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS search_text TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS evidence_text_hash TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS search_text_hash TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS section_path_json JSONB;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS structure_source_kind TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS source_ref_json JSONB;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS retrieval_tier TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS lifecycle_identity TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS lifecycle_hash TEXT;
    ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS lexical_analyzer_version TEXT;
    CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_doc_run ON {table_name}(source_scope, doc_id, run_id);
    CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_doc_run_projection ON {table_name}(source_scope, doc_id, run_id, projection_id);
    CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_parent ON {table_name}(projection_id, semantic_parent_id, child_order_in_parent);
    CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_tier_lifecycle ON {table_name}(retrieval_tier, lifecycle_identity, lifecycle_hash);
    CREATE INDEX IF NOT EXISTS idx_retrieval_chunks_run_token ON {table_name}(run_id, projection_write_token);
    """

    from sqlalchemy import text
    from app.core.database_pg import _StartupMigrationConnection, _startup_schema_connection, get_engine

    def apply(connection):
        # These two batches contain simple DDL only, no procedural bodies.
        for batch in (schema_sql, library_cols_sql):
            batch = re.sub(r'--[^\n]*', '', batch)
            for statement in batch.split(';'):
                if statement.strip():
                    connection.execute(text(statement.strip()))

    if isinstance(conn, _StartupMigrationConnection):
        # The caller already owns the migration advisory lock. Propagate lock
        # errors to that owner so it aborts/logs the pass, without false caching.
        apply(conn)
        _schema_verified = True
        return True
    try:
        if conn is not None:
            # Explicit legacy callers retain transaction ownership.
            with conn.cursor() as cur:
                cur.execute(schema_sql)
                cur.execute(library_cols_sql)
        else:
            completed = False
            with _startup_schema_connection(get_engine()) as managed_conn:
                apply(managed_conn)
                completed = True
            if not completed:
                return False
        _schema_verified = True
        return True
    except Exception:
        logger.exception('Retrieval schema initialization failed')
        return False


def _tokenize_query(query: str) -> list[str]:
    return lexical_terms(query, limit=24)


def _build_tsquery(query: str, *, prioritize: bool = False) -> str:
    terms = (
        select_lexical_query_terms(query, limit=24)
        if prioritize
        else _tokenize_query(query)
    )
    if not terms:
        return ""
    escaped = [re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", term) for term in terms]
    escaped = [term for term in escaped if term]
    if not escaped:
        return ""
    return " | ".join(f"{term}:*" for term in escaped[:24])


def upsert_retrieval_chunks(
    chunks: list[dict[str, Any]],
    *,
    raise_on_error: bool = False,
    conn: Any | None = None,
) -> int:
    if not chunks:
        return 0
    if not pg_available():
        if raise_on_error:
            raise RuntimeError("PostgreSQL retrieval index is not available")
        return 0

    table_name = _table_name()
    sql = f"""
    INSERT INTO {table_name} (
      chunk_id, source_scope, run_id, case_id, case_version, doc_id, doc_title, doc_version,
      page_no, paragraph_id, chunk_text, chunk_tsv, created_at, updated_at,
      visibility_scope, owner_user_id, file_id, folder_id, lifecycle_status, is_searchable,
      text_hash, projection_write_token, projection_id, structure_annotation_id,
      source_unit_id, semantic_parent_id, child_order_in_parent, window_index, window_count,
      evidence_text, search_text, evidence_text_hash, search_text_hash, section_path_json,
      structure_source_kind, retrieval_tier, lifecycle_identity, lifecycle_hash,
      lexical_analyzer_version, source_ref_json
    ) VALUES (
      %(chunk_id)s, %(source_scope)s, %(run_id)s, %(case_id)s, %(case_version)s, %(doc_id)s, %(doc_title)s, %(doc_version)s,
      %(page_no)s, %(paragraph_id)s, %(chunk_text)s, to_tsvector('simple', %(lexical_document)s), now(), now(),
      %(visibility_scope)s, %(owner_user_id)s, %(file_id)s, %(folder_id)s, %(lifecycle_status)s, %(is_searchable)s,
      %(text_hash)s, %(projection_write_token)s, %(projection_id)s, %(structure_annotation_id)s,
      %(source_unit_id)s, %(semantic_parent_id)s, %(child_order_in_parent)s, %(window_index)s, %(window_count)s,
      %(evidence_text)s, %(search_text)s, %(evidence_text_hash)s, %(search_text_hash)s, %(section_path_json)s::jsonb,
      %(structure_source_kind)s, %(retrieval_tier)s, %(lifecycle_identity)s, %(lifecycle_hash)s,
      %(lexical_analyzer_version)s, %(source_ref_json)s::jsonb
    )
    ON CONFLICT(chunk_id) DO UPDATE SET
      text_hash = EXCLUDED.text_hash,
      projection_write_token = EXCLUDED.projection_write_token,
      projection_id = EXCLUDED.projection_id,
      structure_annotation_id = EXCLUDED.structure_annotation_id,
      source_unit_id = EXCLUDED.source_unit_id,
      semantic_parent_id = EXCLUDED.semantic_parent_id,
      child_order_in_parent = EXCLUDED.child_order_in_parent,
      window_index = EXCLUDED.window_index,
      window_count = EXCLUDED.window_count,
      evidence_text = EXCLUDED.evidence_text,
      search_text = EXCLUDED.search_text,
      evidence_text_hash = EXCLUDED.evidence_text_hash,
      search_text_hash = EXCLUDED.search_text_hash,
      section_path_json = EXCLUDED.section_path_json,
      structure_source_kind = EXCLUDED.structure_source_kind,
      source_ref_json = EXCLUDED.source_ref_json,
      retrieval_tier = EXCLUDED.retrieval_tier,
      lifecycle_identity = EXCLUDED.lifecycle_identity,
      lifecycle_hash = EXCLUDED.lifecycle_hash,
      lexical_analyzer_version = EXCLUDED.lexical_analyzer_version,
      source_scope = EXCLUDED.source_scope,
      run_id = EXCLUDED.run_id,
      case_id = EXCLUDED.case_id,
      case_version = EXCLUDED.case_version,
      doc_id = EXCLUDED.doc_id,
      doc_title = EXCLUDED.doc_title,
      doc_version = EXCLUDED.doc_version,
      page_no = EXCLUDED.page_no,
      paragraph_id = EXCLUDED.paragraph_id,
      chunk_text = EXCLUDED.chunk_text,
      chunk_tsv = EXCLUDED.chunk_tsv,
      visibility_scope = EXCLUDED.visibility_scope,
      owner_user_id = EXCLUDED.owner_user_id,
      file_id = EXCLUDED.file_id,
      folder_id = EXCLUDED.folder_id,
      lifecycle_status = EXCLUDED.lifecycle_status,
      is_searchable = EXCLUDED.is_searchable,
      updated_at = now()
    """

    payload: list[dict[str, Any]] = []
    for item in chunks:
        chunk_id = str(item.get("chunk_id") or "").strip()
        evidence_text = str(item.get("evidence_text") or item.get("text") or "").strip()
        search_text = str(item.get("search_text") or evidence_text).strip()
        scope = str(item.get("source_scope") or "").strip().lower()
        if not chunk_id or not evidence_text or not search_text or scope not in {"kb", "case", "document_source", "patient_record"}:
            continue
        payload.append(
            {
                "chunk_id": chunk_id,
                "source_scope": scope,
                "run_id": str(item.get("run_id") or "").strip() or None,
                "case_id": str(item.get("case_id") or "").strip() or None,
                "case_version": int(item.get("case_version")) if item.get("case_version") is not None else None,
                "doc_id": str(item.get("doc_id") or "").strip() or None,
                "doc_title": str(item.get("doc_title") or "").strip() or None,
                "doc_version": str(item.get("doc_version") or "").strip() or None,
                "page_no": int(item.get("page_no")) if item.get("page_no") is not None else None,
                "paragraph_id": str(item.get("paragraph_id") or "").strip() or None,
                "chunk_text": evidence_text[:6000],
                "visibility_scope": str(item.get("visibility_scope") or "user"),
                "owner_user_id": item.get("owner_user_id") or None,
                "file_id": item.get("file_id") or None,
                "folder_id": item.get("folder_id") or None,
                "lifecycle_status": str(item.get("lifecycle_status") or "active"),
                "is_searchable": bool(item.get("is_searchable", False)),
                # Computed by the canonical builder over the *full* chunk text;
                # chunk_text above is truncated for display/transport only, so a
                # three-way consistency gate must never re-derive it from there.
                "text_hash": str(item.get("text_hash") or item.get("evidence_text_hash") or "").strip() or None,
                "projection_write_token": str(item.get("projection_write_token") or "").strip() or None,
                "projection_id": str(item.get("projection_id") or "").strip() or None,
                "structure_annotation_id": str(item.get("structure_annotation_id") or "").strip() or None,
                "source_unit_id": str(item.get("source_unit_id") or "").strip() or None,
                "semantic_parent_id": str(item.get("semantic_parent_id") or "").strip() or None,
                "child_order_in_parent": int(item.get("child_order_in_parent")) if item.get("child_order_in_parent") is not None else None,
                "window_index": int(item.get("window_index")) if item.get("window_index") is not None else None,
                "window_count": int(item.get("window_count")) if item.get("window_count") is not None else None,
                "evidence_text": evidence_text[:6000],
                "search_text": search_text[:12000],
                "lexical_document": analyze_search_text(search_text[:12000]),
                "evidence_text_hash": str(item.get("evidence_text_hash") or item.get("text_hash") or "").strip() or None,
                "search_text_hash": str(item.get("search_text_hash") or "").strip() or None,
                "section_path_json": json.dumps(item.get("section_path_json"), ensure_ascii=False, separators=(",", ":")) if isinstance(item.get("section_path_json"), (dict, list)) else None,
                "structure_source_kind": str(item.get("structure_source_kind") or "").strip() or None,
                "source_ref_json": json.dumps(
                    item.get("source_ref") or item.get("source_ref_json"),
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ) if isinstance(item.get("source_ref") or item.get("source_ref_json"), (dict, list)) else None,
                "retrieval_tier": str(item.get("retrieval_tier") or "").strip() or None,
                "lifecycle_identity": str(item.get("lifecycle_identity") or "").strip() or None,
                "lifecycle_hash": str(item.get("lifecycle_hash") or "").strip() or None,
                "lexical_analyzer_version": str(item.get("lexical_analyzer_version") or LEXICAL_ANALYZER_VERSION),
            }
        )

    if not payload:
        return 0

    try:
        if conn is not None:
            with conn.cursor() as cur:
                cur.executemany(sql, payload)
        else:
            with _connect() as owned_conn:
                with owned_conn.cursor() as cur:
                    cur.executemany(sql, payload)
                owned_conn.commit()
        return len(payload)
    except Exception as exc:
        logger.exception("Failed to upsert retrieval_chunks: %s", exc)
        if raise_on_error:
            raise
        return 0


def _title_context_patterns(query: str) -> list[str]:
    """Literal title subjects, excluding dimensions already scored in the body.

    A normalized title-coverage bonus supplies document context when a child
    uses an abbreviation. It neither creates evidence nor broadens the scope.
    ASCII boundaries avoid treating CAP as a match for captopril.
    """
    dimensions = set(select_lexical_dimension_facets(query))
    patterns = []
    for term in select_lexical_query_terms(query, limit=24):
        if len(term) < 2 or term in dimensions:
            continue
        pattern = re.escape(term)
        if re.match(r"[a-zA-Z0-9]", term):
            pattern = r"(^|[^a-zA-Z0-9])" + pattern
        if re.search(r"[a-zA-Z0-9]$", term):
            pattern += r"($|[^a-zA-Z0-9])"
        patterns.append(pattern)
    return list(dict.fromkeys(patterns))


def search_retrieval_chunks_fts(
    query: str,
    *,
    source_scope: str,
    run_id: Optional[str] = None,
    run_ids: Optional[list[str]] = None,
    case_id: Optional[str] = None,
    case_version: Optional[int] = None,
    doc_ids: Optional[list[str]] = None,
    doc_run_pairs: Optional[list[tuple[str, str]]] = None,
    doc_projection_triples: Optional[list[tuple[str, str, str]]] = None,
    lifecycle_scopes: Optional[list[tuple[str, str, str, str]]] = None,
    legacy_doc_ids: Optional[list[str]] = None,
    limit: int = 40,
    require_searchable: bool = False,
    prioritize_query_terms: bool = False,
    query_facet_ranking: bool = False,
    query_title_context: bool = False,
    query_facet_doc_ids: Optional[list[str]] = None,
    conn: Any | None = None,
    deadline_monotonic: float | None = None,
) -> list[dict[str, Any]]:
    """Lexical retrieval.

    KB scope has three mutually exclusive version filters (D9):

    * ``doc_projection_triples`` — v3 canonical documents, matched as exact
      ``(doc_id, run_id, projection_id)`` triples.
    * ``doc_run_pairs`` — v2 canonical documents, matched as exact
      ``(doc_id, run_id)`` pairs. Passing two independent ``ANY`` sets instead
      would cross-match one document's id with another document's active run.
    * ``legacy_doc_ids`` — documents with no canonical active pointer yet; they
      are matched with ``run_id IS NULL`` so a staged canonical version stays
      invisible until its pointer flips.
    * ``doc_ids`` — legacy all-versions call shape, retained only for
      non-canonical callers; the static consumer gate keeps production KB code
      off it.
    * ``lifecycle_scopes`` — approved-derived/seed documents, matched as exact
      ``(doc_id, retrieval_tier, lifecycle_identity, lifecycle_hash)`` tuples.
    """
    if source_scope == "patient_record" and (
        not doc_projection_triples or len(doc_projection_triples) != 1 or
        len(doc_projection_triples[0]) != 3 or not all(doc_projection_triples[0]) or
        doc_ids or doc_run_pairs or legacy_doc_ids or lifecycle_scopes or run_id or run_ids or case_id):
        return []
    if limit <= 0 or not pg_available():
        return []
    if source_scope not in {"case", "kb", "document_source", "patient_record"}:
        return []
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        raise RetrievalDeadlineExceeded("lexical_sql")
    # Query-term budgeting and facet-based candidate scoring are separate
    # policies.  Fast Answer opts into the existing literal-priority selector
    # without enabling any facet bonus or changing the SQL ordering contract.
    tsquery = _build_tsquery(query, prioritize=prioritize_query_terms)
    lowered = " ".join(str(query or "").split()).lower()
    like_query = f"%{lowered}%" if lowered else "%"
    like_patterns = (
        [
            f"%{term}%"
            for term in (
                select_lexical_query_terms(query, limit=24)
                if query_facet_ranking
                else _tokenize_query(query)
            )
            if len(term) >= 2
        ][:24]
        if source_scope in {"document_source", "kb", "patient_record"}
        else []
    )
    facet_patterns = [
        f"%{facet}%"
        for facet in select_lexical_query_facets(query)
        if facet
    ] if query_facet_ranking else []
    anchor_patterns = [
        f"%{facet}%"
        for facet in select_lexical_anchor_facets(query)
        if facet
    ] if query_facet_ranking else []
    entity_patterns = [
        f"%{facet}%"
        for facet in select_lexical_entity_facets(query)
        if facet
    ] if query_facet_ranking else []
    dimension_patterns = [
        f"%{facet}%"
        for facet in select_lexical_dimension_facets(query)
        if facet
    ] if query_facet_ranking else []
    title_patterns = _title_context_patterns(query) if query_title_context else []
    facet_doc_ids = list(
        dict.fromkeys(
            str(item or "").strip()
            for item in (query_facet_doc_ids or [])
            if str(item or "").strip()
        )
    )

    where_clauses = ["source_scope = %s"]
    params: list[Any] = [source_scope]

    if source_scope == "patient_record":
        where_clauses.extend(["doc_id = %s", "run_id = %s", "projection_id = %s", "is_searchable = TRUE"])
        params.extend(doc_projection_triples[0])

    if source_scope == "case":
        case_key = str(case_id or "").strip()
        run_key = str(run_id or "").strip()
        if not case_key and not run_key:
            return []
        if case_key:
            where_clauses.append("case_id = %s")
            params.append(case_key)
            if case_version is not None:
                where_clauses.append("case_version = %s")
                params.append(int(case_version))
        else:
            where_clauses.append("run_id = %s")
            params.append(run_key)
    if source_scope == "document_source":
        exact_run_ids = [
            str(item).strip()
            for item in ([run_id] if run_id else []) + list(run_ids or [])
            if str(item).strip()
        ]
        exact_run_ids = list(dict.fromkeys(exact_run_ids))
        if not exact_run_ids:
            return []
        where_clauses.append("run_id = ANY(%s)")
        params.append(exact_run_ids)
    if source_scope == "kb":
        # Semantic Search Units are retrieval-only helper objects. This
        # compatibility reader only returns evidence-bearing KB chunks, while
        # preserving NULL/legacy retrieval tiers.
        where_clauses.append(
            "retrieval_tier IS DISTINCT FROM 'semantic_search_unit'"
        )
        exact_lifecycle_scopes = [
            (
                str(doc).strip(),
                str(tier).strip(),
                str(identity).strip(),
                str(lifecycle_hash).strip(),
            )
            for doc, tier, identity, lifecycle_hash in (lifecycle_scopes or [])
            if str(doc).strip()
            and str(tier).strip()
            and str(identity).strip()
            and str(lifecycle_hash).strip()
        ]
        exact_lifecycle_scopes = list(dict.fromkeys(exact_lifecycle_scopes))
        canonical_triples = [
            (str(doc).strip(), str(run).strip(), str(projection).strip())
            for doc, run, projection in (doc_projection_triples or [])
            if str(doc).strip() and str(run).strip() and str(projection).strip()
        ]
        canonical_triples = list(dict.fromkeys(canonical_triples))
        canonical_pairs = [
            (str(doc).strip(), str(run).strip())
            for doc, run in (doc_run_pairs or [])
            if str(doc).strip() and str(run).strip()
        ]
        canonical_pairs = list(dict.fromkeys(canonical_pairs))
        legacy_ids = list(
            dict.fromkeys(str(item).strip() for item in (legacy_doc_ids or []) if str(item).strip())
        )
        all_version_ids = list(
            dict.fromkeys(str(item).strip() for item in (doc_ids or []) if str(item).strip())
        )
        if (
            not canonical_triples
            and not canonical_pairs
            and not exact_lifecycle_scopes
            and not legacy_ids
            and not all_version_ids
        ):
            return []
        group_clauses: list[str] = []
        if canonical_triples:
            group_clauses.append(
                "(doc_id, run_id, projection_id) IN "
                "(SELECT * FROM unnest(%s::text[], %s::text[], %s::text[]))"
            )
            params.append([item[0] for item in canonical_triples])
            params.append([item[1] for item in canonical_triples])
            params.append([item[2] for item in canonical_triples])
        if canonical_pairs:
            # (doc_id, run_id) as one composite predicate — never two ANY sets.
            group_clauses.append(
                "(doc_id, run_id) IN (SELECT * FROM unnest(%s::text[], %s::text[]))"
            )
            params.append([pair[0] for pair in canonical_pairs])
            params.append([pair[1] for pair in canonical_pairs])
        if exact_lifecycle_scopes:
            group_clauses.append(
                "(run_id IS NULL AND projection_id IS NULL AND "
                "(doc_id, retrieval_tier, lifecycle_identity, lifecycle_hash) IN "
                "(SELECT * FROM unnest(%s::text[], %s::text[], %s::text[], %s::text[])))"
            )
            params.append([item[0] for item in exact_lifecycle_scopes])
            params.append([item[1] for item in exact_lifecycle_scopes])
            params.append([item[2] for item in exact_lifecycle_scopes])
            params.append([item[3] for item in exact_lifecycle_scopes])
        if legacy_ids:
            group_clauses.append("(doc_id = ANY(%s) AND run_id IS NULL)")
            params.append(legacy_ids)
        if all_version_ids:
            group_clauses.append("doc_id = ANY(%s)")
            params.append(all_version_ids)
        where_clauses.append("(" + " OR ".join(group_clauses) + ")")

    # PR5: push down lifecycle + searchable filters for KB scope
    if require_searchable:
        where_clauses.append("lifecycle_status = 'active'")
        where_clauses.append("is_searchable = TRUE")

    where_sql = " AND ".join(where_clauses)
    sql: str
    table_name = _table_name()
    if tsquery:
        if like_patterns:
            # Preserve the existing KB/document-source substring fallback for
            # ordinary callers.  Facet ranking is an opt-in scoring layer; it
            # must not remove a reader path when the flag is false.
            content_like_enabled = source_scope in {"document_source", "kb"}
            # Patient HEAD uses FTS/title matching, without a substring floor.
            # The optimized SQL must not add placeholders for that disabled floor.
            content_floor_sql = (
                "GREATEST(CASE WHEN normalized.chunk_lower LIKE ANY(%s) THEN 0.08 ELSE 0.0 END, "
                "CASE WHEN normalized.search_lower LIKE ANY(%s) THEN 0.08 ELSE 0.0 END)::real"
                if content_like_enabled else "0::real"
            )
            content_match_sql = (
                """
                OR normalized.chunk_lower LIKE ANY(%s)
                OR normalized.search_lower LIKE ANY(%s)"""
                if content_like_enabled
                else ""
            )
            facet_select_sql = (
                """,
              (SELECT COUNT(*)
                 FROM unnest(%s::text[]) AS query_facet(pattern)
                WHERE normalized.facet_lower
                      LIKE query_facet.pattern) AS facet_match_count,
              (SELECT COALESCE(
                          SUM(
                              char_length(trim(both '%%' FROM query_facet.pattern))
                              * GREATEST(17 - query_facet.priority, 1)
                          ),
                          0
                      )
                 FROM unnest(%s::text[]) WITH ORDINALITY
                      AS query_facet(pattern, priority)
                WHERE normalized.facet_lower
                      LIKE query_facet.pattern) AS facet_match_weight,
              (SELECT COUNT(*)
                 FROM unnest(%s::text[]) AS query_entity(pattern)
                WHERE normalized.facet_lower
                      LIKE query_entity.pattern) AS entity_match_count,
              (SELECT COUNT(*)
                 FROM unnest(%s::text[]) AS query_anchor(pattern)
                WHERE normalized.facet_lower
                      LIKE query_anchor.pattern) AS anchor_match_count,
              (SELECT COUNT(*)
                 FROM unnest(%s::text[]) AS query_dimension(pattern)
                WHERE normalized.facet_lower
                      LIKE query_dimension.pattern) AS dimension_match_count,
              doc_id = ANY(%s) AS scoped_named_title_match"""
                if query_facet_ranking
                else ""
            )
            facet_rank_sql = (
                "(entity_match_count > 0) DESC, (anchor_match_count > 0) DESC, "
                "dimension_match_count DESC, "
                "anchor_match_count DESC, facet_match_weight DESC, "
                "facet_match_count DESC,"
                if query_facet_ranking
                else ""
            )
            facet_bonus_sql = (
                """
                + CASE WHEN entity_match_count > 0 THEN 1.0 ELSE 0.0 END
                + CASE WHEN anchor_match_count > 0 THEN 1.0 ELSE 0.0 END
                + LEAST(dimension_match_count, 8) * 0.2
                + LEAST(facet_match_weight, 96) * 0.005"""
                if query_facet_ranking
                else ""
            )
            title_context_sql = (
                """
                + (SELECT COUNT(*)::float / GREATEST(cardinality(%s::text[]), 1)
                   FROM unnest(%s::text[]) AS title_topic(pattern)
                   WHERE COALESCE(doc_title, '') ~* title_topic.pattern)"""
                if title_patterns else ""
            )
            strong_title_sql = (
                "(strong_title_match OR scoped_named_title_match)"
                if query_facet_ranking
                else "strong_title_match"
            )
            # ts_rank_cd(prefix OR query) dominates this query on real IR text.
            # Its normalization=32 score is bounded by 1. Use a conservative
            # upper bound to avoid evaluating rows that cannot reach LIMIT.
            # The cutoff uses only positive substring floors (guaranteed output
            # rows), never a heuristic score or an intermediate candidate quota.
            # Keep all ties in the first two facet ranks of title-matching
            # documents so
            # the original title ROW_NUMBER top-two remains exactly the same.
            # Documents without any title bonus need no title window competitors.
            # Missing cutoff retains all rows. The 1e-6 upper-bound
            # cushion is exclusion-only; final scores retain original real and
            # float arithmetic, including 0.08::real and title addition order.
            # _build_tsquery produces only OR-ed prefix operands. An operand
            # absent from this tsvector has no cover/position contribution; omit
            # only those operands from ts_rank_cd (keep overlapping prefixes).
            # This avoids repeated failed-prefix cover scans, not a new formula.
            # Sort/materialize only scoring columns; load wide evidence/ref
            # payloads by primary key after LIMIT in the same SQL snapshot.
            # MATERIALIZED / OFFSET 0 prevent PostgreSQL from expanding shared
            # normalization/facet expressions back into repeated subplans.
            # Bound cover-density scoring before carrying tsvectors into the
            # window sorts. Title document frequencies are computed only inside
            # the exact authorized/version/lifecycle scope, without a stoplist.
            # Generic title/prefix terms cannot independently admit an entire
            # manual; the original body substring path and rank query remain.
            # Body facets use the same text and positive floor as final scoring;
            # title-only drug matches must not gain a body/entity bonus here.
            # Title document-frequency rarity breaks coarse ties, so ubiquitous
            # fragments cannot fill the pool ahead of discriminative matches.
            # A term absent from titles has no title-frequency evidence about
            # its body rarity; it receives a neutral corpus-size denominator.
            # Small candidate sets retain the original ranking unchanged.
            coarse_limit = max(1024, int(limit) * 24)
            coarse_facets = facet_patterns
            coarse_entities = entity_patterns
            coarse_anchors = anchor_patterns
            coarse_dimensions = dimension_patterns
            coarse_sql = f"""
            scope_titles AS MATERIALIZED (
              SELECT DISTINCT doc_id, lower(COALESCE(doc_title, '')) AS title_lower
              FROM {table_name} WHERE {where_sql}
            ), frequencies AS MATERIALIZED (
              SELECT priority::int AS term, pattern,
                     COUNT(DISTINCT doc_id)::float AS document_frequency
              FROM unnest(%s::text[]) WITH ORDINALITY AS patterns(pattern, priority)
              LEFT JOIN scope_titles ON title_lower LIKE pattern
              GROUP BY priority, pattern
            ), admission_input AS MATERIALIZED (
              SELECT ARRAY(SELECT pattern FROM frequencies
                           WHERE document_frequency < GREATEST(4,
                             (SELECT COUNT(*) FROM scope_titles) * 0.25)) AS title_patterns,
                     COALESCE((SELECT string_agg(term_query::text, ' | ')::tsquery
                       FROM rank_terms
                       WHERE (SELECT COUNT(DISTINCT doc_id) FROM scope_titles
                              WHERE title_lower LIKE '%%' ||
                                replace(replace(term_query::text, chr(39), ''), ':*', '') || '%%')
                             < GREATEST(4, (SELECT COUNT(*) FROM scope_titles) * 0.25)),
                              query_input.tsquery) AS admission_query
              FROM query_input
            ),
            -- Normalize each source string once. Re-lowercasing concatenated
            -- long IR text dominates the coarse scan on smaller CI CPUs.
            scoped AS NOT MATERIALIZED (
              SELECT chunk_id, doc_id, updated_at,
                     chunk_tsv @@ admission_input.admission_query AS fts_match,
                     normalized_scope.match_text, normalized_scope.facet_text,
                     normalized_scope.content_text,
                     lower(COALESCE(doc_title, '')) LIKE ANY(admission_input.title_patterns) AS selective_title_match
              FROM {table_name}
              CROSS JOIN admission_input
              CROSS JOIN LATERAL (
                SELECT lower(COALESCE(search_text, '')) AS search_lower
                OFFSET 0
              ) AS search_scope
              CROSS JOIN LATERAL (
                SELECT CASE WHEN search_text IS NOT DISTINCT FROM chunk_text
                            THEN search_lower ELSE lower(COALESCE(chunk_text, '')) END AS chunk_lower,
                       lower(COALESCE(doc_title, '')) AS title_lower,
                       CASE WHEN search_text IS NULL AND evidence_text IS NOT NULL
                            THEN lower(evidence_text) END AS evidence_lower
                OFFSET 0
              ) AS lower_scope
              CROSS JOIN LATERAL (
                SELECT search_lower || ' ' ||
                       CASE WHEN search_text IS DISTINCT FROM chunk_text
                            THEN chunk_lower ELSE '' END || ' ' || title_lower AS match_text,
                       CASE WHEN search_text IS NOT NULL THEN search_lower
                            ELSE COALESCE(evidence_lower, chunk_lower) END AS facet_text,
                       search_lower || ' ' || chunk_lower AS content_text
                OFFSET 0
              ) AS normalized_scope
              WHERE {where_sql}
            ), matched AS MATERIALIZED (
              SELECT scoped.chunk_id, scoped.doc_id, scoped.updated_at, scoped.fts_match,
                     ARRAY(SELECT priority::int
                           FROM unnest(%s::text[]) WITH ORDINALITY AS terms(pattern, priority)
                           WHERE scoped.match_text LIKE pattern) AS matches,
                     scoped.facet_text LIKE ANY(%s) AS entity_match,
                     scoped.facet_text LIKE ANY(%s) AS anchor_match,
                     (SELECT COUNT(*) FROM unnest(%s::text[]) AS dimension(pattern)
                      WHERE scoped.facet_text LIKE pattern) AS dimensions,
                     (SELECT COALESCE(SUM(char_length(trim(both '%%' FROM pattern))
                                          * GREATEST(17 - priority, 1)), 0)
                      FROM unnest(%s::text[]) WITH ORDINALITY AS facets(pattern, priority)
                      WHERE scoped.facet_text LIKE pattern) AS facet_weight,
                     scoped.content_text LIKE ANY(%s) AS content_match
              FROM scoped
              WHERE scoped.fts_match OR scoped.content_text LIKE ANY(%s) OR selective_title_match
            ), coarse AS MATERIALIZED (
              SELECT chunk_id FROM matched
              WHERE cardinality(matches) > 0 OR fts_match OR entity_match OR anchor_match
              ORDER BY (CASE WHEN content_match THEN 0.08 ELSE 0 END)
                {"+ entity_match::int + anchor_match::int + LEAST(dimensions,8)*0.2 + LEAST(facet_weight,96)*0.005" if query_facet_ranking else ""} DESC,
                (SELECT COALESCE(SUM(1.0 / CASE WHEN document_frequency > 0 THEN document_frequency
                                   ELSE GREATEST((SELECT COUNT(*) FROM scope_titles), 1) END), 0)
                 FROM frequencies WHERE term = ANY(matches)) DESC,
                updated_at DESC, chunk_id ASC
              LIMIT %s
            ),
            """ if content_like_enabled else ""
            sql = f"""
            WITH query_input AS MATERIALIZED (
              SELECT to_tsquery('simple', %s) AS tsquery
            ), rank_terms AS MATERIALIZED (
              SELECT term::tsquery AS term_query
              FROM query_input,
                   unnest(string_to_array(tsquery::text, ' | ')) AS terms(term)
            ), {coarse_sql} scored AS MATERIALIZED (
            SELECT chunk_id, doc_id, doc_title, updated_at,
              query_input.tsquery AS parsed_query,
              {content_floor_sql} AS content_floor,
              normalized.title_lower LIKE ANY(%s) AS title_matches,
              length(
                regexp_replace(lower(COALESCE(doc_title, '')), '[.](pdf|docx?|md|txt)$', '', 'i')
              ) >= 4
              AND position(
                regexp_replace(lower(COALESCE(doc_title, '')), '[.](pdf|docx?|md|txt)$', '', 'i')
                IN %s
              ) > 0 AS strong_title_match
              {facet_select_sql}
            FROM {table_name}
            CROSS JOIN query_input
            CROSS JOIN LATERAL (
              SELECT lower(chunk_text) AS chunk_lower,
                     lower(search_text) AS search_lower,
                     lower(COALESCE(search_text, evidence_text, chunk_text, '')) AS facet_lower,
                     lower(doc_title) AS title_lower
              OFFSET 0
            ) AS normalized
            WHERE ({where_sql})
              {"AND chunk_id IN (SELECT chunk_id FROM coarse)" if content_like_enabled else ""}
              AND (
                chunk_tsv @@ query_input.tsquery
                {content_match_sql}
                OR normalized.title_lower LIKE ANY(%s)
              )
            ), bounds AS MATERIALIZED (
              SELECT scored.*,
                     content_floor{facet_bonus_sql}{title_context_sql} AS score_floor,
                     RANK() OVER (
                       PARTITION BY doc_id
                       {"ORDER BY " + facet_rank_sql.rstrip(",") if facet_rank_sql else ""}
                     ) AS facet_rank,
                     BOOL_OR(COALESCE(title_matches, false) OR
                             COALESCE({strong_title_sql}, false))
                       OVER (PARTITION BY doc_id) AS needs_title_rank
              FROM scored
            ), cutoff AS (
              SELECT score_floor FROM bounds WHERE content_floor > 0
              ORDER BY score_floor DESC OFFSET %s LIMIT 1
            ), evaluated AS MATERIALIZED (
              SELECT bounds.*,
                     GREATEST(
                       CASE WHEN chunk_tsv @@ parsed_query
                         THEN ts_rank_cd(chunk_tsv, (
                           SELECT string_agg(term_query::text, ' | ')::tsquery
                           FROM rank_terms WHERE chunk_tsv @@ term_query
                         ), 32) ELSE 0::real END,
                       content_floor
                     ) AS content_score
              FROM bounds JOIN {table_name} AS rank_source USING (chunk_id)
              WHERE (needs_title_rank AND facet_rank <= 2)
                 OR score_floor - content_floor + 1.000001
                    + CASE WHEN {strong_title_sql} THEN 1.0
                           WHEN title_matches THEN 0.02 ELSE 0.0 END
                    >= COALESCE((SELECT score_floor FROM cutoff), '-Infinity'::double precision)
            ), ranked AS (
              SELECT evaluated.*,
                     ROW_NUMBER() OVER (
                       PARTITION BY doc_id
                       ORDER BY {facet_rank_sql} content_score DESC, updated_at DESC, chunk_id ASC
                     ) AS title_fallback_rank
              FROM evaluated
            )
            , selected AS (
            SELECT chunk_id, updated_at,
              content_score{facet_bonus_sql}
                + CASE
                    WHEN {strong_title_sql} AND title_fallback_rank <= 2 THEN 1.0
                    WHEN title_matches AND title_fallback_rank <= 2 THEN 0.02
                    ELSE 0.0
                  END{title_context_sql} AS lexical_score
            FROM ranked
            WHERE content_score > 0
               OR (title_matches AND title_fallback_rank <= 2)
            ORDER BY lexical_score DESC, updated_at DESC, chunk_id ASC
            LIMIT %s
            )
            SELECT result.chunk_id, result.source_scope, result.run_id, result.case_id, result.case_version,
                   result.doc_id, result.doc_title, result.doc_version, result.page_no, result.paragraph_id,
                   result.file_id, result.chunk_text, result.evidence_text, result.search_text, result.text_hash,
                   result.evidence_text_hash, result.search_text_hash, result.projection_id, result.structure_annotation_id, result.source_unit_id,
                   result.semantic_parent_id, result.child_order_in_parent, result.window_index, result.window_count, result.section_path_json,
                   result.structure_source_kind, result.source_ref_json, result.retrieval_tier, result.lifecycle_identity, result.lifecycle_hash,
                   result.updated_at,
                   selected.lexical_score
            FROM selected JOIN {table_name} AS result USING (chunk_id)
            ORDER BY selected.lexical_score DESC, selected.updated_at DESC, selected.chunk_id ASC
            """
            params_with_query = [
                tsquery,
                *([*params, like_patterns, *params, like_patterns, coarse_entities, coarse_anchors,
                   coarse_dimensions, coarse_facets, like_patterns, like_patterns, coarse_limit]
                  if content_like_enabled else []),
                *(
                    [like_patterns, like_patterns]
                    if content_like_enabled
                    else []
                ),
                like_patterns,
                lowered,
                *(
                    [
                        facet_patterns,
                        facet_patterns,
                        entity_patterns,
                        anchor_patterns,
                        dimension_patterns,
                        facet_doc_ids,
                    ]
                    if query_facet_ranking
                    else []
                ),
                *params,
                *(
                    [like_patterns, like_patterns]
                    if content_like_enabled
                    else []
                ),
                like_patterns,
                *([title_patterns, title_patterns] if title_patterns else []),
                max(0, int(limit) - 1),
                *([title_patterns, title_patterns] if title_patterns else []),
                int(limit),
            ]
        else:
            sql = f"""
            SELECT
              chunk_id, source_scope, run_id, case_id, case_version, doc_id, doc_title, doc_version,
              page_no, paragraph_id, file_id, chunk_text, evidence_text, search_text,
              text_hash, evidence_text_hash, search_text_hash, projection_id,
              structure_annotation_id, source_unit_id, semantic_parent_id, child_order_in_parent,
              window_index, window_count, section_path_json, structure_source_kind,
              source_ref_json, retrieval_tier, lifecycle_identity, lifecycle_hash, updated_at,
              ts_rank_cd(chunk_tsv, to_tsquery('simple', %s), 32) AS lexical_score
            FROM {table_name}
            WHERE ({where_sql}) AND chunk_tsv @@ to_tsquery('simple', %s)
            ORDER BY lexical_score DESC, updated_at DESC, chunk_id ASC
            LIMIT %s
            """
            params_with_query = [tsquery, *params, tsquery, int(limit)]
    else:
        sql = f"""
        SELECT
          chunk_id, source_scope, run_id, case_id, case_version, doc_id, doc_title, doc_version,
          page_no, paragraph_id, file_id, chunk_text, evidence_text, search_text,
          text_hash, evidence_text_hash, search_text_hash, projection_id,
          structure_annotation_id, source_unit_id, semantic_parent_id, child_order_in_parent,
          window_index, window_count, section_path_json, structure_source_kind,
          source_ref_json, retrieval_tier, lifecycle_identity, lifecycle_hash, updated_at,
          CASE
            WHEN position(lower(%s) in lower(COALESCE(search_text, chunk_text))) > 0 THEN 0.35
            ELSE 0.05
          END AS lexical_score
        FROM {table_name}
        WHERE ({where_sql})
        ORDER BY lexical_score DESC, updated_at DESC, chunk_id ASC
        LIMIT %s
        """
        params_with_query = [lowered, *params, int(limit)]

    try:
        if conn is not None:
            with conn.cursor() as cur:
                cur.execute(sql, tuple(params_with_query))
                rows = cur.fetchall() or []
        else:
            with _connect() as owned_conn:
                with owned_conn.cursor() as cur:
                    cur.execute(sql, tuple(params_with_query))
                    rows = cur.fetchall() or []
    except RetrievalDeadlineExceeded:
        raise
    except Exception as exc:
        if psycopg is not None and isinstance(exc, psycopg.errors.QueryCanceled):
            raise RetrievalDeadlineExceeded("lexical_sql") from exc
        logger.exception("Lexical SQL failed")
        raise

    output: list[dict[str, Any]] = []
    for row in rows:
        text = str(row.get("evidence_text") or row.get("chunk_text") or "").strip()
        if not text:
            continue
        if lowered and lowered not in text.lower() and tsquery == "":
            # Fallback query should still keep weak lexical match.
            pass
        output.append(
            {
                "chunk_id": row.get("chunk_id"),
                "source_scope": row.get("source_scope"),
                "run_id": row.get("run_id"),
                "case_id": row.get("case_id"),
                "case_version": row.get("case_version"),
                "doc_id": row.get("doc_id"),
                "file_id": row.get("file_id"),
                "doc_title": row.get("doc_title") or ("uploaded_case" if source_scope == "case" else "unknown"),
                "doc_version": row.get("doc_version") or ("uploaded" if source_scope == "case" else "unknown"),
                "page_no": row.get("page_no"),
                "paragraph_id": row.get("paragraph_id"),
                "text": text,
                "text_hash": row.get("text_hash"),
                "evidence_text": text,
                "search_text_hash": row.get("search_text_hash"),
                "evidence_text_hash": row.get("evidence_text_hash") or row.get("text_hash"),
                "projection_id": row.get("projection_id"),
                "structure_annotation_id": row.get("structure_annotation_id"),
                "source_unit_id": row.get("source_unit_id"),
                "semantic_parent_id": row.get("semantic_parent_id"),
                "child_order_in_parent": row.get("child_order_in_parent"),
                "window_index": row.get("window_index"),
                "window_count": row.get("window_count"),
                "section_path_json": row.get("section_path_json"),
                "structure_source_kind": row.get("structure_source_kind"),
                "source_ref": row.get("source_ref_json"),
                "retrieval_tier": row.get("retrieval_tier"),
                "lifecycle_identity": row.get("lifecycle_identity"),
                "lifecycle_hash": row.get("lifecycle_hash"),
                # D15: the union of several pair batches has to be truncated by
                # the same total key the SQL LIMIT used, or ties get cut apart.
                "_updated_at": row.get("updated_at"),
                "_lexical_score": float(row.get("lexical_score") or 0.0),
            }
        )
    return output[:limit]


def lexical_candidate_sort_key(hit: dict[str, Any]) -> tuple:
    """Global stable key matching the SQL ORDER BY (score, updated_at, chunk_id).

    `updated_at` is inverted through a sortable proxy because Python cannot sort
    a mixed datetime/None column descending in one tuple; missing timestamps sort
    last, exactly like `NULLS LAST` on a DESC column.
    """
    updated_at = hit.get("_updated_at")
    has_updated = 0 if updated_at is not None else 1
    return (
        -float(hit.get("_lexical_score") or 0.0),
        has_updated,
        _descending_timestamp_key(updated_at),
        str(hit.get("chunk_id") or ""),
    )


def _descending_timestamp_key(value: Any) -> float:
    try:
        return -float(value.timestamp())
    except Exception:
        return 0.0


def count_retrieval_chunks(*, source_scope: str | None = None) -> int:
    if not pg_available():
        return 0
    table_name = _table_name()
    sql = f"SELECT COUNT(1) AS count_value FROM {table_name}"
    params: tuple[Any, ...] = ()
    if source_scope in {"kb", "case", "document_source"}:
        sql += " WHERE source_scope = %s"
        params = (source_scope,)
    try:
        with _connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                row = cur.fetchone() or {}
    except Exception:
        return 0
    return int(row.get("count_value") or 0)


def delete_retrieval_chunks_by_doc(
    doc_id: str,
    *,
    source_scope: str = "kb",
    conn: Any | None = None,
) -> int:
    """Delete all retrieval_chunks for a given doc_id and source_scope.

    Used by reparse/reindex to clear stale remote index entries before re-writing.
    Returns number of deleted rows.
    """
    if not pg_available():
        return 0
    table_name = _table_name()
    sql = f"DELETE FROM {table_name} WHERE doc_id = %s AND source_scope = %s"
    try:
        if conn is not None:
            with conn.cursor() as cur:
                cur.execute(sql, (doc_id, source_scope))
                deleted = cur.rowcount
            return deleted
        with _connect() as owned_conn:
            with owned_conn.cursor() as cur:
                cur.execute(sql, (doc_id, source_scope))
                deleted = cur.rowcount
            owned_conn.commit()
        return deleted
    except Exception as exc:
        logger.warning("Failed to delete retrieval_chunks for doc_id=%s: %s", doc_id, exc)
        raise


def delete_retrieval_chunks_by_run(
    run_id: str,
    *,
    source_scope: str = "kb",
    projection_id: str | None = None,
    projection_write_token: str | None = None,
    exclude_token: bool = False,
    conn: Any | None = None,
) -> int:
    """Delete exactly one parse-run projection (D9 step 3 / D14 cleanup).

    With `exclude_token=True` it removes only the rows of *other* lease epochs of
    the same run, which is how the current owner clears an abandoned staging
    attempt without touching its own rows or any other version.
    """
    run_key = str(run_id or "").strip()
    if not run_key:
        raise ValueError("retrieval_run_scope_required")
    if not pg_available():
        return 0
    table_name = _table_name()
    sql = f"DELETE FROM {table_name} WHERE run_id = %s AND source_scope = %s"
    params: list[Any] = [run_key, str(source_scope or "kb")]
    projection_key = str(projection_id or "").strip()
    if projection_key:
        sql += " AND projection_id = %s"
        params.append(projection_key)
    token = str(projection_write_token or "").strip()
    if token and exclude_token:
        sql += " AND (projection_write_token IS DISTINCT FROM %s)"
        params.append(token)
    elif token:
        sql += " AND projection_write_token = %s"
        params.append(token)

    def _run(cursor_conn: Any) -> int:
        with cursor_conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            return cur.rowcount

    if conn is not None:
        return _run(conn)
    with _connect() as owned_conn:
        deleted = _run(owned_conn)
        owned_conn.commit()
    return deleted


def list_retrieval_chunk_identities_by_run(
    run_id: str,
    *,
    source_scope: str = "kb",
    projection_id: str | None = None,
    projection_write_token: str | None = None,
    conn: Any | None = None,
) -> list[dict[str, Any]]:
    """Exact-run admin read used by the three-way consistency gate (§9.2).

    Deliberately not routed through the normal search path: verification must be
    able to see staged rows that no ordinary query may return.
    """
    run_key = str(run_id or "").strip()
    if not run_key:
        return []
    if not pg_available():
        return []
    table_name = _table_name()
    sql = (
        f"SELECT chunk_id, text_hash, evidence_text_hash, search_text_hash, "
        f"source_unit_id, semantic_parent_id, child_order_in_parent, projection_id, "
        f"source_ref_json, "
        f"projection_write_token, is_searchable "
        f"FROM {table_name} WHERE run_id = %s AND source_scope = %s"
    )
    params: list[Any] = [run_key, str(source_scope or "kb")]
    projection_key = str(projection_id or "").strip()
    if projection_key:
        sql += " AND projection_id = %s"
        params.append(projection_key)
    token = str(projection_write_token or "").strip()
    if token:
        sql += " AND projection_write_token = %s"
        params.append(token)

    def _run(cursor_conn: Any) -> list[dict[str, Any]]:
        with cursor_conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            return list(cur.fetchall() or [])

    if conn is not None:
        return _run(conn)
    with _connect() as owned_conn:
        return _run(owned_conn)


def summarize_retrieval_chunk_scope_by_run(
    run_id: str,
    *,
    projection_write_token: str,
    projection_id: str,
    source_scope: str = "kb",
    conn: Any | None = None,
) -> list[dict[str, Any]]:
    """Inventory one exact fenced projection before a lifecycle transition.

    The grouped shape lets the caller validate document, tier, and lifecycle
    boundaries without loading evidence text or relying on projection metadata
    whose ``chunk_count`` may exclude legacy retrieval-only extension rows.
    """
    run_key = str(run_id or "").strip()
    projection_key = str(projection_id or "").strip()
    token = str(projection_write_token or "").strip()
    if not run_key or not projection_key or not token:
        raise ValueError("retrieval_projection_scope_required")
    if not pg_available():
        return []
    table_name = _table_name()
    sql = (
        f"SELECT doc_id, retrieval_tier, lifecycle_status, is_searchable, COUNT(*) AS row_count "
        f"FROM {table_name} "
        f"WHERE run_id = %s AND source_scope = %s "
        f"AND projection_id = %s AND projection_write_token = %s "
        f"GROUP BY doc_id, retrieval_tier, lifecycle_status, is_searchable"
    )
    params = (run_key, str(source_scope or "kb"), projection_key, token)

    def _run(cursor_conn: Any) -> list[dict[str, Any]]:
        with cursor_conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall() or [])

    if conn is not None:
        return _run(conn)
    with _connect() as owned_conn:
        return _run(owned_conn)


def set_retrieval_chunks_searchable_by_run(
    run_id: str,
    *,
    projection_write_token: str,
    projection_id: str | None = None,
    source_scope: str = "kb",
    searchable: bool = True,
    lifecycle_status: str | None = None,
    conn: Any | None = None,
) -> int:
    """Transition one fenced projection's PG rows inside the caller's transaction.

    The historical ``searchable=False`` path deliberately remains ``staged`` for
    failed/incomplete staging cleanup. Replacement and rollback callers must
    request ``superseded`` explicitly and provide the exact projection id.
    """
    run_key = str(run_id or "").strip()
    token = str(projection_write_token or "").strip()
    if not run_key or not token:
        raise ValueError("retrieval_activation_scope_required")
    projection_key = str(projection_id or "").strip()
    requested_lifecycle = str(lifecycle_status or "").strip().lower()
    if requested_lifecycle:
        if requested_lifecycle not in {"staged", "active", "superseded"}:
            raise ValueError("retrieval_lifecycle_status_invalid")
        if bool(searchable) != (requested_lifecycle == "active"):
            raise ValueError("retrieval_lifecycle_searchability_mismatch")
        if requested_lifecycle == "superseded" and not projection_key:
            raise ValueError("retrieval_projection_scope_required")
    if not pg_available():
        return 0
    table_name = _table_name()
    target_lifecycle = requested_lifecycle or ("active" if searchable else "staged")
    sql = (
        f"UPDATE {table_name} "
        f"SET is_searchable = %s, lifecycle_status = %s, updated_at = now() "
        f"WHERE run_id = %s AND source_scope = %s AND projection_write_token = %s"
    )
    params = (
        bool(searchable),
        target_lifecycle,
        run_key,
        str(source_scope or "kb"),
        token,
    )
    if projection_key:
        sql += " AND projection_id = %s"
        params = (*params, projection_key)

    def _run(cursor_conn: Any) -> int:
        with cursor_conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.rowcount

    if conn is not None:
        return _run(conn)
    with _connect() as owned_conn:
        updated = _run(owned_conn)
        owned_conn.commit()
    return updated


def replace_retrieval_chunks_by_run(
    chunks: list[dict[str, Any]],
    *,
    run_id: str,
    source_scope: str = "document_source",
) -> int:
    """Atomically replace one run-scoped retrieval projection in PostgreSQL."""
    run_key = str(run_id or "").strip()
    if not run_key or source_scope != "document_source":
        raise ValueError("document_source_run_scope_required")
    for chunk in chunks:
        if (
            str(chunk.get("run_id") or "").strip() != run_key
            or str(chunk.get("source_scope") or "").strip() != source_scope
        ):
            raise ValueError("document_source_chunk_scope_mismatch")
    if not pg_available():
        raise RuntimeError("PostgreSQL retrieval index is not available")

    with _connect() as owned_conn:
        table_name = _table_name()
        with owned_conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM {table_name} WHERE run_id = %s AND source_scope = %s",
                (run_key, source_scope),
            )
        written = upsert_retrieval_chunks(chunks, raise_on_error=True, conn=owned_conn)
        owned_conn.commit()
    return written
