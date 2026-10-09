from __future__ import annotations

import io
import json
import shutil
import zipfile
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from app.core.config import get_settings
from app.core.database import dumps_json, execute, loads_json
from app.services.compatibility_scanner import (
    MAX_BUNDLE_TOTAL_BYTES,
    MAX_SINGLE_FILE_BYTES,
    validate_runtime_override,
)
from app.services.external_operation_skill_tools import strip_untrusted_external_operations
from app.services.github_import_service import (
    _build_agent_policy,
    _build_file_manifest,
    _build_scan_kwargs,
    _detect_bundle,
)
from app.services.skill_package_service import (
    create_skill_package,
    detect_general_workflow_v2_package,
    get_skill_package,
    update_skill_package_materialization,
)
from app.services.output_artifact_contract_service import normalize_output_artifact_contract
from app.services.tool_runtime.tool_authority import normalize_tool_runtime_tools
from app.services.portable_method_package_contract import (
    PORTABLE_PACKAGE_EXPORT_KIND,
    is_portable_package_schema_version,
    validate_portable_package_files,
)
from app.services.skill_service import (
    assert_network_policy_edit_allowed,
    create_skill_from_markdown,
)
from app.skills_runtime.skillmd_parser import parse_skill_md
from app.services.compatibility_scanner import scan_bundle


_MAX_PACKAGE_FILES = 256


@dataclass
class LocalPackageUpload:
    filename: str
    content: bytes
    relative_path: str | None = None


def _normalize_rel_path(value: str) -> str:
    raw = str(value or "").replace("\\", "/").strip().strip("/")
    if not raw:
        raise ValueError("empty upload path")
    path = PurePosixPath(raw)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise ValueError(f"invalid upload path: {value}")
    return str(path)


def _decode_text(payload: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return payload.decode(encoding)
        except Exception:  # noqa: BLE001
            continue
    return payload.decode("utf-8", errors="ignore")


def _load_zip_entries(filename: str, payload: bytes) -> dict[str, bytes]:
    result: dict[str, bytes] = {}
    total_size = 0
    with zipfile.ZipFile(io.BytesIO(payload), "r") as zf:  # type: ignore[name-defined]
        file_infos = [info for info in zf.infolist() if not info.is_dir()]
        if len(file_infos) > _MAX_PACKAGE_FILES:
            raise ValueError(f"zip package exceeds {_MAX_PACKAGE_FILES} file limit")
        for info in file_infos:
            if info.is_dir():
                continue
            unix_mode = (info.external_attr >> 16) & 0o170000
            if unix_mode == 0o120000:
                raise ValueError("zip package may not contain symlinks")
            rel_path = _normalize_rel_path(info.filename)
            if info.file_size > MAX_SINGLE_FILE_BYTES:
                raise ValueError(f"zip entry exceeds per-file size limit: {rel_path}")
            total_size += int(info.file_size or 0)
            if total_size > MAX_BUNDLE_TOTAL_BYTES:
                raise ValueError("zip package exceeds expanded size limit")
            entry = zf.read(info)
            if len(entry) > MAX_SINGLE_FILE_BYTES:
                raise ValueError(f"zip entry exceeds per-file size limit: {rel_path}")
            result[rel_path] = entry
    if not result:
        raise ValueError("zip package is empty")
    return result


def _collect_uploaded_files(files: list[LocalPackageUpload]) -> tuple[dict[str, bytes], str]:
    if not files:
        raise ValueError("no files uploaded")
    if len(files) > _MAX_PACKAGE_FILES:
        raise ValueError(f"package exceeds {_MAX_PACKAGE_FILES} file limit")
    if len(files) == 1 and files[0].filename.lower().endswith(".zip"):
        if len(files[0].content) > MAX_BUNDLE_TOTAL_BYTES:
            raise ValueError("zip upload exceeds size limit")
        return _load_zip_entries(files[0].filename, files[0].content), "zip"

    mapping: dict[str, bytes] = {}
    total_size = 0
    mode = "directory" if any(str(item.relative_path or "").strip() for item in files) else "file"
    for item in files:
        rel_path = item.relative_path or item.filename
        normalized = _normalize_rel_path(rel_path)
        if normalized in mapping:
            raise ValueError(f"duplicate package path: {normalized}")
        if len(item.content) > MAX_SINGLE_FILE_BYTES:
            raise ValueError(f"package file exceeds per-file size limit: {normalized}")
        total_size += len(item.content)
        if total_size > MAX_BUNDLE_TOTAL_BYTES:
            raise ValueError("package exceeds total size limit")
        mapping[normalized] = item.content
    return mapping, mode


def _resolve_bundle_root(file_map: dict[str, bytes]) -> tuple[str, dict[str, bytes]]:
    skill_md_paths = [
        path for path in file_map
        if PurePosixPath(path).name.lower() == "skill.md"
    ]
    if not skill_md_paths:
        raise ValueError("package must contain exactly one SKILL.md")
    if len(skill_md_paths) != 1:
        raise ValueError("package contains multiple SKILL.md files")

    skill_md_path = skill_md_paths[0]
    root = str(PurePosixPath(skill_md_path).parent)
    root_prefix = "" if root in ("", ".") else f"{root}/"
    trimmed: dict[str, bytes] = {}
    for path, payload in file_map.items():
        if root_prefix:
            if not path.startswith(root_prefix):
                continue
            target = path[len(root_prefix):]
        else:
            target = path
        trimmed[target] = payload
    return ("" if root in ("", ".") else root, trimmed)


def _load_optional_manifest(file_map: dict[str, bytes]) -> dict[str, Any]:
    payload = file_map.get("skill.pkg.json")
    if not payload:
        return {}
    try:
        parsed = json.loads(_decode_text(payload))
    except json.JSONDecodeError as exc:
        raise ValueError("skill.pkg.json is not valid JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError("skill.pkg.json must be a JSON object")
    return parsed


def _is_portable_method_manifest(manifest: dict[str, Any]) -> bool:
    return (
        is_portable_package_schema_version(manifest.get("schema_version"))
        and manifest.get("export_kind") == PORTABLE_PACKAGE_EXPORT_KIND
    )


def _blocking_portable_issues(issues: list[Any]) -> list[Any]:
    return [issue for issue in issues if getattr(issue, "severity", "error") == "error"]


def _portable_validation_report(file_map: dict[str, bytes]) -> dict[str, Any]:
    issues = validate_portable_package_files(file_map)
    blocking = [issue.to_payload() for issue in _blocking_portable_issues(issues)]
    return {
        "schema_version": "portable-package-validation-report/v1",
        "status": "incompatible" if blocking else "compatible",
        "blocking": blocking,
        "warnings": [issue.to_payload() for issue in issues if issue.severity != "error"],
    }


def _combined_compatibility_status(scan_status: str, portable_report: dict[str, Any] | None) -> str:
    if portable_report and portable_report.get("status") == "incompatible":
        return "incompatible"
    if str(scan_status or "").strip().lower() == "incompatible":
        return "incompatible"
    return str(scan_status or "compatible").strip() or "compatible"


def _detect_local_pack_format(
    *,
    manifest: dict[str, Any],
    file_map: dict[str, bytes],
    parse_result,
    bundle_info: dict[str, Any],
) -> str:
    explicit = str(manifest.get("pack_format") or "").strip()
    if explicit:
        return explicit

    paths = sorted(file_map.keys())
    top_dirs = {PurePosixPath(path).parts[0] for path in paths if len(PurePosixPath(path).parts) > 1}

    if parse_result.is_pharma_skill:
        return "clinical_method_bundle"
    if detect_general_workflow_v2_package(file_map):
        return "general_workflow_v2"
    if "workflow" in top_dirs or any(path.endswith((".workflow.json", ".workflow.yaml", ".workflow.yml")) for path in paths):
        return "workflow_bundle"
    if "tools" in top_dirs or bool(manifest.get("tool_specs")):
        return "tool_runtime_bundle"
    if "scripts" in top_dirs:
        if bool(manifest.get("agent_policy")) or "sandbox" in top_dirs:
            return "deep_agent_bundle"
        return "script_bundle"
    if "prompts" in top_dirs or "variables" in manifest or "prompt_refs" in manifest:
        return "prompt_bundle"
    if bundle_info.get("is_bundle"):
        return "prompt_bundle"
    return "prompt_md"


def persist_skill_package_files(package_id: str, file_map: dict[str, bytes]) -> Path:
    """Persist normalized package files below the owner-neutral package root."""
    settings = get_settings()
    bundle_root = settings.uploads_dir / "skill_packages" / package_id / "bundle"
    if bundle_root.exists():
        shutil.rmtree(bundle_root)
    bundle_root.mkdir(parents=True, exist_ok=True)
    for rel_path, payload in file_map.items():
        normalized = _normalize_rel_path(rel_path)
        target = (bundle_root / normalized).resolve()
        try:
            target.relative_to(bundle_root.resolve())
        except ValueError as exc:
            raise ValueError(f"invalid package path: {rel_path}") from exc
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(payload)
    return bundle_root


# Compatibility alias for focused older tests/imports. New source adapters use
# the public name so all persistence passes through the same traversal guard.
_persist_bundle_files = persist_skill_package_files


def _build_tree_entries(file_map: dict[str, bytes]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for rel_path, payload in sorted(file_map.items()):
        entries.append({
            "path": rel_path,
            "type": "blob",
            "size": len(payload),
        })
    return entries


def import_local_skill_package(
    conn: Any,
    *,
    owner_user_id: str,
    files: list[LocalPackageUpload],
) -> dict[str, Any]:
    raw_files, ingest_mode = _collect_uploaded_files(files)
    source_root, bundle_files = _resolve_bundle_root(raw_files)
    skill_md = _decode_text(bundle_files["SKILL.md"])
    parse_result = parse_skill_md(skill_md)
    manifest = _load_optional_manifest(bundle_files)
    tree_entries = _build_tree_entries(bundle_files)
    bundle_info = _detect_bundle(tree_entries)
    script_contents = {
        path: _decode_text(payload)
        for path, payload in bundle_files.items()
        if path.startswith("scripts/")
    }
    compatibility_report = scan_bundle(
        skill_md,
        tree_entries,
        script_contents=script_contents,
        **_build_scan_kwargs(parse_result.frontmatter),
    )
    from app.services.runtime_capability_catalog_service import normalize_runtime_declarations
    if any(k in manifest for k in ("tool_runtime_tools", "input_schema", "template", "material_plan")):
        normalize_runtime_declarations(input_schema=manifest.get("input_schema") or {},
            output_schema=manifest.get("output_schema") or {},
            runtime_mode=manifest.get("runtime_mode") or parse_result.overrides.get("runtime_mode") or compatibility_report.suggested_runtime_mode,
            execution_protocol=manifest.get("execution_protocol") or parse_result.overrides.get("execution_protocol") or compatibility_report.suggested_execution_protocol,
            tools=manifest.get("tool_runtime_tools"), evidence_required=manifest.get("evidence_required", False),
            template=manifest.get("template"), material_plan=manifest.get("material_plan"))
    from app.services.runtime_capability_catalog_service import assert_new_catalog_declarations
    assert_new_catalog_declarations(conn, {**parse_result.overrides, **manifest,
        'runtime_mode': manifest.get('runtime_mode') or parse_result.overrides.get('runtime_mode') or compatibility_report.suggested_runtime_mode,
        'execution_protocol': manifest.get('execution_protocol') or parse_result.overrides.get('execution_protocol') or compatibility_report.suggested_execution_protocol}, user_id=owner_user_id)
    portable_report: dict[str, Any] | None = None
    if _is_portable_method_manifest(manifest):
        portable_report = _portable_validation_report(bundle_files)
    pack_format = _detect_local_pack_format(
        manifest=manifest,
        file_map=bundle_files,
        parse_result=parse_result,
        bundle_info=bundle_info,
    )

    package_id = create_skill_package(
        conn,
        package_id=None,
        owner_user_id=owner_user_id,
        source_type="local_upload",
        source_ref=files[0].filename if len(files) == 1 else ingest_mode,
        source_path=source_root or "SKILL.md",
        pack_format=pack_format,
        bundle_root_path="__pending__",
        manifest={
            "entry": "SKILL.md",
            "source": "local_upload",
            "ingest_mode": ingest_mode,
            "skill_name": parse_result.overrides.get("skill_name") or "Untitled Skill",
            "pack_format": pack_format,
            "is_bundle": bundle_info.get("is_bundle", False),
            "portable_schema_version": manifest.get("schema_version") if portable_report else None,
            "portable_export_kind": manifest.get("export_kind") if portable_report else None,
            "suggested_runtime_mode": compatibility_report.suggested_runtime_mode,
            "suggested_execution_protocol": compatibility_report.suggested_execution_protocol,
            "manifest_declared_pack_format": manifest.get("pack_format"),
        },
        file_manifest=_build_file_manifest(tree_entries),
        compatibility_status=_combined_compatibility_status(compatibility_report.status, portable_report),
        compatibility_report={
            **asdict(compatibility_report),
            **({"portable_package": portable_report} if portable_report else {}),
        },
        import_status="staged",
    )
    try:
        bundle_root = persist_skill_package_files(package_id, bundle_files)
        update_skill_package_materialization(
            conn,
            package_id,
            bundle_root_path=str(bundle_root),
            import_status="staged",
        )
        item = get_skill_package(
            conn,
            package_id,
            owner_user_id=owner_user_id,
            is_admin=True,
            expose_bundle_root_path=False,
        )
        assert item is not None
    except Exception:
        # This id was just allocated by this import. A partial write must not
        # leave an orphan package after the caller rolls back its transaction.
        shutil.rmtree(get_settings().uploads_dir / 'skill_packages' / package_id, ignore_errors=True)
        raise
    return {
        "package_id": package_id,
        "pack_format": pack_format,
        "compatibility_status": compatibility_report.status,
        "suggested_runtime_mode": compatibility_report.suggested_runtime_mode,
        "suggested_execution_protocol": compatibility_report.suggested_execution_protocol,
        "is_bundle": bool(bundle_info.get("is_bundle")),
        "ingest_mode": ingest_mode,
        "package": item,
    }


def _load_bundle_files_from_root(bundle_root: Path) -> dict[str, bytes]:
    if not bundle_root.exists():
        raise ValueError("package bundle root is missing")
    result: dict[str, bytes] = {}
    for path in sorted(bundle_root.rglob("*")):
        if not path.is_file():
            continue
        rel_path = path.relative_to(bundle_root).as_posix()
        result[rel_path] = path.read_bytes()
    return result


def _load_bundle_json(bundle_files: dict[str, bytes], path: str, default: Any = None) -> Any:
    payload = bundle_files.get(path)
    if payload is None:
        return default
    try:
        return json.loads(_decode_text(payload))
    except json.JSONDecodeError as exc:
        raise ValueError(f"portable package file is not valid JSON: {path}") from exc


def _apply_portable_method_payload_to_version(
    conn: Any,
    *,
    version_id: str,
    bundle_files: dict[str, bytes],
    manifest: dict[str, Any],
) -> None:
    if not _is_portable_method_manifest(manifest):
        return

    issues = validate_portable_package_files(bundle_files)
    blocking = _blocking_portable_issues(issues)
    if blocking:
        codes = ",".join(issue.code for issue in blocking)
        raise ValueError(f"portable package validation failed: {codes}")

    source_doc_ids = [
        str(item.get("doc_id"))
        for item in (
            _load_bundle_json(bundle_files, "dependencies/kb_dependencies.json", {}).get("dependencies", [])
        )
        if isinstance(item, dict) and str(item.get("doc_id") or "").strip()
    ]
    source_version = manifest.get("source_version") if isinstance(manifest.get("source_version"), dict) else {}
    method = manifest.get("method") if isinstance(manifest.get("method"), dict) else {}
    authoring_meta = _load_bundle_json(bundle_files, "source/authoring_meta.json", {})
    authoring_meta.pop("encounter_trial_approval", None)

    execute(
        conn,
        """
        UPDATE skill_versions
        SET runtime_adapter = %s,
            runtime_bundle_json = %s,
            authoring_bundle_json = %s,
            reasoning_schema_json = %s,
            section_schema_json = %s,
            facts_contract_json = %s,
            report_template_json = %s,
            authoring_meta_json = %s,
            skill_config_json = %s,
            launch_contract_json = %s,
            compiled_dsl_json = %s,
            method_source_doc_id = %s,
            source_doc_ids_json = %s,
            method_version = %s,
            method_compile_hash = %s,
            is_published = 0,
            dryrun_approved_at = NULL,
            last_dryrun_run_id = NULL
        WHERE skill_version_id = %s
        """,
        (
            str(method.get("runtime_adapter") or "clinical_case"),
            dumps_json(_load_bundle_json(bundle_files, "compiled/runtime_bundle.json", {})),
            dumps_json(_load_bundle_json(bundle_files, "compiled/authoring_bundle.json", {})),
            dumps_json(_load_bundle_json(bundle_files, "source/reasoning_schema.json", {})),
            dumps_json(_load_bundle_json(bundle_files, "source/section_schema.json", {})),
            dumps_json(_load_bundle_json(bundle_files, "source/facts_contract.json", {})),
            dumps_json(_load_bundle_json(bundle_files, "source/report_template.json", {})),
            dumps_json(authoring_meta),
            # This path writes skill_config_json directly, so it strips the
            # package's self-reported external operation binding itself.
            dumps_json(
                strip_untrusted_external_operations(
                    _load_bundle_json(bundle_files, "source/skill_config.json", {})
                )
            ),
            dumps_json(_load_bundle_json(bundle_files, "compiled/launch_contract.json", {})),
            dumps_json(_load_bundle_json(bundle_files, "compiled/compiled_dsl.json", {})),
            source_doc_ids[0] if source_doc_ids else None,
            dumps_json(source_doc_ids),
            source_version.get("method_version"),
            source_version.get("method_compile_hash"),
            version_id,
        ),
    )


def _load_workflow_v2_definition(
    bundle_files: dict[str, bytes],
    manifest: dict[str, Any],
) -> dict[str, Any]:
    configured = str(
        manifest.get("workflow_definition_path")
        or manifest.get("workflow_definition_file")
        or ""
    ).strip()
    candidates = [configured] if configured else []
    candidates.extend(["workflow/definition.json", "workflow/workflow.json"])
    for candidate in dict.fromkeys(path for path in candidates if path):
        normalized = _normalize_rel_path(candidate)
        definition = _load_bundle_json(bundle_files, normalized, None)
        if isinstance(definition, dict):
            if definition.get("format") != "general_workflow_v2":
                raise ValueError("unsupported workflow package format")
            return definition
    raise ValueError("general_workflow_v2 package is missing workflow definition")


def materialize_local_skill_package(
    conn: Any,
    *,
    package_id: str,
    owner_user_id: str,
    is_admin: bool = False,
    creation_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    item = get_skill_package(
        conn,
        package_id,
        owner_user_id=owner_user_id,
        is_admin=is_admin,
        include_system=False,
        expose_bundle_root_path=True,
    )
    if not item:
        raise ValueError("skill package not found")

    if item.get("materialized_skill_id") and item.get("materialized_version_id"):
        return {
            "package_id": package_id,
            "skill_id": item.get("materialized_skill_id"),
            "version_id": item.get("materialized_version_id"),
            "already_materialized": True,
        }

    bundle_root_path = str(item.get("bundle_root_path") or "").strip()
    if not bundle_root_path:
        raise ValueError("package bundle root is missing")
    bundle_root = Path(bundle_root_path)
    bundle_files = _load_bundle_files_from_root(bundle_root)
    if "SKILL.md" not in bundle_files:
        raise ValueError("package is missing SKILL.md")

    skill_md = _decode_text(bundle_files["SKILL.md"])
    parse_result = parse_skill_md(skill_md)
    summary_manifest = item.get("manifest") if isinstance(item.get("manifest"), dict) else {}
    package_manifest = _load_optional_manifest(bundle_files)
    manifest = package_manifest or summary_manifest
    if _is_portable_method_manifest(manifest):
        issues = validate_portable_package_files(bundle_files)
        blocking = _blocking_portable_issues(issues)
        if blocking:
            codes = ",".join(issue.code for issue in blocking)
            raise ValueError(f"portable package validation failed: {codes}")
        # Recheck declarations at materialization too; clinical package bindings
        # retain their compatibility while retired discovery entries stay hidden.
        from app.services.runtime_capability_catalog_service import assert_new_catalog_declarations
        from app.services.skill_service import _normalize_runtime_adapter
        adapter = _normalize_runtime_adapter((manifest.get('method') or {}).get('runtime_adapter') or 'clinical_case')
        assert_new_catalog_declarations(conn, {
            **manifest,
            'runtime_adapter': adapter,
            'input_schema': _load_bundle_json(bundle_files, 'source/input_schema.json', manifest.get('input_schema') or {}),
            'skill_config': _load_bundle_json(bundle_files, 'source/skill_config.json', {}),
        }, user_id=owner_user_id, privileged=is_admin)
    compatibility_report = item.get("compatibility_report") if isinstance(item.get("compatibility_report"), dict) else {}
    compatibility_status = str(item.get("compatibility_status") or "").strip().lower()

    if compatibility_status == "incompatible" and not parse_result.is_pharma_skill:
        raise ValueError("package is incompatible and cannot be materialized")

    pack_format = str(item.get("pack_format") or manifest.get("pack_format") or "skill_md")
    if pack_format == "general_workflow_v2":
        from app.services.general_authoring_service import create_personal_workflow_v2_draft

        definition = _load_workflow_v2_definition(bundle_files, manifest)
        result = create_personal_workflow_v2_draft(
            conn,
            workflow_definition=definition,
            display_name=str(
                manifest.get("skill_name")
                or parse_result.overrides.get("skill_name")
                or "Imported Workflow"
            ),
            description=str(
                manifest.get("description")
                or parse_result.frontmatter.get("description")
                or ""
            ),
            user_id=owner_user_id,
            is_admin=is_admin,
            source_receipt_id=package_id,
        )
        skill_id = str(result["skill_id"])
        version_id = str(result["version_id"])
        execute(
            conn,
            """
            UPDATE skill_versions
            SET pack_format = %s,
                skill_md_path = %s,
                package_id = %s,
                bundle_root_path = %s,
                source_ref = %s,
                compatibility_status = %s,
                compatibility_report_json = %s
            WHERE skill_id = %s AND skill_version_id = %s
            """,
            (
                pack_format,
                str(bundle_root / "SKILL.md"),
                package_id,
                str(bundle_root),
                item.get("source_ref"),
                compatibility_status or None,
                dumps_json(compatibility_report) if compatibility_report else None,
                skill_id,
                version_id,
            ),
        )
        update_skill_package_materialization(
            conn,
            package_id,
            materialized_skill_id=skill_id,
            materialized_version_id=version_id,
            import_status="materialized",
        )
        refreshed = get_skill_package(
            conn,
            package_id,
            owner_user_id=owner_user_id,
            is_admin=is_admin,
            include_system=False,
        )
        return {
            "package_id": package_id,
            "skill_id": skill_id,
            "version_id": version_id,
            "skill_name": manifest.get("skill_name") or parse_result.overrides.get("skill_name"),
            "runtime_mode": "workflow",
            "execution_protocol": "code_block_v1",
            "pack_format": pack_format,
            "ability_kind": "workflow",
            "already_materialized": False,
            "package": refreshed,
        }

    suggested_runtime_mode = str(
        manifest.get("suggested_runtime_mode")
        or compatibility_report.get("suggested_runtime_mode")
        or "default"
    ).strip() or "default"
    runtime_mode = validate_runtime_override(suggested_runtime_mode, None)
    suggested_protocol = str(
        manifest.get("suggested_execution_protocol")
        or compatibility_report.get("suggested_execution_protocol")
        or "code_block_v1"
    ).strip() or "code_block_v1"
    execution_protocol = (
        "tool_runtime_v1"
        if runtime_mode == "deep_agent" and suggested_protocol == "tool_runtime_v1"
        else "code_block_v1"
    )
    agent_policy = _build_agent_policy(
        has_scripts=any(path.startswith("scripts/") for path in bundle_files),
        runtime_mode=runtime_mode,
        frontmatter_policy=(
            manifest.get("agent_policy")
            if isinstance(manifest.get("agent_policy"), dict)
            else parse_result.frontmatter.get("agent_policy")
            if isinstance(parse_result.frontmatter.get("agent_policy"), dict)
            else None
        ),
    )
    assert_network_policy_edit_allowed(agent_policy, caller_is_admin=is_admin)

    overrides = dict(parse_result.overrides)
    overrides.update({
        "updated_by": owner_user_id,
        "owner_user_id": owner_user_id,
        "visibility_scope": "user",
        "package_id": package_id,
        "materialize_package": True,
        "runtime_mode": runtime_mode,
        "execution_protocol": execution_protocol,
        "agent_policy": agent_policy,
        "version_label": f"package-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}",
    })
    if creation_overrides is not None:
        allowed_creation_overrides = {
            "skill_code",
            "skill_name",
            "clinical_intent",
            "runtime_mode",
            "execution_protocol",
            "agent_policy",
            "input_schema",
            "output_schema",
            "authoring_meta",
            "tool_runtime_tools",
            "skill_config",
        }
        unknown = set(creation_overrides) - allowed_creation_overrides
        if unknown:
            raise ValueError(
                f"unsupported local package creation overrides: {sorted(unknown)}"
            )
        overrides.update(creation_overrides)

    # ECL: item["manifest"] is only a summary (drops evidence_convergence); re-parse the
    # persisted skill.pkg.json so runtime declarations survive the local-upload path.
    if "skill.pkg.json" in bundle_files:
        try:
            _pkg = json.loads(_decode_text(bundle_files["skill.pkg.json"]))
        except (ValueError, TypeError, KeyError):
            _pkg = {}
        if isinstance(_pkg, dict):
            runtime_mode = _pkg.get("runtime_mode") or runtime_mode
            execution_protocol = _pkg.get("execution_protocol") or execution_protocol
            overrides["runtime_mode"] = runtime_mode
            overrides["execution_protocol"] = execution_protocol
            for field in ("input_schema", "output_schema"):
                if field in _pkg:
                    overrides[field] = _pkg[field]
            declarations = {k:_pkg[k] for k in ("template", "material_plan") if k in _pkg}
            overrides["skill_config"] = {**(overrides.get("skill_config") or {}), **declarations}
            if "evidence_required" in _pkg:
                overrides["authoring_meta"] = {"evidence_required": _pkg["evidence_required"]}
            if "launch_contract" in _pkg:
                overrides["launch_contract"] = _pkg.get("launch_contract")
            if "output_artifact_contract" in _pkg:
                overrides["output_artifact_contract"] = normalize_output_artifact_contract(
                    _pkg.get("output_artifact_contract")
                )
            if isinstance(_pkg.get("evidence_convergence"), dict):
                overrides["evidence_convergence"] = _pkg["evidence_convergence"]
            if "tool_runtime_tools" in _pkg:
                overrides["tool_runtime_tools"] = normalize_tool_runtime_tools(
                    _pkg.get("tool_runtime_tools"),
                    runtime_mode=runtime_mode,
                    execution_protocol=execution_protocol,
                )

    # Internal authoring may deliberately pin the generated package to a safer
    # host-owned runtime policy.  Recompute the local variables used by the
    # version metadata update so they match the values passed to creation.
    runtime_mode = validate_runtime_override(str(overrides.get("runtime_mode") or runtime_mode), None)
    execution_protocol = str(overrides.get("execution_protocol") or execution_protocol)
    if runtime_mode != "deep_agent" or execution_protocol not in {"code_block_v1", "tool_runtime_v1"}:
        execution_protocol = "code_block_v1"
    agent_policy = overrides.get("agent_policy") if isinstance(overrides.get("agent_policy"), dict) else agent_policy
    assert_network_policy_edit_allowed(agent_policy, caller_is_admin=is_admin)

    result = create_skill_from_markdown(
        conn,
        file_name="SKILL.md",
        markdown_text=skill_md,
        overrides=overrides,
        caller_is_admin=is_admin,
    )
    skill_id = str(result["skill_id"])
    version_id = str(result["version_id"])
    skill_md_path = str(bundle_root / "SKILL.md")
    compatibility_status = str(item.get("compatibility_status") or "").strip() or None
    runtime_status = "pending" if runtime_mode == "deep_agent" else None
    bundle_status = "staging" if runtime_mode == "deep_agent" or any(path.startswith("scripts/") for path in bundle_files) else None

    execute(
        conn,
        """
        UPDATE skill_versions
        SET pack_format = %s,
            skill_md_path = %s,
            runtime_mode = %s,
            execution_protocol = %s,
            agent_policy_json = %s,
            runtime_status = %s,
            bundle_root_path = %s,
            package_id = %s,
            source_ref = %s,
            compatibility_status = %s,
            compatibility_report_json = %s,
            bundle_status = %s
        WHERE skill_version_id = %s
        """,
        (
            pack_format,
            skill_md_path,
            runtime_mode,
            execution_protocol,
            dumps_json(agent_policy) if agent_policy else None,
            runtime_status,
            str(bundle_root),
            package_id,
            item.get("source_ref"),
            compatibility_status,
            dumps_json(compatibility_report) if compatibility_report else None,
            bundle_status,
            version_id,
        ),
    )
    _apply_portable_method_payload_to_version(
        conn,
        version_id=version_id,
        bundle_files=bundle_files,
        manifest=manifest,
    )
    update_skill_package_materialization(
        conn,
        package_id,
        materialized_skill_id=skill_id,
        materialized_version_id=version_id,
        import_status="materialized",
    )
    refreshed = get_skill_package(
        conn,
        package_id,
        owner_user_id=owner_user_id,
        is_admin=is_admin,
        include_system=False,
    )
    return {
        "package_id": package_id,
        "skill_id": skill_id,
        "version_id": version_id,
        "skill_name": result.get("skill_name"),
        "runtime_mode": runtime_mode,
        "execution_protocol": execution_protocol,
        "pack_format": pack_format,
        "already_materialized": False,
        "package": refreshed,
    }
