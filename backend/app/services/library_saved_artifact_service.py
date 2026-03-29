"""Persisted mapping between run artifacts and library files."""
from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.services.run_artifact_service import ensure_run_read_access, resolve_accessible_artifact_path
from app.services.upload_service import register_copied_file


def list_saved_artifacts(
    conn,
    *,
    run_id: str,
    user_id: str,
    role: str,
) -> dict[str, Any]:
    """List artifacts from a run that the current user has already saved."""
    ensure_run_read_access(conn, run_id=run_id, user_id=user_id, role=role)
    rows = fetch_all(
        conn,
        """
        SELECT lsa.artifact_path,
               lsa.file_id,
               COALESCE(f.original_name, lsa.artifact_name) AS original_name
        FROM library_saved_artifacts lsa
        LEFT JOIN files f ON f.file_id = lsa.file_id
        WHERE lsa.owner_user_id = %s
          AND lsa.run_id = %s
          AND f.file_id IS NOT NULL
          AND f.lifecycle_status != 'deleted'
        ORDER BY lsa.created_at ASC
        """,
        (user_id, run_id),
    )
    return {
        "items": [
            {
                "artifact_path": row["artifact_path"],
                "file_id": row["file_id"],
                "original_name": row["original_name"],
            }
            for row in rows
        ]
    }


def save_artifact_to_library(
    conn,
    *,
    run_id: str,
    artifact_path: str,
    artifact_name: str | None,
    user_id: str,
    role: str,
) -> dict[str, Any]:
    """Copy a persisted run artifact into the library and record the mapping."""
    source_path = resolve_accessible_artifact_path(
        conn,
        run_id=run_id,
        artifact_path=artifact_path,
        user_id=user_id,
        role=role,
    )

    existing = fetch_one(
        conn,
        """
        SELECT lsa.saved_artifact_id, lsa.file_id,
               COALESCE(f.original_name, lsa.artifact_name) AS original_name
        FROM library_saved_artifacts lsa
        LEFT JOIN files f ON f.file_id = lsa.file_id
        WHERE lsa.owner_user_id = %s
          AND lsa.run_id = %s
          AND lsa.artifact_path = %s
          AND f.file_id IS NOT NULL
          AND f.lifecycle_status != 'deleted'
        """,
        (user_id, run_id, artifact_path),
    )
    if existing:
        return {
            "file_id": existing["file_id"],
            "original_name": existing["original_name"],
            "saved_to_library": True,
            "already_saved": True,
        }

    display_name = (artifact_name or Path(artifact_path).name or source_path.name).strip() or source_path.name
    file_record = register_copied_file(
        conn,
        source_path=source_path,
        original_name=display_name,
        user_id=user_id,
        owner_user_id=user_id,
        visibility_scope="user",
        source_channel="chat_artifact",
    )

    now = utc_now_iso()
    existing_mapping = fetch_one(
        conn,
        """
        SELECT saved_artifact_id
        FROM library_saved_artifacts
        WHERE owner_user_id = %s AND run_id = %s AND artifact_path = %s
        """,
        (user_id, run_id, artifact_path),
    )
    if existing_mapping:
        execute(
            conn,
            """
            UPDATE library_saved_artifacts
            SET file_id = %s,
                artifact_name = %s,
                updated_at = %s
            WHERE saved_artifact_id = %s
            """,
            (file_record["file_id"], display_name, now, existing_mapping["saved_artifact_id"]),
        )
    else:
        execute(
            conn,
            """
            INSERT INTO library_saved_artifacts(
              saved_artifact_id, owner_user_id, run_id, artifact_path,
              artifact_name, file_id, created_at, updated_at
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (str(uuid.uuid4()), user_id, run_id, artifact_path, display_name, file_record["file_id"], now, now),
        )
    conn.commit()

    return {
        "file_id": file_record["file_id"],
        "original_name": display_name,
        "saved_to_library": True,
        "already_saved": False,
    }
