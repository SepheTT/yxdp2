"""Library file management service — list, patch, delete, references, reprocess.

Phase 2: visibility enforced via object_access_policy (department-aware).
"""
from __future__ import annotations

import logging
from typing import Any, Optional
from pathlib import Path

from app.core.database import execute, executemany, fetch_all, fetch_one, loads_json, utc_now_iso
from app.core.private_file_sources import exclude_private_source_channels
from app.services.document_knowledge_availability_service import (
    AVAILABILITY_NONE,
    DOCUMENT_KNOWLEDGE_ALL,
    DOCUMENT_KNOWLEDGE_AVAILABLE,
    DOCUMENT_KNOWLEDGE_NONE,
    available_file_ids,
    normalize_document_knowledge_filter,
    resolve_document_knowledge_availability,
)
from app.core.storage import (
    FileResolverError,
    STORAGE_BACKEND_LOCAL,
    STORAGE_STATUS_AVAILABLE,
    STORAGE_STATUS_MISSING,
    STORAGE_STATUS_UNKNOWN,
    StorageKeyError,
    require_local_path,
    resolve_file_reference_path,
    resolver_error_code,
)
from app.services.object_access_policy import build_object_read_where, _lookup_user_department
from app.services.upload_service import first_structured_runtime_file_name


_PERSONAL_LIBRARY_SOURCE_SQL = "('library_upload', 'authoring_form_upload', 'kb_submission', 'legacy', 'kb_upload')"
logger = logging.getLogger(__name__)
_REFRESH_STORAGE_STATUS_SQL = """
    UPDATE files
    SET storage_status = %s,
        storage_last_checked_at = %s,
        storage_missing_detected_at = %s
    WHERE file_id = %s
      AND storage_backend = %s
      AND lifecycle_status = 'active'
"""
_UNKNOWN_STORAGE_REFERENCE_ERRORS = {
    "FILE_REFERENCE_EMPTY",
    "FILE_REFERENCE_HAS_NO_PATH",
    "FILE_ROW_HAS_NO_STORAGE_REFERENCE",
    "STRICT_MODE_REQUIRES_FILE_ROW",
    "STRICT_MODE_REQUIRES_STORAGE_KEY",
    "RESOLVER_REFUSES_RELATIVE_PATH",
}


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


# The 未归类 node: files that sit in no folder. "" means the same but cannot
# travel through a query string.
UNFILED_FOLDER_ID = "__unfiled__"


def library_file_base_where(
    conn, *, user_id: str, is_admin: bool = False,
    category: Optional[str] = None, scope: Optional[str] = None,
    folder_id: Optional[str] = None, q: Optional[str] = None,
    lifecycle_status: Optional[str] = None, storage_status: Optional[str] = None,
    hide_system_kb: bool = False, reference_documents_only: bool = False,
    authoring_bindable_only: bool = False,
    include_subfolders: bool = False,
    exclude_failed_and_missing: bool = False,
) -> tuple[list[str], list]:
    """Shared file predicates for picker folder counts and paginated lists.

    Aliases are f/kd. File ACL is applied even when the containing folder is visible.
    """
    vis_sql, vis_params = _visibility_where(conn, user_id=user_id, is_admin=is_admin)

    where_clauses = [vis_sql]
    params: list = list(vis_params)
    where_clauses.append("COALESCE(f.source_channel, '') <> 'sentinel'")
    where_clauses.append(exclude_private_source_channels("f.source_channel"))

    if reference_documents_only:
        from app.core.knowledge_reference_policy import reference_document_where
        where_clauses.append(reference_document_where('kd', 'f'))

    if authoring_bindable_only:
        # Readable is not bindable (e.g. an admin reads others' private files);
        # authoring pickers offer exactly what resource binding accepts.
        from app.services.general_authoring_service import bindable_file_where
        bindable_sql, bindable_params = bindable_file_where(user_id=user_id, is_admin=is_admin)
        where_clauses.append(bindable_sql)
        params.extend(bindable_params)

    if scope in ("system", "user"):
        where_clauses.append("f.visibility_scope = %s")
        params.append(scope)

    if category == "my_files":
        where_clauses.append("f.owner_user_id = %s")
        params.append(user_id)
        where_clauses.append(
            "("
            "f.source_channel IN ('library_upload', 'authoring_form_upload', 'kb_submission', 'document_distillation') "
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
    elif category == "system_knowledge_base":
        # Every system-wide knowledge document, whichever way it arrived
        # (library upload, content release, early batch import). Platform
        # internals without a document (skill definitions, seed tables) stay out.
        where_clauses.append("f.visibility_scope = 'system'")
        where_clauses.append("EXISTS (SELECT 1 FROM kb_documents sk WHERE sk.source_file_id = f.file_id)")
    elif hide_system_kb:
        where_clauses.append("COALESCE(f.source_channel, '') <> 'system_kb_upload'")

    if folder_id is not None:
        if folder_id in ("", UNFILED_FOLDER_ID):
            where_clauses.append("(f.folder_id IS NULL OR f.folder_id = '')")
        elif include_subfolders:
            # The library tree counts a folder with everything below it; its
            # list has to show the same files.
            where_clauses.append("""f.folder_id IN (
                WITH RECURSIVE sub AS (
                    SELECT folder_id FROM library_folders WHERE folder_id = %s
                    UNION
                    SELECT c.folder_id FROM library_folders c JOIN sub ON c.parent_folder_id = sub.folder_id
                    WHERE c.deleted_at IS NULL
                ) SELECT folder_id FROM sub)""")
            params.append(folder_id)
        else:
            where_clauses.append("f.folder_id = %s")
            params.append(folder_id)

    if q:
        where_clauses.append("f.original_name ILIKE %s")
        params.append(f"%{q}%")

    if lifecycle_status in (None, 'active'):
        from app.services.library_folder_service import active_folder_tree_sql
        where_clauses.append(active_folder_tree_sql('f.folder_id'))

    if lifecycle_status == "all":
        pass
    elif lifecycle_status:
        where_clauses.append("f.lifecycle_status = %s")
        params.append(lifecycle_status)
    else:
        # Default: show active files only. Archived/deleted are opt-in filters.
        where_clauses.append("f.lifecycle_status = 'active'")

    if storage_status:
        normalized_storage_status = storage_status.strip().lower()
        if normalized_storage_status == "usable":
            where_clauses.append(
                "(COALESCE(f.storage_backend, %s) <> %s OR COALESCE(f.storage_status, %s) <> %s)"
            )
            params.extend([
                STORAGE_BACKEND_LOCAL,
                STORAGE_BACKEND_LOCAL,
                STORAGE_STATUS_UNKNOWN,
                STORAGE_STATUS_MISSING,
            ])
        elif normalized_storage_status in {STORAGE_STATUS_AVAILABLE, STORAGE_STATUS_MISSING, STORAGE_STATUS_UNKNOWN}:
            where_clauses.append("f.storage_status = %s")
            params.append(normalized_storage_status)
        elif normalized_storage_status != "all":
            raise ValueError("INVALID_STORAGE_STATUS_FILTER")

    if exclude_failed_and_missing:
        # Bindable retrieval material. A missing original cannot be read, and a
        # failed ingest has nothing to retrieve. Index-not-ready rows stay:
        # availability is still processing, deferred, or not recorded yet.
        where_clauses.append("COALESCE(f.storage_status, '') <> %s")
        params.append(STORAGE_STATUS_MISSING)
        where_clauses.append(
            "NOT (COALESCE(kd.availability_state, '') = 'failed' "
            "OR (COALESCE(kd.availability_state, '') = '' AND COALESCE(kd.index_status, '') = 'failed'))"
        )

    return where_clauses, params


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
    storage_status: Optional[str] = None,
    document_knowledge: Optional[str] = None,
    identity_state: Optional[str] = None,
    quality_state: Optional[str] = None,
    hide_system_kb: bool = False,
    reference_documents_only: bool = False,
    authoring_bindable_only: bool = False,
    include_subfolders: bool = False,
    exclude_failed_and_missing: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """List library files with filters, pagination, and visibility enforcement."""
    label_search = q if doc_type == 'drug_label' else None
    where_clauses, params = library_file_base_where(
        conn, user_id=user_id, is_admin=is_admin, category=category, scope=scope,
        folder_id=folder_id, q=None if label_search else q, lifecycle_status=lifecycle_status,
        storage_status=storage_status, hide_system_kb=hide_system_kb,
        reference_documents_only=reference_documents_only,
        authoring_bindable_only=authoring_bindable_only,
        include_subfolders=include_subfolders,
        exclude_failed_and_missing=exclude_failed_and_missing,
    )

    if index_status:
        where_clauses.append("kd.index_status = %s")
        params.append(index_status)

    if identity_state:
        if identity_state not in {'pending', 'confirmed', 'needs_review', 'awaiting_review'}:
            raise ValueError('INVALID_IDENTITY_STATE_FILTER')
        from app.services.document_file_identity_service import confirmed_sql
        confirmed = confirmed_sql('kd', 'f')
        if identity_state == 'awaiting_review':
            where_clauses.append(f"kd.doc_id IS NOT NULL AND NOT {confirmed}")
        elif identity_state == 'needs_review':
            where_clauses.append(f"(kd.identity_card_json IS NOT NULL AND NOT {confirmed})")
        elif identity_state == 'confirmed':
            where_clauses.append(confirmed)
        else:
            where_clauses.append("kd.identity_card_state='pending'")
    if doc_type:
        if doc_type == 'drug_label':
            where_clauses.append("(kd.doc_type='drug_label' OR kd.identity_card_draft_json->'proposed_changes'->>'doc_type'='drug_label')")
            if label_search:
                where_clauses.append('''(strpos(lower(f.original_name), lower(%s)) > 0
                    OR strpos(lower(kd.identity_card_json->'product'->>'generic_name'), lower(%s)) > 0
                    OR strpos(lower(kd.identity_card_draft_json->'product'->>'generic_name'), lower(%s)) > 0)''')
                params.extend([label_search] * 3)
        else:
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

    # Document-knowledge filter.
    #
    # The predicate is resolved once per request over the active distilled
    # documents (see document_knowledge_availability_service) and injected as an
    # id set, rather than being approximated in SQL. The consumable gate walks
    # knowledge items and recomputes hashes, so no WHERE clause can express it —
    # and a looser SQL approximation is exactly what would put a file that fails
    # on click into 具备文档知识. Applying it as a set keeps the count query and
    # the page query on the same predicate, so pagination stays correct.
    knowledge_filter = normalize_document_knowledge_filter(document_knowledge)
    # Resolved even when the filter is `all`, because the per-row summary needs
    # it too. One pass over the active distilled documents per request — never
    # per row, and never a workbench scan.
    knowledge_map = resolve_document_knowledge_availability(conn)
    if knowledge_filter == DOCUMENT_KNOWLEDGE_AVAILABLE:
        ready_ids = sorted(available_file_ids(knowledge_map))
        if not ready_ids:
            where_clauses.append("FALSE")
        else:
            where_clauses.append(f"f.file_id IN ({','.join(['%s'] * len(ready_ids))})")
            params.extend(ready_ids)
    elif knowledge_filter == DOCUMENT_KNOWLEDGE_NONE:
        # 未建立 means "no document knowledge exists for this file", not merely
        # "not answerable right now". A file whose knowledge is still building —
        # or has failed and needs attention — has been established; listing it as
        # 未建立 would tell the user to start work that already exists.
        known_ids = sorted(knowledge_map)
        if known_ids:
            where_clauses.append(f"f.file_id NOT IN ({','.join(['%s'] * len(known_ids))})")
            params.extend(known_ids)

    from app.services.library_document_quality_service import quality_summaries
    quality_map = None
    if quality_state:
        if quality_state not in {'needs_attention', 'reviewed_with_limits', 'clear'}:
            raise ValueError('INVALID_QUALITY_STATE_FILTER')
        # Resolve over this caller's readable filtered candidates, before COUNT
        # and LIMIT. A client-side pass over one page loses both total and tasks.
        candidates = fetch_all(conn, 'SELECT f.file_id FROM files f LEFT JOIN kb_documents kd '
            'ON kd.source_file_id=f.file_id WHERE ' + ' AND '.join(where_clauses), tuple(params))
        quality_map = quality_summaries(conn, [row['file_id'] for row in candidates])
        matching = [file_id for file_id, summary in quality_map.items() if summary['state'] == quality_state]
        where_clauses.append('f.file_id=ANY(%s)')
        params.append(matching)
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

    excluded_other_count = 0
    if reference_documents_only and folder_id is not None:
        from app.core.knowledge_reference_policy import REFERENCE_FILE_SOURCES
        other_clauses, other_params = library_file_base_where(
            conn, user_id=user_id, is_admin=is_admin, category=category, scope=scope,
            folder_id=folder_id, q=q, lifecycle_status=lifecycle_status,
            storage_status=storage_status, hide_system_kb=hide_system_kb,
            authoring_bindable_only=authoring_bindable_only,
            exclude_failed_and_missing=exclude_failed_and_missing,
        )
        other_clauses.extend(["kd.doc_type = 'other'", "f.source_channel = ANY(%s)"])
        other_params.append(list(REFERENCE_FILE_SOURCES))
        other_row = fetch_one(conn, "SELECT COUNT(1) AS total FROM files f "
            "JOIN kb_documents kd ON kd.source_file_id=f.file_id WHERE " + " AND ".join(other_clauses), tuple(other_params))
        excluded_other_count = int((other_row or {}).get('total', 0))

    # Data query
    offset = (max(1, page) - 1) * page_size
    data_params = list(params) + [page_size, offset]
    data_sql = f"""
        SELECT f.file_id, f.original_name, f.stored_path, f.storage_backend, f.storage_key,
               f.storage_status, f.storage_last_checked_at, f.storage_missing_detected_at,
               f.file_size_bytes, f.visibility_scope, f.owner_user_id,
               f.folder_id, f.source_channel, f.lifecycle_status,
               f.created_at,
               kd.doc_id, kd.doc_type, kd.parse_status, kd.index_status, kd.parse_strategy,
               kd.last_parse_error_text,
               kd.is_searchable, kd.graph_status,
               kd.availability_state, kd.ingest_warning_codes_json,
               kd.active_parse_run_id, kd.latest_parse_run_id, kd.active_retrieval_projection_id,
               arp.status AS active_projection_status,
               arp.stats_json AS active_projection_stats_json,
               kd.graph_domain, kd.graph_domain_stale, kd.graph_entity_count
        FROM files f
        LEFT JOIN kb_documents kd ON kd.source_file_id = f.file_id
        LEFT JOIN document_retrieval_projections arp
          ON arp.projection_id = kd.active_retrieval_projection_id
        WHERE {where_sql}
        ORDER BY f.created_at DESC, f.file_id DESC
        LIMIT %s OFFSET %s
    """
    rows = refresh_storage_status_for_rows(conn, [dict(row) for row in fetch_all(conn, data_sql, tuple(data_params))])
    _attach_latest_ingest_request_fields(conn, rows)

    _attach_legacy_authoring_attachment_fields(conn, rows, knowledge_map)
    items = [_serialize_library_file_row(row, include_probe=False) for row in rows]
    if quality_map is None:
        quality_map = quality_summaries(conn, [item['file_id'] for item in items])
    for item in items:
        item['document_quality'] = quality_map.get(item['file_id'])
    _attach_document_knowledge_summary(items, knowledge_map)
    _attach_document_source_qa_summary(
        conn,
        items,
        user_id=user_id,
        is_admin=is_admin,
    )

    return {
        "items": items,
        "excluded_other_count": excluded_other_count,
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def _attach_legacy_authoring_attachment_fields(
    conn,
    items: list[dict[str, Any]],
    knowledge_map: dict[str, dict[str, Any]],
) -> None:
    """Read-only compatibility for old raw assets whose origin was not stored.

    A form reference alone must never conceal a document failure: require the
    unsupported-type failure, no usable knowledge, and only automatic ingest
    attempts. Any explicit reparse keeps the ordinary document status.
    """
    candidates = [str(item["file_id"]) for item in items if (
        item.get("source_channel") == "library_upload"
        and item.get("visibility_scope") == "user"
        and item.get("parse_status") == "failed"
        and str(item.get("last_parse_error_text") or "").startswith("unsupported_source_type:")
        and not item.get("is_searchable")
        and not item.get("active_parse_run_id")
        and str(item["file_id"]) not in knowledge_map
    )]
    if not candidates:
        return
    placeholders = ",".join(["%s"] * len(candidates))
    legacy_rows = fetch_all(conn, f"""
        SELECT f.file_id
          FROM files f JOIN kb_documents kd ON kd.source_file_id = f.file_id
         WHERE f.file_id IN ({placeholders})
           AND f.source_channel = 'library_upload' AND f.visibility_scope = 'user'
           AND kd.parse_status = 'failed' AND NOT COALESCE(kd.is_searchable, FALSE)
           AND kd.active_parse_run_id IS NULL
           AND kd.last_parse_error_text LIKE 'unsupported_source_type:%%'
           AND EXISTS (
               SELECT 1 FROM authoring_form_drafts afd
                WHERE afd.owner_user_id = f.owner_user_id
                  AND afd.form_json->'assets' @> jsonb_build_array(
                      jsonb_build_object('file_id', f.file_id)))
           AND NOT EXISTS (
               SELECT 1 FROM document_ingest_requests ir
                WHERE ir.source_document_id = kd.doc_id
                  AND (ir.operation_kind <> 'ensure'
                       OR ir.created_by NOT IN ('library_upload', 'startup_repair')))
    """, tuple(candidates))
    legacy_ids = {str(row["file_id"]) for row in legacy_rows}
    for item in items:
        if str(item["file_id"]) in legacy_ids:
            item["is_authoring_attachment"] = True


def _attach_document_knowledge_summary(
    items: list[dict[str, Any]],
    knowledge_map: dict[str, dict[str, Any]],
) -> None:
    """Add the payload-free `document_knowledge_summary` to each row.

    Reads the map resolved once for this request; it never probes per row and
    never returns `result_items_json`. A file with no distilled document gets an
    explicit `none` rather than a missing key, so the client does not have to
    guess what absence means.
    """
    for item in items:
        entry = knowledge_map.get(str(item.get("file_id") or ""))
        if not entry:
            item["document_knowledge_summary"] = {
                "availability": AVAILABILITY_NONE,
                "chat_status": None,
                "document_id": None,
            }
            continue
        item["document_knowledge_summary"] = {
            "availability": entry.get("availability") or AVAILABILITY_NONE,
            "chat_status": entry.get("chat_status"),
            "document_id": entry.get("document_id"),
        }


def _attach_document_source_qa_summary(
    conn: Any,
    items: list[dict[str, Any]],
    *,
    user_id: str,
    is_admin: bool,
) -> None:
    """Attach canonical original-QA state once for the whole response page."""

    from app.services.library_document_chat_service import (
        build_library_document_source_qa_summaries,
    )

    summary_by_file = build_library_document_source_qa_summaries(
        conn,
        [item.get("file_id") for item in items],
        user_id=user_id,
        is_admin=is_admin,
    )
    for item in items:
        item["document_source_qa_summary"] = summary_by_file.get(
            str(item.get("file_id") or ""),
            {"state": "none", "limitations": [], "reason": "document_not_indexed"},
        )
    from app.services.file_subject_conflict_service import attach_subject_conflicts
    attach_subject_conflicts(conn, items)


def _attach_latest_ingest_request_fields(conn, rows: list[dict[str, Any]]) -> None:
    """Batch-lookup each row's most recent ingest request and merge in
    ``latest_ingest_request_status`` / ``latest_ingest_stage`` /
    ``latest_ingest_failure_code``.

    One query for the whole page (no N+1). This is how the API surfaces
    *why* a `deferred` document is deferred — shadow-mode / OCR-policy
    activation blocks vs. a real parse failure — without depending on
    `current_ingest_request_id`, which a terminal (blocked or failed)
    request has already cleared.
    """
    doc_ids = sorted({str(row["doc_id"]) for row in rows if row.get("doc_id")})
    if not doc_ids:
        return
    placeholders = ",".join(["%s"] * len(doc_ids))
    latest_rows = fetch_all(
        conn,
        f"""SELECT DISTINCT ON (source_document_id)
                   source_document_id, request_status, last_completed_stage, failure_code, stage_receipts_json
              FROM document_ingest_requests
             WHERE source_document_id IN ({placeholders})
             ORDER BY source_document_id, created_at DESC, request_id DESC""",
        tuple(doc_ids),
    )
    # The query shape guarantees this field in production. Keep the presenter
    # tolerant of an incomplete compatibility/mock row so a malformed optional
    # request record cannot prevent the whole file list from rendering.
    by_doc_id = {
        str(r["source_document_id"]): r
        for r in latest_rows
        if r.get("source_document_id")
    }
    for row in rows:
        latest = by_doc_id.get(str(row.get("doc_id") or ""))
        row["latest_ingest_request_status"] = (latest or {}).get("request_status")
        row["latest_ingest_stage"] = (latest or {}).get("last_completed_stage")
        row["latest_ingest_failure_code"] = (latest or {}).get("failure_code")
        from app.services.document_ingest_request_service import parse_progress
        row["parse_progress"] = parse_progress(latest or {})


def _probe_stored_file(file_ref: Any) -> tuple[bool, str | None]:
    """Best-effort check whether the stored file still exists on disk."""
    if not file_ref:
        return False, "FILE_REFERENCE_EMPTY"
    try:
        return resolve_file_reference_path(file_ref).is_file(), None
    except (FileResolverError, StorageKeyError) as exc:
        return False, resolver_error_code(exc) or "FILE_RESOLUTION_FAILED"
    except Exception:
        return False, "FILE_PROBE_FAILED"


def _stored_file_exists(file_ref: Any) -> bool:
    exists, _error = _probe_stored_file(file_ref)
    return exists


def _probe_target_status(row: dict[str, Any], exists: bool, error: str | None) -> str | None:
    """Map a live source-file probe to the cached DB storage_status value."""
    backend = str(row.get("storage_backend") or STORAGE_BACKEND_LOCAL).strip().lower()
    if backend != STORAGE_BACKEND_LOCAL:
        return None
    if error:
        if error in _UNKNOWN_STORAGE_REFERENCE_ERRORS or error.startswith("STORAGE_KEY_"):
            return STORAGE_STATUS_UNKNOWN
        return None
    return STORAGE_STATUS_AVAILABLE if exists else STORAGE_STATUS_MISSING


def refresh_storage_status_for_rows(conn, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Probe visible local files and opportunistically heal stale storage_status.

    ``storage_status`` is a cache of physical availability, not the source of
    truth. The source of truth is the current resolver + filesystem result.
    This lightweight page-sized probe prevents stale ``missing`` rows from
    repeatedly poisoning the library UI after files have been restored.
    """
    if not rows:
        return rows

    now = utc_now_iso()
    updates: list[tuple[Any, ...]] = []
    refreshed: list[dict[str, Any]] = []

    for original in rows:
        row = dict(original)
        exists, error = _probe_stored_file(row)
        row["stored_file_exists"] = exists
        row["stored_file_error"] = error

        target_status = _probe_target_status(row, exists, error)
        if target_status:
            current_status = str(row.get("storage_status") or "").strip().lower()
            current_missing_at = str(row.get("storage_missing_detected_at") or "").strip()
            if target_status == STORAGE_STATUS_MISSING:
                next_missing_at = current_missing_at or now
            else:
                next_missing_at = None

            if (
                current_status != target_status
                or row.get("storage_missing_detected_at") != next_missing_at
            ) and row.get("file_id"):
                updates.append((
                    target_status,
                    now,
                    next_missing_at,
                    row.get("file_id"),
                    STORAGE_BACKEND_LOCAL,
                ))
                row["storage_status"] = target_status
                row["storage_last_checked_at"] = now
                row["storage_missing_detected_at"] = next_missing_at

        refreshed.append(row)

    if updates:
        try:
            executemany(conn, _REFRESH_STORAGE_STATUS_SQL, updates)
        except Exception:
            logger.warning("Failed to persist live storage status refresh", exc_info=True)

    return refreshed


def _serialize_library_file_row(row: dict[str, Any], *, include_probe: bool = True) -> dict[str, Any]:
    """Convert a file row into the stable library API payload shape."""
    if "stored_file_exists" in row or "stored_file_error" in row:
        stored_file_exists = row.get("stored_file_exists")
        stored_file_error = row.get("stored_file_error")
    elif include_probe:
        stored_file_exists, stored_file_error = _probe_stored_file(row)
    else:
        stored_file_exists, stored_file_error = None, None
    return {
        "file_id": row["file_id"],
        "original_name": row.get("original_name"),
        "file_size_bytes": row.get("file_size_bytes"),
        "visibility_scope": row.get("visibility_scope"),
        "owner_user_id": row.get("owner_user_id"),
        "folder_id": row.get("folder_id"),
        "source_channel": row.get("source_channel"),
        # A later explicit ingest creates a document and restores its ordinary
        # status. Keep the original file's provenance and lifecycle intact.
        "is_authoring_attachment": bool(
            row.get("is_authoring_attachment")
            or (row.get("source_channel") == "authoring_form_upload" and not row.get("doc_id"))
        ),
        "lifecycle_status": row.get("lifecycle_status"),
        "created_at": row.get("created_at"),
        "storage_backend": row.get("storage_backend"),
        "storage_key": row.get("storage_key"),
        "storage_status": row.get("storage_status"),
        "storage_last_checked_at": row.get("storage_last_checked_at"),
        "storage_missing_detected_at": row.get("storage_missing_detected_at"),
        "doc_id": row.get("doc_id"),
        "doc_type": row.get("doc_type"),
        "parse_status": row.get("parse_status"),
        "index_status": row.get("index_status"),
        "parse_strategy": row.get("parse_strategy"),
        "is_searchable": bool(row.get("is_searchable")),
        # Batch-looked-up by doc_id (see _attach_latest_ingest_request_fields);
        # absent unless the caller attached it. Lets the UI show the active
        # worker stage and distinguish "verified, waiting on activation config"
        # from a real parse failure without depending on the current pointer.
        "latest_ingest_request_status": row.get("latest_ingest_request_status"),
        "latest_ingest_stage": row.get("latest_ingest_stage"),
        "latest_ingest_failure_code": row.get("latest_ingest_failure_code"),
        "parse_progress": row.get("parse_progress"),
        # Phase 6: the UI distinguishes ready / warning / deferred from these two
        # fields alone. It must never re-derive them from `index_status`, whose
        # 'success' deliberately still covers `ready_with_warnings` so that every
        # existing readiness consumer keeps working (D8).
        "availability_state": row.get("availability_state"),
        "ingest_warning_codes": _warning_codes(row.get("ingest_warning_codes_json")),
        "excluded_page_numbers": _active_excluded_page_numbers(row),
        "active_parse_run_id": row.get("active_parse_run_id"),
        "active_retrieval_projection_id": row.get("active_retrieval_projection_id"),
        "latest_parse_run_id": row.get("latest_parse_run_id"),
        # True when a newer attempt exists that has not become the served
        # version — the UI shows "新版本处理失败；当前仍使用上一可用版本".
        "has_newer_attempt": bool(
            str(row.get("latest_parse_run_id") or "").strip()
            and str(row.get("latest_parse_run_id") or "").strip()
            != str(row.get("active_parse_run_id") or "").strip()
        ),
        "graph_status": row.get("graph_status"),
        "graph_domain": row.get("graph_domain"),
        "graph_domain_stale": bool(row.get("graph_domain_stale", False)),
        "graph_entity_count": row.get("graph_entity_count", 0),
        "stored_file_exists": stored_file_exists,
        "stored_file_error": stored_file_error,
    }


def _warning_codes(raw: Any) -> list[str]:
    """Normalize `ingest_warning_codes_json` into a plain list for the UI."""
    from app.core.database import loads_json

    codes = loads_json(raw, []) if not isinstance(raw, list) else raw
    if not isinstance(codes, list):
        return []
    return [str(code) for code in codes if str(code or "").strip()]


def _active_excluded_page_numbers(row: dict[str, Any]) -> list[int]:
    from app.services.document_table_page_safety_service import (
        active_projection_excluded_pages,
    )

    return active_projection_excluded_pages(
        projection_status=row.get("active_projection_status"),
        stats_json=row.get("active_projection_stats_json"),
        warning_codes=row.get("ingest_warning_codes_json"),
    )


def _score_duplicate_candidate(row: dict[str, Any]) -> tuple:
    """Rank duplicate candidates from best keeper to worst.

    Preference order:
    1. searchable KB document
    2. stored file still exists on disk
    3. higher existing reference count
    4. newest created_at
    5. deterministic file_id tie-break
    """
    total_refs = int(row.get("skill_count", 0) or 0) + int(row.get("chat_count", 0) or 0) + int(row.get("review_count", 0) or 0)
    stored_file_score = 1 if str(row.get("storage_status") or "").strip().lower() == "available" else 0
    return (
        1 if row.get("is_searchable") else 0,
        stored_file_score,
        total_refs,
        str(row.get("created_at") or ""),
        str(row.get("file_id") or ""),
    )


def _duplicate_scan_status_probe(row: dict[str, Any]) -> tuple[bool | None, str | None]:
    """Derive duplicate-manager file availability from the latest scan state.

    The duplicate dialog is a bulk view; it avoids live disk probes and instead
    relies on the last recorded storage scan result.
    """
    status = str(row.get("storage_status") or "").strip().lower()
    if status == "missing":
        return False, None
    return None, None


def _list_duplicate_file_rows(
    conn,
    *,
    user_id: str,
    file_sha256: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Load active personal-library duplicate rows for a user."""
    sha_sql = ""
    if file_sha256:
        sha_sql = "AND f.file_sha256 = %s"

    sql = f"""
        SELECT
            f.file_sha256,
            f.file_id,
            f.original_name,
            f.file_size_bytes,
            f.created_at,
            f.source_channel,
            f.storage_status,
            f.visibility_scope,
            f.owner_user_id,
            f.folder_id,
            f.stored_path,
            f.storage_backend,
            f.storage_key,
            COALESCE(lf.folder_name, '根目录') AS folder_name,
            kd.doc_id,
            kd.index_status,
            COALESCE(kd.is_searchable, FALSE) AS is_searchable,
            (
                SELECT COUNT(DISTINCT skb.skill_id)
                FROM skill_kb_bindings skb
                JOIN kb_documents kd2 ON kd2.doc_id = skb.doc_id
                WHERE kd2.source_file_id = f.file_id
                  AND skb.enabled = TRUE
            ) AS skill_count,
            (
                SELECT COUNT(1)
                FROM chat_messages cm
                WHERE cm.attachment_ids_json IS NOT NULL
                  AND cm.attachment_ids_json LIKE ('%%' || f.file_id || '%%')
            ) AS chat_count,
            (
                SELECT COUNT(1)
                FROM review_case_files rcf
                WHERE rcf.file_id = f.file_id
            ) AS review_count
        FROM files f
        LEFT JOIN kb_documents kd ON kd.source_file_id = f.file_id
        LEFT JOIN library_folders lf ON lf.folder_id = f.folder_id
        WHERE f.visibility_scope = 'user'
          AND f.owner_user_id = %s
          AND f.lifecycle_status = 'active'
          AND f.source_channel IN {_PERSONAL_LIBRARY_SOURCE_SQL}
          {sha_sql}
          AND f.file_sha256 IN (
              SELECT file_sha256
              FROM files
              WHERE visibility_scope = 'user'
                AND owner_user_id = %s
                AND lifecycle_status = 'active'
                AND source_channel IN {_PERSONAL_LIBRARY_SOURCE_SQL}
                {sha_sql.replace("f.", "")}
              GROUP BY file_sha256
              HAVING COUNT(1) > 1
          )
        ORDER BY f.file_sha256, COALESCE(kd.is_searchable, FALSE) DESC, f.created_at DESC, f.file_id DESC
    """
    # params order follows SQL placeholders above
    query_params: list[Any] = [user_id]
    if file_sha256:
        query_params.append(file_sha256)
    query_params.append(user_id)
    if file_sha256:
        query_params.append(file_sha256)
    return [dict(row) for row in fetch_all(conn, sql, tuple(query_params))]


def list_duplicate_file_groups(
    conn,
    *,
    user_id: str,
) -> dict[str, Any]:
    """List active duplicate personal-library files grouped by SHA256."""
    rows = _list_duplicate_file_rows(conn, user_id=user_id)
    groups_by_sha: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups_by_sha.setdefault(str(row.get("file_sha256") or ""), []).append(row)

    groups: list[dict[str, Any]] = []
    duplicate_file_count = 0
    for sha256, items in groups_by_sha.items():
        ranked = sorted(items, key=_score_duplicate_candidate, reverse=True)
        keeper_id = str(ranked[0]["file_id"])
        files: list[dict[str, Any]] = []
        for item in ranked:
            skill_count = int(item.get("skill_count", 0) or 0)
            chat_count = int(item.get("chat_count", 0) or 0)
            review_count = int(item.get("review_count", 0) or 0)
            total_refs = skill_count + chat_count + review_count
            stored_file_exists, stored_file_error = _duplicate_scan_status_probe(item)
            files.append({
                "file_id": item["file_id"],
                "original_name": item["original_name"],
                "file_size_bytes": item["file_size_bytes"],
                "created_at": item["created_at"],
                "source_channel": item["source_channel"],
                "folder_id": item.get("folder_id"),
                "folder_name": item.get("folder_name") or "根目录",
                "doc_id": item.get("doc_id"),
                "index_status": item.get("index_status"),
                "is_searchable": bool(item.get("is_searchable")),
                "skill_count": skill_count,
                "chat_count": chat_count,
                "review_count": review_count,
                "reference_count": total_refs,
                "recommended_keep": item["file_id"] == keeper_id,
                "stored_file_exists": stored_file_exists,
                "stored_file_error": stored_file_error,
            })
        groups.append({
            "file_sha256": sha256,
            "sha_preview": sha256[:12],
            "duplicate_count": len(files),
            "duplicate_extra_count": max(0, len(files) - 1),
            "keeper_file_id": keeper_id,
            "display_name": files[0]["original_name"],
            "latest_created_at": files[0]["created_at"],
            "files": files,
        })
        duplicate_file_count += len(files)

    groups.sort(key=lambda item: str(item.get("latest_created_at") or ""), reverse=True)
    return {
        "groups": groups,
        "total_groups": len(groups),
        "total_files": duplicate_file_count,
        "total_duplicate_extras": sum(int(group["duplicate_extra_count"]) for group in groups),
    }


def archive_duplicate_file_groups(
    conn,
    *,
    user_id: str,
    file_sha256: Optional[str] = None,
) -> dict[str, Any]:
    """Archive duplicate personal-library files, keeping the best candidate in each group."""
    rows = _list_duplicate_file_rows(conn, user_id=user_id, file_sha256=file_sha256)
    groups_by_sha: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        groups_by_sha.setdefault(str(row.get("file_sha256") or ""), []).append(row)

    archived_files: list[dict[str, Any]] = []
    processed_groups = 0
    for sha256, items in groups_by_sha.items():
        ranked = sorted(items, key=_score_duplicate_candidate, reverse=True)
        keeper = ranked[0]
        to_archive = ranked[1:]
        if not to_archive:
            continue
        processed_groups += 1
        for item in to_archive:
            execute(
                conn,
                "UPDATE files SET lifecycle_status = 'archived' WHERE file_id = %s AND lifecycle_status = 'active'",
                (item["file_id"],),
            )
            archived_files.append({
                "file_id": item["file_id"],
                "original_name": item["original_name"],
                "file_sha256": sha256,
                "kept_file_id": keeper["file_id"],
            })

    if archived_files:
        conn.commit()

    return {
        "group_count": processed_groups,
        "archived_count": len(archived_files),
        "archived_files": archived_files,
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
        f"""SELECT f.*, kd.doc_id, kd.doc_type, kd.parse_status, kd.index_status, kd.parse_strategy,
                   kd.is_searchable, kd.graph_status,
                   kd.availability_state, kd.ingest_warning_codes_json,
                   kd.active_parse_run_id, kd.latest_parse_run_id, kd.active_retrieval_projection_id,
                   arp.status AS active_projection_status,
                   arp.stats_json AS active_projection_stats_json
            FROM files f
            LEFT JOIN kb_documents kd ON kd.source_file_id = f.file_id
            LEFT JOIN document_retrieval_projections arp
              ON arp.projection_id = kd.active_retrieval_projection_id
            WHERE f.file_id = %s
              AND COALESCE(f.source_channel, '') <> 'sentinel'
              AND {exclude_private_source_channels('f.source_channel')}
              AND {vis_sql}""",
        (file_id, *vis_params),
    )
    if not row:
        raise ValueError("FILE_NOT_FOUND")
    result = dict(row)
    _attach_latest_ingest_request_fields(conn, [result])
    return result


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
    """Delete the vector index after the backing file is marked deleted.

    Lexical chunks live in PostgreSQL and are deleted inside the caller's
    transaction; only Qdrant cannot roll back, so it runs after the commit.
    """
    try:
        from app.retrieval.vector_qdrant import delete_qdrant_by_doc
    except ImportError:  # pragma: no cover - optional vector backend dependency
        return
    delete_qdrant_by_doc(doc_id)


def mark_deleted_file_documents_unsearchable(conn, *, file_id: str) -> list[str]:
    """Align retained document records with their deleted backing file.

    Shared by deletion and historical repair. Never changes active/archived
    files, rows, index provenance or source snapshots; the caller owns commit.
    kb_documents has no file-lifecycle column: files remains authoritative.
    """
    rows = fetch_all(conn, """UPDATE kb_documents d SET is_searchable = FALSE
        FROM files f WHERE f.file_id = d.source_file_id AND f.file_id = %s
        AND f.lifecycle_status = 'deleted' AND d.is_searchable IS TRUE
        RETURNING d.doc_id""", (file_id,))
    return [str(row['doc_id']) for row in rows]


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
    if display_name is not None:
        # Source Q&A checks the document title against the file name it showed
        # the user; a rename must move both, or the document can no longer be read.
        execute(conn, "UPDATE kb_documents SET doc_title = %s WHERE source_file_id = %s", (display_name, file_id))
    conn.commit()

    row = get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
    return _serialize_library_file_row(row)


# ─── Soft delete ─────────────────────────────────────────────────────


def check_file_delete(conn, *, file_id: str, user_id: str, is_admin: bool = False, current_user=None) -> dict[str, Any]:
    """Read-only preflight; actual deletion rechecks the same rules."""
    row = get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
    _check_write_permission(row, user_id=user_id, is_admin=is_admin)
    if row["lifecycle_status"] == "deleted":
        raise ValueError("ALREADY_DELETED")
    references = _file_capability_references(conn, file_id=file_id, user_id=user_id,
                                             is_admin=is_admin, current_user=current_user)
    if references["delete_blockers"]:
        raise FileDeleteReferenced(references)
    return row


def file_delete_reference_advice(blockers):
    kinds = {item['reference_type'] for item in blockers}
    advice = []
    if kinds & {'version_attachment', 'basis_material', 'version_knowledge_scope'}:
        advice.append('能力版本保留此文件作为版本依据，修改当前版本不会解除旧版引用；请保留文件，确需清理时联系管理员核查版本引用。')
    if kinds & {'knowledge_source', 'sample', 'data_source'}:
        advice.append('请到引用它的能力中更换依据或移除绑定；仍有版本引用时需保留文件。')
    if 'running_binding_snapshot' in kinds:
        advice.append('请等待引用此文件的运行结束后重试。')
    if 'content_managed_asset' in kinds:
        advice.append('受管资产请通过内容发布管理处理。')
    return ''.join(advice)


class FileDeleteReferenced(ValueError):
    def __init__(self, references):
        super().__init__("FILE_REFERENCED")
        reasons = [item["reason"] for item in references["delete_blockers"]]
        self.detail = dict(code="FILE_REFERENCED", message="；".join(reasons) + "。" + file_delete_reference_advice(references["delete_blockers"]),
                           **references)


def soft_delete_file(
    conn,
    *,
    file_id: str,
    user_id: str,
    is_admin: bool = False,
    current_user=None,
) -> dict[str, Any]:
    """Soft-delete a file: lifecycle_status='deleted', record deleted_at."""
    row = check_file_delete(conn, file_id=file_id, user_id=user_id, is_admin=is_admin, current_user=current_user)

    now = utc_now_iso()
    # Delete marks the file and removes what makes it findable. The parsed
    # document aggregate stays as an inert record (as before 10-16): its
    # tables reference each other in cycles guarded by CHECK constraints, and a
    # generic row cascade failed after the index was already gone.
    from app.retrieval.pg_fts import delete_retrieval_chunks_by_doc
    # Confirmed-label readers lock document then file. Keep that order now
    # that deletion also updates the retained document, avoiding a lock cycle.
    doc_rows = fetch_all(conn, "SELECT doc_id FROM kb_documents WHERE source_file_id = %s FOR NO KEY UPDATE", (file_id,))
    for doc in doc_rows:
        delete_retrieval_chunks_by_doc(str(doc['doc_id']), conn=conn)
    execute(
        conn,
        "UPDATE files SET lifecycle_status = 'deleted' WHERE file_id = %s",
        (file_id,),
    )
    mark_deleted_file_documents_unsearchable(conn, file_id=file_id)
    conn.commit()
    vector_cleanup = "done"
    for doc in doc_rows:
        try:
            _delete_remote_doc_indexes(str(doc['doc_id']))
        except Exception:  # noqa: BLE001 - the delete is committed; never report it as failed
            # Deleted documents are outside every search scope; a leftover
            # vector is garbage for the orphan cleanup, not a visible result.
            logger.warning("vector index cleanup failed after file delete file_id=%s doc_id=%s",
                           file_id, doc['doc_id'], exc_info=True)
            vector_cleanup = "pending"
    return {
        "file_id": file_id,
        "lifecycle_status": "deleted",
        "deleted_at": now,
        "source_channel": row.get("source_channel"),
        "vector_cleanup": vector_cleanup,
    }


# ─── References ──────────────────────────────────────────────────────


def _file_capability_references(conn, *, file_id, user_id, is_admin=False, current_user=None):
    """One reference projection shared by details, preflight and DELETE.

    Enabled live bindings include drafts. Version provenance is retained even
    after live rebinding; completed run history alone does not block deletion.
    No content-hash guesses, bundle-directory scans or second reference table.
    """
    from app.services.skill_access_policy import is_skill_owner_or_admin, installed_published_version_id
    from app.services.general_workflow_v2_service import is_workflow_v2_definition, published_workflow_v2_doc_usage
    from app.schemas.auth import CurrentUser

    actor = current_user or CurrentUser(user_id, "admin" if is_admin else "member", "", "")
    refs = set()
    documents = {r["doc_id"] for r in fetch_all(
        conn, "SELECT doc_id FROM kb_documents WHERE source_file_id=%s", (file_id,))}
    for row in fetch_all(conn, """SELECT b.skill_id, b.binding_role FROM skill_kb_bindings b
        JOIN kb_documents d ON d.doc_id=b.doc_id
        WHERE d.source_file_id=%s AND b.enabled IS TRUE""", (file_id,)):
        refs.add((row["skill_id"], "sample" if row["binding_role"] == "sample" else "knowledge_source"))
    for row in fetch_all(conn, "SELECT skill_id FROM skill_data_tables WHERE source_file_id=%s AND enabled IS TRUE", (file_id,)):
        refs.add((row["skill_id"], "data_source"))
    checked_workflows = set()
    for version in fetch_all(conn, """SELECT skill_id, skill_md_file_id, method_source_doc_id,
        source_doc_ids_json, authoring_meta_json, compiled_dsl_json, is_published, runtime_mode
        FROM skill_versions"""):
        sid = version["skill_id"]
        if version.get("skill_md_file_id") == file_id:
            refs.add((sid, "version_attachment"))
        source_ids = loads_json(version.get("source_doc_ids_json"), []) or []
        if version.get("method_source_doc_id") in documents or documents.intersection(source_ids):
            refs.add((sid, "basis_material"))
        meta = loads_json(version.get("authoring_meta_json"), {}) or {}
        assets = (meta.get("bundle_assets") or {}).get("result_files") or []
        if any(a.get("source_file_id") == file_id for a in assets):
            refs.add((sid, "version_attachment"))
        # Published workflows already expose the canonical frozen-binding query.
        if documents and sid not in checked_workflows:
            checked_workflows.add(sid)
            if any(published_workflow_v2_doc_usage(conn, skill_id=sid, doc_id=did) for did in documents):
                refs.add((sid, "version_knowledge_scope"))
        # Drafts retain explicit document selections, before publication freezes
        # collection expansion. Do not invent a live expansion for draft folders.
        definition = loads_json(version.get("compiled_dsl_json"), {}) or {}
        if not version.get("is_published") and is_workflow_v2_definition(definition):
            for node in definition.get("nodes") or []:
                if node.get("type") != "knowledge_retrieval":
                    continue
                scope_refs = (node.get("config") or {}).get("scope_refs") or []
                if any(r.get("kind") == "document" and r.get("id") in documents for r in scope_refs):
                    refs.add((sid, "version_knowledge_scope"))
    for run in fetch_all(conn, """SELECT skill_id, bound_files_snapshot_json FROM general_runs
        WHERE status IN ('queued','running','pending') AND bound_files_snapshot_json IS NOT NULL"""):
        if any(f.get("file_id") == file_id for f in (loads_json(run["bound_files_snapshot_json"], []) or [])):
            refs.add((run["skill_id"], "running_binding_snapshot"))

    labels = dict(knowledge_source="知识库来源/依据资料", sample="示例资料", data_source="数据来源",
                  basis_material="能力版本依据资料", version_attachment="能力版本随附文件",
                  version_knowledge_scope="能力版本知识范围/绑定快照", running_binding_snapshot="运行中绑定快照")
    blockers = []
    hidden = {}
    visible_cache = {}
    for sid, kind in sorted(refs):
        if sid not in visible_cache:
            skill = fetch_one(conn, "SELECT skill_id,skill_name,owner_user_id,updated_by,visibility_scope,department_id FROM skills WHERE skill_id=%s", (sid,))
            visible = bool(skill) and (is_skill_owner_or_admin(skill, actor)
                or skill.get("visibility_scope") in {"shared", "system"}
                or (actor.is_department_head and actor.department and actor.department == skill.get("department_id"))
                or (actor.role == "member" and installed_published_version_id(conn, sid, user_id=user_id)))
            visible_cache[sid] = skill if visible else None
        skill = visible_cache[sid]
        if skill:
            blockers.append(dict(reference_type=kind, skill_id=sid, skill_name=skill["skill_name"], count=1,
                                 reason=f'被能力“{skill["skill_name"]}”引用（{labels[kind]}）'))
        else:
            hidden.setdefault(kind, set()).add(sid)
    for kind, ids in sorted(hidden.items()):
        blockers.append(dict(reference_type=kind, count=len(ids),
                             reason=f"被 {len(ids)} 个无权查看的能力引用（{labels[kind]}）"))
    # Content deployment owns these exact target references, including retired
    # managed rows. Never return deployment keys, payloads or target paths.
    managed = fetch_all(conn, """SELECT 1 FROM content_managed_assets m
        WHERE m.target_refs_json::jsonb ->> 'file_id' = %s
           OR m.target_refs_json::jsonb ->> 'kb_doc_id' = ANY(%s)""", (file_id, list(documents)))
    if managed:
        blockers.append(dict(reference_type="content_managed_asset", count=len(managed),
                             reason="属于内容发布受管资产"))
    return dict(skill_count=len({sid for sid, _ in refs}), delete_blockers=blockers)


def get_file_references(
    conn,
    *,
    file_id: str,
    user_id: str,
    is_admin: bool = False,
    current_user=None,
) -> dict[str, Any]:
    """Get reference counts for a file across skills, chat, reviews, and 文档知识."""
    # Verify file is visible to user
    row = get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)

    capability_references = _file_capability_references(
        conn, file_id=file_id, user_id=user_id, is_admin=is_admin, current_user=current_user,
    )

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

    # 文档知识 references. This read-only path has no intake form to read a
    # source_authority from, so it can only ever report an *exact* binding;
    # a matching content hash surfaces as identity_unproven and is deliberately
    # excluded from the count that drives the delete/archive confirmation.
    from app.services.document_distillation_pipeline import WORKBENCH_ROOT
    from app.services.document_distillation_workspace_service import (
        resolve_document_knowledge_for_file,
    )

    knowledge = resolve_document_knowledge_for_file(
        conn,
        WORKBENCH_ROOT,
        file_id=file_id,
        owner_user_id=str(row.get("owner_user_id") or ""),
    )

    return {
        "file_id": file_id,
        **capability_references,
        "chat_count": chat_count,
        "review_count": review_count,
        "document_knowledge_count": int(knowledge.get("exact_document_count") or 0),
        "document_knowledge_document_id": knowledge.get("document_id"),
        "document_knowledge_relationship_status": knowledge.get("relationship_status"),
        "document_knowledge_run_id": knowledge.get("run_id"),
        # Lets the UI tell "retry this run" apart from "this failed for good",
        # which are both relationship_status=recoverable_run.
        "document_knowledge_run_state": knowledge.get("run_state"),
    }


# ─── Reprocess ───────────────────────────────────────────────────────


_EXPLICIT_TARGET_PARSE_STRATEGIES = frozenset({"mineru_table_first"})


def reprocess_file(
    conn,
    *,
    file_id: str,
    user_id: str,
    is_admin: bool = False,
    target_parse_strategy: str | None = None,
    text_supplement_ack: dict | None = None,
    expected_active_pair: dict | None = None,
) -> dict[str, Any]:
    """Re-trigger ingest for a file.

    Two branches:
    - Existing kb_document: use reparse semantics (enqueue failure → restore old state)
    - No kb_document: create placeholder + enqueue (new upload semantics)

    ``target_parse_strategy`` is the operator-facing "使用 MinerU 精确重建"
    control (plan step B.5): the only accepted value is
    ``mineru_table_first``, and only for a library PDF. It is never an
    automatic upgrade — the default library strategy is already fixed by
    ``resolve_library_pdf_default_strategy`` at first ingest.
    """
    row = get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
    _check_write_permission(row, user_id=user_id, is_admin=is_admin)
    if row.get("source_channel") == "chat_artifact":
        raise ValueError("REPROCESS_UNSUPPORTED_FOR_CHAT_ARTIFACT")
    stored_path = row["stored_path"]
    structured_runtime_name = first_structured_runtime_file_name([
        str(row.get("original_name") or ""),
        str(row.get("storage_key") or ""),
        str(stored_path or ""),
    ])
    if structured_runtime_name:
        raise ValueError(f"STRUCTURED_RUNTIME_FILE_NOT_DOCUMENT:{structured_runtime_name}")

    if target_parse_strategy is not None:
        if target_parse_strategy not in _EXPLICIT_TARGET_PARSE_STRATEGIES:
            raise ValueError("UNSUPPORTED_TARGET_PARSE_STRATEGY")
        # Parse policy is based on the user-visible filename. Never infer the
        # document type from the physical storage path, which is not metadata.
        is_pdf = Path(str(row.get("original_name") or "")).suffix.lower() == ".pdf"
        if not is_pdf:
            raise ValueError("TARGET_PARSE_STRATEGY_REQUIRES_PDF")
        from app.services.system_settings_service import LIBRARY_MINERU_DEFAULT_SOURCE_CHANNELS
        if row.get("source_channel") not in LIBRARY_MINERU_DEFAULT_SOURCE_CHANNELS:
            raise ValueError("TARGET_PARSE_STRATEGY_REQUIRES_LIBRARY_PDF")

    doc = fetch_one(
        conn,
        """SELECT doc_id, parse_status, index_status, parse_strategy,
                  active_parse_run_id, latest_parse_run_id
             FROM kb_documents WHERE source_file_id = %s""",
        (file_id,),
    )

    if row.get("source_channel") == "document_distillation" and not (
        doc and (doc.get("active_parse_run_id") or doc.get("latest_parse_run_id"))
    ):
        # Pre-convergence, this file's index of record was 文档知识
        # (document_parse_runs + document_source), so a generic library ingest
        # would have built a second, unrelated index over the same bytes. Once
        # the file has a canonical parse run there is only one index left and
        # reparse is the正常 path; until then it still belongs to the workbench.
        raise ValueError("REPROCESS_UNSUPPORTED_FOR_DOCUMENT_KNOWLEDGE")

    if doc:
        from app.services.text_supplement_service import guard_reparse

        supplement_intent = "mineru_rebuild" if target_parse_strategy else "library_reprocess"
        guard_reparse(
            conn,
            doc["doc_id"],
            intent=supplement_intent,
            ack=text_supplement_ack,
            expected_active_pair=expected_active_pair,
            actor_user_id=user_id,
        )
        # Existing doc → explicit reparse: a new parse version even when the
        # bytes and the policy are unchanged (D2), so a fixed parser/builder can
        # produce a roll-back-able version.
        doc_id = doc["doc_id"]
        from app.services.kb_service import (
            IngestEnqueueError,
            _check_doc_ingest_lock,
            enqueue_canonical_ingest,
        )
        from app.services.document_ingest_contract import OPERATION_REPARSE
        from app.services.document_ingest_request_service import IngestRequestConflict

        if _check_doc_ingest_lock(conn, doc_id):
            raise ValueError("CONFLICT:文档正在处理中，请稍后重试")

        old_parse = doc["parse_status"]
        old_strategy = doc.get("parse_strategy")
        old_error_row = fetch_one(conn, "SELECT last_parse_error_text FROM kb_documents WHERE doc_id = %s", (doc_id,))
        old_error = (old_error_row or {}).get("last_parse_error_text")

        if target_parse_strategy is not None:
            execute(conn, """UPDATE kb_documents SET parse_status = 'pending',
                parse_strategy = %s, last_parse_error_text = NULL, status_updated_at = NOW()
                WHERE doc_id = %s""", (target_parse_strategy, doc_id))
        else:
            execute(conn, """UPDATE kb_documents SET parse_status = 'pending',
                last_parse_error_text = NULL, status_updated_at = NOW()
                WHERE doc_id = %s""", (doc_id,))
        conn.commit()

        try:
            result = enqueue_canonical_ingest(
                conn,
                doc_id=doc_id,
                operation_kind=OPERATION_REPARSE,
                created_by=f"library_reprocess:{user_id}",
                job_action="reprocess",
                text_supplement_ack=text_supplement_ack,
                expected_active_pair=expected_active_pair,
                reparse_intent=supplement_intent,
            )
        except IngestRequestConflict as exc:
            conn.rollback()
            # A conflicting request was created by another worker between the
            # lock check and our enqueue. Restore the exact visible state we
            # changed before surfacing the conflict; otherwise a stale
            # ``pending`` label would falsely imply that *this* action queued
            # work, and the explicit MinerU choice could leak into it.
            execute(conn, """UPDATE kb_documents SET parse_status = %s, parse_strategy = %s,
                last_parse_error_text = %s, active_job_id = NULL, status_updated_at = NOW()
                WHERE doc_id = %s""", (old_parse, old_strategy, old_error, doc_id))
            conn.commit()
            raise ValueError("CONFLICT:文档正在处理中，请稍后重试") from exc
        except IngestEnqueueError:
            # Restore the previous parse state: the active version is untouched
            # either way, but the UI must not be left claiming "processing".
            execute(conn, """UPDATE kb_documents SET parse_status = %s, parse_strategy = %s,
                last_parse_error_text = %s, active_job_id = NULL, status_updated_at = NOW()
                WHERE doc_id = %s""",
                (old_parse, old_strategy, old_error, doc_id))
            conn.commit()
            raise

        deferred = result.get("status") == "deferred"
        return {
            "file_id": file_id,
            "doc_id": doc_id,
            "index_status": "ingest_deferred" if deferred else doc["index_status"],
            "parse_status": "pending",
            "is_searchable": False,
            "source_channel": row.get("source_channel"),
            "ingest_request_id": result.get("request_id"),
        }
    else:
        # No doc → create placeholder + enqueue (new upload semantics)
        from app.services.upload_service import create_pending_kb_document
        file_record = {
            "file_id": file_id,
            "original_name": row["original_name"],
            "stored_path": stored_path,
            "storage_backend": row.get("storage_backend"),
            "storage_key": row.get("storage_key"),
            "storage_status": row.get("storage_status"),
            "visibility_scope": row["visibility_scope"],
            "owner_user_id": row["owner_user_id"],
            "source_channel": row.get("source_channel", "library_upload"),
        }
        doc_meta = create_pending_kb_document(
            conn, file_record=file_record, parse_strategy_override=target_parse_strategy,
        )
        doc_id = doc_meta["doc_id"]

        from app.services.ingest_service import enqueue_library_ingest
        index_status = enqueue_library_ingest(conn, doc_id=doc_id)

        return {
            "file_id": file_id,
            "doc_id": doc_id,
            "index_status": index_status,
            "parse_status": "pending",
            "is_searchable": False,
            "source_channel": row.get("source_channel"),
        }
