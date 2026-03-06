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

from typing import Optional

from fastapi import APIRouter, Body, Depends, File, Form, Header, HTTPException, Query, UploadFile
from pydantic import BaseModel

from app.api.deps import get_db, get_user_id, require_admin
from app.schemas.common import fail, ok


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


@router.post("/files/upload")
def upload_library_files(
    files: list[UploadFile] = File(...),
    folder_id: Optional[str] = Form(default=None),
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
):
    """Upload files to the unified library.

    Returns stable contract: files[] with file_id, doc status, etc.
    """
    if not files:
        raise HTTPException(status_code=400, detail="files is required")

    file_records = save_uploaded_files(
        conn,
        files=files,
        user_id=user_id,
        source_channel="library_upload",
        folder_id=folder_id,
    )

    # Fast path: extract inline context immediately for Chat use
    for rec in file_records:
        inline_ctx = extract_inline_context(rec["stored_path"])
        if inline_ctx:
            store_inline_context(conn, file_id=rec["file_id"], inline_context=inline_ctx)

    # Create placeholder kb_documents and enqueue async ingest
    for rec in file_records:
        doc_meta = create_pending_kb_document(conn, file_record=rec)
        enqueue_library_ingest(
            conn, doc_id=doc_meta["doc_id"], stored_path=rec["stored_path"],
        )

    response_files = build_upload_response(conn, file_records)
    return ok({"files": response_files})


# ─── File list / detail ──────────────────────────────────────────────


@router.get("/files")
def list_files(
    scope: Optional[str] = Query(default=None),
    folder_id: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    lifecycle_status: Optional[str] = Query(default=None),
    linked_skill_id: Optional[str] = Query(default=None),
    index_status: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
):
    result = list_library_files(
        conn,
        user_id=user_id,
        scope=scope,
        folder_id=folder_id,
        q=q,
        lifecycle_status=lifecycle_status,
        linked_skill_id=linked_skill_id,
        index_status=index_status,
        page=page,
        page_size=page_size,
    )
    return ok(result)


@router.get("/files/{file_id}")
def get_file(
    file_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
):
    try:
        row = get_file_or_raise(conn, file_id=file_id, user_id=user_id)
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
):
    try:
        result = get_file_references(conn, file_id=file_id, user_id=user_id)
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
):
    folders = list_folders(conn, user_id=user_id, scope=scope)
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
