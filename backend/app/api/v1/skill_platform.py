from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.deps import require_role
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.schemas.common import ok
from app.services.skill_normalizer.dry_run_planner import dry_run_skill_plan
from app.services.skill_normalizer.product_registry import (
    PlannerHintInvalid,
    PlannerHintRequired,
    product_flags_from_settings,
)
from app.services.skill_normalizer.product_registry_v1 import list_product_entries

router = APIRouter(prefix="/skill-platform", tags=["skill-platform"])


class SkillPlanHint(BaseModel):
    product_id: Optional[str] = None


class SkillPlanDryRunRequest(BaseModel):
    intent: str = Field(default="")
    hint: Optional[SkillPlanHint] = None


def _ensure_product_registry_enabled() -> None:
    if not get_settings().feature_product_registry_v1:
        raise HTTPException(status_code=404, detail="product registry is disabled")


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
        )
    except PlannerHintRequired as exc:
        raise HTTPException(status_code=422, detail={"code": "product_hint_required", "message": str(exc)}) from exc
    except PlannerHintInvalid as exc:
        raise HTTPException(status_code=422, detail={"code": "unknown_product_id", "message": str(exc)}) from exc
    return ok({"plan": plan.payload()})
