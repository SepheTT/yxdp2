from __future__ import annotations

import json
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

from app.core.database import execute, fetch_one, loads_json
from app.services.launch_contract_service import infer_launch_contract
from app.services.chart_qc_cache_service import load_valid_consistency_gate
from app.services.library_access_service import check_user_can_read_doc
from app.services.portable_method_package_contract import validate_portable_package_files

from .chart_qc_catalog_library import load_catalog_metadata
from .models import ALLOWED_REVIEW_TYPES
from .publish_gate_errors import PublishGateError
from .registry import (
    LEGACY_NO_CATALOG,
    default_facts_contract_for_review_type,
    get_review_type_entry,
    is_chart_qc_compatible,
    method_run_assertion_review_types,
)

_NL_AUTHORING_SOURCE = "nl_clinical_method_authoring_v1"
_ALLOWED_SOURCE_TYPES = {"guideline_doc", "hospital_protocol", "clinical_experience"}
_METHOD_RUN_ASSERTION_REVIEW_TYPES = set(method_run_assertion_review_types())
_CHART_QC_REVIEW_TYPE = "chart_qc_case_review"
_CHART_QC_CAPABILITY = "chart_qc"
_CHART_QC_V2_CONTRACT = "chart_qc_inpatient_v2"
_FUTURE_AUTHORING_SOURCE = "medical_method_creator_v1"
_CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER = "clinical_table_batch"
_CLINICAL_TABLE_BATCH_REVIEW_TYPE = "ppi_medication_review"
_CLINICAL_TABLE_BATCH_PRODUCT_ID = "clinical_table_batch_review"
_CLINICAL_TABLE_BATCH_FACTS_CONTRACT = "ppi_prescription_facts_v1"
_CLINICAL_TABLE_BATCH_REPORT_TEMPLATE = "table_batch_report_v1"
_CLINICAL_TABLE_BATCH_REQUIRED_COLUMNS = {"patient_id", "medications.raw_name"}
_CLINICAL_TABLE_BATCH_FILE_TYPES = {"xlsx", "xls", "csv"}
_CLINICAL_TABLE_BATCH_PACKAGE_STATUSES = {"staged", "materialized"}
_CLINICAL_TABLE_BATCH_SUPPORTED_STATUS = "supported"
_APP_ROOT = Path(__file__).resolve().parents[2]


_COMPLETION_GATE_METADATA_COLUMNS = ("output_object_types_json", "evidence_convergence_json")


def _completion_gate_version_meta(conn, version: dict[str, Any]) -> dict[str, Any]:
    """Version metadata the completion resolver needs, filling gaps from the row.

    Publish callers prefetch different column sets, so a column the caller did
    not select must be read rather than defaulted — defaulting it away would
    hide a mandatory family validator.
    """
    from app.services.launch_contract_service import build_completion_version_meta

    version = dict(version or {})
    missing = [column for column in _COMPLETION_GATE_METADATA_COLUMNS if column not in version]
    version_id = str(version.get("skill_version_id") or "").strip()
    if missing and conn is not None and version_id:
        row = fetch_one(
            conn,
            f"SELECT {', '.join(missing)} FROM skill_versions WHERE skill_version_id = %s",
            (version_id,),
        )
        for column in missing:
            version[column] = (row or {}).get(column)
    return build_completion_version_meta(version)


def assert_child_completion_contract(
    conn,
    version: dict[str, Any],
    *,
    caller: str = "",
) -> str:
    """Shared Default-Agent child completion gate. Returns the resolved status.

    Every path that flips a version to published/active calls this, so a package
    import or bootstrap cannot mint a delegatable Child that the publish API
    would have rejected.

    Boundary: a version that never declared a v3 contract stays publishable and
    keeps its existing manual/direct entry. It is simply not delegatable — the
    authoritative resolver reports ``legacy_v2``/``missing`` at read, run and
    delegate time. What is rejected here is a version that opts into v3 and then
    fails it: a malformed completion block, an artifact surface declared v3
    without an artifact completion, a format or validator with no deterministic
    host owner, or a structured JSON deliverable whose mandatory family
    validator is not connected.
    """
    from app.services.launch_contract_service import (
        COMPLETION_STATUS_INVALID,
        COMPLETION_STATUS_VALIDATOR_UNAVAILABLE,
        resolve_completion_contract,
    )

    from app.services.patient_record_publish_service import assert_encounter_publish_ready
    from app.services.skill_rule_basis_service import validate_rule_declaration
    rule_version = dict(version or {})
    # Imported/rollback callers may prefetch a subset. Never infer absent config.
    if 'skill_config_json' not in rule_version and 'skill_config' not in rule_version and conn is not None and rule_version.get('skill_version_id'):
        row = fetch_one(conn, 'SELECT skill_config_json,output_schema_json,logic_notes,bundle_root_path FROM skill_versions WHERE skill_version_id=%s',
            (rule_version['skill_version_id'],))
        rule_version.update(row or {})
    try:
        validate_rule_declaration(rule_version)
        assert_encounter_publish_ready(conn, version or {})
    except ValueError as exc:
        raise PublishGateError(str(exc), {"caller": caller}) from exc

    resolution = resolve_completion_contract(
        (version or {}).get("launch_contract_json"),
        version_meta=_completion_gate_version_meta(conn, version or {}),
    )
    if resolution.status == COMPLETION_STATUS_INVALID:
        raise PublishGateError(
            "rejected_completion_contract_invalid",
            {"detail": resolution.detail, "caller": caller},
            legacy_message=f"rejected_completion_contract_invalid: {resolution.detail}",
        )
    if resolution.status == COMPLETION_STATUS_VALIDATOR_UNAVAILABLE:
        raise PublishGateError(
            "rejected_completion_validator_unavailable",
            {"detail": resolution.detail, "caller": caller},
            legacy_message=f"rejected_completion_validator_unavailable: {resolution.detail}",
        )
    return resolution.status


def _load_publish_version(
    conn,
    skill_id: str,
    version_id: str,
    *,
    prefetched_version: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    version = prefetched_version or fetch_one(
        conn,
        """
        SELECT skill_version_id, skill_id, authoring_source, source_type, method_source_doc_id, source_doc_ids_json,
               method_version, method_compile_hash, last_dryrun_run_id, dryrun_approved_at,
               reasoning_schema_json, runtime_adapter, section_schema_json, facts_contract_json,
               report_template_json, facts_contract_id, catalog_id, catalog_version, catalog_hash,
               report_template_id, authoring_bundle_json, launch_contract_json,
               compiled_dsl_json, package_id
          FROM skill_versions
         WHERE skill_version_id = %s AND skill_id = %s
        """,
        (version_id, skill_id),
    )
    if not version:
        raise PublishGateError("version_not_found")
    return dict(version)

def _load_publish_skill(
    conn,
    skill_id: str,
    *,
    prefetched_skill: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    skill = prefetched_skill or fetch_one(
        conn,
        """
        SELECT skill_id, skill_code, applicable_review_type, capability_type
          FROM skills
         WHERE skill_id = %s
        """,
        (skill_id,),
    ) or {}
    return dict(skill)


def _deep_get(mapping: dict[str, Any], *path: str) -> Any:
    current: Any = mapping
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _table_batch_bundle(version: dict[str, Any]) -> dict[str, Any]:
    return _json_mapping(version.get("authoring_bundle_json"))


def _table_batch_bundle_value(bundle: dict[str, Any], key: str) -> str:
    for value in (
        bundle.get(key),
        _deep_get(bundle, "capability_bundle", key),
    ):
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _table_batch_contract_id(version: dict[str, Any], bundle: dict[str, Any]) -> str:
    parsed = _json_mapping(version.get("facts_contract_json"))
    for value in (
        version.get("facts_contract_id"),
        parsed.get("contract_id"),
        _table_batch_bundle_value(bundle, "facts_contract_preset"),
    ):
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _table_batch_report_template_id(version: dict[str, Any], bundle: dict[str, Any]) -> str:
    parsed = _json_mapping(version.get("report_template_json"))
    for value in (
        version.get("report_template_id"),
        parsed.get("template_id"),
        parsed.get("report_template_id"),
        _table_batch_bundle_value(bundle, "report_template_preset"),
    ):
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _table_batch_parser_preset(bundle: dict[str, Any]) -> dict[str, Any]:
    parser = bundle.get("parser_preset")
    if not isinstance(parser, dict):
        parser = _deep_get(bundle, "capability_bundle", "parser_preset")
    return parser if isinstance(parser, dict) else {}


def _table_batch_support_status(bundle: dict[str, Any]) -> str:
    return str(bundle.get("support_status") or "").strip().lower()


def _load_package_files_from_root(root_path: str) -> dict[str, bytes]:
    root = Path(str(root_path or "")).resolve()
    app_root = _APP_ROOT.resolve()
    if root != app_root and app_root not in root.parents:
        raise PublishGateError("clinical_table_batch_supported_package_outside_app_root")
    if not root.exists() or not root.is_dir():
        raise PublishGateError("clinical_table_batch_supported_package_bundle_missing")
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _load_supported_package(conn, version: dict[str, Any], bundle: dict[str, Any]) -> tuple[dict[str, Any], dict[str, bytes]]:
    del bundle
    package_id = str(version.get("package_id") or "").strip()
    if not package_id:
        raise PublishGateError("clinical_table_batch_supported_package_id_missing")
    package = fetch_one(
        conn,
        """
        SELECT package_id, import_status, compatibility_status, bundle_root_path, manifest_json
          FROM skill_packages
         WHERE package_id = %s
        """,
        (package_id,),
    )
    if not package:
        raise PublishGateError("clinical_table_batch_supported_package_unavailable")
    if str(package.get("import_status") or "").strip() not in _CLINICAL_TABLE_BATCH_PACKAGE_STATUSES:
        raise PublishGateError("clinical_table_batch_supported_package_unavailable")
    if str(package.get("compatibility_status") or "").strip() != "compatible":
        raise PublishGateError("clinical_table_batch_supported_package_unavailable")

    package_manifest = _json_mapping(package.get("manifest_json"))
    package_hash = str(package_manifest.get("package_hash") or "").strip()
    if not package_hash.startswith("sha256:"):
        raise PublishGateError("clinical_table_batch_supported_package_hash_missing")

    files = _load_package_files_from_root(str(package.get("bundle_root_path") or ""))
    issues = validate_portable_package_files(files)
    if issues:
        codes = ",".join(issue.code for issue in issues)
        raise PublishGateError("clinical_table_batch_supported_package_invalid", {"codes": codes})
    file_manifest = _json_mapping(files.get("skill.pkg.json", b"").decode("utf-8", errors="ignore"))
    if file_manifest.get("schema_version") != "portable-skill-package/v2":
        raise PublishGateError("clinical_table_batch_supported_package_invalid", {"subtype": "schema"})
    if str(file_manifest.get("package_hash") or "").strip() != package_hash:
        raise PublishGateError("clinical_table_batch_supported_package_hash_mismatch")
    return package_manifest, files


def _supported_package_signoff(files: dict[str, bytes]) -> dict[str, Any]:
    payload = files.get("signoff/clinical_signoff.json")
    if not payload:
        raise PublishGateError("clinical_table_batch_supported_signoff_missing")
    signoff = _json_mapping(payload.decode("utf-8", errors="ignore"))
    if signoff.get("product_validation_status") != "approved":
        raise PublishGateError("clinical_table_batch_supported_product_signoff_required")
    if signoff.get("clinical_decision_status") != "approved":
        raise PublishGateError("clinical_table_batch_supported_clinical_signoff_required")
    return signoff


def _validate_supported_known_limits(files: dict[str, bytes]) -> None:
    known_limits = files.get("source/known_limits.md", b"").decode("utf-8", errors="ignore").strip()
    if not known_limits:
        raise PublishGateError("clinical_table_batch_supported_known_limits_missing")


def _validate_supported_script_policy(manifest: dict[str, Any], files: dict[str, bytes]) -> None:
    if not any(path.startswith("scripts/") for path in files):
        return
    sandbox_mode = str(_deep_get(manifest, "agent_policy", "sandbox", "mode") or "").strip()
    if sandbox_mode not in {"sandbox", "isolated"}:
        raise PublishGateError("clinical_table_batch_supported_unapproved_scripts")


def _table_batch_active_rule_ids(version: dict[str, Any]) -> list[str]:
    compiled = _json_mapping(version.get("compiled_dsl_json"))
    rules = compiled.get("rules") if isinstance(compiled, dict) else None
    rule_ids: list[str] = []
    for rule in rules if isinstance(rules, list) else []:
        if not isinstance(rule, dict):
            continue
        if rule.get("runtime_enabled") is False or rule.get("emits_finding") is False:
            continue
        if not isinstance(rule.get("evaluation"), dict):
            continue
        rule_id = str(rule.get("rule_id") or "").strip()
        if rule_id:
            rule_ids.append(rule_id)
    return sorted(set(rule_ids))


def _validate_supported_kb_source_mapping(conn, version: dict[str, Any]) -> None:
    rule_ids = _table_batch_active_rule_ids(version)
    if not rule_ids:
        raise PublishGateError("clinical_table_batch_supported_rule_refs_missing")
    row = fetch_one(
        conn,
        """
        SELECT COUNT(DISTINCT rule_id) AS mapped_count
          FROM rule_asset_sources
         WHERE rule_id = ANY(%s)
           AND (
                kb_doc_id IS NOT NULL
                OR source_file_id IS NOT NULL
                OR NULLIF(source_text, '') IS NOT NULL
           )
        """,
        (rule_ids,),
    ) or {}
    if int(row.get("mapped_count") or 0) != len(rule_ids):
        raise PublishGateError("clinical_table_batch_supported_kb_source_mapping_missing")


def _validate_supported_fixture_approval(conn, version: dict[str, Any]) -> None:
    run_id = str(version.get("last_dryrun_run_id") or "").strip()
    if not run_id:
        raise PublishGateError("clinical_table_batch_supported_fixture_approval_missing")
    dryrun = fetch_one(
        conn,
        """
        SELECT run_id, skill_version_id, method_compile_hash, fixture_set_hash, dryrun_status, approved_at
          FROM method_dryrun_runs
         WHERE run_id = %s
           AND dryrun_status = 'approved'
           AND approved_at IS NOT NULL
        """,
        (run_id,),
    )
    if not dryrun:
        raise PublishGateError("clinical_table_batch_supported_fixture_approval_missing")
    if str(dryrun.get("skill_version_id") or "").strip() != str(version.get("skill_version_id") or "").strip():
        raise PublishGateError("clinical_table_batch_supported_fixture_approval_missing")
    if str(dryrun.get("method_compile_hash") or "").strip() != str(version.get("method_compile_hash") or "").strip():
        raise PublishGateError("clinical_table_batch_supported_fixture_hash_mismatch")
    if not str(dryrun.get("fixture_set_hash") or "").strip():
        raise PublishGateError("clinical_table_batch_supported_fixture_approval_missing")


def _validate_clinical_table_batch_supported_publish(
    conn,
    version: dict[str, Any],
    bundle: dict[str, Any],
) -> None:
    if not str(version.get("method_version") or "").strip():
        raise PublishGateError("clinical_table_batch_supported_method_version_missing")
    if not str(version.get("method_compile_hash") or "").strip():
        raise PublishGateError("clinical_table_batch_supported_method_compile_hash_missing")
    manifest, files = _load_supported_package(conn, version, bundle)
    _validate_supported_known_limits(files)
    _validate_supported_script_policy(manifest, files)
    _supported_package_signoff(files)
    _validate_supported_kb_source_mapping(conn, version)
    _validate_supported_fixture_approval(conn, version)


def validate_clinical_table_batch_publish(
    conn,
    skill: dict[str, Any],
    version: dict[str, Any],
) -> None:
    """Validate clinical_table_batch versions by frozen runtime contract.

    Dispatch is intentionally runtime_adapter-first: once a version declares the
    clinical_table_batch adapter, this product gate owns the checks instead of
    falling through to NL/chart_qc/manual authoring-source gates. The launch
    contract check below re-derives the canonical CTB contract; it is a sanity
    anchor for runtime invariants, not a validator for arbitrary stored JSON.
    """
    if str(version.get("runtime_adapter") or "").strip() != _CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        raise PublishGateError("clinical_table_batch_runtime_adapter_required")
    if str(skill.get("applicable_review_type") or "").strip() != _CLINICAL_TABLE_BATCH_REVIEW_TYPE:
        raise PublishGateError("clinical_table_batch_review_type_invalid")

    bundle = _table_batch_bundle(version)
    product_id = str(bundle.get("product_id") or "").strip()
    if product_id != _CLINICAL_TABLE_BATCH_PRODUCT_ID:
        raise PublishGateError("clinical_table_batch_product_id_invalid")
    if _table_batch_contract_id(version, bundle) != _CLINICAL_TABLE_BATCH_FACTS_CONTRACT:
        raise PublishGateError("clinical_table_batch_facts_contract_invalid")
    if _table_batch_report_template_id(version, bundle) != _CLINICAL_TABLE_BATCH_REPORT_TEMPLATE:
        raise PublishGateError("clinical_table_batch_report_template_invalid")

    parser = _table_batch_parser_preset(bundle)
    column_mapping = parser.get("column_mapping") if isinstance(parser, dict) else None
    if not isinstance(column_mapping, dict):
        raise PublishGateError("clinical_table_batch_parser_preset_missing")
    if not _CLINICAL_TABLE_BATCH_REQUIRED_COLUMNS.issubset(set(column_mapping.keys())):
        raise PublishGateError("clinical_table_batch_parser_required_columns_missing")

    reasoning_schema = loads_json(version.get("reasoning_schema_json"), None)
    contract = infer_launch_contract(skill=skill, version=version, reasoning_schema=reasoning_schema)
    if contract.get("result_surface") != "table_batch_report":
        raise PublishGateError("clinical_table_batch_launch_contract_invalid")
    if set(contract.get("accepts_file_types") or []) != _CLINICAL_TABLE_BATCH_FILE_TYPES:
        raise PublishGateError("clinical_table_batch_launch_contract_invalid")
    if not contract.get("requires_upload") or contract.get("max_files_per_run") != 1:
        raise PublishGateError("clinical_table_batch_launch_contract_invalid")
    if not contract.get("needs_kb_docs") or not contract.get("needs_rule_assets"):
        raise PublishGateError("clinical_table_batch_launch_contract_invalid")
    if contract.get("uses_legacy_rule_reasoner") or contract.get("needs_case_pdf"):
        raise PublishGateError("clinical_table_batch_launch_contract_invalid")
    if _table_batch_support_status(bundle) == _CLINICAL_TABLE_BATCH_SUPPORTED_STATUS:
        _validate_clinical_table_batch_supported_publish(conn, version, bundle)


def _check_production_doc_policy(row: dict[str, Any]) -> bool:
    kb_tier = row.get("kb_tier")
    visibility_scope = row.get("visibility_scope")
    if kb_tier == "personal":
        return False
    if kb_tier is None and visibility_scope == "user":
        return False
    return True


def _validate_nl_publish_context(
    conn,
    version: dict[str, Any],
    skill: dict[str, Any],
    *,
    user_id: str,
    is_admin: bool,
    allow_clinical_experience_draft_only: bool = False,
) -> None:
    authoring_source = str(version.get("authoring_source") or "manual").strip() or "manual"
    if authoring_source != _NL_AUTHORING_SOURCE:
        raise PublishGateError("authoring_source_not_nl")

    # Lazy import: pipeline.py imports publish_gate at module load, importing
    # NL_AUTHORING_SUPPORTED_REVIEW_TYPES at the top of this file would create
    # a circular import.
    from .pipeline import NL_AUTHORING_SUPPORTED_REVIEW_TYPES

    review_type = str(skill.get("applicable_review_type") or "").strip()
    if review_type not in ALLOWED_REVIEW_TYPES:
        raise PublishGateError("applicable_review_type_not_allowed")
    if review_type not in NL_AUTHORING_SUPPORTED_REVIEW_TYPES:
        raise PublishGateError("applicable_review_type_not_supported_by_nl_authoring")
    registry_entry = get_review_type_entry(review_type)
    if registry_entry and registry_entry.publish_gate == "never":
        raise PublishGateError("method_type_not_publishable")

    if str(version.get("runtime_adapter") or "") != "clinical_case":
        raise PublishGateError(
            "canonical_contract_violation",
            {"violation": "runtime_adapter must be clinical_case"},
        )
    if not version.get("method_version"):
        raise PublishGateError("audit_field_missing", {"field": "method_version"})
    if not version.get("method_compile_hash"):
        raise PublishGateError("audit_field_missing", {"field": "method_compile_hash"})

    source_type = str(version.get("source_type") or "").strip()
    if source_type not in _ALLOWED_SOURCE_TYPES:
        raise PublishGateError("source_type_invalid")

    doc_ids = loads_json(version.get("source_doc_ids_json"), [])
    if source_type != "clinical_experience":
        primary_doc_id = str(version.get("method_source_doc_id") or "").strip()
        if not primary_doc_id:
            raise PublishGateError("audit_field_missing", {"field": "method_source_doc_id"})
        if not doc_ids:
            raise PublishGateError("audit_field_missing", {"field": "source_doc_ids"})
        if primary_doc_id not in doc_ids:
            raise PublishGateError(
                "audit_invariant_violation",
                {"invariant": "method_source_doc_id not in source_doc_ids_json"},
            )
        for doc_id in doc_ids:
            row = fetch_one(
                conn,
                """
                SELECT doc_id, kb_tier, visibility_scope
                  FROM kb_documents WHERE doc_id = %s
                """,
                (doc_id,),
            )
            if not row or not check_user_can_read_doc(conn, user_id=user_id, is_admin=is_admin, doc_id=doc_id):
                raise PublishGateError("audit_invariant_violation", {"invariant": "source_doc_access_changed"})
            if not _check_production_doc_policy(row):
                raise PublishGateError("audit_invariant_violation", {"invariant": "source_doc_access_changed"})
    else:
        if version.get("method_source_doc_id") or doc_ids:
            raise PublishGateError(
                "audit_invariant_violation",
                {"invariant": "clinical_experience must have empty doc fields"},
            )

    if not version.get("last_dryrun_run_id") or not version.get("dryrun_approved_at"):
        raise PublishGateError("dryrun_not_approved")

    if review_type in _METHOD_RUN_ASSERTION_REVIEW_TYPES:
        from .dryrun_service import build_method_run_assertion

        # Recompute at publish time so finding/evidence edits after approve
        # cannot ship on a stale dryrun_approved_at stamp.
        assertion = build_method_run_assertion(conn, run_id=str(version.get("last_dryrun_run_id") or ""))
        if str(assertion.get("skill_id") or "") != str(skill.get("skill_id") or ""):
            raise PublishGateError("dryrun_run_mismatch")
        if str(assertion.get("skill_version_id") or "") != str(version.get("skill_version_id") or ""):
            raise PublishGateError("dryrun_run_version_mismatch")
        if assertion.get("status") != "succeeded":
            reasons = ",".join(str(item) for item in (assertion.get("blocking_reasons") or []))
            raise PublishGateError("method_run_assertion_failed", {"reasons": reasons or "unknown"})

    if source_type == "clinical_experience" and not allow_clinical_experience_draft_only:
        raise PublishGateError("clinical_experience_production_forbidden")


def _json_mapping(value: Any) -> dict[str, Any]:
    if not value:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _resolve_contract_id(version: dict[str, Any], skill: dict[str, Any]) -> tuple[str | None, str]:
    column_value = str(version.get("facts_contract_id") or "").strip()
    if column_value:
        return column_value, "column"

    raw = version.get("facts_contract_json")
    parsed = _json_mapping(raw)
    if parsed.get("contract_id"):
        return str(parsed["contract_id"]), "json_fallback"

    review_type = str(skill.get("applicable_review_type") or "").strip()
    catalog_id = str(version.get("catalog_id") or "").strip()
    if catalog_id and catalog_id != LEGACY_NO_CATALOG:
        default_contract = default_facts_contract_for_review_type(review_type)
        if default_contract:
            return str(default_contract), "compatibility_default"
    entry = get_review_type_entry(review_type)
    default_contract = getattr(entry, "facts_contract_id", None)
    if default_contract:
        return str(default_contract), "registry_default"
    return None, "unknown"


def _validate_chart_qc_v2_consistency_gate(conn, version: dict[str, Any], *, contract_id: str | None) -> None:
    if contract_id != _CHART_QC_V2_CONTRACT:
        return
    if not str(version.get("catalog_hash") or "").strip():
        raise PublishGateError("rejected_v2_requires_catalog_hash")
    run_id = str(version.get("last_dryrun_run_id") or "").strip()
    if not run_id:
        raise PublishGateError("rejected_consistency_gate_missing")
    dryrun = fetch_one(
        conn,
        """
        SELECT run_id, skill_version_id, catalog_hash, facts_contract_id, report_template_id,
               method_compile_hash, fixture_set_hash, llm_seed_support, dryrun_status, approved_at
          FROM method_dryrun_runs
         WHERE run_id = %s
           AND dryrun_status = 'approved'
           AND approved_at IS NOT NULL
        """,
        (run_id,),
    )
    if not dryrun:
        raise PublishGateError("rejected_consistency_gate_missing")
    if str(dryrun.get("skill_version_id") or "") != str(version.get("skill_version_id") or ""):
        raise PublishGateError("rejected_dryrun_hash_mismatch")
    expected_pairs = (
        ("catalog_hash", version.get("catalog_hash")),
        ("facts_contract_id", contract_id),
        ("report_template_id", version.get("report_template_id")),
        ("method_compile_hash", version.get("method_compile_hash")),
    )
    for key, expected in expected_pairs:
        normalized_expected = str(expected or "").strip()
        if not normalized_expected:
            raise PublishGateError("rejected_v2_hash_field_missing")
        if str(dryrun.get(key) or "").strip() != normalized_expected:
            raise PublishGateError("rejected_dryrun_hash_mismatch")
    if str(dryrun.get("llm_seed_support") or "").strip() == "supported":
        return
    fixture_hash = str(dryrun.get("fixture_set_hash") or "").strip()
    if not fixture_hash:
        raise PublishGateError("rejected_consistency_gate_missing")
    gate = load_valid_consistency_gate(
        conn,
        skill_version_id=str(version.get("skill_version_id") or ""),
        catalog_hash=str(version.get("catalog_hash") or "").strip() or None,
        fixture_set_hash_value=fixture_hash,
    )
    if not gate:
        raise PublishGateError("rejected_consistency_gate_missing")


def _resolve_catalog_id(version: dict[str, Any], contract_id: str | None) -> str | None:
    catalog_id = str(version.get("catalog_id") or "").strip()
    if catalog_id:
        return catalog_id
    if contract_id in {"chart_qc_inpatient_v1", "shandong_chart_qc_v1"}:
        return LEGACY_NO_CATALOG
    return None


def _resolve_report_template_id(version: dict[str, Any], skill: dict[str, Any], contract_id: str | None) -> str | None:
    column_value = str(version.get("report_template_id") or "").strip()
    if column_value:
        return column_value
    parsed = _json_mapping(version.get("report_template_json"))
    for key in ("template_id", "report_template_id"):
        if parsed.get(key):
            return str(parsed[key])
    if _is_chart_qc(skill):
        if contract_id == "shandong_chart_qc_v1":
            return "shandong_chart_qc_v1"
        return "chart_qc_inpatient_v1"
    return None


def _validate_chart_qc_compatibility(version: dict[str, Any], skill: dict[str, Any], contract_id: str | None) -> None:
    review_type = str(skill.get("applicable_review_type") or "").strip()
    catalog_id = _resolve_catalog_id(version, contract_id)
    report_template_id = _resolve_report_template_id(version, skill, contract_id)
    if not contract_id or not report_template_id:
        raise PublishGateError("rejected_compatibility_matrix_violation")
    if not is_chart_qc_compatible(
        review_type=review_type,
        catalog_id=catalog_id,
        facts_contract_id=contract_id,
        report_template_id=report_template_id,
        include_legacy=True,
    ):
        raise PublishGateError("rejected_compatibility_matrix_violation")
    if contract_id == _CHART_QC_V2_CONTRACT and catalog_id and catalog_id != LEGACY_NO_CATALOG:
        metadata = load_catalog_metadata(catalog_id)
        production_status = str(metadata.summary.get("production_status") or "").strip()
        clinical_signoff = str(metadata.summary.get("clinical_signoff") or "").strip()
        if production_status != "published" or clinical_signoff not in {"signed", "approved"}:
            raise PublishGateError("rejected_catalog_not_production_ready")


def _is_chart_qc(skill: dict[str, Any]) -> bool:
    return (
        str(skill.get("applicable_review_type") or "").strip() == _CHART_QC_REVIEW_TYPE
        or str(skill.get("capability_type") or "").strip() == _CHART_QC_CAPABILITY
    )


@lru_cache(maxsize=1)
def _legacy_chart_qc_allowlist() -> list[dict[str, Any]]:
    path = Path(__file__).with_name("legacy_chart_qc_publish_allowlist.yaml")
    if not path.exists():
        return []
    try:
        import yaml

        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception:
        return []
    entries = payload.get("entries") if isinstance(payload, dict) else None
    return [entry for entry in entries or [] if isinstance(entry, dict)]


def _legacy_chart_qc_allowed(skill: dict[str, Any], contract_id: str | None) -> bool:
    skill_id = str(skill.get("skill_id") or "").strip()
    skill_code = str(skill.get("skill_code") or "").strip()
    contract_key = f"contract:{contract_id}" if contract_id else ""
    for entry in _legacy_chart_qc_allowlist():
        key = str(entry.get("skill_code_or_id") or "").strip()
        if key not in {skill_id, skill_code, contract_key}:
            continue
        entry_contract = str(entry.get("contract_id") or "").strip()
        if entry_contract and contract_id and entry_contract != contract_id:
            continue
        if "legacy_republish_only" not in set(entry.get("allowed_bypass") or []):
            continue
        return True
    return False


def record_publish_attempt(
    conn,
    *,
    skill_id: str,
    skill_version_id: str | None,
    caller: str,
    authoring_source: str | None,
    decision: str,
    contract_id_source: str | None,
    contract_id: str | None,
    reject_reason: str | None,
    attempted_by: str | None,
) -> None:
    if attempted_by:
        user = fetch_one(conn, "SELECT user_id FROM users WHERE user_id = %s", (attempted_by,))
        if not user:
            attempted_by = None
    execute(
        conn,
        """
        INSERT INTO publish_attempt_audit(
          attempt_id, skill_id, skill_version_id, caller, authoring_source,
          decision, contract_id_source, contract_id, reject_reason, attempted_by, ts
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())
        """,
        (
            f"pa_{uuid.uuid4().hex}",
            skill_id,
            skill_version_id,
            caller,
            authoring_source,
            decision,
            contract_id_source,
            contract_id,
            reject_reason,
            attempted_by,
        ),
    )


def validate_skill_publish(
    conn,
    skill_id: str,
    version_id: str,
    *,
    caller: str = "publish_version_internal",
    user_id: str,
    is_admin: bool,
    prefetched_version: Optional[dict[str, Any]] = None,
    prefetched_skill: Optional[dict[str, Any]] = None,
) -> None:
    version = _load_publish_version(
        conn,
        skill_id,
        version_id,
        prefetched_version=prefetched_version,
    )
    skill = _load_publish_skill(conn, skill_id, prefetched_skill=prefetched_skill)
    authoring_source = str(version.get("authoring_source") or "manual").strip() or "manual"
    contract_id, contract_id_source = _resolve_contract_id(version, skill)
    decision = "allowed"
    reject_reason: str | None = None
    try:
        chart_qc = _is_chart_qc(skill)
        # Runs before every branch below, including the clinical table-batch
        # early return, so no publish route can skip the completion gate.
        assert_child_completion_contract(conn, version, caller=caller)
        if str(version.get("runtime_adapter") or "").strip() == _CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
            validate_clinical_table_batch_publish(conn, skill, version)
            return
        if caller == "publish_listing" and chart_qc:
            raise PublishGateError("rejected_chart_qc_listing_forbidden")
        if caller in {"rollback_skill", "alert_promote_to_published"} and chart_qc:
            raise PublishGateError("internal_transition_requires_explicit_review")
        if authoring_source == _NL_AUTHORING_SOURCE:
            _validate_nl_publish_context(
                conn,
                version,
                skill,
                user_id=user_id,
                is_admin=is_admin,
                allow_clinical_experience_draft_only=False,
            )
            if chart_qc:
                _validate_chart_qc_compatibility(version, skill, contract_id)
                _validate_chart_qc_v2_consistency_gate(conn, version, contract_id=contract_id)
        elif authoring_source == _FUTURE_AUTHORING_SOURCE:
            raise PublishGateError("rejected_authoring_source_not_implemented")
        elif authoring_source == "manual":
            if chart_qc and contract_id == _CHART_QC_V2_CONTRACT:
                raise PublishGateError("rejected_v2_requires_nl_authoring")
            if chart_qc:
                _validate_chart_qc_compatibility(version, skill, contract_id)
            if chart_qc and not _legacy_chart_qc_allowed(skill, contract_id):
                raise PublishGateError("rejected_chart_qc_manual_requires_legacy_allowlist")
        else:
            raise PublishGateError("rejected_authoring_source_unknown")
    except ValueError as exc:
        decision = "rejected"
        reject_reason = str(exc)
        raise
    finally:
        record_publish_attempt(
            conn,
            skill_id=skill_id,
            skill_version_id=version_id,
            caller=caller,
            authoring_source=authoring_source,
            decision=decision,
            contract_id_source=contract_id_source,
            contract_id=contract_id,
            reject_reason=reject_reason,
            attempted_by=user_id,
        )


def validate_nl_authored_publish(
    conn,
    skill_id: str,
    version_id: str,
    *,
    user_id: str,
    is_admin: bool,
    prefetched_version: Optional[dict[str, Any]] = None,
    prefetched_skill: Optional[dict[str, Any]] = None,
) -> None:
    version = _load_publish_version(
        conn,
        skill_id,
        version_id,
        prefetched_version=prefetched_version,
    )
    authoring_source = str(version.get("authoring_source") or "manual").strip() or "manual"
    if authoring_source != _NL_AUTHORING_SOURCE:
        raise PublishGateError("authoring_source_not_nl")
    validate_skill_publish(
        conn,
        skill_id,
        version_id,
        caller="publish_version_internal",
        user_id=user_id,
        is_admin=is_admin,
        prefetched_version=version,
        prefetched_skill=prefetched_skill,
    )


__all__ = [
    "record_publish_attempt",
    "validate_clinical_table_batch_publish",
    "validate_skill_publish",
    "validate_nl_authored_publish",
    "_load_publish_skill",
    "_load_publish_version",
    "_validate_nl_publish_context",
]
