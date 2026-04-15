from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Literal, Optional
import urllib.parse

from fastapi import APIRouter, Depends, HTTPException, Query, Header, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

from pydantic import BaseModel

from app.api.deps import get_db, get_current_user, require_role
from app.schemas.auth import CurrentUser
from app.core.config import get_settings
from app.core.database import execute, fetch_one, loads_json, utc_now_iso
from app.graph.progress import PHASE_GROUPS, subscribe
from app.schemas.batch import BatchReviewRequest
from app.schemas.common import ok
from app.schemas.reviews import CreateReviewRequest, RetryReviewRequest
from app.services.report_service import export_report
from app.services.review_service import (
    create_batch_reviews,
    create_review_with_progress,
    get_review_detail,
    list_reviews,
    retry_review,
)
from app.services.review_evidence_preview_service import (
    ReviewEvidencePreviewError,
    etag_matches,
    record_review_document_access,
    resolve_review_document_source,
    resolve_review_kb_evidence_chunk,
)

router = APIRouter(prefix="/reviews", tags=["reviews"])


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
    payload: CreateReviewRequest,
    request: Request,
    x_debug_override_token: Optional[str] = Header(default=None, alias="X-Debug-Override-Token"),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    user_id = current_user.user_id
    _authorize_debug_override(payload.runtime_options, request, x_debug_override_token, authenticated_user_id=user_id)
    try:
        run_id, status = create_review_with_progress(conn, payload, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return ok({"run_id": run_id, "status": status})


@router.get("/phases")
def get_phase_groups():
    """Return the phase group definitions for frontend display."""
    return ok(PHASE_GROUPS)


@router.get("/{run_id}/progress")
async def stream_progress(run_id: str):
    """SSE endpoint that streams workflow progress events for a given run."""

    async def event_generator():
        # Always subscribe — even if no progress data exists yet (thread may not
        # have pushed its first event). subscribe() will replay existing events
        # and then wait for new ones. We rely on the initial "queued" event
        # pushed in create_review_with_progress before thread start.
        async for event in subscribe(run_id):
            if event.get("type") == "keepalive":
                yield ": keepalive\n\n"
                continue
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            if event.get("type") in ("complete", "error"):
                return

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/batch")
def create_batch_review(
    payload: BatchReviewRequest,
    request: Request,
    x_debug_override_token: Optional[str] = Header(default=None, alias="X-Debug-Override-Token"),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    user_id = current_user.user_id
    if len(payload.file_ids) > 20:
        raise HTTPException(status_code=400, detail="单批最多 20 个文件")
    if not payload.file_ids:
        raise HTTPException(status_code=400, detail="file_ids is required")

    _authorize_debug_override(payload.runtime_options, request, x_debug_override_token, authenticated_user_id=user_id)
    result = create_batch_reviews(conn, payload, user_id=user_id)
    return ok(result)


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
    result = list_reviews(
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
    return ok(result)


@router.get("/{run_id}")
def get_review_job_detail(
    run_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    detail = get_review_detail(
        conn, run_id,
        current_user_id=current_user.user_id,
        current_user_role=current_user.role,
        current_user_department=current_user.department,
        current_user_is_department_head=current_user.is_department_head,
    )
    if not detail:
        raise HTTPException(status_code=404, detail="run not found")
    return ok(detail)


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
    source_kind: Literal["kb", "case"],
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
        access_type="meta",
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
    return JSONResponse(content=ok(payload), headers=headers)


@router.get("/{run_id}/document-sources/{source_kind}/{source_id}/download")
def download_review_document_source(
    run_id: str,
    source_kind: Literal["kb", "case"],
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
    # ── Complete report release gate ──
    from app.services.review_access_policy import check_review_read_access
    acl_error = check_review_read_access(
        conn,
        run_id=run_id,
        user_id=current_user.user_id,
        role=current_user.role,
        department=current_user.department,
        is_department_head=current_user.is_department_head,
    )
    if acl_error == "run_not_found":
        raise HTTPException(status_code=404, detail="run_not_found")
    if acl_error:
        raise HTTPException(status_code=403, detail="access_denied")

    # Check approval status + run status for export eligibility
    run = fetch_one(conn, "SELECT status, approval_status FROM review_runs WHERE run_id = %s", (run_id,))
    if not run or run.get("status") != "success":
        raise HTTPException(status_code=409, detail="run_not_exportable")
    if run.get("approval_status") == "pending":
        raise HTTPException(status_code=409, detail="pending_approval")

    try:
        text, content_type = export_report(
            conn, run_id, format,
            current_user_id=current_user.user_id,
            current_user_role=current_user.role,
        )
    except ValueError as exc:
        status = 501 if "not yet implemented" in str(exc) else 404
        raise HTTPException(status_code=status, detail=str(exc)) from exc

    return Response(content=text.encode("utf-8"), media_type=content_type)


@router.post("/{run_id}/approve")
def approve_review(
    run_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """POST /reviews/{run_id}/approve — department head approves a pending review."""
    from app.services.review_access_policy import check_review_read_access

    # Read access check
    acl_error = check_review_read_access(
        conn,
        run_id=run_id,
        user_id=current_user.user_id,
        role=current_user.role,
        department=current_user.department,
        is_department_head=current_user.is_department_head,
    )
    if acl_error == "run_not_found":
        raise HTTPException(status_code=404, detail="run_not_found")
    if acl_error:
        raise HTTPException(status_code=403, detail="access_denied")

    run = fetch_one(
        conn,
        "SELECT run_id, owner_user_id, department_id, status, approval_status "
        "FROM review_runs WHERE run_id = %s",
        (run_id,),
    )
    if not run:
        raise HTTPException(status_code=404, detail="run_not_found")

    # Approval-specific checks
    if not current_user.is_department_head:
        raise HTTPException(status_code=403, detail="not_department_head")
    if run.get("owner_user_id") == current_user.user_id:
        raise HTTPException(status_code=403, detail="cannot_approve_own_run")
    if not current_user.department or current_user.department != run.get("department_id"):
        raise HTTPException(status_code=403, detail="access_denied")
    if run.get("status") != "success":
        raise HTTPException(status_code=409, detail="run_not_success")
    if run.get("approval_status") != "pending":
        raise HTTPException(status_code=409, detail="not_pending_approval")

    execute(
        conn,
        "UPDATE review_runs SET approval_status = 'approved', approved_by = %s, approved_at = %s WHERE run_id = %s",
        (current_user.user_id, utc_now_iso(), run_id),
    )
    return ok({"run_id": run_id, "approval_status": "approved"})


@router.post("/{run_id}/retry")
def retry_review_job(
    run_id: str,
    payload: RetryReviewRequest,
    request: Request,
    x_debug_override_token: Optional[str] = Header(default=None, alias="X-Debug-Override-Token"),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    user_id = current_user.user_id
    # Retry requires ownership — shared read access is not enough
    run_row = fetch_one(conn, "SELECT owner_user_id FROM review_runs WHERE run_id = %s", (run_id,))
    if not run_row:
        raise HTTPException(404, "run not found")
    if current_user.role != "admin" and run_row.get("owner_user_id") != current_user.user_id:
        raise HTTPException(403, "can only retry your own analysis runs")
    base = fetch_one(conn, "SELECT runtime_options_json FROM review_runs WHERE run_id = %s", (run_id,))
    runtime_options_patch = None
    if base:
        runtime_opts = loads_json(base.get("runtime_options_json"), {})
        _authorize_debug_override(runtime_opts, request, x_debug_override_token, authenticated_user_id=user_id)
        runtime_options_patch = {
            "debug_override_reason": runtime_opts.get("debug_override_reason"),
            "debug_override_authorized": bool(runtime_opts.get("debug_override_authorized")),
            "debug_override_actor": runtime_opts.get("debug_override_actor"),
            "debug_override_source": runtime_opts.get("debug_override_source"),
            "debug_override_requested_at": runtime_opts.get("debug_override_requested_at"),
        }
    try:
        new_run_id, status = retry_review(
            conn,
            run_id,
            reason=payload.reason,
            runtime_options_patch=runtime_options_patch,
            user_id=user_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ok({"run_id": new_run_id, "status": status})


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
    """PATCH /reviews/{run_id}/visibility -- share/unshare a review."""
    if payload.visibility_scope not in _VALID_VISIBILITY:
        raise HTTPException(status_code=400, detail=f"invalid visibility_scope: {payload.visibility_scope}")

    row = fetch_one(
        conn,
        "SELECT run_id, owner_user_id FROM review_runs WHERE run_id = %s",
        (run_id,),
    )
    if not row:
        raise HTTPException(status_code=404, detail="run not found")

    # Only owner or admin can change visibility
    if row.get("owner_user_id") != current_user.user_id and current_user.role != "admin":
        raise HTTPException(status_code=403, detail="not owner of this review")

    execute(
        conn,
        "UPDATE review_runs SET visibility_scope = %s WHERE run_id = %s",
        (payload.visibility_scope, run_id),
    )
    return ok({"run_id": run_id, "visibility_scope": payload.visibility_scope})
