from __future__ import annotations

import urllib.parse
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Header, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from app.api.deps import get_current_user_short, get_db, require_role
from app.api.v1.general_tasks import _resolve_knowledge_source
from app.services.skill_run_service import resolve_run_version
from app.core.config import get_settings
from app.llm.data_stream_format import data_stream_headers
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.schemas.skill_runs import SkillRunCreateRequest, BatchCheckCreateRequest, ChatRunOrigin
from app.services.run_result_status_projection import RunResultStatusFilter, run_status_labels
from app.services.skill_run_router_service import (
    SkillRunRouteError,
    cancel_skill_run,
    create_skill_run,
    create_skill_run_stream,
    get_skill_run_events,
    get_skill_run_progress,
    get_skill_run_detail,
    list_skill_runs,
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
    # Chat launch validates its own explicit-version token. Keep an absent
    # version absent so validation can reject it with the chat-specific code.
    if payload.chat_origin is None or (payload.skill_version_id or "").strip():
        selection = resolve_run_version(
            conn, payload.skill_id, user_id=current_user.user_id, is_admin=current_user.role == "admin",
            version_id=payload.skill_version_id,
            head_department=current_user.department if current_user.is_department_head else None,
        )
        if selection is None:
            raise HTTPException(404, "skill version not found")
        if selection.get("reason") == "install_required":
            raise HTTPException(403, "请先安装该技能后再运行")
        run_version = selection["launch_version_id"]
        if run_version != payload.skill_version_id:
            payload = payload.model_copy(update={"skill_version_id": run_version})
    try:
        if payload.chat_origin and payload.runtime_options.stream:
            raise HTTPException(422, "chat_skill_run_general_nonstream_required")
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
        from app.core.database import loads_json
        definition = loads_json(wrapper.get('compiled_dsl_json'), {})
        for node in definition.get('nodes', []):
            if node.get('id') == 'check_records':
                mapping = node['config']['body']['nodes'][0]['config']['input_mapping']
                key = next((key for key, ref in mapping.items()
                            if ref.get('node_id') == 'start' and ref.get('output_key') == 'focus'), None)
                if key:
                    result['focus_field_key'] = key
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
    from app.services.skill_result_view_service import result_reader_view
    value = summary(conn, run_id, user_id=current_user.user_id)
    return JSONResponse(ok(result_reader_view(value, role=current_user.role)), headers={'Cache-Control': 'private, no-store'})


def _check_blueprint_export_access(conn, run_id, user, *, redact_unreadable_records=False):
    from app.services.batch_report_service import require_blueprint_export_access
    from app.services.skill_result_view_service import ResultViewError

    try:
        require_blueprint_export_access(conn, run_id, user_id=user.user_id, role=user.role,
                                        redact_unreadable_records=redact_unreadable_records)
    except ResultViewError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc


@router.get("/{run_id}/batch-check/export")
def export_batch_check(run_id: str, conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('viewer'))):
    from app.services.batch_check_export_service import export_batch
    from app.services.batch_export_presentation import register_export
    _check_blueprint_export_access(conn, run_id, current_user)
    data = export_batch(conn, run_id, user_id=current_user.user_id, role=current_user.role)
    path = register_export(conn, run_id, data,
                           user_id=current_user.user_id, role=current_user.role, technical=current_user.role == 'admin')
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
    result_status: RunResultStatusFilter | None = Query(default=None),
    conclusion: Optional[str] = Query(default=None),
    edited: bool = Query(default=False),
    completion: Optional[str] = Query(default=None),
    limit_code: Optional[str] = Query(default=None),
    archived: bool = Query(default=False),
    only_mine: bool = False,
    include_legacy_outcome: bool = True,
    include_filter_choices: bool = True,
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
            result_status=result_status,
            conclusion=conclusion,
            edited=edited,
            completion=completion,
            limit_code=limit_code,
            archived=archived,
            only_mine=only_mine,
            include_legacy_outcome=include_legacy_outcome,
            include_filter_choices=include_filter_choices,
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
    return ok({**result, 'result_status_labels': run_status_labels()})


@router.get("/export")
def export_skill_runs_endpoint(skill_id: str, date_from: Optional[str] = None, date_to: Optional[str] = None,
    conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("viewer"))):
    """One skill's author-shaped results in a period, a sheet per version, edited values."""
    from app.services.skill_run_router_service import export_skill_runs
    try:
        data = export_skill_runs(conn, skill_id=skill_id, date_from=date_from, date_to=date_to,
                                 user_id=current_user.user_id, role=current_user.role, department=current_user.department)
    except SkillRunRouteError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return Response(data, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Cache-Control': 'private, no-store', 'Content-Disposition': _build_download_disposition('运行记录结果.xlsx')})


class RunArchiveRequest(BaseModel):
    archived: bool


@router.patch('/{run_id}/archive')
def set_run_archive_endpoint(run_id: str, body: RunArchiveRequest, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role('admin'))):
    from app.services.skill_run_router_service import set_run_archived
    try:
        return ok(set_run_archived(conn, run_id, archived=body.archived, user_id=current_user.user_id,
                                   role=current_user.role))
    except SkillRunRouteError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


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


def report_word_response(content):
    from fastapi.responses import Response
    from app.services.report_blueprint_word import WORD_MEDIA_TYPE

    return Response(content, media_type=WORD_MEDIA_TYPE, headers={
        'Cache-Control': 'private, no-store', 'Content-Disposition': _build_download_disposition('单份报告.docx')})


@router.get('/{run_id}/report-word')
def download_report_word(run_id: str, conn=Depends(get_db),
                         current_user: CurrentUser = Depends(require_role('viewer'))):
    from app.services.run_artifact_service import render_run_report_word
    try:
        content = render_run_report_word(conn, run_id=run_id, actor=current_user)
    except SkillRunRouteError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    return report_word_response(content)


class ResultEditRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    path: str
    value: str | list[str]
    reason: Optional[str] = None
    expected_revision: int
    request_id: str


@router.get("/{run_id}/result-view")
def get_result_view_endpoint(run_id: str, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer"))):
    from app.services.skill_result_view_service import ResultViewError, run_view
    try:
        view = run_view(conn, run_id, user_id=current_user.user_id, role=current_user.role)
    except ResultViewError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    return JSONResponse(ok(view), headers={'Cache-Control': 'private, no-store'})


@router.get("/{run_id}/result-view/items")
def get_result_view_items_endpoint(run_id: str, offset: int = 0, limit: int = 50, display: Optional[str] = None, problem: Optional[str] = None, only_pending: bool = False,
    display_bucket: Optional[str] = None,
    conn=Depends(get_db), current_user: CurrentUser = Depends(require_role("viewer"))):
    from app.services.skill_result_view_service import ResultViewError, batch_view
    try:
        view = batch_view(conn, run_id, user_id=current_user.user_id, role=current_user.role,
                          offset=offset, limit=limit, display=display, problem=problem, only_pending=only_pending,
                          display_bucket=display_bucket)
    except ResultViewError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    return JSONResponse(ok(view), headers={'Cache-Control': 'private, no-store'})


@router.get("/{run_id}/result-view/export")
def export_result_view_endpoint(run_id: str, display: Optional[str] = None, problem: Optional[str] = None, only_pending: bool = False,
    display_bucket: Optional[str] = None, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer"))):
    """One row per object; rule results and author-shaped results retain their own columns."""
    from app.services.batch_export_presentation import register_export
    from app.services.skill_result_view_service import ResultViewError, author_rows_xlsx, batch_rows, filter_batch_rows, run_view
    from app.core.database import fetch_one, loads_json
    # This workbook is rebuilt from batch_rows, which redacts records the reader cannot open.
    _check_blueprint_export_access(conn, run_id, current_user, redact_unreadable_records=True)
    saved = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,))
    inputs = loads_json((saved or {}).get('inputs_json'), {}) or {}
    if inputs.get('_document_sections'):
        return _export_document_sections(conn, run_id, current_user)
    is_batch = '_batch_check' in inputs or '_table_review' in inputs
    if (inputs.get('_table_review') or {}).get('batch_execution_settings'):
        if not (display or problem or only_pending or display_bucket):
            return _export_table_ledger(conn, run_id, current_user)
        try:
            rows, _ = batch_rows(conn, run_id, user_id=current_user.user_id, role=current_user.role)
            selected = filter_batch_rows(rows, display=display, problem=problem, only_pending=only_pending,
                                         display_bucket=display_bucket)
        except ResultViewError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.code) from exc
        return _export_table_ledger(conn, run_id, current_user, item_indices={row['item_index'] for row in selected})
    if inputs.get('_batch_check'):
        from app.services.batch_check_service import authorized_parent, require_preparation_ready
        _, marker = authorized_parent(conn, run_id, current_user.user_id, lock=False)
        require_preparation_ready(marker)
    try:
        rows, shape = batch_rows(conn, run_id, user_id=current_user.user_id, role=current_user.role)
        if not rows:
            view = run_view(conn, run_id, user_id=current_user.user_id, role=current_user.role)
            if view['source'] == 'author':
                shape = (loads_json(fetch_one(conn, 'SELECT author_result_json FROM general_runs WHERE run_id=%s',
                                              (run_id,))['author_result_json'], {}) or {}).get('shape')
                if shape is None:
                    # A workspace-bound run that stopped early has no saved arrangement;
                    # its current readback already carries the author shape.
                    from app.services.workspace_material_binding import result_readback, saved_row
                    readback = result_readback(conn, saved_row(conn, run_id), user_id=current_user.user_id)
                    shape = ((readback or (None, None))[1] or {}).get('shape')
                if shape is None:
                    raise ResultViewError('result_not_found', 404)
                rows = [dict(label=run_id[:8], display=(view['conclusion'] or {}).get('display') or view['state_label'] or '完成',
                             state=view['state'], view=view, decision=view.get('decision'))]
            elif view.get('decision'):
                d = view['decision']
                rows = [dict(label=run_id[:8], display=d['conclusion']['label'], decision=d,
                    effective_conclusion=d['conclusion'], reasons=d['conclusion'].get('reasons') or [], view=None)]
        decision_export = any(r.get('decision') or r.get('decision_batch') for r in rows)
        from app.services.decision_result_presentation import effective_conclusion
        for row in rows:
            if row.get('decision') and row.get('view'):
                row['effective_conclusion'] = effective_conclusion(row['decision'], row['view'])
        from app.services.decision_result_presentation import batch_rules
        export_rules = (next((r['decision']['rules'] for r in rows if r.get('decision')), None)
            or batch_rules(conn, run_id, rows, required=True)) if decision_export else None
        rows = filter_batch_rows(rows, display=display, problem=problem, only_pending=only_pending, display_bucket=display_bucket)
    except ResultViewError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    from app.services.decision_result_presentation import decision_xlsx
    from app.services.result_item_review_service import result_workbook, with_export_reviews
    try:
        data = (decision_xlsx(rows, rules=export_rules) if decision_export else author_rows_xlsx(shape, rows)
                if shape else result_workbook(conn, run_id, rows=rows, user_id=current_user.user_id, role=current_user.role))
        data = with_export_reviews(data, conn, run_id, user_id=current_user.user_id, role=current_user.role,
                                  rows=rows if is_batch else None)
    except ResultViewError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    path = register_export(conn, run_id, data, user_id=current_user.user_id, role=current_user.role)
    return FileResponse(path, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Cache-Control': 'private, no-store', 'Content-Disposition': _build_download_disposition('明细总表.xlsx')})


@router.get("/{run_id}/batch-report")
def get_batch_report_endpoint(run_id: str, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer"))):
    from app.services.batch_report_service import get_report
    from app.services.skill_result_view_service import ResultViewError
    try:
        value = get_report(conn, run_id, user_id=current_user.user_id, role=current_user.role)
    except ResultViewError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    return JSONResponse(ok(value), headers={'Cache-Control': 'private, no-store'})


@router.post("/{run_id}/batch-report")
def post_batch_report_endpoint(run_id: str, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member"))):
    from app.services.batch_report_service import request_report
    from app.services.skill_result_view_service import ResultViewError
    try:
        value = request_report(conn, run_id, user_id=current_user.user_id, role=current_user.role)
    except ResultViewError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    return JSONResponse(ok(value), headers={'Cache-Control': 'private, no-store'})


@router.post("/{run_id}/batch-report/confirm")
def confirm_batch_report_endpoint(run_id: str, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member"))):
    from app.services.batch_report_service import confirm_report
    from app.services.skill_result_view_service import ResultViewError
    try:
        value = confirm_report(conn, run_id, user_id=current_user.user_id, role=current_user.role)
    except ResultViewError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    return JSONResponse(ok(value), headers={'Cache-Control': 'private, no-store'})


@router.patch("/{run_id}/result-view/edits")
def edit_result_view_endpoint(run_id: str, body: ResultEditRequest, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("viewer"))):
    from app.services.author_result_edits import EditError, record_edit
    from app.services.skill_result_view_service import ResultViewError, run_view
    try:
        run_view(conn, run_id, user_id=current_user.user_id, role=current_user.role)
        record_edit(conn, run_id=run_id, user_id=current_user.user_id, role=current_user.role, path=body.path,
                    value=body.value, reason=body.reason, expected_revision=body.expected_revision,
                    request_id=body.request_id)
        conn.commit()
        view = run_view(conn, run_id, user_id=current_user.user_id, role=current_user.role)
    except (EditError, ResultViewError) as exc:
        conn.rollback()
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    return JSONResponse(ok(view), headers={'Cache-Control': 'private, no-store'})


class ItemReviewRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    item_key: str = Field(min_length=1, max_length=200)
    item_hash: str = Field(min_length=64, max_length=64)
    status: Literal['pending', 'confirmed', 'dismissed', 'resolved']
    note: str = Field(default='', max_length=500)
    expected_revision: int = Field(ge=0)
    item_index: Optional[int] = Field(default=None, ge=0)


@router.get('/{run_id}/item-reviews')
def get_item_reviews(run_id: str, item_index: Optional[int] = Query(default=None, ge=0), conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role('viewer'))):
    from app.services.result_item_review_service import read
    from app.services.skill_result_view_service import ResultViewError
    try:
        value = read(conn, run_id, user_id=current_user.user_id, role=current_user.role, item_index=item_index)
    except ResultViewError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    return JSONResponse(ok(value), headers={'Cache-Control':'private, no-store'})


@router.patch('/{run_id}/item-reviews')
def patch_item_reviews(run_id: str, body: ItemReviewRequest, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.result_item_review_service import save
    from app.services.skill_result_view_service import ResultViewError
    try:
        value = save(conn, run_id, user_id=current_user.user_id, role=current_user.role, **body.model_dump())
        conn.commit()
    except ResultViewError as exc:
        conn.rollback()
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    return JSONResponse(ok(value), headers={'Cache-Control':'private, no-store'})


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


@router.post("/{run_id}/retry-preparation")
async def retry_preparation_endpoint(run_id: str, payload: dict, conn=Depends(get_db),
        current_user: CurrentUser = Depends(require_role("member"))):
    from app.services.packet_narrative_retry_service import retry_run
    if not get_settings().skill_runs_create_accept:
        _raise_skill_runs_maintenance_http_error()
    try:
        result = await retry_run(conn, run_id, confirmed=payload.get('duplicate_cost_confirmed') is True,
            user_id=current_user.user_id, role=current_user.role,
            department=current_user.department, is_department_head=current_user.is_department_head)
    except SkillRunRouteError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    return ok(result)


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


@router.post("/{run_id}/table-review/rerun-failed")
def rerun_failed_table_endpoint(
    run_id: str, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """Table batches only: re-review the failed objects, keeping successful results."""
    from app.services.table_review_service import rerun_failed
    return ok(rerun_failed(conn, run_id, user_id=current_user.user_id))
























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
            "X-Source-File-Sha256": str(resolved.file_sha256 or "").removeprefix("sha256:"),
            "Content-Disposition": _build_download_disposition(resolved.original_name),
        },
    )












@router.get("/{run_id}/knowledge-sources/{source_ref}/citation-location", dependencies=[Depends(_require_general_engine)])
def get_run_citation_location(run_id: str, source_ref: str,
                              current_user: CurrentUser = Depends(get_current_user_short), geometry_only: bool = False):
    from app.api.deps import ROLE_HIERARCHY
    from app.core.database import get_conn
    from app.services.citation_location_service import prepare_for_view, citation_location

    if ROLE_HIERARCHY.get(current_user.role, -1) < ROLE_HIERARCHY["viewer"]:
        raise HTTPException(403, "requires viewer role")
    with get_conn() as conn:
        resolved = _resolve_knowledge_source(conn, run_id=run_id, source_ref=source_ref, current_user=current_user)
        citation = prepare_for_view(conn, resolved.citation_pointer or {}, current_user, resolved=resolved)
        conn.rollback()
    return citation_location(citation, geometry_only=geometry_only)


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
    from app.services.table_review_service import summary, summary_view
    from app.services.skill_result_view_service import result_reader_view
    view = summary_view(summary(conn, run_id, user_id=current_user.user_id))
    if current_user.role != 'admin':
        for item in view['items']:
            item.pop('error_code', None)
    return ok(result_reader_view(view, role=current_user.role))


@router.get("/{run_id}/table-review/items/{item_index}")
def get_table_review_item_endpoint(run_id: str, item_index: int | Literal['current'], conn=Depends(get_db),
    include_source: bool = False,
    current_user: CurrentUser = Depends(require_role("viewer"))):
    from app.services.table_review_service import item_blueprint, item_source_table, summary_item
    from app.services.skill_result_view_service import packet_presentation, result_reader_view
    if include_source:
        source = item_source_table(conn, run_id, item_index, user_id=current_user.user_id, role=current_user.role)
        return JSONResponse(ok(source), headers={'Cache-Control': 'private, no-store'})
    if item_index == 'current':
        raise HTTPException(404, '对象不存在。')
    item = summary_item(conn, run_id, item_index, user_id=current_user.user_id)
    if current_user.role != 'admin':
        item = {key: value for key, value in item.items() if key != 'error_code'}
    visible = result_reader_view(item, role=current_user.role)
    visible.update(packet_presentation((visible.get('result') or {}).get('check_items_report')))
    _, view = item_blueprint(conn, run_id, item, user_id=current_user.user_id, role=current_user.role)
    if view is not None:
        visible['report_blueprint_view'] = view
    return JSONResponse(ok(visible), headers={'Cache-Control': 'private, no-store'})


@router.get('/{run_id}/table-review/items/{item_index}/report-word')
def download_table_item_report_word(run_id: str, item_index: int, conn=Depends(get_db),
                                    current_user: CurrentUser = Depends(require_role('viewer'))):
    from app.services.run_artifact_service import render_saved_report_word
    from app.services.table_review_service import item_blueprint, summary_item

    item = summary_item(conn, run_id, item_index, user_id=current_user.user_id)
    run, view = item_blueprint(conn, run_id, item, user_id=current_user.user_id, role=current_user.role)
    if view is None:
        raise HTTPException(404, '单份报告不存在。')
    from app.core.database import fetch_one
    skill = fetch_one(conn, 'SELECT skill_name FROM skills WHERE skill_id=%s', (run['skill_id'],))
    try:
        content = render_saved_report_word(conn, run, view, skill_name=(skill or {}).get('skill_name') or '',
                                           generated_date=str(run.get('ended_at') or '')[:10])
    except SkillRunRouteError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    return report_word_response(content)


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
    chat_origin: ChatRunOrigin | None = None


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
    from app.services.authoring_workspace_table import policy_for
    try:
        return ok(preview(conn, file_id=payload.file_id, mapping=payload.mapping, user_id=current_user.user_id,generic=generic,
                          tool_definitions=pinned_tool_definitions(conn, definition) if generic else None,
                          **({'policy': policy} if (policy := policy_for(target['version'])) else {})))
    except (ValueError, TypeError, KeyError) as exc:
        from app.services.table_review_entry_service import preparation_error_code
        raise HTTPException(422, preparation_error_code(exc)) from exc


@router.post("/table-review/start")
async def start_table_review_endpoint(payload: TableReviewStartRequest, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.table_review_entry_service import prepare_start_request
    if not get_settings().skill_runs_create_accept:
        _raise_skill_runs_maintenance_http_error()
    chat_launch = None
    if payload.chat_origin:
        from app.services.chat_skill_run_service import validate_chat_origin
        chat_launch = validate_chat_origin(conn, payload.chat_origin, actor=current_user,
            requested_skill_id=payload.skill_id, requested_version_id=payload.skill_version_id,
            launch_kind='table', business_request=payload.model_dump(exclude={'chat_origin'}))
        from app.services.chat_skill_run_service import lock_and_replay_chat_launch
        replay = lock_and_replay_chat_launch(conn, chat_launch)
        if replay is not None:
            return ok(replay)
    request = prepare_start_request(conn, payload, current_user=current_user)
    try:
        return ok(await create_skill_run(conn, request, user_id=current_user.user_id,
            is_admin=current_user.role == 'admin', role=current_user.role,
            **({'chat_launch': chat_launch} if chat_launch is not None else {})))
    except SkillRunRouteError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc


@router.get("/{run_id}/table-review/mapping")
def reuse_table_review_mapping_endpoint(run_id: str, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.table_review_entry_service import reuse_mapping
    return ok(reuse_mapping(conn, run_id, current_user.user_id))


def _export_table_ledger(conn, run_id, user, *, item_indices=None):
    from app.services.batch_export_presentation import register_export
    from app.services.skill_result_view_service import ResultViewError
    from app.services.table_review_export_service import export_table

    try:
        data = export_table(conn, run_id, user_id=user.user_id, item_indices=item_indices)
    except ResultViewError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
    path = register_export(conn, run_id, data, user_id=user.user_id, role=user.role)
    filename = '明细总表.xlsx' if item_indices is None else '筛选明细.xlsx'
    return FileResponse(path, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Cache-Control': 'private, no-store', 'Content-Disposition': _build_download_disposition(filename)})


def _export_document_sections(conn, run_id, user, *, format='xlsx'):
    from app.services.batch_export_presentation import register_export
    from app.services.document_section_organize import PROFILE
    from app.services.table_review_export_service import document_section_word_bytes, structured_workbook_bytes

    try:
        detail = get_skill_run_detail(conn, run_id, user_id=user.user_id, role=user.role,
            department=user.department, is_department_head=user.is_department_head)
    except SkillRunRouteError as exc:
        raise HTTPException(exc.status_code, exc.detail) from exc
    projection = detail.get('analysis_result', {}).get('output_object') or {}
    if projection.get('kind') != PROFILE:
        raise HTTPException(409, 'DOCUMENT_SECTIONS_REQUIRED')
    if format == 'docx':
        data = document_section_word_bytes(projection)
        mime = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    else:
        data = structured_workbook_bytes(projection)
        mime = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    filename = f'整理结果.{format}'
    path = register_export(conn, run_id, data, user_id=user.user_id, role=user.role, filename=filename, mime_type=mime)
    return FileResponse(path, media_type=mime,
        headers={'Cache-Control': 'private, no-store', 'Content-Disposition': _build_download_disposition(filename),
                 'Access-Control-Expose-Headers': 'Content-Disposition'})


@router.get("/{run_id}/table-review/export")
def export_table_review_endpoint(run_id: str, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role('viewer')), format: Literal['xlsx', 'docx'] = 'xlsx'):
    from app.services.table_review_export_service import workbook_bytes
    from app.services.table_review_service import summary
    from app.services.batch_export_presentation import register_export
    from app.core.database import fetch_one, loads_json
    _check_blueprint_export_access(conn, run_id, current_user)
    saved = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (run_id,)) if conn is not None else None
    inputs = loads_json((saved or {}).get('inputs_json'), {}) or {}
    if format == 'docx' or inputs.get('_document_sections'):
        return _export_document_sections(conn, run_id, current_user, format=format)
    if (inputs.get('_table_review') or {}).get('batch_execution_settings'):
        return _export_table_ledger(conn, run_id, current_user)
    projection = summary(conn, run_id, user_id=current_user.user_id)
    technical = current_user.role == 'admin'
    if technical and conn is not None:
        # A workspace-bound result is exported from its checked readback only, for every reader.
        from app.services.workspace_material_binding import requires_result_readback, saved_row
        technical = not requires_result_readback(saved_row(conn, run_id) or {})
    data = workbook_bytes(projection, technical=technical)
    if conn is not None:
        from app.services.result_item_review_service import with_export_reviews
        from app.services.skill_result_view_service import batch_rows
        rows, _ = batch_rows(conn, run_id, user_id=current_user.user_id, role=current_user.role)
        data = with_export_reviews(data, conn, run_id,
            user_id=current_user.user_id, role=current_user.role, rows=rows if projection.get('kind') == 'user_table_review/v1' else None)
    path = register_export(conn, run_id, data,
                            user_id=current_user.user_id, role=current_user.role, technical=technical)
    filename = 'ppi-review.xlsx'
    if projection.get('kind') == 'user_table_review/v1':
        from datetime import datetime
        filename = f"表格审核结果-{datetime.now():%Y%m%d-%H%M}.xlsx"
    return FileResponse(path,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Cache-Control': 'private, no-store', 'Content-Disposition': _build_download_disposition(filename),
                 'Access-Control-Expose-Headers': 'Content-Disposition'})


@router.post('/{run_id}/batch-check/items/{item_index}/review')
def mark_decision_review_endpoint(run_id: str, item_index: int, stage: str, result_hash: str,
    conn=Depends(get_db), current_user: CurrentUser = Depends(require_role('member'))):
    from app.services.decision_review_service import mark_review
    from app.services.skill_result_view_service import ResultViewError
    try:
        return JSONResponse(ok(mark_review(conn, run_id, item_index, user_id=current_user.user_id,
            role=current_user.role, stage=stage, result_hash=result_hash)), headers={'Cache-Control': 'private, no-store'})
    except ResultViewError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.code) from exc
