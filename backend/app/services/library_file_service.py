"""Library file management service — list, patch, delete, references, reprocess.

Phase 2: visibility enforced via object_access_policy (department-aware).
"""
from __future__ import annotations

from typing import Any, Optional

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.services.object_access_policy import build_object_read_where, _lookup_user_department


# ─── Visibility SQL builder ─────────────────────────────────────────


def _visibility_where(
    conn,
    *,
    user_id: str,
    is_admin: bool = False,
    table_alias: str = "f",
) -> tuple[str, list]:
    """Build a WHERE clause fragment enforcing file visibility via unified policy."""
    role = "admin" if is_admin else "member"
    department = None if is_admin else _lookup_user_department(conn, user_id)
    return build_object_read_where(
        user_id=user_id, role=role, department=department,
        table_alias=table_alias, owner_column="owner_user_id",
    )


# ─── List files ──────────────────────────────────────────────────────


def list_library_files(
    conn,
    *,
    user_id: str,
    is_admin: bool = False,
    category: Optional[str] = None,
    scope: Optional[str] = None,
    folder_id: Optional[str] = None,
    q: Optional[str] = None,
    lifecycle_status: Optional[str] = None,
    linked_skill_id: Optional[str] = None,
    index_status: Optional[str] = None,
    doc_type: Optional[str] = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """List library files with filters, pagination, and visibility enforcement."""
    vis_sql, vis_params = _visibility_where(conn, user_id=user_id, is_admin=is_admin)

    where_clauses = [vis_sql]
    params: list = list(vis_params)

    if scope in ("system", "user"):
        where_clauses.append("f.visibility_scope = %s")
        params.append(scope)

    if category == "my_files":
        where_clauses.append("f.owner_user_id = %s")
        params.append(user_id)
        where_clauses.append(
            "("
            "f.source_channel IN ('library_upload', 'kb_submission') "
            "OR (f.source_channel = 'legacy' AND f.owner_user_id = %s) "
            "OR (f.source_channel = 'kb_upload' AND f.owner_user_id = %s)"
            ")"
        )
        params.extend([user_id, user_id])
    elif category == "chat_attachments":
        where_clauses.append("f.owner_user_id = %s")
        where_clauses.append("f.source_channel = 'chat_upload'")
        params.append(user_id)
    elif category == "ai_generated":
        where_clauses.append("f.owner_user_id = %s")
        where_clauses.append("f.source_channel = 'chat_artifact'")
        params.append(user_id)

    if folder_id is not None:
        if folder_id == "":
            where_clauses.append("(f.folder_id IS NULL OR f.folder_id = '')")
        else:
            where_clauses.append("f.folder_id = %s")
            params.append(folder_id)

    if q:
        where_clauses.append("f.original_name ILIKE %s")
        params.append(f"%{q}%")

    if lifecycle_status:
        where_clauses.append("f.lifecycle_status = %s")
        params.append(lifecycle_status)
    else:
        # Default: exclude deleted files
        where_clauses.append("f.lifecycle_status != 'deleted'")

    if index_status:
        where_clauses.append("kd.index_status = %s")
        params.append(index_status)

    if doc_type:
        where_clauses.append("kd.doc_type = %s")
        params.append(doc_type)

    if linked_skill_id:
        where_clauses.append("""
            EXISTS (
                SELECT 1 FROM skill_kb_bindings skb
                JOIN kb_documents kd2 ON kd2.doc_id = skb.doc_id
                WHERE kd2.source_file_id = f.file_id
                  AND skb.skill_id = %s AND skb.enabled = TRUE
            )
        """)
        params.append(linked_skill_id)

    where_sql = " AND ".join(where_clauses)

    # Count query
    count_sql = f"""
        SELECT COUNT(1) AS total
        FROM files f
        LEFT JOIN kb_documents kd ON kd.source_file_id = f.file_id
        WHERE {where_sql}
    """
    count_row = fetch_one(conn, count_sql, tuple(params))
    total = int((count_row or {}).get("total", 0))

    # Data query
    offset = (max(1, page) - 1) * page_size
    data_params = list(params) + [page_size, offset]
    data_sql = f"""
        SELECT f.file_id, f.original_name, f.stored_path,
               f.file_size_bytes, f.visibility_scope, f.owner_user_id,
               f.folder_id, f.source_channel, f.lifecycle_status,
               f.created_at,
               kd.doc_id, kd.doc_type, kd.parse_status, kd.index_status,
               kd.is_searchable, kd.graph_status,
               kd.graph_domain, kd.graph_domain_stale, kd.graph_entity_count
        FROM files f
        LEFT JOIN kb_documents kd ON kd.source_file_id = f.file_id
        WHERE {where_sql}
        ORDER BY f.created_at DESC
        LIMIT %s OFFSET %s
    """
    rows = fetch_all(conn, data_sql, tuple(data_params))

    items = []
    for r in rows:
        items.append({
            "file_id": r["file_id"],
            "original_name": r["original_name"],
            "file_size_bytes": r["file_size_bytes"],
            "visibility_scope": r["visibility_scope"],
            "owner_user_id": r["owner_user_id"],
            "folder_id": r.get("folder_id"),
            "source_channel": r["source_channel"],
            "lifecycle_status": r["lifecycle_status"],
            "created_at": r["created_at"],
            "doc_id": r.get("doc_id"),
            "doc_type": r.get("doc_type"),
            "parse_status": r.get("parse_status"),
            "index_status": r.get("index_status"),
            "is_searchable": bool(r.get("is_searchable")),
            "graph_status": r.get("graph_status"),
            "graph_domain": r.get("graph_domain"),
            "graph_domain_stale": bool(r.get("graph_domain_stale", False)),
            "graph_entity_count": r.get("graph_entity_count", 0),
        })

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


# ─── Get single file ────────────────────────────────────────────────


def get_file_or_raise(
    conn,
    *,
    file_id: str,
    user_id: str,
    is_admin: bool = False,
) -> dict[str, Any]:
    """Load a file by id, enforcing visibility. Raises ValueError if not found/visible."""
    vis_sql, vis_params = _visibility_where(conn, user_id=user_id, is_admin=is_admin)
    row = fetch_one(
        conn,
        f"""SELECT f.*, kd.doc_id, kd.doc_type, kd.parse_status, kd.index_status,
                   kd.is_searchable, kd.graph_status
            FROM files f
            LEFT JOIN kb_documents kd ON kd.source_file_id = f.file_id
            WHERE f.file_id = %s AND {vis_sql}""",
        (file_id, *vis_params),
    )
    if not row:
        raise ValueError("FILE_NOT_FOUND")
    return dict(row)


# ─── Write authorization ─────────────────────────────────────────────


def _check_write_permission(
    row: dict[str, Any],
    *,
    user_id: str,
    is_admin: bool = False,
) -> None:
    """Enforce write authorization on a file.

    - admin: can mutate all files (global superadmin per plan)
    - system files: only admins can mutate
    - shared 'default'/'legacy_default' files: only admins can mutate
    - user files: only the owner can mutate
    """
    if is_admin:
        return  # admin has full write access
    scope = row.get("visibility_scope", "user")
    owner = row.get("owner_user_id", "")
    if scope == "system":
        raise ValueError("PERMISSION_DENIED")
    elif owner in ("default", "legacy_default"):
        raise ValueError("PERMISSION_DENIED")
    elif owner != user_id:
        raise ValueError("PERMISSION_DENIED")


def _delete_remote_doc_indexes(doc_id: str) -> None:
    """Delete retrieval backends for a KB document before local row cleanup."""
    from app.retrieval.pg_fts import delete_retrieval_chunks_by_doc
    try:
        from app.retrieval.vector_qdrant import delete_qdrant_by_doc
    except ImportError:  # pragma: no cover - optional vector backend dependency
        delete_qdrant_by_doc = None

    delete_retrieval_chunks_by_doc(doc_id)
    if delete_qdrant_by_doc:
        delete_qdrant_by_doc(doc_id)


# ─── Patch file ──────────────────────────────────────────────────────


def patch_library_file(
    conn,
    *,
    file_id: str,
    user_id: str,
    is_admin: bool = False,
    display_name: Optional[str] = None,
    folder_id: Optional[str] = ...,  # sentinel: ... means "not provided"
    lifecycle_action: Optional[str] = None,
) -> dict[str, Any]:
    """Update file metadata. Returns updated file dict.

    lifecycle_action: 'archive' | 'restore'
    folder_id: set to None to unset, set to string to move, omit (default ...) to skip
    """
    row = get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
    _check_write_permission(row, user_id=user_id, is_admin=is_admin)

    sets: list[str] = []
    params: list = []

    if display_name is not None:
        sets.append("original_name = %s")
        params.append(display_name)

    if folder_id is not ...:
        if folder_id is not None:
            # Validate target folder: exists, scope matches, caller has write access
            target_folder = fetch_one(
                conn,
                """SELECT folder_id, visibility_scope, owner_user_id
                   FROM library_folders
                   WHERE folder_id = %s AND deleted_at IS NULL""",
                (folder_id,),
            )
            if not target_folder:
                raise ValueError("FOLDER_NOT_FOUND")
            file_scope = row.get("visibility_scope", "user")
            if target_folder["visibility_scope"] != file_scope:
                raise ValueError("FOLDER_SCOPE_MISMATCH")
            if not is_admin:
                if target_folder["visibility_scope"] == "system":
                    raise ValueError("PERMISSION_DENIED")
                if target_folder["owner_user_id"] != user_id:
                    raise ValueError("PERMISSION_DENIED")
        sets.append("folder_id = %s")
        params.append(folder_id)

    if lifecycle_action == "archive":
        if row["lifecycle_status"] != "active":
            raise ValueError("ONLY_ACTIVE_CAN_ARCHIVE")
        sets.append("lifecycle_status = 'archived'")
    elif lifecycle_action == "restore":
        if row["lifecycle_status"] != "archived":
            raise ValueError("ONLY_ARCHIVED_CAN_RESTORE")
        sets.append("lifecycle_status = 'active'")
    elif lifecycle_action is not None:
        raise ValueError(f"INVALID_LIFECYCLE_ACTION: {lifecycle_action}")

    if not sets:
        raise ValueError("NO_CHANGES")

    params.append(file_id)
    execute(conn, f"UPDATE files SET {', '.join(sets)} WHERE file_id = %s", tuple(params))
    conn.commit()

    return get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)


# ─── Soft delete ─────────────────────────────────────────────────────


def soft_delete_file(
    conn,
    *,
    file_id: str,
    user_id: str,
    is_admin: bool = False,
) -> dict[str, Any]:
    """Soft-delete a file: lifecycle_status='deleted', record deleted_at."""
    row = get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
    _check_write_permission(row, user_id=user_id, is_admin=is_admin)
    if row["lifecycle_status"] == "deleted":
        raise ValueError("ALREADY_DELETED")

    now = utc_now_iso()
    if row.get("source_channel") == "chat_upload":
        doc_rows = fetch_all(
            conn,
            "SELECT doc_id FROM kb_documents WHERE source_file_id = %s",
            (file_id,),
        )
        for doc in doc_rows:
            doc_id = doc.get("doc_id")
            if not doc_id:
                continue
            _delete_remote_doc_indexes(str(doc_id))
            execute(conn, "DELETE FROM kb_chunks WHERE doc_id = %s", (doc_id,))
        execute(conn, "DELETE FROM kb_documents WHERE source_file_id = %s", (file_id,))
    execute(
        conn,
        "UPDATE files SET lifecycle_status = 'deleted' WHERE file_id = %s",
        (file_id,),
    )
    conn.commit()
    return {"file_id": file_id, "lifecycle_status": "deleted", "deleted_at": now}


# ─── References ──────────────────────────────────────────────────────


def get_file_references(
    conn,
    *,
    file_id: str,
    user_id: str,
    is_admin: bool = False,
) -> dict[str, Any]:
    """Get reference counts for a file across skills, chat, and reviews."""
    # Verify file is visible to user
    get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)

    # Skill bindings: skill_kb_bindings -> kb_documents.source_file_id
    skill_row = fetch_one(conn, """
        SELECT COUNT(DISTINCT skb.skill_id) AS cnt
        FROM skill_kb_bindings skb
        JOIN kb_documents kd ON kd.doc_id = skb.doc_id
        WHERE kd.source_file_id = %s AND skb.enabled = TRUE
    """, (file_id,))
    skill_count = int((skill_row or {}).get("cnt", 0))

    # Chat references: chat_messages.attachment_ids_json contains file_id
    chat_row = fetch_one(conn, """
        SELECT COUNT(1) AS cnt
        FROM chat_messages
        WHERE attachment_ids_json IS NOT NULL
          AND attachment_ids_json LIKE %s
    """, (f"%{file_id}%",))
    chat_count = int((chat_row or {}).get("cnt", 0))

    # Review references: review_case_files
    review_row = fetch_one(conn, """
        SELECT COUNT(1) AS cnt
        FROM review_case_files
        WHERE file_id = %s
    """, (file_id,))
    review_count = int((review_row or {}).get("cnt", 0))

    return {
        "file_id": file_id,
        "skill_count": skill_count,
        "chat_count": chat_count,
        "review_count": review_count,
    }


# ─── Reprocess ───────────────────────────────────────────────────────


def reprocess_file(
    conn,
    *,
    file_id: str,
    user_id: str,
    is_admin: bool = False,
) -> dict[str, Any]:
    """Re-trigger ingest for a file.

    Two branches:
    - Existing kb_document: use reparse semantics (enqueue failure → restore old state)
    - No kb_document: create placeholder + enqueue (new upload semantics)
    """
    row = get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
    _check_write_permission(row, user_id=user_id, is_admin=is_admin)
    if row.get("source_channel") == "chat_artifact":
        raise ValueError("REPROCESS_UNSUPPORTED_FOR_CHAT_ARTIFACT")
    stored_path = row["stored_path"]

    doc = fetch_one(
        conn,
        "SELECT doc_id, parse_status, index_status FROM kb_documents WHERE source_file_id = %s",
        (file_id,),
    )

    if doc:
        # Existing doc → reparse semantics (preserve old state on failure)
        doc_id = doc["doc_id"]
        from app.services.kb_service import _check_doc_ingest_lock, _generate_job_id, _sync_enqueue

        if _check_doc_ingest_lock(conn, doc_id):
            raise ValueError("CONFLICT:文档正在处理中，请稍后重试")

        old_parse = doc["parse_status"]
        old_error_row = fetch_one(conn, "SELECT last_parse_error_text FROM kb_documents WHERE doc_id = %s", (doc_id,))
        old_error = (old_error_row or {}).get("last_parse_error_text")

        job_id = _generate_job_id(doc_id, "reprocess")
        execute(conn, """UPDATE kb_documents SET parse_status = 'pending',
            last_parse_error_text = NULL, active_job_id = %s, status_updated_at = NOW()
            WHERE doc_id = %s""", (job_id, doc_id))
        conn.commit()

        try:
            _sync_enqueue("index_kb_document", doc_id, _job_id=job_id, _queue_name="arq:kb_ingest")
        except Exception as exc:
            # Restore old state
            execute(conn, """UPDATE kb_documents SET parse_status = %s, last_parse_error_text = %s,
                active_job_id = NULL, status_updated_at = NOW() WHERE doc_id = %s""",
                (old_parse, old_error, doc_id))
            conn.commit()
            from app.services.kb_service import IngestEnqueueError
            raise IngestEnqueueError(doc_id, str(exc)) from exc

        return {
            "file_id": file_id,
            "doc_id": doc_id,
            "index_status": doc["index_status"],
            "parse_status": "pending",
            "is_searchable": False,
        }
    else:
        # No doc → create placeholder + enqueue (new upload semantics)
        from app.services.upload_service import create_pending_kb_document
        file_record = {
            "file_id": file_id,
            "original_name": row["original_name"],
            "stored_path": stored_path,
            "visibility_scope": row["visibility_scope"],
            "owner_user_id": row["owner_user_id"],
            "source_channel": row.get("source_channel", "library_upload"),
        }
        doc_meta = create_pending_kb_document(conn, file_record=file_record)
        doc_id = doc_meta["doc_id"]

        from app.services.ingest_service import enqueue_library_ingest
        index_status = enqueue_library_ingest(conn, doc_id=doc_id, stored_path=stored_path)

        return {
            "file_id": file_id,
            "doc_id": doc_id,
            "index_status": index_status,
            "parse_status": "pending",
            "is_searchable": False,
        }
