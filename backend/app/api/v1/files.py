from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from app.api.deps import get_db, get_user_id
from app.core.config import get_settings
from app.core.database import execute, utc_now_iso
from app.core.storage import get_storage
from app.schemas.common import ok

router = APIRouter(prefix="/files", tags=["files"])


@router.post("")
def upload_files(files: list[UploadFile] = File(...), conn=Depends(get_db), user_id: str = Depends(get_user_id)):
    if not files:
        raise HTTPException(status_code=400, detail="files is required")

    settings = get_settings()
    file_ids: list[str] = []

    for file in files:
        content = file.file.read()
        if not content:
            continue

        file_id = str(uuid.uuid4())
        suffix = Path(file.filename or "uploaded.pdf").suffix or ".pdf"
        name = f"{file_id}{suffix}"
        target = settings.uploads_dir / name
        get_storage().save(str(target), content)

        execute(
            conn,
            """
            INSERT INTO files(file_id, original_name, stored_path, file_sha256, file_size_bytes,
                              uploaded_by, created_at,
                              visibility_scope, owner_user_id, source_channel, lifecycle_status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                file_id,
                file.filename or name,
                str(target),
                hashlib.sha256(content).hexdigest(),
                len(content),
                user_id,
                utc_now_iso(),
                "user",
                user_id,
                "legacy",
                "active",
            ),
        )
        file_ids.append(file_id)

    return ok({"file_ids": file_ids})
