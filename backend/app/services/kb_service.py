from __future__ import annotations

import html
import re
import uuid
import zipfile
from pathlib import Path
from typing import Optional

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.parsing.chunker import chunk_text
from app.parsing.docling_parser import parse_pdf_to_text


def _estimate_pdf_stats(stored_path: str) -> tuple[int, int, str]:
    """
    Phase 1 approximation:
    - total_pages: inferred by counting PDF page objects.
    - ocr_pages: if no text operators are found, treat all pages as OCR pages.
    """
    path = Path(stored_path)
    if not path.exists():
        return 1, 0, "success_placeholder"

    if path.suffix.lower() != ".pdf":
        return 1, 0, "success_placeholder"

    try:
        raw = path.read_bytes()
    except OSError:
        return 1, 0, "success_placeholder"

    page_matches = re.findall(rb"/Type\s*/Page(?!s)", raw)
    total_pages = len(page_matches) if page_matches else 1

    text_ops = raw.count(b"BT") + raw.count(b"Tj") + raw.count(b"TJ")
    has_text_layer = text_ops > 0
    ocr_pages = 0 if has_text_layer else total_pages
    return total_pages, ocr_pages, "success_approx"


def _extract_docx_text(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as zf:
            xml = zf.read("word/document.xml").decode("utf-8", errors="ignore")
    except Exception:
        return ""
    words = re.findall(r"<w:t[^>]*>(.*?)</w:t>", xml)
    if not words:
        return ""
    return html.unescape(" ".join(words)).strip()


def _extract_text_for_index(stored_path: str) -> str:
    path = Path(stored_path)
    if not path.exists():
        return ""

    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return parse_pdf_to_text(path)
    if suffix == ".docx":
        text = _extract_docx_text(path)
        if text:
            return text

    raw = path.read_bytes()
    return raw.decode("utf-8", errors="ignore").strip()


def _index_document_chunks(conn, *, doc_id: str, stored_path: str) -> int:
    try:
        text = _extract_text_for_index(stored_path)
        chunks = chunk_text(text, chunk_size=700, overlap=100)
    except Exception:
        execute(conn, "DELETE FROM kb_chunks WHERE doc_id = ?", (doc_id,))
        execute(conn, "UPDATE kb_documents SET index_status = ? WHERE doc_id = ?", ("failed", doc_id))
        return 0

    execute(conn, "DELETE FROM kb_chunks WHERE doc_id = ?", (doc_id,))
    for idx, chunk in enumerate(chunks):
        execute(
            conn,
            """
            INSERT INTO kb_chunks(
              kb_chunk_id, doc_id, chunk_order, page_no, paragraph_id, chunk_text, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"{doc_id}::kb::{idx}",
                doc_id,
                idx,
                chunk.get("page_no"),
                chunk.get("paragraph_id"),
                chunk.get("text", ""),
                utc_now_iso(),
            ),
        )

    index_status = "success" if chunks else "failed"
    execute(conn, "UPDATE kb_documents SET index_status = ? WHERE doc_id = ?", (index_status, doc_id))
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

    total_pages, ocr_pages, parse_status = _estimate_pdf_stats(file_row["stored_path"])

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
            parse_status,
            "pending",
            total_pages,
            ocr_pages,
            0,
            0.9,
            utc_now_iso(),
        ),
    )
    _index_document_chunks(conn, doc_id=doc_id, stored_path=file_row["stored_path"])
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
            WHERE COALESCE(kc.chunk_count, 0) = 0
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
    params: list = []
    if skill_ids:
        placeholders = ",".join("?" for _ in skill_ids)
        where_clauses.append(f"skb.skill_id IN ({placeholders})")
        params.extend(skill_ids)

    where_sql = " OR ".join(where_clauses)
    normalized_query = (query or "").strip().lower()
    keyword_like = f"%{normalized_query[:80]}%"
    params = [normalized_query, keyword_like, *params, limit]

    return fetch_all(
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
          CASE
            WHEN ? <> '' AND lower(kc.chunk_text) LIKE ? THEN 1
            ELSE 0
          END AS keyword_hit
        FROM kb_chunks kc
        JOIN kb_documents d ON d.doc_id = kc.doc_id
        JOIN skill_kb_bindings skb ON skb.doc_id = d.doc_id
        WHERE {where_sql}
        ORDER BY keyword_hit DESC, d.created_at DESC, kc.chunk_order ASC
        LIMIT ?
        """,
        tuple(params),
    )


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
