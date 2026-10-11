from __future__ import annotations

from typing import Any


ALLOWED_SKILL_SCOPES = {"case", "general"}
ALLOWED_CASE_VIEWS = {"patient_facts", "clinical_typing", "missing_critical_info"}
ALLOWED_DERIVED_VIEWS = {
    "medication_timeline_draft",
    "risk_event_draft",
    "clinical_phase_draft",
}


def _dedupe_string_list(values: Any) -> list[str]:
    if not isinstance(values, list):
        return []
    merged: list[str] = []
    seen: set[str] = set()
    for item in values:
        value = str(item or "").strip()
        if not value or value in seen:
            continue
        seen.add(value)
        merged.append(value)
    return merged


def infer_skill_scope(
    raw_scope: Any,
    *,
    execution_profile: str = "",
    strict: bool = False,
) -> str:
    scope = str(raw_scope or "").strip().lower()
    if scope in ALLOWED_SKILL_SCOPES:
        return scope

    if strict and scope:
        raise ValueError("skill_scope must be case or general")

    if str(execution_profile or "").strip() == "general_flexible":
        return "general"
    return "case"


def normalize_capability_type(raw_value: Any) -> str | None:
    value = str(raw_value or "").strip()
    return value[:120] if value else None


def normalize_optional_json_object(raw_value: Any, *, field_name: str) -> dict[str, Any] | None:
    if raw_value is None:
        return None
    if not isinstance(raw_value, dict):
        raise ValueError(f"{field_name} must be an object")
    return raw_value


def _launch_contract_run_contract_defaults(
    launch_contract: dict[str, Any],
    *,
    normalized_scope: str,
) -> dict[str, bool]:
    accepts = launch_contract.get("accepts_file_types")
    accepts_file_types = accepts if isinstance(accepts, list) else []
    runner_scope = str(launch_contract.get("runner_scope") or "").strip().lower()
    launch_needs_case = runner_scope == "case" or normalized_scope == "case"
    return {
        "needs_case": launch_needs_case,
        "supports_case_upload": launch_needs_case and (
            bool(accepts_file_types) or bool(launch_contract.get("requires_upload"))
        ),
        "needs_data_source": bool(launch_contract.get("needs_data_source", False)),
        "needs_kb_selector": bool(launch_contract.get("needs_kb_docs", False)),
        "needs_rule_selector": bool(launch_contract.get("needs_rule_assets", False)),
    }


def normalize_skill_config(
    skill_scope: str,
    raw_config: Any,
    *,
    strict: bool = False,
) -> dict[str, Any]:
    normalized_scope = infer_skill_scope(skill_scope, strict=strict)
    data = raw_config if isinstance(raw_config, dict) else {}
    if strict and raw_config not in (None, {}) and not isinstance(raw_config, dict):
        raise ValueError("skill_config must be an object")

    from app.services.evidence_floor_service import validate_evidence_config
    validate_evidence_config(data)
    if "local_rules" in data and "packet_execution" not in data:
        from app.services.skill_rule_basis_service import validate_rule_shape
        validate_rule_shape(data["local_rules"])

    required_case_views = _dedupe_string_list(data.get("required_case_views"))
    invalid_case_views = [item for item in required_case_views if item not in ALLOWED_CASE_VIEWS]
    if strict and invalid_case_views:
        raise ValueError(f"unsupported required_case_views: {invalid_case_views}")
    required_case_views = [item for item in required_case_views if item in ALLOWED_CASE_VIEWS]
    if normalized_scope != "case":
        required_case_views = []

    required_assets = _dedupe_string_list(data.get("required_assets"))
    clinical_domains = _dedupe_string_list(data.get("clinical_domains"))

    launch_contract = data.get("launch_contract") if isinstance(data.get("launch_contract"), dict) else {}
    raw_run_contract = data.get("run_contract") if isinstance(data.get("run_contract"), dict) else {}
    run_contract = {
        "needs_case": normalized_scope == "case",
        "supports_case_upload": normalized_scope == "case",
        "needs_data_source": False,
        "needs_kb_selector": False,
        "needs_rule_selector": False,
    }
    if launch_contract:
        run_contract.update(
            _launch_contract_run_contract_defaults(
                launch_contract,
                normalized_scope=normalized_scope,
            )
        )
    for key in (
        "needs_case",
        "supports_case_upload",
        "needs_data_source",
        "needs_kb_selector",
        "needs_rule_selector",
    ):
        if key in raw_run_contract:
            run_contract[key] = bool(raw_run_contract.get(key))

    if normalized_scope == "general":
        run_contract["needs_case"] = False
        run_contract["supports_case_upload"] = False
    else:
        run_contract["needs_case"] = True

    raw_derived = data.get("derived_views") if isinstance(data.get("derived_views"), dict) else {}
    optional_views = _dedupe_string_list(raw_derived.get("optional_views"))
    invalid_derived_views = [item for item in optional_views if item not in ALLOWED_DERIVED_VIEWS]
    if strict and invalid_derived_views:
        raise ValueError(f"unsupported derived_views.optional_views: {invalid_derived_views}")
    optional_views = [item for item in optional_views if item in ALLOWED_DERIVED_VIEWS]
    required_local_views = _dedupe_string_list(raw_derived.get("required_local_views"))
    invalid_required_local_views = [item for item in required_local_views if item not in ALLOWED_DERIVED_VIEWS]
    if strict and invalid_required_local_views:
        raise ValueError(f"unsupported derived_views.required_local_views: {invalid_required_local_views}")
    required_local_views = [item for item in required_local_views if item in ALLOWED_DERIVED_VIEWS]
    derived_views = {
        "enabled": bool(raw_derived.get("enabled", False)),
        "optional_views": optional_views,
        "required_local_views": required_local_views,
        "persistence": "run_local",
    }

    raw_evidence_policy = data.get("evidence_policy") if isinstance(data.get("evidence_policy"), dict) else {}
    evidence_policy = {
        "priority": _dedupe_string_list(raw_evidence_policy.get("priority")),
    }

    raw_ui_manifest = data.get("ui_manifest") if isinstance(data.get("ui_manifest"), dict) else {}
    ui_manifest = {
        "display_name": str(raw_ui_manifest.get("display_name") or "").strip(),
        "short_description": str(raw_ui_manifest.get("short_description") or "").strip(),
        "badges": _dedupe_string_list(raw_ui_manifest.get("badges")),
        "empty_state_hint": str(raw_ui_manifest.get("empty_state_hint") or "").strip(),
    }

    # Managed external operations are a controlled field, not free passthrough:
    # only deduplicated {connection_id, operation_id} references survive. Live
    # existence / status / readiness is resolved separately against the single
    # connection owner at create, test, publish and run time.
    from app.services.managed_external_connection_service import (
        ManagedConnectionError,
        normalize_external_operation_bindings,
    )

    try:
        external_operations = normalize_external_operation_bindings(data.get("external_operations"))
    except ManagedConnectionError as exc:
        if strict:
            raise ValueError(f"{exc.code}: {exc.message}") from exc
        external_operations = []

    passthrough = {
        key: value
        for key, value in data.items()
        if key
        not in {
            "skill_scope",
            "capability_type",
            "clinical_domains",
            "required_case_views",
            "required_assets",
            "run_contract",
            "derived_views",
            "evidence_policy",
            "ui_manifest",
            "launch_contract",
            "external_operations",
        }
    }

    return {
        **passthrough,
        "external_operations": external_operations,
        "launch_contract": dict(launch_contract) if launch_contract else {},
        "clinical_domains": clinical_domains,
        "required_case_views": required_case_views,
        "required_assets": required_assets,
        "run_contract": run_contract,
        "derived_views": derived_views,
        "evidence_policy": evidence_policy,
        "ui_manifest": ui_manifest,
    }
