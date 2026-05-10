from __future__ import annotations

from typing import Any, Callable, Optional

from app.services.skill_normalizer.product_registry import (
    PlannerHintInvalid,
    PlannerHintRequired,
    PlannerIntentUnresolved,
    ProductRecommendation,
    SkillCreationPlan,
)
from app.services.skill_normalizer.product_registry_v1 import get_product_entry


def _confirmation_questions_for_product(product_id: str) -> list[dict[str, Any]]:
    if product_id != "clinical_table_batch_review":
        return []
    return [
        {
            "id": "table_sheet_name",
            "required": True,
            "answer_type": "text",
            "question": "请确认处方表所在 sheet 名称。",
        },
        {
            "id": "table_column_mapping",
            "required": True,
            "answer_type": "column_mapping",
            "question": "请确认患者 ID、药品名称、剂量、频次和诊断列映射。",
        },
    ]


def dry_run_skill_plan(
    intent: str,
    hint: Optional[dict[str, Any]] = None,
    *,
    allow_llm_intent: bool = False,
    intent_resolver: Optional[Callable[[str], Any]] = None,
) -> SkillCreationPlan:
    """V1 planner path: explicit product hints by default; LLM routing only behind a caller gate."""
    product_id = str((hint or {}).get("product_id") or "").strip()
    confidence = 1.0
    rationale = "hint-based draft; LLM-based intent resolution is not enabled yet"
    unsupported_segments: list[dict[str, Any]] = []
    if not product_id:
        if not allow_llm_intent:
            raise PlannerHintRequired(
                "V1 skill creator requires hint.product_id; free-text intent resolution is not enabled yet."
            )
        if not str(intent or "").strip():
            raise PlannerIntentUnresolved("product intent is empty")
        if intent_resolver is None:
            from app.services.skill_normalizer.product_intent_resolver import resolve_product_intent

            intent_resolver = resolve_product_intent
        resolution = intent_resolver(str(intent or ""))
        product_id = str(resolution.product_id or "").strip()
        confidence = float(resolution.confidence)
        rationale = str(resolution.rationale or "llm-based product intent resolution").strip()
        unsupported_segments = [{"text": text} for text in resolution.unsupported_segments]
        if not product_id or confidence < 0.7:
            raise PlannerIntentUnresolved(
                "product intent could not be resolved with sufficient confidence",
                unsupported_segments=unsupported_segments,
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
            confidence=confidence,
            rationale=rationale,
            suggested_capability_bundle=product.capability_bundle(),
        ),
        confirmation_questions=_confirmation_questions_for_product(product.product_id),
        unsupported_segments=unsupported_segments,
        risk_level=risk_level,
        missing_capabilities=missing,
        fallback_plan=fallback_plan,
    )


__all__ = ["dry_run_skill_plan"]
