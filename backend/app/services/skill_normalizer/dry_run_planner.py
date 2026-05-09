from __future__ import annotations

from typing import Any, Optional

from app.services.skill_normalizer.product_registry import (
    PlannerHintInvalid,
    PlannerHintRequired,
    ProductRecommendation,
    SkillCreationPlan,
)
from app.services.skill_normalizer.product_registry_v1 import get_product_entry


def dry_run_skill_plan(intent: str, hint: Optional[dict[str, Any]] = None) -> SkillCreationPlan:
    """V1 planner stub: requires hint.product_id and does no free-text intent resolution."""
    product_id = str((hint or {}).get("product_id") or "").strip()
    if not product_id:
        raise PlannerHintRequired(
            "V1 skill creator requires hint.product_id; free-text intent resolution is not enabled yet."
        )

    product = get_product_entry(product_id)
    if product is None:
        raise PlannerHintInvalid(f"unknown product_id: {product_id}")

    missing = list(product.missing_capabilities)
    risk_level = "low" if product.support_status in {"supported", "pilot"} and not missing else "medium"
    fallback_plan = None
    if product.support_status in {"planned", "missing"} or missing:
        fallback_plan = {
            "action": "manual_design_required",
            "reason": "product capability is not fully available in V1",
        }

    return SkillCreationPlan(
        user_intent=str(intent or "").strip(),
        recommendation=ProductRecommendation(
            product_id=product.product_id,
            review_type=product.review_type,
            method_type=product.method_type,
            domain_variant=product.domain_variant,
            runtime_adapter=product.runtime_adapter,
            confidence=1.0,
            rationale="hint-based draft; LLM-based intent resolution is not enabled yet",
            suggested_capability_bundle=product.capability_bundle(),
        ),
        confirmation_questions=[],
        unsupported_segments=[],
        risk_level=risk_level,
        missing_capabilities=missing,
        fallback_plan=fallback_plan,
    )


__all__ = ["dry_run_skill_plan"]
