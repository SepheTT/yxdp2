"""Canonical library-file source Q&A readiness and session context.

Original-document Q&A is a capability of the active canonical KB projection.
It is deliberately independent from ``distilled_documents`` and target
organization.  The browser receives only a display summary; every session
creation and every later answer revalidates server-owned identities.
"""
from __future__ import annotations

from typing import Any, Iterable

from app.core.database import fetch_all, fetch_one, loads_json
from app.retrieval.pg_fts import get_retrieval_chunks_table
from app.services.document_distillation_workspace_service import (
    batch_structure_limitations,
    source_qa_state_for_availability,
)
from app.services.library_access_service import resolve_readable_doc_ids
from app.services.document_ocr_quality import EXCLUDED_PAGES


SOURCE_QA_STATES = {
    "none",
    "processing",
    "available",
    "available_with_limits",
    "failed",
}
AVAILABLE_SOURCE_QA_STATES = {"available", "available_with_limits"}


def _clean_ids(values: Iterable[Any]) -> list[str]:
    return list(
        dict.fromkeys(
            str(value or "").strip()
            for value in values
            if str(value or "").strip()
        )
    )


def _load_source_rows(
    conn: Any,
    file_ids: list[str],
    *,
    lock: bool = False,
) -> list[dict[str, Any]]:
    if not file_ids:
        return []
    document_join = "JOIN" if lock else "LEFT JOIN"
    parse_join = "JOIN" if lock else "LEFT JOIN"
    projection_join = "JOIN" if lock else "LEFT JOIN"
    lock_sql = " FOR SHARE OF f,d,p,rp" if lock else ""
    return fetch_all(
        conn,
        """SELECT f.file_id,f.original_name,f.file_sha256,f.lifecycle_status,
                  d.doc_id,d.doc_title,d.index_status,d.is_searchable,
                  d.availability_state,d.active_parse_run_id,
                  d.active_retrieval_projection_id,d.retrieval_tier,
                  p.parse_status,p.document_ir_hash,p.parser_backend,
                  p.source_file_id AS parse_source_file_id,
                  p.source_file_sha256 AS parse_source_file_sha256,
                  rp.status AS projection_status,rp.chunk_count,rp.stats_json AS projection_stats_json
             FROM files f
             {document_join} kb_documents d ON d.source_file_id=f.file_id
             {parse_join} document_parse_runs p
               ON p.parse_run_id=d.active_parse_run_id
              AND p.source_document_id=d.doc_id
             {projection_join} document_retrieval_projections rp
               ON rp.projection_id=d.active_retrieval_projection_id
              AND rp.source_document_id=d.doc_id
              AND rp.parse_run_id=d.active_parse_run_id
            WHERE f.file_id=ANY(%s)""".format(
                document_join=document_join,
                parse_join=parse_join,
                projection_join=projection_join,
            ) + lock_sql,
        (file_ids,),
    )


def _active_chunk_counts(
    conn: Any,
    rows: list[dict[str, Any]],
) -> dict[tuple[str, str, str], int]:
    doc_ids = _clean_ids(row.get("doc_id") for row in rows)
    if not doc_ids:
        return {}
    table_name = get_retrieval_chunks_table()
    chunk_rows = fetch_all(
        conn,
        f"""SELECT doc_id,run_id,projection_id,COUNT(*) AS chunk_count
               FROM {table_name}
              WHERE source_scope='kb'
                AND doc_id=ANY(%s)
                AND is_searchable IS TRUE
                AND lifecycle_status='active'
              GROUP BY doc_id,run_id,projection_id""",
        (doc_ids,),
    )
    return {
        (
            str(row.get("doc_id") or ""),
            str(row.get("run_id") or ""),
            str(row.get("projection_id") or ""),
        ): int(row.get("chunk_count") or 0)
        for row in chunk_rows
    }


def _processing_reason(row: dict[str, Any]) -> str | None:
    availability = str(row.get("availability_state") or "").strip()
    if availability == "deferred":
        return "ingest_deferred"
    if availability == "processing" or str(row.get("index_status") or "") in {
        "pending",
        "processing",
        "queued",
    }:
        return "document_processing"
    return None


def _summary_for_row(
    row: dict[str, Any],
    *,
    readable_doc_ids: set[str],
    chunk_counts: dict[tuple[str, str, str], int],
    limitations_by_run: dict[str, list[str]],
) -> dict[str, Any]:
    doc_id = str(row.get("doc_id") or "").strip()
    parse_run_id = str(row.get("active_parse_run_id") or "").strip()
    projection_id = str(row.get("active_retrieval_projection_id") or "").strip()
    limitations = list(limitations_by_run.get(parse_run_id) or []) if parse_run_id else []
    base = {
        "state": "none",
        "limitations": limitations,
        "reason": None,
    }
    if not doc_id:
        return {**base, "reason": "document_not_indexed"}
    processing_reason = _processing_reason(row)
    if processing_reason:
        return {**base, "state": "processing", "reason": processing_reason}
    if doc_id not in readable_doc_ids:
        return {**base, "state": "failed", "reason": "document_not_readable"}
    if str(row.get("parse_status") or "") != "success":
        # Do not hide a known incomplete/failed active parse behind the broader
        # projection-unavailable label.  This remains a rejection; no partial
        # status is promoted here.
        return {**base, "state": "failed", "reason": "parse_not_complete"}
    identity = (doc_id, parse_run_id, projection_id)
    ready = bool(
        str(row.get("lifecycle_status") or "") == "active"
        and str(row.get("retrieval_tier") or "") == "canonical"
        and str(row.get("index_status") or "") == "success"
        and bool(row.get("is_searchable"))
        and str(row.get("availability_state") or "") in {"ready", "ready_with_warnings"}
        and parse_run_id
        and projection_id
        and str(row.get("parse_status") or "") == "success"
        and str(row.get("projection_status") or "") == "active"
        and str(row.get("parse_source_file_id") or "") == str(row.get("file_id") or "")
        and str(row.get("parse_source_file_sha256") or "") == str(row.get("file_sha256") or "")
        and int(chunk_counts.get(identity) or 0) > 0
    )
    if not ready:
        return {**base, "state": "failed", "reason": "active_projection_unavailable"}
    state = source_qa_state_for_availability("available", limitations)
    return {
        **base,
        "state": state,
        "reason": "structure_limits_present" if limitations else None,
    }


def build_library_document_source_qa_summaries(
    conn: Any,
    file_ids: Iterable[Any],
    *,
    user_id: str,
    is_admin: bool,
) -> dict[str, dict[str, Any]]:
    """Resolve one page of file summaries without per-row probes or counts."""

    normalized_file_ids = _clean_ids(file_ids)
    if not normalized_file_ids:
        return {}
    rows = _load_source_rows(conn, normalized_file_ids)
    readable = {
        str(value)
        for value in resolve_readable_doc_ids(
            conn,
            user_id=str(user_id),
            is_admin=bool(is_admin),
        )
    }
    chunk_counts = _active_chunk_counts(conn, rows)
    limitations_by_run = batch_structure_limitations(
        conn,
        _clean_ids(row.get("active_parse_run_id") for row in rows),
    )
    by_file = {
        str(row.get("file_id") or ""): _summary_for_row(
            row,
            readable_doc_ids=readable,
            chunk_counts=chunk_counts,
            limitations_by_run=limitations_by_run,
        )
        for row in rows
        if str(row.get("file_id") or "")
    }
    return {
        file_id: by_file.get(
            file_id,
            {"state": "none", "limitations": [], "reason": "document_not_indexed"},
        )
        for file_id in normalized_file_ids
    }


def resolve_library_document_chat_context(
    conn: Any,
    *,
    file_id: str,
    user_id: str,
    is_admin: bool,
    bind_controlled_excerpt_experiment: bool = False,
) -> dict[str, Any]:
    """Freeze one readable active canonical projection into a chat context."""

    normalized_file_id = str(file_id or "").strip()
    # Distinguish a deleted/invisible file from a file whose canonical pointers
    # are momentarily incomplete during re-ingest.  The latter is a retryable
    # readiness conflict, never a 404.  Lock the file before resolving and
    # locking the exact document/parse/projection tuple below.
    file_row = fetch_one(
        conn,
        """SELECT f.file_id FROM files f
            WHERE f.file_id=%s
            FOR SHARE OF f""",
        (normalized_file_id,),
    )
    if not file_row:
        raise ValueError("FILE_NOT_FOUND")
    rows = _load_source_rows(conn, [normalized_file_id], lock=True)
    if not rows:
        raise ValueError("DOCUMENT_SOURCE_QA_NOT_READY")
    row = rows[0]
    readable = {
        str(value)
        for value in resolve_readable_doc_ids(
            conn,
            user_id=str(user_id),
            is_admin=bool(is_admin),
        )
    }
    chunk_counts = _active_chunk_counts(conn, rows)
    parse_run_id = str(row.get("active_parse_run_id") or "").strip()
    limitations_by_run = batch_structure_limitations(
        conn,
        [parse_run_id] if parse_run_id else [],
    )
    return _chat_context_for_row(
        row,
        readable_doc_ids=readable,
        chunk_counts=chunk_counts,
        limitations_by_run=limitations_by_run,
        bind_controlled_excerpt_experiment=bind_controlled_excerpt_experiment,
    )


def resolve_library_document_chat_contexts(
    conn: Any,
    *,
    file_ids: Iterable[Any],
    user_id: str,
    is_admin: bool,
    readable_doc_ids: set[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Freeze usable members in bounded queries, omitting unavailable files.

    The caller may reuse the ACL result it just resolved on this connection.
    File and canonical tuple locks have the same lifetime as the single-file
    resolver: the caller owns the transaction, including commit/rollback.
    """
    normalized = _clean_ids(file_ids)
    if not normalized:
        return {}
    # Lock files first, including those with incomplete canonical pointers.
    files = fetch_all(
        conn,
        "SELECT f.file_id FROM files f WHERE f.file_id=ANY(%s) FOR SHARE OF f",
        (normalized,),
    )
    existing = {str(row["file_id"]) for row in files}
    rows = _load_source_rows(conn, [item for item in normalized if item in existing], lock=True)
    if not rows:
        return {}
    readable = readable_doc_ids if readable_doc_ids is not None else {
        str(value) for value in resolve_readable_doc_ids(
            conn, user_id=str(user_id), is_admin=bool(is_admin),
        )
    }
    chunk_counts = _active_chunk_counts(conn, rows)
    limitations = batch_structure_limitations(
        conn, _clean_ids(row.get("active_parse_run_id") for row in rows),
    )
    by_file: dict[str, dict[str, Any]] = {}
    seen: set[str] = set()
    for row in rows:
        file_id = str(row.get("file_id") or "")
        # Match rows[0] in the single-file resolver even if a legacy file has
        # multiple document rows. Do not promote a later, usable duplicate.
        if file_id in seen:
            continue
        seen.add(file_id)
        try:
            by_file[file_id] = _chat_context_for_row(
                row, readable_doc_ids=readable, chunk_counts=chunk_counts,
                limitations_by_run=limitations,
            )
        except ValueError:
            continue
    return {file_id: by_file[file_id] for file_id in normalized if file_id in by_file}


def _chat_context_for_row(
    row: dict[str, Any],
    *,
    readable_doc_ids: set[str],
    chunk_counts: dict[tuple[str, str, str], int],
    limitations_by_run: dict[str, list[str]],
    bind_controlled_excerpt_experiment: bool = False,
) -> dict[str, Any]:
    normalized_file_id = str(row.get("file_id") or "").strip()
    parse_run_id = str(row.get("active_parse_run_id") or "").strip()
    summary = _summary_for_row(
        row,
        readable_doc_ids=readable_doc_ids,
        chunk_counts=chunk_counts,
        limitations_by_run=limitations_by_run,
    )
    if summary["state"] not in AVAILABLE_SOURCE_QA_STATES:
        reason = str(summary.get("reason") or "document_source_index_unavailable")
        if reason == "document_not_readable":
            raise ValueError("DOCUMENT_SOURCE_QA_FORBIDDEN")
        raise ValueError("DOCUMENT_SOURCE_QA_NOT_READY")

    doc_id = str(row.get("doc_id") or "").strip()
    projection_id = str(row.get("active_retrieval_projection_id") or "").strip()
    title = str(row.get("original_name") or row.get("doc_title") or "文档")
    stats = loads_json(row.get("projection_stats_json"), {})
    excluded_pages = stats.get(EXCLUDED_PAGES) if isinstance(stats, dict) else None
    context = {
        "context_type": "document_source_qa",
        "source_owner_type": "library_document",
        "library_file_id": normalized_file_id,
        "document_id": doc_id,
        "document_title": title,
        "source_title": title,
        "retrieval_mode": "document_source",
        "source_kind": "canonical",
        "source_scope": "kb",
        "source_run_id": None,
        "source_document_id": doc_id,
        "parse_run_id": parse_run_id,
        "retrieval_projection_id": projection_id,
        "canonical_active_parse_run_id": parse_run_id,
        "canonical_active_retrieval_projection_id": projection_id,
        "canonical_source_ready": True,
        "canonical_index_status": str(row.get("index_status") or ""),
        "canonical_searchable": bool(row.get("is_searchable")),
        "document_ir_hash": str(row.get("document_ir_hash") or ""),
        "source_file_id": normalized_file_id,
        "source_file_sha256": str(row.get("file_sha256") or ""),
        "parse_status": str(row.get("parse_status") or ""),
        "source_index_status": "ready",
        "source_chunk_count": int(chunk_counts.get((doc_id, parse_run_id, projection_id)) or 0),
        "source_limitations": list(summary.get("limitations") or []),
        **({EXCLUDED_PAGES: excluded_pages} if excluded_pages else {}),
    }
    if bind_controlled_excerpt_experiment:
        from app.core.config import get_settings
        from app.services.document_source_quote_publication_service import (
            bind_controlled_excerpt_publication,
        )

        if not get_settings().document_source_quote_experiment_enabled:
            raise ValueError("DOCUMENT_SOURCE_QUOTE_EXPERIMENT_DISABLED")
        parser_backends = {
            value.strip()
            for value in str(row.get("parser_backend") or "").split(",")
            if value.strip()
        }
        if "docx_structure_limited" in parser_backends:
            raise ValueError("DOCUMENT_SOURCE_QA_STRUCTURE_NOT_ELIGIBLE")
        context = bind_controlled_excerpt_publication(context)
    return context
