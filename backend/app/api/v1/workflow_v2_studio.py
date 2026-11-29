"""Read-only Studio history routes for ``general_workflow_v2``.

The old flow canvas (draft autosave, resource catalog, call contract, cards,
V1 upgrade, resume plan, publish readiness/result) retired with the
fixed-workflow workspace. Published flows keep running, and their Studio test
history stays readable:

* ``GET  .../test-runs`` — owner-scoped Studio test history (技能详情 历史试跑).
* ``GET  /workflow-v2/test-runs/{run_id}/events?after_seq=`` — the incremental
  event read of one recorded test run.

The module is gated on the V2 feature flag: while it is off the routes 404.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services.general_workflow_v2_service import workflow_v2_enabled
from app.services.general_workflow_v2_studio_projection import (
    list_workflow_v2_test_runs,
    read_workflow_v2_run_events,
)

router = APIRouter(prefix="/workflow-v2", tags=["workflow-v2-studio"])


def _require_enabled() -> None:
    if not workflow_v2_enabled():
        raise HTTPException(status_code=404, detail="workflow_v2_disabled")


@router.get("/skills/{skill_id}/versions/{version_id}/test-runs")
def api_workflow_v2_test_runs(
    skill_id: str,
    version_id: str,
    archived: bool = False,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """Owner-scoped Studio test history, and which run is still going.

    The workbench recovers from this rather than from component state, so a
    refresh or a reopened editor lands on the same run.
    """

    _require_enabled()
    if archived and current_user.role != "admin":
        raise HTTPException(403, "admin_filter_required")
    return ok(
        list_workflow_v2_test_runs(
            conn,
            skill_id=skill_id,
            version_id=version_id,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
            archived=archived,
        )
    )


@router.get("/test-runs/{run_id}/events")
def api_workflow_v2_test_run_events(
    run_id: str,
    after_seq: int = 0,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """Incremental node events. ``after_seq`` is the read contract, not a hint."""

    _require_enabled()
    try:
        return ok(
            read_workflow_v2_run_events(
                conn,
                run_id=run_id,
                user_id=current_user.user_id,
                is_admin=current_user.role == "admin",
                after_seq=after_seq,
            )
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail={"error": str(exc)}) from exc
