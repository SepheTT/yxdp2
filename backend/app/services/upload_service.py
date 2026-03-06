"""Unified file upload service.

Shared by:
- POST /api/v1/library/files/upload  (new canonical entry)
- POST /api/v1/files                 (legacy compat facade)
- POST /api/v1/kb/documents          (KB compat, adds doc_type etc.)
"""
from __future__ import annotations

import hashlib
import uuid
from pathlib import Path
from typing import Any, Optional

from fastapi import UploadFile

from app.core.config import get_settings
from app.core.database import execute, fetch_one, utc_now_iso
from app.core.storage import get_storage


def save_uploaded_files(
    conn,
    *,
    files: list[UploadFile],
    user_id: str,
    source_channel: str = "library_upload",
    visibility_scope: str = "user",
    owner_user_id: Optional[str] = None,
    folder_id: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Persist uploaded files to storage and database.

    Args:
        owner_user_id: Override the owner. Defaults to user_id if not set.
                       Use 'system' for system-scoped uploads (e.g. KB admin).

    Returns a list of file metadata dicts (one per non-empty file).
    """
    effective_owner = owner_user_id or user_id
    settings = get_settings()
    results: list[dict[str, Any]] = []

    for file in files:
        content = file.file.read()
        if not content:
            continue

        file_id = str(uuid.uuid4())
        suffix = Path(file.filename or "uploaded.pdf").suffix or ".pdf"
        name = f"{file_id}{suffix}"
        target = settings.uploads_dir / name
        get_storage().save(str(target), content)

        original_name = file.filename or name
        sha256 = hashlib.sha256(content).hexdigest()
        size = len(content)
        now = utc_now_iso()

        execute(
            conn,
            """
            INSERT INTO files(file_id, original_name, stored_path, file_sha256, file_size_bytes,
                              uploaded_by, created_at,
                              visibility_scope, owner_user_id, folder_id,
                              source_channel, lifecycle_status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                file_id,
                original_name,
                str(target),
                sha256,
                size,
                user_id,
                now,
                visibility_scope,
                effective_owner,
                folder_id,
                source_channel,
                "active",
            ),
        )

        results.append({
            "file_id": file_id,
            "original_name": original_name,
            "stored_path": str(target),
            "file_sha256": sha256,
            "file_size_bytes": size,
            "visibility_scope": visibility_scope,
            "owner_user_id": effective_owner,
            "folder_id": folder_id,
            "source_channel": source_channel,
            "lifecycle_status": "active",
        })

    return results


def create_pending_kb_document(
    conn,
    *,
    file_record: dict[str, Any],
) -> dict[str, Any]:
    """Create a placeholder kb_documents row for a newly uploaded file.

    Sets parse_status='pending', index_status='pending', is_searchable=false.
    Returns the created row metadata (doc_id + statuses).
    """
    doc_id = str(uuid.uuid4())
    file_id = file_record["file_id"]

    execute(
        conn,
        """
        INSERT INTO kb_documents(
          doc_id, doc_title, doc_type, source_file_id,
          upload_status, parse_status, index_status,
          total_pages, ocr_pages, parse_failed_pages, quality_score, created_at,
          visibility_scope, owner_user_id, source_channel, is_searchable
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            doc_id,
            file_record["original_name"],
            "unknown",
            file_id,
            "uploaded",
            "pending",
            "pending",
            0,
            0,
            0,
            0.0,
            utc_now_iso(),
            file_record["visibility_scope"],
            file_record["owner_user_id"],
            file_record["source_channel"],
            False,
        ),
    )

    return {
        "doc_id": doc_id,
        "parse_status": "pending",
        "index_status": "pending",
        "is_searchable": False,
    }


def build_upload_response(
    conn,
    file_records: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build the stable response contract for uploaded files.

    For each file, looks up whether a kb_document already exists
    (via source_file_id) and includes doc status if so.
    """
    response: list[dict[str, Any]] = []

    for rec in file_records:
        file_id = rec["file_id"]

        # Check if a kb_document was created for this file
        doc_row = fetch_one(
            conn,
            """SELECT doc_id, parse_status, index_status, is_searchable
               FROM kb_documents WHERE source_file_id = %s""",
            (file_id,),
        )

        entry: dict[str, Any] = {
            "file_id": file_id,
            "original_name": rec["original_name"],
            "visibility_scope": rec["visibility_scope"],
            "folder_id": rec.get("folder_id"),
            "source_channel": rec["source_channel"],
            "doc_id": doc_row["doc_id"] if doc_row else None,
            "parse_status": doc_row["parse_status"] if doc_row else None,
            "index_status": doc_row["index_status"] if doc_row else None,
            "is_searchable": bool(doc_row["is_searchable"]) if doc_row else False,
        }
        response.append(entry)

    return response
