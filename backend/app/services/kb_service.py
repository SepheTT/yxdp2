from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Optional

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso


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
            "success",
            total_pages,
            ocr_pages,
            0,
            0.9,
            utc_now_iso(),
        ),
    )
    return doc_id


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
