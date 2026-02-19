from __future__ import annotations

import uuid
from typing import Optional

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso


def create_kb_document(
    conn,
    *,
    file_id: str,
    doc_title: str,
    doc_type: str,
    version_label: Optional[str],
    effective_date: Optional[str],
) -> str:
    if not fetch_one(conn, "SELECT file_id FROM files WHERE file_id = ?", (file_id,)):
        raise ValueError("file_id not found")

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
            "success",
            "success",
            1,
            0,
            0,
            0.9,
            utc_now_iso(),
        ),
    )
    return doc_id


def list_kb_documents(conn) -> list[dict]:
    return fetch_all(conn, "SELECT * FROM kb_documents ORDER BY created_at DESC")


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
