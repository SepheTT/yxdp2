from __future__ import annotations

from app.services.document_figure_text_access import exclude_figure_text_sql

from typing import Any, Dict, Optional

from app.core.database import fetch_all, fetch_one
from app.services.library_access_service import check_user_can_read_doc
from app.services.document_version_scope_service import active_version_predicate

from .models import BoundSource, BoundSourceDoc, SourceSpec


def _load_doc_row(conn, doc_id: str) -> Optional[Dict[str, Any]]:
    return fetch_one(
        conn,
        """
        SELECT d.doc_id, d.doc_title, d.doc_type, d.parse_status, d.visibility_scope,
               d.kb_tier, d.department_id, f.inline_context
          FROM kb_documents d
          LEFT JOIN files f ON f.file_id = d.source_file_id
         WHERE d.doc_id = %s
        """,
        (doc_id,),
    )


def _load_reference_excerpt(conn, doc_id: str, inline_context: Optional[str], *, max_chars: int) -> str:
    active = active_version_predicate(alias="kc") + " AND " + exclude_figure_text_sql("kc.source_ref_json")
    chunks = fetch_all(
        conn,
        # D14/D18: sample the active parse/projection pair only.
        f"SELECT kc.chunk_text FROM kb_chunks kc WHERE kc.doc_id = %s"
        f" AND {active} ORDER BY kc.chunk_order LIMIT 6",
        (doc_id,),
    )
    text = "\n\n".join(str(row.get("chunk_text") or "").strip() for row in chunks if str(row.get("chunk_text") or "").strip())
    if not text:
        text = str(inline_context or "").strip()
    return text[:max_chars].strip()


def _ensure_production_source_allowed(row: dict[str, Any]) -> None:
    kb_tier = row.get("kb_tier")
    visibility_scope = row.get("visibility_scope")

    if kb_tier == "personal":
        raise ValueError("source_doc_not_allowed_as_production")
    if kb_tier is None and visibility_scope == "user":
        raise ValueError("source_doc_not_allowed_as_production")


def bind(
    conn,
    source: SourceSpec,
    *,
    user_id: str = "system",
    is_admin: bool = False,
    max_excerpt_chars: int = 4000,
) -> BoundSource:
    if source.type == "clinical_experience":
        if source.doc_ids:
            raise ValueError("clinical_experience_doc_ids_must_be_empty")
        return BoundSource(
            type=source.type,
            doc_ids=[],
            docs=[],
            mode="clinical_experience",
            combined_reference_excerpt="",
        )

    if not source.doc_ids:
        raise ValueError("source_doc_ids_required")

    docs: list[BoundSourceDoc] = []
    combined_parts: list[str] = []
    for doc_id in source.doc_ids:
        row = _load_doc_row(conn, doc_id)
        if not row:
            raise ValueError("source_doc_not_found")
        if not check_user_can_read_doc(conn, user_id=user_id, is_admin=is_admin, doc_id=doc_id):
            raise ValueError("source_doc_not_accessible")
        if str(row.get("parse_status") or "") != "success":
            raise ValueError("source_doc_not_ready")

        _ensure_production_source_allowed(row)
        excerpt = _load_reference_excerpt(
            conn,
            doc_id,
            row.get("inline_context"),
            max_chars=max_excerpt_chars,
        )
        docs.append(
            BoundSourceDoc(
                doc_id=row["doc_id"],
                doc_title=row["doc_title"],
                doc_type=row["doc_type"],
                parse_status=row["parse_status"],
                visibility_scope=row.get("visibility_scope"),
                kb_tier=row.get("kb_tier"),
                department_id=row.get("department_id"),
                reference_excerpt=excerpt,
            )
        )
        if excerpt:
            combined_parts.append(f"[{row['doc_title']}]\n{excerpt}")

    return BoundSource(
        type=source.type,
        doc_ids=list(source.doc_ids),
        docs=docs,
        mode="production_source",
        combined_reference_excerpt="\n\n".join(combined_parts).strip(),
    )


__all__ = ["bind"]
