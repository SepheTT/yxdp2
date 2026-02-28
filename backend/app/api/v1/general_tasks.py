from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_db
from app.core.config import get_settings
from app.schemas.common import ok
from app.schemas.general_tasks import GeneralTaskRequest
from app.services.general_task_service import create_general_task, get_general_task

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/general-tasks", tags=["general-tasks"])


def _require_general_engine() -> None:
    """Feature flag gate — same pattern as market.py _require_feature_flag."""
    if not get_settings().feature_general_engine:
        raise HTTPException(status_code=404, detail="general engine feature is disabled")


@router.post("", dependencies=[Depends(_require_general_engine)])
def create_task_endpoint(
    payload: GeneralTaskRequest,
    conn=Depends(get_db),
):
    try:
        result = create_general_task(conn, payload.model_dump())
    except ValueError as exc:
        msg = str(exc).lower()
        if "not found" in msg:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ok(result)


@router.get("/{run_id}", dependencies=[Depends(_require_general_engine)])
def get_task_endpoint(run_id: str, conn=Depends(get_db)):
    result = get_general_task(conn, run_id)
    if not result:
        raise HTTPException(status_code=404, detail="general task not found")
    return ok(result)
