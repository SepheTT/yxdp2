"""Unified file upload service.

Shared by:
- POST /api/v1/library/files/upload  (new canonical entry)
- POST /api/v1/files                 (legacy compat facade)
- POST /api/v1/kb/documents          (KB compat, adds doc_type etc.)

Streaming upload: writes to .part temp files, computes SHA256 on-the-fly,
then atomic-renames to final path. Supports SHA256 dedup via skip_dedup flag.
"""
from __future__ import annotations

import hashlib
import logging
import os
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from fastapi import UploadFile

from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.core.storage import (
    STORAGE_BACKEND_LOCAL,
    STORAGE_STATUS_AVAILABLE,
    StorageKeyError,
    build_file_storage_key,
    get_storage,
    require_local_path,
)

logger = logging.getLogger(__name__)

# Stream chunk size for upload processing
UPLOAD_CHUNK_SIZE = 64 * 1024  # 64KB
# Max file size enforced at backend (100MB)
MAX_FILE_SIZE_BYTES = 100 * 1024 * 1024

# Allowed file extensions for library upload
ALLOWED_EXTENSIONS = {
    ".pdf", ".doc", ".docx", ".rtf", ".txt", ".md",
    ".csv", ".tsv", ".xlsx", ".xls",
    ".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff",
}


@dataclass
class UploadBatchResult:
    """Structured return type for save_uploaded_files()."""
    uploaded: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, Any]] = field(default_factory=list)
    failed: list[dict[str, Any]] = field(default_factory=list)


def save_uploaded_files(
    conn,
    *,
    files: list[UploadFile],
    user_id: str,
    source_channel: str = "library_upload",
    visibility_scope: str = "user",
    owner_user_id: Optional[str] = None,
    folder_id: Optional[str] = None,
    skip_dedup: bool = False,
    check_extension: bool = False,
    relative_paths: Optional[list[Optional[str]]] = None,
) -> UploadBatchResult:
    """Persist uploaded files to storage and database via streaming upload.

    Args:
        skip_dedup: If True, skip files whose SHA256 already exists in the same scope.
                    If False (default), always mint new file rows.
        check_extension: If True, reject files with unsupported extensions.
                         If False (default), accept all files (legacy compat).

    When skip_dedup=False, this function uses all-or-nothing semantics:
    any single file failure raises an exception (caller should handle rollback).

    Returns UploadBatchResult with uploaded/skipped/failed lists.
    """
    effective_owner = owner_user_id or user_id
    storage = get_storage()
    result = UploadBatchResult()

    # Track SHA256 seen in this batch (for intra-batch dedup when skip_dedup=True)
    batch_seen_sha256: set[str] = set()
    # Track finalized file paths for rollback cleanup when skip_dedup=False
    finalized_paths: list[Path] = []

    for idx, file in enumerate(files):
        original_name = file.filename or "uploaded.pdf"
        suffix = Path(original_name).suffix.lower() or ".pdf"
        rel_path = relative_paths[idx] if relative_paths and idx < len(relative_paths) else None

        # Extension check (only when explicitly requested)
        if check_extension and suffix not in ALLOWED_EXTENSIONS:
            if skip_dedup:
                result.skipped.append({
                    "original_name": original_name,
                    "relative_path": rel_path,
                    "reason": "skipped_unsupported",
                })
                continue
            else:
                _cleanup_finalized(finalized_paths)
                raise ValueError(f"UNSUPPORTED_EXTENSION:{original_name}")

        # Stream to .part temp file, computing SHA256 and size on the fly
        file_id = str(uuid.uuid4())
        storage_key = build_file_storage_key("uploads", file_id, original_name)
        final_path = storage.local_path(storage_key)
        part_name = f".upload_{file_id}{suffix}.part"
        part_path = final_path.parent / part_name

        sha256_hash = hashlib.sha256()
        total_size = 0

        try:
            final_path.parent.mkdir(parents=True, exist_ok=True)
            with open(part_path, "wb") as f:
                while True:
                    chunk = file.file.read(UPLOAD_CHUNK_SIZE)
                    if not chunk:
                        break
                    total_size += len(chunk)
                    if total_size > MAX_FILE_SIZE_BYTES:
                        raise ValueError(f"FILE_TOO_LARGE:{original_name}")
                    sha256_hash.update(chunk)
                    f.write(chunk)
        except Exception:
            # Clean up .part file on any error
            if part_path.exists():
                try:
                    part_path.unlink()
                except OSError:
                    pass
            # Also clean up prior finalized files if atomic batch (skip_dedup=False)
            if not skip_dedup:
                _cleanup_finalized(finalized_paths)
            raise

        sha256 = sha256_hash.hexdigest()

        # Skip empty files
        if total_size == 0:
            _cleanup_file(part_path)
            if skip_dedup:
                result.skipped.append({
                    "original_name": original_name,
                    "relative_path": rel_path,
                    "reason": "skipped_empty",
                })
                continue
            else:
                _cleanup_finalized(finalized_paths)
                raise ValueError(f"EMPTY_FILE:{original_name}")

        # Dedup check (only when skip_dedup=True)
        if skip_dedup:
            # Intra-batch dedup
            if sha256 in batch_seen_sha256:
                _cleanup_file(part_path)
                result.skipped.append({
                    "original_name": original_name,
                    "relative_path": rel_path,
                    "reason": "skipped_duplicate",
                })
                continue

            # DB-level dedup within same scope
            existing = _find_existing_file(conn, sha256=sha256,
                                           visibility_scope=visibility_scope,
                                           owner_user_id=effective_owner)
            if existing:
                _cleanup_file(part_path)
                result.skipped.append({
                    "original_name": original_name,
                    "relative_path": rel_path,
                    "reason": "skipped_duplicate",
                    "existing_file_id": existing["file_id"],
                })
                continue

        batch_seen_sha256.add(sha256)

        # Atomic rename .part -> final
        try:
            os.replace(str(part_path), str(final_path))
        except OSError:
            _cleanup_file(part_path)
            if skip_dedup:
                result.failed.append({
                    "original_name": original_name,
                    "relative_path": rel_path,
                    "reason": "storage_write_failed",
                })
                continue
            else:
                _cleanup_finalized(finalized_paths)
                raise

        finalized_paths.append(final_path)

        # DB insert
        now = utc_now_iso()
        try:
            execute(
                conn,
                """
                INSERT INTO files(file_id, original_name, stored_path, file_sha256, file_size_bytes,
                                  uploaded_by, created_at,
                                  storage_backend, storage_key, storage_status, storage_last_checked_at,
                                  visibility_scope, owner_user_id, folder_id,
                                  source_channel, lifecycle_status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    file_id,
                    original_name,
                    str(final_path),
                    sha256,
                    total_size,
                    user_id,
                    now,
                    STORAGE_BACKEND_LOCAL,
                    storage_key,
                    STORAGE_STATUS_AVAILABLE,
                    now,
                    visibility_scope,
                    effective_owner,
                    folder_id,
                    source_channel,
                    "active",
                ),
            )
        except Exception:
            # Clean up ALL finalized files (this one + prior) for atomic rollback
            _cleanup_finalized(finalized_paths)
            raise

        file_record = {
            "file_id": file_id,
            "original_name": original_name,
            "stored_path": str(final_path),
            "storage_backend": STORAGE_BACKEND_LOCAL,
            "storage_key": storage_key,
            "storage_status": STORAGE_STATUS_AVAILABLE,
            "storage_last_checked_at": now,
            "file_sha256": sha256,
            "file_size_bytes": total_size,
            "visibility_scope": visibility_scope,
            "owner_user_id": effective_owner,
            "folder_id": folder_id,
            "source_channel": source_channel,
            "lifecycle_status": "active",
        }
        result.uploaded.append(file_record)

    return result


def _find_existing_file(
    conn,
    *,
    sha256: str,
    visibility_scope: str,
    owner_user_id: str,
) -> Optional[dict[str, Any]]:
    """Check if an active file with same SHA256 exists in the same scope.

    Prefers files that have a searchable KB document (best quality),
    falling back to the most recently created file.
    """
    scope_filter = (
        "f.visibility_scope = 'system'"
        if visibility_scope == "system"
        else "f.visibility_scope = 'user' AND f.owner_user_id = %s"
    )
    params: list = [sha256]
    if visibility_scope != "system":
        params.append(owner_user_id)

    rows = fetch_all(
        conn,
        f"""SELECT f.file_id, f.storage_backend, f.storage_key, f.stored_path FROM files f
            LEFT JOIN kb_documents d ON d.source_file_id = f.file_id
            WHERE f.file_sha256 = %s AND {scope_filter}
              AND f.lifecycle_status = 'active'
            ORDER BY (d.is_searchable IS TRUE) DESC, f.created_at DESC""",
        tuple(params),
    )
    # Prefer files whose physical file actually exists on disk
    for row in rows:
        try:
            path = require_local_path(row)
        except (FileNotFoundError, StorageKeyError, ValueError) as exc:
            logger.warning("Failed to resolve candidate duplicate file", exc_info=exc)
            path = None
        if path is not None and path.is_file():
            return dict(row)
    # Fallback: return first match even if file missing (preserves KB metadata)
    return dict(rows[0]) if rows else None


def _cleanup_file(path: Path) -> None:
    """Best-effort file cleanup."""
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def _cleanup_finalized(paths: list[Path]) -> None:
    """Best-effort cleanup of all finalized files from a failed atomic batch."""
    for p in paths:
        _cleanup_file(p)


def register_copied_file(
    conn,
    *,
    source_path: str | Path,
    original_name: str,
    user_id: str,
    source_channel: str,
    visibility_scope: str = "user",
    owner_user_id: Optional[str] = None,
    folder_id: Optional[str] = None,
) -> dict[str, Any]:
    """Copy an existing local file into uploads storage and register it in `files`."""
    source = Path(source_path)
    if not source.is_file():
        raise ValueError("SOURCE_FILE_NOT_FOUND")

    effective_owner = owner_user_id or user_id
    suffix = source.suffix.lower() or Path(original_name).suffix.lower() or ".bin"
    storage = get_storage()
    file_id = str(uuid.uuid4())
    storage_key = build_file_storage_key("uploads", file_id, original_name or source.name)
    final_path = storage.local_path(storage_key)
    part_name = f".upload_{file_id}{suffix}.part"
    part_path = final_path.parent / part_name
    sha256_hash = hashlib.sha256()
    total_size = 0

    final_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with source.open("rb") as src, part_path.open("wb") as dst:
            while True:
                chunk = src.read(UPLOAD_CHUNK_SIZE)
                if not chunk:
                    break
                total_size += len(chunk)
                if total_size > MAX_FILE_SIZE_BYTES:
                    raise ValueError(f"FILE_TOO_LARGE:{original_name}")
                sha256_hash.update(chunk)
                dst.write(chunk)
        if total_size == 0:
            raise ValueError(f"EMPTY_FILE:{original_name}")
        os.replace(str(part_path), str(final_path))
    except Exception:
        _cleanup_file(part_path)
        _cleanup_file(final_path)
        raise

    now = utc_now_iso()
    sha256 = sha256_hash.hexdigest()
    try:
        execute(
            conn,
            """
            INSERT INTO files(file_id, original_name, stored_path, file_sha256, file_size_bytes,
                              uploaded_by, created_at,
                              storage_backend, storage_key, storage_status, storage_last_checked_at,
                              visibility_scope, owner_user_id, folder_id,
                              source_channel, lifecycle_status)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                file_id,
                original_name,
                str(final_path),
                sha256,
                total_size,
                user_id,
                now,
                STORAGE_BACKEND_LOCAL,
                storage_key,
                STORAGE_STATUS_AVAILABLE,
                now,
                visibility_scope,
                effective_owner,
                folder_id,
                source_channel,
                "active",
            ),
        )
    except Exception:
        _cleanup_file(final_path)
        raise

    return {
        "file_id": file_id,
        "original_name": original_name,
        "stored_path": str(final_path),
        "storage_backend": STORAGE_BACKEND_LOCAL,
        "storage_key": storage_key,
        "storage_status": STORAGE_STATUS_AVAILABLE,
        "storage_last_checked_at": now,
        "file_sha256": sha256,
        "file_size_bytes": total_size,
        "visibility_scope": visibility_scope,
        "owner_user_id": effective_owner,
        "folder_id": folder_id,
        "source_channel": source_channel,
        "lifecycle_status": "active",
    }


def create_pending_kb_document(
    conn,
    *,
    file_record: dict[str, Any],
    doc_type: str = "other",
    parse_strategy_override: str | None = None,
    kb_tier: str | None = None,
    department_id: str | None = None,
) -> dict[str, Any]:
    """Create a placeholder kb_documents row for a newly uploaded file.

    Sets parse_status='pending', index_status='pending', is_searchable=false.

    Args:
        parse_strategy_override: If provided, use this strategy instead of the
            system default. Used by Chat uploads to force "adaptive" for PDFs.

    Returns the created row metadata (doc_id + statuses).
    """
    doc_id = str(uuid.uuid4())
    file_id = file_record["file_id"]

    # Determine parse_strategy for PDF files
    parse_strategy = None
    storage_ref = str(
        file_record.get("storage_key")
        or file_record.get("stored_path")
        or file_record.get("original_name")
        or ""
    ).lower()
    if storage_ref.endswith(".pdf"):
        if parse_strategy_override:
            parse_strategy = parse_strategy_override
        else:
            from app.services.system_settings_service import get_kb_default_pdf_parse_strategy
            parse_strategy = get_kb_default_pdf_parse_strategy(conn)

    execute(
        conn,
        """
        INSERT INTO kb_documents(
          doc_id, doc_title, doc_type, source_file_id,
          upload_status, parse_status, index_status,
          total_pages, ocr_pages, parse_failed_pages, quality_score, created_at,
          visibility_scope, owner_user_id, source_channel, is_searchable,
          parse_strategy, status_updated_at,
          kb_tier, department_id
        ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW(),%s,%s)
        """,
        (
            doc_id,
            file_record["original_name"],
            doc_type,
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
            parse_strategy,
            kb_tier,
            department_id,
        ),
    )

    return {
        "doc_id": doc_id,
        "doc_type": doc_type,
        "parse_status": "pending",
        "index_status": "pending",
        "is_searchable": False,
        "kb_tier": kb_tier,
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
            """SELECT doc_id, doc_type, parse_status, index_status, is_searchable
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
            "doc_type": doc_row["doc_type"] if doc_row else None,
            "parse_status": doc_row["parse_status"] if doc_row else None,
            "index_status": doc_row["index_status"] if doc_row else None,
            "is_searchable": bool(doc_row["is_searchable"]) if doc_row else False,
        }
        response.append(entry)

    return response


def cleanup_stale_uploads() -> None:
    """Clean up stale .part temp files and finalized orphans from interrupted uploads.

    Called at startup. Removes:
    1. .part files older than 1 hour (interrupted streaming uploads)
    2. Finalized files (UUID-named) older than 1 hour that have no matching files row
       (interrupted transactions after os.replace but before commit)
    """
    settings = get_settings()
    uploads_dir = settings.uploads_dir
    if not uploads_dir.exists():
        return
    import re
    import time
    cutoff = time.time() - 3600

    # Phase 1: stale .part files
    for p in uploads_dir.glob(".upload_*.part"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
                logger.info("Cleaned up stale upload temp file: %s", p.name)
        except OSError:
            pass

    # Phase 2: finalized orphans (UUID-named files with no DB row)
    uuid_pattern = re.compile(
        r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.\w+$"
    )
    candidates = []
    for p in uploads_dir.iterdir():
        if not p.is_file():
            continue
        if not uuid_pattern.match(p.name):
            continue
        try:
            if p.stat().st_mtime < cutoff:
                candidates.append(p)
        except OSError:
            pass

    if not candidates:
        return

    # Batch check which storage references exist in the DB.
    # Prefer storage_key, but keep stored_path fallback during shadow-write.
    from app.core.database import fetch_all, get_conn
    try:
        with get_conn() as conn:
            path_strs = [str(p) for p in candidates]
            storage_keys = [f"uploads/{p.name}" for p in candidates]
            rows = fetch_all(
                conn,
                """
                SELECT storage_key, stored_path
                FROM files
                WHERE storage_key = ANY(%s) OR stored_path = ANY(%s)
                """,
                (storage_keys, path_strs),
            )
            known_keys = {str(r.get("storage_key") or "") for r in rows if r.get("storage_key")}
            known_paths = {str(r.get("stored_path") or "") for r in rows if r.get("stored_path")}

        for p in candidates:
            storage_key = f"uploads/{p.name}"
            if storage_key not in known_keys and str(p) not in known_paths:
                try:
                    p.unlink()
                    logger.info("Cleaned up orphaned upload file: %s", p.name)
                except OSError:
                    pass
    except Exception:
        logger.exception("Failed to clean up orphaned upload files")
