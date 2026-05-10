from __future__ import annotations

from typing import Any, Callable, Optional

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.core.config import get_settings
from app.llm.client import get_llm_client
from app.services.skill_normalizer.product_registry import product_flags_from_settings
from app.services.skill_normalizer.product_registry_v1 import list_product_entries


class ProductIntentResolution(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: Optional[str] = None
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    rationale: str = ""
    unsupported_segments: list[str] = Field(default_factory=list)

    @field_validator("product_id", mode="before")
    @classmethod
    def _clean_product_id(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    @field_validator("rationale", mode="before")
    @classmethod
    def _clean_rationale(cls, value: Any) -> str:
        if value is None:
            return ""
        return str(value).strip()

    @field_validator("unsupported_segments", mode="before")
    @classmethod
    def _clean_segments(cls, value: Any) -> list[str]:
        if value is None:
            return []
        raw_items = value if isinstance(value, list) else [value]
        cleaned: list[str] = []
        for item in raw_items:
            text = str(item).strip()
            if text and text not in cleaned:
                cleaned.append(text)
        return cleaned


def _product_catalog() -> list[dict[str, Any]]:
    catalog: list[dict[str, Any]] = []
    feature_flags = product_flags_from_settings(get_settings())
    for entry in list_product_entries():
        payload = entry.payload(feature_flags=feature_flags)
        if not payload.get("available"):
            continue
        catalog.append(
            {
                "product_id": entry.product_id,
                "title": entry.title,
                "description": entry.description,
                "review_type": entry.review_type,
                "method_type": entry.method_type,
                "domain_variant": entry.domain_variant,
                "runtime_adapter": entry.runtime_adapter,
                "accepts_file_types": list(entry.accepts_file_types),
                "support_status": entry.support_status,
            }
        )
    return catalog


def _unresolved(
    rationale: str,
    *,
    unsupported_segments: Optional[list[str]] = None,
) -> ProductIntentResolution:
    return ProductIntentResolution(
        product_id=None,
        confidence=0.0,
        rationale=rationale,
        unsupported_segments=list(unsupported_segments or []),
    )


def _coerce_resolution(raw: Any, *, allowed_product_ids: set[str]) -> ProductIntentResolution:
    try:
        if isinstance(raw, ProductIntentResolution):
            resolution = raw
        else:
            if isinstance(raw, BaseModel):
                raw = raw.model_dump()
            resolution = ProductIntentResolution.model_validate(raw)
    except (TypeError, ValueError, ValidationError):
        return _unresolved("resolver returned an invalid schema")

    if resolution.product_id and resolution.product_id not in allowed_product_ids:
        return _unresolved(
            "resolver returned a product outside the allowed catalog",
            unsupported_segments=list(resolution.unsupported_segments),
        )
    return resolution


def resolve_product_intent(
    intent: str,
    *,
    llm_invoke: Optional[Callable[..., Any]] = None,
) -> ProductIntentResolution:
    text = str(intent or "").strip()
    catalog = _product_catalog()
    context = {
        "user_intent": text,
        "allowed_products": catalog,
    }
    if llm_invoke is None:
        raw, _meta = get_llm_client().call_structured(
            task_name="skill_platform_product_intent_resolution",
            context=context,
            output_model=ProductIntentResolution,
            deterministic=True,
        )
    else:
        raw = llm_invoke(
            task_name="skill_platform_product_intent_resolution",
            context=context,
            output_model=ProductIntentResolution,
        )
        if isinstance(raw, tuple):
            raw = raw[0]
    allowed_product_ids = {str(item.get("product_id") or "") for item in catalog if item.get("product_id")}
    return _coerce_resolution(raw, allowed_product_ids=allowed_product_ids)


__all__ = ["ProductIntentResolution", "resolve_product_intent"]
