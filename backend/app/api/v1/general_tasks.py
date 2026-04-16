from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Response

from app.api.deps import get_db, require_role
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.schemas.general_tasks import GeneralTaskRequest
from app.services.general_task_service import create_general_task, get_general_task
from app.services.general_run_event_service import list_general_run_events
from app.services.skill_run_router_service import map_general_task_error

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/general-tasks", tags=["general-tasks"])


def _general_tasks_compat_headers() -> dict[str, str]:
    return {
        "Deprecation": "true",
        "Link": '</api/v1/skill-runs>; rel="successor-version"',
    }


def _require_general_engine() -> None:
    """Feature flag gate — same pattern as market.py _require_feature_flag."""
    if not get_settings().feature_general_engine:
        raise HTTPException(status_code=404, detail="general engine feature is disabled")


@router.post("", dependencies=[Depends(_require_general_engine)])
def create_task_endpoint(
    payload: GeneralTaskRequest,
    response: Response,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    response.headers.update(_general_tasks_compat_headers())
    try:
        result = create_general_task(
            conn, payload.model_dump(),
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except ValueError as exc:
        mapped = map_general_task_error(exc)
        raise HTTPException(status_code=mapped.status_code, detail=mapped.detail) from exc
    return ok(result)


@router.get("/{run_id}", dependencies=[Depends(_require_general_engine)])
def get_task_endpoint(
    run_id: str,
    response: Response,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    response.headers.update(_general_tasks_compat_headers())
    # Phase 2: unified object access check
    from app.services.object_access_policy import check_object_read_access
    acl_error = check_object_read_access(
        conn, table_name="general_runs", id_column="run_id", id_value=run_id,
        user_id=current_user.user_id, role=current_user.role, owner_column="user_id",
    )
    if acl_error == "not_found":
        raise HTTPException(status_code=404, detail="general task not found")
    if acl_error:
        raise HTTPException(status_code=403, detail="access denied")

    result = get_general_task(conn, run_id)
    if not result:
        raise HTTPException(status_code=404, detail="general task not found")
    return ok(result)


@router.get("/{run_id}/events", dependencies=[Depends(_require_general_engine)])
def get_task_events_endpoint(
    run_id: str,
    response: Response,
    after_seq: int = 0,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    response.headers.update(_general_tasks_compat_headers())
    from app.services.object_access_policy import check_object_read_access
    acl_error = check_object_read_access(
        conn, table_name="general_runs", id_column="run_id", id_value=run_id,
        user_id=current_user.user_id, role=current_user.role, owner_column="user_id",
    )
    if acl_error == "not_found":
        raise HTTPException(status_code=404, detail="general task not found")
    if acl_error:
        raise HTTPException(status_code=403, detail="access denied")
    return ok({"items": list_general_run_events(conn, run_id, after_seq=after_seq)})
