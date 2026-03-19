from __future__ import annotations

import json
import logging
import re
import uuid
from pathlib import Path
from typing import Optional

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso

logger = logging.getLogger(__name__)
from app.parsing.chunker import chunk_pages, chunk_text
from app.parsing.docling_parser import ParseResult, parse_document
from app.retrieval.pg_qdrant_stack import index_kb_chunks
from app.retrieval.pg_fts import count_retrieval_chunks, search_retrieval_chunks_fts


def _decompose_parse_status(compound: str) -> tuple[str, list[str]]:
    """Decompose compound parse_status into (normalized_status, sources_list).

    Examples:
        'success_docling' -> ('success', ['docling'])
        'success_docling_ocrmypdf' -> ('success', ['docling', 'ocrmypdf'])
        'success_placeholder' -> ('success', [])
        'success_paddle_ocr' -> ('success', ['paddleocr'])
        'pending' -> ('pending', [])
    """
    if not compound:
        return ("pending", [])
    compound = compound.strip().lower()
    if compound in ("pending", "running", "failed"):
        return (compound, [])
    if not compound.startswith("success"):
        return (compound, [])
    if compound == "success":
        return ("success", [])
    suffix = compound[len("success_"):]
    if not suffix or suffix == "placeholder":
        return ("success", [])
    suffix = suffix.replace("paddle_ocr", "paddleocr")
    sources = [s for s in suffix.split("_") if s]
    return ("success", sources)


def _fts_query(query: str) -> str:
    normalized = (query or "").strip().lower()
    if not normalized:
        return ""

    latin = re.findall(r"[a-z0-9]+", normalized)
    cjk = re.findall(r"[\u4e00-\u9fff]", normalized)

    terms: list[str] = []
    terms.extend([f"{token}*" for token in latin if token])
    terms.extend(cjk)
    if not terms:
        return ""
    return " OR ".join(terms[:20])


def _replace_kb_chunk_rows(
    conn,
    *,
    doc_id: str,
    doc_title: str,
    doc_version: str,
    chunks: list[dict],
    visibility_scope: str = "user",
    owner_user_id: Optional[str] = None,
    file_id: Optional[str] = None,
    folder_id: Optional[str] = None,
) -> None:
    execute(conn, "DELETE FROM kb_chunks WHERE doc_id = %s", (doc_id,))

    now = utc_now_iso()
    external_payload: list[dict] = []
    for idx, chunk in enumerate(chunks):
        chunk_id = f"{doc_id}::kb::{idx}"
        text = str(chunk.get("text", ""))
        execute(
            conn,
            """
            INSERT INTO kb_chunks(
              kb_chunk_id, doc_id, chunk_order, page_no, paragraph_id, chunk_text, created_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                chunk_id,
                doc_id,
                idx,
                chunk.get("page_no"),
                chunk.get("paragraph_id"),
                text,
                now,
            ),
        )

        external_payload.append(
            {
                "chunk_id": chunk_id,
                "source_scope": "kb",
                "run_id": None,
                "doc_id": doc_id,
                "doc_title": doc_title,
                "doc_version": doc_version,
                "page_no": chunk.get("page_no"),
                "paragraph_id": chunk.get("paragraph_id"),
                "text": text,
                "visibility_scope": visibility_scope,
                "owner_user_id": owner_user_id,
                "file_id": file_id,
                "folder_id": folder_id,
                "lifecycle_status": "active",
                "is_searchable": True,
            }
        )

    if external_payload:
        index_kb_chunks(external_payload)


def _build_document_chunks(doc_id: str, parsed: ParseResult) -> list[dict]:
    prefix = f"{doc_id}::kb"

    # Try semantic chunking first — better boundary detection
    try:
        from app.retrieval.semantic_chunker import semantic_chunk_pages
        sem_chunks = semantic_chunk_pages(parsed.pages, chunk_prefix=prefix)
        if sem_chunks and len(sem_chunks) >= 3:
            return sem_chunks
    except Exception:
        pass

    # Fallback to paragraph-based chunking (now with short-paragraph merging)
    chunks = chunk_pages(parsed.pages, chunk_size=700, overlap=100, chunk_prefix=prefix)
    if chunks:
        return chunks
    return chunk_text(parsed.text, chunk_size=700, overlap=100)


def _index_document_chunks(conn, *, doc_id: str, stored_path: str, parsed: Optional[ParseResult] = None) -> int:
    from app.core.config import normalize_stored_path
    stored_path = normalize_stored_path(stored_path)
    doc_row = fetch_one(
        conn,
        """SELECT doc_title, COALESCE(version_label, 'uploaded') AS doc_version,
                  visibility_scope, owner_user_id, source_file_id, doc_type
           FROM kb_documents WHERE doc_id = %s""",
        (doc_id,),
    )
    doc_title = str((doc_row or {}).get("doc_title") or "unknown")
    doc_version = str((doc_row or {}).get("doc_version") or "uploaded")

    # Resolve ownership for retrieval_chunks metadata
    vis_scope = str((doc_row or {}).get("visibility_scope") or "user")
    owner_uid = (doc_row or {}).get("owner_user_id")
    source_fid = (doc_row or {}).get("source_file_id")
    # Resolve folder_id from files table if available
    folder_id = None
    if source_fid:
        file_row = fetch_one(conn, "SELECT folder_id FROM files WHERE file_id = %s", (source_fid,))
        folder_id = (file_row or {}).get("folder_id")

    result = parsed or parse_document(Path(stored_path))
    chunks = _build_document_chunks(doc_id, result)
    if not chunks:
        # Keep the retrieval chain stable even when parsing is unavailable.
        chunks = [
            {
                "chunk_id": f"{doc_id}::kb::fallback",
                "page_no": 1,
                "paragraph_id": "p1_1_1",
                "text": "[document-content-unavailable]",
            }
        ]

    _replace_kb_chunk_rows(
        conn,
        doc_id=doc_id,
        doc_title=doc_title,
        doc_version=doc_version,
        chunks=chunks,
        visibility_scope=vis_scope,
        owner_user_id=owner_uid,
        file_id=source_fid,
        folder_id=folder_id,
    )

    # PR7: Build Tri-Graph if LinearRAG is enabled and document qualifies
    graph_status = "skipped"
    graph_built_at = None
    from app.core.config import get_settings
    if get_settings().feature_linearrag:
        from app.services.ingest_service import should_build_trigraph

        doc_type = str((doc_row or {}).get("doc_type") or "unknown")
        # Check if document is bound to any skill
        bound_row = fetch_one(
            conn,
            "SELECT 1 AS ok FROM skill_kb_bindings WHERE doc_id = %s"
            " AND (binding_role IS NULL OR binding_role = 'reference') LIMIT 1",
            (doc_id,),
        )
        is_skill_bound = bool(bound_row)

        if should_build_trigraph(
            doc_type=doc_type, chunk_count=len(chunks), is_skill_bound=is_skill_bound,
        ):
            try:
                execute(conn, "SAVEPOINT trigraph_build", ())
                from app.retrieval.linearrag.trigraph_builder import build_trigraph_for_document
                build_trigraph_for_document(conn, doc_id=doc_id)
                execute(conn, "RELEASE SAVEPOINT trigraph_build", ())
                graph_status = "success"
                graph_built_at = utc_now_iso()
            except Exception as exc:
                execute(conn, "ROLLBACK TO SAVEPOINT trigraph_build", ())
                graph_status = "failed"
                logger.warning("Trigraph build failed for %s: %s", doc_id, exc)
        else:
            logger.debug(
                "Skipping trigraph for %s: doc_type=%s, chunks=%d, bound=%s",
                doc_id, doc_type, len(chunks), is_skill_bound,
            )
    else:
        graph_status = "disabled"

    index_status = "success"
    # Decompose compound parse_status (e.g. 'success_docling_ocrmypdf')
    # into normalized parse_status + parse_sources_json
    normalized_status, parse_sources = _decompose_parse_status(result.parse_status)
    execute(
        conn,
        """
        UPDATE kb_documents
        SET parse_status = %s,
            parse_sources_json = %s,
            total_pages = %s,
            ocr_pages = %s,
            parse_failed_pages = %s,
            index_status = %s,
            graph_status = %s,
            graph_built_at = %s,
            is_searchable = TRUE
        WHERE doc_id = %s
        """,
        (
            normalized_status,
            json.dumps(parse_sources),
            result.total_pages,
            result.ocr_pages,
            0,
            index_status,
            graph_status,
            graph_built_at,
            doc_id,
        ),
    )

    # Clear fast-path inline_context now that formal index is ready.
    # inline_context is a temporary fallback for the upload→ingest window only.
    if source_fid:
        execute(
            conn,
            "UPDATE files SET inline_context = NULL WHERE file_id = %s",
            (source_fid,),
        )

    return len(chunks)


def create_kb_document(
    conn,
    *,
    file_id: str,
    doc_title: str,
    doc_type: str,
    version_label: Optional[str],
    effective_date: Optional[str],
) -> str:
    file_row = fetch_one(
        conn,
        "SELECT file_id, stored_path, visibility_scope, owner_user_id, source_channel FROM files WHERE file_id = %s",
        (file_id,),
    )
    if not file_row:
        raise ValueError("file_id not found")

    parsed = parse_document(Path(file_row["stored_path"]))

    doc_id = str(uuid.uuid4())
    execute(
        conn,
        """
        INSERT INTO kb_documents(
          doc_id, doc_title, doc_type, version_label, effective_date,
          source_file_id, upload_status, parse_status, index_status,
          total_pages, ocr_pages, parse_failed_pages, quality_score, created_at,
          visibility_scope, owner_user_id, source_channel, is_searchable
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            doc_id,
            doc_title,
            doc_type,
            version_label,
            effective_date,
            file_id,
            "uploaded",
            parsed.parse_status,
            "pending",
            parsed.total_pages,
            parsed.ocr_pages,
            0,
            0.9,
            utc_now_iso(),
            file_row.get("visibility_scope") or "user",
            file_row.get("owner_user_id"),
            file_row.get("source_channel") or "legacy",
            False,
        ),
    )
    _index_document_chunks(conn, doc_id=doc_id, stored_path=file_row["stored_path"], parsed=parsed)
    return doc_id


def create_kb_document_async(
    conn,
    *,
    file_id: str,
    doc_title: str,
    doc_type: str,
    version_label: Optional[str],
    effective_date: Optional[str],
) -> tuple[str, str]:
    """Create a KB document record and enqueue parse+index to ARQ.

    Returns (doc_id, index_status) where index_status is 'queued' if ARQ
    accepted the job, or 'success' if we fell back to synchronous indexing.
    The document is inserted with parse_status='pending' — the worker handles
    parse → chunk → index so the upload request returns immediately.
    """
    file_row = fetch_one(
        conn,
        "SELECT file_id, stored_path, visibility_scope, owner_user_id, source_channel FROM files WHERE file_id = %s",
        (file_id,),
    )
    if not file_row:
        raise ValueError("file_id not found")

    doc_id = str(uuid.uuid4())
    execute(
        conn,
        """
        INSERT INTO kb_documents(
          doc_id, doc_title, doc_type, version_label, effective_date,
          source_file_id, upload_status, parse_status, index_status,
          total_pages, ocr_pages, parse_failed_pages, quality_score, created_at,
          visibility_scope, owner_user_id, source_channel, is_searchable
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            doc_id,
            doc_title,
            doc_type,
            version_label,
            effective_date,
            file_id,
            "uploaded",
            "pending",
            "queued",
            0,
            0,
            0,
            0.0,
            utc_now_iso(),
            file_row.get("visibility_scope") or "user",
            file_row.get("owner_user_id"),
            file_row.get("source_channel") or "legacy",
            False,
        ),
    )
    conn.commit()

    # Try to enqueue to ARQ
    index_status = "queued"
    try:
        import asyncio
        from arq import create_pool
        from arq.connections import RedisSettings
        from urllib.parse import urlparse
        from app.core.config import get_settings

        settings = get_settings()
        parsed_url = urlparse(settings.redis_url)
        redis_settings = RedisSettings(
            host=parsed_url.hostname or "127.0.0.1",
            port=parsed_url.port or 6379,
        )

        async def _enqueue():
            pool = await create_pool(redis_settings)
            await pool.enqueue_job("index_kb_document", doc_id, file_row["stored_path"])
            await pool.close()

        def _on_enqueue_done(task):
            if task.cancelled():
                return
            exc = task.exception()
            if exc:
                logger.error("ARQ enqueue failed (fire-and-forget): %s", exc)

        try:
            loop = asyncio.get_running_loop()
            task = loop.create_task(_enqueue())
            task.add_done_callback(_on_enqueue_done)
        except RuntimeError:
            asyncio.run(_enqueue())
    except Exception as exc:
        logger.warning("ARQ enqueue failed, falling back to sync parse+index: %s", exc)
        parsed = parse_document(Path(file_row["stored_path"]))
        execute(
            conn,
            "UPDATE kb_documents SET parse_status = %s, total_pages = %s, ocr_pages = %s WHERE doc_id = %s",
            (parsed.parse_status, parsed.total_pages, parsed.ocr_pages, doc_id),
        )
        _index_document_chunks(conn, doc_id=doc_id, stored_path=file_row["stored_path"], parsed=parsed)
        index_status = "success"

    return doc_id, index_status


def ensure_kb_chunk_index(conn, *, force: bool = False) -> int:
    if force:
        rows = fetch_all(
            conn,
            """
            SELECT d.doc_id, f.stored_path
            FROM kb_documents d
            JOIN files f ON f.file_id = d.source_file_id
            ORDER BY d.created_at ASC
            """,
        )
    else:
        rows = fetch_all(
            conn,
            """
            SELECT d.doc_id, f.stored_path
            FROM kb_documents d
            JOIN files f ON f.file_id = d.source_file_id
            LEFT JOIN (
              SELECT doc_id, COUNT(1) AS chunk_count
              FROM kb_chunks
              GROUP BY doc_id
            ) kc ON kc.doc_id = d.doc_id
            WHERE COALESCE(kc.chunk_count, 0) = 0
            ORDER BY d.created_at ASC
            """,
        )

    reindexed_docs = 0
    for row in rows:
        _index_document_chunks(conn, doc_id=row["doc_id"], stored_path=row["stored_path"])
        reindexed_docs += 1
    return reindexed_docs


def sync_external_kb_index(conn) -> int:
    """
    Push existing local KB chunks to PG+Qdrant when external index is empty or stale.
    This avoids reparsing all source files on every startup.
    """
    local_total_row = fetch_one(conn, "SELECT COUNT(1) AS count_value FROM kb_chunks")
    local_total = int((local_total_row or {}).get("count_value") or 0)
    if local_total <= 0:
        return 0

    remote_total = count_retrieval_chunks(source_scope="kb")
    if remote_total >= local_total:
        return 0

    rows = fetch_all(
        conn,
        """
        SELECT
          kc.kb_chunk_id AS chunk_id,
          kc.page_no,
          kc.paragraph_id,
          kc.chunk_text AS text,
          d.doc_id,
          d.doc_title,
          COALESCE(d.version_label, 'uploaded') AS doc_version
        FROM kb_chunks kc
        JOIN kb_documents d ON d.doc_id = kc.doc_id
        ORDER BY d.created_at ASC, kc.chunk_order ASC
        """,
    )
    if not rows:
        return 0

    batch: list[dict] = []
    synced = 0
    for row in rows:
        text = str(row.get("text") or "").strip()
        chunk_id = str(row.get("chunk_id") or "").strip()
        if not text or not chunk_id:
            continue
        batch.append(
            {
                "chunk_id": chunk_id,
                "source_scope": "kb",
                "run_id": None,
                "doc_id": row.get("doc_id"),
                "doc_title": row.get("doc_title"),
                "doc_version": row.get("doc_version"),
                "page_no": row.get("page_no"),
                "paragraph_id": row.get("paragraph_id"),
                "text": text,
            }
        )
        if len(batch) >= 500:
            synced += index_kb_chunks(batch)
            batch = []
    if batch:
        synced += index_kb_chunks(batch)
    return synced


def list_kb_documents(
    conn,
    *,
    user_id: str = "system",
    role: str = "admin",
) -> list[dict]:
    from app.services.visibility_policy import visibility_where

    vis_sql, vis_params = visibility_where(user_id=user_id, role=role)
    docs = fetch_all(
        conn,
        f"SELECT * FROM kb_documents WHERE {vis_sql} ORDER BY created_at DESC",
        tuple(vis_params),
    )
    bindings = fetch_all(
        conn,
        """
        SELECT skb.doc_id, s.skill_id, s.skill_name, s.skill_code
        FROM skill_kb_bindings skb
        JOIN skills s ON s.skill_id = skb.skill_id
        WHERE (s.visibility_scope IN ('shared', 'system') OR s.owner_user_id = %s OR %s = 'admin')
        ORDER BY skb.created_at DESC
        """,
        (user_id, role),
    )

    bind_map: dict[str, list[dict]] = {}
    for item in bindings:
        bind_map.setdefault(item["doc_id"], []).append(
            {
                "skill_id": item["skill_id"],
                "skill_name": item["skill_name"],
                "skill_code": item["skill_code"],
            }
        )

    for doc in docs:
        bound = bind_map.get(doc["doc_id"], [])
        doc["bound_skills"] = bound
        doc["bound_skill_count"] = len(bound)
    return docs


def list_retrieval_chunks_for_skills(
    conn,
    skill_ids: list[str],
    *,
    query: str = "",
    limit: int = 120,
    include_all_bound: bool = False,
) -> list[dict]:
    if limit <= 0:
        return []

    where_sql, skill_params = _build_binding_scope_filter(
        skill_ids=skill_ids,
        include_all_bound=include_all_bound,
    )

    def _merge_unique(rows: list[dict], merged: dict[str, dict]) -> None:
        for row in rows:
            chunk_id = row.get("chunk_id")
            if not chunk_id or chunk_id in merged:
                continue
            merged[chunk_id] = row

    merged: dict[str, dict] = {}

    lexical_limit = min(max(limit, 200), 2000)
    recency_limit = min(max(limit * 2, 300), 4000)

    # Lexical search via pg_fts on retrieval_chunks
    if query and query.strip():
        bound_doc_ids = [row.get("doc_id") for row in fetch_all(
            conn,
            f"""
            SELECT DISTINCT skb.doc_id
            FROM skill_kb_bindings skb
            WHERE ({where_sql})
            """,
            tuple(skill_params),
        ) if row.get("doc_id")]
        if bound_doc_ids:
            lexical_rows = search_retrieval_chunks_fts(
                query,
                source_scope="kb",
                doc_ids=bound_doc_ids,
                limit=lexical_limit,
            )
            _merge_unique(lexical_rows, merged)

    recency_rows = fetch_all(
        conn,
        f"""
        SELECT DISTINCT
          kc.kb_chunk_id AS chunk_id,
          kc.page_no,
          kc.paragraph_id,
          kc.chunk_text AS text,
          d.doc_id,
          d.doc_title,
          COALESCE(d.version_label, 'uploaded') AS doc_version,
          d.created_at,
          kc.chunk_order
        FROM kb_chunks kc
        JOIN kb_documents d ON d.doc_id = kc.doc_id
        JOIN skill_kb_bindings skb ON skb.doc_id = d.doc_id
        WHERE ({where_sql})
        ORDER BY d.created_at DESC, kc.chunk_order ASC
        LIMIT %s
        """,
        tuple([*skill_params, recency_limit]),
    )
    _merge_unique(recency_rows, merged)

    return list(merged.values())[:limit]


def list_bound_doc_ids_for_skills(
    conn,
    skill_ids: list[str],
    *,
    include_all_bound: bool = False,
    require_searchable: bool = False,
) -> list[str]:
    where_sql, params = _build_binding_scope_filter(
        skill_ids=skill_ids,
        include_all_bound=include_all_bound,
    )

    # PR5: optionally filter to active + searchable docs only
    lifecycle_clause = ""
    if require_searchable:
        lifecycle_clause = " AND d.is_searchable = TRUE"

    rows = fetch_all(
        conn,
        f"""
        SELECT doc_id FROM (
            SELECT skb.doc_id,
                   MAX(skb.priority) AS max_priority,
                   MAX(d.created_at) AS latest_created
            FROM skill_kb_bindings skb
            JOIN kb_documents d ON d.doc_id = skb.doc_id
            WHERE ({where_sql}){lifecycle_clause}
              AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
            GROUP BY skb.doc_id
        ) t
        ORDER BY max_priority DESC, latest_created DESC
        """,
        tuple(params),
    )
    return [str(row["doc_id"]) for row in rows if row.get("doc_id")]


def _build_binding_scope_filter(*, skill_ids: list[str], include_all_bound: bool) -> tuple[str, list]:
    """Build a SQL filter for selecting bound KB docs.

    Rules:
    - Only enabled reference bindings are considered (sample bindings excluded).
    - include_all_bound=True: return all enabled bound docs (cross-skill fallback).
    - include_all_bound=False and skill_ids provided:
      include selected skills (specific/global) plus globally scoped docs.
    - include_all_bound=False and no skill_ids:
      include globally scoped docs only.
    """
    role_filter = " AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')"
    if include_all_bound:
        return (f"skb.enabled IS TRUE{role_filter}", [])
    if skill_ids:
        placeholders = ",".join("%s" for _ in skill_ids)
        return (f"(skb.binding_scope = 'global' OR skb.skill_id IN ({placeholders})) AND skb.enabled IS TRUE{role_filter}", list(skill_ids))
    return (f"skb.binding_scope = 'global' AND skb.enabled IS TRUE{role_filter}", [])


def _table_exists(conn, table_name: str) -> bool:
    """Best-effort schema probe with a portable SQL fallback."""
    try:
        row = fetch_one(
            conn,
            "SELECT 1 AS ok FROM information_schema.tables WHERE table_name = %s LIMIT 1",
            (table_name,),
        )
        return bool(row)
    except Exception:
        try:
            fetch_one(conn, f"SELECT 1 FROM {table_name} LIMIT 0", ())
            return True
        except Exception:
            return False


def check_kb_readiness(conn, skill_ids: list[str]) -> dict:
    """Run-level KB readiness check with cross-environment fallback.

    Returns diagnostic dict with keys: ready, reason, detail.
    Guaranteed never to raise.
    """
    if not skill_ids:
        return {"ready": False, "reason": "no_skills", "detail": "No skill IDs provided"}

    try:
        placeholders = ",".join("%s" for _ in skill_ids)

        # Check 1: enabled bindings exist?
        row = fetch_one(
            conn,
            f"SELECT COUNT(1) AS cnt FROM skill_kb_bindings WHERE skill_id IN ({placeholders}) AND enabled IS TRUE AND (binding_role IS NULL OR binding_role = 'reference')",
            tuple(skill_ids),
        )
        binding_count = int((row or {}).get("cnt", 0))
        if binding_count == 0:
            return {
                "ready": False,
                "reason": "no_bindings",
                "detail": f"skill_kb_bindings=0 for skills {skill_ids}",
            }

        # Check 2: enabled bound docs indexed?
        row2 = fetch_one(
            conn,
            f"""
            SELECT COUNT(DISTINCT d.doc_id) AS indexed_count
            FROM skill_kb_bindings skb
            JOIN kb_documents d ON d.doc_id = skb.doc_id
            WHERE skb.skill_id IN ({placeholders})
              AND d.index_status = 'success'
              AND skb.enabled IS TRUE
              AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
            """,
            tuple(skill_ids),
        )
        indexed_count = int((row2 or {}).get("indexed_count", 0))
        if indexed_count == 0:
            return {
                "ready": False,
                "reason": "not_indexed",
                "detail": f"Bindings exist ({binding_count}) but no docs with index_status=success",
            }

        # Check 3: retrieval_chunks have kb data?
        if _table_exists(conn, "retrieval_chunks"):
            row3 = fetch_one(
                conn,
                f"""
                SELECT COUNT(1) AS chunk_count
                FROM retrieval_chunks rc
                JOIN skill_kb_bindings skb ON rc.doc_id = skb.doc_id
                  AND skb.enabled IS TRUE
                  AND (skb.binding_role IS NULL OR skb.binding_role = 'reference')
                WHERE skb.skill_id IN ({placeholders})
                  AND rc.source_scope = 'kb'
                LIMIT 1
                """,
                tuple(skill_ids),
            )
            chunk_count = int((row3 or {}).get("chunk_count", 0))
            if chunk_count == 0:
                return {
                    "ready": False,
                    "reason": "no_chunks",
                    "detail": f"Docs indexed ({indexed_count}) but no kb chunks in retrieval_chunks",
                }
        else:
            logger.warning("check_kb_readiness: retrieval_chunks table not found, skipping chunk check")
            return {
                "ready": True,
                "reason": "ok_no_chunk_table",
                "detail": f"bindings={binding_count}, indexed_docs={indexed_count}, retrieval_chunks=unavailable",
            }

        return {
            "ready": True,
            "reason": "ok",
            "detail": f"bindings={binding_count}, indexed_docs={indexed_count}, has_chunks=True",
        }

    except Exception as e:
        logger.error("check_kb_readiness unexpected error: %s", e)
        return {
            "ready": False,
            "reason": "unknown",
            "detail": f"Unexpected error: {str(e)[:200]}",
        }


def bind_docs_to_skill(conn, skill_id: str, document_ids: list[str], binding_scope: str) -> int:
    if not fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id = %s", (skill_id,)):
        raise ValueError("skill not found")

    inserted = 0
    for doc_id in document_ids:
        if not fetch_one(conn, "SELECT doc_id FROM kb_documents WHERE doc_id = %s", (doc_id,)):
            raise ValueError(f"doc_id not found: {doc_id}")

        try:
            execute(
                conn,
                """
                INSERT INTO skill_kb_bindings(binding_id, skill_id, doc_id, binding_scope, created_at)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (str(uuid.uuid4()), skill_id, doc_id, binding_scope, utc_now_iso()),
            )
            inserted += 1
        except Exception as exc:
            logger.warning("Failed to bind doc %s to skill %s: %s", doc_id, skill_id, exc)
            continue

    return inserted


def recommend_kb_docs_for_skill(conn, skill_id: str, *, limit: int = 10) -> list[dict]:
    """Recommend KB documents for a skill based on clinical intent and rule keywords."""
    from app.services.skill_service import get_skill_detail, list_skill_versions

    skill = get_skill_detail(conn, skill_id)
    if not skill:
        raise ValueError("skill not found")

    # Get latest version for keywords
    versions = list_skill_versions(conn, skill_id)
    if not versions:
        return []

    latest = versions[0]
    clinical_intent = str(latest.get("clinical_intent") or "").strip()
    rule_templates = latest.get("rule_templates") or []

    # Extract keywords from clinical intent and rules
    keywords: list[str] = []
    if clinical_intent:
        # Take first 200 chars of clinical intent
        keywords.append(clinical_intent[:200])
    for rule in rule_templates[:10]:
        condition = str(rule.get("condition") or "").strip()
        if condition:
            keywords.append(condition[:100])

    if not keywords:
        return []

    query = " ".join(keywords)[:500]

    # Search KB FTS for matching documents
    hits = search_retrieval_chunks_fts(query, source_scope="kb", limit=200)

    # Aggregate by doc_id
    doc_scores: dict[str, float] = {}
    doc_info: dict[str, dict] = {}
    for hit in hits:
        doc_id = str(hit.get("doc_id") or "").strip()
        if not doc_id:
            continue
        doc_scores[doc_id] = doc_scores.get(doc_id, 0.0) + float(hit.get("_lexical_score", 1.0))
        if doc_id not in doc_info:
            doc_info[doc_id] = {
                "doc_id": doc_id,
                "doc_title": hit.get("doc_title") or "unknown",
            }

    # Get already bound doc_ids
    bound = fetch_all(
        conn,
        "SELECT doc_id FROM skill_kb_bindings WHERE skill_id = %s",
        (skill_id,),
    )
    bound_ids = {str(row["doc_id"]) for row in bound}

    # Sort by score and return top results
    ranked = sorted(doc_scores.items(), key=lambda x: x[1], reverse=True)
    results: list[dict] = []
    for doc_id, score in ranked[:limit]:
        info = doc_info.get(doc_id, {})
        info["relevance_score"] = round(score, 2)
        info["already_bound"] = doc_id in bound_ids
        results.append(info)

    return results


def reparse_kb_document(
    conn,
    doc_id: str,
    *,
    current_user_id: str = "system",
    current_user_role: str = "admin",
) -> dict:
    row = fetch_one(
        conn,
        """
        SELECT d.doc_id, d.doc_title, d.owner_user_id, f.stored_path
        FROM kb_documents d
        JOIN files f ON f.file_id = d.source_file_id
        WHERE d.doc_id = %s
        """,
        (doc_id,),
    )
    if not row:
        raise ValueError("doc_id not found")
    if current_user_role != "admin" and row.get("owner_user_id") != current_user_id:
        raise ValueError("permission denied: you do not own this document")

    execute(
        conn,
        "UPDATE kb_documents SET parse_status = %s, index_status = %s WHERE doc_id = %s",
        ("running", "pending", doc_id),
    )
    parsed = parse_document(Path(row["stored_path"]))
    chunk_count = _index_document_chunks(conn, doc_id=doc_id, stored_path=row["stored_path"], parsed=parsed)
    return {
        "doc_id": doc_id,
        "doc_title": row["doc_title"],
        "chunk_count": chunk_count,
        "parse_status": parsed.parse_status,
        "total_pages": parsed.total_pages,
        "ocr_pages": parsed.ocr_pages,
    }


def reindex_kb_document(
    conn,
    doc_id: str,
    *,
    current_user_id: str = "system",
    current_user_role: str = "admin",
) -> dict:
    row = fetch_one(
        conn,
        """
        SELECT d.doc_id, d.doc_title, d.owner_user_id, f.stored_path
        FROM kb_documents d
        JOIN files f ON f.file_id = d.source_file_id
        WHERE d.doc_id = %s
        """,
        (doc_id,),
    )
    if not row:
        raise ValueError("doc_id not found")
    if current_user_role != "admin" and row.get("owner_user_id") != current_user_id:
        raise ValueError("permission denied: you do not own this document")

    execute(conn, "UPDATE kb_documents SET index_status = %s WHERE doc_id = %s", ("running", doc_id))
    parsed = parse_document(Path(row["stored_path"]))
    chunk_count = _index_document_chunks(conn, doc_id=doc_id, stored_path=row["stored_path"], parsed=parsed)
    return {
        "doc_id": doc_id,
        "doc_title": row["doc_title"],
        "chunk_count": chunk_count,
        "index_status": "success",
    }


def reindex_all_kb_documents(conn) -> dict:
    """Re-parse and re-index all KB documents.

    Processes documents one by one; a single failure does not stop the batch.
    Commits every 10 documents to avoid holding a huge transaction.
    """
    rows = fetch_all(
        conn,
        """
        SELECT d.doc_id, f.stored_path
        FROM kb_documents d
        JOIN files f ON f.file_id = d.source_file_id
        ORDER BY d.created_at ASC
        """,
    )

    total_docs = len(rows)
    reindexed = 0
    total_chunks = 0
    errors: list[dict] = []

    for i, row in enumerate(rows):
        doc_id = row["doc_id"]
        try:
            chunk_count = _index_document_chunks(conn, doc_id=doc_id, stored_path=row["stored_path"])
            total_chunks += chunk_count
            reindexed += 1
        except Exception as exc:
            logger.error("reindex_all: failed doc_id=%s: %s", doc_id, exc)
            errors.append({"doc_id": doc_id, "error": str(exc)})

        if (i + 1) % 10 == 0:
            conn.commit()

    conn.commit()
    return {
        "total_docs": total_docs,
        "reindexed": reindexed,
        "total_chunks": total_chunks,
        "errors": errors[:20],  # cap error list
    }


# ─── PR-K: KB Flex Binding Management ────────────────────────────────


def get_selectable_kb(conn, skill_id: str) -> list[dict]:
    """Return all indexed KB documents, annotating whether each is already bound to this skill."""
    rows = fetch_all(
        conn,
        """
        SELECT d.doc_id, d.doc_title, d.doc_type, d.version_label,
               d.index_status, d.created_at,
               skb.binding_id
        FROM kb_documents d
        LEFT JOIN skill_kb_bindings skb
          ON skb.doc_id = d.doc_id AND skb.skill_id = %s
        WHERE d.index_status = 'success'
        ORDER BY d.created_at DESC
        """,
        (skill_id,),
    )
    for row in rows:
        row["already_bound"] = row.get("binding_id") is not None
    return rows


def list_skill_bindings(conn, skill_id: str) -> list[dict]:
    """Return all bindings for a skill with doc metadata."""
    return fetch_all(
        conn,
        """
        SELECT skb.binding_id, skb.skill_id, skb.doc_id,
               skb.binding_scope, skb.enabled, skb.priority, skb.created_at,
               skb.binding_role,
               d.doc_title, d.doc_type, d.version_label, d.index_status
        FROM skill_kb_bindings skb
        JOIN kb_documents d ON d.doc_id = skb.doc_id
        WHERE skb.skill_id = %s
        ORDER BY skb.priority DESC, skb.created_at DESC
        """,
        (skill_id,),
    )


def bind_existing_doc(
    conn,
    skill_id: str,
    doc_id: str,
    *,
    binding_scope: str = "specific_skill",
    enabled: bool = True,
    priority: int = 0,
    binding_role: str = "reference",
) -> dict:
    """Bind an existing KB document to a skill. DB unique constraint prevents duplicates."""
    if not fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id = %s", (skill_id,)):
        raise ValueError("skill not found")
    if not fetch_one(conn, "SELECT doc_id FROM kb_documents WHERE doc_id = %s", (doc_id,)):
        raise ValueError("doc not found")

    binding_id = str(uuid.uuid4())
    now = utc_now_iso()
    try:
        execute(
            conn,
            """
            INSERT INTO skill_kb_bindings(binding_id, skill_id, doc_id, binding_scope, enabled, priority, binding_role, created_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (binding_id, skill_id, doc_id, binding_scope, enabled, priority, binding_role, now),
        )
    except Exception as exc:
        already_bound_msg = f"already_bound: doc {doc_id} already bound to skill {skill_id}"
        # 1. psycopg native UniqueViolation (SQLSTATE 23505)
        try:
            from psycopg.errors import UniqueViolation
            if isinstance(exc, UniqueViolation):
                raise ValueError(already_bound_msg) from exc
        except ImportError:
            pass
        # 2. SQLAlchemy IntegrityError wrapper
        try:
            from sqlalchemy.exc import IntegrityError
            if isinstance(exc, IntegrityError):
                raise ValueError(already_bound_msg) from exc
        except ImportError:
            pass
        # 3. String fallback for other drivers/wrappers
        exc_str = str(exc).lower()
        if "unique" in exc_str or "duplicate" in exc_str or "uq_bindings_skill_doc" in exc_str:
            raise ValueError(already_bound_msg) from exc
        raise

    return {
        "binding_id": binding_id,
        "skill_id": skill_id,
        "doc_id": doc_id,
        "binding_scope": binding_scope,
        "enabled": enabled,
        "priority": priority,
        "binding_role": binding_role,
        "created_at": now,
    }


def update_binding(conn, skill_id: str, binding_id: str, *, enabled=None, priority=None) -> dict:
    """Update a binding's enabled/priority. Validates (binding_id, skill_id) ownership."""
    row = fetch_one(
        conn,
        "SELECT * FROM skill_kb_bindings WHERE binding_id = %s AND skill_id = %s",
        (binding_id, skill_id),
    )
    if not row:
        raise ValueError(f"binding {binding_id} not found or does not belong to skill {skill_id}")

    updates, params = [], []
    if enabled is not None:
        updates.append("enabled = %s")
        params.append(enabled)
    if priority is not None:
        updates.append("priority = %s")
        params.append(priority)
    if not updates:
        return dict(row)

    params.append(binding_id)
    execute(
        conn,
        f"UPDATE skill_kb_bindings SET {', '.join(updates)} WHERE binding_id = %s",
        tuple(params),
    )
    result = dict(row)
    if enabled is not None:
        result["enabled"] = enabled
    if priority is not None:
        result["priority"] = priority
    return result


def delete_binding(conn, skill_id: str, binding_id: str) -> dict:
    """Delete a binding. Validates (binding_id, skill_id) ownership."""
    row = fetch_one(
        conn,
        "SELECT * FROM skill_kb_bindings WHERE binding_id = %s AND skill_id = %s",
        (binding_id, skill_id),
    )
    if not row:
        raise ValueError(f"binding {binding_id} not found or does not belong to skill {skill_id}")

    execute(conn, "DELETE FROM skill_kb_bindings WHERE binding_id = %s", (binding_id,))
    return dict(row)
