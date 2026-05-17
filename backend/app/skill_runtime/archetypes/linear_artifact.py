from __future__ import annotations

import copy
from typing import Any


BUILDER_VERSION = "archetype_v1"
LINEAR_ARTIFACT_ARCHETYPE = "linear_artifact"

_SUPPORTED_TEMPLATE_PARAMETER_KEYS = {
    "specialty_focus",
    "attention_points",
    "allow_section_toggle",
}

SPECIALTY_FOCUS_LABELS = {
    "general_inpatient_pharmacy": "住院药学（通用）",
    "neurology": "神经内科/卒中",
    "cardiology": "心血管",
    "gastroenterology": "消化/肝胆",
    "icu": "重症医学",
}


def normalize_template_parameters(raw: Any | None) -> dict[str, Any]:
    """Normalize Phase 1 linear_artifact template parameters.

    The first version deliberately keeps parameters as prompt/layout hints:
    they do not mutate the saved section schema and they do not bypass the
    artifact sections contract.
    """
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("template_parameters_must_be_object")
    unsupported = sorted(set(raw) - _SUPPORTED_TEMPLATE_PARAMETER_KEYS)
    if unsupported:
        raise ValueError(f"unsupported_template_parameter:{','.join(unsupported)}")

    normalized: dict[str, Any] = {}
    specialty = str(raw.get("specialty_focus") or "").strip()
    if specialty:
        normalized["specialty_focus"] = specialty[:120]

    attention_points: list[str] = []
    raw_points = raw.get("attention_points")
    if isinstance(raw_points, list):
        for item in raw_points:
            value = str(item or "").strip()
            if value and value not in attention_points:
                attention_points.append(value[:80])
    elif isinstance(raw_points, str):
        for item in raw_points.replace("，", ",").split(","):
            value = item.strip()
            if value and value not in attention_points:
                attention_points.append(value[:80])
    elif raw_points is not None:
        raise ValueError("template_parameters.attention_points_must_be_list")
    if attention_points:
        normalized["attention_points"] = attention_points[:12]

    if "allow_section_toggle" in raw:
        normalized["allow_section_toggle"] = bool(raw.get("allow_section_toggle"))

    return normalized


def build_linear_artifact_authoring_bundle(
    *,
    blueprint: dict[str, Any],
    template_parameters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the persisted Phase 1 authoring bundle from a template blueprint."""
    params = normalize_template_parameters(template_parameters)
    artifact_kind = str(blueprint.get("artifact_kind") or "").strip()
    version = int(blueprint.get("blueprint_version") or 1)
    return {
        "builder_version": BUILDER_VERSION,
        "archetype": LINEAR_ARTIFACT_ARCHETYPE,
        "archetype_version": version,
        "artifact_kind": artifact_kind,
        "title": str(blueprint.get("title") or artifact_kind or "Artifact"),
        "description": str(blueprint.get("description") or ""),
        "input_contract": {
            "required_sources": ["case_pdf"],
            "optional_sources": ["input_assets"],
        },
        "archetype_config": {
            "template_parameters": params,
            "sections": copy.deepcopy(blueprint.get("sections") or []),
        },
        "source_template": {
            "blueprint_id": str(blueprint.get("blueprint_id") or artifact_kind),
            "blueprint_version": version,
        },
        "local_extensions": [],
        "renderer_hint": {"format": "markdown"},
        "minimum_structure_checks": ["json_valid", "required_sections_present"],
    }


def is_linear_artifact_bundle(bundle: Any) -> bool:
    if not isinstance(bundle, dict):
        return False
    return (
        str(bundle.get("builder_version") or "").strip() == BUILDER_VERSION
        and str(bundle.get("archetype") or "").strip() == LINEAR_ARTIFACT_ARCHETYPE
    )


def _specialty_focus_hint(value: str) -> str:
    label = SPECIALTY_FOCUS_LABELS.get(value)
    if label:
        return f"{label}（{value}）"
    return value


def compile_linear_artifact_blueprint(bundle: dict[str, Any]) -> dict[str, Any]:
    """Compile a Phase 1 linear_artifact bundle into the V0 blueprint shape."""
    if not is_linear_artifact_bundle(bundle):
        raise ValueError("linear_artifact_bundle_required")
    config = bundle.get("archetype_config")
    if not isinstance(config, dict):
        raise ValueError("linear_artifact_config_missing")
    raw_sections = config.get("sections")
    if not isinstance(raw_sections, list) or not raw_sections:
        raise ValueError("linear_artifact_sections_missing")
    params = normalize_template_parameters(config.get("template_parameters"))
    sections = copy.deepcopy(raw_sections)
    attention_points = params.get("attention_points")
    specialty_focus = str(params.get("specialty_focus") or "").strip()
    hints: list[str] = []
    if attention_points:
        hints.append("重点关注：" + "、".join(str(item) for item in attention_points))
    if specialty_focus:
        hints.append(f"场景侧重：{_specialty_focus_hint(specialty_focus)}")
    if hints:
        hint_text = "；".join(hints)
        for section in sections:
            if not isinstance(section, dict):
                continue
            existing = str(section.get("instructions") or "").strip()
            section["instructions"] = f"{existing}；{hint_text}" if existing else hint_text
    source_template = bundle.get("source_template") if isinstance(bundle.get("source_template"), dict) else {}
    artifact_kind = str(bundle.get("artifact_kind") or "").strip()
    version = int(bundle.get("archetype_version") or source_template.get("blueprint_version") or 1)
    return {
        "blueprint_id": str(source_template.get("blueprint_id") or artifact_kind),
        "blueprint_version": version,
        "artifact_kind": artifact_kind,
        "title": str(bundle.get("title") or artifact_kind or "Artifact"),
        "description": str(bundle.get("description") or ""),
        "sections": sections,
        "generation_strategy": "linear_artifact_default_llm",
        "builder_version": BUILDER_VERSION,
        "archetype": LINEAR_ARTIFACT_ARCHETYPE,
        "archetype_version": version,
        "template_parameters": params,
    }
