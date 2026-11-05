from __future__ import annotations

import json
import re
import time
import unicodedata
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

    body_flag_sql, _online_indexes = body_flag_ddl(table_name, _schema_name())

    def apply(connection):
        # These two batches contain simple DDL only, no procedural bodies.
        for batch in (schema_sql, library_cols_sql):
            batch = re.sub(r'--[^\n]*', '', batch)
            for statement in batch.split(';'):
                if statement.strip():
                    connection.execute(text(statement.strip()))
        # Round 7 body flag: column, function and trigger land together, so a
        # write can never change the texts while the trigger is missing. On a
        # populated table the indexes are built online (CONCURRENTLY) by
        # scripts/backfill_lexical_body_flag.py; a small table (fresh install)
        # gets them here, where a plain build is instant.
        if not _body_flag_installed(connection, table_name, _schema_name()):
            with connection.atomic():
                for statement in body_flag_sql:
                    connection.execute(text(statement))
        size = connection.execute(text(_SMALL_TABLE_SQL), {"t": table_name}).scalar()
        if size is not None and size < _SMALL_TABLE_BYTES:
            for statement in _online_indexes:
                connection.execute(text(statement.replace("CONCURRENTLY ", "")))

    if isinstance(conn, _StartupMigrationConnection):
        # The caller already owns the migration advisory lock. Propagate lock
        # errors to that owner so it aborts/logs the pass, without false caching.
        apply(conn)
        forget_body_flag_state(table_name)  # next search re-reads the catalog once
        _schema_verified = True
        return True
    try:
        if conn is not None:
            # Explicit legacy callers retain transaction ownership.
            with conn.cursor() as cur:
                cur.execute(schema_sql)
                cur.execute(library_cols_sql)
                for statement in body_flag_sql:
                    cur.execute(statement)
                cur.execute(_SMALL_TABLE_SQL.replace(":t", "%(t)s"), {"t": table_name})
                row = cur.fetchone()
                size = None if row is None else list(row.values() if isinstance(row, dict) else row)[0]
                if size is not None and size < _SMALL_TABLE_BYTES:
                    for statement in _online_indexes:
                        cur.execute(statement.replace("CONCURRENTLY ", ""))
        else:
            completed = False
            with _startup_schema_connection(get_engine()) as managed_conn:
                apply(managed_conn)
                completed = True
            if not completed:
                return False
            # Committed by the startup connection: the next search re-reads
            # the catalog once and uses the new column right away.
            forget_body_flag_state(table_name)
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


def _build_admission_tsquery(query: str, tsquery: str) -> str:
    """Remove only Han unigrams covered by an emitted, raw-adjacent bigram.

    Rank still uses tsquery in full. An isolated occurrence wins when the same
    character also occurs in a run; bounded query selection must not invent
    coverage by a bigram it did not actually emit. Characters are compared
    after the analyzer's NFKC + casefold (a compatibility ideograph such as
    U+F902 is the same index term as U+8ECA), while runs and isolation follow
    the raw text's adjacency.
    """
    operands = tsquery.split(" | ") if tsquery else []
    emitted = {term[:-2] for term in operands}
    folded = []
    for char in str(query or ""):
        norm = unicodedata.normalize("NFKC", char).casefold()
        folded.append(norm if len(norm) == 1 and "\u4e00" <= norm <= "\u9fff" else None)
    isolated: set[str] = set()
    covered: set[str] = set()
    for i, char in enumerate(folded):
        if char is None:
            continue
        left = folded[i - 1] if i else None
        right = folded[i + 1] if i + 1 < len(folded) else None
        if left is None and right is None:
            isolated.add(char)
        if right is not None and char + right in emitted:
            covered.update((char, right))
    redundant = covered - isolated
    return " | ".join(term for term in operands if term[:-2] not in redundant) or tsquery


def _substring_superset_query(patterns: list[str]) -> str | None:
    """A LIKE hit implies these exact Han bigrams occur in the v1 index.

    ASCII infixes, wildcards, punctuation, mixed scripts and single characters
    have no such guarantee (None); the caller finds those by a narrow scan. It
    must also retain rows whose body is absent from indexed search_text, or
    whose analyzer version is unknown. Scoring terms are never removed here.
    """
    queries = []
    for pattern in patterns:
        if not re.fullmatch(r"%[\u4e00-\u9fff]{2,}%", pattern):
            return None
        text = pattern[1:-1]
        bigrams = dict.fromkeys(text[i:i + 2] for i in range(len(text) - 1))
        queries.append("(" + " & ".join(bigrams) + ")")
    return " | ".join(queries) if queries else None


# Raw characters whose lower() can yield an ASCII letter (Unicode simple and
# special casing, including tr/az/lt contexts): the letter, its uppercase,
# U+0130/U+00CC/U+00CD/U+0128 for "i" and KELVIN SIGN for "k".
_LOWER_SOURCES = {"i": "iI\u0130\u00cc\u00cd\u0128", "k": "kK\u212a"}


def _case_superset_regex(pattern: str) -> str | None:
    """Raw-text regex implied by ``lower(text) LIKE pattern``.

    Only for '%term%' with printable ASCII and Han characters and no LIKE
    wildcard, escape or space. lower() leaves digits, punctuation and Han
    unchanged, never produces them from other characters and never yields an
    empty string; an ASCII letter comes only from _LOWER_SOURCES (tr/az may
    drop a following U+0307). None keeps the exact lower() LIKE check alone.
    """
    if not re.fullmatch(r"%[\x21-\x7e\u4e00-\u9fff]+%", pattern):
        return None
    term = pattern[1:-1]
    if any(ch in "%_\\" for ch in term):
        return None
    parts = []
    for ch in term:
        if "a" <= ch.lower() <= "z":
            low = ch.lower()
            sources = _LOWER_SOURCES.get(low, low + low.upper())
            parts.append(f"[{sources}]" + ("\u0307?" if low == "i" else ""))
        elif ch.isascii() and not ch.isalnum():
            parts.append("\\" + ch)
        else:
            parts.append(ch)
    return "".join(parts)


# Round 7: a nullable, derived column records whether chunk_text occurs in
# search_text (the condition the GIN superset relies on). A trigger keeps it
# derived on every write, by any program version; NULL (never computed)
# falls back to evaluating position() exactly as before.
BODY_FLAG_COLUMN = "lexical_body_in_search"
BODY_FLAG_FUNCTION = "retrieval_chunks_body_in_search"
BODY_FLAG_TRIGGER = "trg_retrieval_chunks_body_in_search"
BODY_FLAG_BODY = (
    "BEGIN NEW.lexical_body_in_search := "
    "COALESCE(position(NEW.chunk_text IN NEW.search_text), 0) > 0; RETURN NEW; END"
)
# Partial-index predicates are matched textually, so the analyzer version is
# a literal here (it is a code constant, never user input).
assert re.fullmatch(r"[A-Za-z0-9_./-]+", LEXICAL_ANALYZER_VERSION)


def _unproven_sql(prefix: str = "") -> str:
    """Rows the stored flag cannot vouch for (predicate of a partial index)."""
    return (f"({prefix}lexical_body_in_search IS NOT TRUE OR "
            f"{prefix}lexical_analyzer_version IS DISTINCT FROM '{LEXICAL_ANALYZER_VERSION}')")


# Every column a title-cover index entry holds. A row is in the covering
# index only when their total length leaves room under the ~2704-byte btree
# entry limit (2000 bytes + per-column headers/padding), so no write can fail
# on that index; other rows are read through the overflow index on doc_id,
# a column that is already indexed on its own.
_TITLE_ENTRY_COLUMNS = ("doc_id", "doc_title", "source_scope", "run_id", "projection_id",
                        "retrieval_tier", "lifecycle_identity", "lifecycle_hash", "lifecycle_status")


def _title_entry_fits_sql(prefix: str = "") -> str:
    total = " + ".join(f"COALESCE(octet_length({prefix}{column}), 0)" for column in _TITLE_ENTRY_COLUMNS)
    return f"(({total}) <= 2000)"


def _title_entry_overflows_sql(prefix: str = "") -> str:
    return f"(NOT {_title_entry_fits_sql(prefix)})"


def _body_in_search_sql(alias: str = "", use_column: bool = True) -> str:
    """Stored flag when present; without the column every row is "never
    computed", which is exactly the round-5 position() test."""
    prefix = f"{alias}." if alias else ""
    computed = f"COALESCE(position({prefix}chunk_text IN {prefix}search_text), 0) > 0"
    return f"COALESCE({prefix}lexical_body_in_search, {computed})" if use_column else computed


# Round-7 schema state, cached per (database, table) for the process: (column
# exists, covering title index is valid). A complete state is re-checked
# every 10 minutes, an incomplete one every minute, so another process's DDL
# or the backfill script's indexes are picked up without a restart; this
# process's own startup DDL drops the entry at once. A result read inside a
# transaction that has written anything (it could still roll back its DDL),
# or through a connection without a database identity, is never cached.
_BODY_FLAG_RECHECK_SECONDS = (60.0, 600.0)
_body_flag_state: dict[tuple, tuple[tuple[bool, bool], float]] = {}
_BODY_FLAG_STATE_SQL = (
    "SELECT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass(%s) "
    "AND attname = 'lexical_body_in_search' AND NOT attisdropped) AS has_column, "
    "EXISTS (SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
    "WHERE i.indrelid = to_regclass(%s) AND c.relname = 'idx_retrieval_chunks_title_cover' "
    "AND i.indisvalid) AS has_title_index, "
    "pg_current_xact_id_if_assigned() IS NOT NULL AS uncommitted_writes"
)


def _cache_key(connection: Any, table_name: str) -> tuple | None:
    """(server, database[, session], table). An unqualified name resolves
    through the session's search_path (temp tables), so it is per session."""
    info = getattr(connection, "info", None)
    try:
        identity = (info.host, info.port, info.dbname)
        if "." not in table_name:
            identity += (info.backend_pid,)
    except Exception:
        return None
    if not all(isinstance(part, (str, int)) for part in identity):
        return None
    return (*identity, table_name)


def forget_body_flag_state(table_name: str) -> None:
    for key in [key for key in _body_flag_state if key[-1] == table_name]:
        _body_flag_state.pop(key, None)


def _read_body_flag_state(connection: Any, table_name: str) -> tuple[bool, bool]:
    key = _cache_key(connection, table_name)
    cached = _body_flag_state.get(key) if key else None
    if cached and time.monotonic() - cached[1] < _BODY_FLAG_RECHECK_SECONDS[all(cached[0])]:
        return cached[0]
    with connection.cursor() as cur:
        cur.execute(_BODY_FLAG_STATE_SQL, (table_name, table_name))
        rows = cur.fetchall() or []
    row = rows[0] if len(rows) == 1 else None
    if isinstance(row, dict):
        values = (row.get("has_column"), row.get("has_title_index"), row.get("uncommitted_writes"))
    elif isinstance(row, (tuple, list)) and len(row) == 3:
        values = tuple(row)
    else:
        values = (None, None, None)
    if not all(isinstance(value, bool) for value in values):
        # Only a stand-in connection answers EXISTS without three booleans;
        # assume the current schema without caching anything.
        return True, True
    state = (values[0], values[1])
    if key and not values[2]:
        _body_flag_state[key] = (state, time.monotonic())
    return state


def _body_flag_schema(conn: Any | None, table_name: str) -> tuple[bool, bool]:
    if conn is not None:
        return _read_body_flag_state(conn, table_name)
    with _connect() as owned:
        return _read_body_flag_state(owned, table_name)


def body_flag_ddl(table_name: str, schema: str) -> tuple[list[str], list[str]]:
    """(transactional DDL, online index DDL). Index statements are CONCURRENTLY
    and must run outside a transaction block."""
    return [
        f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS {BODY_FLAG_COLUMN} BOOLEAN",
        f"CREATE OR REPLACE FUNCTION {schema}.{BODY_FLAG_FUNCTION}() RETURNS trigger "
        f"LANGUAGE plpgsql AS $$ {BODY_FLAG_BODY} $$",
        f"CREATE OR REPLACE TRIGGER {BODY_FLAG_TRIGGER} "
        f"BEFORE INSERT OR UPDATE OF chunk_text, search_text, {BODY_FLAG_COLUMN} ON {table_name} "
        f"FOR EACH ROW EXECUTE FUNCTION {schema}.{BODY_FLAG_FUNCTION}()",
    ], [
        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_retrieval_chunks_body_unproven "
        f"ON {table_name} (source_scope) WHERE {_unproven_sql()}",
        # Covers every column the per-key title read filters on, so it is an
        # index-only scan; rows whose entry could near the btree limit are
        # left to the overflow index, so no write can fail on this one.
        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_retrieval_chunks_title_cover "
        f"ON {table_name} (doc_id, doc_title) INCLUDE (source_scope, run_id, projection_id, "
        f"retrieval_tier, lifecycle_identity, lifecycle_hash, lifecycle_status, is_searchable) "
        f"WHERE {_title_entry_fits_sql()}",
        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_retrieval_chunks_title_overflow "
        f"ON {table_name} (doc_id) WHERE {_title_entry_overflows_sql()}",
    ]


# Heap size, not reltuples (-1 until the first ANALYZE): ~20k chunks.
_SMALL_TABLE_BYTES = 32 * 1024 * 1024
_SMALL_TABLE_SQL = "SELECT pg_relation_size(to_regclass(:t)) AS n"


def _body_flag_installed(connection: Any, table_name: str, schema: str) -> bool:
    from sqlalchemy import text
    row = connection.execute(text("""
        SELECT p.prosrc,
               EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = to_regclass(:table)
                        AND attname = :column AND NOT attisdropped) AS has_column,
               EXISTS (SELECT 1 FROM pg_trigger WHERE tgrelid = to_regclass(:table)
                        AND tgname = :trigger AND NOT tgisinternal AND tgenabled = 'O') AS has_trigger
        FROM (SELECT 1) AS one
        LEFT JOIN pg_proc p ON p.oid = to_regprocedure(:function)
    """), {"table": table_name, "column": BODY_FLAG_COLUMN, "trigger": BODY_FLAG_TRIGGER,
           "function": f"{schema}.{BODY_FLAG_FUNCTION}()"}).mappings().first()
    return bool(row and row["has_column"] and row["has_trigger"]
                and (row["prosrc"] or "").strip() == BODY_FLAG_BODY)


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
        canonical = bool(item.get("projection_id"))
        evidence_text = str(item.get("evidence_text") or item.get("text") or "")
        search_text = str(item.get("search_text") or evidence_text)
        if not canonical:
            evidence_text, search_text = evidence_text.strip(), search_text.strip()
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
                # Canonical projection bytes and hashes are one authority.
                # Display previews may truncate; evidence must remain exact.
                "evidence_text": evidence_text if canonical else evidence_text[:6000],
                "search_text": search_text if canonical else search_text[:12000],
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
    admission_tsquery = _build_admission_tsquery(query, tsquery)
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
    scope_definitions: list[str] = []
    scope_params: list[Any] = []
    title_scope_inputs: list[tuple[tuple[str, ...], list[tuple], str]] = []
    scope_key_shapes: list[tuple[str, tuple[str, ...], str]] = []
    scope_doc_ids: set[str] = set()

    def scope_member_key(kind, columns, alias=""):
        # Length-prefixed fields are unambiguous even if IDs contain delimiters.
        # || (unlike concat/concat_ws) propagates NULL, preserving SQL = semantics.
        fields = [f"{alias}.{name}" if alias else name for name in columns]
        return " || ".join([f"'{kind}:'", *(
            f"length({field})::text || ':' || {field}" for field in fields
        )])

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
        # One small, unique key relation for every KB membership check. Keep
        # the original predicates for readers without coarse admission.
        def add_scope_keys(kind, columns, values, guard="TRUE"):
            scope_doc_ids.update(row[0] for row in values)
            title_scope_inputs.append((columns, values, guard))
            arrays = ", ".join("%s::text[]" for _ in columns)
            scope_definitions.append(
                f"SELECT doc_id, {scope_member_key(kind, columns)} AS member_key "
                f"FROM unnest({arrays}) AS keys({', '.join(columns)})"
            )
            scope_params.extend([list(items) for items in zip(*values)])
            scope_key_shapes.append((kind, columns, guard))

        if canonical_triples:
            add_scope_keys("projection", ("doc_id", "run_id", "projection_id"), canonical_triples)
            group_clauses.append(
                "(doc_id, run_id, projection_id) IN "
                "(SELECT * FROM unnest(%s::text[], %s::text[], %s::text[]))"
            )
            params.append([item[0] for item in canonical_triples])
            params.append([item[1] for item in canonical_triples])
            params.append([item[2] for item in canonical_triples])
        if canonical_pairs:
            add_scope_keys("run", ("doc_id", "run_id"), canonical_pairs)
            # (doc_id, run_id) as one composite predicate — never two ANY sets.
            group_clauses.append(
                "(doc_id, run_id) IN (SELECT * FROM unnest(%s::text[], %s::text[]))"
            )
            params.append([pair[0] for pair in canonical_pairs])
            params.append([pair[1] for pair in canonical_pairs])
        if exact_lifecycle_scopes:
            add_scope_keys("lifecycle", ("doc_id", "retrieval_tier", "lifecycle_identity", "lifecycle_hash"),
                           exact_lifecycle_scopes,
                           "run_id IS NULL AND projection_id IS NULL")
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
            add_scope_keys("legacy", ("doc_id",), [(doc,) for doc in legacy_ids], "run_id IS NULL")
            group_clauses.append("(doc_id = ANY(%s) AND run_id IS NULL)")
            params.append(legacy_ids)
        if all_version_ids:
            add_scope_keys("all", ("doc_id",), [(doc,) for doc in all_version_ids], "TRUE")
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
            # Without the round-7 column (DDL not applied yet) every row reads
            # as "flag never computed": same results, round-5 cost.
            try:
                flag_column, title_index = (_body_flag_schema(conn, table_name)
                                            if content_like_enabled else (False, False))
            except Exception as exc:  # same failure contract as the lexical SQL
                if psycopg is not None and isinstance(exc, psycopg.errors.QueryCanceled):
                    raise RetrievalDeadlineExceeded("lexical_sql") from exc
                logger.exception("Lexical SQL failed")
                raise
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
            # Small scopes retain the original reader unchanged.
            coarse_limit = max(1024, int(limit) * 24)
            coarse_facets = facet_patterns
            coarse_entities = entity_patterns
            coarse_anchors = anchor_patterns
            coarse_dimensions = dimension_patterns
            # Candidate-driven admission for every KB/document-source reader.
            # Han-only LIKE terms are proven by GIN bigrams; other terms (Latin,
            # digits, wildcards) and bodies not contained in their indexed
            # search_text are found by one narrow sequential pass. Text is only
            # normalized and matched for these candidates, never for the scope.
            han_terms = {i: pattern[1:-1] for i, pattern in enumerate(like_patterns, 1)
                         if _substring_superset_query([pattern])}
            # Terms with a raw superset regex: without ASCII letters the regex
            # is the literal and raw strpos is exact (lower() never makes or
            # changes digits, punctuation or Han); letters are verified with
            # lower() only where the raw regex can match. Others keep LIKE.
            regex_terms = {i: (pattern[1:-1], _case_superset_regex(pattern))
                           for i, pattern in enumerate(like_patterns, 1)
                           if i not in han_terms and _case_superset_regex(pattern)}
            raw_terms = {**han_terms, **{i: term for i, (term, _) in regex_terms.items()
                                        if not re.search(r"[A-Za-z]", term)}}
            letter_terms = {i: value for i, value in regex_terms.items() if i not in raw_terms}
            complex_patterns = [pattern for i, pattern in enumerate(like_patterns, 1)
                                if i not in han_terms and i not in regex_terms]
            substring_query = _substring_superset_query([f"%{t}%" for t in han_terms.values()])
            keyed_scope = content_like_enabled and bool(scope_definitions)
            small_scope = keyed_scope and len(scope_doc_ids) <= 32
            scope_cte = (
                "scope_keys AS MATERIALIZED (" + " UNION ".join(scope_definitions) + "),"
                if keyed_scope else ""
            )

            def scope_membership(alias):
                # Uncorrelated equality subqueries are hashed once per kind,
                # rather than scanning all scope rows for each candidate.
                # COALESCE keeps a lone IN from being pulled up into a semi
                # join, whose method is cost-chosen and was measured as a
                # per-candidate nested loop; NULL and FALSE both reject.
                members = []
                for kind, columns, guard in scope_key_shapes:
                    key = scope_member_key(kind, columns, alias)
                    guard = re.sub(r"\b(run_id|projection_id)\b", rf"{alias}.\1", guard)
                    members.append(
                        f"({guard} AND COALESCE(({key}) IN (SELECT member_key FROM scope_keys), FALSE))")
                return "(" + " OR ".join(members) + ")"

            def base_sql(alias, steer=False):
                # steer: "source_scope || ''" (source_scope is NOT NULL, so the
                # same rows) leaves no (source_scope, doc_id, ...) index usable,
                # so the per-key title read takes the covering index-only scan.
                column = f"{alias}.source_scope || ''" if steer else f"{alias}.source_scope"
                base = (f"{column} = %s AND "
                        f"{alias}.retrieval_tier IS DISTINCT FROM 'semantic_search_unit'")
                if require_searchable:
                    base += f" AND {alias}.lifecycle_status = 'active' AND {alias}.is_searchable = TRUE"
                return base

            def qualified_where(alias):
                return re.sub(r"(?<![.\w'])(source_scope|doc_id|run_id|projection_id|retrieval_tier|"
                              r"lifecycle_identity|lifecycle_hash|lifecycle_status|is_searchable)\b",
                              rf"{alias}.\1", where_sql)

            def member_sql(alias):
                """Exact scope membership via hashable, NULL-strict keys."""
                if not keyed_scope:
                    return qualified_where(alias), list(params)
                return f"{base_sql(alias)} AND {scope_membership(alias)}", [source_scope]

            # Rows the GIN superset cannot vouch for: a body that is absent
            # from its current-analyzer search_text, an unknown analyzer, or a
            # non-Han term (raw regex superset, or the exact lower() LIKE).
            scan_conditions, scan_params = [], []
            if han_terms:
                scan_conditions.append(f"""CASE
                  WHEN c.lexical_analyzer_version = %s
                    THEN NOT {_body_in_search_sql("c", flag_column)}
                         AND c.chunk_text LIKE ANY(%s)
                  ELSE (lower(COALESCE(c.search_text, '')) || ' ' ||
                        lower(COALESCE(c.chunk_text, ''))) LIKE ANY(%s)
                END""")
                han_patterns = [f"%{t}%" for t in han_terms.values()]
                scan_params += [LEXICAL_ANALYZER_VERSION, han_patterns, han_patterns]
            if regex_terms:
                scan_conditions.append("(COALESCE(c.search_text, '') ~ %s OR COALESCE(c.chunk_text, '') ~ %s)")
                any_regex = "|".join(f"(?:{regex})" for _, regex in regex_terms.values())
                scan_params += [any_regex, any_regex]
            if complex_patterns:
                scan_conditions.append("""(lower(COALESCE(c.search_text, '')) || ' ' ||
                        lower(COALESCE(c.chunk_text, ''))) LIKE ANY(%s)""")
                scan_params.append(complex_patterns)
            # Distinct titles per authorized document: a narrow btree read.
            if keyed_scope:
                # Distinct titles per authorized document, split by entry size:
                # titles that fit a btree entry (and NULL) come from a covering
                # index-only scan, over-long ones from a tiny partial index.
                # The two parts partition the rows, so the set is unchanged.
                member = f"{scope_membership('title_row')} AND {base_sql('title_row', steer=title_index)}"
                scope_titles_sql = f"""
              SELECT DISTINCT scope.doc_id, lower(COALESCE(titles.doc_title, '')) AS title_lower
              FROM (SELECT DISTINCT doc_id FROM scope_keys) AS scope
              CROSS JOIN LATERAL (
                SELECT DISTINCT title_row.doc_title FROM {table_name} AS title_row
                WHERE title_row.doc_id = scope.doc_id AND {_title_entry_fits_sql('title_row.')} AND {member}
                UNION
                SELECT DISTINCT title_row.doc_title FROM {table_name} AS title_row
                WHERE title_row.doc_id = scope.doc_id AND {_title_entry_overflows_sql('title_row.')} AND {member}
              ) AS titles
            """
                scope_titles_params = [source_scope] * 2
            else:
                scope_titles_sql = f"""
              SELECT DISTINCT doc_id, lower(COALESCE(doc_title, '')) AS title_lower
              FROM (SELECT DISTINCT doc_id, doc_title FROM {table_name}
                    WHERE {where_sql}) AS distinct_titles
            """
                scope_titles_params = list(params)
            if keyed_scope and not small_scope and title_index:
                # Read the same title set through per-version covering-index
                # probes. Avoid rebuilding the encoded membership key for every
                # index entry; || '' retains NULL-strict equality without
                # attracting a bitmap heap scan on the run/projection indexes.
                title_readers, scope_titles_params = [], []
                for columns, values, guard in title_scope_inputs:
                    inputs = ", ".join("%s::text[]" for _ in columns)
                    equalities = " AND ".join(
                        f"title_row.{column} || '' = scope.{column}"
                        for column in columns if column != "doc_id")
                    native_guard = re.sub(r"\b(run_id|projection_id)\b", r"title_row.\1", guard)
                    member = " AND ".join(filter(None, [equalities, native_guard, base_sql("title_row", steer=True)]))
                    title_readers.append(f"""
                      SELECT DISTINCT scope.doc_id, lower(COALESCE(titles.doc_title, '')) AS title_lower
                      FROM (SELECT DISTINCT * FROM unnest({inputs}) AS keys({', '.join(columns)})) AS scope
                      CROSS JOIN LATERAL (
                        SELECT DISTINCT title_row.doc_title FROM {table_name} AS title_row
                        WHERE title_row.doc_id = scope.doc_id AND {_title_entry_fits_sql('title_row.')} AND {member}
                        UNION
                        SELECT DISTINCT title_row.doc_title FROM {table_name} AS title_row
                        WHERE title_row.doc_id = scope.doc_id AND {_title_entry_overflows_sql('title_row.')} AND {member}
                      ) AS titles""")
                    scope_titles_params.extend([list(items) for items in zip(*values)])
                    scope_titles_params.extend([source_scope] * 2)
                scope_titles_sql = " UNION ".join(title_readers)
            # All five member keys are NULL-strict and include doc_id. This
            # necessary (not sufficient) prefilter admits exactly the same final
            # rows, including rejecting SQL NULL doc_ids. Cap this optimization
            # at 32 distinct documents: library-wide readers keep their existing
            # SQL and do not pay for an additional semijoin. Within the cap PG
            # remains free to choose btree or bitmap reads by actual row costs.
            # Exact version/lifecycle membership remains on candidate_rows.
            scan_doc_filter = (" AND c.doc_id IN (SELECT doc_id FROM scope_keys)"
                               if small_scope else "")
            scan_scope_sql, scan_scope_params = (
                (base_sql("c") + scan_doc_filter, [source_scope])
                if keyed_scope else (qualified_where("c"), list(params))
            )
            title_member_sql, title_member_params = member_sql("c")
            candidate_member_sql, candidate_member_params = member_sql("candidate")
            null_title_sql = "" if keyed_scope else f"""
                UNION ALL
                SELECT c.*, FALSE FROM {table_name} AS c
                WHERE {title_member_sql} AND c.doc_id IS NULL
                  AND c.chunk_id NOT IN (SELECT chunk_id FROM gin_ids)
                  AND EXISTS (SELECT 1 FROM title_docs WHERE doc_id IS NULL)"""
            # Without facets, rows hit only by the admission tsquery (no term
            # in body or title) can only fill the coarse pool's tail. They are
            # not read with the candidates, only by id when that tail is needed.
            lazy_admission = not query_facet_ranking
            # A Han-only scan needs just the rows the stored flag cannot vouch
            # for; after backfill that predicate is a tiny partial index.
            unproven_gate = (f"{_unproven_sql('c.')} AND "
                             if flag_column and han_terms and not regex_terms and not complex_patterns else "")
            scan_sql = f"""
                UNION ALL
                SELECT c.*, FALSE FROM {table_name} AS c
                WHERE {scan_scope_sql} AND {unproven_gate}({" OR ".join(scan_conditions)})
                  AND c.chunk_id NOT IN (SELECT chunk_id FROM gin_ids){
                  " AND c.chunk_id NOT IN (SELECT chunk_id FROM admission_title_ids)" if lazy_admission else ""}
                  AND NOT EXISTS (
                    SELECT 1 FROM title_docs WHERE title_docs.doc_id IS NOT DISTINCT FROM c.doc_id
                   )"""
            # All five exact keys contain doc_id. Materialize only the narrow
            # index input before evaluating any tsquery: a global GIN scan can
            # otherwise emit tens of thousands of out-of-scope ids even when
            # the later membership check is hashed. No scoring or admission
            # rule changes; exact version/lifecycle checks still run below.
            # Larger keyed scopes use bounded per-term probes below.
            index_table = "scope_index_rows" if small_scope else table_name
            scoped_index_sql = f"""scope_index_rows AS MATERIALIZED (
              SELECT chunk_id, chunk_tsv, doc_title FROM {table_name}
              WHERE doc_id IN (SELECT doc_id FROM scope_keys)
            ),""" if small_scope else ""
            gin_reader_sql = f"""SELECT c.*, TRUE AS gin_hit FROM gin_ids AS ids
                CROSS JOIN LATERAL (
                  SELECT * FROM {table_name} WHERE chunk_id = ids.chunk_id OFFSET 0
                ) AS c""" if small_scope else f"""SELECT c.*, TRUE AS gin_hit FROM index_input
                CROSS JOIN LATERAL (
                  SELECT * FROM {table_name}
                  WHERE chunk_tsv @@ index_input.candidate_query
                  OFFSET 0
                ) AS c"""
            if lazy_admission:
                # GIN reads only the Han substring superset (rows with a term
                # hit). A title-only term hit still needs the admission tsquery:
                # those ids come from admission_title_ids (title is a term hit
                # exactly when lower(title) LIKE a term pattern).
                index_sql = ("SELECT to_tsquery('simple', %s) AS candidate_query" if substring_query
                             else "SELECT NULL::tsquery AS candidate_query WHERE FALSE")
                admission_ids_sql = (f"SELECT chunk_id FROM {index_table} CROSS JOIN admission_input "
                                     "WHERE chunk_tsv @@ admission_input.admission_query")
                title_ids_sql = f""", admission_title_ids AS MATERIALIZED (
              SELECT a.chunk_id FROM {index_table} AS a CROSS JOIN admission_input
              WHERE EXISTS (SELECT 1 FROM scope_titles WHERE title_lower LIKE ANY(%s))
                AND a.chunk_tsv @@ admission_input.admission_query
                AND lower(COALESCE(a.doc_title, '')) LIKE ANY(%s)
            )"""
                title_reader_sql = f"""
                UNION ALL
                SELECT c.*, FALSE FROM admission_title_ids AS a
                CROSS JOIN LATERAL (
                  SELECT * FROM {table_name} WHERE chunk_id = a.chunk_id OFFSET 0
                ) AS c
                WHERE a.chunk_id NOT IN (SELECT chunk_id FROM gin_ids)
                  AND NOT EXISTS (
                    SELECT 1 FROM title_docs WHERE title_docs.doc_id IS NOT DISTINCT FROM c.doc_id
                  )"""
            else:
                index_sql = ("SELECT admission_query"
                             + (" || to_tsquery('simple', %s)" if substring_query else "")
                             + " AS candidate_query FROM admission_input")
                admission_ids_sql = (f"SELECT chunk_id FROM {index_table} CROSS JOIN admission_input "
                                     "WHERE chunk_tsv @@ admission_input.admission_query"
                                     if substring_query else "SELECT chunk_id FROM gin_ids")
                title_ids_sql = title_reader_sql = ""
            admission_sql = f"""
            {scoped_index_sql}
            index_input AS MATERIALIZED (
              {index_sql}
            ), gin_ids AS MATERIALIZED (
              SELECT chunk_id FROM {index_table} CROSS JOIN index_input
              WHERE chunk_tsv @@ index_input.candidate_query
            ), admission_ids AS MATERIALIZED (
              -- GIN answers the admission match by id, so candidates never
              -- detoast their tsvector just to evaluate it.
              {admission_ids_sql}
            ){title_ids_sql}, title_docs AS MATERIALIZED (
              SELECT DISTINCT doc_id FROM scope_titles CROSS JOIN admission_input
              WHERE title_lower LIKE ANY(admission_input.title_patterns)
            ), candidate_rows AS NOT MATERIALIZED (
              -- Disjoint readers: GIN superset (bitmap heap), chunks of
              -- title-selected documents (doc_id btree), the narrow scan.
              SELECT candidate.* FROM (
                {gin_reader_sql}
                UNION ALL
                SELECT c.*, FALSE FROM title_docs AS titles
                CROSS JOIN LATERAL (
                  SELECT * FROM {table_name}
                  WHERE doc_id = titles.doc_id
                  OFFSET 0
                ) AS c
                WHERE titles.doc_id IS NOT NULL
                  AND c.chunk_id NOT IN (SELECT chunk_id FROM gin_ids){null_title_sql}{title_reader_sql}{scan_sql}
              ) AS candidate
              WHERE {candidate_member_sql}
              OFFSET 0
            ),"""
            admission_params = [
                *([substring_query] if substring_query else []),
                *([like_patterns, like_patterns] if lazy_admission else []),
                *([] if keyed_scope else title_member_params),
                *scan_scope_params,
                *scan_params,
                *candidate_member_params,
            ]
            if keyed_scope and not small_scope:
                # Bound physical GIN heap reads before evaluating permission /
                # version membership. Ineligible rows are still rejected by the
                # exact original predicates; they never trigger an unbounded
                # refill. Complete rare probes cannot be displaced by common samples.
                sample_member_sql, sample_member_params = member_sql("sampled")
                # The 917-document benchmark needs 4N probes to keep useful
                # medium-frequency terms (N+1 lost upper-airway hits). Smaller
                # libraries need a wider complete-term lane to preserve their
                # original top-36. Share a 4096-slot budget across documents beyond the small-scope cap,
                # with an absolute 96N cap; no refill can enumerate OR hits.
                scope_probe_width = max(4, min(96, 4096 // (len(scope_doc_ids) - 32)))
                probe_limit = int(limit) * scope_probe_width + 1
                # Two title-selected documents rescue quoted/named sources
                # whose best chunks use only common query terms. Read at most
                # 16N rows of each exact identity through existing scope indexes,
                # then keep N/4 by cheap ts_rank. Final scoring is unchanged.
                title_sample_readers, title_sample_params = [], []
                for columns, values, guard in title_scope_inputs:
                    inputs = ", ".join("%s::text[]" for _ in columns)
                    key_equalities = " AND ".join(f"c.{column} = keys.{column}" for column in columns)
                    native_guard = re.sub(r"\b(run_id|projection_id)\b", r"c.\1", guard)
                    title_sample_readers.append(f"""
                      SELECT picked.chunk_id FROM (
                        SELECT DISTINCT * FROM unnest({inputs}) AS keys({', '.join(columns)})
                        WHERE doc_id IN (SELECT doc_id FROM title_choices)
                        ORDER BY doc_id LIMIT 2
                      ) AS keys CROSS JOIN LATERAL (
                        SELECT sampled.chunk_id FROM (
                          SELECT c.chunk_id, c.chunk_tsv, c.source_scope, c.doc_id, c.run_id, c.projection_id,
                                 c.retrieval_tier, c.lifecycle_identity, c.lifecycle_hash, c.lifecycle_status, c.is_searchable
                          FROM {table_name} AS c
                          WHERE c.source_scope = %s AND {key_equalities} AND {native_guard} LIMIT %s
                        ) AS sampled CROSS JOIN query_input
                        WHERE {sample_member_sql}
                        ORDER BY ts_rank(sampled.chunk_tsv, query_input.tsquery, 32) DESC, sampled.chunk_id
                        LIMIT %s
                      ) AS picked""")
                    title_sample_params.extend([list(items) for items in zip(*values)])
                    title_sample_params.extend([source_scope, int(limit) * 16, *sample_member_params,
                                                max(1, int(limit) // 4)])
                title_samples_sql = " UNION ".join(title_sample_readers)
                admission_sql = f"""
            index_input AS MATERIALIZED ({index_sql}),
            term_probes AS MATERIALIZED (
              SELECT term_query, probe.raw_count, probe.ids
              FROM rank_terms CROSS JOIN LATERAL (
                SELECT COUNT(*) AS raw_count,
                       COALESCE(array_agg(sampled.chunk_id) FILTER (WHERE {sample_member_sql}), ARRAY[]::text[]) AS ids
                FROM (
                  SELECT chunk_id, source_scope, doc_id, run_id, projection_id,
                         retrieval_tier, lifecycle_identity, lifecycle_hash, lifecycle_status, is_searchable
                  FROM {table_name} WHERE chunk_tsv @@ rank_terms.term_query LIMIT %s
                ) AS sampled
              ) AS probe
            ), selected_terms AS MATERIALIZED (
              SELECT term_query, raw_count, ids FROM term_probes WHERE cardinality(ids) > 0
                AND (raw_count < %s OR NOT EXISTS (
                  SELECT 1 FROM term_probes WHERE cardinality(ids) > 0 AND raw_count < %s
                ))
              ORDER BY raw_count, array_position(
                (SELECT string_to_array(tsquery::text, ' | ') FROM query_input), term_query::text)
              LIMIT %s
            ), title_choices AS MATERIALIZED (
              SELECT doc_id FROM scope_titles CROSS JOIN frequencies
              WHERE title_lower LIKE pattern
              GROUP BY doc_id
              ORDER BY SUM(1.0 / GREATEST(document_frequency, 1)) DESC, doc_id
              LIMIT 2
            ), title_samples AS MATERIALIZED (
              {title_samples_sql}
            ), preselected AS MATERIALIZED (
              SELECT unnest(ids) AS chunk_id FROM selected_terms
              UNION SELECT chunk_id FROM title_samples
            ), candidate_rows AS NOT MATERIALIZED (
              SELECT selected_row.*,
                     COALESCE(selected_row.chunk_tsv @@ index_input.candidate_query, FALSE) AS gin_hit
              FROM preselected CROSS JOIN index_input
              CROSS JOIN LATERAL (
                SELECT * FROM {table_name} WHERE chunk_id = preselected.chunk_id OFFSET 0
              ) AS selected_row
              OFFSET 0
            ), gin_ids AS MATERIALIZED (
              SELECT chunk_id FROM candidate_rows WHERE gin_hit
            ), admission_ids AS MATERIALIZED (
              SELECT chunk_id FROM candidate_rows CROSS JOIN admission_input
              WHERE chunk_tsv @@ admission_input.admission_query
            ){f''', admission_title_ids AS MATERIALIZED (
              SELECT chunk_id FROM candidate_rows CROSS JOIN admission_input
              WHERE chunk_tsv @@ admission_input.admission_query
                AND lower(COALESCE(doc_title, '')) LIKE ANY(%s)
            )''' if lazy_admission else ''}, title_docs AS MATERIALIZED (
              SELECT DISTINCT doc_id FROM scope_titles CROSS JOIN admission_input
              WHERE title_lower LIKE ANY(admission_input.title_patterns)
            ),"""
                admission_params = [*([substring_query] if substring_query else []),
                                    *sample_member_params, probe_limit,
                                    probe_limit, probe_limit, scope_probe_width,
                                    *title_sample_params,
                                    *([like_patterns] if lazy_admission else [])]
            # Per-term flags, computed once per candidate. A Han term has no
            # wildcard, space or case, so LIKE '%t%' over the original
            # concatenations is exactly strpos on search text, the body when it
            # is not already contained in it, and the title. Other terms keep
            # the original lower()ed concatenations and LIKE.
            normalize_sql = f"""CROSS JOIN LATERAL (
                -- Inline-compressed text is decompressed by every function
                -- call; || '' detoasts each value once for all term checks.
                SELECT COALESCE(search_text, '') || '' AS search_raw,
                       chunk_text || '' AS chunk_raw,
                       COALESCE(doc_title, '') || '' AS title_raw,
                       chunk_text IS NULL OR {_body_in_search_sql("", flag_column)} AS body_contained,
                       gin_hit OR lexical_analyzer_version IS DISTINCT FROM %s
                         OR NOT {_body_in_search_sql("", flag_column)} AS han_unproven,
                       {"lower(COALESCE(search_text, evidence_text, chunk_text, ''))" if query_facet_ranking else "''::text"} AS facet_text
                OFFSET 0
              ) AS detoasted"""
            if complex_patterns:
                normalize_sql += """
              CROSS JOIN LATERAL (
                SELECT lower(COALESCE(search_text, '')) AS search_lower
                OFFSET 0
              ) AS search_scope
              CROSS JOIN LATERAL (
                SELECT CASE WHEN search_text IS NOT DISTINCT FROM chunk_text
                            THEN search_lower ELSE lower(COALESCE(chunk_text, '')) END AS chunk_lower,
                       lower(COALESCE(doc_title, '')) AS title_lower
                OFFSET 0
              ) AS lower_scope
              CROSS JOIN LATERAL (
                SELECT search_lower || ' ' ||
                       CASE WHEN search_text IS DISTINCT FROM chunk_text
                            THEN chunk_lower ELSE '' END || ' ' || title_lower AS match_text,
                       search_lower || ' ' || chunk_lower AS content_text
                OFFSET 0
              ) AS normalized_scope"""
            terms_index = range(1, len(like_patterns) + 1)
            # c<i>: term in search text or body; t<i>: term in the title. The
            # original match text (search, distinct body, title) contains a
            # space-free, wildcard-free term exactly when c<i> OR t<i>.
            flag_sql, flag_params, match_exprs = [], [], {}
            fold_sql, fold_params = "", []
            if letter_terms:
                passes = ", ".join(
                    f"(scoped.search_raw ~ %s OR (NOT scoped.body_contained AND scoped.chunk_raw ~ %s)) AS p{i}"
                    for i in letter_terms)
                any_pass = " OR ".join(f"fold_pass.p{i}" for i in letter_terms)
                fold_sql = f"""
              CROSS JOIN LATERAL (SELECT {passes} OFFSET 0) AS fold_pass
              CROSS JOIN LATERAL (
                SELECT CASE WHEN {any_pass} THEN lower(scoped.search_raw) END AS search_folded,
                       CASE WHEN {any_pass} THEN lower(COALESCE(scoped.chunk_raw, '')) END AS chunk_folded
                OFFSET 0
              ) AS folded"""
                fold_params = [value for _, regex in letter_terms.values() for value in (regex, regex)]
            for i in terms_index:
                if i in raw_terms:
                    # A row outside the GIN superset whose current-analyzer
                    # search text contains its body cannot hold a Han term.
                    term = raw_terms[i]
                    guard = "scoped.han_unproven AND " if i in han_terms else ""
                    flag_sql.append(f"{guard}(strpos(scoped.search_raw, %s) > 0 OR (NOT scoped.body_contained "
                                    f"AND strpos(scoped.chunk_raw, %s) > 0)) AS c{i}, "
                                    f"strpos(scoped.title_raw, %s) > 0 AS t{i}")
                    flag_params += [term, term, term]
                    match_exprs[i] = f"(flags.c{i} OR flags.t{i})"
                elif i in letter_terms:
                    term, regex = letter_terms[i]
                    flag_sql.append(f"fold_pass.p{i} AND (strpos(folded.search_folded, %s) > 0 OR "
                                    f"strpos(folded.chunk_folded, %s) > 0) AS c{i}, "
                                    f"scoped.title_raw ~ %s AND strpos(lower(scoped.title_raw), %s) > 0 AS t{i}")
                    flag_params += [term, term, regex, term]
                    match_exprs[i] = f"(flags.c{i} OR flags.t{i})"
                else:
                    flag_sql.append(f"scoped.content_text LIKE %s AS c{i}, scoped.match_text LIKE %s AS t{i}")
                    flag_params += [like_patterns[i - 1], like_patterns[i - 1]]
                    match_exprs[i] = f"flags.t{i}"
            scoped_columns = (
                "detoasted.search_raw, detoasted.chunk_raw, detoasted.title_raw, detoasted.body_contained, "
                "detoasted.han_unproven, "
                "detoasted.facet_text"
                + (", normalized_scope.match_text, normalized_scope.content_text" if complex_patterns else "")
            )
            facet_sql, facet_params = [], []
            for name, values, expr in [
                ("entity_match", coarse_entities, "scoped.facet_text LIKE ANY(%s)"),
                ("anchor_match", coarse_anchors, "scoped.facet_text LIKE ANY(%s)"),
                ("dimensions", coarse_dimensions,
                 "(SELECT COUNT(*) FROM unnest(%s::text[]) AS dimension(pattern) "
                 "WHERE scoped.facet_text LIKE pattern)"),
                ("facet_weight", coarse_facets,
                 "(SELECT COALESCE(SUM(char_length(trim(both '%%' FROM pattern)) "
                 "* GREATEST(17 - priority, 1)), 0) "
                 "FROM unnest(%s::text[]) WITH ORDINALITY AS facets(pattern, priority) "
                 "WHERE scoped.facet_text LIKE pattern)"),
            ]:
                # An empty pattern array is exactly false / zero.
                constant = "FALSE" if name.endswith("_match") else "0::bigint"
                facet_sql.append(f"{expr if values else constant} AS {name}")
                facet_params.extend([values] if values else [])
            # The title-rarity key adds the same float8 weights in the same
            # ascending term order as SUM over frequencies (+0.0 is exact).
            rarity_sql = "0::float8" + "".join(
                f" + CASE WHEN {match_exprs[i]} THEN term_weights.weights[{i}] ELSE 0::float8 END"
                for i in terms_index)
            any_content = " OR ".join(f"flags.c{i}" for i in terms_index)
            if query_facet_ranking:
                coarse_select_sql = f"""coarse AS MATERIALIZED (
              SELECT chunk_id FROM matched
              WHERE (fts_match OR content_match OR selective_title_match)
                AND (cardinality(matches) > 0 OR fts_match OR entity_match OR anchor_match)
              ORDER BY (CASE WHEN content_match THEN 0.08 ELSE 0 END)
                + entity_match::int + anchor_match::int + LEAST(dimensions,8)*0.2 + LEAST(facet_weight,96)*0.005 DESC,
                title_rarity DESC, updated_at DESC, chunk_id ASC
              LIMIT %s
            ),"""
                coarse_select_params = [coarse_limit]
            else:
                # Without facets the admission tsquery never orders rows: a row
                # with a matched term has positive title rarity and outranks
                # every row without one, which can enter only through the
                # tsquery. Those are read, and the tsquery answered by id, only
                # when the matched rows cannot fill the coarse limit.
                # Lazy admission: matched holds every row with a term hit
                # (body or title); a row with matches but neither a body hit
                # nor a selective title has a title hit, so admission_ids and
                # admission_title_ids agree on it. The tail is every authorized
                # admission row without a term hit, read by id only when needed:
                # exactly the matched rows with no match the eager reader had.
                fallback_member_sql, fallback_member_params = member_sql("tail")
                coarse_select_sql = f"""coarse AS MATERIALIZED (
              SELECT chunk_id FROM (
                SELECT chunk_id, content_match, title_rarity, updated_at FROM matched
                WHERE cardinality(matches) > 0
                  AND (content_match OR selective_title_match
                       OR chunk_id IN (SELECT chunk_id FROM admission_title_ids))
                UNION ALL
                SELECT tail.chunk_id, FALSE, 0::float8, tail.updated_at FROM admission_ids AS a
                CROSS JOIN LATERAL (
                  SELECT * FROM {table_name} WHERE chunk_id = a.chunk_id OFFSET 0
                ) AS tail
                WHERE (SELECT COUNT(*) FROM matched
                       WHERE cardinality(matches) > 0 AND (content_match OR selective_title_match)) < %s
                  AND {fallback_member_sql}
                  AND a.chunk_id NOT IN (SELECT chunk_id FROM matched WHERE cardinality(matches) > 0)
              ) AS ranked_candidates
              ORDER BY (CASE WHEN content_match THEN 0.08 ELSE 0 END) DESC,
                title_rarity DESC, updated_at DESC, chunk_id ASC
              LIMIT %s
            ),"""
                coarse_select_params = [coarse_limit, *fallback_member_params, coarse_limit]
            coarse_sql = f"""
            admission_terms AS MATERIALIZED (
              SELECT term::tsquery AS term_query
              FROM query_input,
                   unnest(string_to_array(admission_tsquery::text, ' | ')) AS terms(term)
            ), scope_titles AS MATERIALIZED ({scope_titles_sql}), frequencies AS MATERIALIZED (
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
                        FROM admission_terms
                       WHERE (SELECT COUNT(DISTINCT doc_id) FROM scope_titles
                              WHERE title_lower LIKE '%%' ||
                                replace(replace(term_query::text, chr(39), ''), ':*', '') || '%%')
                             < GREATEST(4, (SELECT COUNT(*) FROM scope_titles) * 0.25)),
                               query_input.admission_tsquery) AS admission_query
              FROM query_input
            ), term_weights AS MATERIALIZED (
              SELECT array_agg(1.0 / CASE WHEN document_frequency > 0 THEN document_frequency
                                   ELSE GREATEST((SELECT COUNT(*) FROM scope_titles), 1) END
                               ORDER BY term) AS weights
              FROM frequencies
            ), {admission_sql}
            scoped AS NOT MATERIALIZED (
              SELECT chunk_id, doc_id, updated_at,
                     {scoped_columns},
                     lower(COALESCE(doc_title, '')) LIKE ANY((SELECT title_patterns FROM admission_input)::text[])
                       AS selective_title_match
              FROM candidate_rows
              {normalize_sql}
              OFFSET 0
            ), matched AS MATERIALIZED (
              SELECT scoped.chunk_id, scoped.doc_id, scoped.updated_at, scoped.selective_title_match,
                     {"scoped.chunk_id IN (SELECT chunk_id FROM admission_ids) AS fts_match," if query_facet_ranking else ""}
                     array_remove(ARRAY[{", ".join(f"CASE WHEN {match_exprs[i]} THEN {i} END" for i in terms_index)}]::int[],
                                  NULL) AS matches,
                     {", ".join(facet_sql)},
                     ({any_content}) AS content_match,
                     {rarity_sql} AS title_rarity
              FROM scoped
              CROSS JOIN term_weights{fold_sql}
              CROSS JOIN LATERAL (SELECT {", ".join(flag_sql)} OFFSET 0) AS flags
            ), {coarse_select_sql}
            """ if content_like_enabled else ""
            scoped_params = [LEXICAL_ANALYZER_VERSION]
            matched_params = [*facet_params, *fold_params, *flag_params]
            coarse_params = (
                [*scope_titles_params, like_patterns, *admission_params, *scoped_params, *matched_params,
                 *coarse_select_params]
                if content_like_enabled else []
            )
            scoring_from_sql = f"""(
              SELECT score_row.* FROM coarse AS ids
              CROSS JOIN LATERAL (
                SELECT * FROM {table_name}
                WHERE chunk_id = ids.chunk_id
                OFFSET 0
              ) AS score_row
              OFFSET 0
            ) AS score_rows""" if content_like_enabled else table_name
            sql = f"""
            WITH query_input AS MATERIALIZED (
              SELECT to_tsquery('simple', %s) AS tsquery,
                     to_tsquery('simple', %s) AS admission_tsquery
            ), {scope_cte} rank_terms AS MATERIALIZED (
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
            FROM {scoring_from_sql}
            CROSS JOIN query_input
            CROSS JOIN LATERAL (
              SELECT lower(chunk_text) AS chunk_lower,
                     lower(search_text) AS search_lower,
                     lower(COALESCE(search_text, evidence_text, chunk_text, '')) AS facet_lower,
                     lower(doc_title) AS title_lower
              OFFSET 0
            ) AS normalized
            WHERE ({'TRUE' if content_like_enabled else where_sql})
              AND (
                chunk_tsv @@ query_input.{"tsquery" if content_like_enabled else "admission_tsquery"}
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
                admission_tsquery,
                *(scope_params if keyed_scope else []),
                *coarse_params,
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
                *([] if content_like_enabled else params),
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
            params_with_query = [tsquery, *params, admission_tsquery, int(limit)]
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
        text = str(row.get("evidence_text") or row.get("chunk_text") or "")
        if not row.get("projection_id"):
            text = text.strip()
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
