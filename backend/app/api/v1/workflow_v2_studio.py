"""Studio-facing read/autosave routes for ``general_workflow_v2``.

Thin routes over facts the backend already owns but never projected:

* ``GET  /workflow-v2/resource-catalog`` — the member-safe knowledge and
  capability catalog the knowledge-scope and 调用能力 pickers select from.
* ``GET  /workflow-v2/skills/{skill_id}/versions/{version_id}/draft`` — the
  stored draft plus the ETag the next autosave must present.
* ``PUT  /workflow-v2/skills/{skill_id}/versions/{version_id}/draft`` — the
  compare-and-swap autosave the frozen editor's ``已自动保存`` depends on. It
  delegates verbatim to ``autosave_workflow_v2_draft``, which owns the row
  lock, the ETag recomputation, the owner check and the published-version
  refusal.
* ``GET  .../test-runs`` — owner-scoped Studio test history and the run that is
  still going, so 离页恢复 reads a persisted fact instead of component state.
* ``GET  /workflow-v2/test-runs/{run_id}/events?after_seq=`` — the incremental
  event read the frozen plan requires instead of re-downloading a whole trace.
* ``GET  .../resume-plan`` — whether 「修复后从这里继续」 is safe here, with a named
  refusal code when it is not.
* ``GET  .../publish-readiness`` — a read-only projection that calls the real
  compiler and the real publish proof gate and reports what they say.
* ``GET  .../publish-result`` — the publish receipt, from persisted rows only.

None of them changes node semantics, the scheduler, an executor, graph
validation, the evidence rules, the publish gate, the DB schema or runtime
authority. The whole module is gated on the V2 feature flag: while it is off
the routes 404, exactly like the V2 node catalog.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_db, require_role
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.schemas.authoring_form import WorkflowCardsSaveRequest
from app.services import workflow_cards_draft_service as card_drafts
from app.services.general_workflow_v2_service import (
    WorkflowV2Conflict,
    WorkflowV2Error,
    autosave_workflow_v2_draft,
    workflow_v2_enabled,
)
from app.services.general_workflow_v1_to_v2_upgrade import WorkflowUpgradeRefused
from app.services.general_workflow_v2_studio_projection import (
    upgrade_workflow_v1_version_to_v2,
    build_workflow_v2_publish_readiness,
    build_workflow_v2_publish_result,
    build_workflow_v2_resource_catalog,
    build_workflow_v2_resume_plan,
    list_workflow_v2_test_runs,
    read_workflow_v2_draft,
    read_workflow_v2_call_contract,
    read_workflow_v2_run_events,
)

router = APIRouter(prefix="/workflow-v2", tags=["workflow-v2-studio"])


def _require_enabled() -> None:
    if not workflow_v2_enabled():
        raise HTTPException(status_code=404, detail="workflow_v2_disabled")


class WorkflowV2DraftAutosaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_draft_etag_hash: str = Field(max_length=128)
    workflow_definition: dict[str, Any]


@router.get("/resource-catalog")
def api_workflow_v2_resource_catalog(
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    _require_enabled()
    return ok(
        build_workflow_v2_resource_catalog(
            conn,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    )


@router.get("/skills/{skill_id}/versions/{version_id}/call-contract")
def api_workflow_v2_call_contract(
    skill_id: str,
    version_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    _require_enabled()
    return ok(read_workflow_v2_call_contract(conn, skill_id=skill_id, version_id=version_id,
        user_id=current_user.user_id, is_admin=current_user.role == "admin"))


@router.get("/skills/{skill_id}/versions/{version_id}/draft")
def api_workflow_v2_read_draft(
    skill_id: str,
    version_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """Stored draft + the ETag the next autosave must present."""

    _require_enabled()
    try:
        return ok(
            read_workflow_v2_draft(
                conn,
                skill_id=skill_id,
                version_id=version_id,
                user_id=current_user.user_id,
                is_admin=current_user.role == "admin",
            )
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail={"error": str(exc)}) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail={"error": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"error": str(exc)}) from exc


@router.put("/skills/{skill_id}/versions/{version_id}/draft")
def api_workflow_v2_autosave_draft(
    skill_id: str,
    version_id: str,
    payload: WorkflowV2DraftAutosaveRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """Compare-and-swap autosave on the exact unpublished Version.

    A stale ETag is a 409 carrying the current definition, never a
    last-write-wins overwrite.
    """

    _require_enabled()
    try:
        result = autosave_workflow_v2_draft(
            conn,
            skill_id=skill_id,
            version_id=version_id,
            workflow_definition=payload.workflow_definition,
            expected_draft_etag_hash=payload.expected_draft_etag_hash,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except WorkflowV2Conflict as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "error": exc.code,
                "current_definition": exc.current_definition,
                "current_draft_etag_hash": exc.current_draft_etag_hash,
            },
        ) from exc
    except WorkflowV2Error as exc:
        status_code = 404 if exc.code == "version_not_found" else 422
        raise HTTPException(
            status_code=status_code, detail={"error": exc.code, "message": exc.message}
        ) from exc
    conn.commit()
    return ok(result)


class WorkflowV2UpgradeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The exact `general_workflow_v1` version being upgraded from.
    source_version_id: str = Field(max_length=128)


@router.post("/skills/{skill_id}/upgrade-from-v1")
def api_workflow_v2_upgrade_from_v1(
    skill_id: str,
    payload: WorkflowV2UpgradeRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """Explicit V1 → V2 upgrade. Creates a new *unpublished* Version.

    The source V1 Version and the Skill's publish state are untouched, and the
    new Version carries no test proof — it goes through the ordinary V2
    lifecycle (配置检查 → 全流程测试 → 发布) like any other draft.
    """

    _require_enabled()
    try:
        return ok(
            upgrade_workflow_v1_version_to_v2(
                conn,
                skill_id=skill_id,
                source_version_id=payload.source_version_id,
                user_id=current_user.user_id,
                is_admin=current_user.role == "admin",
            )
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail={"error": str(exc)}) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail={"error": str(exc)}) from exc
    except WorkflowUpgradeRefused as exc:
        raise HTTPException(
            status_code=422, detail={"error": exc.code, "message": exc.message}
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"error": str(exc)}) from exc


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


@router.get("/skills/{skill_id}/versions/{version_id}/resume-plan")
def api_workflow_v2_resume_plan(
    skill_id: str,
    version_id: str,
    run_id: str,
    node_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """Whether 「修复后从这里继续」 is safe here, and the exact reason when not."""

    _require_enabled()
    try:
        plan = build_workflow_v2_resume_plan(
            conn,
            skill_id=skill_id,
            version_id=version_id,
            run_id=run_id,
            node_id=node_id,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail={"error": str(exc)}) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail={"error": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"error": str(exc)}) from exc
    finally:
        conn.rollback()
    return ok(plan)


@router.get("/skills/{skill_id}/versions/{version_id}/publish-result")
def api_workflow_v2_publish_result(
    skill_id: str,
    version_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """The publish receipt, from persisted rows only.

    Read-only and re-readable: refreshing the success page or reopening this
    version later returns the same facts, because none of them is held in
    browser state.
    """

    _require_enabled()
    try:
        result = build_workflow_v2_publish_result(
            conn,
            skill_id=skill_id,
            version_id=version_id,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail={"error": str(exc)}) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail={"error": str(exc)}) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail={"error": str(exc)}) from exc
    finally:
        conn.rollback()
    return ok(result)


@router.get("/skills/{skill_id}/versions/{version_id}/publish-readiness")
def api_workflow_v2_publish_readiness(
    skill_id: str,
    version_id: str,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("member")),
):
    """Read-only. Rolls back so a probe can never leave a partial resolution."""

    _require_enabled()
    try:
        readiness = build_workflow_v2_publish_readiness(
            conn,
            skill_id=skill_id,
            version_id=version_id,
            user_id=current_user.user_id,
            is_admin=current_user.role == "admin",
        )
    finally:
        conn.rollback()
    return ok(readiness)


def _cards_call(fn, conn, current_user, **kwargs):
    _require_enabled()
    try:
        return fn(conn, user_id=current_user.user_id, is_admin=current_user.role == 'admin', **kwargs)
    except WorkflowV2Error as exc:
        status = {'version_not_found': 404, 'resource_access_denied': 403, 'version_immutable': 409,
                  'cards_revision_conflict': 409, 'cards_projection_read_only': 409}.get(exc.code, 422)
        raise HTTPException(status_code=status, detail={'error': exc.code, 'message': exc.message}) from exc


@router.get('/skills/{skill_id}/versions/{version_id}/cards')
def api_workflow_v2_read_cards(skill_id: str, version_id: str, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role('member'))):
    return ok(_cards_call(card_drafts.read_cards, conn, current_user, skill_id=skill_id, version_id=version_id))


@router.put('/skills/{skill_id}/versions/{version_id}/cards')
def api_workflow_v2_save_cards(skill_id: str, version_id: str, payload: WorkflowCardsSaveRequest, conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role('member'))):
    result = _cards_call(card_drafts.save_cards, conn, current_user, skill_id=skill_id, version_id=version_id,
        **payload.model_dump())
    conn.commit()
    return ok(result)
