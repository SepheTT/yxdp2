"""LaunchContract inference for skill metadata.

Derives the frontend launch contract from skill/version fields.
See tasks/skill-types-implementation-plan.md (v7) D0/D9.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from app.services.clinical_method_bundle_service import (
    CLINICAL_EVENT_RUNTIME_ADAPTER,
    CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER,
)
from app.services.skill_config_service import infer_skill_scope

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Valid combinations (discriminated union):
#   job   -> review_detail | artifact_preview
#   chat  -> chat_session
#   workspace -> workspace_editor
# ---------------------------------------------------------------------------

_VALID_SURFACES = {
    "job": {"review_detail", "artifact_preview"},
    "chat": {"chat_session"},
    "workspace": {"workspace_editor"},
}

_DEFAULT_CONTRACT: dict[str, Any] = {
    "mode": "job",
    "entry_label": "开始分析",
    "result_surface": "review_detail",
    "supports_inline_edit": False,
    "export_formats": [],
    "history_mode": "runs",
}


def validate_launch_contract(contract: dict[str, Any]) -> dict[str, Any] | None:
    """Validate a launch contract dict.  Returns normalised contract or None if invalid."""
    mode = str(contract.get("mode", "")).strip()
    if mode not in _VALID_SURFACES:
        return None
    surface = str(contract.get("result_surface", "")).strip()
    if surface not in _VALID_SURFACES[mode]:
        return None
    return _normalise(contract, mode, surface)


def infer_launch_contract(
    *,
    skill: dict[str, Any],
    version: Optional[dict[str, Any]],
    reasoning_schema: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Infer launch_contract from skill + version fields.

    Priority:
    1. Explicit launch_contract stored on version (validated)
    2. Explicit default_launch_contract stored on skill (validated)
    3. Infer from runtime_mode / reasoning_schema
    4. Default: job + review_detail
    """
    from app.core.database import loads_json

    runtime_adapter = _resolve_runtime_adapter(skill, version)
    runner_scope = _resolve_runner_scope(skill, version)
    if runner_scope != "case":
        return _augment_resource_fields(_chat_contract(), runtime_adapter)

    # 1. Explicit contract on version
    if version:
        explicit = loads_json(version.get("launch_contract_json"), None)
        if isinstance(explicit, dict):
            validated = validate_launch_contract(explicit)
            if validated:
                return _augment_resource_fields(validated, runtime_adapter)
            logger.warning(
                "Skill %s has invalid explicit launch_contract, falling back to inference",
                skill.get("skill_id"),
            )

    # 2. Explicit default contract on skill
    explicit_default = loads_json(skill.get("default_launch_contract_json"), None)
    if isinstance(explicit_default, dict):
        validated = validate_launch_contract(explicit_default)
        if validated:
            return _augment_resource_fields(validated, runtime_adapter)
        logger.warning(
            "Skill %s has invalid default_launch_contract, falling back to inference",
            skill.get("skill_id"),
        )

    # 3. Infer from runtime_mode / runtime_adapter
    runtime_mode = ""
    if version:
        runtime_mode = str(version.get("runtime_mode") or "").strip()

    if runtime_mode == "chat":
        return _augment_resource_fields(_chat_contract(), runtime_adapter)

    if runtime_mode in ("artifact_editor", "deep_agent_workspace"):
        return _augment_resource_fields(_workspace_contract(), runtime_adapter)

    if runtime_adapter == CLINICAL_EVENT_RUNTIME_ADAPTER:
        return _augment_resource_fields(_job_contract(result_surface="artifact_preview"), runtime_adapter)

    if not runtime_mode:
        if runtime_adapter == "deep_agent":
            return _augment_resource_fields(_workspace_contract(), runtime_adapter)
        if runtime_adapter == "workflow":
            return _augment_resource_fields(_job_contract(result_surface="artifact_preview"), runtime_adapter)

    # 4. Infer from reasoning_schema
    if reasoning_schema is None and version:
        reasoning_schema = loads_json(version.get("reasoning_schema_json"), None)

    if _has_document_units(reasoning_schema):
        return _augment_resource_fields(_job_contract(result_surface="artifact_preview"), runtime_adapter)

    # 5. Default
    return _augment_resource_fields(_job_contract(result_surface="review_detail"), runtime_adapter)


def _has_document_units(reasoning_schema: Optional[dict[str, Any]]) -> bool:
    """Check if reasoning_schema has summary or education units."""
    if not isinstance(reasoning_schema, dict):
        return False
    units = reasoning_schema.get("reasoning_units")
    if not isinstance(units, list):
        return False
    return any(
        isinstance(u, dict) and u.get("unit_type") in ("summary", "education")
        for u in units
    )


def _resolve_runner_scope(skill: dict[str, Any], version: Optional[dict[str, Any]]) -> str:
    runtime_adapter = _resolve_runtime_adapter(skill, version).lower()
    domain_engine = str((skill or {}).get("domain_engine") or "").strip().lower()
    execution_profile = str((skill or {}).get("execution_profile") or "").strip().lower()

    if runtime_adapter == CLINICAL_EVENT_RUNTIME_ADAPTER:
        return "general"
    if runtime_adapter == CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        return "case"
    if runtime_adapter == "clinical_case" or domain_engine == "clinical":
        return "case"
    if runtime_adapter in {"prompt", "workflow", "deep_agent"} or domain_engine == "general":
        return "general"
    return infer_skill_scope((skill or {}).get("skill_scope"), execution_profile=execution_profile)


def _resolve_runtime_adapter(skill: dict[str, Any], version: Optional[dict[str, Any]]) -> str:
    return str((version or {}).get("runtime_adapter") or (skill or {}).get("runtime_adapter") or "").strip()


def _augment_resource_fields(contract: dict[str, Any], runtime_adapter: str) -> dict[str, Any]:
    """Step 0.5 resource flags only; full LaunchContract v2 routing stays in Step 1."""
    enriched = dict(contract)
    if runtime_adapter == CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        enriched.update(
            {
                "needs_kb_docs": True,
                "needs_rule_assets": True,
                "generates_rule_assets": False,
                "uses_legacy_rule_reasoner": False,
            }
        )
        return enriched
    enriched.setdefault("needs_kb_docs", False)
    enriched.setdefault("needs_rule_assets", False)
    enriched.setdefault("generates_rule_assets", False)
    enriched.setdefault("uses_legacy_rule_reasoner", True)
    return enriched


# ---------------------------------------------------------------------------
# Contract builders
# ---------------------------------------------------------------------------

def _job_contract(result_surface: str = "review_detail") -> dict[str, Any]:
    return {
        "mode": "job",
        "entry_label": "开始分析",
        "result_surface": result_surface,
        "supports_inline_edit": False,
        "export_formats": [],
        "history_mode": "runs",
    }


def _chat_contract() -> dict[str, Any]:
    return {
        "mode": "chat",
        "entry_label": "开始对话",
        "result_surface": "chat_session",
        "supports_inline_edit": False,
        "export_formats": [],
        "history_mode": "session",
    }


def _workspace_contract() -> dict[str, Any]:
    return {
        "mode": "workspace",
        "entry_label": "打开工作台",
        "result_surface": "workspace_editor",
        "supports_inline_edit": True,
        "export_formats": [],
        "history_mode": "session",
    }


def _normalise(raw: dict[str, Any], mode: str, surface: str) -> dict[str, Any]:
    """Normalise a raw contract dict to canonical shape."""
    history = "session" if mode in ("chat", "workspace") else "runs"
    inline_edit = mode == "workspace"
    return {
        "mode": mode,
        "entry_label": str(raw.get("entry_label") or _default_label(mode)),
        "result_surface": surface,
        "supports_inline_edit": bool(raw.get("supports_inline_edit", inline_edit)),
        "export_formats": list(raw.get("export_formats") or []),
        "history_mode": history,
    }


def _default_label(mode: str) -> str:
    return {"job": "开始分析", "chat": "开始对话", "workspace": "打开工作台"}.get(mode, "开始")
