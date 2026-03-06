"""Unified library file upload endpoint.

POST /api/v1/library/files/upload — canonical upload entry point.
Returns stable response contract with file + doc status.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app.api.deps import get_db, get_user_id
from app.schemas.common import ok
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

    # Create placeholder kb_documents so response shows real initial statuses
    for rec in file_records:
        create_pending_kb_document(conn, file_record=rec)

    response_files = build_upload_response(conn, file_records)
    return ok({"files": response_files})
