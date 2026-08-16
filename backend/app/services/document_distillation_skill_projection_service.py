from __future__ import annotations

import hashlib
import json
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, loads_json, utc_now_iso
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
        "table_id": str(source_ref.get("table_id") or ""),
        "row_id": str(source_ref.get("row_id") or ""),
        "cell_ids": sorted(str(value) for value in source_ref.get("cell_ids") or []),
    }
    seed = f"{version_id}|{item_id}|{_canonical_hash(identity)}"
    return "distilled_kb_chunk_" + hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]


def projection_asset_id(kb_chunk_id: str) -> str:
    return "projection_asset_" + hashlib.sha256(str(kb_chunk_id).encode("utf-8")).hexdigest()[:32]


def _projection_hash(chunks: list[dict[str, Any]]) -> str:
    return _canonical_hash(
        [
            {
                "chunk_id": str(chunk["chunk_id"]),
                "page_no": chunk.get("page_no"),
                "paragraph_id": str(chunk.get("paragraph_id") or ""),
                "projection_kind": str(chunk.get("projection_kind") or "paragraph"),
                "text_hash": _sha256(str(chunk.get("text") or "")),
            }
            for chunk in chunks
        ]
    )


def _approved_derived_lifecycle(version: dict[str, Any]) -> tuple[str, str]:
    """Return the immutable identity of one approved derived projection."""
    identity = str(version.get("version_id") or "").strip()
    content_hash = str(version.get("collection_content_hash") or "").strip()
    if not identity or not content_hash:
        raise ValueError("distilled_skill_projection_lifecycle_identity_missing")
    return identity, content_hash


def _existing_projection_hash(conn: Any, doc_id: str) -> tuple[str, int]:
    rows = fetch_all(
        conn,
        # Derived (approved-distillation) KB: not a canonical source projection,
        # so its rows are the `parse_run_id IS NULL` ones (D7/D14).
        "SELECT kb_chunk_id AS chunk_id,page_no,paragraph_id,chunk_text AS text FROM kb_chunks"
        " WHERE doc_id=%s AND parse_run_id IS NULL ORDER BY chunk_order,kb_chunk_id",
        (doc_id,),
    )
    for row in rows:
        paragraph_id = str(row.get("paragraph_id") or "")
        row["projection_kind"] = (
            "table_index"
            if paragraph_id.startswith("table:") and paragraph_id.endswith(":index")
            else "table_row"
            if paragraph_id.startswith("table:")
            else "paragraph"
        )
    return _projection_hash(rows), len(rows)


def _load_table_records(conn: Any, parse_run_id: str | None) -> dict[str, dict[str, Any]]:
    if not parse_run_id:
        return {}
    rows = fetch_all(
        conn,
        """SELECT table_id,page_no,page_numbers_json,caption_json,footnote_json,header_rows_json,
                  structure_status,table_asset_hash
           FROM document_tables WHERE parse_run_id=%s""",
        (parse_run_id,),
    )
    return {
        str(row["table_id"]): {
            **row,
            "page_numbers": loads_json(row.get("page_numbers_json"), []),
            "caption": loads_json(row.get("caption_json"), []),
            "footnote": loads_json(row.get("footnote_json"), []),
            "header_rows": loads_json(row.get("header_rows_json"), []),
        }
        for row in rows
    }


def _flat_text(value: Any) -> str:
    if isinstance(value, dict):
        return " ".join(_flat_text(item) for item in value.values()).strip()
    if isinstance(value, list):
        return " ".join(_flat_text(item) for item in value).strip()
    return str(value or "").strip()


def _is_table_ref(ref: dict[str, Any]) -> bool:
    return bool(
        str(ref.get("table_id") or "").strip()
        and (
            str(ref.get("source_type") or "").startswith("document_table")
            or ref.get("row_id")
            or ref.get("cell_ids")
            or ref.get("footnote_id")
        )
    )


def _build_projection_chunks(
    *,
    version: dict[str, Any],
    candidates: list[dict[str, Any]],
    tables: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    table_rows = tables or {}
    chunks: list[dict[str, Any]] = []
    item_ids: set[str] = set()
    referenced_tables: dict[str, dict[str, Any]] = {}
    for candidate in sorted(candidates, key=lambda item: str(item.get("item_id") or "")):
        item_id = str(candidate.get("item_id") or "").strip()
        claim = str(candidate.get("claim_text") or "").strip()
        if not item_id or not claim:
            continue
        refs = [ref for ref in candidate.get("source_refs") or [] if isinstance(ref, dict)]
        refs.sort(key=_canonical_hash)
        for ref in refs:
            quote = str(ref.get("quote_text") or "").strip()
            quote_hash = str(ref.get("quote_hash") or "").strip()
            if not quote or source_quote_hash(quote) != quote_hash:
                raise ValueError("distilled_skill_projection_quote_hash_mismatch")
            table_id = str(ref.get("table_id") or "").strip()
            projection_kind = "table_row" if _is_table_ref(ref) else "paragraph"
            table = table_rows.get(table_id, {}) if projection_kind == "table_row" else {}
            if projection_kind == "table_row" and not table:
                raise ValueError("distilled_skill_projection_table_ref_unmapped")
            parts = [claim]
            if table:
                caption = _flat_text(table.get("caption"))
                headers = _flat_text(table.get("header_rows"))
                if caption:
                    parts.append(f"表题：{caption}")
                if headers:
                    parts.append(f"表头：{headers}")
                parts.append(f"表格行证据：{quote}")
                if ref.get("footnote_id"):
                    parts.append(f"脚注证据：{quote}")
                referenced = referenced_tables.setdefault(table_id, {"item_ids": set(), "source_refs": []})
                referenced["item_ids"].add(item_id)
                referenced["source_refs"].append(ref)
            else:
                parts.append(f"来源摘录：{quote}")
            text = "\n\n".join(part for part in parts if part)
            if len(text) > 6000:
                raise ValueError("distilled_skill_projection_chunk_too_long")
            chunks.append(
                {
                    "chunk_id": projected_chunk_id(str(version["version_id"]), item_id, ref),
                    "page_no": ref.get("page_no"),
                    "paragraph_id": (
                        f"table:{table_id}:{str(ref.get('row_id') or ref.get('source_chunk_id') or '')}"
                        if table
                        else str(ref.get("paragraph_id") or ref.get("source_chunk_id") or "").strip() or None
                    ),
                    "text": text,
                    "item_id": item_id,
                    "source_chunk_id": str(ref.get("source_chunk_id") or ""),
                    "quote_hash": quote_hash,
                    "projection_kind": projection_kind,
                    "source_type": "table" if table else "paragraph",
                    "table_id": table_id or None,
                    "source_refs": [ref],
                }
            )
            item_ids.add(item_id)

    for table_id, mapping in sorted(referenced_tables.items()):
        table = table_rows[table_id]
        item_id_list = sorted(mapping["item_ids"])
        refs = sorted(mapping["source_refs"], key=_canonical_hash)
        synthetic_ref = {
            "doc_id": str(refs[0].get("doc_id") or ""),
            "source_chunk_id": f"table-index:{table_id}",
            "paragraph_id": f"table:{table_id}:index",
            "owner_type": "table_index",
            "owner_id": table_id,
            "table_id": table_id,
            "quote_hash": str(table.get("table_asset_hash") or ""),
        }
        claims = sorted(
            {
                str(candidate.get("claim_text") or "").strip()
                for candidate in candidates
                if str(candidate.get("item_id") or "") in mapping["item_ids"]
            }
        )
        text_parts = [
            _flat_text(table.get("caption")) or f"结构化表格 {table_id}",
            f"表头：{_flat_text(table.get('header_rows'))}" if _flat_text(table.get("header_rows")) else "",
            "相关已审核知识：" + "；".join(claims),
        ]
        chunks.append(
            {
                "chunk_id": projected_chunk_id(str(version["version_id"]), "table-index:" + table_id, synthetic_ref),
                "page_no": table.get("page_no"),
                "paragraph_id": f"table:{table_id}:index",
                "text": "\n\n".join(value for value in text_parts if value),
                "item_id": ",".join(item_id_list),
                "source_chunk_id": f"table-index:{table_id}",
                "quote_hash": str(table.get("table_asset_hash") or ""),
                "projection_kind": "table_index",
                "source_type": "table",
                "table_id": table_id,
                "source_refs": refs,
            }
        )
    chunks.sort(key=lambda chunk: str(chunk["chunk_id"]))
    return chunks, len(item_ids)


def _upsert_projection_document(
    conn: Any,
    *,
    doc_id: str,
    title: str,
    version_label: str,
    owner_user_id: str,
    visibility_scope: str,
    kb_tier: str,
    total_pages: int,
    index_status: str,
    searchable: bool,
    error_code: str | None,
    lifecycle_identity: str,
    lifecycle_hash: str,
) -> None:
    now = utc_now_iso()
    execute(
        conn,
        """INSERT INTO kb_documents(
          doc_id,doc_title,doc_type,version_label,effective_date,source_file_id,
          upload_status,parse_status,index_status,total_pages,ocr_pages,parse_failed_pages,
          quality_score,created_at,visibility_scope,owner_user_id,source_channel,is_searchable,
          last_index_error_text,status_updated_at,kb_tier,retrieval_tier,lifecycle_identity,lifecycle_hash
        ) VALUES(%s,%s,'distilled_knowledge',%s,NULL,NULL,'projected','success',%s,%s,0,0,1.0,%s,
          %s,%s,'distillation',%s,%s,NOW(),%s,'approved_derived',%s,%s)
        ON CONFLICT(doc_id) DO UPDATE SET
          doc_title=EXCLUDED.doc_title,doc_type=EXCLUDED.doc_type,version_label=EXCLUDED.version_label,
          upload_status=EXCLUDED.upload_status,parse_status=EXCLUDED.parse_status,index_status=EXCLUDED.index_status,
          total_pages=EXCLUDED.total_pages,visibility_scope=EXCLUDED.visibility_scope,
          owner_user_id=EXCLUDED.owner_user_id,source_channel=EXCLUDED.source_channel,
          is_searchable=EXCLUDED.is_searchable,last_index_error_text=EXCLUDED.last_index_error_text,
          status_updated_at=NOW(),kb_tier=EXCLUDED.kb_tier,
          retrieval_tier=EXCLUDED.retrieval_tier,lifecycle_identity=EXCLUDED.lifecycle_identity,
          lifecycle_hash=EXCLUDED.lifecycle_hash""",
        (
            doc_id,
            title,
            version_label,
            index_status,
            total_pages,
            now,
            visibility_scope,
            owner_user_id,
            searchable,
            error_code,
            kb_tier,
            lifecycle_identity,
            lifecycle_hash,
        ),
    )


def _replace_projection_assets(
    conn: Any,
    *,
    version: dict[str, Any],
    chunks: list[dict[str, Any]],
) -> int:
    parse_run_id = str(version.get("parse_run_id") or "").strip()
    execute(conn, "DELETE FROM document_projection_assets WHERE version_id=%s", (version["version_id"],))
    if not parse_run_id:
        return 0
    now = utc_now_iso()
    for chunk in chunks:
        metadata = {
            "kb_chunk_id": chunk["chunk_id"],
            "projection_kind": chunk.get("projection_kind"),
            "item_id": chunk.get("item_id"),
            "source_refs": chunk.get("source_refs") or [],
            "document_ir_locator": {
                "parse_run_id": parse_run_id,
                "table_id": chunk.get("table_id"),
            },
        }
        execute(
            conn,
            """INSERT INTO document_projection_assets(
                 projection_asset_id,parse_run_id,version_id,collection_id,table_id,asset_kind,
                 asset_hash,artifact_path,metadata_json,created_at
               ) VALUES(%s,%s,%s,%s,%s,%s,%s,NULL,%s,%s)""",
            (
                projection_asset_id(str(chunk["chunk_id"])),
                parse_run_id,
                version["version_id"],
                version["collection_id"],
                chunk.get("table_id"),
                str(chunk.get("projection_kind") or "paragraph"),
                _canonical_hash(metadata),
                json.dumps(metadata, ensure_ascii=False, sort_keys=True),
                now,
            ),
        )
    return len(chunks)


def stage_version_projection(
    conn: Any,
    *,
    document: dict[str, Any],
    version: dict[str, Any],
    searchable: bool,
) -> dict[str, Any]:
    candidates = build_approved_source_grounding_candidates(conn, version["collection_id"], limit=100000)
    tables = _load_table_records(conn, str(version.get("parse_run_id") or "") or None)
    chunks, item_count = _build_projection_chunks(version=version, candidates=candidates, tables=tables)
    if not chunks:
        raise ValueError("distilled_skill_projection_no_consumable_items")
    doc_id = projected_kb_doc_id(str(version["version_id"]))
    existing = fetch_one(conn, "SELECT source_channel FROM kb_documents WHERE doc_id=%s FOR UPDATE", (doc_id,))
    if existing and str(existing.get("source_channel") or "") != "distillation":
        raise ValueError("distilled_skill_projection_identity_conflict")
    formal = bool(version.get("parse_run_id"))
    visibility_scope = "system" if formal else "user"
    owner_user_id = "system" if formal else str(document["owner_user_id"])
    kb_tier = "system" if formal else "personal"
    lifecycle_identity, lifecycle_hash = _approved_derived_lifecycle(version)
    version_label = f"蒸馏 v{int(version['version_number'])}"
    total_pages = max((int(chunk.get("page_no") or 0) for chunk in chunks), default=0)
    _upsert_projection_document(
        conn,
        doc_id=doc_id,
        title=str(document["title"]),
        version_label=version_label,
        owner_user_id=owner_user_id,
        visibility_scope=visibility_scope,
        kb_tier=kb_tier,
        total_pages=total_pages,
        index_status="running",
        searchable=False,
        error_code=None,
        lifecycle_identity=lifecycle_identity,
        lifecycle_hash=lifecycle_hash,
    )
    _replace_kb_chunk_rows(
        conn,
        doc_id=doc_id,
        doc_title=str(document["title"]),
        doc_version=version_label,
        chunks=chunks,
        visibility_scope=visibility_scope,
        owner_user_id=owner_user_id,
        skip_remote_index=True,
        retrieval_tier="approved_derived",
        lifecycle_identity=lifecycle_identity,
        lifecycle_hash=lifecycle_hash,
    )
    delete_retrieval_chunks_by_doc(doc_id, conn=conn)
    retrieval_payload = [
        {
            **chunk,
            "source_scope": "kb",
            "doc_id": doc_id,
            "doc_title": str(document["title"]),
            "doc_version": version_label,
            "visibility_scope": visibility_scope,
            "owner_user_id": owner_user_id,
            "lifecycle_status": "active" if searchable else "staged",
            "is_searchable": bool(searchable),
            "retrieval_tier": "approved_derived",
            "lifecycle_identity": lifecycle_identity,
            "lifecycle_hash": lifecycle_hash,
            "evidence_text": chunk.get("text"),
            "evidence_text_hash": _sha256(str(chunk.get("text") or "")),
        }
        for chunk in chunks
    ]
    indexed_count = upsert_retrieval_chunks(retrieval_payload, raise_on_error=True, conn=conn)
    if indexed_count != len(chunks):
        raise RuntimeError("distilled_skill_projection_row_count_mismatch")
    asset_count = _replace_projection_assets(conn, version=version, chunks=chunks)
    expected_asset_count = len(chunks) if formal else 0
    if asset_count != expected_asset_count:
        raise RuntimeError("distilled_skill_projection_asset_count_mismatch")
    _upsert_projection_document(
        conn,
        doc_id=doc_id,
        title=str(document["title"]),
        version_label=version_label,
        owner_user_id=owner_user_id,
        visibility_scope=visibility_scope,
        kb_tier=kb_tier,
        total_pages=total_pages,
        index_status="success",
        searchable=searchable,
        error_code=None,
        lifecycle_identity=lifecycle_identity,
        lifecycle_hash=lifecycle_hash,
    )
    return {
        "document_id": document["document_id"],
        "version_id": version["version_id"],
        "projected_kb_doc_id": doc_id,
        "projection_hash": _projection_hash(chunks),
        "item_count": item_count,
        "chunk_count": len(chunks),
        "asset_count": asset_count,
        "table_chunk_count": sum(1 for chunk in chunks if chunk.get("source_type") == "table"),
        "writes_db": True,
        "writes_qdrant": False,
        "embedding_identity_hash": distilled_embedding_identity(),
        "_semantic_payload": [{**row, "lifecycle_status": "active", "is_searchable": True} for row in retrieval_payload],
    }


def public_projection_result(result: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in result.items() if not key.startswith("_")}


def finalize_deferred_semantic_projection(result: dict[str, Any]) -> dict[str, Any]:
    public = public_projection_result(result)
    payload = list(result.get("_semantic_payload") or [])
    doc_id = str(public.get("projected_kb_doc_id") or "")
    expected = int(public.get("chunk_count") or len(payload))
    health = distilled_vector_health(doc_id, expected_count=expected)
    if health.get("semantic_ready"):
        return {**public, **health, "status": "searchable", "writes_qdrant": False}
    try:
        outcome = upsert_distilled_semantic_chunks(payload)
    except Exception:
        outcome = {"written_count": 0, "semantic_ready": False, "embedding_status": "semantic_unavailable"}
    refreshed = distilled_vector_health(doc_id, expected_count=expected)
    semantic_ready = bool(outcome.get("semantic_ready")) and bool(refreshed.get("semantic_ready"))
    embedding_status = str(outcome.get("embedding_status") or refreshed.get("embedding_status") or "vectors_unavailable")
    return {
        **public,
        **refreshed,
        "status": "searchable",
        "writes_qdrant": int(outcome.get("written_count") or 0) > 0,
        "already_applied": bool(public.get("already_applied")) and int(outcome.get("written_count") or 0) == 0,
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
    defer_semantic: bool = False,
) -> dict[str, Any]:
    document = get_document(conn, document_id, lock=apply)
    version = get_version(conn, document_id, version_id, lock=apply)
    current = current_version(conn, document_id, require_consumable=True)
    if current["version_id"] != version_id or version["lifecycle_status"] != "current":
        raise ValueError("distilled_skill_projection_requires_current_version")
    candidates = build_approved_source_grounding_candidates(conn, version["collection_id"], limit=100000)
    tables = _load_table_records(conn, str(version.get("parse_run_id") or "") or None)
    chunks, item_count = _build_projection_chunks(version=version, candidates=candidates, tables=tables)
    if not chunks:
        raise ValueError("distilled_skill_projection_no_consumable_items")
    doc_id = projected_kb_doc_id(version_id)
    report = {
        "document_id": document_id,
        "version_id": version_id,
        "projected_kb_doc_id": doc_id,
        "projection_hash": _projection_hash(chunks),
        "item_count": item_count,
        "chunk_count": len(chunks),
        "asset_count": len(chunks) if version.get("parse_run_id") else 0,
        "writes_db": bool(apply),
        "writes_qdrant": False,
        "embedding_identity_hash": distilled_embedding_identity(),
    }
    lifecycle_identity, lifecycle_hash = _approved_derived_lifecycle(version)
    if not apply:
        return {
            **report,
            **distilled_vector_health(doc_id, expected_count=len(chunks)),
            "status": "ready",
            "dry_run": True,
            "already_applied": False,
        }

    existing = fetch_one(
        conn,
        """SELECT index_status,is_searchable,retrieval_tier,lifecycle_identity,lifecycle_hash
             FROM kb_documents WHERE doc_id=%s FOR UPDATE""",
        (doc_id,),
    )
    if existing and existing.get("index_status") == "success" and bool(existing.get("is_searchable")):
        existing_hash, existing_count = _existing_projection_hash(conn, doc_id)
        asset_count = int((fetch_one(conn, "SELECT COUNT(*) AS n FROM document_projection_assets WHERE version_id=%s", (version_id,)) or {}).get("n") or 0)
        expected_assets = len(chunks) if version.get("parse_run_id") else 0
        content_matches = (
            existing_hash == report["projection_hash"]
            and existing_count == len(chunks)
            and asset_count == expected_assets
        )
        identity_matches = (
            str(existing.get("retrieval_tier") or "") == "approved_derived"
            and str(existing.get("lifecycle_identity") or "") == lifecycle_identity
            and str(existing.get("lifecycle_hash") or "") == lifecycle_hash
        )
        if content_matches and identity_matches:
            version_label = f"蒸馏 v{int(version['version_number'])}"
            staged = {
                **report,
                "dry_run": False,
                "already_applied": True,
                "_semantic_payload": [
                    {
                        **chunk,
                        "source_scope": "kb",
                        "doc_id": doc_id,
                        "doc_title": str(document["title"]),
                        "doc_version": version_label,
                        "lifecycle_status": "active",
                        "is_searchable": True,
                        "retrieval_tier": "approved_derived",
                        "lifecycle_identity": lifecycle_identity,
                        "lifecycle_hash": lifecycle_hash,
                        "evidence_text": chunk.get("text"),
                        "evidence_text_hash": _sha256(str(chunk.get("text") or "")),
                    }
                    for chunk in chunks
                ],
            }
            if defer_semantic:
                return staged
            return finalize_deferred_semantic_projection(staged)
        if content_matches and not any(
            str(existing.get(key) or "").strip()
            for key in ("retrieval_tier", "lifecycle_identity", "lifecycle_hash")
        ):
            # Additive rolling-upgrade repair: content and approval assets are
            # already exact, so only the previously absent typed identity may
            # be backfilled. Conflicting non-empty identity values fail below.
            table_name = get_retrieval_chunks_table()
            execute(
                conn,
                """UPDATE kb_documents
                      SET retrieval_tier='approved_derived',lifecycle_identity=%s,lifecycle_hash=%s
                    WHERE doc_id=%s""",
                (lifecycle_identity, lifecycle_hash, doc_id),
            )
            for chunk in chunks:
                chunk_id = str(chunk["chunk_id"])
                evidence_text = str(chunk.get("text") or "")
                evidence_hash = _sha256(evidence_text)
                execute(
                    conn,
                    """UPDATE kb_chunks
                          SET retrieval_tier='approved_derived',lifecycle_identity=%s,lifecycle_hash=%s,
                              evidence_text=%s,evidence_text_hash=%s
                        WHERE doc_id=%s AND kb_chunk_id=%s AND parse_run_id IS NULL""",
                    (
                        lifecycle_identity,
                        lifecycle_hash,
                        evidence_text,
                        evidence_hash,
                        doc_id,
                        chunk_id,
                    ),
                )
                execute(
                    conn,
                    f"""UPDATE {table_name}
                           SET retrieval_tier='approved_derived',lifecycle_identity=%s,lifecycle_hash=%s,
                               evidence_text=%s,evidence_text_hash=%s,updated_at=NOW()
                         WHERE doc_id=%s AND source_scope='kb' AND chunk_id=%s""",
                    (
                        lifecycle_identity,
                        lifecycle_hash,
                        evidence_text,
                        evidence_hash,
                        doc_id,
                        chunk_id,
                    ),
                )
            return project_current_version_to_skill_kb(
                conn,
                document_id=document_id,
                version_id=version_id,
                apply=True,
                defer_semantic=defer_semantic,
            )
        formal = bool(version.get("parse_run_id"))
        _upsert_projection_document(
            conn,
            doc_id=doc_id,
            title=str(document["title"]),
            version_label=f"蒸馏 v{int(version['version_number'])}",
            owner_user_id="system" if formal else str(document["owner_user_id"]),
            visibility_scope="system" if formal else "user",
            kb_tier="system" if formal else "personal",
            total_pages=0,
            index_status="failed",
            searchable=False,
            error_code="projection_drift",
            lifecycle_identity=lifecycle_identity,
            lifecycle_hash=lifecycle_hash,
        )
        table_name = get_retrieval_chunks_table()
        execute(
            conn,
            f"UPDATE {table_name} SET is_searchable=FALSE,lifecycle_status='superseded',updated_at=NOW() WHERE doc_id=%s AND source_scope='kb'",
            (doc_id,),
        )
        return {
            **report,
            "status": "failed",
            "retrieval_mode": "lexical_only",
            "semantic_ready": False,
            "dry_run": False,
            "already_applied": False,
            "error_code": "projection_drift",
        }

    execute(conn, "SAVEPOINT distilled_skill_projection")
    try:
        staged = stage_version_projection(conn, document=document, version=version, searchable=True)
        execute(conn, "RELEASE SAVEPOINT distilled_skill_projection")
    except Exception:
        execute(conn, "ROLLBACK TO SAVEPOINT distilled_skill_projection")
        table_name = get_retrieval_chunks_table()
        formal = bool(version.get("parse_run_id"))
        _upsert_projection_document(
            conn,
            doc_id=doc_id,
            title=str(document["title"]),
            version_label=f"蒸馏 v{int(version['version_number'])}",
            owner_user_id="system" if formal else str(document["owner_user_id"]),
            visibility_scope="system" if formal else "user",
            kb_tier="system" if formal else "personal",
            total_pages=0,
            index_status="failed",
            searchable=False,
            error_code="projection_failed",
            lifecycle_identity=lifecycle_identity,
            lifecycle_hash=lifecycle_hash,
        )
        execute(conn, f"UPDATE {table_name} SET is_searchable=FALSE,updated_at=NOW() WHERE doc_id=%s AND source_scope='kb'", (doc_id,))
        return {**report, "status": "failed", "retrieval_mode": "lexical_only", "semantic_ready": False, "dry_run": False, "already_applied": False, "error_code": "projection_failed"}
    staged.update({"dry_run": False, "already_applied": False})
    if defer_semantic:
        return staged
    return finalize_deferred_semantic_projection(staged)
