from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.core.database import dumps_json, execute, fetch_one, utc_now_iso
from app.services.launch_contract_service import infer_launch_contract
from app.services.portable_method_package_contract import validate_portable_package_files
from app.services.skill_authoring_service import load_facts_contract_preset, load_report_template_preset
from app.services.skill_package_service import create_skill_package
from app.services.skill_service import create_skill, create_skill_version
from app.services.skill_normalizer.registry import get_registry_entry
from app.services.skill_normalizer.product_registry_v1 import get_product_entry
from app.skills_runtime.prescription_review_engine.facts import CLINICAL_DICTIONARY_FILES

_CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER = "clinical_table_batch"
_APP_ROOT = Path(__file__).resolve().parents[2]
_CANONICAL_PACKAGE_AVAILABLE_STATUSES = {"staged", "materialized"}

_PPI_TABLE_BATCH_PARSER_PRESET: dict[str, Any] = {
    "parser_id": "ppi_table_parser_v1",
    "sheet_strategy": "first_non_empty",
    "column_mapping": {
        "patient_id": ["住院号", "病案号", "患者ID", "患者编号", "patient_id"],
        "patient_name": ["患者姓名", "姓名", "patient_name"],
        "medications.raw_name": ["药品名称", "药名", "医嘱名称", "raw_name"],
        "medications.dose": ["剂量", "单次剂量", "dose"],
        "medications.frequency": ["频次", "用药频次", "frequency"],
        "medications.route": ["给药途径", "途径", "route"],
        "medications.start_date": ["开始日期", "开始时间", "start_date"],
        "medications.end_date": ["结束日期", "停药日期", "end_date"],
        "diagnoses": ["诊断", "临床诊断", "diagnoses"],
    },
    "required_columns": ["patient_id", "medications.raw_name"],
}

_TABLE_BATCH_REQUIRED_COLUMN_MAPPING_KEYS = ("patient_id", "medications.raw_name")


@dataclass(frozen=True)
class _CanonicalPackageContext:
    package_id: str
    bundle_root: Path
    manifest: dict[str, Any]
    files: dict[str, bytes]
    method_version: str
    method_compile_hash: str


def _confirmation_answers(plan: dict[str, Any]) -> dict[str, Any]:
    raw = plan.get("confirmation_answers") if isinstance(plan, dict) else None
    if not isinstance(raw, dict):
        return {}
    return {str(key): value for key, value in raw.items() if str(key or "").strip()}


def _package_json(files: dict[str, bytes], path: str, default: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = files.get(path)
    if payload is None:
        return dict(default or {})
    value = json.loads(payload.decode("utf-8"))
    return value if isinstance(value, dict) else dict(default or {})


def _canonical_package_root(product: Any) -> Path | None:
    raw_path = str(getattr(product, "canonical_package_path", "") or "").strip()
    if not raw_path:
        return None
    path = Path(raw_path)
    if not path.is_absolute():
        path = _APP_ROOT / raw_path
    app_root = _APP_ROOT.resolve()
    resolved = path.resolve()
    if resolved != app_root and app_root not in resolved.parents:
        raise ValueError("canonical_package_outside_app_root")
    return resolved


def _load_package_files(root: Path) -> dict[str, bytes]:
    if not root.exists() or not root.is_dir():
        raise ValueError("canonical_package_missing")
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _file_manifest_from_package(files: dict[str, bytes]) -> list[dict[str, Any]]:
    checksums = _package_json(files, "checksums.json", {})
    entries = checksums.get("files")
    if not isinstance(entries, list):
        return []
    return [dict(item) for item in entries if isinstance(item, dict)]


def _clinical_dictionaries_from_package(files: dict[str, bytes]) -> dict[str, dict[str, Any]]:
    return {
        key: _package_json(files, f"source/clinical_dictionaries/{file_name}", {})
        for key, file_name in CLINICAL_DICTIONARY_FILES.items()
    }


def _ensure_canonical_product_package(conn: Any, product: Any) -> _CanonicalPackageContext | None:
    package_root = _canonical_package_root(product)
    package_id = str(getattr(product, "canonical_package_id", "") or "").strip()
    if package_root is None and not package_id:
        return None
    if package_root is None:
        raise ValueError("canonical_package_missing")

    files = _load_package_files(package_root)
    issues = validate_portable_package_files(files)
    if issues:
        codes = ",".join(issue.code for issue in issues)
        raise ValueError(f"canonical_package_invalid:{codes}")

    manifest = _package_json(files, "skill.pkg.json", {})
    source_version = manifest.get("source_version") if isinstance(manifest.get("source_version"), dict) else {}
    method_version = str(source_version.get("method_version") or "").strip()
    method_compile_hash = str(source_version.get("method_compile_hash") or "").strip()
    if not method_version or not method_compile_hash:
        raise ValueError("canonical_package_method_version_missing")
    if not package_id:
        source_skill = manifest.get("source_skill") if isinstance(manifest.get("source_skill"), dict) else {}
        package_id = str(source_skill.get("skill_id") or "").strip()
    if not package_id:
        raise ValueError("canonical_package_id_missing")

    existing = fetch_one(conn, "SELECT package_id, import_status, compatibility_status FROM skill_packages WHERE package_id = %s", (package_id,))
    if existing:
        import_status = str(existing.get("import_status") or "").strip()
        compatibility_status = str(existing.get("compatibility_status") or "").strip()
        if import_status not in _CANONICAL_PACKAGE_AVAILABLE_STATUSES or compatibility_status != "compatible":
            raise ValueError("canonical_package_unavailable")
        execute(
            conn,
            """
            UPDATE skill_packages
            SET owner_user_id = %s,
                source_type = %s,
                source_ref = %s,
                source_path = %s,
                pack_format = %s,
                bundle_root_path = %s,
                manifest_json = %s,
                file_manifest_json = %s,
                compatibility_status = %s,
                compatibility_report_json = %s,
                updated_at = %s
            WHERE package_id = %s
            """,
            (
                "system",
                "repo_canonical_method_package",
                getattr(product, "product_id", None),
                str(getattr(product, "canonical_package_path", "") or ""),
                manifest.get("pack_format") or "clinical_method_bundle",
                str(package_root),
                dumps_json(manifest),
                dumps_json(_file_manifest_from_package(files)),
                "compatible",
                dumps_json({"portable_package": {"status": "compatible", "schema_version": manifest.get("schema_version")}}),
                utc_now_iso(),
                package_id,
            ),
        )
    else:
        create_skill_package(
            conn,
            package_id=package_id,
            owner_user_id="system",
            source_type="repo_canonical_method_package",
            source_ref=getattr(product, "product_id", None),
            source_path=str(getattr(product, "canonical_package_path", "") or ""),
            pack_format=str(manifest.get("pack_format") or "clinical_method_bundle"),
            bundle_root_path=str(package_root),
            manifest=manifest,
            file_manifest=_file_manifest_from_package(files),
            compatibility_status="compatible",
            compatibility_report={"portable_package": {"status": "compatible", "schema_version": manifest.get("schema_version")}},
            import_status="staged",
        )

    return _CanonicalPackageContext(
        package_id=package_id,
        bundle_root=package_root,
        manifest=manifest,
        files=files,
        method_version=method_version,
        method_compile_hash=method_compile_hash,
    )


def _missing_table_batch_confirmation_answers(answers: dict[str, Any]) -> list[str]:
    missing: list[str] = []
    if not str(answers.get("table_sheet_name") or "").strip():
        missing.append("table_sheet_name")
    column_mapping = answers.get("table_column_mapping")
    if not isinstance(column_mapping, dict) or any(
        not str(column_mapping.get(key) or "").strip()
        for key in _TABLE_BATCH_REQUIRED_COLUMN_MAPPING_KEYS
    ):
        missing.append("table_column_mapping")
    return missing


def _merge_parser_column_mapping(parser_preset: dict[str, Any], mapping: dict[str, Any]) -> None:
    raw_column_mapping = parser_preset.setdefault("column_mapping", {})
    if not isinstance(raw_column_mapping, dict):
        raw_column_mapping = {}
        parser_preset["column_mapping"] = raw_column_mapping

    for key, value in mapping.items():
        canonical = str(key or "").strip()
        alias = str(value or "").strip()
        if not canonical or not alias:
            continue
        existing = raw_column_mapping.get(canonical)
        if isinstance(existing, list):
            aliases = [str(item) for item in existing if str(item or "").strip()]
        elif str(existing or "").strip():
            aliases = [str(existing)]
        else:
            aliases = []
        if alias not in aliases:
            aliases.insert(0, alias)
        raw_column_mapping[canonical] = aliases


def _apply_table_batch_confirmation_answers(parser_preset: dict[str, Any], answers: dict[str, Any]) -> None:
    sheet_name = str(answers.get("table_sheet_name") or "").strip()
    if sheet_name:
        parser_preset["sheet_name"] = sheet_name

    column_mapping = answers.get("table_column_mapping")
    if isinstance(column_mapping, dict):
        _merge_parser_column_mapping(parser_preset, column_mapping)


def _table_batch_launch_contract(product: Any) -> dict[str, Any]:
    return infer_launch_contract(
        skill={
            "execution_profile": product.execution_profile,
            "skill_scope": product.skill_scope,
            "applicable_review_type": product.review_type,
        },
        version={
            "runtime_mode": "default",
            "runtime_adapter": product.runtime_adapter,
        },
    )


def create_skill_from_plan(
    conn: Any,
    plan: dict[str, Any],
    *,
    owner_user_id: str,
    department_id: str | None = None,
    publish: bool = False,
) -> dict[str, str]:
    """Create an unpublished draft skill from a V1 SkillCreationPlan.

    PR1 intentionally does not publish real vertical skills. `publish=True` is rejected
    until later steps add product-specific runtime validation.
    """
    if publish:
        raise ValueError("create_skill_from_plan publish=true is not supported in PR1")

    recommendation = plan.get("recommendation") if isinstance(plan, dict) else None
    if not isinstance(recommendation, dict):
        raise ValueError("plan.recommendation is required")
    product_id = str(recommendation.get("product_id") or "").strip()
    product = get_product_entry(product_id)
    if product is None:
        raise ValueError(f"unknown product_id: {product_id}")
    if product.support_status not in {"supported", "pilot"}:
        raise ValueError(f"product {product_id} is not creatable in V1")
    confirmation_answers = _confirmation_answers(plan)
    registry_entry = get_registry_entry(product.review_type)
    capability_type = (registry_entry.capability_type if registry_entry else None) or product.method_type
    facts_contract = None
    report_template = None
    parser_preset = None
    launch_contract = None
    package_context = None
    package_runtime_bundle = None
    package_authoring_bundle = None
    reasoning_schema = None
    authoring_meta = None
    skill_config = None
    compiled_dsl = None
    has_canonical_package = bool(
        getattr(product, "canonical_package_id", None) or getattr(product, "canonical_package_path", None)
    )
    if product.runtime_adapter == _CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        if _missing_table_batch_confirmation_answers(confirmation_answers):
            raise ValueError("clinical_table_batch_confirmation_answers_required")
        if not product.facts_contract_preset or not product.report_template_preset:
            raise ValueError("clinical_table_batch_presets_missing")

    if has_canonical_package:
        package_context = _ensure_canonical_product_package(conn, product)
    if package_context is not None:
        facts_contract = copy.deepcopy(_package_json(package_context.files, "source/facts_contract.json", {}))
        report_template = copy.deepcopy(_package_json(package_context.files, "source/report_template.json", {}))
        launch_contract = copy.deepcopy(_package_json(package_context.files, "compiled/launch_contract.json", {}))
        package_runtime_bundle = copy.deepcopy(_package_json(package_context.files, "compiled/runtime_bundle.json", {}))
        package_authoring_bundle = copy.deepcopy(_package_json(package_context.files, "compiled/authoring_bundle.json", {}))
        reasoning_schema = copy.deepcopy(_package_json(package_context.files, "source/reasoning_schema.json", {}))
        authoring_meta = copy.deepcopy(_package_json(package_context.files, "source/authoring_meta.json", {}))
        skill_config = copy.deepcopy(_package_json(package_context.files, "source/skill_config.json", {}))
        compiled_dsl = copy.deepcopy(_package_json(package_context.files, "compiled/compiled_dsl.json", {}))

    if product.runtime_adapter == _CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        if package_context is not None:
            parser_preset = copy.deepcopy(_package_json(package_context.files, "source/parser_preset.json", {}))
            clinical_dictionaries = _clinical_dictionaries_from_package(package_context.files)
            if isinstance(package_runtime_bundle, dict):
                package_runtime_bundle["clinical_dictionaries"] = copy.deepcopy(clinical_dictionaries)
            if isinstance(package_authoring_bundle, dict):
                package_authoring_bundle["clinical_dictionaries"] = copy.deepcopy(clinical_dictionaries)
        else:
            facts_contract = load_facts_contract_preset(product.facts_contract_preset)
            report_template = load_report_template_preset(product.report_template_preset)
            parser_preset = copy.deepcopy(_PPI_TABLE_BATCH_PARSER_PRESET)
            launch_contract = _table_batch_launch_contract(product)
        _apply_table_batch_confirmation_answers(parser_preset, confirmation_answers)
        if isinstance(package_runtime_bundle, dict):
            package_runtime_bundle["parser_preset"] = parser_preset
        if isinstance(package_authoring_bundle, dict):
            package_authoring_bundle["parser_preset"] = parser_preset

    skill_code = f"{product.product_id}-draft-{uuid4().hex[:12]}"
    skill_id = create_skill(
        conn,
        {
            "skill_name": product.title,
            "skill_code": skill_code,
            "skill_category": "skill_creator_v1",
            "applicable_review_type": product.review_type,
            "execution_profile": product.execution_profile,
            "skill_scope": product.skill_scope,
            "capability_type": capability_type,
            "skill_kind": "package",
            "domain_engine": "clinical" if product.execution_profile == "medical_strict" else "general",
            "capability_family": "evaluate",
            "updated_by": owner_user_id,
            "owner_user_id": owner_user_id,
            "visibility_scope": "user",
            "department_id": department_id,
        },
    )
    base_authoring_bundle = {
        "product_id": product.product_id,
        "review_type": product.review_type,
        "method_type": product.method_type,
        "domain_variant": product.domain_variant,
        "runtime_adapter": product.runtime_adapter,
        "support_status": product.support_status,
        "capability_bundle": product.capability_bundle(),
        "creator_plan_schema_version": plan.get("plan_schema_version", "v1"),
    }
    authoring_bundle = {
        **(package_authoring_bundle if isinstance(package_authoring_bundle, dict) else {}),
        **base_authoring_bundle,
    }
    if confirmation_answers:
        authoring_bundle["confirmation_answers"] = confirmation_answers
    version_payload: dict[str, Any] = {
        "version_label": "creator-draft-v1",
        "clinical_intent": str(plan.get("user_intent") or product.description),
        "logic_notes": "Generated by ProductRegistry V1 creator stub. Not published.",
        "input_schema": {},
        "output_schema": {},
        "skill_config": skill_config or {},
        "runtime_mode": "default",
        "runtime_adapter": product.runtime_adapter,
        "authoring_bundle": authoring_bundle,
    }
    if package_context is not None:
        version_payload["package_id"] = package_context.package_id
        version_payload["method_version"] = package_context.method_version
        version_payload["method_compile_hash"] = package_context.method_compile_hash
        version_payload["runtime_bundle"] = package_runtime_bundle
        version_payload["reasoning_schema"] = reasoning_schema
        version_payload["authoring_meta"] = authoring_meta
        version_payload["compiled_dsl"] = compiled_dsl
        version_payload["facts_contract"] = facts_contract
        version_payload["report_template"] = report_template
        version_payload["launch_contract"] = launch_contract
        authoring_bundle["package_id"] = package_context.package_id
        authoring_bundle["package_hash"] = package_context.manifest.get("package_hash")
        authoring_bundle["package_schema_version"] = package_context.manifest.get("schema_version")
        authoring_bundle["method_version"] = package_context.method_version
        authoring_bundle["method_compile_hash"] = package_context.method_compile_hash
        authoring_bundle["package_source_path"] = str(getattr(product, "canonical_package_path", "") or "")
    if product.runtime_adapter == _CLINICAL_TABLE_BATCH_RUNTIME_ADAPTER:
        authoring_bundle["parser_preset"] = parser_preset
        authoring_bundle["facts_contract_preset"] = product.facts_contract_preset
        authoring_bundle["report_template_preset"] = product.report_template_preset
        if package_context is None:
            version_payload["facts_contract"] = facts_contract
            version_payload["report_template"] = report_template
            version_payload["launch_contract"] = launch_contract

    version_id = create_skill_version(conn, skill_id, version_payload)
    return {"skill_id": skill_id, "skill_version_id": version_id}


__all__ = ["create_skill_from_plan"]
