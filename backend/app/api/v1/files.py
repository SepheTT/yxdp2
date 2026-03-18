"""Legacy file upload endpoint — compat facade over unified upload service.

POST /api/v1/files — returns { file_ids: [...] } for backward compatibility.
Internally delegates to upload_service.save_uploaded_files().

This endpoint is used by review/sandbox flows for case file uploads.
It does NOT create kb_documents or enqueue ingest — those files are
transient case inputs, not library resources.

Chat uploads should use POST /api/v1/library/files/upload instead,
which provides fast-path inline_context + async ingest into the
unified library pipeline.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from app.api.deps import get_db, get_user_id, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services.upload_service import save_uploaded_files

router = APIRouter(prefix="/files", tags=["files"])


@router.post("")
def upload_files(
    files: list[UploadFile] = File(...),
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    if not files:
        raise HTTPException(status_code=400, detail="files is required")

    result = save_uploaded_files(
        conn,
        files=files,
        user_id=user_id,
        source_channel="legacy",
    )

    return ok({"file_ids": [r["file_id"] for r in result.uploaded]})
