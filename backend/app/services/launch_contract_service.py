"""LaunchContract inference for skill metadata.

Derives the frontend launch contract from skill/version fields.
See tasks/skill-types-implementation-plan.md (v7) D0/D9.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from app.services.clinical_method_bundle_service import (
    CLINICAL_EVENT_RUNTIME_ADAPTER,
    CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER,
    CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER,
)
from app.services.skill_config_service import infer_skill_scope

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Valid combinations (discriminated union):
#   job   -> review_detail | artifact_preview | table_batch_report
#   chat  -> chat_session
#   workspace -> workspace_editor
# ---------------------------------------------------------------------------

_VALID_SURFACES = {
    "job": {"review_detail", "artifact_preview", "table_batch_report"},
    "chat": {"chat_session"},
    "workspace": {"workspace_editor"},
}
_VALID_RUNNER_SCOPES = {"case", "general"}
_TABLE_BATCH_FILE_TYPES = ["xlsx", "xls", "csv"]
_CASE_PDF_FILE_TYPES = ["pdf"]
_DEFAULT_MAX_FILES_PER_RUN = 1
_DEFAULT_MAX_FILE_SIZE_MB = 50

_DEFAULT_CONTRACT: dict[str, Any] = {
    "contract_schema_version": "v2",
    "mode": "job",
    "entry_label": "开始分析",
    "result_surface": "review_detail",
    "supports_inline_edit": False,
    "export_formats": [],
    "history_mode": "runs",
    "runner_scope": "case",
    "accepts_file_types": _CASE_PDF_FILE_TYPES,
    "requires_upload": True,
    "max_files_per_run": _DEFAULT_MAX_FILES_PER_RUN,
    "max_file_size_mb": _DEFAULT_MAX_FILE_SIZE_MB,
    "needs_kb_docs": False,
    "needs_rule_assets": False,
    "generates_rule_assets": False,
    "uses_legacy_rule_reasoner": True,
    "needs_case_pdf": True,
}


def validate_launch_contract(contract: dict[str, Any]) -> dict[str, Any] | None:
    """Validate a launch contract dict.  Returns normalised contract or None if invalid."""
    if not isinstance(contract, dict):
        return None
    mode = str(contract.get("mode", "")).strip()
    if mode not in _VALID_SURFACES:
        return None
    surface = str(contract.get("result_surface", "")).strip()
    if surface not in _VALID_SURFACES[mode]:
        return None
    normalised = _normalise(contract, mode, surface)
    return normalised or None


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

    # 1. Explicit contract on version
    if version:
        explicit = loads_json(version.get("launch_contract_json"), None)
        if isinstance(explicit, dict):
            validated = validate_launch_contract(explicit)
            if validated:
                if _should_honor_explicit_contract(explicit, validated, runner_scope):
                    return _enrich_v2_fields(
                        validated,
                        skill=skill,
                        version=version,
                        runtime_adapter=runtime_adapter,
                        runner_scope=runner_scope,
                        reasoning_schema=reasoning_schema,
                    )
            else:
                logger.warning(
                    "Skill %s has invalid explicit launch_contract, falling back to inference",
                    skill.get("skill_id"),
                )

    # 2. Explicit default contract on skill
    explicit_default = loads_json(skill.get("default_launch_contract_json"), None)
    if isinstance(explicit_default, dict):
        validated = validate_launch_contract(explicit_default)
        if validated:
            if _should_honor_explicit_contract(explicit_default, validated, runner_scope):
                return _enrich_v2_fields(
                    validated,
                    skill=skill,
                    version=version,
                    runtime_adapter=runtime_adapter,
                    runner_scope=runner_scope,
                    reasoning_schema=reasoning_schema,
                )
        else:
            logger.warning(
                "Skill %s has invalid default_launch_contract, falling back to inference",
                skill.get("skill_id"),
            )

    if runner_scope != "case":
        return _enrich_v2_fields(
            _chat_contract(),
            skill=skill,
            version=version,
            runtime_adapter=runtime_adapter,
            runner_scope=runner_scope,
            reasoning_schema=reasoning_schema,
        )

    # 3. Infer from runtime_mode / runtime_adapter
    runtime_mode = ""
    if version:
        runtime_mode = str(version.get("runtime_mode") or "").strip()

    if runtime_mode == "chat":
        return _enrich_v2_fields(
            _chat_contract(),
            skill=skill,
            version=version,
            runtime_adapter=runtime_adapter,
            runner_scope="general",
            reasoning_schema=reasoning_schema,
        )

    if runtime_mode in ("artifact_editor", "deep_agent_workspace"):
        return _enrich_v2_fields(
            _workspace_contract(),
            skill=skill,
            version=version,
            runtime_adapter=runtime_adapter,
            runner_scope=runner_scope,
            reasoning_schema=reasoning_schema,
        )

    if runtime_adapter == CLINICAL_EVENT_RUNTIME_ADAPTER:
        return _enrich_v2_fields(
            _job_contract(result_surface="artifact_preview"),
            skill=skill,
            version=version,
            runtime_adapter=runtime_adapter,
            runner_scope="general",
            reasoning_schema=reasoning_schema,
        )

    if not runtime_mode:
        if runtime_adapter == "deep_agent":
            return _enrich_v2_fields(
                _workspace_contract(),
                skill=skill,
                version=version,
                runtime_adapter=runtime_adapter,
                runner_scope=runner_scope,
                reasoning_schema=reasoning_schema,
            )
        if runtime_adapter == "workflow":
            return _enrich_v2_fields(
                _job_contract(result_surface="artifact_preview"),
                skill=skill,
                version=version,
                runtime_adapter=runtime_adapter,
                runner_scope=runner_scope,
                reasoning_schema=reasoning_schema,
            )

    # 4. Infer from reasoning_schema
    if reasoning_schema is None and version:
        reasoning_schema = loads_json(version.get("reasoning_schema_json"), None)

    if _has_document_units(reasoning_schema):
        return _enrich_v2_fields(
            _job_contract(result_surface="artifact_preview"),
            skill=skill,
            version=version,
            runtime_adapter=runtime_adapter,
            runner_scope=runner_scope,
            reasoning_schema=reasoning_schema,
        )

    # 5. Default
    return _enrich_v2_fields(
        _job_contract(result_surface="review_detail"),
        skill=skill,
        version=version,
        runtime_adapter=runtime_adapter,
        runner_scope=runner_scope,
        reasoning_schema=reasoning_schema,
    )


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


def _should_honor_explicit_contract(
    raw: dict[str, Any],
    validated: dict[str, Any],
    runner_scope: str,
) -> bool:
    """Keep general skills chat-first unless they intentionally declare file/job IO.

    Older general skills may have inherited generic job launch_contract rows. Those
    should not silently move from chat to the run form. A contract that explicitly
    opts into general runner scope, upload requirements, or accepted file types is
    treated as intentional and honored.
    """
    if runner_scope == "case":
        return True
    if validated.get("mode") == "chat":
        return True
    raw_runner_scope = str(raw.get("runner_scope") or "").strip().lower()
    if raw_runner_scope == "general":
        return True
    if "accepts_file_types" in raw or "requires_upload" in raw or "input_mode" in raw:
        return True
    return False


def _resolve_runner_scope(skill: dict[str, Any], version: Optional[dict[str, Any]]) -> str:
    runtime_adapter = _resolve_runtime_adapter(skill, version).lower()
    domain_engine = str((skill or {}).get("domain_engine") or "").strip().lower()
    execution_profile = str((skill or {}).get("execution_profile") or "").strip().lower()

    if runtime_adapter == CLINICAL_EVENT_RUNTIME_ADAPTER:
        return "general"
    if runtime_adapter == CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        return "case"
    if runtime_adapter == CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER:
        return "case"
    if runtime_adapter == "clinical_case" or domain_engine == "clinical":
        return "case"
    if runtime_adapter in {"prompt", "workflow", "deep_agent"} or domain_engine == "general":
        return "general"
    return infer_skill_scope((skill or {}).get("skill_scope"), execution_profile=execution_profile)


def _resolve_runtime_adapter(skill: dict[str, Any], version: Optional[dict[str, Any]]) -> str:
    return str((version or {}).get("runtime_adapter") or (skill or {}).get("runtime_adapter") or "").strip()


def _enrich_v2_fields(
    contract: dict[str, Any],
    *,
    skill: dict[str, Any],
    version: Optional[dict[str, Any]],
    runtime_adapter: str,
    runner_scope: str,
    reasoning_schema: Optional[dict[str, Any]],
) -> dict[str, Any]:
    enriched = dict(contract)
    runner_scope = runner_scope if runner_scope in _VALID_RUNNER_SCOPES else str(enriched.get("runner_scope") or "case")
    if runner_scope not in _VALID_RUNNER_SCOPES:
        runner_scope = "case"

    if runtime_adapter == CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        enriched.update(
            {
                "contract_schema_version": "v2",
                "runner_scope": "case",
                "result_surface": "table_batch_report",
                "accepts_file_types": list(_TABLE_BATCH_FILE_TYPES),
                "requires_upload": True,
                "max_files_per_run": _DEFAULT_MAX_FILES_PER_RUN,
                "max_file_size_mb": _DEFAULT_MAX_FILE_SIZE_MB,
                "needs_kb_docs": True,
                "needs_rule_assets": True,
                "generates_rule_assets": False,
                "uses_legacy_rule_reasoner": False,
                "needs_case_pdf": False,
            }
        )
        return enriched

    if runtime_adapter == CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER:
        enriched.update(
            {
                "contract_schema_version": "v2",
                "runner_scope": "case",
                "result_surface": "table_batch_report",
                "accepts_file_types": [],
                "requires_upload": False,
                "max_files_per_run": _DEFAULT_MAX_FILES_PER_RUN,
                "max_file_size_mb": _DEFAULT_MAX_FILE_SIZE_MB,
                "needs_kb_docs": True,
                "needs_rule_assets": True,
                "generates_rule_assets": False,
                "uses_legacy_rule_reasoner": False,
                "needs_case_pdf": False,
                "input_mode": "json_text",
                "inline_input_key": "prescription_json",
            }
        )
        return enriched

    if enriched.get("result_surface") == "table_batch_report":
        logger.warning(
            "Skill %s declares table_batch_report on runtime_adapter=%s; downgrading to review_detail",
            skill.get("skill_id"),
            runtime_adapter,
        )
        enriched["result_surface"] = "review_detail"

    accepts = _normalise_accepts(enriched.get("accepts_file_types"))
    if accepts is None:
        accepts = []
    if runner_scope == "case" and not accepts:
        accepts = list(_CASE_PDF_FILE_TYPES)
    if runner_scope == "general" and enriched.get("mode") == "chat":
        accepts = []

    enriched["contract_schema_version"] = "v2"
    enriched["runner_scope"] = runner_scope
    enriched["accepts_file_types"] = accepts
    enriched["requires_upload"] = bool(
        enriched.get("requires_upload", runner_scope == "case" and bool(accepts))
    )
    enriched["max_files_per_run"] = _positive_int(
        enriched.get("max_files_per_run"),
        default=_DEFAULT_MAX_FILES_PER_RUN,
    )
    enriched["max_file_size_mb"] = _positive_int(
        enriched.get("max_file_size_mb"),
        default=_DEFAULT_MAX_FILE_SIZE_MB,
    )
    enriched["needs_kb_docs"] = bool(enriched.get("needs_kb_docs", False))
    enriched["needs_rule_assets"] = bool(enriched.get("needs_rule_assets", False))
    enriched["generates_rule_assets"] = bool(enriched.get("generates_rule_assets", False))
    enriched["uses_legacy_rule_reasoner"] = bool(enriched.get("uses_legacy_rule_reasoner", False))
    enriched["needs_case_pdf"] = bool(enriched.get("needs_case_pdf", False))
    return enriched


# ---------------------------------------------------------------------------
# Contract builders
# ---------------------------------------------------------------------------

def _job_contract(result_surface: str = "review_detail") -> dict[str, Any]:
    return {
        "contract_schema_version": "v2",
        "mode": "job",
        "entry_label": "开始分析",
        "result_surface": result_surface,
        "supports_inline_edit": False,
        "export_formats": [],
        "history_mode": "runs",
        "runner_scope": "case",
        "accepts_file_types": list(_CASE_PDF_FILE_TYPES),
        "requires_upload": True,
        "max_files_per_run": _DEFAULT_MAX_FILES_PER_RUN,
        "max_file_size_mb": _DEFAULT_MAX_FILE_SIZE_MB,
        "needs_kb_docs": False,
        "needs_rule_assets": False,
        "generates_rule_assets": False,
        "uses_legacy_rule_reasoner": True,
        "needs_case_pdf": True,
    }


def _chat_contract() -> dict[str, Any]:
    return {
        "contract_schema_version": "v2",
        "mode": "chat",
        "entry_label": "开始对话",
        "result_surface": "chat_session",
        "supports_inline_edit": False,
        "export_formats": [],
        "history_mode": "session",
        "runner_scope": "general",
        "accepts_file_types": [],
        "requires_upload": False,
        "max_files_per_run": _DEFAULT_MAX_FILES_PER_RUN,
        "max_file_size_mb": _DEFAULT_MAX_FILE_SIZE_MB,
        "needs_kb_docs": False,
        "needs_rule_assets": False,
        "generates_rule_assets": False,
        "uses_legacy_rule_reasoner": False,
        "needs_case_pdf": False,
    }


def _workspace_contract() -> dict[str, Any]:
    return {
        "contract_schema_version": "v2",
        "mode": "workspace",
        "entry_label": "打开工作台",
        "result_surface": "workspace_editor",
        "supports_inline_edit": True,
        "export_formats": [],
        "history_mode": "session",
        "runner_scope": "case",
        "accepts_file_types": list(_CASE_PDF_FILE_TYPES),
        "requires_upload": True,
        "max_files_per_run": _DEFAULT_MAX_FILES_PER_RUN,
        "max_file_size_mb": _DEFAULT_MAX_FILE_SIZE_MB,
        "needs_kb_docs": False,
        "needs_rule_assets": False,
        "generates_rule_assets": False,
        "uses_legacy_rule_reasoner": False,
        "needs_case_pdf": True,
    }


def _normalise(raw: dict[str, Any], mode: str, surface: str) -> dict[str, Any]:
    """Normalise a raw contract dict to canonical shape."""
    accepts = _normalise_accepts(raw.get("accepts_file_types"))
    if accepts is None:
        return {}
    max_files = _positive_int(raw.get("max_files_per_run"), default=_DEFAULT_MAX_FILES_PER_RUN)
    max_file_size = _positive_int(raw.get("max_file_size_mb"), default=_DEFAULT_MAX_FILE_SIZE_MB)
    if max_files < 1 or max_file_size < 1:
        return {}
    history = "session" if mode in ("chat", "workspace") else "runs"
    inline_edit = mode == "workspace"
    runner_scope = str(raw.get("runner_scope") or ("general" if mode == "chat" else "case")).strip().lower()
    if runner_scope not in _VALID_RUNNER_SCOPES:
        return {}
    if not accepts and runner_scope == "case":
        accepts = list(_CASE_PDF_FILE_TYPES)
    if mode == "chat":
        accepts = []
    return {
        "contract_schema_version": "v2",
        "mode": mode,
        "entry_label": str(raw.get("entry_label") or _default_label(mode)),
        "result_surface": surface,
        "supports_inline_edit": bool(raw.get("supports_inline_edit", inline_edit)),
        "export_formats": list(raw.get("export_formats") or []),
        "history_mode": history,
        "runner_scope": runner_scope,
        "accepts_file_types": accepts,
        "requires_upload": bool(raw.get("requires_upload", runner_scope == "case" and bool(accepts))),
        "max_files_per_run": max_files,
        "max_file_size_mb": max_file_size,
        "needs_kb_docs": bool(raw.get("needs_kb_docs", False)),
        "needs_rule_assets": bool(raw.get("needs_rule_assets", False)),
        "generates_rule_assets": bool(raw.get("generates_rule_assets", False)),
        "uses_legacy_rule_reasoner": bool(raw.get("uses_legacy_rule_reasoner", runner_scope == "case")),
        "needs_case_pdf": bool(
            raw.get(
                "needs_case_pdf",
                runner_scope == "case" and "pdf" in accepts and not bool(set(accepts) & set(_TABLE_BATCH_FILE_TYPES)),
            )
        ),
    }


def _default_label(mode: str) -> str:
    return {"job": "开始分析", "chat": "开始对话", "workspace": "打开工作台"}.get(mode, "开始")


def _normalise_accepts(raw: Any) -> list[str] | None:
    if raw is None:
        return []
    if not isinstance(raw, list):
        return None
    values: list[str] = []
    seen: set[str] = set()
    for item in raw:
        value = str(item or "").strip().lower().lstrip(".")
        if not value or value in seen:
            continue
        seen.add(value)
        values.append(value)
    return values


def _positive_int(raw: Any, *, default: int) -> int:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return 0
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return 0
    return value if value > 0 else 0


validate_launch_contract_v2 = validate_launch_contract
