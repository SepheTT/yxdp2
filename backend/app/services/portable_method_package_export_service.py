from __future__ import annotations

import io
import json
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from app.core.database import fetch_all, fetch_one, loads_json, utc_now_iso
from app.services.clinical_method_bundle_service import build_clinical_method_bundle
from app.services.external_operation_skill_tools import strip_untrusted_external_operations
from app.services.portable_method_package_contract import (
    PORTABLE_PACKAGE_EXPORT_KIND,
    PORTABLE_PACKAGE_SCHEMA_VERSION,
    build_checksums_manifest,
    compute_package_hash,
    sha256_uri,
    validate_portable_package_files,
)


class PortablePackageExportError(ValueError):
    pass


@dataclass(frozen=True)
class PortableMethodPackageExport:
    skill_id: str
    version_id: str
    package_hash: str
    manifest: dict[str, Any]
    files: dict[str, bytes]

    def zip_bytes(self) -> bytes:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(self.files):
                zf.writestr(path, self.files[path])
        return buffer.getvalue()


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _load_json_field(row: Mapping[str, Any], column: str, default: Any = None) -> Any:
    return loads_json(row.get(column), default)


def _load_bundle_source_json(row: Mapping[str, Any], label: str) -> Any:
    bundle_root = str(row.get("bundle_root_path") or "").strip()
    if not bundle_root:
        return None
    path = Path(bundle_root) / "source" / f"{label}.json"
    if not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise PortablePackageExportError(f"invalid bundle source field: {label}") from exc


def _require_json_field(row: Mapping[str, Any], column: str, label: str) -> Any:
    value = _load_json_field(row, column, None)
    if value is None:
        value = _load_bundle_source_json(row, label)
    if value is None:
        raise PortablePackageExportError(f"missing required portable package field: {label}")
    return value


def _frontmatter_value(value: str) -> str:
    return json.dumps(str(value or ""), ensure_ascii=False)


def _generated_skill_md(skill: Mapping[str, Any], version: Mapping[str, Any]) -> str:
    skill_name = str(skill.get("skill_name") or "Portable Clinical Method").strip()
    review_type = str(skill.get("applicable_review_type") or "").strip()
    execution_profile = str(skill.get("execution_profile") or "general_flexible").strip()
    skill_category = str(skill.get("skill_category") or "record").strip()
    clinical_intent = str(version.get("clinical_intent") or "").strip()
    description = clinical_intent or f"Portable clinical method for {review_type or 'clinical review'}"
    return "\n".join([
        "---",
        f"name: {_frontmatter_value(skill_name)}",
        f"description: {_frontmatter_value(description)}",
        f"execution_profile: {_frontmatter_value(execution_profile)}",
        f"category: {_frontmatter_value(skill_category)}",
        f"review_type: {_frontmatter_value(review_type)}",
        "portable_package: true",
        "---",
        "",
        f"# {skill_name}",
        "",
        description,
        "",
    ])


def _runtime_bundle_for_export(skill: Mapping[str, Any], version: Mapping[str, Any]) -> dict[str, Any]:
    existing = _load_json_field(version, "runtime_bundle_json", None)
    if isinstance(existing, dict):
        return existing

    review_type = str(skill.get("applicable_review_type") or "")
    capability_type = str(skill.get("capability_type") or "")
    runtime_adapter = str(version.get("runtime_adapter") or "clinical_case")
    return build_clinical_method_bundle(
        review_type=review_type,
        capability_type=capability_type,
        clinical_intent=str(version.get("clinical_intent") or ""),
        logic_notes=str(version.get("logic_notes") or ""),
        section_schema=_require_json_field(version, "section_schema_json", "section_schema"),
        facts_contract=_require_json_field(version, "facts_contract_json", "facts_contract"),
        report_template=_require_json_field(version, "report_template_json", "report_template"),
        authoring_meta=_load_json_field(version, "authoring_meta_json", {}),
        reasoning_schema=_require_json_field(version, "reasoning_schema_json", "reasoning_schema"),
        runtime_adapter=runtime_adapter,
        input_schema=_load_json_field(version, "input_schema_json", {}),
        source="portable_package_export",
    )


def _source_doc_ids(version: Mapping[str, Any]) -> list[str]:
    raw = _load_json_field(version, "source_doc_ids_json", [])
    if isinstance(raw, list):
        return [str(item) for item in raw if str(item or "").strip()]
    return []


def _kb_dependency_manifest(conn: Any, version: Mapping[str, Any]) -> dict[str, Any]:
    source_doc_ids = _source_doc_ids(version)
    binding_rows = fetch_all(
        conn,
        """
        SELECT doc_id, binding_scope, enabled, priority, binding_role
        FROM skill_kb_bindings
        WHERE skill_id = %s
          AND enabled IS TRUE
          AND (binding_role IS NULL OR binding_role = 'reference')
        ORDER BY priority DESC, created_at ASC, doc_id ASC
        """,
        (str(version.get("skill_id") or ""),),
    )
    bindings_by_doc_id = {
        str(row.get("doc_id")): dict(row)
        for row in binding_rows
        if str(row.get("doc_id") or "").strip()
    }
    doc_ids = list(dict.fromkeys(source_doc_ids))
    known_doc_ids = set(doc_ids)
    doc_ids.extend(
        doc_id for doc_id in bindings_by_doc_id if doc_id not in known_doc_ids
    )
    docs_by_id: dict[str, dict[str, Any]] = {}
    if doc_ids:
        rows = fetch_all(
            conn,
            """
            SELECT doc_id, doc_title, doc_type, version_label, kb_tier, visibility_scope
            FROM kb_documents
            WHERE doc_id = ANY(%s)
            """,
            (doc_ids,),
        )
        docs_by_id = {str(row.get("doc_id")): dict(row) for row in rows}

    dependencies: list[dict[str, Any]] = []
    for doc_id in doc_ids:
        row = docs_by_id.get(doc_id, {})
        binding = bindings_by_doc_id.get(doc_id, {})
        dependencies.append({
            "doc_id": doc_id,
            "doc_title": str(row.get("doc_title") or ""),
            "doc_type": str(row.get("doc_type") or ""),
            "version_label": row.get("version_label"),
            "kb_tier": row.get("kb_tier"),
            "source_scope": str(row.get("visibility_scope") or ""),
            "required": True,
            "binding_scope": str(binding.get("binding_scope") or "evidence"),
            "priority": int(binding.get("priority") or 0),
            "binding_role": str(binding.get("binding_role") or "reference"),
            "reason": (
                "portable_method_bound_knowledge_dependency"
                if binding
                else "portable_method_source_dependency"
            ),
        })
    return {
        "schema_version": "kb-dependencies/v1",
        "dependencies": dependencies,
    }


def _capability_dependency_manifest(skill: Mapping[str, Any], version: Mapping[str, Any]) -> dict[str, Any]:
    skill_config = _load_json_field(version, "skill_config_json", {})
    pipeline = []
    if isinstance(skill_config, dict):
        pipeline = list(skill_config.get("pipeline") or [])
    return {
        "schema_version": "capability-dependencies/v1",
        "method_type": str(skill.get("applicable_review_type") or ""),
        "capability_type": str(skill.get("capability_type") or ""),
        "pipeline": pipeline,
        "required": True,
    }


def _runtime_dependency_manifest(skill: Mapping[str, Any], version: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "runtime-dependencies/v1",
        "runtime_adapter": str(version.get("runtime_adapter") or "clinical_case"),
        "runtime_mode": str(version.get("runtime_mode") or "default"),
        "execution_protocol": str(version.get("execution_protocol") or "code_block_v1"),
        "pack_format": "clinical_method_bundle",
        "execution_profile": str(skill.get("execution_profile") or "general_flexible"),
    }


def _dependency_report() -> dict[str, Any]:
    return {
        "schema_version": "package-dependency-report/v1",
        "status": "compatible",
        "blocking": [],
        "warnings": [],
    }


def _manifest_file_entries(files: Mapping[str, bytes]) -> list[dict[str, str]]:
    return [
        {"path": path, "sha256": sha256_uri(payload)}
        for path, payload in sorted(files.items())
        if path not in {"skill.pkg.json", "checksums.json"}
    ]


def _build_manifest(
    *,
    skill: Mapping[str, Any],
    version: Mapping[str, Any],
    files: Mapping[str, bytes],
    package_hash: str,
    exported_at: str,
) -> dict[str, Any]:
    return {
        "schema_version": PORTABLE_PACKAGE_SCHEMA_VERSION,
        "export_kind": PORTABLE_PACKAGE_EXPORT_KIND,
        "pack_format": "clinical_method_bundle",
        "export_mode": "portable",
        "exported_at": exported_at,
        "source_environment": {
            "app": "yxdp2",
            "runtime_contract_version": "v1",
        },
        "source_skill": {
            "skill_id": str(skill.get("skill_id") or ""),
            "skill_name": str(skill.get("skill_name") or ""),
            "skill_code": str(skill.get("skill_code") or ""),
            "skill_kind": str(skill.get("skill_kind") or "package"),
            "domain_engine": str(skill.get("domain_engine") or "clinical"),
            "execution_profile": str(skill.get("execution_profile") or "general_flexible"),
        },
        "source_version": {
            "skill_version_id": str(version.get("skill_version_id") or ""),
            "version_label": str(version.get("version_label") or ""),
            "is_published": bool(version.get("is_published")),
            "method_version": version.get("method_version"),
            "method_compile_hash": version.get("method_compile_hash"),
            "snapshot_digest": version.get("snapshot_digest"),
        },
        "method": {
            "method_type": str(skill.get("applicable_review_type") or ""),
            "runtime_adapter": str(version.get("runtime_adapter") or "clinical_case"),
            "capability_type": str(skill.get("capability_type") or ""),
            "human_review_required": True,
        },
        "dependencies": {
            "capabilities_file": "dependencies/capabilities.json",
            "kb_dependencies_file": "dependencies/kb_dependencies.json",
            "runtime_dependencies_file": "dependencies/runtime_dependencies.json",
            "package_dependency_report_file": "dependencies/package_dependency_report.json",
        },
        "files": _manifest_file_entries(files),
        "package_hash": package_hash,
    }


def export_portable_method_package(
    conn: Any,
    *,
    skill_id: str,
    version_id: str,
    exported_at: str | None = None,
) -> PortableMethodPackageExport:
    skill = fetch_one(conn, "SELECT * FROM skills WHERE skill_id = %s", (skill_id,))
    if not skill:
        raise PortablePackageExportError("skill not found")
    version = fetch_one(
        conn,
        "SELECT * FROM skill_versions WHERE skill_id = %s AND skill_version_id = %s",
        (skill_id, version_id),
    )
    if not version:
        raise PortablePackageExportError("skill version not found")

    runtime_bundle = _runtime_bundle_for_export(skill, version)
    authoring_bundle = _load_json_field(version, "authoring_bundle_json", None)
    if not isinstance(authoring_bundle, dict):
        authoring_bundle = runtime_bundle.get("authoring_bundle") if isinstance(runtime_bundle.get("authoring_bundle"), dict) else {}

    files: dict[str, bytes] = {
        "SKILL.md": _generated_skill_md(skill, version).encode("utf-8"),
        "source/facts_contract.json": _json_bytes(_require_json_field(version, "facts_contract_json", "facts_contract")),
        "source/report_template.json": _json_bytes(_require_json_field(version, "report_template_json", "report_template")),
        "source/reasoning_schema.json": _json_bytes(_require_json_field(version, "reasoning_schema_json", "reasoning_schema")),
        # Exported packages never carry an external operation binding: it would
        # be a claim the importing platform must ignore anyway, and shipping it
        # would leak which hospital systems the source deployment wired up.
        "source/skill_config.json": _json_bytes(
            strip_untrusted_external_operations(
                _require_json_field(version, "skill_config_json", "skill_config")
            )
        ),
        "source/section_schema.json": _json_bytes(_load_json_field(version, "section_schema_json", {})),
        "source/authoring_meta.json": _json_bytes(_load_json_field(version, "authoring_meta_json", {})),
        "source/input_schema.json": _json_bytes(_load_json_field(version, "input_schema_json", {})),
        "source/output_schema.json": _json_bytes(_load_json_field(version, "output_schema_json", {})),
        "compiled/runtime_bundle.json": _json_bytes(runtime_bundle),
        "compiled/authoring_bundle.json": _json_bytes(authoring_bundle),
        "compiled/compiled_dsl.json": _json_bytes(_load_json_field(version, "compiled_dsl_json", {})),
        "compiled/launch_contract.json": _json_bytes(_load_json_field(version, "launch_contract_json", {})),
        "dependencies/capabilities.json": _json_bytes(_capability_dependency_manifest(skill, version)),
        "dependencies/kb_dependencies.json": _json_bytes(_kb_dependency_manifest(conn, version)),
        "dependencies/runtime_dependencies.json": _json_bytes(_runtime_dependency_manifest(skill, version)),
        "dependencies/package_dependency_report.json": _json_bytes(_dependency_report()),
        "README.md": (
            "# Portable Clinical Method Package\n\n"
            "This package contains a clinical method definition for offline import. "
            "Target environments must re-run dependency checks and dry-run approval before publish.\n"
        ).encode("utf-8"),
    }
    exported_at = exported_at or utc_now_iso()
    provisional_manifest = _build_manifest(
        skill=skill,
        version=version,
        files=files,
        package_hash="sha256:pending",
        exported_at=exported_at,
    )
    files["skill.pkg.json"] = _json_bytes(provisional_manifest)
    files["checksums.json"] = _json_bytes(build_checksums_manifest(files))
    package_hash = compute_package_hash(files)
    manifest = _build_manifest(
        skill=skill,
        version=version,
        files=files,
        package_hash=package_hash,
        exported_at=exported_at,
    )
    files["skill.pkg.json"] = _json_bytes(manifest)

    issues = validate_portable_package_files(files)
    if issues:
        codes = ",".join(issue.code for issue in issues)
        raise PortablePackageExportError(f"portable package validation failed: {codes}")

    return PortableMethodPackageExport(
        skill_id=skill_id,
        version_id=version_id,
        package_hash=package_hash,
        manifest=manifest,
        files=files,
    )
