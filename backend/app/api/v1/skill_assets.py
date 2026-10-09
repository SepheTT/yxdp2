from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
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
from app.services.content_release_contract import ContentReleaseError, MAX_ARCHIVE_BYTES
from app.services.content_release_service import (
    content_release_checksum_path,
    content_release_download_path,
    create_content_release,
    export_content_release,
    get_content_release,
    import_content_target_receipt,
    list_content_release_candidates,
    preflight_content_release,
)
from app.services.content_deployment_service import (
    activate_content_deployment,
    content_deployment_receipt_path,
    create_content_deployment_from_archive,
    get_content_deployment,
    get_content_environment_state_receipt,
    install_content_deployment,
    preflight_content_deployment,
    prepare_content_restore_handoff,
    prepare_general_batch,
    reconcile_content_restore_evidence,
    retry_content_deployment_smoke,
    validate_content_deployment_asset,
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


class ContentReleaseSelectionRequest(BaseModel):
    family: Literal[
        "clinical_method_bundle",
        "general_workflow_v2",
        "general_skill",
        "uploaded_knowledge",
        "distilled_knowledge",
    ]
    skill_id: Optional[str] = None
    skill_version_id: Optional[str] = None
    doc_id: Optional[str] = None
    document_id: Optional[str] = None
    version_id: Optional[str] = None
    required: bool = True


class ContentReleaseCreateRequest(BaseModel):
    source_environment_key: str = Field(min_length=1)
    target_environment_key: str = Field(min_length=1)
    target_git_commit_sha: str = Field(min_length=40, max_length=40)
    target_schema_capabilities: list[str] = Field(default_factory=lambda: ["content_release_v1"])
    selections: list[ContentReleaseSelectionRequest] = Field(min_length=1)


class ContentReceiptImportRequest(BaseModel):
    receipt: dict[str, Any]


class ContentDeploymentPreflightRequest(BaseModel):
    backup_receipt: Optional[dict[str, Any]] = None


class ContentDeploymentInstallRequest(BaseModel):
    maintenance_confirmed: bool = False


class ContentDeploymentValidationRequest(BaseModel):
    proof_run_id: Optional[str] = None


class ContentConnectionMappingsRequest(BaseModel):
    mappings: list[dict[str, Any]] = Field(default_factory=list)


class ContentRestoreEvidenceRequest(BaseModel):
    handoff: dict[str, Any]
    backup_receipt: dict[str, Any]
    restore_result: dict[str, Any]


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


def _raise_content_error(exc: ContentReleaseError) -> None:
    if exc.code.endswith("_not_found") or exc.code in {
        "content_release_not_found",
        "content_deployment_not_found",
    }:
        status_code = 404
    elif exc.code in {"archive_too_large", "archive_expanded_size_exceeded", "archive_file_too_large"}:
        status_code = 413
    elif exc.current_state is not None or exc.category in {"remediation_required", "restore_required"}:
        status_code = 409
    else:
        status_code = 400
    raise HTTPException(status_code=status_code, detail=exc.as_dict()) from exc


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


@router.post("/content-receipts/import")
def import_content_receipt_endpoint(
    payload: ContentReceiptImportRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        return import_content_target_receipt(
            conn, receipt=payload.receipt, imported_by=current_user.user_id
        )
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.get("/content-release-candidates")
def list_content_release_candidates_endpoint(
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    return list_content_release_candidates(conn)


@router.post("/content-releases")
def create_content_release_endpoint(
    payload: ContentReleaseCreateRequest,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        return create_content_release(
            conn,
            source_environment_key=payload.source_environment_key,
            target_environment_key=payload.target_environment_key,
            target_git_commit_sha=payload.target_git_commit_sha,
            target_schema_capabilities=payload.target_schema_capabilities,
            selections=[item.model_dump() for item in payload.selections],
            created_by=current_user.user_id,
            idempotency_key=idempotency_key,
        )
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.get("/content-releases/{release_id}")
def get_content_release_endpoint(
    release_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        return get_content_release(conn, release_id)
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.post("/content-releases/{release_id}/preflight")
def preflight_content_release_endpoint(
    release_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        return preflight_content_release(conn, release_id)
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.post("/content-releases/{release_id}/export")
def export_content_release_endpoint(
    release_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        return export_content_release(conn, release_id)
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.get("/content-releases/{release_id}/download")
def download_content_release_endpoint(
    release_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        path = content_release_download_path(conn, release_id)
        return FileResponse(path, media_type="application/zip", filename=path.name)
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.get("/content-releases/{release_id}/checksum")
def download_content_release_checksum_endpoint(
    release_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        path = content_release_checksum_path(conn, release_id)
        return FileResponse(path, media_type="text/plain", filename=path.name)
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.post("/content-deployments/upload")
async def upload_content_deployment_endpoint(
    archive: UploadFile = File(...),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    suffix = Path(archive.filename or "release.zip").suffix.lower()
    if suffix != ".zip":
        raise HTTPException(status_code=400, detail={"code": "content_release_zip_required"})
    fd, raw_path = tempfile.mkstemp(prefix="yxdp2-content-upload-", suffix=".zip")
    incoming = Path(raw_path)
    total = 0
    try:
        with os.fdopen(fd, "wb") as output:
            while True:
                chunk = await archive.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_ARCHIVE_BYTES:
                    raise ContentReleaseError("archive_too_large")
                output.write(chunk)
        return create_content_deployment_from_archive(
            conn,
            incoming_path=incoming,
            created_by=current_user.user_id,
            idempotency_key=idempotency_key,
        )
    except ContentReleaseError as exc:
        _raise_content_error(exc)
    finally:
        incoming.unlink(missing_ok=True)
        await archive.close()


@router.get("/content-deployments/{deployment_id}")
def get_content_deployment_endpoint(
    deployment_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        return get_content_deployment(conn, deployment_id)
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.post("/content-deployments/{deployment_id}/preflight")
def preflight_content_deployment_endpoint(
    deployment_id: str,
    payload: ContentDeploymentPreflightRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        return preflight_content_deployment(
            conn, deployment_id, backup_receipt=payload.backup_receipt
        )
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.post("/content-deployments/{deployment_id}/install")
def install_content_deployment_endpoint(
    deployment_id: str,
    payload: ContentDeploymentInstallRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        return install_content_deployment(
            conn, deployment_id, maintenance_confirmed=payload.maintenance_confirmed
        )
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.post("/content-deployments/{deployment_id}/connection-mappings")
def content_connection_mappings_endpoint(
    deployment_id: str,
    payload: ContentConnectionMappingsRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        deployment = get_content_deployment(conn, deployment_id)
        if payload.mappings:
            raise ContentReleaseError("pilot_release_has_no_external_connection_requirements")
        return deployment
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.post("/content-deployments/{deployment_id}/validations/{asset_key:path}")
def validate_content_deployment_asset_endpoint(
    deployment_id: str,
    asset_key: str,
    payload: ContentDeploymentValidationRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        return validate_content_deployment_asset(
            conn, deployment_id, asset_key=asset_key, proof_run_id=payload.proof_run_id
        )
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.post("/content-deployments/{deployment_id}/prepare-batch")
def prepare_content_general_batch_endpoint(
    deployment_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    try:
        return prepare_general_batch(conn, deployment_id, actor_user_id=current_user.user_id)
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.post("/content-deployments/{deployment_id}/activate")
def activate_content_deployment_endpoint(
    deployment_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        return activate_content_deployment(conn, deployment_id)
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.post("/content-deployments/{deployment_id}/smoke/retry")
def retry_content_deployment_smoke_endpoint(
    deployment_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        return retry_content_deployment_smoke(conn, deployment_id)
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.post("/content-deployments/{deployment_id}/restore-handoff")
def content_restore_handoff_endpoint(
    deployment_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        path = prepare_content_restore_handoff(conn, deployment_id)
        return FileResponse(path, media_type="application/json", filename=path.name)
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.get("/content-deployments/{deployment_id}/receipt")
def content_deployment_receipt_endpoint(
    deployment_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        path = content_deployment_receipt_path(conn, deployment_id)
        return FileResponse(path, media_type="application/json", filename=path.name)
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.post("/content-environments/{target_environment_key}/restore-evidence")
def content_restore_evidence_endpoint(
    target_environment_key: str,
    payload: ContentRestoreEvidenceRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        return reconcile_content_restore_evidence(
            conn,
            target_environment_key=target_environment_key,
            handoff=payload.handoff,
            backup_receipt=payload.backup_receipt,
            restore_result=payload.restore_result,
        )
    except ContentReleaseError as exc:
        _raise_content_error(exc)


@router.get("/content-environments/{target_environment_key}/state-receipt")
def content_environment_state_receipt_endpoint(
    target_environment_key: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
):
    del current_user
    try:
        return get_content_environment_state_receipt(conn, target_environment_key)
    except ContentReleaseError as exc:
        _raise_content_error(exc)
