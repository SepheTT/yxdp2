"""Unified library API — file upload, list, patch, delete, references, reprocess, folders,
and file-bindings facade for Skill ↔ File binding.

Upload:  POST /api/v1/library/files/upload
Files:   GET /files, GET /files/{id}, PATCH /files/{id}, DELETE /files/{id}
         GET /files/{id}/references, POST /files/{id}/reprocess
Folders: GET /folders, POST /folders, PATCH /folders/{id}, DELETE /folders/{id}
Bindings: GET /skills/{id}/file-bindings, POST /skills/{id}/file-bindings,
          DELETE /skills/{id}/file-bindings/{bid}
"""
from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Optional

from fastapi import APIRouter, Body, Depends, File, Form, Header, HTTPException, Query, UploadFile
from pydantic import BaseModel

from app.api.deps import get_db, get_user_id, require_admin
from app.schemas.common import fail, ok


def _is_unique_violation(exc: Exception) -> bool:
    """Check if exception is a database unique constraint violation."""
    import psycopg.errors
    cause = exc.__cause__ or exc
    return isinstance(cause, psycopg.errors.UniqueViolation) or isinstance(exc, psycopg.errors.UniqueViolation)


def _is_admin(x_admin_token: Optional[str] = Header(None, alias="X-Admin-Token")) -> bool:
    """Check admin token without requiring it. Returns True if valid, False otherwise."""
    from app.core.config import get_settings
    import secrets as _secrets
    expected = get_settings().admin_token
    if not expected or not x_admin_token:
        return False
    return _secrets.compare_digest(x_admin_token, expected)
from app.services.ingest_service import (
    enqueue_library_ingest,
    extract_inline_context,
    store_inline_context,
)
from app.services.library_file_service import (
    get_file_or_raise,
    get_file_references,
    list_library_files,
    patch_library_file,
    reprocess_file,
    soft_delete_file,
)
from app.services.library_folder_service import (
    create_folder,
    delete_folder,
    get_or_create_folder,
    list_folders,
    rename_folder,
)
from app.services.file_binding_service import (
    create_file_binding,
    delete_file_binding,
    list_file_bindings,
)
from app.services.upload_service import (
    build_upload_response,
    create_pending_kb_document,
    save_uploaded_files,
)

router = APIRouter(prefix="/library", tags=["library"])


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
    doc_type: Optional[str] = Form(default=None),
    skip_dedup: Optional[str] = Form(default=None),
    relative_paths: Optional[list[str]] = Form(default=None, alias="relative_paths[]"),
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(_is_admin),
):
    """Upload files to the unified library.

    Returns stable contract: files[] with file_id, doc status, etc.
    Plus summary, skipped[], failed[] for upload results.
    """
    if not files:
        raise HTTPException(status_code=400, detail="files is required")

    # Defaults
    effective_scope = visibility_scope or "user"
    effective_doc_type = doc_type or "other"
    # Parse skip_dedup: form fields are strings, handle bool-like values
    effective_skip_dedup = _parse_bool_form(skip_dedup, default=True)

    # Validate scope
    if effective_scope not in ("system", "user"):
        raise HTTPException(status_code=400, detail="visibility_scope must be 'system' or 'user'")

    # Admin guard for system scope
    if effective_scope == "system" and not is_admin:
        raise HTTPException(status_code=403, detail="ADMIN_REQUIRED_FOR_SYSTEM_SCOPE")

    # Validate doc_type
    if effective_doc_type not in ("other", "paper"):
        raise HTTPException(status_code=400, detail="doc_type must be 'other' or 'paper'")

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
        # Write-access check: system folders require admin, user folders require ownership
        # (admin bypass intentionally NOT applied for user folders — uploads stay in operator's own library)
        folder_scope = folder_row["visibility_scope"]
        if folder_scope == "system" and not is_admin:
            raise HTTPException(status_code=403, detail="PERMISSION_DENIED")
        if folder_scope == "user" and folder_row["owner_user_id"] != user_id:
            raise HTTPException(status_code=403, detail="PERMISSION_DENIED")

    # Determine owner
    effective_owner = "system" if effective_scope == "system" else user_id

    # Process files — handle relative_paths to create folder hierarchy
    if relative_paths and not effective_skip_dedup:
        # skip_dedup=false (Chat mode): upload one-by-one with atomic semantics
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
                    source_channel="library_upload",
                    visibility_scope=effective_scope,
                    owner_user_id=effective_owner,
                    folder_id=target_folder,
                    skip_dedup=False,
                    check_extension=True,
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
                    source_channel="library_upload",
                    visibility_scope=effective_scope,
                    owner_user_id=effective_owner,
                    folder_id=folder_id,
                    skip_dedup=True,
                    check_extension=True,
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
                source_channel="library_upload",
                visibility_scope=effective_scope,
                owner_user_id=effective_owner,
                folder_id=folder_id,
                skip_dedup=effective_skip_dedup,
                check_extension=True,
            )
        except ValueError as e:
            msg = str(e)
            if msg.startswith("UNSUPPORTED_EXTENSION:") or msg.startswith("EMPTY_FILE:") or msg.startswith("FILE_TOO_LARGE:"):
                raise HTTPException(status_code=400, detail=msg)
            raise

    # Fast path: extract inline context immediately for Chat use
    for rec in result.uploaded:
        inline_ctx = extract_inline_context(rec["stored_path"])
        if inline_ctx:
            store_inline_context(conn, file_id=rec["file_id"], inline_context=inline_ctx)

    # Create placeholder kb_documents and enqueue async ingest
    for rec in result.uploaded:
        doc_meta = create_pending_kb_document(conn, file_record=rec, doc_type=effective_doc_type)
        enqueue_library_ingest(
            conn, doc_id=doc_meta["doc_id"], stored_path=rec["stored_path"],
        )

    response_files = build_upload_response(conn, result.uploaded)

    summary = {
        "received": len(files),
        "uploaded": len(result.uploaded),
        "skipped_duplicate": sum(1 for s in result.skipped if s.get("reason") == "skipped_duplicate"),
        "skipped_unsupported": sum(1 for s in result.skipped if s.get("reason") == "skipped_unsupported"),
        "skipped_empty": sum(1 for s in result.skipped if s.get("reason") == "skipped_empty"),
        "failed": len(result.failed),
    }

    return ok({
        "summary": summary,
        "files": response_files,
        "skipped": result.skipped,
        "failed": result.failed,
    })


def _parse_bool_form(value: Optional[str], *, default: bool) -> bool:
    """Parse a boolean form field (comes as string from multipart)."""
    if value is None:
        return default
    return value.lower() in ("true", "1", "yes")


# ─── File list / detail ──────────────────────────────────────────────


@router.get("/files")
def list_files(
    scope: Optional[str] = Query(default=None),
    folder_id: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    lifecycle_status: Optional[str] = Query(default=None),
    linked_skill_id: Optional[str] = Query(default=None),
    index_status: Optional[str] = Query(default=None),
    doc_type: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(_is_admin),
):
    result = list_library_files(
        conn,
        user_id=user_id,
        is_admin=is_admin,
        scope=scope,
        folder_id=folder_id,
        q=q,
        lifecycle_status=lifecycle_status,
        linked_skill_id=linked_skill_id,
        index_status=index_status,
        doc_type=doc_type,
        page=page,
        page_size=page_size,
    )
    return ok(result)


@router.get("/files/{file_id}")
def get_file(
    file_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(_is_admin),
):
    try:
        row = get_file_or_raise(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
    except ValueError:
        raise HTTPException(status_code=404, detail="FILE_NOT_FOUND")
    return ok(row)


# ─── File patch (rename / move / archive / restore) ──────────────────


class FilePatchBody(BaseModel):
    display_name: Optional[str] = None
    folder_id: Optional[str] = ...  # type: ignore[assignment]
    lifecycle_action: Optional[str] = None


@router.patch("/files/{file_id}")
def patch_file(
    file_id: str,
    body: FilePatchBody,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(_is_admin),
):
    try:
        result = patch_library_file(
            conn,
            file_id=file_id,
            user_id=user_id,
            is_admin=is_admin,
            display_name=body.display_name,
            folder_id=body.folder_id,
            lifecycle_action=body.lifecycle_action,
        )
    except ValueError as e:
        msg = str(e)
        if "NOT_FOUND" in msg:
            raise HTTPException(status_code=404, detail=msg)
        if "PERMISSION_DENIED" in msg:
            raise HTTPException(status_code=403, detail=msg)
        raise HTTPException(status_code=400, detail=msg)
    return ok(result)


# ─── File soft delete ────────────────────────────────────────────────


@router.delete("/files/{file_id}")
def delete_file(
    file_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(_is_admin),
):
    try:
        result = soft_delete_file(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
    except ValueError as e:
        msg = str(e)
        if "NOT_FOUND" in msg:
            raise HTTPException(status_code=404, detail=msg)
        if "PERMISSION_DENIED" in msg:
            raise HTTPException(status_code=403, detail=msg)
        raise HTTPException(status_code=400, detail=msg)
    return ok(result)


# ─── File references ─────────────────────────────────────────────────


@router.get("/files/{file_id}/references")
def file_references(
    file_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(_is_admin),
):
    try:
        result = get_file_references(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
    except ValueError:
        raise HTTPException(status_code=404, detail="FILE_NOT_FOUND")
    return ok(result)


# ─── File reprocess ──────────────────────────────────────────────────


@router.post("/files/{file_id}/reprocess")
def file_reprocess(
    file_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(_is_admin),
):
    try:
        result = reprocess_file(conn, file_id=file_id, user_id=user_id, is_admin=is_admin)
    except ValueError as e:
        msg = str(e)
        if "NOT_FOUND" in msg:
            raise HTTPException(status_code=404, detail=msg)
        if "PERMISSION_DENIED" in msg:
            raise HTTPException(status_code=403, detail=msg)
        raise HTTPException(status_code=400, detail=msg)
    return ok(result)


# ─── Folders ─────────────────────────────────────────────────────────


@router.get("/folders")
def get_folders(
    scope: Optional[str] = Query(default=None),
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(_is_admin),
):
    folders = list_folders(conn, user_id=user_id, is_admin=is_admin, scope=scope)
    return ok({"folders": folders})


class FolderCreateBody(BaseModel):
    folder_name: str
    parent_folder_id: Optional[str] = None
    visibility_scope: str = "user"


@router.post("/folders")
def create_folder_endpoint(
    body: FolderCreateBody,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(_is_admin),
):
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
    return ok(result)


class FolderRenameBody(BaseModel):
    folder_name: str


@router.patch("/folders/{folder_id}")
def rename_folder_endpoint(
    folder_id: str,
    body: FolderRenameBody,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(_is_admin),
):
    try:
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
    return ok(result)


@router.delete("/folders/{folder_id}")
def delete_folder_endpoint(
    folder_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    is_admin: bool = Depends(_is_admin),
):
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
    is_admin: bool = Depends(_is_admin),
    _admin: str = Depends(require_admin),
):
    """List file-bindings for a skill, enriched with file_id and file name."""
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
    is_admin: bool = Depends(_is_admin),
    _admin: str = Depends(require_admin),
):
    """Bind a file to a skill. Accepts file_id, translates to doc_id internally."""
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
    is_admin: bool = Depends(_is_admin),
    _admin: str = Depends(require_admin),
):
    """Delete a file-binding."""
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
