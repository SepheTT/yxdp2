from __future__ import annotations

import uuid
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.services.external_skill_exposure_readiness_service import (
    ExternalExposureReadinessError,
    list_external_exposure_readiness,
    resolve_external_exposure_readiness,
    resolve_external_exposure_readiness_batch,
)
from app.services.external_interface_profile_materialization_service import (
    materialize_matching_external_interface_profile_for_version,
)
from app.services.external_skill_exposure_admin_service import (
    ExternalExposureAdminError,
    create_admin_exposure,
    get_admin_exposure,
    list_admin_exposures,
    rotate_admin_exposure_key,
    update_admin_exposure,
    validate_admin_exposure_request,
)
from app.services.external_skill_facade_admin_runtime_service import (
    ExternalFacadeAdminError,
    admin_mark_external_run_failed,
    admin_retry_external_run,
    cleanup_external_artifact_orphans,
    inspect_external_skill_run,
    list_external_skill_runs,
)
from app.services.external_tenant_admin_service import (
    ExternalTenantAdminError,
    create_external_tenant,
    ensure_external_tenant_facade_user,
    get_external_tenant,
    list_external_tenants,
    rotate_external_tenant_key,
    update_external_tenant,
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


class AdminExposureCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: Optional[str] = None
    skill_id: str
    skill_version_id: str
    external_skill_id: str
    display_name: str
    result_envelope_version: Optional[Literal["external_result_envelope/v1"]] = None
    file_policy: Optional[dict[str, Any]] = None
    runtime_options: dict[str, Any] = Field(default_factory=dict)


class AdminExposureUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    display_name: Optional[str] = None
    status: Optional[str] = None
    file_policy: Optional[dict[str, Any]] = None
    runtime_options: Optional[dict[str, Any]] = None


class AdminExposureValidateFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_file_id: str
    original_name: Optional[str] = None
    content_type: str
    size_bytes: int = Field(..., ge=0)


class AdminExposureValidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = ""
    request: dict[str, Any] = Field(default_factory=dict)
    files: list[AdminExposureValidateFile] = Field(default_factory=list)


class AdminExposureReadinessBatchItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skill_id: str
    skill_version_id: str


class AdminExposureReadinessBatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: Optional[str] = None
    items: list[AdminExposureReadinessBatchItem] = Field(default_factory=list, max_length=100)


class AdminExternalTenantCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: str
    tenant_name: str
    department: str = "external"
    status: str = "active"
    ensure_facade_user: bool = True
    generate_api_key: bool = True


class AdminExternalTenantUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_name: Optional[str] = None
    status: Optional[str] = None


class AdminExternalTenantEnsureFacadeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department: str = "external"


def _admin_error(exc: ExternalFacadeAdminError) -> HTTPException:
    return HTTPException(
        status_code=exc.status_code,
        detail={"error": "EXTERNAL_FACADE_ADMIN_ERROR", "message": exc.message},
    )


def _exposure_admin_error(exc: ExternalExposureAdminError) -> HTTPException:
    detail: dict[str, Any] = {"error": exc.code, "message": exc.message}
    if exc.details:
        detail["details"] = exc.details
    return HTTPException(status_code=exc.status_code, detail=detail)


def _tenant_admin_error(exc: ExternalTenantAdminError) -> HTTPException:
    detail: dict[str, Any] = {"error": exc.code, "message": exc.message}
    if exc.details:
        detail["details"] = exc.details
    return HTTPException(status_code=exc.status_code, detail=detail)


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


@router.post("/skills/{skill_id}/versions/{skill_version_id}/materialize-profile")
def external_skill_profile_materialization_endpoint(
    skill_id: str,
    skill_version_id: str,
    tenant_id: Optional[str] = Query(default=None),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    """Materialize a version-scoped external interface row.

    tenant_id only scopes the post-materialization readiness response; the
    materialized interface itself is version-scoped, not tenant-scoped.
    """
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
    report = materialize_matching_external_interface_profile_for_version(
        conn,
        skill_id=normalized_skill_id,
        skill_version_id=normalized_version_id,
    )
    if not (report.get("inserted") or report.get("existing")):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "EXTERNAL_PROFILE_MATERIALIZATION_SKIPPED",
                "message": "No certified external API profile could be prepared for this skill version.",
                "details": report,
            },
        )
    try:
        readiness = resolve_external_exposure_readiness(
            conn,
            skill_id=normalized_skill_id,
            skill_version_id=normalized_version_id,
            tenant_id=tenant_id,
        )
    except ExternalExposureReadinessError as exc:
        return {
            "materialization": report,
            "readiness": None,
            "readiness_error": {
                "error": exc.code,
                "message": exc.message,
                "status_code": exc.status_code,
            },
        }
    return {"materialization": report, "readiness": readiness, "readiness_error": None}


@router.post("/skills/exposure-readiness:batch")
def external_skill_exposure_readiness_batch_endpoint(
    body: AdminExposureReadinessBatchRequest,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    items: list[dict[str, str]] = []
    for item in body.items:
        items.append(
            {
                "skill_id": _normalize_uuid_path(
                    item.skill_id,
                    code="SKILL_NOT_FOUND",
                    message="skill not found",
                ),
                "skill_version_id": _normalize_uuid_path(
                    item.skill_version_id,
                    code="SKILL_VERSION_NOT_FOUND",
                    message="skill version not found",
                ),
            }
        )
    try:
        return resolve_external_exposure_readiness_batch(
            conn,
            items=items,
            tenant_id=body.tenant_id,
        )
    except ExternalExposureReadinessError as exc:
        raise _readiness_error(exc) from exc


@router.get("/skills/exposure-readiness-list")
def external_skill_exposure_readiness_list_endpoint(
    tenant_id: Optional[str] = Query(default=None),
    capability_type: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    profile: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=100),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    return list_external_exposure_readiness(
        conn,
        tenant_id=tenant_id,
        capability_type=capability_type,
        status=status,
        profile=profile,
        search=search,
        limit=limit,
    )


@router.get("/tenants")
def list_external_tenants_endpoint(
    status: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=100),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        return list_external_tenants(conn, status=status, search=search, limit=limit)
    except ExternalTenantAdminError as exc:
        raise _tenant_admin_error(exc) from exc


@router.post("/tenants")
def create_external_tenant_endpoint(
    body: AdminExternalTenantCreateRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        return create_external_tenant(conn, body.model_dump(), actor_user_id=current_user.user_id)
    except ExternalTenantAdminError as exc:
        raise _tenant_admin_error(exc) from exc


@router.get("/tenants/{tenant_id}")
def get_external_tenant_endpoint(
    tenant_id: str,
    archived: bool = False,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        return get_external_tenant(conn, tenant_id, archived=archived, admin_user_id=current_user.user_id)
    except ExternalTenantAdminError as exc:
        raise _tenant_admin_error(exc) from exc


@router.patch("/tenants/{tenant_id}")
def update_external_tenant_endpoint(
    tenant_id: str,
    body: AdminExternalTenantUpdateRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        return update_external_tenant(
            conn,
            tenant_id,
            body.model_dump(exclude_unset=True),
            actor_user_id=current_user.user_id,
        )
    except ExternalTenantAdminError as exc:
        raise _tenant_admin_error(exc) from exc


@router.post("/tenants/{tenant_id}/ensure-facade-user")
def ensure_external_tenant_facade_user_endpoint(
    tenant_id: str,
    body: Optional[AdminExternalTenantEnsureFacadeRequest] = None,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        return ensure_external_tenant_facade_user(
            conn,
            tenant_id,
            department=(body.department if body else "external"),
        )
    except ExternalTenantAdminError as exc:
        raise _tenant_admin_error(exc) from exc


@router.post("/tenants/{tenant_id}/rotate-key")
def rotate_external_tenant_key_endpoint(
    tenant_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        return rotate_external_tenant_key(conn, tenant_id, actor_user_id=current_user.user_id)
    except ExternalTenantAdminError as exc:
        raise _tenant_admin_error(exc) from exc


@router.get("/exposures")
def list_external_exposures_endpoint(
    tenant_id: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    return list_admin_exposures(conn, tenant_id=tenant_id, status=status)


@router.post("/exposures")
def create_external_exposure_endpoint(
    body: AdminExposureCreateRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        return create_admin_exposure(conn, body.model_dump(), actor_user_id=current_user.user_id)
    except ExternalExposureAdminError as exc:
        raise _exposure_admin_error(exc) from exc


@router.get("/exposures/{exposure_id}")
def get_external_exposure_endpoint(
    exposure_id: str,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        return get_admin_exposure(conn, exposure_id)
    except ExternalExposureAdminError as exc:
        raise _exposure_admin_error(exc) from exc


@router.patch("/exposures/{exposure_id}")
def update_external_exposure_endpoint(
    exposure_id: str,
    body: AdminExposureUpdateRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        return update_admin_exposure(
            conn,
            exposure_id,
            body.model_dump(exclude_unset=True),
            actor_user_id=current_user.user_id,
        )
    except ExternalExposureAdminError as exc:
        raise _exposure_admin_error(exc) from exc


@router.post("/exposures/{exposure_id}/rotate-key")
def rotate_external_exposure_key_endpoint(
    exposure_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        return rotate_admin_exposure_key(conn, exposure_id, actor_user_id=current_user.user_id)
    except ExternalExposureAdminError as exc:
        raise _exposure_admin_error(exc) from exc


@router.post("/exposures/{exposure_id}/validate-request")
def validate_external_exposure_request_endpoint(
    exposure_id: str,
    body: AdminExposureValidateRequest,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        return validate_admin_exposure_request(
            conn,
            exposure_id,
            {
                "idempotency_key": body.idempotency_key,
                "request": body.request,
                "files": [item.model_dump() for item in body.files],
            },
        )
    except ExternalExposureAdminError as exc:
        raise _exposure_admin_error(exc) from exc


@router.get("/skill-runs")
def list_external_skill_runs_endpoint(
    tenant_id: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    external_skill_id: Optional[str] = Query(default=None),
    skill_id: Optional[str] = Query(default=None),
    exposure_id: Optional[str] = Query(default=None),
    created_from: Optional[str] = Query(default=None),
    created_to: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=100),
    archived: bool = False,
    conn=Depends(get_db),
    _current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    try:
        return list_external_skill_runs(
            conn,
            tenant_id=tenant_id,
            status=status,
            external_skill_id=external_skill_id,
            skill_id=skill_id,
            exposure_id=exposure_id,
            created_from=created_from,
            created_to=created_to,
            limit=limit,
            archived=archived,
            admin_user_id=_current_user.user_id,
        )
    except ExternalFacadeAdminError as exc:
        raise _admin_error(exc) from exc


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
