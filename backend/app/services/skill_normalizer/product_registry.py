from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal, Optional

from app.services.skill_normalizer.registry import get_registry_entry

ProductSupportStatus = Literal["supported", "pilot", "planned", "missing"]


@dataclass(frozen=True)
class ProductEntry:
    product_id: str
    title: str
    description: str
    review_type: str
    method_type: str
    domain_variant: Optional[str]
    runtime_adapter: str
    skill_scope: Literal["case", "general"]
    execution_profile: str
    facts_contract_preset: Optional[str] = None
    section_schema_preset: Optional[str] = None
    report_template_preset: Optional[str] = None
    accepts_file_types: tuple[str, ...] = ()
    needs_kb_docs: bool = False
    needs_rule_assets: bool = False
    generates_rule_assets: bool = False
    uses_legacy_rule_reasoner: bool = True
    needs_case_pdf: bool = True
    support_status: ProductSupportStatus = "planned"
    pilot_signoff_required: bool = False
    enabled_feature_flag: Optional[str] = None
    canonical_creation_url: str = "/skill-studio/ai-create"
    canonical_maintenance_url_template: str = "/skills/{skill_id}"
    canonical_package_id: Optional[str] = None
    canonical_package_path: Optional[str] = None
    missing_capabilities: tuple[str, ...] = ()
    registry_version: int = 1
    last_verified_at: Optional[str] = None
    owner: Optional[str] = None

    def assert_three_axis_consistent(self) -> None:
        entry = get_registry_entry(self.review_type)
        if entry is None:
            raise ValueError(f"review_type {self.review_type!r} not in method registry")
        if entry.method_type != self.method_type:
            raise ValueError(
                f"method_type drift for {self.product_id}: registry={entry.method_type!r}, "
                f"product={self.method_type!r}"
            )
        if (entry.domain_variant or None) != (self.domain_variant or None):
            raise ValueError(
                f"domain_variant drift for {self.product_id}: registry={entry.domain_variant!r}, "
                f"product={self.domain_variant!r}"
            )

    def capability_bundle(self) -> dict[str, Any]:
        return {
            "facts_contract_preset": self.facts_contract_preset,
            "section_schema_preset": self.section_schema_preset,
            "report_template_preset": self.report_template_preset,
            "accepts_file_types": list(self.accepts_file_types),
            "needs_kb_docs": self.needs_kb_docs,
            "needs_rule_assets": self.needs_rule_assets,
            "generates_rule_assets": self.generates_rule_assets,
            "uses_legacy_rule_reasoner": self.uses_legacy_rule_reasoner,
            "needs_case_pdf": self.needs_case_pdf,
        }

    def payload(self, *, feature_flags: Optional[dict[str, bool]] = None) -> dict[str, Any]:
        flags = feature_flags or {}
        flag_enabled = True
        if self.enabled_feature_flag:
            flag_enabled = bool(flags.get(self.enabled_feature_flag, False))

        missing = list(self.missing_capabilities)
        if self.enabled_feature_flag and not flag_enabled:
            missing.append(f"feature_flag_disabled:{self.enabled_feature_flag}")

        available = self.support_status in {"supported", "pilot"} and not missing
        return {
            "product_id": self.product_id,
            "title": self.title,
            "description": self.description,
            "review_type": self.review_type,
            "method_type": self.method_type,
            "domain_variant": self.domain_variant,
            "runtime_adapter": self.runtime_adapter,
            "skill_scope": self.skill_scope,
            "execution_profile": self.execution_profile,
            "facts_contract_preset": self.facts_contract_preset,
            "section_schema_preset": self.section_schema_preset,
            "report_template_preset": self.report_template_preset,
            "accepts_file_types": list(self.accepts_file_types),
            "needs_kb_docs": self.needs_kb_docs,
            "needs_rule_assets": self.needs_rule_assets,
            "generates_rule_assets": self.generates_rule_assets,
            "uses_legacy_rule_reasoner": self.uses_legacy_rule_reasoner,
            "needs_case_pdf": self.needs_case_pdf,
            "support_status": self.support_status,
            "pilot_signoff_required": self.pilot_signoff_required,
            "canonical_creation_url": self.canonical_creation_url,
            "missing_capabilities": missing,
            "available": available,
            "coming_soon": self.support_status in {"planned", "missing"} or bool(missing),
            "capability_bundle": self.capability_bundle(),
        }


@dataclass(frozen=True)
class ProductRecommendation:
    product_id: str
    review_type: str
    method_type: str
    domain_variant: Optional[str]
    runtime_adapter: str
    confidence: float
    rationale: str
    suggested_capability_bundle: dict[str, Any]


@dataclass(frozen=True)
class SkillCreationPlan:
    user_intent: str
    recommendation: ProductRecommendation
    confirmation_questions: list[dict[str, Any]] = field(default_factory=list)
    unsupported_segments: list[dict[str, Any]] = field(default_factory=list)
    risk_level: Literal["low", "medium", "high"] = "low"
    missing_capabilities: list[str] = field(default_factory=list)
    fallback_plan: Optional[dict[str, Any]] = None
    plan_schema_version: str = "v1"

    def payload(self) -> dict[str, Any]:
        data = asdict(self)
        return data


class PlannerHintRequired(ValueError):
    pass


class PlannerHintInvalid(ValueError):
    pass


class PlannerIntentUnresolved(ValueError):
    def __init__(self, message: str, *, unsupported_segments: Optional[list[dict[str, Any]]] = None) -> None:
        super().__init__(message)
        self.unsupported_segments = list(unsupported_segments or [])


def product_flags_from_settings(settings: Any) -> dict[str, bool]:
    return {
        "FEATURE_CLINICAL_TABLE_BATCH": bool(getattr(settings, "feature_clinical_table_batch", False)),
    }


__all__ = [
    "PlannerHintInvalid",
    "PlannerHintRequired",
    "PlannerIntentUnresolved",
    "ProductEntry",
    "ProductRecommendation",
    "ProductSupportStatus",
    "SkillCreationPlan",
    "product_flags_from_settings",
]
