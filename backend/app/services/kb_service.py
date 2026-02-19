from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Optional

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.parsing.chunker import chunk_pages, chunk_text
from app.parsing.docling_parser import ParseResult, parse_document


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


def _replace_kb_chunk_rows(conn, *, doc_id: str, chunks: list[dict]) -> None:
    execute(conn, "DELETE FROM kb_chunks WHERE doc_id = ?", (doc_id,))
    try:
        execute(conn, "DELETE FROM kb_chunks_fts WHERE doc_id = ?", (doc_id,))
    except Exception:
        # FTS table may not exist in old local DBs before restart+init.
        pass

    now = utc_now_iso()
    for idx, chunk in enumerate(chunks):
        chunk_id = f"{doc_id}::kb::{idx}"
        execute(
            conn,
            """
            INSERT INTO kb_chunks(
              kb_chunk_id, doc_id, chunk_order, page_no, paragraph_id, chunk_text, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                chunk_id,
                doc_id,
                idx,
                chunk.get("page_no"),
                chunk.get("paragraph_id"),
                chunk.get("text", ""),
                now,
            ),
        )
        try:
            execute(
                conn,
                """
                INSERT INTO kb_chunks_fts(kb_chunk_id, doc_id, chunk_text)
                VALUES (?, ?, ?)
                """,
                (chunk_id, doc_id, chunk.get("text", "")),
            )
        except Exception:
            # If FTS insertion fails, retrieval still has DB row fallback.
            pass


def _build_document_chunks(doc_id: str, parsed: ParseResult) -> list[dict]:
    chunks = chunk_pages(parsed.pages, chunk_size=700, overlap=100, chunk_prefix=f"{doc_id}::kb")
    if chunks:
        return chunks
    return chunk_text(parsed.text, chunk_size=700, overlap=100)


def _index_document_chunks(conn, *, doc_id: str, stored_path: str, parsed: Optional[ParseResult] = None) -> int:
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

    _replace_kb_chunk_rows(conn, doc_id=doc_id, chunks=chunks)

    index_status = "success"
    execute(
        conn,
        """
        UPDATE kb_documents
        SET parse_status = ?,
            total_pages = ?,
            ocr_pages = ?,
            parse_failed_pages = ?,
            index_status = ?
        WHERE doc_id = ?
        """,
        (
            result.parse_status,
            result.total_pages,
            result.ocr_pages,
            0,
            index_status,
            doc_id,
        ),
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
    file_row = fetch_one(conn, "SELECT file_id, stored_path FROM files WHERE file_id = ?", (file_id,))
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
          total_pages, ocr_pages, parse_failed_pages, quality_score, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
        ),
    )
    _index_document_chunks(conn, doc_id=doc_id, stored_path=file_row["stored_path"], parsed=parsed)
    return doc_id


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
            LEFT JOIN (
              SELECT doc_id, COUNT(1) AS fts_count
              FROM kb_chunks_fts
              GROUP BY doc_id
            ) kf ON kf.doc_id = d.doc_id
            WHERE COALESCE(kc.chunk_count, 0) = 0
               OR COALESCE(kf.fts_count, 0) = 0
            ORDER BY d.created_at ASC
            """,
        )

    reindexed_docs = 0
    for row in rows:
        _index_document_chunks(conn, doc_id=row["doc_id"], stored_path=row["stored_path"])
        reindexed_docs += 1
    return reindexed_docs


def list_kb_documents(conn) -> list[dict]:
    docs = fetch_all(conn, "SELECT * FROM kb_documents ORDER BY created_at DESC")
    bindings = fetch_all(
        conn,
        """
        SELECT skb.doc_id, s.skill_id, s.skill_name, s.skill_code
        FROM skill_kb_bindings skb
        JOIN skills s ON s.skill_id = skb.skill_id
        ORDER BY skb.created_at DESC
        """,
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


def list_retrieval_chunks_for_skills(conn, skill_ids: list[str], *, query: str = "", limit: int = 120) -> list[dict]:
    if limit <= 0:
        return []

    where_clauses = ["skb.binding_scope = 'global'"]
    skill_params: list = []
    if skill_ids:
        placeholders = ",".join("?" for _ in skill_ids)
        where_clauses.append(f"skb.skill_id IN ({placeholders})")
        skill_params.extend(skill_ids)
    where_sql = " OR ".join(where_clauses)

    def _merge_unique(rows: list[dict], merged: dict[str, dict]) -> None:
        for row in rows:
            chunk_id = row.get("chunk_id")
            if not chunk_id or chunk_id in merged:
                continue
            merged[chunk_id] = row

    merged: dict[str, dict] = {}

    lexical_limit = min(max(limit, 200), 2000)
    recency_limit = min(max(limit * 2, 300), 4000)

    fts = _fts_query(query)
    if fts:
        try:
            lexical_rows = fetch_all(
                conn,
                f"""
                SELECT DISTINCT
                  kc.kb_chunk_id AS chunk_id,
                  kc.page_no,
                  kc.paragraph_id,
                  kc.chunk_text AS text,
                  d.doc_id,
                  d.doc_title,
                  COALESCE(d.version_label, 'uploaded') AS doc_version
                FROM kb_chunks_fts
                JOIN kb_chunks kc ON kc.kb_chunk_id = kb_chunks_fts.kb_chunk_id
                JOIN kb_documents d ON d.doc_id = kc.doc_id
                JOIN skill_kb_bindings skb ON skb.doc_id = d.doc_id
                WHERE ({where_sql}) AND kb_chunks_fts MATCH ?
                ORDER BY bm25(kb_chunks_fts)
                LIMIT ?
                """,
                tuple([*skill_params, fts, lexical_limit]),
            )
            _merge_unique(lexical_rows, merged)
        except Exception:
            pass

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
          COALESCE(d.version_label, 'uploaded') AS doc_version
        FROM kb_chunks kc
        JOIN kb_documents d ON d.doc_id = kc.doc_id
        JOIN skill_kb_bindings skb ON skb.doc_id = d.doc_id
        WHERE ({where_sql})
        ORDER BY d.created_at DESC, kc.chunk_order ASC
        LIMIT ?
        """,
        tuple([*skill_params, recency_limit]),
    )
    _merge_unique(recency_rows, merged)

    return list(merged.values())[:limit]


def bind_docs_to_skill(conn, skill_id: str, document_ids: list[str], binding_scope: str) -> int:
    if not fetch_one(conn, "SELECT skill_id FROM skills WHERE skill_id = ?", (skill_id,)):
        raise ValueError("skill not found")

    inserted = 0
    for doc_id in document_ids:
        if not fetch_one(conn, "SELECT doc_id FROM kb_documents WHERE doc_id = ?", (doc_id,)):
            raise ValueError(f"doc_id not found: {doc_id}")

        try:
            execute(
                conn,
                """
                INSERT INTO skill_kb_bindings(binding_id, skill_id, doc_id, binding_scope, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (str(uuid.uuid4()), skill_id, doc_id, binding_scope, utc_now_iso()),
            )
            inserted += 1
        except Exception:
            continue

    return inserted
