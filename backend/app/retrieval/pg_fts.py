from __future__ import annotations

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

from app.core.config import get_settings

logger = logging.getLogger(__name__)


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
    """

    try:
        if conn is not None:
            with conn.cursor() as cur:
                cur.execute(schema_sql)
                cur.execute(library_cols_sql)
        else:
            with _connect() as managed_conn:
                managed_conn.autocommit = True
                with managed_conn.cursor() as cur:
                    cur.execute(schema_sql)
                    cur.execute(library_cols_sql)
        _schema_verified = True
        return True
    except Exception:
        return False


def _tokenize_query(query: str) -> list[str]:
    text = (query or "").lower()
    latin = re.findall(r"[a-z0-9]+", text)
    cjk_chars = re.findall(r"[\u4e00-\u9fff]", text)
    cjk_bigrams = [f"{cjk_chars[idx]}{cjk_chars[idx + 1]}" for idx in range(len(cjk_chars) - 1)]
    terms: list[str] = []
    terms.extend(token for token in latin if token)
    terms.extend(token for token in cjk_bigrams if token)
    terms.extend(token for token in cjk_chars if token)

    deduped: list[str] = []
    seen: set[str] = set()
    for term in terms:
        if term in seen:
            continue
        seen.add(term)
        deduped.append(term)
        if len(deduped) >= 24:
            break
    return deduped


def _build_tsquery(query: str) -> str:
    terms = _tokenize_query(query)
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
    if not ensure_pg_schema(conn):
        if raise_on_error:
            raise RuntimeError("retrieval_chunks schema is not available")
        return 0

    table_name = _table_name()
    sql = f"""
    INSERT INTO {table_name} (
      chunk_id, source_scope, run_id, case_id, case_version, doc_id, doc_title, doc_version,
      page_no, paragraph_id, chunk_text, chunk_tsv, created_at, updated_at,
      visibility_scope, owner_user_id, file_id, folder_id, lifecycle_status, is_searchable
    ) VALUES (
      %(chunk_id)s, %(source_scope)s, %(run_id)s, %(case_id)s, %(case_version)s, %(doc_id)s, %(doc_title)s, %(doc_version)s,
      %(page_no)s, %(paragraph_id)s, %(chunk_text)s, to_tsvector('simple', %(chunk_text)s), now(), now(),
      %(visibility_scope)s, %(owner_user_id)s, %(file_id)s, %(folder_id)s, %(lifecycle_status)s, %(is_searchable)s
    )
    ON CONFLICT(chunk_id) DO UPDATE SET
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
      chunk_tsv = to_tsvector('simple', EXCLUDED.chunk_text),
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
        text = str(item.get("text") or "").strip()
        scope = str(item.get("source_scope") or "").strip().lower()
        if not chunk_id or not text or scope not in {"kb", "case", "document_source"}:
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
                "chunk_text": text[:6000],
                "visibility_scope": str(item.get("visibility_scope") or "user"),
                "owner_user_id": item.get("owner_user_id") or None,
                "file_id": item.get("file_id") or None,
                "folder_id": item.get("folder_id") or None,
                "lifecycle_status": str(item.get("lifecycle_status") or "active"),
                "is_searchable": bool(item.get("is_searchable", False)),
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


def search_retrieval_chunks_fts(
    query: str,
    *,
    source_scope: str,
    run_id: Optional[str] = None,
    run_ids: Optional[list[str]] = None,
    case_id: Optional[str] = None,
    case_version: Optional[int] = None,
    doc_ids: Optional[list[str]] = None,
    limit: int = 40,
    require_searchable: bool = False,
    conn: Any | None = None,
    deadline_monotonic: float | None = None,
) -> list[dict[str, Any]]:
    if limit <= 0 or not pg_available():
        return []
    if source_scope not in {"case", "kb", "document_source"}:
        return []
    if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
        return []
    # App startup/indexing owns schema creation. A read using a caller transaction
    # must not run ALTER TABLE and wait on locks held by that same request.
    if conn is None and not ensure_pg_schema():
        return []

    tsquery = _build_tsquery(query)
    lowered = " ".join(str(query or "").split()).lower()
    like_query = f"%{lowered}%" if lowered else "%"
    like_patterns = (
        [
            f"%{term}%"
            for term in _tokenize_query(query)
            if len(term) >= 2
        ][:24]
        if source_scope == "document_source"
        else []
    )

    where_clauses = ["source_scope = %s"]
    params: list[Any] = [source_scope]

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
        ids = [str(item).strip() for item in (doc_ids or []) if str(item).strip()]
        if not ids:
            return []
        where_clauses.append("doc_id = ANY(%s)")
        params.append(ids)

    # PR5: push down lifecycle + searchable filters for KB scope
    if require_searchable:
        where_clauses.append("lifecycle_status = 'active'")
        where_clauses.append("is_searchable = TRUE")

    where_sql = " AND ".join(where_clauses)
    sql: str
    table_name = _table_name()
    if tsquery:
        if like_patterns:
            sql = f"""
            SELECT
              chunk_id, source_scope, run_id, case_id, case_version, doc_id, doc_title, doc_version,
              page_no, paragraph_id, file_id, chunk_text,
              GREATEST(
                ts_rank_cd(chunk_tsv, to_tsquery('simple', %s), 32),
                CASE WHEN lower(chunk_text) LIKE ANY(%s) THEN 0.08 ELSE 0.0 END
              ) AS lexical_score
            FROM {table_name}
            WHERE ({where_sql})
              AND (
                chunk_tsv @@ to_tsquery('simple', %s)
                OR lower(chunk_text) LIKE ANY(%s)
              )
            ORDER BY lexical_score DESC, updated_at DESC
            LIMIT %s
            """
            params_with_query = [tsquery, like_patterns, *params, tsquery, like_patterns, int(limit)]
        else:
            sql = f"""
            SELECT
              chunk_id, source_scope, run_id, case_id, case_version, doc_id, doc_title, doc_version,
              page_no, paragraph_id, file_id, chunk_text,
              ts_rank_cd(chunk_tsv, to_tsquery('simple', %s), 32) AS lexical_score
            FROM {table_name}
            WHERE ({where_sql}) AND chunk_tsv @@ to_tsquery('simple', %s)
            ORDER BY lexical_score DESC, updated_at DESC
            LIMIT %s
            """
            params_with_query = [tsquery, *params, tsquery, int(limit)]
    else:
        sql = f"""
        SELECT
          chunk_id, source_scope, run_id, case_id, case_version, doc_id, doc_title, doc_version,
          page_no, paragraph_id, file_id, chunk_text,
          CASE
            WHEN position(lower(%s) in lower(chunk_text)) > 0 THEN 0.35
            ELSE 0.05
          END AS lexical_score
        FROM {table_name}
        WHERE ({where_sql})
        ORDER BY lexical_score DESC, updated_at DESC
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
    except Exception as exc:
        if psycopg is not None and isinstance(exc, psycopg.errors.QueryCanceled):
            raise
        return []

    output: list[dict[str, Any]] = []
    for row in rows:
        text = str(row.get("chunk_text") or "").strip()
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
                "_lexical_score": float(row.get("lexical_score") or 0.0),
            }
        )
    return output[:limit]


def count_retrieval_chunks(*, source_scope: str | None = None) -> int:
    if not pg_available():
        return 0
    if not ensure_pg_schema():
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
    if not pg_available() or not ensure_pg_schema(conn):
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
        if not ensure_pg_schema(owned_conn):
            raise RuntimeError("retrieval_chunks schema is not available")
        table_name = _table_name()
        with owned_conn.cursor() as cur:
            cur.execute(
                f"DELETE FROM {table_name} WHERE run_id = %s AND source_scope = %s",
                (run_key, source_scope),
            )
        written = upsert_retrieval_chunks(chunks, raise_on_error=True, conn=owned_conn)
        owned_conn.commit()
    return written
