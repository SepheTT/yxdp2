from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.services.skill_asset_export_service import (
    SkillAssetExportError,
    create_skill_asset_export,
    export_skill_asset_export,
    get_skill_asset_export,
    preflight_skill_asset_export,
)
from app.services.skill_asset_import_service import (
    SkillAssetImportError,
    create_skill_asset_import,
    distribute_skill_asset_import,
    get_skill_asset_import,
    import_skill_asset_import,
    preflight_skill_asset_import,
)


router = APIRouter(prefix="/skill-assets", tags=["skill-assets"])


class SkillAssetExportItemRequest(BaseModel):
    skill_id: str
    skill_version_id: str
    required: bool = True


class SkillAssetExportCreateRequest(BaseModel):
    export_type: Literal["release", "backup"] = "release"
    source_env: str = Field(min_length=1)
    target_env: Optional[str] = None
    items: list[SkillAssetExportItemRequest] = Field(min_length=1)


class SkillAssetImportCreateRequest(BaseModel):
    manifest_path: str = Field(min_length=1)
    source_git_repo: Optional[str] = None
    source_git_commit_sha: Optional[str] = None


def _raise_asset_error(exc: Exception) -> None:
    message = str(exc) or exc.__class__.__name__
    if "not_found" in message or "not found" in message:
        raise HTTPException(status_code=404, detail=message) from exc
    bad_request_markers = (
        "not_published",
        "invalid",
        "required",
        "duplicate",
        "missing",
        "mismatch",
        "outside",
        "unsafe",
        "unsupported",
        "not_file",
        "not_object",
    )
    if any(marker in message for marker in bad_request_markers):
        raise HTTPException(status_code=400, detail=message) from exc
    raise HTTPException(status_code=409, detail=message) from exc


@router.post("/exports")
def create_skill_asset_export_endpoint(
    payload: SkillAssetExportCreateRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        return create_skill_asset_export(
            conn,
            export_type=payload.export_type,
            source_env=payload.source_env,
            target_env=payload.target_env,
            strict=True,
            items=[item.model_dump() for item in payload.items],
            created_by=current_user.user_id,
        )
    except (SkillAssetExportError, ValueError) as exc:
        _raise_asset_error(exc)


@router.get("/exports/{export_id}")
def get_skill_asset_export_endpoint(
    export_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        return get_skill_asset_export(conn, export_id)
    except (SkillAssetExportError, ValueError) as exc:
        _raise_asset_error(exc)


@router.post("/exports/{export_id}/export")
def run_skill_asset_export_endpoint(
    export_id: str,
    dry_run: bool = Query(default=True),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        if dry_run:
            return preflight_skill_asset_export(conn, export_id)
        return export_skill_asset_export(conn, export_id)
    except (SkillAssetExportError, ValueError) as exc:
        _raise_asset_error(exc)


@router.post("/imports")
def create_skill_asset_import_endpoint(
    payload: SkillAssetImportCreateRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        return create_skill_asset_import(
            conn,
            manifest_path=payload.manifest_path,
            source_git_repo=payload.source_git_repo,
            source_git_commit_sha=payload.source_git_commit_sha,
            created_by=current_user.user_id,
        )
    except (SkillAssetImportError, ValueError) as exc:
        _raise_asset_error(exc)


@router.get("/imports/{import_id}")
def get_skill_asset_import_endpoint(
    import_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        return get_skill_asset_import(conn, import_id)
    except (SkillAssetImportError, ValueError) as exc:
        _raise_asset_error(exc)


@router.post("/imports/{import_id}/import")
def run_skill_asset_import_endpoint(
    import_id: str,
    dry_run: bool = Query(default=True),
    activate: bool = Query(default=False),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        if dry_run:
            return preflight_skill_asset_import(conn, import_id)
        return import_skill_asset_import(conn, import_id, activate=activate)
    except (SkillAssetImportError, ValueError) as exc:
        _raise_asset_error(exc)


@router.post("/imports/{import_id}/distribute")
def distribute_skill_asset_import_endpoint(
    import_id: str,
    distribution_scope: Literal["system"] = Query(default="system"),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        return distribute_skill_asset_import(
            conn,
            import_id,
            distribution_scope=distribution_scope,
            distributed_by=current_user.user_id,
        )
    except (SkillAssetImportError, ValueError) as exc:
        _raise_asset_error(exc)
