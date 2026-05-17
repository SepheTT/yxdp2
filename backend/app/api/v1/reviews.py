from __future__ import annotations

import secrets
from pathlib import Path
from typing import Literal, Optional
import urllib.parse

from fastapi import APIRouter, Depends, HTTPException, Query, Header, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from pydantic import BaseModel

from app.api.deps import get_db, get_current_user, require_role
from app.schemas.auth import CurrentUser
from app.core.config import get_settings
from app.core.database import execute, fetch_one, loads_json, utc_now_iso
from app.graph.progress import PHASE_GROUPS
from app.schemas.common import ok
from app.schemas.reviews import RetryReviewRequest
from app.services.review_evidence_preview_service import (
    ReviewEvidencePreviewError,
    etag_matches,
    record_review_document_access,
    resolve_review_document_source,
    resolve_review_kb_evidence_chunk,
)
from app.services.skill_run_router_service import (
    SkillRunRouteError,
    approve_case_skill_run,
    export_case_skill_run_report,
    get_case_skill_run_review_detail,
    list_skill_runs,
    set_case_skill_run_visibility,
)
from app.services.review_access_policy import check_review_read_access
from app.skill_runtime.load_findings import load_review_findings

router = APIRouter(prefix="/reviews", tags=["reviews"])


def get_review_detail(conn, run_id: str, **kwargs):
    """Compatibility wrapper for tests and integrations using the old API symbol."""
    return get_case_skill_run_review_detail(conn, run_id, **kwargs)


def export_report(conn, run_id: str, *, fmt: str = "markdown", **kwargs):
    """Compatibility wrapper for tests and integrations using the old API symbol."""
    return export_case_skill_run_report(conn, run_id, fmt=fmt, **kwargs)


def _raise_preview_http_error(exc: ReviewEvidencePreviewError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


def _build_download_disposition(original_name: str) -> str:
    suffix = Path(original_name).suffix or ""
    try:
        original_name.encode("ascii")
        ascii_fallback = original_name
    except UnicodeEncodeError:
        ascii_fallback = f"document{suffix}"
    encoded_name = urllib.parse.quote(original_name)
    return (
        f'attachment; filename="{ascii_fallback}"; '
        f"filename*=UTF-8''{encoded_name}"
    )


def _rt_get(runtime_options, key: str):
    if isinstance(runtime_options, dict):
        return runtime_options.get(key)
    return getattr(runtime_options, key, None)


def _rt_set(runtime_options, key: str, value) -> None:
    if isinstance(runtime_options, dict):
        runtime_options[key] = value
        return
    setattr(runtime_options, key, value)


def _authorize_debug_override(runtime_options, request: Request, debug_token: Optional[str], *, authenticated_user_id: str = "") -> None:
    reason = str(_rt_get(runtime_options, "debug_override_reason") or "").strip()
    _rt_set(runtime_options, "debug_override_reason", reason or None)
    _rt_set(runtime_options, "debug_override_authorized", False)
    _rt_set(runtime_options, "debug_override_actor", None)
    _rt_set(runtime_options, "debug_override_source", None)
    _rt_set(runtime_options, "debug_override_requested_at", None)
    if not reason:
        return

    expected = str(get_settings().debug_override_token or "").strip()
    provided = str(debug_token or "").strip()
    if not expected:
        raise HTTPException(status_code=403, detail="debug override is disabled: DEBUG_OVERRIDE_TOKEN is not configured")
    if not provided or not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=403, detail="invalid X-Debug-Override-Token")

    actor = (
        request.headers.get("X-Operator-Id")
        or authenticated_user_id  # from JWT/auth, not X-User-Id header
        or request.headers.get("X-User-Id")  # fallback for debug mode
        or ((request.client.host if request.client else "") or "api_token_user")
    )
    _rt_set(runtime_options, "debug_override_reason", reason[:200])
    _rt_set(runtime_options, "debug_override_authorized", True)
    _rt_set(runtime_options, "debug_override_actor", str(actor)[:120])
    _rt_set(runtime_options, "debug_override_source", "api/reviews")
    _rt_set(runtime_options, "debug_override_requested_at", utc_now_iso())


@router.post("")
def create_review_job(
    request: Request,
    x_debug_override_token: Optional[str] = Header(default=None, alias="X-Debug-Override-Token"),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    del request, x_debug_override_token, conn, current_user
    raise HTTPException(
        status_code=410,
        detail={
            "error": "reviews_create_deprecated",
            "message": "请改用 skill-first 入口发起运行：从 /my-skills 或 /market 选择 skill 后进入 /skills/{skillId}/run。",
        },
        headers={
            "Deprecation": "true",
            "Link": '</api/v1/skill-runs>; rel="successor-version"',
        },
    )


@router.get("/phases")
def get_phase_groups():
    """Return the phase group definitions for frontend display."""
    return ok(PHASE_GROUPS)


@router.get("/{run_id}/progress")
async def stream_progress(run_id: str):
    del run_id
    raise HTTPException(
        status_code=410,
        detail={
            "error": "reviews_progress_deprecated",
            "message": "旧的 review 进度订阅入口已下线，请改用 /api/v1/skill-runs/{runId}/events。",
        },
        headers={
            "Deprecation": "true",
            "Link": '</api/v1/skill-runs>; rel="successor-version"',
        },
    )


@router.post("/batch")
def create_batch_review(
    request: Request,
    x_debug_override_token: Optional[str] = Header(default=None, alias="X-Debug-Override-Token"),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    del request, x_debug_override_token, conn, current_user
    raise HTTPException(
        status_code=410,
        detail={
            "error": "reviews_batch_deprecated",
            "message": "旧的批量 review 入口已下线，请改用 skill-first 方式逐个从 /my-skills 或 /market 发起运行。",
        },
        headers={
            "Deprecation": "true",
            "Link": '</api/v1/skill-runs>; rel="successor-version"',
        },
    )


@router.get("")
def get_review_jobs(
    status: Optional[str] = Query(default=None),
    review_type: Optional[str] = Query(default=None),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        result = list_skill_runs(
            conn,
            status=status,
            review_type=review_type,
            date_from=date_from,
            date_to=date_to,
            keyword=keyword,
            page=page,
            page_size=page_size,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
        )
    except SkillRunRouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return ok(result)


@router.get("/{run_id}")
def get_review_job_detail(
    run_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        detail = get_review_detail(
            conn,
            run_id,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
        )
    except SkillRunRouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return ok(detail)


@router.get("/{run_id}/case-skill-runs")
def get_review_case_skill_runs(
    run_id: str,
    include_superseded: bool = Query(default=False),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    acl_error = check_review_read_access(
        conn,
        run_id=run_id,
        user_id=current_user.user_id,
        role=current_user.role,
        department=current_user.department,
        is_department_head=current_user.is_department_head,
    )
    if acl_error == "run_not_found":
        raise HTTPException(status_code=404, detail="run not found")
    if acl_error:
        raise HTTPException(status_code=403, detail=acl_error)
    payload = load_review_findings(conn, run_id, include_superseded=include_superseded)
    return ok({"case_skill_runs": payload["case_skill_runs"]})


@router.get("/{run_id}/evidence-links/{evidence_id}/kb-chunk-preview")
def get_review_kb_evidence_chunk_preview(
    run_id: str,
    evidence_id: str,
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        data = resolve_review_kb_evidence_chunk(
            conn,
            run_id=run_id,
            evidence_id=evidence_id,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
        )
    except ReviewEvidencePreviewError as exc:
        _raise_preview_http_error(exc)

    record_review_document_access(
        conn,
        run_id=run_id,
        user_id=current_user.user_id,
        client_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("User-Agent"),
        evidence_id=evidence_id,
        source_kind="kb",
        source_id=str(data["source_id"]),
        source_chunk_id=str(data["source_chunk_id"]),
        requested_page_no=data.get("page_no"),
        access_type="kb_chunk",
    )
    return ok(data)


@router.get("/{run_id}/document-sources/{source_kind}/{source_id}/meta")
def get_review_document_source_meta(
    run_id: str,
    source_kind: Literal["kb", "case", "table_cell"],
    source_id: str,
    request: Request,
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
    page_no: Optional[int] = Query(default=None, ge=1),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        resolved = resolve_review_document_source(
            conn,
            run_id=run_id,
            source_kind=source_kind,
            source_id=source_id,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
        )
    except ReviewEvidencePreviewError as exc:
        _raise_preview_http_error(exc)

    headers = {
        "ETag": str(resolved["etag"]),
        "Cache-Control": "private, no-cache",
    }
    record_review_document_access(
        conn,
        run_id=run_id,
        user_id=current_user.user_id,
        client_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("User-Agent"),
        source_kind=source_kind,
        source_id=source_id,
        requested_page_no=page_no,
        access_type="table_cell_preview" if source_kind == "table_cell" else "meta",
    )
    if etag_matches(if_none_match, str(resolved["etag"])):
        return Response(status_code=304, headers=headers)

    payload = {
        "source_kind": resolved["source_kind"],
        "source_id": resolved["source_id"],
        "original_name": resolved["original_name"],
        "content_type": resolved["content_type"],
        "preview_supported": resolved["preview_supported"],
        "etag": resolved["etag"],
        "content_length": resolved["content_length"],
    }
    if source_kind == "table_cell":
        payload.update(
            {
                "file_id": resolved.get("file_id"),
                "evidence_id": resolved.get("evidence_id"),
                "cell": resolved.get("cell"),
                "provenance": resolved.get("provenance"),
                "preview_window": resolved.get("preview_window"),
            }
        )
    return JSONResponse(content=ok(payload), headers=headers)


@router.get("/{run_id}/document-sources/{source_kind}/{source_id}/download")
def download_review_document_source(
    run_id: str,
    source_kind: Literal["kb", "case", "table_cell"],
    source_id: str,
    request: Request,
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
    page_no: Optional[int] = Query(default=None, ge=1),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    if source_kind == "table_cell":
        raise HTTPException(status_code=405, detail="table_cell_download_not_available")
    try:
        resolved = resolve_review_document_source(
            conn,
            run_id=run_id,
            source_kind=source_kind,
            source_id=source_id,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
        )
    except ReviewEvidencePreviewError as exc:
        _raise_preview_http_error(exc)

    headers = {
        "Cache-Control": "private, no-cache",
        "ETag": str(resolved["etag"]),
        "Content-Disposition": _build_download_disposition(str(resolved["original_name"])),
    }
    record_review_document_access(
        conn,
        run_id=run_id,
        user_id=current_user.user_id,
        client_ip=request.client.host if request.client else None,
        user_agent=request.headers.get("User-Agent"),
        source_kind=source_kind,
        source_id=source_id,
        requested_page_no=page_no,
        access_type="download",
    )
    if etag_matches(if_none_match, str(resolved["etag"])):
        return Response(status_code=304, headers=headers)

    return FileResponse(
        path=str(resolved["resolved_path"]),
        media_type=str(resolved["content_type"]),
        headers=headers,
    )


@router.get("/{run_id}/export")
def export_review(
    run_id: str,
    format: str = "markdown",
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        body, content_type = export_report(
            conn,
            run_id,
            fmt=format,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
        )
    except SkillRunRouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    content = bytes(body) if isinstance(body, bytearray) else body
    if isinstance(content, str):
        content = content.encode("utf-8")
    return Response(content=content, media_type=content_type)


@router.post("/{run_id}/approve")
def approve_review(
    run_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = approve_case_skill_run(
            conn,
            run_id,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
        )
    except SkillRunRouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return ok(result)


@router.post("/{run_id}/retry")
def retry_review_job(
    run_id: str,
    payload: RetryReviewRequest,
    request: Request,
    x_debug_override_token: Optional[str] = Header(default=None, alias="X-Debug-Override-Token"),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    del run_id, payload, request, x_debug_override_token, conn, current_user
    raise HTTPException(
        status_code=410,
        detail={
            "error": "reviews_retry_deprecated",
            "message": "请改用 /api/v1/skill-runs/{runId}/retry 重试运行。",
        },
        headers={
            "Deprecation": "true",
            "Link": '</api/v1/skill-runs>; rel="successor-version"',
        },
    )


# ── Visibility ────────────────────────────────────────────────────


class SetVisibilityRequest(BaseModel):
    visibility_scope: str  # "user" | "shared" | "system"


_VALID_VISIBILITY = {"user", "shared", "system"}


@router.patch("/{run_id}/visibility")
def set_review_visibility(
    run_id: str,
    payload: SetVisibilityRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    if payload.visibility_scope not in _VALID_VISIBILITY:
        raise HTTPException(status_code=400, detail=f"invalid visibility_scope: {payload.visibility_scope}")
    try:
        result = set_case_skill_run_visibility(
            conn,
            run_id,
            visibility_scope=payload.visibility_scope,
            user_id=current_user.user_id,
            role=current_user.role,
        )
    except SkillRunRouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return ok(result)
