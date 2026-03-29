"""Helpers for validating and resolving persisted run artifacts."""
from __future__ import annotations

import os
from pathlib import Path

from app.core.config import get_settings
from app.services.object_access_policy import check_object_read_access


def ensure_run_read_access(
    conn,
    *,
    run_id: str,
    user_id: str,
    role: str,
) -> None:
    """Raise ValueError when the current user cannot read the run."""
    acl_error = check_object_read_access(
        conn,
        table_name="general_runs",
        id_column="run_id",
        id_value=run_id,
        user_id=user_id,
        role=role,
        owner_column="user_id",
    )
    if acl_error == "not_found":
        raise ValueError("ARTIFACT_RUN_NOT_FOUND")
    if acl_error:
        raise ValueError("ARTIFACT_ACCESS_DENIED")


def resolve_accessible_artifact_path(
    conn,
    *,
    run_id: str,
    artifact_path: str,
    user_id: str,
    role: str,
) -> Path:
    """Validate run access + relative path, returning the concrete artifact path."""
    ensure_run_read_access(conn, run_id=run_id, user_id=user_id, role=role)

    requested_rel = Path(artifact_path)
    if (
        not artifact_path
        or requested_rel.is_absolute()
        or any(part in {"", ".", ".."} for part in requested_rel.parts)
    ):
        raise ValueError("INVALID_ARTIFACT_PATH")

    settings = get_settings()
    artifacts_dir = Path(settings.storage_root) / "artifacts" / run_id
    file_path = (artifacts_dir / requested_rel).resolve()
    artifacts_root = artifacts_dir.resolve()

    if file_path != artifacts_root and not str(file_path).startswith(str(artifacts_root) + os.sep):
        raise ValueError("INVALID_ARTIFACT_PATH")
    if not file_path.is_file():
        raise ValueError("ARTIFACT_NOT_FOUND")
    return file_path
