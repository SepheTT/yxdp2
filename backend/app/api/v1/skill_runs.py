from __future__ import annotations

import urllib.parse
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Header, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel

from app.api.deps import get_db, require_role
from app.api.v1.general_tasks import _resolve_knowledge_source
from app.core.config import get_settings
from app.services.review_evidence_preview_service import (
    ReviewEvidencePreviewError,
    etag_matches,
    record_review_document_access,
    resolve_review_document_source,
    resolve_review_kb_evidence_chunk,
)
from app.llm.data_stream_format import data_stream_headers
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.schemas.reviews import RetryReviewRequest
from app.schemas.skill_runs import SkillRunCreateRequest, BatchCheckCreateRequest
from app.services.skill_run_router_service import (
    SkillRunRouteError,
    approve_case_skill_run,
    cancel_skill_run,
    create_skill_run,
    create_skill_run_stream,
    export_case_skill_run_report,
    get_chart_qc_0603_recognition_detail,
    get_case_skill_run_review_detail,
    get_skill_run_events,
    get_skill_run_progress,
    get_skill_run_detail,
    list_skill_runs,
    retry_case_skill_run,
    retry_case_skill_run_attempt,
    set_case_skill_run_visibility,
)
from app.services.review_access_policy import check_review_read_access
from app.skill_runtime.load_findings import load_review_findings
from app.services.case_processing_inspector_service import (
    CaseProcessingInspectorError,
    get_case_processing_document_sections,
    get_case_processing_evidence,
    get_case_processing_pages,
    get_case_processing_structured_facts,
    get_case_processing_summary,
)
from app.services.finding_evidence_anchor_service import (
    FindingEvidenceAnchorError,
    get_finding_evidence_anchor,
)

router = APIRouter(prefix="/skill-runs", tags=["skill-runs"])

SKILL_RUNS_MAINTENANCE_STATUS_PATH = "/status/skill-runs-maintenance"
SKILL_RUNS_MAINTENANCE_RETRY_AFTER_SECONDS = 1800


def _skill_runs_maintenance_payload() -> dict[str, object]:
    settings = get_settings()
    create_accept = bool(settings.skill_runs_create_accept)
    return {
        "create_accept": create_accept,
        "retry_after_seconds": SKILL_RUNS_MAINTENANCE_RETRY_AFTER_SECONDS,
        "status_page_path": SKILL_RUNS_MAINTENANCE_STATUS_PATH,
        "message": (
            "技能运行入口当前可用。"
            if create_accept
            else "技能运行入口正在维护中，请稍后重试。"
        ),
    }


class SetSkillRunVisibilityRequest(BaseModel):
    visibility_scope: str


def _raise_skill_runs_maintenance_http_error() -> None:
    raise HTTPException(
        status_code=503,
        detail={
            "error": "skill_runs_create_disabled",
            "message": "技能运行入口正在维护中，请稍后重试。",
        },
        headers={
            "Retry-After": str(SKILL_RUNS_MAINTENANCE_RETRY_AFTER_SECONDS),
            "Link": SKILL_RUNS_MAINTENANCE_STATUS_PATH,
        },
    )


def _require_general_engine() -> None:
    if not get_settings().feature_general_engine:
        raise HTTPException(status_code=404, detail="general engine feature is disabled")


def _raise_preview_http_error(exc: ReviewEvidencePreviewError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


def _raise_case_processing_http_error(exc: CaseProcessingInspectorError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


def _raise_finding_anchor_http_error(exc: FindingEvidenceAnchorError) -> None:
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


@router.post("")
async def create_skill_run_endpoint(
    payload: SkillRunCreateRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    if not get_settings().skill_runs_create_accept:
        _raise_skill_runs_maintenance_http_error()
    try:
        if payload.runtime_options.stream:
            run_id, stream = await create_skill_run_stream(
                conn,
                payload,
                user_id=current_user.user_id,
                is_admin=current_user.role == "admin",
                role=current_user.role,
            )
            headers = data_stream_headers()
            headers["X-Run-Id"] = run_id
            return StreamingResponse(stream, headers=headers)

        result = await create_skill_run(
            conn,
            payload,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
            role=current_user.role,
        )
    except SkillRunRouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return ok(result)


@router.get("/batch-check/readiness")
def batch_check_readiness(skill_id: str, skill_version_id: str, trial: bool = False, conn=Depends(get_db),
                          current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.batch_check_service import available_wrapper
    try:
        wrapper = available_wrapper(conn, skill_id=skill_id, version_id=skill_version_id, user_id=current_user.user_id, trial=trial)
        result = {'ready': True, 'wrapper_version_id': wrapper['skill_version_id']}
    except (HTTPException, ValueError):
        result = {'ready': False, 'reason': '需已发布的检查能力及匹配的已发布批量流程；发布前须由管理员人工事实验收。'}
    return JSONResponse(ok(result), headers={'Cache-Control': 'private, no-store'})


@router.post("/batch-check")
def create_batch_check(payload: BatchCheckCreateRequest, conn=Depends(get_db),
                       current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.batch_check_service import create_batch
    return ok(create_batch(conn, payload, user_id=current_user.user_id))


@router.get("/{run_id}/batch-check")
def read_batch_check(run_id: str, conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('viewer'))):
    from app.services.batch_check_service import summary
    return JSONResponse(ok(summary(conn, run_id, user_id=current_user.user_id)), headers={'Cache-Control': 'private, no-store'})


@router.get("/{run_id}/batch-check/export")
def export_batch_check(run_id: str, conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('viewer'))):
    from app.services.batch_check_export_service import export_batch
    from app.services.batch_export_presentation import register_export
    path = register_export(conn, run_id, export_batch(conn, run_id, user_id=current_user.user_id),
                           user_id=current_user.user_id, role=current_user.role)
    return FileResponse(path,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Cache-Control': 'private, no-store',
                 'Content-Disposition': _build_download_disposition('batch-check.xlsx')})


@router.get("/maintenance-status")
def get_skill_runs_maintenance_status_endpoint(
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    del current_user
    return ok(_skill_runs_maintenance_payload())


@router.get("")
def list_skill_runs_endpoint(
    status: Optional[str] = Query(default=None),
    review_type: Optional[str] = Query(default=None),
    date_from: Optional[str] = Query(default=None),
    date_to: Optional[str] = Query(default=None),
    keyword: Optional[str] = Query(default=None),
    skill_id: Optional[str] = Query(default=None),
    skill_version_id: Optional[str] = Query(default=None),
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
            skill_id=skill_id,
            skill_version_id=skill_version_id,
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
def get_skill_run_endpoint(
    run_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        result = get_skill_run_detail(
            conn,
            run_id,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
        )
    except SkillRunRouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return JSONResponse(ok(result), headers={'Cache-Control': 'private, no-store'})


@router.get("/{run_id}/events")
def get_skill_run_events_endpoint(
    run_id: str,
    after_seq: int = Query(default=0, ge=0),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        result = get_skill_run_events(
            conn,
            run_id,
            after_seq=after_seq,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
        )
    except SkillRunRouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return ok(result)


@router.get("/{run_id}/progress")
def get_skill_run_progress_endpoint(
    run_id: str,
    after_seq: int = Query(default=0, ge=0),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        result = get_skill_run_progress(
            conn,
            run_id,
            after_seq=after_seq,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
        )
    except SkillRunRouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return ok(result)


@router.get("/{run_id}/chart-qc-0603/recognition")
def get_chart_qc_0603_recognition_endpoint(
    run_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        result = get_chart_qc_0603_recognition_detail(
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


@router.get("/{run_id}/controls")
def get_skill_run_controls_endpoint(run_id: str, conn=Depends(get_db),
        current_user: CurrentUser = Depends(require_role("viewer"))):
    from app.services.skill_run_control_service import controls
    try:
        result = controls(conn, run_id, user_id=current_user.user_id, role=current_user.role,
                          department=current_user.department, is_department_head=current_user.is_department_head)
    except SkillRunRouteError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    return JSONResponse(ok(result), headers={"Cache-Control": "private, no-store"})


@router.post("/{run_id}/rerun")
async def rerun_skill_run_endpoint(run_id: str, conn=Depends(get_db),
        current_user: CurrentUser = Depends(require_role("member"))):
    from app.services.skill_run_control_service import rerun
    if not get_settings().skill_runs_create_accept:
        _raise_skill_runs_maintenance_http_error()
    try:
        result = await rerun(conn, run_id, user_id=current_user.user_id, role=current_user.role,
                             department=current_user.department, is_department_head=current_user.is_department_head)
    except SkillRunRouteError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    return ok(result)


@router.post("/{run_id}/cancel")
async def cancel_skill_run_endpoint(
    run_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    try:
        result = await cancel_skill_run(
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


@router.post("/{run_id}/continue")
def continue_batch_check_endpoint(
    run_id: str, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    from app.services.per_check_packet_service import is_parent as packet_parent, continue_parent as continue_packets
    if packet_parent(conn,run_id):
        return ok(continue_packets(conn,run_id,user_id=current_user.user_id))
    from app.services.record_per_object_fanout import is_parent, continue_parent
    if is_parent(conn, run_id):
        return ok(continue_parent(conn, run_id, user_id=current_user.user_id))
    from app.services.batch_check_service import continue_batch
    from app.services.document_section_organize import read_access, continue_sections
    document,error=read_access(conn,run_id,current_user.user_id)
    if document: return ok(continue_sections(conn,run_id,user_id=current_user.user_id))
    from app.services.table_review_service import marker_for, continue_table
    if marker_for(conn, run_id)[1]:
        return ok(continue_table(conn, run_id, user_id=current_user.user_id))
    return ok(continue_batch(conn, run_id, user_id=current_user.user_id))


@router.get("/{run_id}/case-processing/summary")
def get_case_processing_summary_endpoint(
    run_id: str,
    request: Request,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        result = get_case_processing_summary(
            conn,
            run_id,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
            client_ip=request.client.host if request.client else None,
            user_agent=request.headers.get("User-Agent"),
        )
    except CaseProcessingInspectorError as exc:
        _raise_case_processing_http_error(exc)
    return ok(result)


@router.get("/{run_id}/case-processing/pages")
def get_case_processing_pages_endpoint(
    run_id: str,
    request: Request,
    file_id: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    q: Optional[str] = Query(default=None),
    compare_raw_ocr: bool = Query(default=False),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        result = get_case_processing_pages(
            conn,
            run_id,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
            file_id=file_id,
            page=page,
            page_size=page_size,
            q=q,
            compare_raw_ocr=compare_raw_ocr,
            client_ip=request.client.host if request.client else None,
            user_agent=request.headers.get("User-Agent"),
        )
    except CaseProcessingInspectorError as exc:
        _raise_case_processing_http_error(exc)
    return ok(result)


@router.get("/{run_id}/case-processing/document-sections")
def get_case_processing_document_sections_endpoint(
    run_id: str,
    request: Request,
    section_type: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    q: Optional[str] = Query(default=None),
    include_text: bool = Query(default=False),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        result = get_case_processing_document_sections(
            conn,
            run_id,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
            section_type=section_type,
            page=page,
            page_size=page_size,
            q=q,
            include_text=include_text,
            client_ip=request.client.host if request.client else None,
            user_agent=request.headers.get("User-Agent"),
        )
    except CaseProcessingInspectorError as exc:
        _raise_case_processing_http_error(exc)
    return ok(result)


@router.get("/{run_id}/case-processing/structured-facts")
def get_case_processing_structured_facts_endpoint(
    run_id: str,
    request: Request,
    mode: Literal["summary", "full"] = Query(default="summary"),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        result = get_case_processing_structured_facts(
            conn,
            run_id,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
            mode=mode,
            client_ip=request.client.host if request.client else None,
            user_agent=request.headers.get("User-Agent"),
        )
    except CaseProcessingInspectorError as exc:
        _raise_case_processing_http_error(exc)
    return ok(result)


@router.get("/{run_id}/case-processing/evidence")
def get_case_processing_evidence_endpoint(
    run_id: str,
    finding_id: Optional[str] = Query(default=None),
    source_scope: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=50),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        result = get_case_processing_evidence(
            conn,
            run_id,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
            finding_id=finding_id,
            source_scope=source_scope,
            page=page,
            page_size=page_size,
        )
    except CaseProcessingInspectorError as exc:
        _raise_case_processing_http_error(exc)
    return ok(result)


@router.get("/{run_id}/findings/{finding_id}/evidence-anchor")
def get_finding_evidence_anchor_endpoint(
    run_id: str,
    finding_id: str,
    request: Request,
    evidence_id: Optional[str] = Query(default=None),
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    access_error = check_review_read_access(
        conn,
        run_id=run_id,
        user_id=current_user.user_id,
        role=current_user.role,
        department=current_user.department,
        is_department_head=current_user.is_department_head,
        im_subject=current_user.im_subject,
    )
    if access_error:
        raise HTTPException(status_code=404 if access_error == "run_not_found" else 403, detail={"error": access_error})
    try:
        result = get_finding_evidence_anchor(
            conn,
            run_id=run_id,
            finding_id=finding_id,
            evidence_id=evidence_id,
            user_id=current_user.user_id,
            client_ip=request.client.host if request.client else None,
            user_agent=request.headers.get("User-Agent"),
        )
    except FindingEvidenceAnchorError as exc:
        _raise_finding_anchor_http_error(exc)
    return ok(result)


@router.get("/{run_id}/case-detail")
def get_case_skill_run_detail_endpoint(
    run_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        result = get_case_skill_run_review_detail(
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


@router.get("/{run_id}/case-skill-runs")
def get_case_skill_runs_endpoint(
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
def get_case_skill_run_kb_evidence_chunk_preview_endpoint(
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
def get_case_skill_run_document_source_meta_endpoint(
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
def download_case_skill_run_document_source_endpoint(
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


# ─── General-run knowledge source preview (unified surface) ───────────
#
# The successor of GET /general-tasks/{run_id}/knowledge-sources/... Both routes
# call the one resolver through the one error mapping in `general_tasks`, so the
# unified surface cannot authorize anything the deprecated route would refuse.
#
# These serve `general_runs` only. A case run id is simply absent from that
# table, so the resolver's own run ACL closes it as 404 — the review document
# resolver is never reached and no review preview can be obtained through here.


@router.get(
    "/{run_id}/knowledge-sources/{source_ref}/meta",
    dependencies=[Depends(_require_general_engine)],
)
def get_general_skill_run_knowledge_source_meta_endpoint(
    run_id: str,
    source_ref: str,
    response: Response,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    resolved = _resolve_knowledge_source(
        conn, run_id=run_id, source_ref=source_ref, current_user=current_user
    )
    response.headers["ETag"] = resolved.etag
    response.headers["Cache-Control"] = "private, no-cache"
    return ok(resolved.to_meta())


@router.get(
    "/{run_id}/knowledge-sources/{source_ref}/download",
    dependencies=[Depends(_require_general_engine)],
)
def download_general_skill_run_knowledge_source_endpoint(
    run_id: str,
    source_ref: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    resolved = _resolve_knowledge_source(
        conn, run_id=run_id, source_ref=source_ref, current_user=current_user
    )
    return FileResponse(
        path=str(resolved.file_path),
        media_type=resolved.content_type,
        headers={
            "Cache-Control": "private, no-cache",
            "ETag": resolved.etag,
            "Content-Disposition": _build_download_disposition(resolved.original_name),
        },
    )


@router.get("/{run_id}/export")
def export_case_skill_run_endpoint(
    run_id: str,
    format: str = "markdown",
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer")),
):
    try:
        body, content_type = export_case_skill_run_report(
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
def approve_case_skill_run_endpoint(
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
async def retry_case_skill_run_endpoint(
    run_id: str,
    payload: RetryReviewRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    if not get_settings().skill_runs_create_accept:
        _raise_skill_runs_maintenance_http_error()
    try:
        result = await retry_case_skill_run(
            conn,
            run_id,
            reason=payload.reason,
            user_id=current_user.user_id,
            role=current_user.role,
        )
    except SkillRunRouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return ok(result)


@router.post("/{run_id}/case-skill-runs/{case_skill_run_id}/retry")
async def retry_case_skill_run_attempt_endpoint(
    run_id: str,
    case_skill_run_id: str,
    payload: RetryReviewRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    if not get_settings().skill_runs_create_accept:
        _raise_skill_runs_maintenance_http_error()
    try:
        result = await retry_case_skill_run_attempt(
            conn,
            run_id,
            case_skill_run_id,
            reason=payload.reason,
            user_id=current_user.user_id,
            role=current_user.role,
            department=current_user.department,
            is_department_head=current_user.is_department_head,
        )
    except SkillRunRouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return ok(result)


@router.patch("/{run_id}/visibility")
def set_case_skill_run_visibility_endpoint(
    run_id: str,
    payload: SetSkillRunVisibilityRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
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


@router.get("/{run_id}/supplement-sources/{source_ref}")
def get_supplement_source(run_id: str, source_ref: str, conn=Depends(get_db),
                          current_user: CurrentUser = Depends(require_role("viewer"))):
    from app.services.material_blocks.supplements import source_for_viewer
    try:
        source, _ = source_for_viewer(conn,run_id,source_ref,current_user.user_id)
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc
    return ok(source)


@router.get("/{run_id}/supplement-sources/{source_ref}/download")
def download_supplement_source(run_id: str, source_ref: str, conn=Depends(get_db),
                               current_user: CurrentUser = Depends(require_role("viewer"))):
    from fastapi.responses import FileResponse
    from app.services.material_blocks.supplements import source_for_viewer
    try:
        source, path = source_for_viewer(conn,run_id,source_ref,current_user.user_id)
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc
    return FileResponse(path,filename=source['document_name'],headers={"Cache-Control":"private, no-store"})


@router.get("/{run_id}/table-review/summary")
def get_table_review_summary_endpoint(run_id: str, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer"))):
    from app.services.table_review_service import summary
    return ok(summary(conn, run_id, user_id=current_user.user_id))


class TableReviewInspectRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    skill_id: str
    skill_version_id: str
    file_id: str
    sheet: str | None = None


class TableReviewPreviewRequest(TableReviewInspectRequest):
    mapping: dict


class TableReviewStartRequest(TableReviewPreviewRequest):
    material_hash: str


@router.post("/table-review/inspect")
def inspect_table_review_endpoint(payload: TableReviewInspectRequest, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.table_review_entry_service import require_workflow, file_path_and_name, inspect_table
    target=require_workflow(conn, payload.skill_id, payload.skill_version_id, current_user.user_id, current_user.role == 'admin',allow_draft=True)
    from app.services.user_table_review import qualified_definition
    from app.core.database import loads_json
    definition=loads_json(target['version'].get('compiled_dsl_json'),{})
    generic=qualified_definition(definition)
    try:
        path, file_name=file_path_and_name(conn, payload.file_id, current_user.user_id, current_user.role == 'admin')
        result=inspect_table(path, payload.sheet,generic=generic)
        result['file_name']=file_name
        if generic:
            from app.services.table_review_tool_inputs import inspect_tool_inputs
            result.update(inspect_tool_inputs(conn, definition, result))
        return ok(result)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/table-review/preview")
def preview_table_review_endpoint(payload: TableReviewPreviewRequest, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.table_review_entry_service import require_workflow, preview
    target=require_workflow(conn, payload.skill_id, payload.skill_version_id, current_user.user_id, current_user.role == 'admin',allow_draft=True)
    from app.services.user_table_review import qualified_definition
    from app.core.database import loads_json
    definition=loads_json(target['version'].get('compiled_dsl_json'),{})
    generic=qualified_definition(definition)
    from app.services.table_review_tool_inputs import pinned_tool_definitions
    try:
        return ok(preview(conn, file_id=payload.file_id, mapping=payload.mapping, user_id=current_user.user_id,generic=generic,
                          tool_definitions=pinned_tool_definitions(conn, definition) if generic else None))
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(422, 'TABLE_MAPPING_INVALID') from exc


@router.post("/table-review/start")
async def start_table_review_endpoint(payload: TableReviewStartRequest, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role('member'))):
    import json
    from app.services.table_review_entry_service import require_workflow, preview
    target=require_workflow(conn, payload.skill_id, payload.skill_version_id, current_user.user_id, current_user.role == 'admin')
    from app.services.user_table_review import qualified_definition
    from app.core.database import loads_json
    definition=loads_json(target['version'].get('compiled_dsl_json'),{})
    generic=qualified_definition(definition)
    from app.services.table_review_tool_inputs import pinned_tool_definitions
    try:
        prepared = preview(conn, file_id=payload.file_id, mapping=payload.mapping, user_id=current_user.user_id,generic=generic,
                           tool_definitions=pinned_tool_definitions(conn, definition) if generic else None)
    except (ValueError, TypeError, KeyError) as exc:
        raise HTTPException(422, 'TABLE_MAPPING_INVALID') from exc
    if not prepared['ready'] or prepared['material_hash'] != payload.material_hash:
        raise HTTPException(409, 'TABLE_PREVIEW_RECONFIRM_REQUIRED')
    request = SkillRunCreateRequest(skill_id=payload.skill_id, skill_version_id=payload.skill_version_id,
        general_input={'file': payload.file_id, 'mapping': json.dumps(payload.mapping, ensure_ascii=False)},
        input_files=[payload.file_id], runtime_options={'options': {'table_material_hash': payload.material_hash}})
    try:
        return ok(await create_skill_run(conn, request, user_id=current_user.user_id,
            is_admin=current_user.role == 'admin', role=current_user.role))
    except SkillRunRouteError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@router.get("/{run_id}/table-review/mapping")
def reuse_table_review_mapping_endpoint(run_id: str, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.table_review_entry_service import reuse_mapping
    return ok(reuse_mapping(conn, run_id, current_user.user_id))


@router.get("/{run_id}/table-review/export")
def export_table_review_endpoint(run_id: str, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role('viewer'))):
    from app.services.table_review_export_service import workbook_bytes
    from app.services.table_review_service import summary
    from app.services.batch_export_presentation import register_export
    projection = summary(conn, run_id, user_id=current_user.user_id)
    path = register_export(conn, run_id, workbook_bytes(projection),
                            user_id=current_user.user_id, role=current_user.role)
    filename = 'ppi-review.xlsx'
    if projection.get('kind') == 'user_table_review/v1':
        from datetime import datetime
        filename = f"表格审核结果-{datetime.now():%Y%m%d-%H%M}.xlsx"
    return FileResponse(path,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Cache-Control': 'private, no-store', 'Content-Disposition': _build_download_disposition(filename),
                 'Access-Control-Expose-Headers': 'Content-Disposition'})
