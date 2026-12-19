"""Unified library API — file upload, list, patch, delete, references, reprocess, folders,
and file-bindings facade for Skill ↔ File binding.

Upload:  POST /api/v1/library/files/upload
Files:   GET /files, GET /files/{id}, PATCH /files/{id}, DELETE /files/{id}
         GET /files/{id}/references, POST /files/{id}/reprocess
         GET /files/{id}/download, GET /files/{id}/text-preview
Folders: GET /folders, POST /folders, PATCH /folders/{id}, DELETE /folders/{id}
Bindings: GET /skills/{id}/file-bindings, POST /skills/{id}/file-bindings,
          DELETE /skills/{id}/file-bindings/{bid}
"""
from __future__ import annotations

import logging
import re
import mimetypes
import urllib.parse
from datetime import date, datetime, timezone
from uuid import UUID
from pathlib import Path, PurePosixPath
from typing import Any, Optional, Literal

from fastapi import APIRouter, Body, Depends, File, Form, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from app.api.deps import get_db, get_user_id, get_current_user, require_role, get_is_admin
from app.api.reference_source_access import (
    REFERENCE_SOURCE_CACHE_CONTROL, read_library_file, reference_source_read,
)
from app.core.config import get_settings
from app.core.storage import StorageKeyError, require_local_path, resolve_legacy_stored_path
from app.core.advisory_locks import StorageMaintenanceLocked
from app.schemas.document_identity import IdentityMutation, SourceVersionMutation, IdentityPrecheckBatch
from app.services import document_source_version_service as source_version_service
from app.services import document_identity_service as identity_service
from app.schemas.auth import CurrentUser
from app.schemas.common import fail, ok

logger = logging.getLogger(__name__)


def _assert_skill_access(conn, skill_id: str, current_user: CurrentUser) -> None:
    """Check that the caller owns the skill or is admin. Raises 403 otherwise."""
    from app.core.database import fetch_one
    skill = fetch_one(conn, "SELECT owner_user_id, updated_by FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(404, "skill not found")
    owner = skill.get("owner_user_id") or skill.get("updated_by")
    if current_user.role == "admin":
        return
    if owner == current_user.user_id:
        return
    raise HTTPException(403, "can only manage bindings/files for your own skills")


def _is_unique_violation(exc: Exception) -> bool:
    """Check if exception is a database unique constraint violation."""
    import psycopg.errors
    cause = exc.__cause__ or exc
    return isinstance(cause, psycopg.errors.UniqueViolation) or isinstance(exc, psycopg.errors.UniqueViolation)
from app.services.ingest_service import (
    enqueue_library_ingest,
    extract_inline_context,
    store_inline_context,
)
from app.services.storage_integrity_service import (
    archive_strict_incompatible_files,
    build_storage_scan_notes,
    get_storage_integrity_overview,
    scan_storage_integrity,
    StorageIntegrityScanNotesError,
)
from app.services.library_file_service import (
    archive_duplicate_file_groups,
    get_file_or_raise,
    get_file_references,
    list_duplicate_file_groups,
    list_library_files,
    patch_library_file,
    reprocess_file,
    refresh_storage_status_for_rows,
    _attach_document_knowledge_summary,
    _attach_document_source_qa_summary,
    _attach_latest_ingest_request_fields,
    _serialize_library_file_row,
    soft_delete_file,
    FileDeleteReferenced,
    check_file_delete,
)
from app.services.document_knowledge_availability_service import (
    resolve_document_knowledge_availability,
)
from app.services.document_parsed_content_service import (
    ParsedContentError,
    get_document_structure,
    get_figure_content,
    get_structure_candidate,
    get_table_content,
    list_parsed_content,
    render_figure_asset,
    render_structure_candidate_asset,
    review_figure_structure,
)
from app.services import document_local_table_repair as local_table
from app.services.document_local_table_repair import LocalTableConfirmation, LocalTableDraft
from app.services.document_structure_repair_service import (
    DocumentStructureRepairError,
    create_figure_graph_structure_repair,
    create_table_structure_repair,
    get_structure_repair,
)
from app.services.library_folder_service import (
    create_folder,
    delete_folder,
    get_or_create_folder,
    folder_file_totals,
    list_folders,
    move_folder,
    rename_folder,
)
from app.services.file_binding_service import (
    create_file_binding,
    delete_file_binding,
    list_file_bindings,
)
from app.services.library_saved_artifact_service import (
    list_saved_artifacts,
    save_artifact_to_library,
)
from app.services.upload_service import (
    build_upload_response,
    create_pending_kb_document,
    reject_structured_runtime_documents,
    resolve_uploaded_file_id,
    save_uploaded_files,
)
from app.services.chat_service import create_session
from app.services.library_document_chat_service import (
    resolve_library_document_chat_context,
)

router = APIRouter(prefix="/library", tags=["library"])


SYSTEM_KB_CATEGORY = "system_knowledge_base"
SYSTEM_KB_SOURCE_CHANNEL = "system_kb_upload"


def _system_kb_enabled() -> bool:
    return bool(get_settings().feature_system_kb_tab)


def _ensure_system_kb_enabled() -> None:
    if not _system_kb_enabled():
        raise HTTPException(status_code=503, detail="FEATURE_DISABLED")


def _is_system_kb_category(category: Optional[str]) -> bool:
    return category == SYSTEM_KB_CATEGORY


def _is_system_kb_scope(scope: Optional[str]) -> bool:
    return scope == "system_kb"


def _audit_system_kb_event(event: str, **payload: Any) -> None:
    operation = payload.get("operation") or event.removeprefix("system_kb_")
    logger.info(
        "system_kb_event %s",
        {
            "event": event,
            "operation": operation,
            "ts": datetime.now(timezone.utc).isoformat(),
            **payload,
        },
    )


def _is_system_kb_file_row(row: Optional[dict[str, Any]]) -> bool:
    return bool(row and row.get("source_channel") == SYSTEM_KB_SOURCE_CHANNEL)


def _audit_system_kb_file_failure(
    event: str,
    *,
    user_id: str,
    file_id: str,
    before_row: Optional[dict[str, Any]],
    error_code: str,
    operation: Optional[str] = None,
) -> None:
    if not _is_system_kb_file_row(before_row):
        return
    extra: dict[str, Any] = {}
    if operation:
        extra["operation"] = operation
    _audit_system_kb_event(
        event,
        user_id=user_id,
        file_id=file_id,
        before_state={
            "original_name": (before_row or {}).get("original_name"),
            "folder_id": (before_row or {}).get("folder_id"),
            "lifecycle_status": (before_row or {}).get("lifecycle_status"),
        },
        after_state=None,
        result_status="failed",
        error_code=error_code,
        **extra,
    )


def _lookup_file_for_flag(conn, file_id: str) -> Optional[dict[str, Any]]:
    from app.core.database import fetch_one
    row = fetch_one(
        conn,
        """SELECT file_id, original_name, folder_id, lifecycle_status, source_channel
           FROM files WHERE file_id = %s""",
        (file_id,),
    )
    return dict(row) if row else None


def _lookup_folder_for_flag(conn, folder_id: str) -> Optional[dict[str, Any]]:
    from app.core.database import fetch_one
    row = fetch_one(
        conn,
        """SELECT folder_id, folder_name, parent_folder_id, visibility_scope, deleted_at
           FROM library_folders WHERE folder_id = %s""",
        (folder_id,),
    )
    return dict(row) if row else None


def _ensure_system_kb_file_write_enabled(conn, file_id: str) -> Optional[dict[str, Any]]:
    row = _lookup_file_for_flag(conn, file_id)
    if row and row.get("source_channel") == SYSTEM_KB_SOURCE_CHANNEL:
        _ensure_system_kb_enabled()
    return row


def _ensure_system_folder_write_enabled(conn, folder_id: str) -> Optional[dict[str, Any]]:
    row = _lookup_folder_for_flag(conn, folder_id)
    if row and row.get("visibility_scope") == "system":
        _ensure_system_kb_enabled()
    return row


# ─── Path validation ────────────────────────────────────────────────

# Pattern to reject control characters and null bytes
_UNSAFE_PATH_RE = re.compile(r"[\x00-\x1f\x7f]")


def _validate_relative_path(rp: str) -> str:
    """Validate a relative_path from browser directory upload.

    Uses PurePosixPath for syntax-only validation (no filesystem access).
    Rejects absolute paths, '..' components, control chars, empty segments.
    Returns the cleaned path string.
    """
    if not rp or _UNSAFE_PATH_RE.search(rp):
        raise ValueError(f"INVALID_PATH:{rp}")

    p = PurePosixPath(rp)
    if p.is_absolute():
        raise ValueError(f"ABSOLUTE_PATH_REJECTED:{rp}")
    for part in p.parts:
        if part == "..":
            raise ValueError(f"PARENT_TRAVERSAL_REJECTED:{rp}")
        if not part:
            raise ValueError(f"EMPTY_SEGMENT:{rp}")
    return str(p)


def _resolve_folder_for_relative_path(
    conn,
    *,
    relative_path: str,
    base_folder_id: Optional[str],
    visibility_scope: str,
    user_id: str,
    is_admin: bool,
) -> Optional[str]:
    """Resolve or create folder hierarchy from a relative_path's directory parts.

    Returns the folder_id for the file's immediate parent folder,
    or base_folder_id if relative_path has no directory components.
    """
    p = PurePosixPath(relative_path)
    dir_parts = list(p.parent.parts)
    if not dir_parts or dir_parts == ['.']:
        return base_folder_id

    current_parent = base_folder_id
    for part in dir_parts:
        folder = get_or_create_folder(
            conn,
            user_id=user_id,
            is_admin=is_admin,
            folder_name=part,
            parent_folder_id=current_parent,
            visibility_scope=visibility_scope,
        )
        current_parent = folder["folder_id"]

    return current_parent


@router.post("/files/upload")
def upload_library_files(
    files: list[UploadFile] = File(...),
    folder_id: Optional[str] = Form(default=None),
    visibility_scope: Optional[str] = Form(default=None),
    library_category: Optional[str] = Form(default=None),
    doc_type: Optional[str] = Form(default=None),
    skip_dedup: Optional[str] = Form(default=None),
    upload_origin: Optional[str] = Form(default=None),
    version_label: Optional[str] = Form(default=None),
    effective_date: Optional[date] = Form(default=None),
    kb_tier: Optional[str] = Form(default=None),
    department_id: Optional[str] = Form(default=None),
    relative_paths: Optional[list[str]] = Form(default=None, alias="relative_paths[]"),
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """Upload files to the unified library.

    Returns stable contract: files[] with file_id, doc status, etc.
    Plus summary, skipped[], failed[] for upload results.
    """
    if not files:
        raise HTTPException(status_code=400, detail="files is required")

    effective_origin = upload_origin or "library"
    if effective_origin not in {"library", "kb", "chat", "case", "sandbox", "authoring_form"}:
        raise HTTPException(status_code=422, detail="invalid upload_origin")

    is_authoring_upload = effective_origin == "authoring_form"
    if is_authoring_upload:
        # The form needs original assets before any skill/version exists.
        # Keep ordinary document uploads unchanged; never route through the
        # published-skill script writer or execute/ingest uploaded assets.
        from app.services.upload_service import ALLOWED_EXTENSIONS
        if visibility_scope not in (None, "user") or _is_system_kb_category(library_category):
            raise HTTPException(status_code=400, detail="AUTHORING_UPLOAD_USER_SCOPE_REQUIRED")
        for file in files:
            if Path(file.filename or "").suffix.lower() not in ALLOWED_EXTENSIONS | _ALLOWED_SCRIPT_EXTENSIONS:
                raise HTTPException(status_code=400, detail="UNSUPPORTED_EXTENSION")

    if effective_origin in {"case", "sandbox"}:
        file_ids: list[str] = []
        for file in files:
            try:
                result = save_uploaded_files(
                    conn,
                    files=[file],
                    user_id=user_id,
                    source_channel="legacy",
                    skip_dedup=True,
                )
            except ValueError as exc:
                msg = str(exc)
                if msg.startswith(("EMPTY_FILE:", "FILE_TOO_LARGE:")):
                    raise HTTPException(status_code=400, detail=msg) from exc
                raise
            file_ids.append(resolve_uploaded_file_id(result))
        return ok({"file_ids": file_ids})

    is_kb_upload = (effective_origin == "kb")
    is_system_kb_upload = _is_system_kb_category(library_category)
    if is_kb_upload and is_system_kb_upload:
        raise HTTPException(status_code=400, detail="KB_UPLOAD_CATEGORY_CONFLICT")
    if is_system_kb_upload:
        _ensure_system_kb_enabled()
        if not is_admin:
            _audit_system_kb_event(
                "system_kb_write_denied",
                user_id=user_id,
                operation="upload",
                error_code="SYSTEM_KB_WRITE_DENIED",
            )
            raise HTTPException(status_code=403, detail="SYSTEM_KB_WRITE_DENIED")
    if is_kb_upload and not is_admin:
        raise HTTPException(status_code=403, detail="ADMIN_REQUIRED_FOR_KB_UPLOAD")
    if is_kb_upload:
        reject_structured_runtime_documents(files)
        if folder_id:
            raise HTTPException(status_code=400, detail="KB_UPLOAD_FOLDER_NOT_SUPPORTED")
        if relative_paths is not None:
            raise HTTPException(status_code=400, detail="KB_UPLOAD_RELATIVE_PATHS_NOT_SUPPORTED")
        if visibility_scope and visibility_scope != "system":
            raise HTTPException(status_code=400, detail="KB_UPLOAD_VISIBILITY_SCOPE_MUST_BE_SYSTEM")
        if kb_tier and kb_tier not in ("system", "department", "personal"):
            raise HTTPException(status_code=400, detail="kb_tier must be system/department/personal")
        if kb_tier == "department" and not department_id:
            raise HTTPException(status_code=400, detail="department_id required when kb_tier=department")
        if kb_tier in ("system", "personal") and department_id:
            department_id = None

    # Defaults
    effective_scope = "system" if (is_system_kb_upload or is_kb_upload) else (visibility_scope or "user")
    effective_doc_type = doc_type or ("guideline" if is_kb_upload else "other")
    # Parse skip_dedup: form fields are strings, handle bool-like values
    effective_skip_dedup = False if is_kb_upload else _parse_bool_form(skip_dedup, default=True)
    effective_check_extension = not (is_kb_upload or is_authoring_upload)

    # Validate scope
    if effective_scope not in ("system", "user"):
        raise HTTPException(status_code=400, detail="visibility_scope must be 'system' or 'user'")

    # Admin guard for system scope
    if effective_scope == "system" and not is_admin:
        raise HTTPException(status_code=403, detail="ADMIN_REQUIRED_FOR_SYSTEM_SCOPE")

    # Validate doc_type
    valid_doc_types = {
        "guideline",
        "paper",
        "consensus",
        "drug_label",
        "policy",
        "other",
    }
    if effective_doc_type not in valid_doc_types:
        raise HTTPException(status_code=400, detail="invalid doc_type")

    is_chat_upload = (effective_origin == "chat")
    effective_source_channel = (
        "kb_upload"
        if is_kb_upload
        else (
            SYSTEM_KB_SOURCE_CHANNEL
            if is_system_kb_upload
            else ("chat_upload" if is_chat_upload else (
                "authoring_form_upload" if is_authoring_upload else "library_upload"
            ))
        )
    )
    effective_kb_tier = (
        (kb_tier or "system")
        if is_kb_upload
        else ("system" if effective_scope == "system" else "personal")
    )

    # Validate relative_paths
    if relative_paths is not None:
        if len(relative_paths) != len(files):
            raise HTTPException(
                status_code=400,
                detail=f"relative_paths[] length ({len(relative_paths)}) must match files[] length ({len(files)})"
            )
        # Validate each path
        try:
            relative_paths = [_validate_relative_path(rp) for rp in relative_paths]
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    # Validate folder_id if provided: existence, scope match, and write permission
    if folder_id:
        from app.core.database import fetch_one
        folder_row = fetch_one(conn, """
            SELECT folder_id, visibility_scope, owner_user_id FROM library_folders
            WHERE folder_id = %s AND deleted_at IS NULL
        """, (folder_id,))
        if not folder_row:
            raise HTTPException(status_code=404, detail="FOLDER_NOT_FOUND")
        if folder_row["visibility_scope"] != effective_scope:
            raise HTTPException(status_code=400, detail="FOLDER_SCOPE_MISMATCH")
        # Write-access check: admin can write to any folder (global superadmin)
        # system folders require admin, user folders require ownership (non-admin)
        if not is_admin:
            folder_scope = folder_row["visibility_scope"]
            if folder_scope == "system":
                raise HTTPException(status_code=403, detail="PERMISSION_DENIED")
            if folder_row["owner_user_id"] != user_id:
                raise HTTPException(status_code=403, detail="PERMISSION_DENIED")

    # Determine owner: admin writing to another user's folder inherits that folder's owner
    if is_kb_upload:
        effective_owner = "system"
    elif effective_scope == "system":
        effective_owner = "system"
    elif folder_id and is_admin and folder_row and folder_row["owner_user_id"] != user_id:
        effective_owner = folder_row["owner_user_id"]
    else:
        effective_owner = user_id

    # Process files — handle relative_paths to create folder hierarchy
    if relative_paths and not effective_skip_dedup:
        # skip_dedup=false: upload one-by-one with atomic semantics.
        # Each file gets its own folder resolution
        all_uploaded = []
        try:
            for i, file in enumerate(files):
                rp = relative_paths[i] if relative_paths else None
                target_folder = folder_id
                if rp:
                    target_folder = _resolve_folder_for_relative_path(
                        conn, relative_path=rp, base_folder_id=folder_id,
                        visibility_scope=effective_scope, user_id=user_id, is_admin=is_admin,
                    )
                batch = save_uploaded_files(
                    conn, files=[file], user_id=user_id,
                    source_channel=effective_source_channel,
                    visibility_scope=effective_scope,
                    owner_user_id=effective_owner,
                    folder_id=target_folder,
                    skip_dedup=False,
                    dedup_as_success=is_system_kb_upload,
                    check_extension=effective_check_extension,
                    relative_paths=[rp] if rp else None,
                )
                all_uploaded.extend(batch.uploaded)
        except ValueError as e:
            msg = str(e)
            if msg.startswith(("UNSUPPORTED_EXTENSION:", "EMPTY_FILE:", "FILE_TOO_LARGE:")):
                raise HTTPException(status_code=400, detail=msg)
            raise
        # Build combined result
        from app.services.upload_service import UploadBatchResult
        result = UploadBatchResult(uploaded=all_uploaded, skipped=[], failed=[])
    elif relative_paths:
        # skip_dedup=true (library mode): upload first, then resolve folder only for accepted files
        from app.services.upload_service import UploadBatchResult
        from app.core.database import execute as db_execute
        result = UploadBatchResult()
        for i, file in enumerate(files):
            rp = relative_paths[i]
            try:
                # Upload to base folder first (dedup/extension checks happen here)
                batch = save_uploaded_files(
                    conn, files=[file], user_id=user_id,
                    source_channel=effective_source_channel,
                    visibility_scope=effective_scope,
                    owner_user_id=effective_owner,
                    folder_id=folder_id,
                    skip_dedup=effective_skip_dedup,
                    dedup_as_success=is_system_kb_upload,
                    check_extension=effective_check_extension,
                    relative_paths=[rp],
                )
                # Only resolve subfolder path if the file was actually uploaded
                if batch.uploaded and rp:
                    target_folder = _resolve_folder_for_relative_path(
                        conn, relative_path=rp, base_folder_id=folder_id,
                        visibility_scope=effective_scope, user_id=user_id, is_admin=is_admin,
                    )
                    if target_folder != folder_id:
                        for rec in batch.uploaded:
                            db_execute(conn, "UPDATE files SET folder_id = %s WHERE file_id = %s",
                                       (target_folder, rec["file_id"]))
                            rec["folder_id"] = target_folder
                result.uploaded.extend(batch.uploaded)
                result.deduped.extend(batch.deduped)
                result.skipped.extend(batch.skipped)
                result.failed.extend(batch.failed)
            except ValueError as e:
                msg = str(e)
                if msg.startswith(("UNSUPPORTED_EXTENSION:", "EMPTY_FILE:", "FILE_TOO_LARGE:")):
                    raise HTTPException(status_code=400, detail=msg)
                raise
    else:
        # No relative_paths: standard batch upload
        try:
            result = save_uploaded_files(
                conn, files=files, user_id=user_id,
                source_channel=effective_source_channel,
                visibility_scope=effective_scope,
                owner_user_id=effective_owner,
                folder_id=folder_id,
                skip_dedup=effective_skip_dedup,
                dedup_as_success=is_system_kb_upload,
                check_extension=effective_check_extension,
            )
        except ValueError as e:
            msg = str(e)
            if msg.startswith("UNSUPPORTED_EXTENSION:") or msg.startswith("EMPTY_FILE:") or msg.startswith("FILE_TOO_LARGE:"):
                raise HTTPException(status_code=400, detail=msg)
            raise

    # Request-time extraction belongs only to temporary Chat attachments. A
    # durable Library upload ends after the original file is saved and the
    # canonical ingest request is queued; OCR, parsing, chunking and indexing
    # all run in the worker. Keeping even "fast" non-PDF extraction here would
    # blur that boundary and let document size stall the upload response again.
    # Commit after each file so results survive even if client disconnects.
    chat_pdf_fast_status: dict[str, dict[str, Any]] = {}
    for rec in result.uploaded:
        if not is_chat_upload:
            continue
        file_name = str(
            rec.get("original_name")
            or rec.get("storage_key")
            or rec.get("stored_path")
            or ""
        )
        is_pdf = Path(file_name).suffix.lower() == ".pdf"
        pdf_mode = "text_layer_only" if (is_chat_upload and is_pdf) else "legacy"
        inline_ctx = extract_inline_context(require_local_path(rec), pdf_mode=pdf_mode)
        if inline_ctx:
            store_inline_context(conn, file_id=rec["file_id"], inline_context=inline_ctx)
            conn.commit()
        if is_chat_upload and is_pdf:
            # The request has already finished the only work a temporary Chat
            # PDF is allowed to do. Return the terminal fast-path result so
            # the composer can send immediately, rather than waiting for its
            # first two-second status poll.
            ready = bool((inline_ctx or "").strip())
            chat_pdf_fast_status[str(rec["file_id"])] = {
                "parse_status": "ready" if ready else "fast_text_unavailable",
                "is_ready": ready,
                "progress": 100,
                "source_kind": "temporary_chat_pdf",
                "parse_quality": "text_layer_fast" if ready else None,
                "readiness_reason": None if ready else "fast_text_unavailable",
            }

    # Create placeholder kb_documents and enqueue async ingest.
    # Chat uploads stay session-only: no kb_documents row, no ingest queue task,
    # no durable OCR/MinerU parse — they only ever get the inline text extracted
    # above. Form attachments keep only their original bytes. Durable Library
    # documents get their canonical strategy from
    # create_pending_kb_document itself.
    from app.services.kb_service import IngestEnqueueError
    enqueue_failed: list[dict] = []
    enqueue_failed_file_ids: set[str] = set()
    # Every form attachment is a raw capability asset, regardless of suffix.
    # Only an explicit later library/KB operation may make it a document.
    document_uploads = [] if is_authoring_upload else result.uploaded
    if not is_chat_upload:
        for rec in document_uploads:
            doc_meta = create_pending_kb_document(
                conn, file_record=rec, doc_type=effective_doc_type,
                version_label=version_label,
                effective_date=effective_date.isoformat() if effective_date else None,
                kb_tier=effective_kb_tier,
                department_id=department_id,
            )
            try:
                enqueue_library_ingest(
                    conn, doc_id=doc_meta["doc_id"],
                )
            except IngestEnqueueError as exc:
                original_name = rec.get("original_name", "")
                failure = {
                    "original_name": original_name,
                    "reason": "queue_unavailable",
                }
                if is_kb_upload:
                    failure.update({
                        "doc_id": exc.doc_id or doc_meta["doc_id"],
                        "file_name": original_name,
                        "error": "任务队列不可用",
                    })
                enqueue_failed.append(failure)
                enqueue_failed_file_ids.add(rec.get("file_id", ""))

    response_source_records = result.uploaded + result.deduped
    all_response_files = build_upload_response(conn, response_source_records)
    if is_chat_upload:
        for entry in all_response_files:
            fast_status = chat_pdf_fast_status.get(str(entry.get("file_id") or ""))
            if fast_status:
                entry.update(fast_status)
    # Exclude enqueue-failed files from the success list so frontend doesn't
    # show the same file in both success and failure sections
    if enqueue_failed_file_ids:
        response_files = [f for f in all_response_files if f.get("file_id") not in enqueue_failed_file_ids]
    else:
        response_files = all_response_files

    summary = {
        "received": len(files),
        "accepted": len(response_source_records),
        "uploaded": len(result.uploaded),
        "deduped": len(result.deduped),
        "skipped_duplicate": sum(1 for s in result.skipped if s.get("reason") == "skipped_duplicate"),
        "skipped_unsupported": sum(1 for s in result.skipped if s.get("reason") == "skipped_unsupported"),
        "skipped_empty": sum(1 for s in result.skipped if s.get("reason") == "skipped_empty"),
        "failed": len(result.failed) + len(enqueue_failed),
    }

    from fastapi.responses import JSONResponse
    from app.schemas.common import fail as fail_response

    # Check worker health and warn if no worker is consuming the queue.
    # Chat uploads never enqueue anything (see above), so this warning would
    # be misleading for them.
    worker_warning = None
    if document_uploads and not enqueue_failed and not is_chat_upload:
        from app.services.ingest_service import _is_worker_alive
        if not _is_worker_alive():
            worker_warning = "KB 解析服务未运行，文件已上传但可能无法自动解析。请确认 KB Worker 已启动。"

    resp_data = {
        "summary": summary,
        "files": response_files,
        "skipped": result.skipped,
        "failed": result.failed + enqueue_failed,
    }
    if worker_warning:
        resp_data["warning"] = worker_warning

    if is_system_kb_upload:
        _audit_system_kb_event(
            "system_kb_upload",
            user_id=user_id,
            result_status="success",
            uploaded=len(result.uploaded),
            dedup_hits=len(result.deduped) + sum(1 for s in result.skipped if s.get("reason") == "skipped_duplicate"),
            after_state={
                "uploaded_file_ids": [rec.get("file_id") for rec in result.uploaded],
                "deduped_file_ids": [rec.get("existing_file_id") for rec in result.deduped],
            },
        )

    if enqueue_failed:
        if is_kb_upload and not response_files:
            return JSONResponse(
                status_code=503,
                content=fail_response(
                    "任务队列不可用",
                    code="queue_unavailable",
                    data={"failed": resp_data["failed"]},
                ),
            )
        resp_data["partial_success"] = True
        return JSONResponse(status_code=207, content=ok(resp_data))

    if is_kb_upload:
        return JSONResponse(status_code=201, content=ok(resp_data))

    return ok(resp_data)


def _parse_bool_form(value: Optional[str], *, default: bool) -> bool:
    """Parse a boolean form field (comes as string from multipart)."""
    if value is None:
        return default
    return value.lower() in ("true", "1", "yes")


_TEXT_PREVIEW_BYTES = 200_000
_CONTENT_TYPE_FALLBACKS = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".json": "application/json",
    ".jsonl": "application/json",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".xml": "application/xml",
    ".log": "text/plain",
}
_TEXT_PREVIEW_MIME_TYPES = {
    "application/json",
    "application/ld+json",
    "application/xml",
    "application/yaml",
    "application/x-yaml",
    "application/javascript",
    "application/x-javascript",
    "application/sql",
}
_TEXT_PREVIEW_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl",
    ".yaml", ".yml", ".xml", ".log", ".ini", ".cfg", ".conf",
    ".py", ".js", ".jsx", ".ts", ".tsx", ".css", ".scss", ".html",
    ".htm", ".sql", ".sh", ".bash", ".zsh",
}

def _display_name_for_file(row: dict) -> str:
    original_name = str(row.get("original_name") or "").strip()
    if original_name:
        return original_name

    storage_key = str(row.get("storage_key") or "").strip()
    if storage_key:
        return Path(storage_key).name

    stored_path = str(row.get("stored_path") or "").strip()
    if stored_path:
        return stored_path.replace("\\", "/").rsplit("/", 1)[-1]

    return "file"


def _guess_library_content_type(original_name: str) -> str:
    guessed = mimetypes.guess_type(original_name)[0]
    if guessed:
        return guessed
    return _CONTENT_TYPE_FALLBACKS.get(Path(original_name).suffix.lower(), "application/octet-stream")


def _build_content_disposition(original_name: str, disposition: str) -> str:
    suffix = Path(original_name).suffix or ""
    try:
        original_name.encode("ascii")
        ascii_fallback = original_name
    except UnicodeEncodeError:
        ascii_fallback = f"file{suffix}"
    encoded_name = urllib.parse.quote(original_name)
    return (
        f'{disposition}; filename="{ascii_fallback}"; '
        f"filename*=UTF-8''{encoded_name}"
    )


def _read_library_file(
    conn,
    *,
    file_id: str,
    user_id: str,
    is_admin: bool,
    reference_source: bool,
) -> dict:
    return read_library_file(
        conn, file_id=file_id, user_id=user_id, is_admin=is_admin,
        reference_source=reference_source, read_file=get_file_or_raise,
    )


def _resolve_library_file_response(
    conn,
    *,
    file_id: str,
    user_id: str,
    is_admin: bool,
    reference_source: bool,
) -> tuple[dict, Path, str, str]:
    row = _read_library_file(conn, file_id=file_id, user_id=user_id, is_admin=is_admin,
                             reference_source=reference_source)

    try:
        file_path = require_local_path(row)
    except (FileNotFoundError, StorageKeyError, ValueError) as exc:
        refresh_storage_status_for_rows(conn, [row])
        conn.commit()
        logger.warning("Failed to resolve library file for download/preview", exc_info=exc)
        raise HTTPException(status_code=404, detail="FILE_MISSING")
    if not file_path.exists():
        refresh_storage_status_for_rows(conn, [row])
        conn.commit()
        raise HTTPException(status_code=404, detail="FILE_MISSING")
    refresh_storage_status_for_rows(conn, [row])

    original_name = _display_name_for_file(row)
    content_type = _guess_library_content_type(original_name)
    return row, file_path, original_name, content_type


def _supports_text_preview(original_name: str, content_type: str) -> bool:
    if content_type.startswith("text/"):
        return True
    if content_type in _TEXT_PREVIEW_MIME_TYPES:
        return True
    return Path(original_name).suffix.lower() in _TEXT_PREVIEW_EXTENSIONS


def _decode_preview_text(raw: bytes) -> str:
    for encoding in ("utf-8", "utf-8-sig", "gb18030", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


# ─── File list / detail ──────────────────────────────────────────────


class BatchDocTypeRequest(BaseModel):
    file_ids: list[str] = Field(min_length=1, max_length=100)
    doc_type: Literal["guideline", "paper", "consensus", "policy", "other", "drug_label"]
    batch_id: UUID
    reason: str = Field(min_length=1, max_length=500)


@router.post("/files/batch-doc-type")
def batch_file_doc_type(body: BatchDocTypeRequest, conn=Depends(get_db),
                        current_user: CurrentUser=Depends(get_current_user)):
    from app.services.library_doc_type_service import change_file_doc_type
    if current_user.role not in {"member", "admin"}:
        raise HTTPException(403, "PERMISSION_DENIED")
    if not body.reason.strip():
        raise HTTPException(422, "IDENTITY_REASON_REQUIRED")
    results = []
    for file_id in dict.fromkeys(body.file_ids):
        try:
            with conn.transaction():
                _ensure_system_kb_file_write_enabled(conn, file_id)
                change = change_file_doc_type(conn, file_id=file_id, doc_type=body.doc_type,
                    actor=current_user.user_id, is_admin=current_user.role == "admin",
                    batch_id=body.batch_id, reason=body.reason.strip())
            results.append(dict(status="success", **change))
        except identity_service.IdentityError as exc:
            results.append(dict(file_id=file_id, status="failed", reason=str(exc)))
        except HTTPException as exc:
            results.append(dict(file_id=file_id, status="failed", reason=str(exc.detail)))
        except Exception:
            # Never return database/source text; the per-file savepoint has rolled back.
            results.append(dict(file_id=file_id, status="failed", reason="DOC_TYPE_CHANGE_FAILED"))
    conn.commit()
    return ok(dict(batch_id=str(body.batch_id), results=results,
                   success_count=sum(r["status"] == "success" for r in results),
                   failed_count=sum(r["status"] == "failed" for r in results)))


@router.get("/files")
def list_files(
    category: Optional[str] = Query(default=None),
    scope: Optional[str] = Query(default=None),
    reference_documents_only: bool = Query(default=False),
    authoring_bindable_only: bool = Query(default=False),
    exclude_failed_and_missing: bool = Query(default=False),
    folder_id: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    lifecycle_status: Optional[str] = Query(default=None),
    storage_status: Optional[str] = Query(default=None),
    linked_skill_id: Optional[str] = Query(default=None),
    index_status: Optional[str] = Query(default=None),
    doc_type: Optional[str] = Query(default=None),
    document_knowledge: Optional[str] = Query(default=None),
    identity_state: Optional[str] = Query(default=None),
    quality_state: Optional[str] = Query(default=None),
    include_subfolders: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
):
    if _is_system_kb_category(category):
        _ensure_system_kb_enabled()
    try:
        result = list_library_files(
            conn,
            user_id=user_id,
            is_admin=is_admin,
            category=category,
            scope=scope,
            reference_documents_only=reference_documents_only,
            authoring_bindable_only=authoring_bindable_only,
            exclude_failed_and_missing=exclude_failed_and_missing,
            folder_id=folder_id,
            include_subfolders=include_subfolders,
            q=q,
            lifecycle_status=lifecycle_status,
            storage_status=storage_status,
            linked_skill_id=linked_skill_id,
            index_status=index_status,
            doc_type=doc_type,
            document_knowledge=document_knowledge,
            identity_state=identity_state,
            quality_state=quality_state,
            hide_system_kb=not _system_kb_enabled(),
            page=page,
            page_size=page_size,
        )
    except ValueError as e:
        msg = str(e)
        if msg in {"INVALID_STORAGE_STATUS_FILTER", "INVALID_DOCUMENT_KNOWLEDGE_FILTER", "INVALID_IDENTITY_STATE_FILTER", "INVALID_QUALITY_STATE_FILTER"}:
            raise HTTPException(status_code=400, detail=msg)
        raise
    return ok(result)


class DuplicateCleanupBody(BaseModel):
    file_sha256: Optional[str] = None


class StorageIntegrityScanBody(BaseModel):
    scan_mode: str = "manual"
    recent_grace_minutes: int = Field(default=5, ge=0, le=10080)
    phase: Optional[str] = None
    allowed_residual_missing: Optional[int] = None
    notes: Optional[dict[str, Any]] = None


class StorageIntegrityArchiveBody(BaseModel):
    confirm: bool = False
    sample_limit: int = Field(default=20, ge=1, le=200)


def _build_storage_scan_notes(body: StorageIntegrityScanBody) -> dict[str, Any]:
    try:
        return build_storage_scan_notes(
            scan_mode=body.scan_mode,
            phase=body.phase,
            allowed_residual_missing=body.allowed_residual_missing,
            notes=body.notes,
        )
    except StorageIntegrityScanNotesError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/duplicates")
def get_duplicate_groups(
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    result = list_duplicate_file_groups(conn, user_id=current_user.user_id)
    return ok(result)


@router.get("/storage-integrity")
def get_storage_integrity(
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    return ok(get_storage_integrity_overview(conn))


@router.post("/storage-integrity/scan")
def run_storage_integrity_scan(
    body: StorageIntegrityScanBody = Body(default=StorageIntegrityScanBody()),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        result = scan_storage_integrity(
            conn,
            scan_mode=body.scan_mode,
            notes=_build_storage_scan_notes(body),
            recent_grace_minutes=body.recent_grace_minutes,
        )
    except StorageMaintenanceLocked as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    conn.commit()
    return ok(result)


@router.post("/storage-integrity/archive-strict-incompatible")
def archive_storage_integrity_strict_incompatible(
    body: StorageIntegrityArchiveBody = Body(default=StorageIntegrityArchiveBody()),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
):
    if not body.confirm:
        raise HTTPException(status_code=400, detail="ARCHIVE_STRICT_INCOMPATIBLE_REQUIRES_CONFIRM")
    try:
        result = archive_strict_incompatible_files(conn, sample_limit=body.sample_limit)
    except StorageMaintenanceLocked as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    conn.commit()
    return ok(result)


@router.post("/duplicates/archive")
def archive_duplicates(
    body: DuplicateCleanupBody = Body(default=DuplicateCleanupBody()),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    result = archive_duplicate_file_groups(
        conn,
        user_id=current_user.user_id,
        file_sha256=body.file_sha256,
    )
    return ok(result)


def _raise_artifact_http_error(msg: str) -> None:
    if msg == "INVALID_ARTIFACT_PATH":
        raise HTTPException(status_code=400, detail="invalid_artifact_path")
    if msg == "ARTIFACT_ACCESS_DENIED":
        raise HTTPException(status_code=403, detail="artifact_access_denied")
    if msg == "ARTIFACT_RUN_NOT_FOUND":
        raise HTTPException(status_code=404, detail="artifact_run_not_found")
    if msg == "ARTIFACT_NOT_FOUND":
        raise HTTPException(status_code=404, detail="artifact_not_found")
    raise HTTPException(status_code=400, detail=msg)


def _raise_parsed_content_http_error(exc: ParsedContentError) -> None:
    raise HTTPException(status_code=exc.status, detail=exc.code) from exc


@router.get("/files/saved-artifacts")
def get_saved_artifacts(
    run_id: str = Query(...),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(get_current_user),
):
    try:
        result = list_saved_artifacts(
            conn,
            run_id=run_id,
            user_id=current_user.user_id,
            role=current_user.role,
        )
    except ValueError as e:
        _raise_artifact_http_error(str(e))
    return ok(result)


# These routes intentionally appear before the generic ``/files/{file_id}``
# route.  They are the single user-facing parsed-content entry point for both
# canonical Document IR files and legacy generic KB projections.
class CreateLibraryDocumentChatBody(BaseModel):
    model_name: Optional[str] = None
    controlled_excerpt_experiment: bool = False


class CreateControlledEvidenceChatBody(BaseModel):
    scope_kind: str
    file_ids: list[str] = Field(default_factory=list, max_length=3)
    collection_ids: list[str] = Field(default_factory=list, max_length=20)
    model_name: Optional[str] = None


@router.post("/files/{file_id}/chat-session")
def create_library_document_chat_session(
    file_id: str,
    body: CreateLibraryDocumentChatBody,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    # Anyone who can see the file may ask it; visibility is enforced by
    # get_file_or_raise and the KB-readable intersection below.
    is_admin = current_user.role == "admin"
    if body.controlled_excerpt_experiment and not is_admin:
        raise HTTPException(status_code=403, detail="requires admin role")
    try:
        # File visibility locates file -> doc.  The chat resolver then applies
        # the KB-readable intersection and freezes the active parse/projection.
        get_file_or_raise(
            conn,
            file_id=file_id,
            user_id=current_user.user_id,
            is_admin=is_admin,
        )
        context = resolve_library_document_chat_context(
            conn,
            file_id=file_id,
            user_id=current_user.user_id,
            is_admin=is_admin,
            bind_controlled_excerpt_experiment=body.controlled_excerpt_experiment,
        )
        if not body.controlled_excerpt_experiment:
            from app.services.document_composable_chat_service import bind_document_context, require_available
            require_available()
            context = bind_document_context(context)
        session = create_session(
            conn,
            user_id=current_user.user_id,
            title=f"问文档：{context['document_title']}",
            model_name=body.model_name,
            document_context=context,
            runtime_kind="pi_v1",
        )
        if body.controlled_excerpt_experiment:
            # The document context controls rendering, but the native Pi path
            # only becomes fail-closed when the server-owned session contract
            # is persisted as well.  Do both in the same transaction.
            from app.services.agent_controlled_excerpt_contract_service import (
                enroll_controlled_publication_contract,
            )

            contract = enroll_controlled_publication_contract(
                conn,
                chat_session_id=str(session["session_id"]),
                actor_user_id=current_user.user_id,
                file_id=file_id,
                is_admin=is_admin,
            )
            session = {
                **session,
                "controlled_publication_mode": str(contract["mode"]),
                "controlled_publication_contract_version": str(
                    contract["contract_version"]
                ),
            }
        if session.get("runtime_kind") == "pi_v1":
            # Runtime provisioning re-opens and locks this same session to
            # derive its authoritative binding. Commit the session/contract
            # before that cross-service callback so it cannot wait on its own
            # uncommitted chat_sessions row.
            conn.commit()
            from app.services.agent_runtime_chat_adapter import (
                AgentChatAdapterError,
                ensure_runtime_session_binding,
            )
            from app.services.agent_runtime_node_client import AgentRuntimeNodeClient

            node = AgentRuntimeNodeClient()
            try:
                ensure_runtime_session_binding(
                    chat_session_id=str(session["session_id"]),
                    subject_user_id=current_user.user_id,
                    department_id=current_user.department,
                    node=node,
                )
            except Exception as exc:
                from app.core.database import execute as db_execute
                from app.services.chat_service import utc_now_iso

                db_execute(
                    conn,
                    """UPDATE chat_sessions
                          SET status='archived',runtime_lifecycle_state='lifecycle_failed',updated_at=%s
                        WHERE session_id=%s AND message_count=0""",
                    (utc_now_iso(), session["session_id"]),
                )
                conn.commit()
                code = (
                    exc.code
                    if isinstance(exc, AgentChatAdapterError)
                    else "agent_default_session_provision_failed"
                )
                status_code = (
                    exc.status_code if isinstance(exc, AgentChatAdapterError) else 503
                )
                raise HTTPException(status_code, code) from exc
            finally:
                node.close()
        return ok(session)
    except ValueError as exc:
        code = str(exc)
        if code == "FILE_NOT_FOUND":
            raise HTTPException(status_code=404, detail=code) from exc
        if code == "DOCUMENT_SOURCE_QA_FORBIDDEN":
            raise HTTPException(status_code=403, detail=code) from exc
        if code == "DOCUMENT_SOURCE_QA_NOT_READY":
            raise HTTPException(status_code=409, detail=code) from exc
        if code == "DOCUMENT_SOURCE_QUOTE_EXPERIMENT_DISABLED":
            raise HTTPException(status_code=503, detail=code) from exc
        if code == "document_composable_runtime_unavailable":
            raise HTTPException(status_code=503, detail=code) from exc
        raise


@router.post("/controlled-evidence-chat-session")
def create_controlled_evidence_chat_session(
    body: CreateControlledEvidenceChatBody,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """Create one default-off, server-frozen KB or comparison evidence session."""

    from app.services.agent_controlled_excerpt_contract_service import (
        AgentControlledExcerptContractError,
        enroll_controlled_publication_scope_contract,
    )
    from app.services.agent_runtime_chat_adapter import (
        AgentChatAdapterError,
        ensure_runtime_session_binding,
        require_default_agent_runtime_ready,
        validate_pi_model,
    )
    from app.services.agent_runtime_node_client import AgentRuntimeNodeClient
    from app.services.chat_service import archive_session, create_session

    created_session_id = ""
    try:
        runtime_kind = require_default_agent_runtime_ready()
        validate_pi_model(conn, body.model_name)
        title = (
            "受控资料对照"
            if body.scope_kind == "explicit_comparison"
            else "受控知识库查证"
        )
        session = create_session(
            conn,
            user_id=current_user.user_id,
            title=title,
            model_name=body.model_name,
            runtime_kind=runtime_kind,
            session_type="chat",
        )
        created_session_id = str(session["session_id"])
        contract = enroll_controlled_publication_scope_contract(
            conn,
            chat_session_id=str(session["session_id"]),
            actor_user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
            scope_kind=body.scope_kind,
            file_ids=body.file_ids,
            collection_ids=body.collection_ids,
        )
        conn.commit()
        node = AgentRuntimeNodeClient()
        try:
            ensure_runtime_session_binding(
                chat_session_id=str(session["session_id"]),
                subject_user_id=current_user.user_id,
                department_id=current_user.department,
                node=node,
            )
        finally:
            node.close()
        return ok(
            {
                **session,
                "controlled_publication_mode": contract["mode"],
                "controlled_publication_contract_version": contract["contract_version"],
                "controlled_scope_kind": body.scope_kind,
                "controlled_document_count": len(
                    contract["document_context"].get("documents") or []
                ),
            }
        )
    except AgentControlledExcerptContractError as exc:
        if created_session_id:
            archive_session(conn, created_session_id)
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc
    except AgentChatAdapterError as exc:
        if created_session_id:
            archive_session(conn, created_session_id)
        raise HTTPException(status_code=exc.status_code, detail=exc.code) from exc
    except Exception:
        if created_session_id:
            archive_session(conn, created_session_id)
        raise


@router.get("/files/{file_id}/parsed-content")
def get_parsed_content(
    file_id: str,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    kind: str = Query(default="all"),
    page_no: int | None = Query(default=None, ge=1),
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    reference_source: bool = Depends(reference_source_read),
):
    try:
        row = _read_library_file(
            conn, file_id=file_id, user_id=user_id, is_admin=is_admin,
            reference_source=reference_source,
        )
        return ok(list_parsed_content(conn, row, cursor=cursor, limit=limit, kind=kind, page_no=page_no))
    except ValueError as exc:
        if isinstance(exc, ParsedContentError):
            _raise_parsed_content_http_error(exc)
        raise HTTPException(status_code=404, detail="FILE_NOT_FOUND") from exc


@router.get("/files/{file_id}/document-structure")
def get_document_structure_api(
    file_id: str,
    cursor: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    reference_source: bool = Depends(reference_source_read),
):
    try:
        row = _read_library_file(
            conn, file_id=file_id, user_id=user_id, is_admin=is_admin,
            reference_source=reference_source,
        )
        return ok(get_document_structure(conn, row, cursor=cursor, limit=limit))
    except ValueError as exc:
        if isinstance(exc, ParsedContentError):
            _raise_parsed_content_http_error(exc)
        raise HTTPException(status_code=404, detail="FILE_NOT_FOUND") from exc


@router.get("/files/{file_id}/parsed-content/tables/{table_id}")
def get_parsed_table(
    file_id: str,
    table_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    reference_source: bool = Depends(reference_source_read),
):
    try:
        row = _read_library_file(
            conn, file_id=file_id, user_id=user_id, is_admin=is_admin,
            reference_source=reference_source,
        )
        return ok(get_table_content(conn, row, table_id))
    except ValueError as exc:
        if isinstance(exc, ParsedContentError):
            _raise_parsed_content_http_error(exc)
        raise HTTPException(status_code=404, detail="FILE_NOT_FOUND") from exc


@router.get("/files/{file_id}/parsed-content/candidates/{source_item_id}/asset")
def get_parsed_structure_candidate_asset(
    file_id: str,
    source_item_id: str,
    full_page: bool = False,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    reference_source: bool = Depends(reference_source_read),
):
    """Render only the bbox of a candidate resolved from the active version."""
    try:
        row = _read_library_file(
            conn, file_id=file_id, user_id=user_id, is_admin=is_admin,
            reference_source=reference_source,
        )
        candidate = get_structure_candidate(conn, row, source_item_id=source_item_id)
        payload, asset_hash = render_structure_candidate_asset(row, candidate, full_page=full_page)
    except ValueError as exc:
        if isinstance(exc, ParsedContentError):
            _raise_parsed_content_http_error(exc)
        raise HTTPException(status_code=404, detail="FILE_NOT_FOUND") from exc
    return Response(
        content=payload,
        media_type="image/png",
        headers={"Cache-Control": "private, no-store", "X-Asset-SHA256": asset_hash},
    )


class TableImageConfirmationBody(BaseModel):
    contract_version: Literal["table-image-confirmation/v1"]
    page_asset_hash: str = Field(pattern=r"^sha256:[a-f0-9]{64}$")


class TableStructureRepairBody(BaseModel):
    image_confirmation: TableImageConfirmationBody | None = None
    source_item_id: str = Field(min_length=1, max_length=500)
    expected_parse_run_id: str = Field(min_length=1)
    expected_document_ir_hash: str = Field(min_length=1)
    expected_raw_artifact_hash: str = Field(min_length=1)
    expected_candidate_hash: str = Field(min_length=1)
    caption: list[str] = Field(default_factory=list)
    matrix: list[list[str]]
    footnote: list[str] = Field(default_factory=list)


def _can_repair_document_structure(row: dict[str, Any], current_user: CurrentUser) -> bool:
    return current_user.role == "admin" and (
        row.get("visibility_scope") == "system" or row.get("owner_user_id") == current_user.user_id
    )


@router.post("/files/{file_id}/parsed-content/structure-repairs", status_code=202)
def post_parsed_structure_repair(
    file_id: str,
    body: TableStructureRepairBody,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
    reference_source: bool = Depends(reference_source_read),
):
    try:
        row = _read_library_file(
            conn,
            file_id=file_id,
            user_id=current_user.user_id,
            is_admin=True,
            reference_source=reference_source,
        )
        if not _can_repair_document_structure(row, current_user):
            raise HTTPException(status_code=403, detail="STRUCTURE_REPAIR_FORBIDDEN")
        result = create_table_structure_repair(
            conn,
            row,
            source_item_id=body.source_item_id,
            expected_parse_run_id=body.expected_parse_run_id,
            expected_document_ir_hash=body.expected_document_ir_hash,
            expected_raw_artifact_hash=body.expected_raw_artifact_hash,
            expected_candidate_hash=body.expected_candidate_hash,
            image_confirmation_receipt=body.image_confirmation.model_dump() if body.image_confirmation else None,
            payload={
                "caption": body.caption,
                "matrix": body.matrix,
                "footnote": body.footnote,
            },
            created_by=current_user.user_id,
        )
        return ok(result)
    except DocumentStructureRepairError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail or exc.code) from exc
    except ValueError as exc:
        if isinstance(exc, ParsedContentError):
            _raise_parsed_content_http_error(exc)
        code = str(exc)
        if code == "structure_repair_activation_disabled":
            raise HTTPException(status_code=409, detail=code) from exc
        raise HTTPException(status_code=404, detail="FILE_NOT_FOUND") from exc


@router.post("/files/{file_id}/parsed-content/local-table-repairs/preview")
def preview_local_table_repair(
    file_id: str,
    body: LocalTableDraft,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
    reference_source: bool = Depends(reference_source_read),
):
    row = _read_library_file(conn, file_id=file_id, user_id=current_user.user_id, is_admin=True,
                             reference_source=reference_source)
    if not _can_repair_document_structure(row, current_user):
        raise HTTPException(status_code=403, detail="STRUCTURE_REPAIR_FORBIDDEN")
    try:
        return ok(local_table.preview(conn, file_id, body, current_user.user_id))
    except DocumentStructureRepairError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc


@router.post("/files/{file_id}/parsed-content/local-table-repairs/confirm", status_code=202)
def confirm_local_table_repair(
    file_id: str,
    body: LocalTableConfirmation,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
    reference_source: bool = Depends(reference_source_read),
):
    row = _read_library_file(conn, file_id=file_id, user_id=current_user.user_id, is_admin=True,
                             reference_source=reference_source)
    if not _can_repair_document_structure(row, current_user):
        raise HTTPException(status_code=403, detail="STRUCTURE_REPAIR_FORBIDDEN")
    try:
        return ok(local_table.confirm(conn, file_id, body, current_user.user_id))
    except DocumentStructureRepairError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc


@router.get("/files/{file_id}/parsed-content/structure-repairs/{repair_id}")
def get_parsed_structure_repair(
    file_id: str,
    repair_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
    reference_source: bool = Depends(reference_source_read),
):
    try:
        row = _read_library_file(
            conn, file_id=file_id, user_id=current_user.user_id, is_admin=True,
            reference_source=reference_source,
        )
        if not _can_repair_document_structure(row, current_user):
            raise HTTPException(status_code=403, detail="STRUCTURE_REPAIR_FORBIDDEN")
        return ok(get_structure_repair(conn, row, repair_id=repair_id))
    except DocumentStructureRepairError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail or exc.code) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="FILE_NOT_FOUND") from exc


@router.get("/files/{file_id}/parsed-content/figures/{figure_id}")
def get_parsed_figure(
    file_id: str,
    figure_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    reference_source: bool = Depends(reference_source_read),
):
    try:
        row = _read_library_file(
            conn, file_id=file_id, user_id=user_id, is_admin=is_admin,
            reference_source=reference_source,
        )
        return ok(get_figure_content(conn, row, figure_id))
    except ValueError as exc:
        if isinstance(exc, ParsedContentError):
            _raise_parsed_content_http_error(exc)
        raise HTTPException(status_code=404, detail="FILE_NOT_FOUND") from exc


class FigureStructureReviewBody(BaseModel):
    expected_parse_run_id: str = Field(min_length=1)
    expected_graph_hash: str = Field(min_length=1)
    decision: str = Field(pattern="^(accepted|rejected)$")
    reason: Optional[str] = Field(default=None, max_length=2000)


class FigureGraphRepairNode(BaseModel):
    node_id: str = Field(min_length=1, max_length=200)
    node_kind: str = Field(pattern="^(start|process|decision|terminal|annotation|unknown)$")
    text: str = Field(min_length=1, max_length=1000)
    bbox: Optional[list[float]] = Field(default=None, min_length=4, max_length=4)


class FigureGraphRepairEdge(BaseModel):
    edge_id: str = Field(min_length=1, max_length=200)
    from_node_id: str = Field(min_length=1, max_length=200)
    to_node_id: str = Field(min_length=1, max_length=200)
    condition_label: str = Field(default="", max_length=500)
    source_bbox: Optional[list[float]] = Field(default=None, min_length=4, max_length=4)


class FigureGraphStructureRepairBody(BaseModel):
    expected_parse_run_id: str = Field(min_length=1)
    expected_document_ir_hash: str = Field(min_length=1)
    expected_graph_hash: str = Field(min_length=1)
    expected_asset_hash: str = Field(min_length=1)
    caption: list[str] = Field(default_factory=list, max_length=50)
    notes: list[str] = Field(default_factory=list, max_length=100)
    nodes: list[FigureGraphRepairNode] = Field(min_length=2, max_length=200)
    edges: list[FigureGraphRepairEdge] = Field(min_length=1, max_length=400)


@router.post("/files/{file_id}/parsed-content/figures/{figure_id}/structure-review")
def post_parsed_figure_structure_review(
    file_id: str,
    figure_id: str,
    body: FigureStructureReviewBody,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
    reference_source: bool = Depends(reference_source_read),
):
    try:
        row = _read_library_file(
            conn, file_id=file_id, user_id=current_user.user_id, is_admin=True,
            reference_source=reference_source,
        )
        if not _can_repair_document_structure(row, current_user):
            raise HTTPException(status_code=403, detail="STRUCTURE_REVIEW_FORBIDDEN")
        figure = review_figure_structure(
            conn,
            row,
            figure_id=figure_id,
            expected_parse_run_id=body.expected_parse_run_id,
            expected_graph_hash=body.expected_graph_hash,
            decision=body.decision,
            reason=body.reason,
            reviewer_user_id=current_user.user_id,
        )
        return ok(figure)
    except ValueError as exc:
        if isinstance(exc, ParsedContentError):
            _raise_parsed_content_http_error(exc)
        raise HTTPException(status_code=404, detail="FILE_NOT_FOUND") from exc


@router.post(
    "/files/{file_id}/parsed-content/figures/{figure_id}/structure-repairs",
    status_code=202,
)
def post_parsed_figure_graph_structure_repair(
    file_id: str,
    figure_id: str,
    body: FigureGraphStructureRepairBody,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
    reference_source: bool = Depends(reference_source_read),
):
    try:
        row = _read_library_file(conn, file_id=file_id, user_id=current_user.user_id, is_admin=True,
                                 reference_source=reference_source)
        if not _can_repair_document_structure(row, current_user):
            raise HTTPException(status_code=403, detail="STRUCTURE_REPAIR_FORBIDDEN")
        result = create_figure_graph_structure_repair(
            conn,
            row,
            figure_id=figure_id,
            expected_parse_run_id=body.expected_parse_run_id,
            expected_document_ir_hash=body.expected_document_ir_hash,
            expected_graph_hash=body.expected_graph_hash,
            expected_asset_hash=body.expected_asset_hash,
            payload={
                "caption": body.caption,
                "notes": body.notes,
                "nodes": [value.model_dump() for value in body.nodes],
                "edges": [value.model_dump() for value in body.edges],
            },
            created_by=current_user.user_id,
        )
        return ok(result)
    except DocumentStructureRepairError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.detail or exc.code) from exc
    except ValueError as exc:
        if isinstance(exc, ParsedContentError):
            _raise_parsed_content_http_error(exc)
        raise HTTPException(status_code=404, detail="FILE_NOT_FOUND") from exc


@router.get("/files/{file_id}/parsed-content/figures/{figure_id}/asset")
def get_parsed_figure_asset(
    file_id: str,
    figure_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    reference_source: bool = Depends(reference_source_read),
):
    """Render a deterministic, authenticated PDF crop for this exact figure."""
    try:
        row = _read_library_file(
            conn, file_id=file_id, user_id=user_id, is_admin=is_admin,
            reference_source=reference_source,
        )
        figure = get_figure_content(conn, row, figure_id)
    except ValueError as exc:
        if isinstance(exc, ParsedContentError):
            _raise_parsed_content_http_error(exc)
        raise HTTPException(status_code=404, detail="FILE_NOT_FOUND") from exc
    try:
        payload, asset_hash = render_figure_asset(row, figure)
    except ParsedContentError as exc:
        _raise_parsed_content_http_error(exc)
    return Response(
        content=payload,
        media_type="image/png",
        headers={"Cache-Control": "private, no-store", "X-Asset-SHA256": asset_hash},
    )


@router.get("/files/{file_id}")
def get_file(
    file_id: str,
    include_text_supplement_summary: bool = Query(default=False),
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    reference_source: bool = Depends(reference_source_read),
):
    row = _read_library_file(conn, file_id=file_id, user_id=user_id, is_admin=is_admin,
                             reference_source=reference_source)
    row = refresh_storage_status_for_rows(conn, [row])[0]
    _attach_latest_ingest_request_fields(conn, [row])
    item = _serialize_library_file_row(row, include_probe=False)
    from app.services.library_document_quality_service import quality_summaries
    item['document_quality'] = quality_summaries(conn, [file_id]).get(file_id)
    if include_text_supplement_summary is True and row.get("doc_id"):
        from app.services import text_supplement_service as supplement_service
        from app.schemas.auth import CurrentUser

        supplement_user = CurrentUser(user_id, "admin" if is_admin else "member", "", "session")
        supplement_row = supplement_service.document(conn, row["doc_id"], supplement_user)
        item["text_supplement_summary"] = supplement_service.list_document(
            conn, supplement_row, supplement_user, limit=1
        )["summary"]
    active_parse_run_id = str(row.get("active_parse_run_id") or "").strip()
    if active_parse_run_id:
        try:
            from app.services.document_ir_repository_service import load_document_ir

            document_ir = load_document_ir(conn, active_parse_run_id).get("document_ir") or {}
            metrics = document_ir.get("metrics") if isinstance(document_ir.get("metrics"), dict) else {}
            item["document_structure_summary"] = {
                "status": "ready",
                "page_semantics": str(document_ir.get("page_semantics") or "physical_page"),
                "block_count": int(metrics.get("block_count") or 0),
                "table_count": int(metrics.get("table_count") or 0),
                "table_cell_count": int(metrics.get("table_cell_count") or 0),
                "matrix_safe_table_count": int(metrics.get("matrix_safe_table_count") or 0),
                "limited_table_count": int(metrics.get("limited_table_count") or 0),
                "untrusted_table_count": int(metrics.get("untrusted_table_count") or 0),
                "figure_count": int(metrics.get("figure_count") or 0),
                "structured_figure_count": int(metrics.get("structured_figure_count") or 0),
                "figure_needs_review_count": int(metrics.get("figure_needs_review_count") or 0),
                "warning_count": len(item.get("ingest_warning_codes") or []),
            }
        except Exception as exc:  # noqa: BLE001 - detail stays usable; structure status fails closed
            logger.warning("library_file_structure_summary_unavailable file_id=%s error=%s", file_id, type(exc).__name__)
            item["document_structure_summary"] = {
                "status": "unavailable",
                "page_semantics": None,
                "block_count": 0,
                "table_count": 0,
                "table_cell_count": 0,
                "matrix_safe_table_count": 0,
                "limited_table_count": 0,
                "untrusted_table_count": 0,
                "figure_count": 0,
                "structured_figure_count": 0,
                "figure_needs_review_count": 0,
                "warning_count": len(item.get("ingest_warning_codes") or []),
            }
    # The detail response hydrates over the list row on the client, so omitting
    # this would drop the knowledge state the list had already resolved — and the
    # panel would fall back to offering 问答 on a document that cannot answer.
    # Resolved through the same map the list uses, so the two cannot disagree.
    _attach_document_knowledge_summary([item], resolve_document_knowledge_availability(conn))
    _attach_document_source_qa_summary(
        conn,
        [item],
        user_id=user_id,
        is_admin=is_admin,
    )
    return ok(item)


class QualityReviewRequest(BaseModel):
    fingerprint: str = Field(min_length=64, max_length=64, pattern=r'^[0-9a-f]{64}$')


@router.post('/files/{file_id}/quality-review')
def review_file_quality(file_id: str, body: QualityReviewRequest, conn=Depends(get_db),
                        current_user: CurrentUser=Depends(get_current_user)):
    from app.services.library_file_service import _check_write_permission
    from app.services.library_document_quality_service import mark_reviewed
    if current_user.role not in {'member', 'admin'}:
        raise HTTPException(403, 'PERMISSION_DENIED')
    try:
        with conn.transaction():
            conn.execute('SELECT file_id FROM files WHERE file_id=%s FOR UPDATE', (file_id,))
            row = get_file_or_raise(conn, file_id=file_id, user_id=current_user.user_id,
                                    is_admin=current_user.role == 'admin')
            _check_write_permission(row, user_id=current_user.user_id, is_admin=current_user.role == 'admin')
            _ensure_system_kb_file_write_enabled(conn, file_id)
            if row.get('lifecycle_status') == 'deleted':
                raise ValueError('FILE_NOT_FOUND')
            result = mark_reviewed(conn, file_id=file_id, actor=current_user.user_id, fingerprint=body.fingerprint)
        conn.commit()
        return ok(result)
    except ValueError as exc:
        code = str(exc)
        status = 403 if code == 'PERMISSION_DENIED' else 404 if code == 'FILE_NOT_FOUND' else 409
        raise HTTPException(status, code)


@router.get("/files/{file_id}/download")
def download_file(
    file_id: str,
    inline: bool = Query(default=False),
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    reference_source: bool = Depends(reference_source_read),
):
    _row, file_path, original_name, content_type = _resolve_library_file_response(
        conn,
        file_id=file_id,
        user_id=user_id,
        is_admin=is_admin,
        reference_source=reference_source,
    )
    disposition = "inline" if inline else "attachment"
    headers = {"Content-Disposition": _build_content_disposition(original_name, disposition)}
    if reference_source is True:
        headers["Cache-Control"] = REFERENCE_SOURCE_CACHE_CONTROL
    return FileResponse(
        path=str(file_path),
        media_type=content_type,
        headers=headers,
    )


@router.get("/files/{file_id}/text-preview")
def get_file_text_preview(
    file_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    reference_source: bool = Depends(reference_source_read),
):
    _row, file_path, original_name, content_type = _resolve_library_file_response(
        conn,
        file_id=file_id,
        user_id=user_id,
        is_admin=is_admin,
        reference_source=reference_source,
    )
    if not _supports_text_preview(original_name, content_type):
        raise HTTPException(status_code=415, detail="PREVIEW_NOT_SUPPORTED")

    with file_path.open("rb") as handle:
        raw = handle.read(_TEXT_PREVIEW_BYTES + 1)

    truncated = len(raw) > _TEXT_PREVIEW_BYTES
    if truncated:
        raw = raw[:_TEXT_PREVIEW_BYTES]

    return ok({
        "file_id": file_id,
        "original_name": original_name,
        "content_type": content_type,
        "content": _decode_preview_text(raw),
        "truncated": truncated,
    })


# ─── File patch (rename / move / archive / restore) ──────────────────


class FilePatchBody(BaseModel):
    display_name: Optional[str] = None
    # Absent = keep the folder, null = move to 未归类; told apart via model_fields_set.
    folder_id: Optional[str] = None
    lifecycle_action: Optional[str] = None


class SaveArtifactBody(BaseModel):
    run_id: str
    artifact_path: str
    artifact_name: Optional[str] = None


@router.post("/files/save-artifact")
def save_artifact(
    body: SaveArtifactBody,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = save_artifact_to_library(
            conn,
            run_id=body.run_id,
            artifact_path=body.artifact_path,
            artifact_name=body.artifact_name,
            user_id=current_user.user_id,
            role=current_user.role,
        )
    except ValueError as e:
        _raise_artifact_http_error(str(e))
    return ok(result)


@router.patch("/files/{file_id}")
def patch_file(
    file_id: str,
    body: FilePatchBody,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    before_row = _ensure_system_kb_file_write_enabled(conn, file_id)
    try:
        result = patch_library_file(
            conn,
            file_id=file_id,
            user_id=user_id,
            is_admin=is_admin,
            display_name=body.display_name,
            folder_id=body.folder_id if "folder_id" in body.model_fields_set else ...,
            lifecycle_action=body.lifecycle_action,
        )
    except ValueError as e:
        msg = str(e)
        _audit_system_kb_file_failure(
            "system_kb_patch",
            user_id=user_id,
            file_id=file_id,
            before_row=before_row,
            operation="patch",
            error_code=msg,
        )
        if "NOT_FOUND" in msg:
            raise HTTPException(status_code=404, detail=msg)
        if "PERMISSION_DENIED" in msg:
            raise HTTPException(status_code=403, detail=msg)
        raise HTTPException(status_code=400, detail=msg)
    if result.get("source_channel") == SYSTEM_KB_SOURCE_CHANNEL:
        _audit_system_kb_event(
            "system_kb_patch",
            user_id=user_id,
            file_id=file_id,
            operation="patch",
            before_state={
                "original_name": (before_row or {}).get("original_name"),
                "folder_id": (before_row or {}).get("folder_id"),
                "lifecycle_status": (before_row or {}).get("lifecycle_status"),
            },
            after_state={
                "original_name": result.get("original_name"),
                "folder_id": result.get("folder_id"),
                "lifecycle_status": result.get("lifecycle_status"),
            },
            changed_fields=[
                field
                for field, value in (
                    ("display_name", body.display_name),
                    ("folder_id", body.folder_id),
                    ("lifecycle_action", body.lifecycle_action),
                )
                if value is not None
            ],
            result_status="success",
        )
    return ok(result)


# ─── File soft delete ────────────────────────────────────────────────


@router.get("/files/{file_id}/delete-check")
def check_delete_file(
    file_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    _ensure_system_kb_file_write_enabled(conn, file_id)
    try:
        check_file_delete(conn, file_id=file_id, user_id=user_id, is_admin=is_admin, current_user=_current_user)
    except FileDeleteReferenced as exc:
        return ok({"file_id": file_id, "can_delete": False, **exc.detail})
    except ValueError as exc:
        code = str(exc)
        status = 404 if "NOT_FOUND" in code else 403 if code == "PERMISSION_DENIED" else 400
        raise HTTPException(status_code=status, detail=code) from exc
    return ok({"file_id": file_id, "can_delete": True})


@router.delete("/files/{file_id}")
def delete_file(
    file_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    before_row = _ensure_system_kb_file_write_enabled(conn, file_id)
    try:
        result = soft_delete_file(conn, file_id=file_id, user_id=user_id, is_admin=is_admin, current_user=_current_user)
    except FileDeleteReferenced as exc:
        _audit_system_kb_file_failure("system_kb_delete", user_id=user_id, file_id=file_id,
                                      before_row=before_row, operation="delete", error_code="FILE_REFERENCED")
        raise HTTPException(status_code=409, detail=exc.detail) from exc
    except ValueError as e:
        msg = str(e)
        _audit_system_kb_file_failure(
            "system_kb_delete",
            user_id=user_id,
            file_id=file_id,
            before_row=before_row,
            operation="delete",
            error_code=msg,
        )
        if "NOT_FOUND" in msg:
            raise HTTPException(status_code=404, detail=msg)
        if "PERMISSION_DENIED" in msg:
            raise HTTPException(status_code=403, detail=msg)
        raise HTTPException(status_code=400, detail=msg)
    if result.get("source_channel") == SYSTEM_KB_SOURCE_CHANNEL:
        _audit_system_kb_event(
            "system_kb_delete",
            user_id=user_id,
            file_id=file_id,
            before_state={
                "lifecycle_status": (before_row or {}).get("lifecycle_status"),
                "folder_id": (before_row or {}).get("folder_id"),
            },
            after_state={"lifecycle_status": result.get("lifecycle_status")},
            result_status="success",
        )
    return ok(result)


# ─── File references ─────────────────────────────────────────────────


@router.get("/files/{file_id}/references")
def file_references(
    file_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    current_user: CurrentUser = Depends(get_current_user),
):
    try:
        result = get_file_references(conn, file_id=file_id, user_id=user_id, is_admin=is_admin, current_user=current_user)
    except ValueError:
        raise HTTPException(status_code=404, detail="FILE_NOT_FOUND")
    return ok(result)


# ─── File reprocess ──────────────────────────────────────────────────


class FileReprocessBody(BaseModel):
    """``target_parse_strategy`` is the operator-facing "使用 MinerU 精确重建"
    control. Only ``mineru_table_first`` is accepted, and only for a library
    PDF — it is never an implicit/automatic upgrade."""

    target_parse_strategy: str | None = None
    text_supplement_ack: dict | None = None
    expected_active_pair: dict | None = None


@router.post("/files/{file_id}/reprocess")
def file_reprocess(
    file_id: str,
    body: FileReprocessBody = Body(default=FileReprocessBody()),
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    from app.services.kb_service import IngestEnqueueError
    from fastapi.responses import JSONResponse
    from app.schemas.common import fail as fail_response
    before_row = _ensure_system_kb_file_write_enabled(conn, file_id)
    try:
        result = reprocess_file(
            conn,
            file_id=file_id,
            user_id=user_id,
            is_admin=is_admin,
            target_parse_strategy=body.target_parse_strategy,
            text_supplement_ack=body.text_supplement_ack,
            expected_active_pair=body.expected_active_pair,
        )
    except ValueError as e:
        from app.services.text_supplement_contract import SupplementError

        if isinstance(e, SupplementError):
            raise HTTPException(e.status, detail=e.detail) from e
        msg = str(e)
        _audit_system_kb_file_failure(
            "system_kb_reprocess",
            user_id=user_id,
            file_id=file_id,
            before_row=before_row,
            operation="reprocess",
            error_code=msg,
        )
        if "NOT_FOUND" in msg:
            raise HTTPException(status_code=404, detail=msg)
        if "PERMISSION_DENIED" in msg:
            raise HTTPException(status_code=403, detail=msg)
        if "CONFLICT:" in msg:
            raise HTTPException(status_code=409, detail=msg.replace("CONFLICT:", ""))
        raise HTTPException(status_code=400, detail=msg)
    except IngestEnqueueError as e:
        _audit_system_kb_file_failure(
            "system_kb_reprocess",
            user_id=user_id,
            file_id=file_id,
            before_row=before_row,
            operation="reprocess",
            error_code="queue_unavailable",
        )
        return JSONResponse(status_code=503, content=fail_response(
            "任务队列不可用", code="queue_unavailable", data={"doc_id": e.doc_id}))
    if result.get("source_channel") == SYSTEM_KB_SOURCE_CHANNEL:
        _audit_system_kb_event(
            "system_kb_reprocess",
            user_id=user_id,
            file_id=file_id,
            before_state={"lifecycle_status": (before_row or {}).get("lifecycle_status")},
            after_state={
                "parse_status": result.get("parse_status"),
                "index_status": result.get("index_status"),
                "is_searchable": result.get("is_searchable"),
            },
            result_status="success",
        )
    return ok(result)


# ─── Folders ─────────────────────────────────────────────────────────


@router.get("/folders")
def get_folders(
    scope: Optional[str] = Query(default=None),
    count_for_picker: bool = Query(default=False),
    category: Optional[str] = Query(default=None),
    reference_documents_only: bool = Query(default=False),
    authoring_bindable_only: bool = Query(default=False),
    exclude_failed_and_missing: bool = Query(default=False),
    q: Optional[str] = Query(default=None),
    include_archived: bool = Query(default=False),
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
):
    effective_scope = scope
    if _is_system_kb_scope(scope) or _is_system_kb_category(category):
        _ensure_system_kb_enabled()
        effective_scope = "system"
    kwargs = {}
    if count_for_picker:
        kwargs['file_filters'] = dict(
            scope=effective_scope, category=category, q=q,
            reference_documents_only=reference_documents_only,
            authoring_bindable_only=authoring_bindable_only,
            exclude_failed_and_missing=exclude_failed_and_missing,
            lifecycle_status="active", storage_status="usable",
            hide_system_kb=not _system_kb_enabled(),
        )
    folders = list_folders(conn, user_id=user_id, is_admin=is_admin, scope=effective_scope, include_archived=include_archived is True, **kwargs)
    if not count_for_picker:
        return ok({"folders": folders})
    totals = folder_file_totals(conn, user_id=user_id, is_admin=is_admin, file_filters=kwargs["file_filters"])
    return ok({"folders": folders, "totals": totals})


class FolderCreateBody(BaseModel):
    folder_name: str
    parent_folder_id: Optional[str] = None
    visibility_scope: str = "user"


@router.post("/folders")
def create_folder_endpoint(
    body: FolderCreateBody,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    if body.visibility_scope == "system":
        _ensure_system_kb_enabled()
    try:
        result = create_folder(
            conn,
            user_id=user_id,
            is_admin=is_admin,
            folder_name=body.folder_name,
            parent_folder_id=body.parent_folder_id,
            visibility_scope=body.visibility_scope,
        )
    except ValueError as e:
        msg = str(e)
        if "PERMISSION_DENIED" in msg:
            raise HTTPException(status_code=403, detail=msg)
        raise HTTPException(status_code=400, detail=msg)
    except Exception as e:
        if _is_unique_violation(e):
            raise HTTPException(status_code=409, detail="FOLDER_NAME_CONFLICT")
        raise
    if result.get("visibility_scope") == "system" and _system_kb_enabled():
        _audit_system_kb_event(
            "system_kb_folder_create",
            user_id=user_id,
            folder_id=result.get("folder_id"),
            after_state={
                "folder_name": result.get("folder_name"),
                "parent_folder_id": result.get("parent_folder_id"),
                "visibility_scope": result.get("visibility_scope"),
            },
            result_status="success",
        )
    return ok(result)


class FolderRenameBody(BaseModel):
    folder_name: Optional[str] = None
    # "" moves the folder to the top level; leaving it out keeps it where it is.
    parent_folder_id: Optional[str] = None

    lifecycle_action: Optional[Literal["archive", "restore"]] = None


@router.patch("/folders/{folder_id}")
def rename_folder_endpoint(
    folder_id: str,
    body: FolderRenameBody,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    before_row = _ensure_system_folder_write_enabled(conn, folder_id)
    if body.lifecycle_action:
        if body.folder_name is not None or body.parent_folder_id is not None:
            raise HTTPException(400, 'FOLDER_LIFECYCLE_SEPARATE_ACTION')
        from app.services.library_folder_service import set_folder_lifecycle
        try:
            return ok(set_folder_lifecycle(conn,folder_id=folder_id,user_id=user_id,
                action=body.lifecycle_action,is_admin=is_admin))
        except ValueError as error:
            code=str(error)
            raise HTTPException(403 if code == 'PERMISSION_DENIED' else 404 if code == 'FOLDER_NOT_FOUND' else 400, code) from error
    if body.folder_name is None and body.parent_folder_id is None:
        raise HTTPException(status_code=400, detail="FOLDER_NAME_REQUIRED")
    try:
        result = {}
        if body.parent_folder_id is not None:
            result = move_folder(conn, folder_id=folder_id, user_id=user_id, is_admin=is_admin,
                                 parent_folder_id=body.parent_folder_id)
        if body.folder_name is not None:
            result = rename_folder(
                conn,
                folder_id=folder_id,
                user_id=user_id,
                is_admin=is_admin,
                new_name=body.folder_name,
            )
    except ValueError as e:
        msg = str(e)
        if "NOT_FOUND" in msg:
            raise HTTPException(status_code=404, detail=msg)
        if "PERMISSION_DENIED" in msg:
            raise HTTPException(status_code=403, detail=msg)
        raise HTTPException(status_code=400, detail=msg)
    except Exception as e:
        if _is_unique_violation(e):
            raise HTTPException(status_code=409, detail="FOLDER_NAME_CONFLICT")
        raise
    if result.get("visibility_scope") == "system" and _system_kb_enabled():
        _audit_system_kb_event(
            "system_kb_folder_rename",
            user_id=user_id,
            folder_id=folder_id,
            before_state={"folder_name": (before_row or {}).get("folder_name"),
                          "parent_folder_id": (before_row or {}).get("parent_folder_id")},
            after_state={"folder_name": result.get("folder_name"),
                         "parent_folder_id": result.get("parent_folder_id")},
            result_status="success",
        )
    return ok(result)


@router.delete("/folders/{folder_id}")
def delete_folder_endpoint(
    folder_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    before_row = _ensure_system_folder_write_enabled(conn, folder_id)
    try:
        result = delete_folder(conn, folder_id=folder_id, user_id=user_id, is_admin=is_admin)
    except ValueError as e:
        msg = str(e)
        if "NOT_FOUND" in msg:
            raise HTTPException(status_code=404, detail=msg)
        if "PERMISSION_DENIED" in msg:
            raise HTTPException(status_code=403, detail=msg)
        if "NOT_EMPTY" in msg:
            raise HTTPException(status_code=409, detail=msg)
        raise HTTPException(status_code=400, detail=msg)
    if result.get("visibility_scope") == "system" and _system_kb_enabled():
        _audit_system_kb_event(
            "system_kb_folder_delete",
            user_id=user_id,
            folder_id=folder_id,
            before_state={
                "folder_name": (before_row or {}).get("folder_name"),
                "parent_folder_id": (before_row or {}).get("parent_folder_id"),
            },
            after_state={"deleted": result.get("deleted")},
            result_status="success",
        )
    return ok(result)


# ─── File-bindings facade (Skill ↔ File) ────────────────────────────


class FileBindingCreateBody(BaseModel):
    file_id: str
    binding_scope: str = "specific_skill"
    enabled: bool = True
    priority: int = 0
    binding_role: Optional[str] = None  # "reference" | "sample" | None (=reference)


@router.get("/skills/{skill_id}/file-bindings")
def list_file_bindings_api(
    skill_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """List file-bindings for a skill, enriched with file_id and file name."""
    _assert_skill_access(conn, skill_id, _current_user)
    bindings = list_file_bindings(
        conn, skill_id=skill_id, user_id=user_id, is_admin=is_admin
    )
    return ok(bindings)


@router.post("/skills/{skill_id}/file-bindings")
def create_file_binding_api(
    skill_id: str,
    body: FileBindingCreateBody,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """Bind a file to a skill. Accepts file_id, translates to doc_id internally."""
    _assert_skill_access(conn, skill_id, _current_user)
    try:
        result = create_file_binding(
            conn,
            skill_id=skill_id,
            file_id=body.file_id,
            user_id=user_id,
            is_admin=is_admin,
            binding_scope=body.binding_scope,
            enabled=body.enabled,
            priority=body.priority,
            binding_role=body.binding_role,
        )
    except ValueError as e:
        msg = str(e)
        if "NOT_FOUND" in msg:
            raise HTTPException(status_code=404, detail=msg)
        if "NOT_READY" in msg:
            raise HTTPException(status_code=409, detail=msg)
        if "already_bound" in msg:
            raise HTTPException(status_code=409, detail=msg)
        raise HTTPException(status_code=400, detail=msg)
    return ok(result)


@router.delete("/skills/{skill_id}/file-bindings/{binding_id}")
def delete_file_binding_api(
    skill_id: str,
    binding_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(get_is_admin),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """Delete a file-binding."""
    _assert_skill_access(conn, skill_id, _current_user)
    try:
        result = delete_file_binding(
            conn, skill_id=skill_id, binding_id=binding_id,
            user_id=user_id, is_admin=is_admin,
        )
    except ValueError as e:
        msg = str(e)
        if "PERMISSION_DENIED" in msg:
            raise HTTPException(status_code=403, detail=msg)
        raise HTTPException(status_code=404, detail=msg)
    return ok(result)


# ─── Skill Data Tables (read-only listing) ────────────────────────

@router.get("/skills/{skill_id}/data-tables")
def list_skill_data_tables_api(
    skill_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """List data tables imported for a skill."""
    _assert_skill_access(conn, skill_id, _current_user)
    from app.services.data_table_service import list_skill_data_tables

    tables = list_skill_data_tables(conn, skill_id)
    return ok({"tables": tables, "total": len(tables)})


# ─── Skill Scripts CRUD ─────────────────────────────────────────────

_ALLOWED_SCRIPT_EXTENSIONS = {".py", ".sh", ".js", ".mjs"}
_MAX_SCRIPT_SIZE = 1 * 1024 * 1024  # 1MB per script
_MAX_SCRIPTS_PER_SKILL = 20


def _secure_script_filename(name: str) -> str:
    """Sanitize script filename: keep only alphanum, dash, underscore, dot."""
    name = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    name = re.sub(r"[^\w.\-]", "_", name)
    if not name or name.startswith("."):
        raise ValueError("INVALID_FILENAME")
    return name


def _resolve_bundle_dir(conn, skill_id: str, *, create_if_missing: bool = False):
    """Resolve bundle directory for a skill's latest published version."""
    from app.core.database import fetch_one, execute as db_execute

    version = fetch_one(
        conn,
        "SELECT skill_version_id, bundle_root_path FROM skill_versions "
        "WHERE skill_id = %s AND is_published = 1 ORDER BY created_at DESC LIMIT 1",
        (skill_id,),
    )
    if not version:
        raise HTTPException(status_code=404, detail="NO_PUBLISHED_VERSION")

    vid = version["skill_version_id"]
    settings = get_settings()
    bundle_root = version.get("bundle_root_path")
    had_bundle_root = bool(str(bundle_root or "").strip())

    if not bundle_root:
        bundle_root = str(settings.storage_root / "bundles" / skill_id / vid)
        db_execute(
            conn,
            "UPDATE skill_versions SET bundle_root_path = %s, bundle_status = 'ready' "
            "WHERE skill_version_id = %s",
            (bundle_root, vid),
        )

    # Remap host-absolute paths to container storage root if needed
    bundle_path = resolve_legacy_stored_path(str(bundle_root))
    if not bundle_path.exists():
        # Try extracting relative part after "storage/" and resolving via settings
        parts = str(bundle_root).replace("\\", "/").split("/storage/")
        if len(parts) > 1:
            bundle_path = settings.storage_root / parts[-1]

    bundle_exists = bundle_path.exists() and bundle_path.is_dir()
    if not bundle_exists and create_if_missing:
        bundle_path.mkdir(parents=True, exist_ok=True)
        bundle_exists = True

    scripts_dir = bundle_path / "scripts"
    reason_code = None
    if not bundle_exists:
        reason_code = "bundle_missing" if had_bundle_root else "bundle_empty"
    return {
        "version_id": vid,
        "bundle_root": str(bundle_path),
        "scripts_dir": scripts_dir,
        "bundle_exists": bundle_exists,
        "reason_code": reason_code,
    }


@router.get("/skills/{skill_id}/bundle-files")
def list_skill_bundle_files(
    skill_id: str,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """List reference and asset files in a skill's bundle directory."""
    _assert_skill_access(conn, skill_id, _current_user)
    resolved = _resolve_bundle_dir(conn, skill_id)
    vid = resolved["version_id"]
    bundle_root = resolved["bundle_root"]
    if not resolved["bundle_exists"]:
        return ok({
            "files": [],
            "total": 0,
            "published_version_id": vid,
            "bundle_root_path": bundle_root,
            "bundle_status": "missing" if resolved["reason_code"] == "bundle_missing" else "empty",
            "reason_code": resolved["reason_code"],
            "message": "当前发布版本的 bundle 目录不存在，资源文件无法读取。" if resolved["reason_code"] == "bundle_missing" else "当前发布版本尚未创建 bundle 目录。",
        })

    from pathlib import Path
    root = Path(bundle_root)
    files: list[dict] = []

    # Standard subdirectories
    for subdir in ("references", "assets"):
        d = root / subdir
        if not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            if f.is_file():
                files.append({
                    "filename": f.name,
                    "directory": subdir,
                    "size_bytes": f.stat().st_size,
                    "extension": f.suffix,
                })

    # Root-level files (non-SKILL.md, non-scripts, non-standard-subdirs)
    _SKIP_ROOT = {"SKILL.md", "README.md", "LICENSE"}
    for f in sorted(root.iterdir()):
        if f.is_file() and f.name not in _SKIP_ROOT and not f.name.startswith("."):
            files.append({
                "filename": f.name,
                "directory": "root",
                "size_bytes": f.stat().st_size,
                "extension": f.suffix,
            })

    return ok({
        "files": files,
        "total": len(files),
        "published_version_id": vid,
        "bundle_root_path": bundle_root,
        "bundle_status": "ready",
    })


@router.get("/skills/{skill_id}/bundle-files/{directory}/{filename}/content")
def read_skill_bundle_file(
    skill_id: str,
    directory: str,
    filename: str,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """Read the content of a bundle reference or asset file."""
    _assert_skill_access(conn, skill_id, _current_user)
    if directory not in ("references", "assets", "root"):
        raise HTTPException(status_code=400, detail="只允许访问 references、assets 和 root 目录")

    resolved = _resolve_bundle_dir(conn, skill_id)
    if not resolved["bundle_exists"]:
        raise HTTPException(status_code=404, detail="BUNDLE_MISSING")
    bundle_root = resolved["bundle_root"]

    from pathlib import Path
    # "root" means file is at bundle root level, not in a subdirectory
    if directory == "root":
        file_path = (Path(bundle_root) / filename).resolve()
    else:
        file_path = (Path(bundle_root) / directory / filename).resolve()
    bundle_resolved = Path(bundle_root).resolve()
    if not str(file_path).startswith(str(bundle_resolved)):
        raise HTTPException(status_code=400, detail="路径不合法")
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")

    try:
        content = file_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        content = f"[二进制文件，{file_path.stat().st_size} bytes]"

    return ok({"filename": filename, "directory": directory, "content": content})


@router.get("/skills/{skill_id}/scripts")
def list_skill_scripts(
    skill_id: str,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """List script files for a skill's latest published version."""
    _assert_skill_access(conn, skill_id, _current_user)
    resolved = _resolve_bundle_dir(conn, skill_id)
    vid = resolved["version_id"]
    scripts_dir = resolved["scripts_dir"]

    if not resolved["bundle_exists"]:
        return ok({
            "scripts": [],
            "total": 0,
            "published_version_id": vid,
            "bundle_root_path": resolved["bundle_root"],
            "bundle_status": "missing" if resolved["reason_code"] == "bundle_missing" else "empty",
            "reason_code": resolved["reason_code"],
            "message": "当前发布版本的 bundle 目录不存在，脚本无法读取。" if resolved["reason_code"] == "bundle_missing" else "当前发布版本尚未创建 bundle 目录。",
        })

    if not scripts_dir.is_dir():
        return ok({
            "scripts": [],
            "total": 0,
            "published_version_id": vid,
            "bundle_root_path": resolved["bundle_root"],
            "bundle_status": "ready",
        })

    scripts = []
    for f in sorted(scripts_dir.iterdir()):
        if f.is_file() and f.suffix in _ALLOWED_SCRIPT_EXTENSIONS:
            scripts.append({
                "filename": f.name,
                "size_bytes": f.stat().st_size,
                "extension": f.suffix,
            })

    return ok({
        "scripts": scripts,
        "total": len(scripts),
        "published_version_id": vid,
        "bundle_root_path": resolved["bundle_root"],
        "bundle_status": "ready",
    })


@router.post("/skills/{skill_id}/scripts")
def upload_skill_script(
    skill_id: str,
    file: UploadFile = File(...),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """Upload a script file to a skill's bundle."""
    _assert_skill_access(conn, skill_id, _current_user)
    from app.core.database import execute as db_execute

    if not file.filename:
        raise HTTPException(status_code=400, detail="filename is required")

    filename = _secure_script_filename(file.filename)
    ext = "." + filename.rsplit(".", 1)[-1] if "." in filename else ""
    if ext not in _ALLOWED_SCRIPT_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型 {ext}，仅允许 {', '.join(sorted(_ALLOWED_SCRIPT_EXTENSIONS))}",
        )

    content = file.file.read()
    if len(content) > _MAX_SCRIPT_SIZE:
        raise HTTPException(status_code=400, detail=f"脚本文件不能超过 {_MAX_SCRIPT_SIZE // 1024}KB")

    resolved = _resolve_bundle_dir(conn, skill_id, create_if_missing=True)
    vid = resolved["version_id"]
    bundle_root = resolved["bundle_root"]
    scripts_dir = resolved["scripts_dir"]
    scripts_dir.mkdir(parents=True, exist_ok=True)

    existing = sum(1 for f in scripts_dir.iterdir() if f.is_file() and f.suffix in _ALLOWED_SCRIPT_EXTENSIONS)
    if existing >= _MAX_SCRIPTS_PER_SKILL:
        raise HTTPException(status_code=400, detail=f"每个技能最多 {_MAX_SCRIPTS_PER_SKILL} 个脚本")

    dest = scripts_dir / filename
    dest.write_bytes(content)

    db_execute(
        conn,
        "UPDATE skill_versions SET bundle_root_path = %s, bundle_status = 'ready' "
        "WHERE skill_version_id = %s AND (bundle_root_path IS NULL OR bundle_root_path = '')",
        (bundle_root, vid),
    )
    conn.commit()

    return ok({"filename": filename, "size_bytes": len(content), "message": f"脚本 {filename} 已上传"})


@router.delete("/skills/{skill_id}/scripts/{filename}")
def delete_skill_script(
    skill_id: str,
    filename: str,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """Delete a script file from a skill's bundle."""
    _assert_skill_access(conn, skill_id, _current_user)
    filename = _secure_script_filename(filename)
    resolved = _resolve_bundle_dir(conn, skill_id)
    if not resolved["bundle_exists"]:
        raise HTTPException(status_code=404, detail="BUNDLE_MISSING")
    scripts_dir = resolved["scripts_dir"]

    target = scripts_dir / filename
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"脚本不存在: {filename}")

    target.unlink()
    return ok({"filename": filename, "message": f"脚本 {filename} 已删除"})


@router.get("/skills/{skill_id}/scripts/{filename}/content")
def read_skill_script(
    skill_id: str,
    filename: str,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    """Read the content of a script file."""
    _assert_skill_access(conn, skill_id, _current_user)
    filename = _secure_script_filename(filename)
    resolved = _resolve_bundle_dir(conn, skill_id)
    if not resolved["bundle_exists"]:
        raise HTTPException(status_code=404, detail="BUNDLE_MISSING")
    scripts_dir = resolved["scripts_dir"]

    target = scripts_dir / filename
    if not target.is_file():
        raise HTTPException(status_code=404, detail=f"脚本不存在: {filename}")

    try:
        content = target.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="脚本文件不是有效的文本文件")

    return ok({"filename": filename, "content": content, "size_bytes": target.stat().st_size})

# Identity governance lives on the existing readable Library file; only admins write.
@router.get('/files/{file_id}/identity')
def get_document_identity(file_id: str, conn=Depends(get_db), user_id: str=Depends(get_user_id),
                          is_admin: bool=Depends(get_is_admin),
                          reference_source: bool=Depends(reference_source_read)):
    try:
        file = _read_library_file(conn, file_id=file_id, user_id=user_id, is_admin=is_admin,
                                  reference_source=reference_source)
        if not file.get('doc_id'):
            raise HTTPException(404, 'IDENTITY_DOCUMENT_NOT_FOUND')
        result = identity_service.view(conn, file['doc_id'])
        if result.get('replaced_by_doc_id'):
            from app.core.database import fetch_one
            replacement = fetch_one(conn, 'SELECT source_file_id FROM kb_documents WHERE doc_id=%s', (result['replaced_by_doc_id'],))
            if replacement and replacement.get('source_file_id'):
                try:
                    visible = get_file_or_raise(conn, file_id=replacement['source_file_id'], user_id=user_id, is_admin=is_admin)
                    result['replacement_file_id'] = visible['file_id']
                except (ValueError, HTTPException):
                    pass  # No target link when its resource ACL denies access.
        return ok(result)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post('/files/{file_id}/identity')
def mutate_document_identity(file_id: str, body: IdentityMutation, if_match: str | None=Header(default=None),
                             conn=Depends(get_db), current_user: CurrentUser=Depends(require_role('admin')),
                             reference_source: bool=Depends(reference_source_read)):
    if if_match is None:
        raise HTTPException(428, 'IDENTITY_IF_MATCH_REQUIRED')
    try:
        revision = int(if_match.strip('"'))
        if revision < 0:
            raise ValueError()
    except ValueError:
        raise HTTPException(422, 'INVALID_IDENTITY_REVISION') from None
    try:
        with conn.transaction():
            file = _read_library_file(conn, file_id=file_id, user_id=current_user.user_id, is_admin=True,
                                      reference_source=reference_source)
            if not file.get('doc_id'):
                raise HTTPException(404, 'IDENTITY_DOCUMENT_NOT_FOUND')
            result = identity_service.mutate(conn, file['doc_id'], actor=current_user.user_id,
                expected_revision=revision, **body.model_dump())
        return ok(result)
    except identity_service.IdentityError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post('/files/{file_id}/identity-version')
def mutate_document_source_version(file_id: str, body: SourceVersionMutation, if_match: str | None=Header(default=None),
                                   conn=Depends(get_db), current_user: CurrentUser=Depends(require_role('admin')),
                                   reference_source: bool=Depends(reference_source_read)):
    if if_match is None:
        raise HTTPException(428, 'IDENTITY_IF_MATCH_REQUIRED')
    try:
        revision = int(if_match.strip('"'))
        if revision < 0:
            raise ValueError()
    except ValueError:
        raise HTTPException(422, 'INVALID_IDENTITY_REVISION') from None
    try:
        with conn.transaction():
            file = _read_library_file(conn, file_id=file_id, user_id=current_user.user_id, is_admin=True,
                                      reference_source=reference_source)
            target = _read_library_file(conn, file_id=body.target_file_id, user_id=current_user.user_id,
                                        is_admin=True, reference_source=reference_source) if body.target_file_id else None
            if not file.get('doc_id') or (target and not target.get('doc_id')):
                raise HTTPException(404, 'IDENTITY_DOCUMENT_NOT_FOUND')
            result = source_version_service.mutate_version(conn, file['doc_id'], actor=current_user.user_id,
                expected_revision=revision, target_doc_id=target['doc_id'] if target else None,
                **body.model_dump(exclude={'target_file_id'}))
        return ok(result)
    except identity_service.IdentityError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post('/identity/precheck-batch')
def precheck_document_identity_batch(body: IdentityPrecheckBatch, conn=Depends(get_db),
                                     current_user: CurrentUser=Depends(require_role('admin'))):
    """One atomic, bounded batch. Never extracts, confirms or changes formal metadata."""
    if len({('file',i.file_id) if i.file_id else ('doc',i.doc_id) for i in body.items}) != len(body.items):
        raise HTTPException(422, 'DUPLICATE_PRECHECK_DOCUMENT')
    try:
        with conn.transaction():
            files = [(item, get_file_or_raise(conn, file_id=item.file_id, user_id=current_user.user_id, is_admin=True) if item.file_id else _unbacked_identity_document(conn, item.doc_id)) for item in body.items]
            if any(not file.get('doc_id') for _,file in files):
                raise HTTPException(404, 'IDENTITY_DOCUMENT_NOT_FOUND')
            if len({file['doc_id'] for _,file in files}) != len(files):
                raise HTTPException(422, 'DUPLICATE_PRECHECK_DOCUMENT')
            results = []
            for item, file in sorted(files, key=lambda pair: pair[1]['doc_id']):
                results.append(identity_service.mutate(conn, file['doc_id'], action='precheck',
                    actor=current_user.user_id, reviewer_kind='claude_delegate',
                    **item.model_dump(exclude={'file_id','doc_id'})))
        return ok({'confirmed':0, 'documents':results})
    except identity_service.IdentityError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get('/identity/migration-preview')
def preview_document_identity_migration(conn=Depends(get_db), current_user: CurrentUser=Depends(require_role('admin'))):
    from app.services.document_identity_migration_service import preview
    # A read-only transaction protects against accidental writes in future extraction.
    from app.core.database import get_conn
    with get_conn() as preview_conn, preview_conn.transaction():
        preview_conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        return ok(preview(preview_conn))


def _unbacked_identity_document(conn, doc_id):
    """Administrator-only routes for existing seed docs; backed docs use file ACL."""
    from app.core.database import fetch_one
    row = fetch_one(conn, 'SELECT doc_id,source_file_id FROM kb_documents WHERE doc_id=%s', (doc_id,))
    if not row:
        raise HTTPException(404, 'IDENTITY_DOCUMENT_NOT_FOUND')
    if row.get('source_file_id'):
        raise HTTPException(422, 'USE_LIBRARY_FILE_ID')
    return row


def _identity_revision(if_match):
    if if_match is None:
        raise HTTPException(428, 'IDENTITY_IF_MATCH_REQUIRED')
    try:
        revision = int(if_match.strip('"'))
        if revision < 0:
            raise ValueError()
        return revision
    except ValueError:
        raise HTTPException(422, 'INVALID_IDENTITY_REVISION') from None


@router.get('/identity/documents/{doc_id}')
def get_unbacked_document_identity(doc_id: str, conn=Depends(get_db), current_user: CurrentUser=Depends(require_role('admin'))):
    _unbacked_identity_document(conn, doc_id)
    return ok(identity_service.view(conn, doc_id))


@router.post('/identity/documents/{doc_id}')
def mutate_unbacked_document_identity(doc_id: str, body: IdentityMutation, if_match: str | None=Header(default=None),
                                     conn=Depends(get_db), current_user: CurrentUser=Depends(require_role('admin'))):
    revision = _identity_revision(if_match)
    try:
        with conn.transaction():
            _unbacked_identity_document(conn, doc_id)
            result = identity_service.mutate(conn, doc_id, actor=current_user.user_id,
                expected_revision=revision, **body.model_dump())
        return ok(result)
    except identity_service.IdentityError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@router.post('/identity/documents/{doc_id}/version')
def exclude_unbacked_document(doc_id: str, body: SourceVersionMutation, if_match: str | None=Header(default=None),
                              conn=Depends(get_db), current_user: CurrentUser=Depends(require_role('admin'))):
    revision = _identity_revision(if_match)
    if body.action != 'exclude' or body.target_file_id is not None or body.target_revision is not None:
        raise HTTPException(422, 'UNBACKED_DOCUMENT_EXCLUSION_ONLY')
    try:
        with conn.transaction():
            _unbacked_identity_document(conn, doc_id)
            result = source_version_service.mutate_version(conn, doc_id, actor=current_user.user_id,
                expected_revision=revision, **body.model_dump(exclude={'target_file_id'}))
        return ok(result)
    except identity_service.IdentityError as exc:
        raise HTTPException(exc.status, str(exc)) from exc

# Library-only authority/trace endpoints; shared previews never include this router's DTOs.
from app.api.v1.text_supplements import router as text_supplement_router

router.include_router(text_supplement_router)
