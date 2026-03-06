"""Unified library file upload endpoint.

POST /api/v1/library/files/upload — canonical upload entry point.
Returns stable response contract with file + doc status.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app.api.deps import get_db, get_user_id
from app.schemas.common import ok
from app.services.ingest_service import (
    enqueue_library_ingest,
    extract_inline_context,
    store_inline_context,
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
