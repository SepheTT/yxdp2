from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from typing import Any, Mapping, Optional


PORTABLE_PACKAGE_SCHEMA_VERSION = "portable-skill-package/v1"
PORTABLE_PACKAGE_SCHEMA_VERSION_V2 = "portable-skill-package/v2"
PORTABLE_PACKAGE_SUPPORTED_SCHEMA_VERSIONS = frozenset({
    PORTABLE_PACKAGE_SCHEMA_VERSION,
    PORTABLE_PACKAGE_SCHEMA_VERSION_V2,
})
PORTABLE_CHECKSUMS_SCHEMA_VERSION = "portable-package-checksums/v1"
PORTABLE_PACKAGE_EXPORT_KIND = "portable_method_package"
PORTABLE_PACKAGE_EXPORT_MODES = frozenset({"portable", "airgap"})
PORTABLE_PACKAGE_REQUIRED_FILES = frozenset({
    "SKILL.md",
    "skill.pkg.json",
    "checksums.json",
    "compiled/runtime_bundle.json",
    "compiled/authoring_bundle.json",
    "source/facts_contract.json",
    "source/report_template.json",
    "source/reasoning_schema.json",
    "source/skill_config.json",
    "dependencies/capabilities.json",
    "dependencies/kb_dependencies.json",
    "dependencies/runtime_dependencies.json",
    "dependencies/package_dependency_report.json",
})
PORTABLE_PACKAGE_REQUIRED_FILES_V2 = PORTABLE_PACKAGE_REQUIRED_FILES | frozenset({
    "compiled/compiled_dsl.json",
    "compiled/launch_contract.json",
    "source/input_contract.json",
    "source/parser_preset.json",
    "source/rule_pack.json",
    "source/authoring_meta.json",
    "source/known_limits.md",
    "signoff/clinical_signoff.json",
})
PORTABLE_PACKAGE_REQUIRED_PREFIXES_V2 = frozenset({
    "examples/",
    "expected_outputs/",
})
PPI_TABLE_BATCH_CLINICAL_DICTIONARY_FILES = frozenset({
    "source/clinical_dictionaries/drug_classes.json",
    "source/clinical_dictionaries/drug_master.json",
    "source/clinical_dictionaries/dose_regimens.json",
    "source/clinical_dictionaries/sup_risk_factors.json",
    "source/clinical_dictionaries/gastroprotection_risk_model.json",
    "source/clinical_dictionaries/hp_eradication_regimens.json",
    "source/clinical_dictionaries/special_population_guidance.json",
    "source/clinical_dictionaries/administration_constraints.json",
    "source/clinical_dictionaries/indication_concepts.json",
    "source/clinical_dictionaries/dose_table.json",
    "source/clinical_dictionaries/ddi_catalog.json",
    "source/clinical_dictionaries/special_population_flags.json",
    # 2026-05-27 distillation: chemo+GI conditional indication + negative boundaries.
    "source/clinical_dictionaries/conditional_indications.json",
    "source/clinical_dictionaries/negative_boundaries.json",
})

# Runtime currently consumes sheet_name; user_select is reserved for V2+ UI semantics.
_V2_INPUT_KINDS = frozenset({"table_file", "case_pdf"})
_V2_PARSER_PRESET_SCHEMA_VERSIONS = frozenset({"table-parser-preset/v1", "chart-section-parser-preset/v1"})
_V2_SHEET_STRATEGIES = frozenset({"first_non_empty", "user_select"})
_V2_SIGNOFF_STATUSES = frozenset({"pending", "approved", "rejected", "expired"})
_V2_DDI_COVERAGE_STATUSES = frozenset({"demo", "curated", "complete"})
_V2_RULE_PACK_EVALUATION_LOGICS = frozenset({"all", "any"})
_V2_RULE_PACK_ALLOWED_OPS = frozenset({
    "has_drug_class",
    "count_drug_class_at_least",
    "has_drug_pair",
    "missing_indication_tag",
    "dose_outside_range",
    "daily_dose_outside_range",
    "duration_outside_range",
    "administration_constraint_violation",
    "hp_regimen_incomplete",
    "route_not_allowed",
    "frequency_not_allowed",
    "special_population_flag",
    "ddi_pair_in_catalog",
    "document_present",
    "field_presence",
    "timeline_delta",
    "signature_presence",
    "cross_document_match",
    "consent_before_event",
    "catalog_checker",
    "llm_content_verifier",
})
_V2_EXPECTED_ASSERTION_KINDS = frozenset({
    "finding_count_at_least",
    "finding_present",
    "finding_absent",
    "report_section_present",
    "group_count_equals",
    "dimension_counter_equals",
})


@dataclass(frozen=True)
class PortablePackageIssue:
    code: str
    message: str
    path: Optional[str] = None
    severity: str = "error"

    def to_payload(self) -> dict[str, Any]:
        return asdict(self)


def normalize_package_path(value: str) -> str:
    raw = str(value or "").replace("\\", "/").strip().strip("/")
    if not raw:
        raise ValueError("empty package path")
    path = PurePosixPath(raw)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise ValueError(f"invalid package path: {value}")
    return str(path)


def sha256_hex(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_uri(payload: bytes) -> str:
    return f"sha256:{sha256_hex(payload)}"


def _canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _manifest_hash_payload(payload: bytes) -> bytes:
    try:
        parsed = json.loads(payload.decode("utf-8"))
    except Exception:  # noqa: BLE001
        return payload
    if isinstance(parsed, dict):
        parsed = dict(parsed)
        parsed.pop("package_hash", None)
        return _canonical_json_bytes(parsed)
    return payload


def canonical_package_file_payload(path: str, payload: bytes) -> bytes:
    normalized = normalize_package_path(path)
    if normalized == "skill.pkg.json":
        return _manifest_hash_payload(payload)
    return payload


def compute_package_hash(files: Mapping[str, bytes]) -> str:
    digest = hashlib.sha256()
    for raw_path in sorted(files):
        path = normalize_package_path(raw_path)
        payload = canonical_package_file_payload(path, files[raw_path])
        digest.update(path.encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(payload).hexdigest().encode("ascii"))
        digest.update(b"\0")
    return f"sha256:{digest.hexdigest()}"


def build_checksums_manifest(files: Mapping[str, bytes]) -> dict[str, Any]:
    entries: list[dict[str, str]] = []
    for raw_path in sorted(files):
        path = normalize_package_path(raw_path)
        if path == "checksums.json":
            continue
        entries.append({
            "path": path,
            "sha256": sha256_uri(canonical_package_file_payload(path, files[raw_path])),
        })
    return {
        "schema_version": PORTABLE_CHECKSUMS_SCHEMA_VERSION,
        "files": entries,
    }


def validate_checksums_manifest(
    checksums: Any,
    files: Mapping[str, bytes],
) -> list[PortablePackageIssue]:
    issues: list[PortablePackageIssue] = []
    if not isinstance(checksums, dict):
        return [PortablePackageIssue("checksums_not_object", "checksums.json must be an object", "checksums.json")]
    if checksums.get("schema_version") != PORTABLE_CHECKSUMS_SCHEMA_VERSION:
        issues.append(PortablePackageIssue(
            "checksums_schema_unsupported",
            "checksums.json schema_version is unsupported",
            "checksums.json",
        ))

    file_entries = checksums.get("files")
    if not isinstance(file_entries, list):
        return issues + [PortablePackageIssue("checksums_files_not_list", "checksums.json files must be a list", "checksums.json")]

    normalized_files: dict[str, bytes] = {}
    for raw_path, payload in files.items():
        try:
            normalized_files[normalize_package_path(raw_path)] = payload
        except ValueError:
            issues.append(PortablePackageIssue("package_path_invalid", "package file path is invalid", str(raw_path)))

    seen: set[str] = set()
    for index, entry in enumerate(file_entries):
        entry_path = f"checksums.json#/files/{index}"
        if not isinstance(entry, dict):
            issues.append(PortablePackageIssue("checksum_entry_not_object", "checksum entry must be an object", entry_path))
            continue
        try:
            path = normalize_package_path(str(entry.get("path") or ""))
        except ValueError:
            issues.append(PortablePackageIssue("checksum_path_invalid", "checksum path is invalid", entry_path))
            continue
        expected = str(entry.get("sha256") or "").strip()
        if not expected.startswith("sha256:"):
            issues.append(PortablePackageIssue("checksum_hash_invalid", "checksum sha256 must use sha256: prefix", path))
            continue
        if path in seen:
            issues.append(PortablePackageIssue("checksum_path_duplicate", "checksum path is duplicated", path))
            continue
        seen.add(path)
        if path not in normalized_files:
            issues.append(PortablePackageIssue("checksum_file_missing", "checksum references a file missing from package", path))
            continue
        actual = sha256_uri(canonical_package_file_payload(path, normalized_files[path]))
        if actual != expected:
            issues.append(PortablePackageIssue("checksum_mismatch", "file checksum does not match checksums.json", path))

    for path in sorted(normalized_files):
        if path == "checksums.json":
            continue
        if path not in seen:
            issues.append(PortablePackageIssue("checksum_missing_for_file", "package file is not listed in checksums.json", path))
    return issues


def is_portable_package_schema_version(value: Any) -> bool:
    return str(value or "").strip() in PORTABLE_PACKAGE_SUPPORTED_SCHEMA_VERSIONS


def _required_files_for_schema(schema_version: str) -> frozenset[str]:
    if schema_version == PORTABLE_PACKAGE_SCHEMA_VERSION_V2:
        return PORTABLE_PACKAGE_REQUIRED_FILES_V2
    return PORTABLE_PACKAGE_REQUIRED_FILES


def _validate_required_prefixes(
    normalized_file_paths: set[str],
    schema_version: str,
) -> list[PortablePackageIssue]:
    if schema_version != PORTABLE_PACKAGE_SCHEMA_VERSION_V2:
        return []
    issues: list[PortablePackageIssue] = []
    required_suffix_by_prefix = {
        "examples/": ".input.json",
        "expected_outputs/": ".expected.json",
    }
    for prefix in sorted(PORTABLE_PACKAGE_REQUIRED_PREFIXES_V2):
        required_suffix = required_suffix_by_prefix.get(prefix, "")
        if not any(path.startswith(prefix) and path.endswith(required_suffix) for path in normalized_file_paths):
            issues.append(PortablePackageIssue(
                "package_required_file_prefix_missing",
                "portable package required file prefix or file type is missing",
                prefix,
            ))
    return issues


def _json_issue(code: str, path: str, message: str) -> PortablePackageIssue:
    return PortablePackageIssue(code, message, path)


def _schema_version(value: Any, expected: str, path: str) -> list[PortablePackageIssue]:
    if not isinstance(value, dict):
        return [_json_issue("package_json_not_object", f"{path}#", f"{path} must be a JSON object")]
    if str(value.get("schema_version") or "").strip() != expected:
        return [_json_issue("package_json_schema_unsupported", f"{path}#/schema_version", f"{path} schema_version is unsupported")]
    return []


def _validate_v2_input_contract(value: Any, path: str) -> list[PortablePackageIssue]:
    issues = _schema_version(value, "clinical-input-contract/v1", path)
    if issues:
        return issues
    assert isinstance(value, dict)
    input_kind = str(value.get("input_kind") or "").strip()
    if input_kind not in _V2_INPUT_KINDS:
        issues.append(_json_issue("input_contract_kind_unsupported", f"{path}#/input_kind", "input_contract input_kind is unsupported"))
    accepted = value.get("accepted_file_types")
    if not isinstance(accepted, list) or not all(str(item or "").strip() for item in accepted):
        issues.append(_json_issue("input_contract_file_types_invalid", f"{path}#/accepted_file_types", "input_contract accepted_file_types must be a non-empty list"))
    if input_kind == "table_file":
        grouping = value.get("grouping")
        if not isinstance(grouping, dict):
            issues.append(_json_issue("input_contract_grouping_missing", f"{path}#/grouping", "input_contract grouping must be an object"))
        else:
            for key in ("group_key", "source_column", "semantic"):
                if not str(grouping.get(key) or "").strip():
                    issues.append(_json_issue("input_contract_grouping_field_missing", f"{path}#/grouping/{key}", f"input_contract grouping.{key} is required"))
    if input_kind == "case_pdf":
        case_document = value.get("case_document")
        if not isinstance(case_document, dict):
            issues.append(_json_issue("input_contract_case_document_missing", f"{path}#/case_document", "input_contract case_document must be an object for case_pdf"))
        elif not str(case_document.get("semantic") or "").strip():
            issues.append(_json_issue("input_contract_case_document_semantic_missing", f"{path}#/case_document/semantic", "input_contract case_document.semantic is required for case_pdf"))
    return issues


def _validate_v2_parser_preset(value: Any, path: str) -> list[PortablePackageIssue]:
    if not isinstance(value, dict):
        return [_json_issue("package_json_not_object", f"{path}#", f"{path} must be a JSON object")]
    schema_version = str(value.get("schema_version") or "").strip()
    if schema_version not in _V2_PARSER_PRESET_SCHEMA_VERSIONS:
        return [_json_issue("package_json_schema_unsupported", f"{path}#/schema_version", f"{path} schema_version is unsupported")]
    assert isinstance(value, dict)
    issues: list[PortablePackageIssue] = []
    if not str(value.get("parser_id") or "").strip():
        issues.append(_json_issue("parser_preset_id_missing", f"{path}#/parser_id", "parser_preset parser_id is required"))
    if schema_version == "chart-section-parser-preset/v1":
        for key in ("section_schema_preset_id", "source_schema_id", "document_role_strategy"):
            if not str(value.get(key) or "").strip():
                issues.append(_json_issue("parser_preset_field_missing", f"{path}#/{key}", f"parser_preset {key} is required"))
        return issues
    strategy = str(value.get("sheet_strategy") or "").strip()
    if strategy not in _V2_SHEET_STRATEGIES:
        issues.append(_json_issue("parser_preset_sheet_strategy_invalid", f"{path}#/sheet_strategy", "parser_preset sheet_strategy is unsupported"))
    if not str(value.get("prescription_group_key") or "").strip():
        issues.append(_json_issue("parser_preset_group_key_missing", f"{path}#/prescription_group_key", "parser_preset prescription_group_key is required"))
    if not isinstance(value.get("column_mapping"), dict):
        issues.append(_json_issue("parser_preset_column_mapping_invalid", f"{path}#/column_mapping", "parser_preset column_mapping must be an object"))
    required = value.get("required_columns")
    if not isinstance(required, list) or not all(str(item or "").strip() for item in required):
        issues.append(_json_issue("parser_preset_required_columns_invalid", f"{path}#/required_columns", "parser_preset required_columns must be a non-empty list"))
    return issues


def _validate_v2_rule_pack(value: Any, path: str) -> list[PortablePackageIssue]:
    issues = _schema_version(value, "clinical-rule-pack/v1", path)
    if issues:
        return issues
    assert isinstance(value, dict)
    for key in ("rule_pack_id", "review_type"):
        if not str(value.get(key) or "").strip():
            issues.append(_json_issue("rule_pack_field_missing", f"{path}#/{key}", f"rule_pack {key} is required"))
    for key in ("dimensions", "rules"):
        if not isinstance(value.get(key), list):
            issues.append(_json_issue("rule_pack_list_invalid", f"{path}#/{key}", f"rule_pack {key} must be a list"))
    rule_pack_schema = value.get("rule_pack_schema")
    if isinstance(rule_pack_schema, dict):
        if rule_pack_schema.get("arbitrary_code_allowed") is not False:
            issues.append(_json_issue(
                "rule_pack_arbitrary_code_allowed",
                f"{path}#/rule_pack_schema/arbitrary_code_allowed",
                "rule_pack arbitrary_code_allowed must be false",
            ))
        allowed_ops = rule_pack_schema.get("allowed_ops")
        if isinstance(allowed_ops, list):
            for index, op in enumerate(allowed_ops):
                if str(op or "").strip() not in _V2_RULE_PACK_ALLOWED_OPS:
                    issues.append(_json_issue(
                        "rule_pack_operator_unsupported",
                        f"{path}#/rule_pack_schema/allowed_ops/{index}",
                        "rule_pack allowed_ops contains an unsupported operator",
                    ))
    rules = value.get("rules")
    if isinstance(rules, list):
        for index, rule in enumerate(rules):
            rule_path = f"{path}#/rules/{index}"
            if not isinstance(rule, dict):
                issues.append(_json_issue("rule_pack_rule_invalid", rule_path, "rule_pack rule must be an object"))
                continue
            rule_id = str(rule.get("rule_id") or rule.get("id") or f"rule_{index}").strip()
            if not rule_id:
                issues.append(_json_issue("rule_pack_rule_id_missing", f"{rule_path}/rule_id", "rule_pack rule_id is required"))
            issues.extend(_validate_v2_rule_evaluation(rule, rule_path, rule_id=rule_id or f"rule_{index}"))
    return issues


def _validate_v2_rule_evaluation(
    rule: dict[str, Any],
    path: str,
    *,
    rule_id: str,
) -> list[PortablePackageIssue]:
    evaluation = rule.get("evaluation")
    if evaluation is None:
        if rule.get("runtime_enabled") is True and rule.get("emits_finding") is not False:
            return [_json_issue(
                "rule_pack_evaluation_missing",
                f"{path}/evaluation",
                "runtime-enabled rule_pack rules must declare evaluation",
            )]
        return []
    if not isinstance(evaluation, dict):
        return [_json_issue("rule_pack_evaluation_invalid", f"{path}/evaluation", "rule_pack evaluation must be an object")]

    issues: list[PortablePackageIssue] = []
    logic = str(evaluation.get("logic") or "all").strip()
    if logic not in _V2_RULE_PACK_EVALUATION_LOGICS:
        issues.append(_json_issue(
            "rule_pack_logic_unsupported",
            f"{path}/evaluation/logic",
            f"rule_pack evaluation logic is unsupported for {rule_id}",
        ))
    conditions = evaluation.get("conditions")
    if not isinstance(conditions, list) or not conditions:
        return issues + [_json_issue(
            "rule_pack_conditions_invalid",
            f"{path}/evaluation/conditions",
            "rule_pack evaluation conditions must be a non-empty list",
        )]
    for index, condition in enumerate(conditions):
        condition_path = f"{path}/evaluation/conditions/{index}"
        if not isinstance(condition, dict):
            issues.append(_json_issue("rule_pack_condition_invalid", condition_path, "rule_pack condition must be an object"))
            continue
        op = str(condition.get("op") or "").strip()
        if op not in _V2_RULE_PACK_ALLOWED_OPS:
            issues.append(_json_issue(
                "rule_pack_operator_unsupported",
                f"{condition_path}/op",
                f"rule_pack operator is unsupported for {rule_id}",
            ))
        if not isinstance(condition.get("args"), dict):
            issues.append(_json_issue(
                "rule_pack_operator_args_invalid",
                f"{condition_path}/args",
                "rule_pack condition args must be an object",
            ))
    return issues


def _validate_v2_authoring_meta(value: Any, path: str) -> list[PortablePackageIssue]:
    issues = _schema_version(value, "clinical-authoring-meta/v1", path)
    if issues:
        return issues
    assert isinstance(value, dict)
    for key in ("authoring_source", "method_owner", "pilot_status"):
        if not str(value.get(key) or "").strip():
            issues.append(_json_issue("authoring_meta_field_missing", f"{path}#/{key}", f"authoring_meta {key} is required"))
    return issues


def _validate_v2_signoff(value: Any, path: str) -> list[PortablePackageIssue]:
    issues = _schema_version(value, "clinical-signoff/v1", path)
    if issues:
        return issues
    assert isinstance(value, dict)
    for key in ("product_validation_status", "clinical_decision_status"):
        status = str(value.get(key) or "").strip()
        if status not in _V2_SIGNOFF_STATUSES:
            issues.append(_json_issue("clinical_signoff_status_invalid", f"{path}#/{key}", f"clinical_signoff {key} is unsupported"))
    return issues


def _validate_v2_prompt_manifest(
    value: Any,
    path: str,
    normalized_file_paths: set[str],
) -> list[PortablePackageIssue]:
    issues = _schema_version(value, "clinical-prompts-manifest/v1", path)
    if issues:
        return issues
    assert isinstance(value, dict)
    prompts = value.get("prompts")
    if not isinstance(prompts, dict):
        return [_json_issue("prompts_manifest_prompts_invalid", f"{path}#/prompts", "prompts manifest prompts must be an object")]
    for prompt_key, prompt_value in prompts.items():
        prompt_path = f"{path}#/prompts/{prompt_key}"
        if not isinstance(prompt_value, dict):
            issues.append(_json_issue("prompts_manifest_entry_invalid", prompt_path, "prompt manifest entry must be an object"))
            continue
        target = str(prompt_value.get("path") or "").strip()
        try:
            normalized_target = normalize_package_path(target)
        except ValueError:
            issues.append(_json_issue("prompts_manifest_path_invalid", f"{prompt_path}/path", "prompt manifest path is invalid"))
            continue
        if not normalized_target.startswith("prompts/"):
            issues.append(_json_issue("prompts_manifest_path_outside_prompts", f"{prompt_path}/path", "prompt manifest path must be under prompts/"))
        if normalized_target not in normalized_file_paths:
            issues.append(_json_issue("prompts_manifest_file_missing", normalized_target, "prompt manifest references a missing file"))
        if not str(prompt_value.get("purpose") or "").strip():
            issues.append(_json_issue("prompts_manifest_purpose_missing", f"{prompt_path}/purpose", "prompt manifest purpose is required"))
        if not str(prompt_value.get("required_feature_flag") or "").strip():
            issues.append(_json_issue("prompts_manifest_feature_flag_missing", f"{prompt_path}/required_feature_flag", "prompt manifest required_feature_flag is required"))
    return issues


def _validate_v2_example(value: Any, path: str) -> list[PortablePackageIssue]:
    issues = _schema_version(value, "clinical-example-input/v1", path)
    if issues:
        return issues
    assert isinstance(value, dict)
    for key in ("example_id", "input_kind"):
        if not str(value.get(key) or "").strip():
            issues.append(_json_issue("example_input_field_missing", f"{path}#/{key}", f"example input {key} is required"))
    if not isinstance(value.get("deidentified"), bool):
        issues.append(_json_issue("example_input_deidentified_invalid", f"{path}#/deidentified", "example input deidentified must be boolean"))
    return issues


def _validate_v2_expected_output(value: Any, path: str) -> list[PortablePackageIssue]:
    issues = _schema_version(value, "clinical-expected-output/v1", path)
    if issues:
        return issues
    assert isinstance(value, dict)
    if not str(value.get("example_id") or "").strip():
        issues.append(_json_issue("expected_output_example_id_missing", f"{path}#/example_id", "expected output example_id is required"))
    assertions = value.get("assertions")
    if not isinstance(assertions, list):
        return issues + [_json_issue("expected_output_assertions_invalid", f"{path}#/assertions", "expected output assertions must be a list")]
    for index, assertion in enumerate(assertions):
        assertion_path = f"{path}#/assertions/{index}"
        if not isinstance(assertion, dict):
            issues.append(_json_issue("expected_output_assertion_invalid", assertion_path, "expected output assertion must be an object"))
            continue
        if not str(assertion.get("assertion_id") or "").strip():
            issues.append(_json_issue("expected_output_assertion_id_missing", f"{assertion_path}/assertion_id", "expected output assertion_id is required"))
        if str(assertion.get("kind") or "").strip() not in _V2_EXPECTED_ASSERTION_KINDS:
            issues.append(_json_issue("expected_output_assertion_kind_unsupported", f"{assertion_path}/kind", "expected output assertion kind is unsupported"))
    return issues


def _validate_v2_scripts_policy(
    manifest: dict[str, Any],
    normalized_file_paths: set[str],
) -> list[PortablePackageIssue]:
    if not any(path.startswith("scripts/") for path in normalized_file_paths):
        return []
    policy = manifest.get("agent_policy")
    if not isinstance(policy, dict):
        return [PortablePackageIssue("package_scripts_require_sandbox_policy", "V2 packages with scripts must declare agent_policy.sandbox", "skill.pkg.json#/agent_policy")]
    sandbox = policy.get("sandbox")
    if not isinstance(sandbox, dict):
        return [PortablePackageIssue("package_scripts_require_sandbox_policy", "V2 packages with scripts must declare agent_policy.sandbox", "skill.pkg.json#/agent_policy/sandbox")]
    if str(sandbox.get("mode") or "").strip() not in {"sandbox", "isolated"}:
        return [PortablePackageIssue("package_scripts_require_sandbox_policy", "V2 package script sandbox mode is unsupported", "skill.pkg.json#/agent_policy/sandbox/mode")]
    return []


def _validate_v2_manifest_fields(manifest: dict[str, Any]) -> list[PortablePackageIssue]:
    source_version = manifest.get("source_version")
    if not isinstance(source_version, dict):
        return []

    issues: list[PortablePackageIssue] = []
    if not str(source_version.get("method_version") or "").strip():
        issues.append(PortablePackageIssue(
            "manifest_method_version_missing",
            "V2 manifest source_version.method_version is required",
            "skill.pkg.json#/source_version/method_version",
        ))
    method_compile_hash = str(source_version.get("method_compile_hash") or "").strip()
    if not method_compile_hash.startswith("sha256:"):
        issues.append(PortablePackageIssue(
            "manifest_method_compile_hash_missing",
            "V2 manifest source_version.method_compile_hash must use sha256: prefix",
            "skill.pkg.json#/source_version/method_compile_hash",
        ))
    return issues


def _is_v2_ppi_table_batch_manifest(manifest: dict[str, Any]) -> bool:
    method = manifest.get("method") if isinstance(manifest.get("method"), dict) else {}
    method_type = str(method.get("method_type") or method.get("review_type") or "").strip()
    return (
        str(manifest.get("schema_version") or "").strip() == PORTABLE_PACKAGE_SCHEMA_VERSION_V2
        and str(method.get("product_id") or "").strip() == "clinical_table_batch_review"
        and str(method.get("runtime_adapter") or "").strip() == "clinical_table_batch"
        and method_type == "ppi_medication_review"
    )


def _validate_non_empty_json_object(value: Any, path: str, *, code: str) -> list[PortablePackageIssue]:
    if not isinstance(value, dict) or not value:
        return [_json_issue(code, path, f"{path} must be a non-empty JSON object")]
    return []


def _validate_v2_ppi_dictionary_files(
    normalized_files: Mapping[str, bytes],
) -> list[PortablePackageIssue]:
    issues: list[PortablePackageIssue] = []

    drug_classes, value_issues = _loads_package_json(
        normalized_files,
        "source/clinical_dictionaries/drug_classes.json",
        "ppi_drug_classes",
    )
    issues.extend(value_issues)
    if not value_issues:
        issues.extend(_schema_version(drug_classes, "clinical-drug-classes/v1", "source/clinical_dictionaries/drug_classes.json"))
        classes = drug_classes.get("classes") if isinstance(drug_classes, dict) else None
        issues.extend(_validate_non_empty_json_object(
            classes,
            "source/clinical_dictionaries/drug_classes.json#/classes",
            code="ppi_drug_classes_empty",
        ))

    drug_master, value_issues = _loads_package_json(
        normalized_files,
        "source/clinical_dictionaries/drug_master.json",
        "ppi_drug_master",
    )
    issues.extend(value_issues)
    if not value_issues:
        issues.extend(_schema_version(drug_master, "clinical-drug-master/v1", "source/clinical_dictionaries/drug_master.json"))
        entries = drug_master.get("entries") if isinstance(drug_master, dict) else None
        if not isinstance(entries, list):
            issues.append(_json_issue(
                "ppi_drug_master_entries_invalid",
                "source/clinical_dictionaries/drug_master.json#/entries",
                "drug_master entries must be a list",
            ))

    dose_regimens, value_issues = _loads_package_json(
        normalized_files,
        "source/clinical_dictionaries/dose_regimens.json",
        "ppi_dose_regimens",
    )
    issues.extend(value_issues)
    if not value_issues:
        issues.extend(_schema_version(dose_regimens, "clinical-dose-regimens/v1", "source/clinical_dictionaries/dose_regimens.json"))
        entries = dose_regimens.get("entries") if isinstance(dose_regimens, dict) else None
        if not isinstance(entries, list):
            issues.append(_json_issue(
                "ppi_dose_regimens_entries_invalid",
                "source/clinical_dictionaries/dose_regimens.json#/entries",
                "dose_regimens entries must be a list",
            ))

    for file_name, schema_version, code_prefix in (
        ("sup_risk_factors.json", "clinical-sup-risk-factors/v1", "ppi_sup_risk_factors"),
        ("gastroprotection_risk_model.json", "clinical-gastroprotection-risk-model/v1", "ppi_gastroprotection_risk_model"),
        ("hp_eradication_regimens.json", "clinical-hp-eradication-regimens/v1", "ppi_hp_eradication_regimens"),
        ("special_population_guidance.json", "clinical-special-population-guidance/v1", "ppi_special_population_guidance"),
        ("administration_constraints.json", "clinical-administration-constraints/v1", "ppi_administration_constraints"),
        ("conditional_indications.json", "clinical-conditional-indications/v1", "ppi_conditional_indications"),
        ("negative_boundaries.json", "clinical-negative-boundaries/v1", "ppi_negative_boundaries"),
    ):
        path = f"source/clinical_dictionaries/{file_name}"
        payload, value_issues = _loads_package_json(normalized_files, path, code_prefix)
        issues.extend(value_issues)
        if value_issues:
            continue
        issues.extend(_schema_version(payload, schema_version, path))
        entries = payload.get("entries") if isinstance(payload, dict) else None
        if not isinstance(entries, list):
            issues.append(_json_issue(
                f"{code_prefix}_entries_invalid",
                f"{path}#/entries",
                f"{file_name} entries must be a list",
            ))

    indication_concepts, value_issues = _loads_package_json(
        normalized_files,
        "source/clinical_dictionaries/indication_concepts.json",
        "ppi_indication_concepts",
    )
    issues.extend(value_issues)
    if not value_issues:
        issues.extend(_schema_version(
            indication_concepts,
            "clinical-indication-concepts/v1",
            "source/clinical_dictionaries/indication_concepts.json",
        ))
        concepts = indication_concepts.get("concepts") if isinstance(indication_concepts, dict) else None
        issues.extend(_validate_non_empty_json_object(
            concepts,
            "source/clinical_dictionaries/indication_concepts.json#/concepts",
            code="ppi_indication_concepts_empty",
        ))

    dose_table, value_issues = _loads_package_json(
        normalized_files,
        "source/clinical_dictionaries/dose_table.json",
        "ppi_dose_table",
    )
    issues.extend(value_issues)
    if not value_issues:
        issues.extend(_schema_version(dose_table, "clinical-dose-table/v1", "source/clinical_dictionaries/dose_table.json"))
        if not isinstance(dose_table.get("entries"), list):
            issues.append(_json_issue(
                "ppi_dose_table_entries_invalid",
                "source/clinical_dictionaries/dose_table.json#/entries",
                "dose_table entries must be a list",
            ))

    ddi_catalog, value_issues = _loads_package_json(
        normalized_files,
        "source/clinical_dictionaries/ddi_catalog.json",
        "ppi_ddi_catalog",
    )
    issues.extend(value_issues)
    if not value_issues:
        issues.extend(_schema_version(ddi_catalog, "clinical-ddi-catalog/v1", "source/clinical_dictionaries/ddi_catalog.json"))
        coverage_status = str(ddi_catalog.get("coverage_status") or "").strip() if isinstance(ddi_catalog, dict) else ""
        if coverage_status not in _V2_DDI_COVERAGE_STATUSES:
            issues.append(_json_issue(
                "ppi_ddi_catalog_coverage_status_invalid",
                "source/clinical_dictionaries/ddi_catalog.json#/coverage_status",
                "DDI coverage_status is unsupported",
            ))
        if not isinstance(ddi_catalog.get("interacting_drugs"), list):
            issues.append(_json_issue(
                "ppi_ddi_catalog_interacting_drugs_invalid",
                "source/clinical_dictionaries/ddi_catalog.json#/interacting_drugs",
                "DDI catalog interacting_drugs must be a list",
            ))

    special_population, value_issues = _loads_package_json(
        normalized_files,
        "source/clinical_dictionaries/special_population_flags.json",
        "ppi_special_population_flags",
    )
    issues.extend(value_issues)
    if not value_issues:
        issues.extend(_schema_version(
            special_population,
            "clinical-special-population-flags/v1",
            "source/clinical_dictionaries/special_population_flags.json",
        ))
        if not isinstance(special_population.get("keywords"), list):
            issues.append(_json_issue(
                "ppi_special_population_keywords_invalid",
                "source/clinical_dictionaries/special_population_flags.json#/keywords",
                "special_population_flags keywords must be a list",
            ))
    return issues


def _validate_v2_payload_files(
    normalized_files: Mapping[str, bytes],
    manifest: dict[str, Any],
) -> list[PortablePackageIssue]:
    normalized_file_paths = set(normalized_files)
    issues: list[PortablePackageIssue] = []
    json_validators = {
        "source/input_contract.json": _validate_v2_input_contract,
        "source/parser_preset.json": _validate_v2_parser_preset,
        "source/rule_pack.json": _validate_v2_rule_pack,
        "source/authoring_meta.json": _validate_v2_authoring_meta,
        "signoff/clinical_signoff.json": _validate_v2_signoff,
    }
    for path, validator in json_validators.items():
        value, value_issues = _loads_package_json(normalized_files, path, path.replace("/", "_").replace(".", "_"))
        issues.extend(value_issues)
        if not value_issues:
            issues.extend(validator(value, path))

    known_limits = normalized_files.get("source/known_limits.md", b"").decode("utf-8", errors="ignore").strip()
    if not known_limits:
        issues.append(PortablePackageIssue("known_limits_empty", "source/known_limits.md must not be empty", "source/known_limits.md"))

    prompt_files = [path for path in normalized_file_paths if path.startswith("prompts/") and path != "prompts/manifest.json"]
    if prompt_files or "prompts/manifest.json" in normalized_file_paths:
        value, value_issues = _loads_package_json(normalized_files, "prompts/manifest.json", "prompts_manifest")
        issues.extend(value_issues)
        if not value_issues:
            issues.extend(_validate_v2_prompt_manifest(value, "prompts/manifest.json", normalized_file_paths))

    for path in sorted(normalized_file_paths):
        if path.startswith("examples/") and path.endswith(".input.json"):
            value, value_issues = _loads_package_json(normalized_files, path, "example_input")
            issues.extend(value_issues)
            if not value_issues:
                issues.extend(_validate_v2_example(value, path))
        if path.startswith("expected_outputs/") and path.endswith(".expected.json"):
            value, value_issues = _loads_package_json(normalized_files, path, "expected_output")
            issues.extend(value_issues)
            if not value_issues:
                issues.extend(_validate_v2_expected_output(value, path))

    issues.extend(_validate_v2_scripts_policy(manifest, normalized_file_paths))
    if _is_v2_ppi_table_batch_manifest(manifest):
        issues.extend(_validate_v2_ppi_dictionary_files(normalized_files))
    return issues


def validate_portable_manifest(
    manifest: Any,
    *,
    file_paths: Optional[set[str]] = None,
) -> list[PortablePackageIssue]:
    issues: list[PortablePackageIssue] = []
    if not isinstance(manifest, dict):
        return [PortablePackageIssue("manifest_not_object", "skill.pkg.json must be an object", "skill.pkg.json")]

    schema_version = str(manifest.get("schema_version") or "").strip()
    if not is_portable_package_schema_version(schema_version):
        issues.append(PortablePackageIssue("manifest_schema_unsupported", "manifest schema_version is unsupported", "skill.pkg.json"))
    if manifest.get("export_kind") != PORTABLE_PACKAGE_EXPORT_KIND:
        issues.append(PortablePackageIssue("manifest_export_kind_unsupported", "manifest export_kind is unsupported", "skill.pkg.json"))
    if manifest.get("export_mode") not in PORTABLE_PACKAGE_EXPORT_MODES:
        issues.append(PortablePackageIssue("manifest_export_mode_unsupported", "manifest export_mode is unsupported", "skill.pkg.json"))
    if str(manifest.get("pack_format") or "").strip() != "clinical_method_bundle":
        issues.append(PortablePackageIssue("manifest_pack_format_unsupported", "manifest pack_format must be clinical_method_bundle", "skill.pkg.json"))

    for key in ("source_environment", "source_skill", "source_version", "method", "dependencies"):
        if not isinstance(manifest.get(key), dict):
            issues.append(PortablePackageIssue(f"manifest_{key}_missing", f"manifest {key} must be an object", f"skill.pkg.json#/{key}"))
    if schema_version == PORTABLE_PACKAGE_SCHEMA_VERSION_V2:
        issues.extend(_validate_v2_manifest_fields(manifest))

    package_hash = str(manifest.get("package_hash") or "").strip()
    if not package_hash.startswith("sha256:"):
        issues.append(PortablePackageIssue("manifest_package_hash_missing", "manifest package_hash must use sha256: prefix", "skill.pkg.json#/package_hash"))

    files = manifest.get("files")
    manifest_paths: set[str] = set()
    if not isinstance(files, list):
        issues.append(PortablePackageIssue("manifest_files_not_list", "manifest files must be a list", "skill.pkg.json#/files"))
    else:
        for index, entry in enumerate(files):
            entry_path = f"skill.pkg.json#/files/{index}"
            if not isinstance(entry, dict):
                issues.append(PortablePackageIssue("manifest_file_entry_not_object", "manifest file entry must be an object", entry_path))
                continue
            try:
                path = normalize_package_path(str(entry.get("path") or ""))
            except ValueError:
                issues.append(PortablePackageIssue("manifest_file_path_invalid", "manifest file path is invalid", entry_path))
                continue
            if path in manifest_paths:
                issues.append(PortablePackageIssue("manifest_file_path_duplicate", "manifest file path is duplicated", path))
            manifest_paths.add(path)
            if not str(entry.get("sha256") or "").startswith("sha256:"):
                issues.append(PortablePackageIssue("manifest_file_hash_invalid", "manifest file sha256 must use sha256: prefix", path))

    dependencies = manifest.get("dependencies") if isinstance(manifest.get("dependencies"), dict) else {}
    for key, expected_prefix in (
        ("capabilities_file", "dependencies/"),
        ("kb_dependencies_file", "dependencies/"),
        ("runtime_dependencies_file", "dependencies/"),
        ("package_dependency_report_file", "dependencies/"),
    ):
        value = str(dependencies.get(key) or "").strip()
        if not value:
            issues.append(PortablePackageIssue(f"manifest_dependency_{key}_missing", f"manifest dependencies.{key} is required", f"skill.pkg.json#/dependencies/{key}"))
            continue
        try:
            path = normalize_package_path(value)
        except ValueError:
            issues.append(PortablePackageIssue(f"manifest_dependency_{key}_invalid", f"manifest dependencies.{key} path is invalid", f"skill.pkg.json#/dependencies/{key}"))
            continue
        if not path.startswith(expected_prefix):
            issues.append(PortablePackageIssue(f"manifest_dependency_{key}_outside_dependencies", f"manifest dependencies.{key} must point under dependencies/", path))

    if file_paths is not None:
        normalized_file_paths: set[str] = set()
        for raw_path in file_paths:
            try:
                normalized_file_paths.add(normalize_package_path(raw_path))
            except ValueError:
                issues.append(PortablePackageIssue("package_path_invalid", "package file path is invalid", str(raw_path)))
        for required in sorted(_required_files_for_schema(schema_version)):
            if required not in normalized_file_paths:
                issues.append(PortablePackageIssue("package_required_file_missing", "portable package required file is missing", required))
        if _is_v2_ppi_table_batch_manifest(manifest):
            for required in sorted(PPI_TABLE_BATCH_CLINICAL_DICTIONARY_FILES):
                if required not in normalized_file_paths:
                    issues.append(PortablePackageIssue(
                        "package_required_file_missing",
                        "portable package required file is missing",
                        required,
                    ))
        issues.extend(_validate_required_prefixes(normalized_file_paths, schema_version))
        for path in manifest_paths:
            if path not in normalized_file_paths:
                issues.append(PortablePackageIssue("manifest_file_missing_from_package", "manifest file entry is missing from package", path))

    return issues


def _loads_package_json(files: Mapping[str, bytes], path: str, code_prefix: str) -> tuple[Any, list[PortablePackageIssue]]:
    payload = files.get(path)
    if payload is None:
        return None, [PortablePackageIssue(f"{code_prefix}_missing", f"{path} is required", path)]
    try:
        return json.loads(payload.decode("utf-8")), []
    except Exception:  # noqa: BLE001
        return None, [PortablePackageIssue(f"{code_prefix}_invalid_json", f"{path} is not valid JSON", path)]


def validate_portable_package_files(files: Mapping[str, bytes]) -> list[PortablePackageIssue]:
    issues: list[PortablePackageIssue] = []
    normalized_files: dict[str, bytes] = {}
    for raw_path, payload in files.items():
        try:
            normalized_files[normalize_package_path(raw_path)] = payload
        except ValueError:
            issues.append(PortablePackageIssue("package_path_invalid", "package file path is invalid", str(raw_path)))

    manifest, manifest_issues = _loads_package_json(normalized_files, "skill.pkg.json", "package_manifest")
    checksums, checksum_issues = _loads_package_json(normalized_files, "checksums.json", "package_checksums")
    issues.extend(manifest_issues)
    issues.extend(checksum_issues)
    if isinstance(manifest, dict):
        issues.extend(validate_portable_manifest(manifest, file_paths=set(normalized_files)))
        if str(manifest.get("schema_version") or "").strip() == PORTABLE_PACKAGE_SCHEMA_VERSION_V2:
            issues.extend(_validate_v2_payload_files(normalized_files, manifest))
        expected_hash = str(manifest.get("package_hash") or "").strip()
        if expected_hash.startswith("sha256:"):
            actual_hash = compute_package_hash(normalized_files)
            if actual_hash != expected_hash:
                issues.append(PortablePackageIssue(
                    "package_hash_mismatch",
                    "package_hash does not match package file contents",
                    "skill.pkg.json#/package_hash",
                ))
    if isinstance(checksums, dict):
        issues.extend(validate_checksums_manifest(checksums, normalized_files))
    return issues


def portable_contract_payload() -> dict[str, Any]:
    return {
        "schema_version": PORTABLE_PACKAGE_SCHEMA_VERSION,
        "supported_schema_versions": sorted(PORTABLE_PACKAGE_SUPPORTED_SCHEMA_VERSIONS),
        "export_kind": PORTABLE_PACKAGE_EXPORT_KIND,
        "export_modes": sorted(PORTABLE_PACKAGE_EXPORT_MODES),
        "required_files": sorted(PORTABLE_PACKAGE_REQUIRED_FILES),
        "required_files_by_schema_version": {
            PORTABLE_PACKAGE_SCHEMA_VERSION: sorted(PORTABLE_PACKAGE_REQUIRED_FILES),
            PORTABLE_PACKAGE_SCHEMA_VERSION_V2: sorted(PORTABLE_PACKAGE_REQUIRED_FILES_V2),
        },
        "required_prefixes_by_schema_version": {
            PORTABLE_PACKAGE_SCHEMA_VERSION_V2: sorted(PORTABLE_PACKAGE_REQUIRED_PREFIXES_V2),
        },
        "conditional_required_files_by_schema_version": {
            PORTABLE_PACKAGE_SCHEMA_VERSION_V2: {
                "clinical_table_batch_review/ppi_medication_review": sorted(PPI_TABLE_BATCH_CLINICAL_DICTIONARY_FILES),
            },
        },
        "rule_pack_allowed_ops_by_schema_version": {
            PORTABLE_PACKAGE_SCHEMA_VERSION_V2: sorted(_V2_RULE_PACK_ALLOWED_OPS),
        },
        "checksums_schema_version": PORTABLE_CHECKSUMS_SCHEMA_VERSION,
    }
