"""Skill Eval Loop API — test case management, eval execution, feedback, and improvement."""
from __future__ import annotations

import logging
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import get_db, get_user_id, require_role
from app.core.database import fetch_one
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services import skill_eval_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/skills/{skill_id}/evals", tags=["skill-eval"])


# ─── Pydantic models ─────────────────────────────────────────────────


class AssertionItem(BaseModel):
    text: str
    weight: float = 1.0


class CreateCaseRequest(BaseModel):
    case_name: str
    input_text: str
    input_files: Optional[List[str]] = None
    context_snapshot: Optional[dict[str, Any]] = None
    expected_output: Optional[str] = None
    assertions: List[AssertionItem] = Field(default_factory=list)


class UpdateCaseRequest(BaseModel):
    case_name: Optional[str] = None
    input_text: Optional[str] = None
    input_files: Optional[List[str]] = None
    context_snapshot: Optional[dict[str, Any]] = None
    expected_output: Optional[str] = None
    assertions: Optional[List[AssertionItem]] = None


def _case_update_payload(payload: UpdateCaseRequest) -> dict[str, Any]:
    data = payload.model_dump(exclude_none=True)
    if "context_snapshot" in payload.model_fields_set:
        data["context_snapshot"] = payload.context_snapshot
    return data


class EvalConfig(BaseModel):
    eval_model: str = ""
    eval_temperature: float = 0
    grader_model: str = ""
    grader_temperature: float = 0
    baseline_strategy: str = "bare_llm"


class RunEvalRequest(BaseModel):
    version_id: str
    eval_config: Optional[EvalConfig] = None


class FeedbackItem(BaseModel):
    case_id: str
    feedback_text: str = ""


class SubmitFeedbackRequest(BaseModel):
    feedbacks: List[FeedbackItem]


# ─── Helpers ──────────────────────────────────────────────────────────


def _check_owner_or_admin(conn: Any, skill_id: str, user_id: str, *, role: str = "") -> None:
    """Check that user is the skill owner or an admin (by role, not hardcoded ID)."""
    skill = fetch_one(conn, "SELECT owner_user_id, updated_by FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise HTTPException(status_code=404, detail="skill not found")
    if role == "admin":
        return
    owner = skill.get("owner_user_id") or skill.get("updated_by")
    if owner and owner != user_id:
        raise HTTPException(status_code=403, detail="only skill owner or admin can perform this action")


# ─── Test Case Endpoints ─────────────────────────────────────────────


@router.get("/cases")
def list_cases(skill_id: str, conn=Depends(get_db), _user: str = Depends(get_user_id)):
    cases = skill_eval_service.list_eval_cases(conn, skill_id)
    return ok(cases)


@router.post("/cases")
def create_case(
    skill_id: str,
    payload: CreateCaseRequest,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    _check_owner_or_admin(conn, skill_id, user_id, role=_current_user.role)
    try:
        case = skill_eval_service.create_eval_case(conn, skill_id, payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ok(case)


@router.put("/cases/{case_id}")
def update_case(
    skill_id: str,
    case_id: str,
    payload: UpdateCaseRequest,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    _check_owner_or_admin(conn, skill_id, user_id, role=_current_user.role)
    try:
        case = skill_eval_service.update_eval_case(conn, skill_id, case_id, _case_update_payload(payload))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ok(case)


@router.post("/cases/{case_id}/deactivate")
def deactivate_case(
    skill_id: str,
    case_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    _check_owner_or_admin(conn, skill_id, user_id, role=_current_user.role)
    try:
        skill_eval_service.deactivate_eval_case(conn, skill_id, case_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ok({"deactivated": True})


# ─── Eval Execution Endpoints ────────────────────────────────────────


@router.post("/run")
def run_eval(
    skill_id: str,
    payload: RunEvalRequest,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    _check_owner_or_admin(conn, skill_id, user_id, role=_current_user.role)
    try:
        eval_config = payload.eval_config.model_dump() if payload.eval_config else None
        iteration_id = skill_eval_service.start_eval_iteration(
            conn, skill_id, payload.version_id, eval_config=eval_config,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ok({"iteration_id": iteration_id})


@router.get("/iterations")
def list_iterations(skill_id: str, conn=Depends(get_db), _user: str = Depends(get_user_id)):
    iterations = skill_eval_service.list_iterations(conn, skill_id)
    return ok(iterations)


@router.get("/iterations/{iteration_id}")
def get_iteration(
    skill_id: str,
    iteration_id: str,
    conn=Depends(get_db),
    _user: str = Depends(get_user_id),
):
    detail = skill_eval_service.get_iteration_detail(conn, iteration_id)
    if not detail:
        raise HTTPException(status_code=404, detail="iteration not found")
    if detail.get("skill_id") != skill_id:
        raise HTTPException(status_code=404, detail="iteration not found")
    return ok(detail)


# ─── Feedback & Improvement Endpoints ────────────────────────────────


@router.post("/iterations/{iteration_id}/feedback")
def submit_feedback(
    skill_id: str,
    iteration_id: str,
    payload: SubmitFeedbackRequest,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    _check_owner_or_admin(conn, skill_id, user_id, role=_current_user.role)
    try:
        skill_eval_service.submit_feedback(
            conn, skill_id, iteration_id, user_id,
            [fb.model_dump() for fb in payload.feedbacks],
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ok({"submitted": True})


@router.post("/iterations/{iteration_id}/improve")
def improve_skill(
    skill_id: str,
    iteration_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    _check_owner_or_admin(conn, skill_id, user_id, role=_current_user.role)
    try:
        result = skill_eval_service.improve_skill(conn, skill_id, iteration_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ok(result)


@router.post("/iterations/{iteration_id}/complete")
def complete_iteration(
    skill_id: str,
    iteration_id: str,
    conn=Depends(get_db),
    user_id: str = Depends(get_user_id),
    _current_user: CurrentUser = Depends(require_role("member")),
):
    _check_owner_or_admin(conn, skill_id, user_id, role=_current_user.role)
    try:
        skill_eval_service.complete_iteration(conn, skill_id, iteration_id)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return ok({"completed": True})


# ─── Benchmark Endpoint ──────────────────────────────────────────────


@router.get("/benchmark")
def get_benchmark(skill_id: str, conn=Depends(get_db), _user: str = Depends(get_user_id)):
    benchmark = skill_eval_service.get_benchmark(conn, skill_id)
    return ok(benchmark)
