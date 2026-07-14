from __future__ import annotations

import hashlib
import json
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.retrieval.pg_fts import (
    delete_retrieval_chunks_by_doc,
    get_retrieval_chunks_table,
    upsert_retrieval_chunks,
)
from app.retrieval.vector_qdrant import (
    distilled_embedding_identity,
    distilled_vector_health,
    upsert_distilled_semantic_chunks,
)
from app.services.document_distillation_lifecycle_service import (
    current_version,
    get_document,
    get_version,
    projected_kb_doc_id,
)
from app.services.kb_service import _replace_kb_chunk_rows
from app.services.knowledge_item_service import build_approved_source_grounding_candidates
from app.skills_runtime.structured_asset_provenance import quote_hash as source_quote_hash


def _sha256(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _canonical_hash(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return _sha256(encoded)


def projected_chunk_id(version_id: str, item_id: str, source_ref: dict[str, Any]) -> str:
    identity = {
        "doc_id": str(source_ref.get("doc_id") or ""),
        "source_chunk_id": str(source_ref.get("source_chunk_id") or ""),
        "paragraph_id": str(source_ref.get("paragraph_id") or ""),
        "quote_hash": str(source_ref.get("quote_hash") or ""),
        "owner_type": str(source_ref.get("owner_type") or ""),
        "owner_id": str(source_ref.get("owner_id") or ""),
    }
    seed = f"{version_id}|{item_id}|{_canonical_hash(identity)}"
    return "distilled_kb_chunk_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]


def _projection_hash(chunks: list[dict[str, Any]]) -> str:
    rows = [
        {
            "chunk_id": str(chunk["chunk_id"]),
            "page_no": chunk.get("page_no"),
            "paragraph_id": str(chunk.get("paragraph_id") or ""),
            "text_hash": _sha256(str(chunk.get("text") or "")),
        }
        for chunk in chunks
    ]
    return _canonical_hash(rows)


def _existing_projection_hash(conn: Any, doc_id: str) -> tuple[str, int]:
    rows = fetch_all(
        conn,
        "SELECT kb_chunk_id AS chunk_id,page_no,paragraph_id,chunk_text AS text FROM kb_chunks WHERE doc_id=%s ORDER BY chunk_order,kb_chunk_id",
        (doc_id,),
    )
    return _projection_hash(rows), len(rows)


def _build_projection_chunks(
    *,
    version: dict[str, Any],
    candidates: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    chunks: list[dict[str, Any]] = []
    item_ids: set[str] = set()
    for candidate in sorted(candidates, key=lambda item: str(item.get("item_id") or "")):
        item_id = str(candidate.get("item_id") or "").strip()
        claim = str(candidate.get("claim_text") or "").strip()
        if not item_id or not claim:
            continue
        refs = [ref for ref in candidate.get("source_refs") or [] if isinstance(ref, dict)]
        refs.sort(key=lambda ref: _canonical_hash(ref))
        for ref in refs:
            quote = str(ref.get("quote_text") or "").strip()
            quote_hash = str(ref.get("quote_hash") or "").strip()
            if not quote or source_quote_hash(quote) != quote_hash:
                raise ValueError("distilled_skill_projection_quote_hash_mismatch")
            chunk_id = projected_chunk_id(str(version["version_id"]), item_id, ref)
            paragraph_id = str(ref.get("paragraph_id") or ref.get("source_chunk_id") or "").strip() or None
            text = f"{claim}\n\n来源摘录：{quote}"
            if len(text) > 6000:
                raise ValueError("distilled_skill_projection_chunk_too_long")
            chunks.append(
                {
                    "chunk_id": chunk_id,
                    "page_no": ref.get("page_no"),
                    "paragraph_id": paragraph_id,
                    "text": text,
                    "item_id": item_id,
                    "source_chunk_id": str(ref.get("source_chunk_id") or ""),
                    "quote_hash": quote_hash,
                }
            )
            item_ids.add(item_id)
    chunks.sort(key=lambda chunk: str(chunk["chunk_id"]))
    return chunks, len(item_ids)


def _upsert_projection_document(
    conn: Any,
    *,
    doc_id: str,
    title: str,
    version_label: str,
    owner_user_id: str,
    total_pages: int,
    index_status: str,
    searchable: bool,
    error_code: str | None,
) -> None:
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO kb_documents(
          doc_id,doc_title,doc_type,version_label,effective_date,source_file_id,
          upload_status,parse_status,index_status,total_pages,ocr_pages,parse_failed_pages,
          quality_score,created_at,visibility_scope,owner_user_id,source_channel,is_searchable,
          last_index_error_text,status_updated_at,kb_tier
        ) VALUES(%s,%s,'distilled_knowledge',%s,NULL,NULL,'projected','success',%s,%s,0,0,1.0,%s,
          'user',%s,'distillation',%s,%s,NOW(),'personal')
        ON CONFLICT(doc_id) DO UPDATE SET
          doc_title=EXCLUDED.doc_title,
          doc_type=EXCLUDED.doc_type,
          version_label=EXCLUDED.version_label,
          upload_status=EXCLUDED.upload_status,
          parse_status=EXCLUDED.parse_status,
          index_status=EXCLUDED.index_status,
          total_pages=EXCLUDED.total_pages,
          owner_user_id=EXCLUDED.owner_user_id,
          source_channel=EXCLUDED.source_channel,
          is_searchable=EXCLUDED.is_searchable,
          last_index_error_text=EXCLUDED.last_index_error_text,
          status_updated_at=NOW(),
          kb_tier=EXCLUDED.kb_tier
        """,
        (doc_id, title, version_label, index_status, total_pages, now, owner_user_id, searchable, error_code),
    )


def _semantic_projection_result(
    *,
    report: dict[str, Any],
    doc_id: str,
    chunks: list[dict[str, Any]],
    semantic_payload: list[dict[str, Any]],
    already_applied: bool,
) -> dict[str, Any]:
    health = distilled_vector_health(doc_id, expected_count=len(chunks))
    if health["semantic_ready"]:
        return {
            **report,
            **health,
            "status": "searchable",
            "dry_run": False,
            "already_applied": already_applied,
            "writes_qdrant": False,
        }

    try:
        outcome = upsert_distilled_semantic_chunks(semantic_payload)
    except Exception:  # Qdrant/embedding failure must not invalidate the PG projection.
        outcome = {
            "written_count": 0,
            "semantic_ready": False,
            "embedding_status": "semantic_unavailable",
        }
    refreshed = distilled_vector_health(doc_id, expected_count=len(chunks))
    semantic_ready = bool(outcome.get("semantic_ready")) and bool(refreshed.get("semantic_ready"))
    outcome_status = str(outcome.get("embedding_status") or "semantic_unavailable")
    embedding_status = (
        str(refreshed.get("embedding_status") or "vectors_unavailable")
        if outcome_status == "remote_ok" and not semantic_ready
        else outcome_status
    )
    return {
        **report,
        **refreshed,
        "status": "searchable",
        "dry_run": False,
        "already_applied": already_applied and int(outcome.get("written_count") or 0) == 0,
        "writes_qdrant": int(outcome.get("written_count") or 0) > 0,
        "semantic_ready": semantic_ready,
        "retrieval_mode": "hybrid" if semantic_ready else "lexical_only",
        "embedding_status": embedding_status,
        "error_code": None if semantic_ready else f"semantic_{embedding_status}",
    }


def project_current_version_to_skill_kb(
    conn: Any,
    *,
    document_id: str,
    version_id: str,
    apply: bool = False,
) -> dict[str, Any]:
    document = get_document(conn, document_id, lock=apply)
    version = get_version(conn, document_id, version_id, lock=apply)
    current = current_version(conn, document_id, require_consumable=True)
    if current["version_id"] != version_id or version["lifecycle_status"] != "current":
        raise ValueError("distilled_skill_projection_requires_current_version")

    candidates = build_approved_source_grounding_candidates(conn, version["collection_id"], limit=100000)
    chunks, item_count = _build_projection_chunks(version=version, candidates=candidates)
    if not chunks:
        raise ValueError("distilled_skill_projection_no_consumable_items")

    doc_id = projected_kb_doc_id(version_id)
    version_label = f"蒸馏 v{int(version['version_number'])}"
    projection_hash = _projection_hash(chunks)
    total_pages = max((int(chunk.get("page_no") or 0) for chunk in chunks), default=0)
    report = {
        "document_id": document_id,
        "version_id": version_id,
        "projected_kb_doc_id": doc_id,
        "projection_hash": projection_hash,
        "item_count": item_count,
        "chunk_count": len(chunks),
        "writes_db": bool(apply),
        "writes_qdrant": False,
        "embedding_identity_hash": distilled_embedding_identity(),
    }
    if not apply:
        health = distilled_vector_health(doc_id, expected_count=len(chunks))
        return {
            **report,
            **health,
            "status": "ready",
            "dry_run": True,
            "already_applied": False,
        }

    existing = fetch_one(conn, "SELECT * FROM kb_documents WHERE doc_id=%s FOR UPDATE", (doc_id,))
    if existing and str(existing.get("source_channel") or "") != "distillation":
        raise ValueError("distilled_skill_projection_identity_conflict")
    if existing and existing.get("index_status") == "success" and bool(existing.get("is_searchable")):
        existing_hash, existing_count = _existing_projection_hash(conn, doc_id)
        table_name = get_retrieval_chunks_table()
        retrieval_count = int((fetch_one(conn, f"SELECT COUNT(*) AS n FROM {table_name} WHERE doc_id=%s AND source_scope='kb' AND is_searchable=TRUE", (doc_id,)) or {}).get("n") or 0)
        if existing_hash == projection_hash and existing_count == len(chunks) and retrieval_count == len(chunks):
            semantic_payload = [
                {
                    **chunk,
                    "source_scope": "kb",
                    "doc_id": doc_id,
                    "doc_title": str(document["title"]),
                    "doc_version": version_label,
                    "lifecycle_status": "active",
                    "is_searchable": True,
                }
                for chunk in chunks
            ]
            return _semantic_projection_result(
                report=report,
                doc_id=doc_id,
                chunks=chunks,
                semantic_payload=semantic_payload,
                already_applied=True,
            )
        _upsert_projection_document(
            conn,
            doc_id=doc_id,
            title=str(document["title"]),
            version_label=version_label,
            owner_user_id=str(document["owner_user_id"]),
            total_pages=total_pages,
            index_status="failed",
            searchable=False,
            error_code="projection_drift",
        )
        execute(conn, f"UPDATE {table_name} SET is_searchable=FALSE,updated_at=NOW() WHERE doc_id=%s AND source_scope='kb'", (doc_id,))
        return {**report, "status": "failed", "dry_run": False, "already_applied": False, "error_code": "projection_drift"}

    execute(conn, "SAVEPOINT distilled_skill_projection")
    try:
        _upsert_projection_document(
            conn,
            doc_id=doc_id,
            title=str(document["title"]),
            version_label=version_label,
            owner_user_id=str(document["owner_user_id"]),
            total_pages=total_pages,
            index_status="running",
            searchable=False,
            error_code=None,
        )
        _replace_kb_chunk_rows(
            conn,
            doc_id=doc_id,
            doc_title=str(document["title"]),
            doc_version=version_label,
            chunks=chunks,
            visibility_scope="user",
            owner_user_id=str(document["owner_user_id"]),
            skip_remote_index=True,
        )
        delete_retrieval_chunks_by_doc(doc_id, conn=conn)
        retrieval_payload = [
            {
                **chunk,
                "chunk_id": chunk["chunk_id"],
                "source_scope": "kb",
                "doc_id": doc_id,
                "doc_title": str(document["title"]),
                "doc_version": version_label,
                "page_no": chunk.get("page_no"),
                "paragraph_id": chunk.get("paragraph_id"),
                "text": chunk["text"],
                "visibility_scope": "user",
                "owner_user_id": str(document["owner_user_id"]),
                "lifecycle_status": "active",
                "is_searchable": True,
            }
            for chunk in chunks
        ]
        indexed_count = upsert_retrieval_chunks(retrieval_payload, raise_on_error=True, conn=conn)
        if indexed_count != len(chunks):
            raise RuntimeError("distilled_skill_projection_row_count_mismatch")
        _upsert_projection_document(
            conn,
            doc_id=doc_id,
            title=str(document["title"]),
            version_label=version_label,
            owner_user_id=str(document["owner_user_id"]),
            total_pages=total_pages,
            index_status="success",
            searchable=True,
            error_code=None,
        )
        execute(conn, "RELEASE SAVEPOINT distilled_skill_projection")
    except Exception:  # noqa: BLE001 - convert partial indexing into a persisted fail-closed state
        execute(conn, "ROLLBACK TO SAVEPOINT distilled_skill_projection")
        _upsert_projection_document(
            conn,
            doc_id=doc_id,
            title=str(document["title"]),
            version_label=version_label,
            owner_user_id=str(document["owner_user_id"]),
            total_pages=total_pages,
            index_status="failed",
            searchable=False,
            error_code="projection_failed",
        )
        table_name = get_retrieval_chunks_table()
        execute(conn, f"UPDATE {table_name} SET is_searchable=FALSE,updated_at=NOW() WHERE doc_id=%s AND source_scope='kb'", (doc_id,))
        return {
            **report,
            "status": "failed",
            "retrieval_mode": "lexical_only",
            "semantic_ready": False,
            "dry_run": False,
            "already_applied": False,
            "error_code": "projection_failed",
        }
    return _semantic_projection_result(
        report=report,
        doc_id=doc_id,
        chunks=chunks,
        semantic_payload=retrieval_payload,
        already_applied=False,
    )
