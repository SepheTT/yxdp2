from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from app.api.deps import get_db, require_role
from app.llm.data_stream_format import data_stream_headers
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.schemas.skill_runs import SkillRunCreateRequest
from app.services.skill_run_router_service import (
    SkillRunRouteError,
    create_skill_run,
    create_skill_run_stream,
    get_skill_run_events,
    get_skill_run_detail,
)

router = APIRouter(prefix="/skill-runs", tags=["skill-runs"])


@router.post("")
async def create_skill_run_endpoint(
    payload: SkillRunCreateRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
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

        result = create_skill_run(
            conn,
            payload,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
            role=current_user.role,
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
    return ok(result)


@router.get("/{run_id}/events")
def get_skill_run_events_endpoint(
    run_id: str,
    after_seq: int = 0,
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
