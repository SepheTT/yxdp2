from __future__ import annotations

import copy
import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any, TypedDict
import unicodedata

import yaml

from app.qc_rules.checkers import get_checker


class RuleEntry(TypedDict, total=False):
    rule_code: str
    capability_type: str
    qc_type: str
    rule_name: str
    rule_summary: str
    severity: str
    applicability: dict[str, Any]
    is_active: bool
    clinical_reviewer: str
    source_file: str
    na_is_suppressed: bool
    na_suppressed_reason: str
    evidence_policy: str
    determinability: str
    required_facts: list[str]
    case_evidence_requirement: str
    standard_evidence_requirement: str
    system_data_requirement: list[str]
    single_reject: bool
    checker_type: str
    fallback_status: str
    report_bucket: str
    section_roles: list[str]
    confidence_threshold: float
    negative_signals: list[str]
    required_documents: list[str]


class CatalogBundle(TypedDict):
    version: str
    catalog_hash: str
    active_rules: list[RuleEntry]
    inactive_rules: list[RuleEntry]


_CATALOG_DIR = Path(__file__).parent / "catalog"
_SECTION_SCHEMA_PATH = Path(__file__).resolve().parents[1] / "chart_platform" / "presets" / "sections" / "inpatient_cn_base_v1.json"
_VALID_QC_TYPES = {"form_qc", "content_qc", "cross_document_qc"}
_VALID_SEVERITIES = {"minor", "major", "critical", "serious_defect", "major_defect", "minor_defect"}
_VALID_DETERMINABILITY = {"pdf_deterministic", "pdf_semantic", "pdf_suspected"}
_VALID_CASE_EVIDENCE_REQUIREMENTS = {
    "section_quote",
    "time_anchor",
    "section_quote_or_time_anchor",
    "semantic_anchor",
    "none",
}
_VALID_STANDARD_EVIDENCE_REQUIREMENTS = {"rule_catalog_entry", "source_doc_anchor", "kb_doc_anchor", "none"}
_VALID_SYSTEM_DATA_REQUIREMENTS = {
    "his_order",
    "emr_structured_field",
    "lab_system",
    "coding_system",
    "billing_system",
}
_VALID_CHECKER_PARAMETER_KEYS = {
    "presence_check": {"required_field_names", "evidence_refs"},
    "signature_presence": set(),
    "timeline_delta": {"max_delta_minutes"},
}
_VALID_FALLBACK_STATUSES = {"insufficient_info", "needs_system_data", "suspected_issue", "not_applicable"}
_VALID_REPORT_BUCKETS = {"confirmed_issue", "suspected_issue", "needs_system_data", "insufficient_info", "passed"}
_VALID_APPLICABILITY_SCOPES = {"listed_subtypes", "all_subtypes", "section_only", "unscoped"}
_VALID_EVIDENCE_POLICIES = {"required", "optional"}
_REQUIRED_FIELDS = (
    "rule_code",
    "rule_name",
    "rule_summary",
    "severity",
    "applicability",
    "is_active",
    "clinical_reviewer",
)
_CATALOG_HASH_EXCLUDED_KEYS = {
    "catalog_hash",
    "catalog_published_at",
    # Governance state controls whether a catalog can be selected, but it is
    # not part of the clinical rule content that invalidates finding caches.
    "clinical_signoff",
    "production_status",
}


@lru_cache(maxsize=1)
def _valid_section_roles() -> frozenset[str]:
    payload = json.loads(_SECTION_SCHEMA_PATH.read_text(encoding="utf-8"))
    roles: set[str] = set()
    for section in payload.get("sections") or []:
        if not isinstance(section, dict):
            continue
        for role in section.get("semantic_roles") or []:
            normalized = str(role or "").strip()
            if normalized:
                roles.add(normalized)
    return frozenset(roles)


def _catalog_paths(catalog_dir: Path | None = None) -> list[Path]:
    catalog_dir = catalog_dir or _CATALOG_DIR
    return sorted(catalog_dir.glob("*.yaml"), key=lambda path: path.name)


def _compute_catalog_hash(paths: list[Path]) -> str:
    normalized = [
        {
            "file_name": path.name,
            "catalog": normalize_catalog_for_hash(_load_yaml_file(path)),
        }
        for path in paths
    ]
    canonical = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def normalize_catalog_for_hash(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            str(key): normalize_catalog_for_hash(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            if str(key) not in _CATALOG_HASH_EXCLUDED_KEYS
        }
    if isinstance(value, list):
        return [normalize_catalog_for_hash(item) for item in value]
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    return value


def _load_yaml_file(path: Path) -> dict[str, Any]:
    raw = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.SafeLoader) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"{path.name} must contain a YAML mapping")
    return raw


def _validate_rule(rule: dict[str, Any], *, source_file: str) -> RuleEntry:
    for field in _REQUIRED_FIELDS:
        if field not in rule:
            raise ValueError(f"{source_file}:{rule.get('rule_code') or '<unknown>'} missing {field}")

    rule_code = str(rule.get("rule_code") or "").strip()
    if not rule_code:
        raise ValueError(f"{source_file} has blank rule_code")
    capability_type = str(rule.get("capability_type") or "chart_qc").strip() or "chart_qc"
    severity = str(rule.get("severity") or "").strip()
    if severity not in _VALID_SEVERITIES:
        raise ValueError(f"{source_file}:{rule_code} invalid severity: {severity}")
    payload = rule.get("payload")
    if payload is not None and not isinstance(payload, dict):
        raise ValueError(f"{source_file}:{rule_code} payload must be a mapping")
    payload = payload if isinstance(payload, dict) else {}

    qc_type = str(rule.get("qc_type") or payload.get("qc_type") or "").strip()
    if capability_type == "chart_qc":
        if qc_type not in _VALID_QC_TYPES:
            raise ValueError(f"{source_file}:{rule_code} invalid qc_type: {qc_type}")
    elif not qc_type:
        qc_type = str(payload.get("rule_type") or capability_type).strip()

    applicability = rule.get("applicability")
    if not isinstance(applicability, dict):
        raise ValueError(f"{source_file}:{rule_code} applicability must be a mapping")
    scope = str(applicability.get("scope") or "").strip()
    if not scope:
        raise ValueError(f"{source_file}:{rule_code} applicability.scope is required")
    if scope not in _VALID_APPLICABILITY_SCOPES:
        raise ValueError(f"{source_file}:{rule_code} invalid applicability.scope: {scope}")
    if scope == "listed_subtypes":
        subtypes = applicability.get("subtypes")
        if not isinstance(subtypes, list) or not [str(item or "").strip() for item in subtypes if str(item or "").strip()]:
            raise ValueError(f"{source_file}:{rule_code} listed_subtypes requires non-empty subtypes")
    elif applicability.get("subtypes"):
        raise ValueError(f"{source_file}:{rule_code} applicability.subtypes is only allowed for listed_subtypes")

    evidence_policy = rule.get("evidence_policy")
    if evidence_policy is not None:
        evidence_policy_text = str(evidence_policy or "").strip()
        if evidence_policy_text not in _VALID_EVIDENCE_POLICIES:
            raise ValueError(f"{source_file}:{rule_code} invalid evidence_policy: {evidence_policy}")
    else:
        evidence_policy_text = ""

    determinability = rule.get("determinability")
    determinability_text = ""
    if determinability is not None:
        determinability_text = str(determinability or "").strip()
        if determinability_text not in _VALID_DETERMINABILITY:
            raise ValueError(f"{source_file}:{rule_code} invalid determinability: {determinability}")

    case_evidence_requirement = rule.get("case_evidence_requirement")
    case_evidence_requirement_text = ""
    if case_evidence_requirement is not None:
        case_evidence_requirement_text = str(case_evidence_requirement or "").strip()
        if case_evidence_requirement_text not in _VALID_CASE_EVIDENCE_REQUIREMENTS:
            raise ValueError(
                f"{source_file}:{rule_code} invalid case_evidence_requirement: {case_evidence_requirement}"
            )

    standard_evidence_requirement = rule.get("standard_evidence_requirement")
    standard_evidence_requirement_text = ""
    if standard_evidence_requirement is not None:
        standard_evidence_requirement_text = str(standard_evidence_requirement or "").strip()
        if standard_evidence_requirement_text not in _VALID_STANDARD_EVIDENCE_REQUIREMENTS:
            raise ValueError(
                f"{source_file}:{rule_code} invalid standard_evidence_requirement: {standard_evidence_requirement}"
            )

    fallback_status = rule.get("fallback_status")
    fallback_status_text = ""
    if fallback_status is not None:
        fallback_status_text = str(fallback_status or "").strip()
        if fallback_status_text not in _VALID_FALLBACK_STATUSES:
            raise ValueError(f"{source_file}:{rule_code} invalid fallback_status: {fallback_status}")

    report_bucket = rule.get("report_bucket")
    report_bucket_text = ""
    if report_bucket is not None:
        report_bucket_text = str(report_bucket or "").strip()
        if report_bucket_text not in _VALID_REPORT_BUCKETS:
            raise ValueError(f"{source_file}:{rule_code} invalid report_bucket: {report_bucket}")

    checker_type = rule.get("checker_type")
    checker_type_text = ""
    if checker_type is not None:
        checker_type_text = str(checker_type or "").strip()
        if not checker_type_text or get_checker(checker_type_text) is None:
            raise ValueError(f"{source_file}:{rule_code} unregistered checker_type: {checker_type}")

    required_facts = rule.get("required_facts")
    normalized_required_facts: list[str] | None = None
    if required_facts is not None:
        if not isinstance(required_facts, list):
            raise ValueError(f"{source_file}:{rule_code} required_facts must be a list")
        normalized_required_facts = [str(item or "").strip() for item in required_facts]
        if not normalized_required_facts or any("." not in item for item in normalized_required_facts):
            raise ValueError(f"{source_file}:{rule_code} required_facts must contain group.sub_field refs")

    parameters = rule.get("parameters")
    normalized_parameters: dict[str, Any] | None = None
    if parameters is not None:
        if not isinstance(parameters, dict):
            raise ValueError(f"{source_file}:{rule_code} parameters must be a mapping")
        allowed_parameter_keys = _VALID_CHECKER_PARAMETER_KEYS.get(checker_type_text)
        if allowed_parameter_keys is not None:
            unknown_keys = sorted(str(key) for key in parameters if str(key) not in allowed_parameter_keys)
            if unknown_keys:
                raise ValueError(f"{source_file}:{rule_code} invalid checker parameter: {unknown_keys[0]}")
        normalized_parameters = copy.deepcopy(parameters)
        if checker_type_text == "presence_check":
            if "required_field_names" in normalized_parameters:
                required_field_names = normalized_parameters.get("required_field_names")
                if not isinstance(required_field_names, list):
                    raise ValueError(f"{source_file}:{rule_code} required_field_names must be a list")
                normalized_required_field_names = [
                    str(item or "").strip()
                    for item in required_field_names
                ]
                if not normalized_required_field_names or any(not item for item in normalized_required_field_names):
                    raise ValueError(f"{source_file}:{rule_code} required_field_names must contain non-empty strings")
                normalized_parameters["required_field_names"] = normalized_required_field_names
            if "evidence_refs" in normalized_parameters:
                evidence_refs = normalized_parameters.get("evidence_refs")
                if not isinstance(evidence_refs, list):
                    raise ValueError(f"{source_file}:{rule_code} evidence_refs must be a list")
                normalized_evidence_refs = [str(item or "").strip() for item in evidence_refs]
                if not normalized_evidence_refs or any("." not in item for item in normalized_evidence_refs):
                    raise ValueError(f"{source_file}:{rule_code} evidence_refs must contain group.sub_field refs")
                normalized_parameters["evidence_refs"] = normalized_evidence_refs
        elif checker_type_text == "timeline_delta" and "max_delta_minutes" in normalized_parameters:
            if isinstance(normalized_parameters.get("max_delta_minutes"), bool):
                raise ValueError(f"{source_file}:{rule_code} max_delta_minutes must be numeric")
            try:
                normalized_parameters["max_delta_minutes"] = float(normalized_parameters["max_delta_minutes"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{source_file}:{rule_code} max_delta_minutes must be numeric") from exc

    system_data_requirement = rule.get("system_data_requirement")
    normalized_system_data_requirement: list[str] | None = None
    if system_data_requirement is not None:
        if not isinstance(system_data_requirement, list):
            raise ValueError(f"{source_file}:{rule_code} system_data_requirement must be a list")
        normalized_system_data_requirement = [str(item or "").strip() for item in system_data_requirement]
        if any(not item for item in normalized_system_data_requirement):
            raise ValueError(f"{source_file}:{rule_code} system_data_requirement must contain non-empty strings")
        unknown_system_reqs = [
            item for item in normalized_system_data_requirement if item not in _VALID_SYSTEM_DATA_REQUIREMENTS
        ]
        if unknown_system_reqs:
            raise ValueError(f"{source_file}:{rule_code} invalid system_data_requirement: {unknown_system_reqs[0]}")

    section_roles = rule.get("section_roles")
    normalized_section_roles: list[str] | None = None
    if section_roles is not None:
        if not isinstance(section_roles, list):
            raise ValueError(f"{source_file}:{rule_code} section_roles must be a list")
        normalized_section_roles = [str(item or "").strip() for item in section_roles]
        if not normalized_section_roles or any(not item for item in normalized_section_roles):
            raise ValueError(f"{source_file}:{rule_code} section_roles must contain non-empty strings")
        unknown_roles = [role for role in normalized_section_roles if role not in _valid_section_roles()]
        if unknown_roles:
            raise ValueError(f"{source_file}:{rule_code} invalid section_role: {unknown_roles[0]}")

    confidence_threshold = rule.get("confidence_threshold")
    normalized_confidence_threshold: float | None = None
    if confidence_threshold is not None:
        if isinstance(confidence_threshold, bool):
            raise ValueError(f"{source_file}:{rule_code} confidence_threshold must be numeric")
        try:
            normalized_confidence_threshold = float(confidence_threshold)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{source_file}:{rule_code} confidence_threshold must be numeric") from exc
        if normalized_confidence_threshold < 0.0 or normalized_confidence_threshold > 1.0:
            raise ValueError(f"{source_file}:{rule_code} confidence_threshold must be between 0.0 and 1.0")

    negative_signals = rule.get("negative_signals")
    normalized_negative_signals: list[str] | None = None
    if negative_signals is not None:
        if not isinstance(negative_signals, list):
            raise ValueError(f"{source_file}:{rule_code} negative_signals must be a list")
        normalized_negative_signals = [str(item or "").strip() for item in negative_signals]
        if not normalized_negative_signals or any(not item for item in normalized_negative_signals):
            raise ValueError(f"{source_file}:{rule_code} negative_signals must contain non-empty strings")

    required_documents = rule.get("required_documents")
    normalized_required_documents: list[str] | None = None
    if required_documents is not None:
        if not isinstance(required_documents, list):
            raise ValueError(f"{source_file}:{rule_code} required_documents must be a list")
        normalized_required_documents = [str(item or "").strip() for item in required_documents]
        if not normalized_required_documents or any(not item for item in normalized_required_documents):
            raise ValueError(f"{source_file}:{rule_code} required_documents must contain non-empty subtype strings")

    is_active = bool(rule.get("is_active"))
    clinical_reviewer = str(rule.get("clinical_reviewer") or "").strip()
    if not clinical_reviewer:
        raise ValueError(f"{source_file}:{rule_code} clinical_reviewer is required")
    if is_active and clinical_reviewer in {"pending", "legacy_p1_a3"}:
        raise ValueError(f"{source_file}:{rule_code} active rule requires signed clinical_reviewer")
    if is_active and str(rule.get("shadow_only_reason") or "").strip():
        raise ValueError(f"{source_file}:{rule_code} active rule cannot keep shadow_only_reason")

    na_is_suppressed = bool(rule.get("na_is_suppressed"))
    na_suppressed_reason = str(rule.get("na_suppressed_reason") or "").strip()
    if na_is_suppressed and not na_suppressed_reason:
        raise ValueError(f"{source_file}:{rule_code} na_is_suppressed requires na_suppressed_reason")

    entry: RuleEntry = copy.deepcopy(rule)
    entry["rule_code"] = rule_code
    entry["capability_type"] = capability_type
    entry["qc_type"] = qc_type
    entry["severity"] = severity
    entry["is_active"] = is_active
    entry["clinical_reviewer"] = clinical_reviewer
    entry["source_file"] = source_file
    if na_is_suppressed:
        entry["na_is_suppressed"] = True
        entry["na_suppressed_reason"] = na_suppressed_reason
    if evidence_policy_text:
        entry["evidence_policy"] = evidence_policy_text
    if determinability_text:
        entry["determinability"] = determinability_text
    if case_evidence_requirement_text:
        entry["case_evidence_requirement"] = case_evidence_requirement_text
    if standard_evidence_requirement_text:
        entry["standard_evidence_requirement"] = standard_evidence_requirement_text
    if fallback_status_text:
        entry["fallback_status"] = fallback_status_text
    if report_bucket_text:
        entry["report_bucket"] = report_bucket_text
    if checker_type_text:
        entry["checker_type"] = checker_type_text
    if "single_reject" in rule:
        entry["single_reject"] = bool(rule.get("single_reject"))
    if normalized_required_facts is not None:
        entry["required_facts"] = normalized_required_facts
    if normalized_parameters is not None:
        entry["parameters"] = normalized_parameters
    if normalized_system_data_requirement is not None:
        entry["system_data_requirement"] = normalized_system_data_requirement
    if normalized_section_roles is not None:
        entry["section_roles"] = normalized_section_roles
    if normalized_confidence_threshold is not None:
        entry["confidence_threshold"] = normalized_confidence_threshold
    if normalized_negative_signals is not None:
        entry["negative_signals"] = normalized_negative_signals
    if normalized_required_documents is not None:
        entry["required_documents"] = normalized_required_documents
    return entry


def load_active_catalog(*, include_inactive: bool = False) -> CatalogBundle:
    paths = _catalog_paths()
    active_rules: list[RuleEntry] = []
    inactive_rules: list[RuleEntry] = []
    versions: list[str] = []
    active_codes: set[str] = set()
    inactive_sources_by_code: dict[str, set[str]] = {}

    for path in paths:
        raw = _load_yaml_file(path)
        version = str(raw.get("version") or "").strip()
        if not version:
            raise ValueError(f"{path.name} requires version")
        versions.append(version)
        raw_rules = raw.get("rules")
        if not isinstance(raw_rules, list):
            raise ValueError(f"{path.name} requires rules list")
        for raw_rule in raw_rules:
            if not isinstance(raw_rule, dict):
                raise ValueError(f"{path.name} rule entry must be a mapping")
            rule = _validate_rule(raw_rule, source_file=path.name)
            code = rule["rule_code"]
            if rule["is_active"]:
                if code in active_codes:
                    raise ValueError(f"duplicate active rule_code: {code}")
                active_codes.add(code)
                active_rules.append(rule)
            else:
                sources = inactive_sources_by_code.setdefault(code, set())
                if path.name in sources:
                    raise ValueError(f"duplicate inactive rule_code in same file: {code}")
                sources.add(path.name)
                inactive_rules.append(rule)

    version = ",".join(sorted(set(versions))) if versions else "chart_qc_rules_v1"
    return {
        "version": version,
        "catalog_hash": _compute_catalog_hash(paths),
        "active_rules": active_rules,
        "inactive_rules": inactive_rules if include_inactive else [],
    }


def augment_skill_bundle(review_type_dsl: dict[str, Any], catalog: CatalogBundle) -> dict[str, Any]:
    next_dsl = copy.deepcopy(review_type_dsl or {})
    next_dsl["catalog_rules"] = copy.deepcopy(catalog.get("active_rules") or [])
    return next_dsl
