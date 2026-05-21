from __future__ import annotations

import copy
from typing import Any

from app.services.skill_authoring_service import resolve_skill_authoring_bundle

# Phase 5/6 runtime truth for clinical authoring.
# Current supported scopes:
# - clinical_case
# - clinical_event
# Other event-native expansions should build on this service instead of
# reintroducing direct legacy-field reads.

CLINICAL_METHOD_BUNDLE_TYPE = "clinical_method_bundle"
CLINICAL_METHOD_BUNDLE_VERSION = "clinical_case_v1"
CLINICAL_CASE_RUNTIME_ADAPTER = "clinical_case"
CLINICAL_EVENT_RUNTIME_ADAPTER = "clinical_event"
CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER = "clinical_table_batch"
CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER = "clinical_prescription_json"
DETERMINISTIC_HINT_BACKED_CHECKPOINT_SOURCES = {"shandong_checklist"}
HYBRID_DETERMINISTIC_HINT_POLICY = {
    "enabled": True,
    "hint_source": "document_field_hints",
    "fail_confidence_min": "high",
    "pass_confidence_min": "medium",
    "unresolved_action": "fallback_to_llm",
}
_DETERMINISTIC_HINT_POLICY_KEYS = frozenset(HYBRID_DETERMINISTIC_HINT_POLICY)
_DETERMINISTIC_HINT_POLICY_HINT_SOURCE = "document_field_hints"
_DETERMINISTIC_HINT_POLICY_UNRESOLVED_ACTION = "fallback_to_llm"
_DETERMINISTIC_HINT_POLICY_CONFIDENCES = {"low", "medium", "high"}
_LEGACY_DETERMINISTIC_EXECUTION_MODE = "hybrid_deterministic_first"
_LEGACY_DETERMINISTIC_SOURCE = "shandong_chart_qc_generated"


def _policy_warning(code: str, **payload: Any) -> dict[str, Any]:
    warning: dict[str, Any] = {"code": code}
    warning.update(payload)
    return warning


def _policy_audit_event(event: str, **payload: Any) -> dict[str, Any]:
    audit_event: dict[str, Any] = {"event": event}
    audit_event.update(payload)
    return audit_event


def _legacy_hybrid_deterministic_first(reasoning_schema: dict[str, Any] | None) -> bool:
    if not isinstance(reasoning_schema, dict):
        return False
    execution_mode = str(reasoning_schema.get("execution_mode") or "").strip()
    source = str(reasoning_schema.get("source") or "").strip()
    return execution_mode == _LEGACY_DETERMINISTIC_EXECUTION_MODE or source == _LEGACY_DETERMINISTIC_SOURCE


def _normalize_hint_confidence(
    value: Any,
    default: str,
    warnings: list[dict[str, Any]],
    *,
    field_name: str,
) -> str:
    if value is None:
        return default
    normalized = str(value or "").strip().lower()
    if normalized in _DETERMINISTIC_HINT_POLICY_CONFIDENCES:
        return normalized
    warnings.append(
        _policy_warning(
            "deterministic_hint_policy.confidence_invalid",
            field=field_name,
            raw_value=value,
            fallback=default,
        )
    )
    return default


def _normalize_hint_source(value: Any, warnings: list[dict[str, Any]]) -> str:
    if value is None:
        return _DETERMINISTIC_HINT_POLICY_HINT_SOURCE
    normalized = str(value or "").strip()
    if normalized == _DETERMINISTIC_HINT_POLICY_HINT_SOURCE:
        return normalized
    warnings.append(
        _policy_warning(
            "deterministic_hint_policy.hint_source_invalid",
            raw_value=value,
            fallback=_DETERMINISTIC_HINT_POLICY_HINT_SOURCE,
        )
    )
    return _DETERMINISTIC_HINT_POLICY_HINT_SOURCE


def _normalize_unresolved_action(
    value: Any,
    warnings: list[dict[str, Any]],
    audit_events: list[dict[str, Any]],
) -> str:
    if value is None:
        return _DETERMINISTIC_HINT_POLICY_UNRESOLVED_ACTION
    normalized = str(value or "").strip()
    if normalized == _DETERMINISTIC_HINT_POLICY_UNRESOLVED_ACTION:
        return normalized
    payload = {
        "raw_value": value,
        "fallback": _DETERMINISTIC_HINT_POLICY_UNRESOLVED_ACTION,
    }
    warnings.append(_policy_warning("deterministic_hint_policy.unresolved_action_unknown", **payload))
    audit_events.append(_policy_audit_event("unresolved_action_unknown", **payload))
    return _DETERMINISTIC_HINT_POLICY_UNRESOLVED_ACTION


def resolve_deterministic_hint_policy(reasoning_schema: dict[str, Any] | None) -> dict[str, Any]:
    """Resolve deterministic hint pregate policy for runtime callers.

    The runtime is intentionally forgiving for historical published rows:
    invalid fields are normalized to safe defaults and exposed as diagnostics.
    New saves/publishes are validated by normalize_reasoning_schema_execution_mode
    when validate_deterministic_policy=True.
    """
    defaults = HYBRID_DETERMINISTIC_HINT_POLICY
    if not isinstance(reasoning_schema, dict):
        return {
            "enabled": False,
            "hint_source": defaults["hint_source"],
            "fail_confidence_min": defaults["fail_confidence_min"],
            "pass_confidence_min": defaults["pass_confidence_min"],
            "unresolved_action": defaults["unresolved_action"],
            "policy_source": "legacy_string_fallback",
            "warnings": [],
            "audit_events": [],
        }

    policy = reasoning_schema.get("deterministic_hint_policy")
    if isinstance(policy, dict):
        warnings: list[dict[str, Any]] = []
        audit_events: list[dict[str, Any]] = []
        for key in sorted(set(policy) - _DETERMINISTIC_HINT_POLICY_KEYS):
            warnings.append(_policy_warning("deterministic_hint_policy.unknown_key", key=key))

        raw_enabled = policy.get("enabled", True)
        if raw_enabled is False:
            warnings.append(
                _policy_warning(
                    "deterministic_hint_policy.enabled_false_ignored",
                    raw_value=raw_enabled,
                    fallback=True,
                )
            )
            audit_events.append(
                _policy_audit_event(
                    "policy_disabled_explicit",
                    policy_source="policy",
                    raw_value=raw_enabled,
                    fallback=True,
                )
            )
        elif not isinstance(raw_enabled, bool):
            warnings.append(
                _policy_warning(
                    "deterministic_hint_policy.enabled_type_invalid",
                    raw_value=raw_enabled,
                    fallback=True,
                )
            )

        return {
            "enabled": True,
            "hint_source": _normalize_hint_source(policy.get("hint_source"), warnings),
            "fail_confidence_min": _normalize_hint_confidence(
                policy.get("fail_confidence_min"),
                str(defaults["fail_confidence_min"]),
                warnings,
                field_name="fail_confidence_min",
            ),
            "pass_confidence_min": _normalize_hint_confidence(
                policy.get("pass_confidence_min"),
                str(defaults["pass_confidence_min"]),
                warnings,
                field_name="pass_confidence_min",
            ),
            "unresolved_action": _normalize_unresolved_action(
                policy.get("unresolved_action"),
                warnings,
                audit_events,
            ),
            "policy_source": "policy",
            "warnings": warnings,
            "audit_events": audit_events,
        }

    return {
        "enabled": _legacy_hybrid_deterministic_first(reasoning_schema),
        "hint_source": defaults["hint_source"],
        "fail_confidence_min": defaults["fail_confidence_min"],
        "pass_confidence_min": defaults["pass_confidence_min"],
        "unresolved_action": defaults["unresolved_action"],
        "policy_source": "legacy_string_fallback",
        "warnings": [],
        "audit_events": [],
    }


def _validate_deterministic_hint_policy_for_publish(policy: dict[str, Any]) -> None:
    enabled = policy.get("enabled")
    if enabled is not True:
        raise ValueError("deterministic_hint_policy.enabled must be the boolean true in phase 1")

    hint_source = str(policy.get("hint_source") or "").strip()
    if hint_source != _DETERMINISTIC_HINT_POLICY_HINT_SOURCE:
        raise ValueError("deterministic_hint_policy.hint_source must be document_field_hints in phase 1")

    for field_name in ("fail_confidence_min", "pass_confidence_min"):
        confidence = str(policy.get(field_name) or "").strip().lower()
        if confidence not in _DETERMINISTIC_HINT_POLICY_CONFIDENCES:
            raise ValueError(
                f"deterministic_hint_policy.{field_name} must be one of low, medium, high"
            )

    unresolved_action = str(policy.get("unresolved_action") or "").strip()
    if unresolved_action != _DETERMINISTIC_HINT_POLICY_UNRESOLVED_ACTION:
        raise ValueError("deterministic_hint_policy.unresolved_action must be fallback_to_llm in phase 1")

    unknown_keys = sorted(set(policy) - _DETERMINISTIC_HINT_POLICY_KEYS)
    if unknown_keys:
        raise ValueError(f"deterministic_hint_policy has unknown keys: {', '.join(unknown_keys)}")


def _normalize_clinical_runtime_adapter(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    if value == CLINICAL_EVENT_RUNTIME_ADAPTER:
        return CLINICAL_EVENT_RUNTIME_ADAPTER
    if value == CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        return CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER
    if value == CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER:
        return CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER
    return CLINICAL_CASE_RUNTIME_ADAPTER


def _bundle_version_for_runtime_adapter(runtime_adapter: str) -> str:
    if runtime_adapter == CLINICAL_EVENT_RUNTIME_ADAPTER:
        return "clinical_event_v1"
    if runtime_adapter == CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER:
        return "clinical_prescription_json_v1"
    return CLINICAL_METHOD_BUNDLE_VERSION


def _clinical_mode_for_runtime_adapter(runtime_adapter: str) -> str:
    if runtime_adapter == CLINICAL_EVENT_RUNTIME_ADAPTER:
        return "clinical_event"
    if runtime_adapter == CLINICAL_PRESCRIPTION_JSON_RUNTIME_ADAPTER:
        return "clinical_prescription_json"
    return "clinical_case"


def _default_clinical_event_trigger() -> dict[str, Any]:
    return {
        "trigger_type": "manual_event",
        "supported_event_types": [
            "medication_order",
            "lab_result",
            "discharge",
            "follow_up",
        ],
        "dispatch_mode": "manual",
        "summary_field": "event_summary",
    }


def _default_clinical_event_input_schema() -> dict[str, Any]:
    return {
        "schema_id": "clinical_event_input_v1",
        "source": "general",
        "fields": [
            {
                "key": "event_type",
                "label": "事件类型",
                "type": "select",
                "required": True,
                "options": [
                    {"label": "医嘱审核", "value": "medication_order"},
                    {"label": "检验结果触发", "value": "lab_result"},
                    {"label": "出院触发", "value": "discharge"},
                    {"label": "随访触发", "value": "follow_up"},
                ],
            },
            {
                "key": "event_summary",
                "label": "事件摘要",
                "type": "textarea",
                "required": True,
                "placeholder": "请输入本次触发事件的简要说明",
                "span": 2,
            },
            {
                "key": "patient_context",
                "label": "患者上下文",
                "type": "textarea",
                "required": False,
                "placeholder": "可选：补充患者背景、诊断或关键病程",
                "span": 2,
            },
            {
                "key": "trigger_payload_json",
                "label": "事件载荷(JSON)",
                "type": "textarea",
                "required": False,
                "placeholder": "{\"order_id\":\"...\",\"result\":\"...\"}",
                "span": 2,
            },
        ],
    }


def _resolve_event_trigger(
    *,
    runtime_adapter: str,
    event_trigger: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if runtime_adapter != CLINICAL_EVENT_RUNTIME_ADAPTER:
        return None
    if isinstance(event_trigger, dict) and event_trigger:
        return copy.deepcopy(event_trigger)
    return _default_clinical_event_trigger()


def _resolve_event_input_schema(
    *,
    runtime_adapter: str,
    input_schema: dict[str, Any] | None,
) -> dict[str, Any] | None:
    if runtime_adapter != CLINICAL_EVENT_RUNTIME_ADAPTER:
        return None
    if isinstance(input_schema, dict) and input_schema:
        return copy.deepcopy(input_schema)
    return _default_clinical_event_input_schema()


def _facts_contract_has_runtime_checklists(authoring_bundle: dict[str, Any] | None) -> bool:
    if not isinstance(authoring_bundle, dict):
        return False
    facts_contract = authoring_bundle.get("facts_contract")
    if not isinstance(facts_contract, dict):
        return False
    for output in facts_contract.get("outputs") or []:
        if not isinstance(output, dict):
            continue
        checklist = output.get("checklist")
        if isinstance(checklist, dict) and (checklist.get("items") or []):
            return True
    return False


def _reasoning_schema_has_hint_backed_checkpoints(reasoning_schema: dict[str, Any] | None) -> bool:
    if not isinstance(reasoning_schema, dict):
        return False
    for unit in reasoning_schema.get("reasoning_units") or []:
        if not isinstance(unit, dict):
            continue
        for checkpoint in unit.get("checkpoints") or []:
            if not isinstance(checkpoint, dict):
                continue
            source = str(checkpoint.get("source") or "").strip()
            if source in DETERMINISTIC_HINT_BACKED_CHECKPOINT_SOURCES:
                return True
    return False


def normalize_reasoning_schema_execution_mode(
    reasoning_schema: dict[str, Any] | None,
    *,
    authoring_bundle: dict[str, Any] | None = None,
    validate_deterministic_policy: bool = False,
) -> dict[str, Any] | None:
    if not isinstance(reasoning_schema, dict):
        return None

    normalized = copy.deepcopy(reasoning_schema)
    execution_mode = str(normalized.get("execution_mode") or "").strip()
    if not execution_mode:
        if (
            _reasoning_schema_has_hint_backed_checkpoints(normalized)
            and _facts_contract_has_runtime_checklists(authoring_bundle)
        ):
            execution_mode = "hybrid_deterministic_first"
            normalized["execution_mode"] = execution_mode

    existing_policy = normalized.get("deterministic_hint_policy")
    if execution_mode == "hybrid_deterministic_first" or isinstance(existing_policy, dict):
        merged_policy = dict(HYBRID_DETERMINISTIC_HINT_POLICY)
        if isinstance(existing_policy, dict):
            merged_policy.update(existing_policy)
        if validate_deterministic_policy:
            _validate_deterministic_hint_policy_for_publish(merged_policy)
        normalized["deterministic_hint_policy"] = merged_policy

    return normalized


def is_clinical_method_bundle(bundle: Any) -> bool:
    if not isinstance(bundle, dict):
        return False
    bundle_type = str(bundle.get("bundle_type") or bundle.get("pack_format") or "").strip()
    return bundle_type == CLINICAL_METHOD_BUNDLE_TYPE


def build_clinical_method_bundle(
    *,
    review_type: str = "",
    capability_type: str | None = None,
    clinical_intent: str = "",
    logic_notes: str = "",
    section_schema: dict[str, Any] | None = None,
    facts_contract: dict[str, Any] | None = None,
    report_template: dict[str, Any] | None = None,
    authoring_meta: dict[str, Any] | None = None,
    reasoning_schema: dict[str, Any] | None = None,
    resolved_sources: dict[str, Any] | None = None,
    explicit_fields: set[str] | None = None,
    fill_missing: bool = True,
    source: str = "chart_studio",
    runtime_adapter: str = CLINICAL_CASE_RUNTIME_ADAPTER,
    input_schema: dict[str, Any] | None = None,
    event_trigger: dict[str, Any] | None = None,
) -> dict[str, Any]:
    normalized_runtime_adapter = _normalize_clinical_runtime_adapter(runtime_adapter)
    authoring_bundle = resolve_skill_authoring_bundle(
        review_type=review_type,
        capability_type=capability_type,
        section_schema=section_schema,
        facts_contract=facts_contract,
        report_template=report_template,
        authoring_meta=authoring_meta,
        fill_missing=fill_missing,
        explicit_fields=explicit_fields,
    )
    normalized_reasoning_schema = normalize_reasoning_schema_execution_mode(
        reasoning_schema,
        authoring_bundle=authoring_bundle,
    )
    compatibility: dict[str, Any] = {"source": str(source or "chart_studio")}
    compat_mode = str((authoring_bundle.get("authoring_meta") or {}).get("compat_mode") or "").strip()
    if compat_mode:
        compatibility["compat_mode"] = compat_mode
    if normalized_runtime_adapter == CLINICAL_EVENT_RUNTIME_ADAPTER:
        if source.startswith("legacy") or compat_mode:
            compatibility["adapter"] = "legacy_clinical_event_adapter"
    elif source.startswith("legacy") or compat_mode:
        compatibility["adapter"] = "legacy_chart_qc_adapter"

    bundle: dict[str, Any] = {
        "bundle_type": CLINICAL_METHOD_BUNDLE_TYPE,
        "bundle_version": _bundle_version_for_runtime_adapter(normalized_runtime_adapter),
        "runtime_adapter": normalized_runtime_adapter,
        "clinical_mode": _clinical_mode_for_runtime_adapter(normalized_runtime_adapter),
        "review_type": str(review_type or ""),
        "capability_type": str(capability_type or ""),
        "clinical_intent": str(clinical_intent or ""),
        "logic_notes": str(logic_notes or ""),
        "authoring_bundle": copy.deepcopy(authoring_bundle),
        "reasoning_schema": normalized_reasoning_schema,
        "resolved_sources": copy.deepcopy(resolved_sources or authoring_bundle.get("resolved_sources") or {}),
        "compatibility": compatibility,
    }
    resolved_event_trigger = _resolve_event_trigger(
        runtime_adapter=normalized_runtime_adapter,
        event_trigger=event_trigger,
    )
    resolved_input_schema = _resolve_event_input_schema(
        runtime_adapter=normalized_runtime_adapter,
        input_schema=input_schema,
    )
    if resolved_event_trigger is not None:
        bundle["event_trigger"] = resolved_event_trigger
    if resolved_input_schema is not None:
        bundle["input_schema"] = resolved_input_schema
    return bundle


def extract_clinical_method_components(
    bundle: dict[str, Any] | None,
    *,
    review_type: str = "",
    capability_type: str | None = None,
) -> dict[str, Any] | None:
    if not is_clinical_method_bundle(bundle):
        return None
    runtime_bundle = bundle or {}
    raw_authoring = runtime_bundle.get("authoring_bundle")
    runtime_adapter = _normalize_clinical_runtime_adapter(runtime_bundle.get("runtime_adapter"))
    if isinstance(raw_authoring, dict):
        section_schema = raw_authoring.get("section_schema")
        facts_contract = raw_authoring.get("facts_contract")
        report_template = raw_authoring.get("report_template")
        authoring_meta = raw_authoring.get("authoring_meta")
    else:
        section_schema = runtime_bundle.get("section_schema")
        facts_contract = runtime_bundle.get("facts_contract")
        report_template = runtime_bundle.get("report_template")
        authoring_meta = runtime_bundle.get("authoring_meta")

    resolved_authoring = resolve_skill_authoring_bundle(
        review_type=str(review_type or runtime_bundle.get("review_type") or ""),
        capability_type=capability_type or runtime_bundle.get("capability_type"),
        section_schema=copy.deepcopy(section_schema) if isinstance(section_schema, dict) else None,
        facts_contract=copy.deepcopy(facts_contract) if isinstance(facts_contract, dict) else None,
        report_template=copy.deepcopy(report_template) if isinstance(report_template, dict) else None,
        authoring_meta=copy.deepcopy(authoring_meta) if isinstance(authoring_meta, dict) else None,
        fill_missing=True,
        explicit_fields={
            field_name
            for field_name, value in (
                ("section_schema", section_schema),
                ("facts_contract", facts_contract),
                ("report_template", report_template),
                ("authoring_meta", authoring_meta),
            )
            if isinstance(value, dict)
        },
    )
    clinical_dictionaries = (
        raw_authoring.get("clinical_dictionaries")
        if isinstance(raw_authoring, dict) and isinstance(raw_authoring.get("clinical_dictionaries"), dict)
        else runtime_bundle.get("clinical_dictionaries")
    )
    if isinstance(clinical_dictionaries, dict):
        resolved_authoring["clinical_dictionaries"] = copy.deepcopy(clinical_dictionaries)
    return {
        "source": "runtime_bundle",
        "authoring_bundle": resolved_authoring,
        "reasoning_schema": normalize_reasoning_schema_execution_mode(
            runtime_bundle.get("reasoning_schema") if isinstance(runtime_bundle.get("reasoning_schema"), dict) else None,
            authoring_bundle=resolved_authoring,
        ),
        "clinical_intent": str(runtime_bundle.get("clinical_intent") or ""),
        "logic_notes": str(runtime_bundle.get("logic_notes") or ""),
        "resolved_sources": copy.deepcopy(runtime_bundle.get("resolved_sources") or resolved_authoring.get("resolved_sources") or {}),
        "runtime_adapter": runtime_adapter,
        "clinical_mode": _clinical_mode_for_runtime_adapter(runtime_adapter),
        "input_schema": _resolve_event_input_schema(
            runtime_adapter=runtime_adapter,
            input_schema=runtime_bundle.get("input_schema") if isinstance(runtime_bundle.get("input_schema"), dict) else None,
        ),
        "event_trigger": _resolve_event_trigger(
            runtime_adapter=runtime_adapter,
            event_trigger=runtime_bundle.get("event_trigger") if isinstance(runtime_bundle.get("event_trigger"), dict) else None,
        ),
        "compatibility": copy.deepcopy(runtime_bundle.get("compatibility") or {}),
    }


def resolve_clinical_runtime_context(
    *,
    review_type: str = "",
    capability_type: str | None = None,
    runtime_bundle: dict[str, Any] | None = None,
    authoring_bundle: dict[str, Any] | None = None,
    section_schema: dict[str, Any] | None = None,
    facts_contract: dict[str, Any] | None = None,
    report_template: dict[str, Any] | None = None,
    authoring_meta: dict[str, Any] | None = None,
    reasoning_schema: dict[str, Any] | None = None,
    clinical_intent: str = "",
    logic_notes: str = "",
    explicit_fields: set[str] | None = None,
    runtime_adapter: str = CLINICAL_CASE_RUNTIME_ADAPTER,
    input_schema: dict[str, Any] | None = None,
    event_trigger: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from_runtime = extract_clinical_method_components(
        runtime_bundle,
        review_type=review_type,
        capability_type=capability_type,
    )
    if from_runtime:
        return from_runtime

    if isinstance(authoring_bundle, dict):
        resolved_authoring = resolve_skill_authoring_bundle(
            review_type=review_type,
            capability_type=capability_type,
            section_schema=copy.deepcopy(authoring_bundle.get("section_schema"))
            if isinstance(authoring_bundle.get("section_schema"), dict)
            else None,
            facts_contract=copy.deepcopy(authoring_bundle.get("facts_contract"))
            if isinstance(authoring_bundle.get("facts_contract"), dict)
            else None,
            report_template=copy.deepcopy(authoring_bundle.get("report_template"))
            if isinstance(authoring_bundle.get("report_template"), dict)
            else None,
            authoring_meta=copy.deepcopy(authoring_bundle.get("authoring_meta"))
            if isinstance(authoring_bundle.get("authoring_meta"), dict)
            else None,
            fill_missing=True,
            explicit_fields={
                field_name
                for field_name in ("section_schema", "facts_contract", "report_template", "authoring_meta")
                if isinstance(authoring_bundle.get(field_name), dict)
            },
        )
        if isinstance(authoring_bundle.get("clinical_dictionaries"), dict):
            resolved_authoring["clinical_dictionaries"] = copy.deepcopy(authoring_bundle["clinical_dictionaries"])
        return {
            "source": "authoring_bundle",
            "authoring_bundle": resolved_authoring,
            "reasoning_schema": normalize_reasoning_schema_execution_mode(
                authoring_bundle.get("reasoning_schema")
                if isinstance(authoring_bundle.get("reasoning_schema"), dict)
                else (reasoning_schema if isinstance(reasoning_schema, dict) else None),
                authoring_bundle=resolved_authoring,
            ),
            "clinical_intent": str(clinical_intent or ""),
            "logic_notes": str(logic_notes or ""),
            "resolved_sources": copy.deepcopy(resolved_authoring.get("resolved_sources") or {}),
            "runtime_adapter": _normalize_clinical_runtime_adapter(authoring_bundle.get("runtime_adapter")),
            "clinical_mode": _clinical_mode_for_runtime_adapter(
                _normalize_clinical_runtime_adapter(authoring_bundle.get("runtime_adapter"))
            ),
            "input_schema": _resolve_event_input_schema(
                runtime_adapter=_normalize_clinical_runtime_adapter(authoring_bundle.get("runtime_adapter")),
                input_schema=authoring_bundle.get("input_schema") if isinstance(authoring_bundle.get("input_schema"), dict) else None,
            ),
            "event_trigger": _resolve_event_trigger(
                runtime_adapter=_normalize_clinical_runtime_adapter(authoring_bundle.get("runtime_adapter")),
                event_trigger=authoring_bundle.get("event_trigger") if isinstance(authoring_bundle.get("event_trigger"), dict) else None,
            ),
            "compatibility": {},
        }

    normalized_runtime_adapter = _normalize_clinical_runtime_adapter(runtime_adapter)
    resolved_authoring = resolve_skill_authoring_bundle(
        review_type=review_type,
        capability_type=capability_type,
        section_schema=copy.deepcopy(section_schema) if isinstance(section_schema, dict) else None,
        facts_contract=copy.deepcopy(facts_contract) if isinstance(facts_contract, dict) else None,
        report_template=copy.deepcopy(report_template) if isinstance(report_template, dict) else None,
        authoring_meta=copy.deepcopy(authoring_meta) if isinstance(authoring_meta, dict) else None,
        fill_missing=True,
        explicit_fields=explicit_fields,
    )
    return {
        "source": "legacy_fields",
        "authoring_bundle": resolved_authoring,
        "reasoning_schema": normalize_reasoning_schema_execution_mode(
            reasoning_schema if isinstance(reasoning_schema, dict) else None,
            authoring_bundle=resolved_authoring,
        ),
        "clinical_intent": str(clinical_intent or ""),
        "logic_notes": str(logic_notes or ""),
        "resolved_sources": copy.deepcopy(resolved_authoring.get("resolved_sources") or {}),
        "runtime_adapter": normalized_runtime_adapter,
        "clinical_mode": _clinical_mode_for_runtime_adapter(normalized_runtime_adapter),
        "input_schema": _resolve_event_input_schema(
            runtime_adapter=normalized_runtime_adapter,
            input_schema=input_schema if isinstance(input_schema, dict) else None,
        ),
        "event_trigger": _resolve_event_trigger(
            runtime_adapter=normalized_runtime_adapter,
            event_trigger=event_trigger if isinstance(event_trigger, dict) else None,
        ),
        "compatibility": {},
    }
