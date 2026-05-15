from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.services.external_skill_exposure_readiness_service import (
    ExternalExposureReadinessError,
    resolve_external_exposure_readiness,
)
from app.services.external_skill_facade_admin_runtime_service import (
    ExternalFacadeAdminError,
    admin_mark_external_run_failed,
    admin_retry_external_run,
    cleanup_external_artifact_orphans,
    inspect_external_skill_run,
)

router = APIRouter(prefix="/admin/external", tags=["external-admin"])


class AdminFailExternalRunRequest(BaseModel):
    reason: str = Field(default="marked failed by admin", max_length=500)


class AdminRetryExternalRunRequest(BaseModel):
    confirm: bool = Field(...)


class AdminArtifactJanitorRequest(BaseModel):
    dry_run: bool = True
    part_max_age_seconds: int = Field(default=6 * 60 * 60, ge=0)
    orphan_max_age_seconds: int = Field(default=24 * 60 * 60, ge=0)


def _admin_error(exc: ExternalFacadeAdminError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"error": "EXTERNAL_FACADE_ADMIN_ERROR", "message": exc.message},
    )


def _normalize_external_run_id(raw: str) -> str:
    try:
        return str(uuid.UUID(str(raw)))
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=404,
            detail={"error": "EXTERNAL_RUN_NOT_FOUND", "message": "external run not found"},
        ) from exc


def _normalize_uuid_path(raw: str, *, code: str, message: str) -> str:
    try:
        return str(uuid.UUID(str(raw)))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=404, detail={"error": code, "message": message}) from exc


def _readiness_error(exc: ExternalExposureReadinessError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"error": exc.code, "message": exc.message},
    )


@router.get("/skills/{skill_id}/exposure-readiness")
def external_skill_exposure_readiness_endpoint(
    skill_id: str,
    skill_version_id: str = Query(...),
    tenant_id: Optional[str] = Query(default=None),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    normalized_skill_id = _normalize_uuid_path(
        skill_id,
        code="SKILL_NOT_FOUND",
        message="skill not found",
    )
    normalized_version_id = _normalize_uuid_path(
        skill_version_id,
        code="SKILL_VERSION_NOT_FOUND",
        message="skill version not found",
    )
    try:
        return resolve_external_exposure_readiness(
            conn,
            skill_id=normalized_skill_id,
            skill_version_id=normalized_version_id,
            tenant_id=tenant_id,
        )
    except ExternalExposureReadinessError as exc:
        raise _readiness_error(exc) from exc


@router.get("/skill-runs/{external_run_id}")
def inspect_external_skill_run_endpoint(
    external_run_id: str,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        return inspect_external_skill_run(conn, _normalize_external_run_id(external_run_id))
    except ExternalFacadeAdminError as exc:
        raise _admin_error(exc) from exc


@router.post("/skill-runs/{external_run_id}/fail")
def fail_external_skill_run_endpoint(
    external_run_id: str,
    body: AdminFailExternalRunRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        return admin_mark_external_run_failed(
            conn,
            _normalize_external_run_id(external_run_id),
            reason=body.reason,
            actor_user_id=current_user.user_id,
        )
    except ExternalFacadeAdminError as exc:
        raise _admin_error(exc) from exc


@router.post("/skill-runs/{external_run_id}/retry")
def retry_external_skill_run_endpoint(
    external_run_id: str,
    body: AdminRetryExternalRunRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    if not body.confirm:
        raise HTTPException(
            status_code=400,
            detail={"error": "REQUEST_VALIDATION_FAILED", "message": "confirm must be true"},
        )
    try:
        return admin_retry_external_run(
            conn,
            _normalize_external_run_id(external_run_id),
            actor_user_id=current_user.user_id,
        )
    except ExternalFacadeAdminError as exc:
        raise _admin_error(exc) from exc


@router.post("/artifacts/janitor")
def cleanup_external_artifact_orphans_endpoint(
    body: AdminArtifactJanitorRequest,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    return cleanup_external_artifact_orphans(
        conn,
        dry_run=body.dry_run,
        part_max_age_seconds=body.part_max_age_seconds,
        orphan_max_age_seconds=body.orphan_max_age_seconds,
    )
