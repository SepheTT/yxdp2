from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import get_db, require_role
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services.skill_normalizer.create_skill_from_plan import create_skill_from_plan
from app.services.skill_normalizer.dry_run_planner import dry_run_skill_plan
from app.services.skill_normalizer.product_registry import (
    PlannerHintInvalid,
    PlannerHintRequired,
    PlannerIntentUnresolved,
    product_flags_from_settings,
)
from app.services.skill_normalizer.product_registry_v1 import get_product_entry, list_product_entries

router = APIRouter(prefix="/skill-platform", tags=["skill-platform"])


class SkillPlanHint(BaseModel):
    product_id: Optional[str] = None


class SkillPlanDryRunRequest(BaseModel):
    intent: str = Field(default="")
    hint: Optional[SkillPlanHint] = None


class SkillPlatformCreateDraftRequest(BaseModel):
    intent: str = Field(default="")
    hint: Optional[SkillPlanHint] = None
    confirmation_answers: dict[str, Any] = Field(default_factory=dict)


def _ensure_product_registry_enabled() -> None:
    if not get_settings().feature_product_registry_v1:
        raise HTTPException(status_code=404, detail="product registry is disabled")


def _product_intent_unresolved_detail(exc: PlannerIntentUnresolved) -> dict[str, Any]:
    detail: dict[str, Any] = {"code": "product_intent_unresolved", "message": str(exc)}
    unsupported_segments = list(getattr(exc, "unsupported_segments", []) or [])
    if unsupported_segments:
        detail["unsupported_segments"] = unsupported_segments
    return detail


_TABLE_COLUMN_MAPPING_REQUIRED_KEYS = ("patient_id", "medications.raw_name")


def _normalize_confirmation_answers(
    plan_payload: dict[str, Any],
    raw_answers: dict[str, Any] | None,
) -> dict[str, Any]:
    questions = plan_payload.get("confirmation_questions")
    if not isinstance(questions, list):
        return {}
    answers = raw_answers if isinstance(raw_answers, dict) else {}
    normalized: dict[str, Any] = {}
    missing: list[str] = []
    for question in questions:
        if not isinstance(question, dict):
            continue
        question_id = str(question.get("id") or "").strip()
        if not question_id:
            continue
        answer_type = str(question.get("answer_type") or "").strip()
        answer = answers.get(question_id)
        is_required = bool(question.get("required"))
        if answer_type == "column_mapping":
            cleaned = {
                str(key).strip(): str(value).strip()
                for key, value in (answer.items() if isinstance(answer, dict) else [])
                if str(key).strip() and str(value).strip()
            }
            if cleaned:
                normalized[question_id] = cleaned
            required_keys = _TABLE_COLUMN_MAPPING_REQUIRED_KEYS if question_id == "table_column_mapping" else ()
            if is_required and (
                not cleaned
                or any(not str(cleaned.get(key) or "").strip() for key in required_keys)
            ):
                missing.append(question_id)
            continue

        text_answer = str(answer or "").strip()
        if text_answer:
            normalized[question_id] = text_answer
        if is_required and not text_answer:
            missing.append(question_id)

    if missing:
        raise HTTPException(
            status_code=422,
            detail={
                "code": "confirmation_answers_required",
                "missing_confirmation_answers": missing,
                "message": "required confirmation answers are missing",
            },
        )
    return normalized


@router.get("/products")
def list_skill_platform_products(
    current_user: CurrentUser = Depends(require_role("member")),
) -> dict[str, Any]:
    _ensure_product_registry_enabled()
    flags = product_flags_from_settings(get_settings())
    items = [entry.payload(feature_flags=flags) for entry in list_product_entries()]
    return ok({"items": items, "total": len(items)})


@router.post("/dry-run")
def dry_run_skill_platform_plan(
    payload: SkillPlanDryRunRequest,
    current_user: CurrentUser = Depends(require_role("member")),
) -> dict[str, Any]:
    _ensure_product_registry_enabled()
    try:
        plan = dry_run_skill_plan(
            payload.intent,
            hint=payload.hint.model_dump(exclude_none=True) if payload.hint else None,
            allow_llm_intent=get_settings().feature_product_registry_llm_intent,
        )
    except PlannerHintRequired as exc:
        raise HTTPException(status_code=422, detail={"code": "product_hint_required", "message": str(exc)}) from exc
    except PlannerHintInvalid as exc:
        raise HTTPException(status_code=422, detail={"code": "unknown_product_id", "message": str(exc)}) from exc
    except PlannerIntentUnresolved as exc:
        raise HTTPException(status_code=422, detail=_product_intent_unresolved_detail(exc)) from exc
    return ok({"plan": plan.payload()})


@router.post("/drafts")
def create_skill_platform_draft(
    payload: SkillPlatformCreateDraftRequest,
    conn=Depends(get_db),
    current_user: CurrentUser = Depends(require_role("admin")),
) -> dict[str, Any]:
    _ensure_product_registry_enabled()
    try:
        plan = dry_run_skill_plan(
            payload.intent,
            hint=payload.hint.model_dump(exclude_none=True) if payload.hint else None,
            allow_llm_intent=False,
        )
        plan_payload = plan.payload()
        product_id = str(plan_payload.get("recommendation", {}).get("product_id") or "")
        product = get_product_entry(product_id)
        product_payload = product.payload(feature_flags=product_flags_from_settings(get_settings())) if product else None
        if not product_payload or not product_payload.get("available"):
            missing = product_payload.get("missing_capabilities") if isinstance(product_payload, dict) else []
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "product_not_available",
                    "missing_capabilities": [str(item) for item in missing],
                    "message": "product is not available for draft creation",
                },
            )
        confirmation_answers = _normalize_confirmation_answers(plan_payload, payload.confirmation_answers)
        if confirmation_answers:
            plan_payload["confirmation_answers"] = confirmation_answers
        result = create_skill_from_plan(
            conn,
            plan_payload,
            owner_user_id=current_user.user_id,
            department_id=current_user.department,
        )
    except PlannerHintRequired as exc:
        raise HTTPException(status_code=422, detail={"code": "product_hint_required", "message": str(exc)}) from exc
    except PlannerHintInvalid as exc:
        raise HTTPException(status_code=422, detail={"code": "unknown_product_id", "message": str(exc)}) from exc
    except PlannerIntentUnresolved as exc:
        raise HTTPException(status_code=422, detail=_product_intent_unresolved_detail(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": str(exc), "message": str(exc)}) from exc
    return ok({**result, "plan": plan_payload})
