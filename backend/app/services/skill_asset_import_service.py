from __future__ import annotations

import json
import logging
import re
import uuid
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from app.core.config import get_settings
from app.core.database import dumps_json, execute, fetch_one, get_pool, loads_json, utc_now_iso
from app.services.data_table_service import import_csv_as_table
from app.services.external_operation_skill_tools import strip_untrusted_external_operations
from app.services.kb_service import bind_existing_doc
from app.services.local_skill_package_service import (
    LocalPackageUpload,
    _apply_portable_method_payload_to_version,
    import_local_skill_package,
)
from app.services.portable_method_package_contract import (
    build_checksums_manifest,
    normalize_package_path,
    sha256_uri,
    validate_checksums_manifest,
    validate_portable_package_files,
)
from app.services.skill_asset_export_service import (
    SKILL_ASSET_SCHEMA_VERSION,
    _manifest_package_hash,
)
from app.services.skill_package_service import update_skill_package_materialization
from app.services.skill_service import (
    _assert_can_transition_to_published,
    _referenced_skill_scripts,
    _run_deep_agent_preflight,
    _run_external_interface_profile_publish_hook,
    _validate_referenced_skill_scripts,
    create_skill,
    create_skill_version,
)
from app.services.upload_service import (
    create_pending_kb_document,
    first_structured_runtime_file_name,
    register_copied_file,
)
from app.skills_runtime.skillmd_parser import parse_skill_md


logger = logging.getLogger(__name__)

SKILL_ASSET_IMPORT_RESULT_SCHEMA_VERSION = "skill-asset-import-result/v1"
SKILL_ASSET_DISTRIBUTION_RECEIPT_SCHEMA_VERSION = "skill-asset-distribution-receipt/v1"
SKILL_ASSET_IMPORT_SOURCE_CHANNEL = "skill_asset_import"
_VALID_IMPORT_STATUSES = {"pending", "installed", "activated", "failed"}


class SkillAssetImportError(ValueError):
    pass


def _canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _decode_text(payload: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return payload.decode(encoding)
        except UnicodeDecodeError:
            continue
    return payload.decode("utf-8", errors="ignore")


def _json_from_bytes(payload: bytes, *, path: str) -> dict[str, Any]:
    try:
        parsed = json.loads(_decode_text(payload))
    except json.JSONDecodeError as exc:
        raise SkillAssetImportError(f"invalid_json:{path}") from exc
    if not isinstance(parsed, dict):
        raise SkillAssetImportError(f"json_not_object:{path}")
    return parsed


def _load_json_file(files: Mapping[str, bytes], path: str) -> dict[str, Any]:
    normalized = normalize_package_path(path)
    payload = files.get(normalized)
    if payload is None:
        raise SkillAssetImportError(f"asset_file_missing:{normalized}")
    return _json_from_bytes(payload, path=normalized)


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _resolve_manifest_path(manifest_path: str) -> Path:
    raw = str(manifest_path or "").strip()
    if not raw:
        raise SkillAssetImportError("manifest_path_required")
    settings = get_settings()
    raw_repo_root = settings.skill_asset_repo_root
    repo_root = raw_repo_root.resolve(strict=False)
    candidate = Path(raw)
    if not candidate.is_absolute():
        candidate = raw_repo_root / raw
    if candidate.is_symlink():
        raise SkillAssetImportError("manifest_path_symlink_not_allowed")
    try:
        candidate.relative_to(raw_repo_root)
    except ValueError:
        pass
    else:
        probe = candidate.parent
        while True:
            if probe == raw_repo_root or probe == probe.parent:
                break
            if probe.exists() and probe.is_symlink():
                raise SkillAssetImportError("manifest_path_symlink_not_allowed")
            probe = probe.parent
    try:
        resolved = candidate.resolve(strict=True)
    except FileNotFoundError as exc:
        raise SkillAssetImportError("manifest_path_not_found") from exc
    if not resolved.is_file():
        raise SkillAssetImportError("manifest_path_not_file")
    if not _is_relative_to(resolved, repo_root):
        raise SkillAssetImportError("manifest_path_outside_asset_repo")
    return resolved


def _relative_repo_path(path: Path) -> str:
    repo_root = get_settings().skill_asset_repo_root.resolve(strict=False)
    try:
        return path.resolve(strict=False).relative_to(repo_root).as_posix()
    except ValueError:
        return str(path)


def _collect_asset_files(package_root: Path) -> dict[str, bytes]:
    resolved_root = package_root.resolve(strict=True)
    repo_root = get_settings().skill_asset_repo_root.resolve(strict=False)
    if not _is_relative_to(resolved_root, repo_root):
        raise SkillAssetImportError("package_root_outside_asset_repo")
    if package_root.is_symlink():
        raise SkillAssetImportError("asset_symlink_not_allowed:.")

    files: dict[str, bytes] = {}
    for path in sorted(package_root.rglob("*")):
        rel = path.relative_to(package_root).as_posix()
        if path.is_symlink():
            raise SkillAssetImportError(f"asset_symlink_not_allowed:{rel}")
        if not path.is_file():
            continue
        resolved = path.resolve(strict=True)
        if not _is_relative_to(resolved, resolved_root):
            raise SkillAssetImportError(f"asset_path_outside_package:{rel}")
        normalized = normalize_package_path(rel)
        files[normalized] = path.read_bytes()
    return files


def _asset_file_path(package_root: Path, rel_path: str) -> Path:
    normalized = normalize_package_path(rel_path)
    target = package_root / normalized
    if target.is_symlink():
        raise SkillAssetImportError(f"asset_symlink_not_allowed:{normalized}")
    try:
        resolved = target.resolve(strict=True)
    except FileNotFoundError as exc:
        raise SkillAssetImportError(f"asset_file_missing:{normalized}") from exc
    root = package_root.resolve(strict=True)
    if not resolved.is_file() or not _is_relative_to(resolved, root):
        raise SkillAssetImportError(f"asset_path_outside_package:{normalized}")
    return resolved


def _asset_skill_hash(skill_checksums: Mapping[str, Any]) -> str:
    return sha256_uri(_canonical_json_bytes(skill_checksums))


def _paths_under_prefix(files: Mapping[str, bytes], prefix: str) -> dict[str, bytes]:
    normalized_prefix = normalize_package_path(prefix).rstrip("/") + "/"
    return {
        path.removeprefix(normalized_prefix): payload
        for path, payload in files.items()
        if path.startswith(normalized_prefix)
    }


def _raise_checksum_issues(scope: str, issues: list[Any]) -> None:
    blocking = [issue for issue in issues if getattr(issue, "severity", "error") == "error"]
    if blocking:
        codes = ",".join(str(issue.code) for issue in blocking)
        raise SkillAssetImportError(f"{scope}_checksum_invalid:{codes}")


def _verify_root_manifest(files: Mapping[str, bytes]) -> dict[str, Any]:
    manifest = _load_json_file(files, "manifest.json")
    if manifest.get("schema_version") != SKILL_ASSET_SCHEMA_VERSION:
        raise SkillAssetImportError("manifest_schema_unsupported")
    if str(manifest.get("package_hash") or "") != _manifest_package_hash(manifest):
        raise SkillAssetImportError("manifest_package_hash_mismatch")
    root_checksums = _load_json_file(files, "checksums.json")
    _raise_checksum_issues("package", validate_checksums_manifest(root_checksums, files))
    skills = manifest.get("skills")
    if not isinstance(skills, list) or not skills:
        raise SkillAssetImportError("manifest_skills_missing")
    return manifest


def _verify_skill_item(files: Mapping[str, bytes], item: Mapping[str, Any]) -> dict[str, Any]:
    asset_path = normalize_package_path(str(item.get("asset_path") or ""))
    if not asset_path.startswith("skills/"):
        raise SkillAssetImportError(f"skill_asset_path_invalid:{asset_path}")
    skill_files = _paths_under_prefix(files, asset_path)
    if not skill_files:
        raise SkillAssetImportError(f"skill_asset_files_missing:{asset_path}")
    skill_checksums = _load_json_file(skill_files, "checksums.json")
    _raise_checksum_issues(
        "skill_asset",
        validate_checksums_manifest(skill_checksums, skill_files),
    )
    if str(item.get("asset_skill_hash") or "") != _asset_skill_hash(skill_checksums):
        raise SkillAssetImportError(f"asset_skill_hash_mismatch:{asset_path}")

    method_files = _paths_under_prefix(files, f"{asset_path}/method")
    if not method_files:
        raise SkillAssetImportError(f"method_package_missing:{asset_path}")
    method_issues = validate_portable_package_files(method_files)
    method_blocking = [issue for issue in method_issues if issue.severity == "error"]
    if method_blocking:
        codes = ",".join(issue.code for issue in method_blocking)
        raise SkillAssetImportError(f"method_package_invalid:{codes}")
    method_manifest = _load_json_file(method_files, "skill.pkg.json")
    return {
        "asset_path": asset_path,
        "skill_files": skill_files,
        "method_files": method_files,
        "method_manifest": method_manifest,
    }


def _load_verified_package(manifest_path: str) -> dict[str, Any]:
    resolved_manifest = _resolve_manifest_path(manifest_path)
    package_root = resolved_manifest.parent
    files = _collect_asset_files(package_root)
    manifest = _verify_root_manifest(files)
    verified_items = []
    for item in manifest["skills"]:
        if not isinstance(item, dict):
            raise SkillAssetImportError("manifest_skill_item_not_object")
        verified_items.append({**dict(item), **_verify_skill_item(files, item)})
    return {
        "manifest_path": resolved_manifest,
        "package_root": package_root,
        "files": files,
        "manifest": manifest,
        "items": verified_items,
    }


def _verified_package_hash(package: Mapping[str, Any]) -> str:
    manifest = package.get("manifest") if isinstance(package.get("manifest"), dict) else {}
    package_hash = str(manifest.get("package_hash") or "").strip()
    if not package_hash:
        raise SkillAssetImportError("import_package_hash_missing")
    return package_hash


def _assert_import_package_hash_matches(import_row: Mapping[str, Any], package: Mapping[str, Any]) -> None:
    expected = str(import_row.get("package_hash") or "").strip()
    if not expected:
        raise SkillAssetImportError("import_package_hash_missing")
    actual = _verified_package_hash(package)
    if actual != expected:
        raise SkillAssetImportError("import_package_hash_mismatch")


def _load_import_row(conn: Any, import_id: str) -> dict[str, Any]:
    row = fetch_one(conn, "SELECT * FROM skill_asset_imports WHERE import_id = %s", (import_id,))
    if not row:
        raise SkillAssetImportError("skill_asset_import_not_found")
    return dict(row)


def _project_import_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "import_id": row.get("import_id"),
        "source_export_id": row.get("source_export_id"),
        "source_git_repo": row.get("source_git_repo"),
        "source_git_commit_sha": row.get("source_git_commit_sha"),
        "manifest_path": row.get("manifest_path"),
        "package_hash": row.get("package_hash"),
        "status": row.get("status"),
        "result": loads_json(row.get("result_json"), None),
        "created_by": row.get("created_by"),
        "created_at": row.get("created_at"),
        "updated_at": row.get("updated_at"),
    }


def _summarize_verified_package(package: Mapping[str, Any]) -> dict[str, Any]:
    manifest = package["manifest"]
    skills = []
    for item in package["items"]:
        method_manifest = item["method_manifest"]
        source_skill = method_manifest.get("source_skill") if isinstance(method_manifest.get("source_skill"), dict) else {}
        source_version = (
            method_manifest.get("source_version") if isinstance(method_manifest.get("source_version"), dict) else {}
        )
        skills.append(
            {
                "skill_code": source_skill.get("skill_code") or item.get("skill_code"),
                "skill_name": source_skill.get("skill_name"),
                "source_skill_id": item.get("skill_id"),
                "source_version_id": item.get("skill_version_id"),
                "version_label": source_version.get("version_label") or item.get("version_label"),
                "asset_path": item.get("asset_path"),
                "asset_skill_hash": item.get("asset_skill_hash"),
                "method_package_hash": item.get("method_package_hash"),
                "external_interface_exported": bool(item.get("external_interface_exported")),
                "kb_doc_count": len(item.get("kb_docs") or []),
                "data_table_count": len(item.get("data_tables") or []),
            }
        )
    return {
        "ok": True,
        "dry_run": True,
        "schema_version": manifest.get("schema_version"),
        "manifest_path": _relative_repo_path(package["manifest_path"]),
        "source_export_id": manifest.get("export_id"),
        "export_type": manifest.get("export_type"),
        "source_env": manifest.get("source_env"),
        "target_env": manifest.get("target_env"),
        "package_hash": manifest.get("package_hash"),
        "skill_count": len(skills),
        "skills": skills,
    }


def create_skill_asset_import(
    conn: Any,
    *,
    manifest_path: str,
    source_git_repo: str | None = None,
    source_git_commit_sha: str | None = None,
    created_by: str,
) -> dict[str, Any]:
    package = _load_verified_package(manifest_path)
    manifest = package["manifest"]
    import_id = str(uuid.uuid4())
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO skill_asset_imports(
          import_id, source_export_id, source_git_repo, source_git_commit_sha,
          manifest_path, package_hash, status, result_json, created_by, created_at, updated_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, 'pending', NULL, %s, %s, %s)
        """,
        (
            import_id,
            manifest.get("export_id"),
            str(source_git_repo or "").strip() or None,
            str(source_git_commit_sha or "").strip() or None,
            _relative_repo_path(package["manifest_path"]),
            _verified_package_hash(package),
            created_by,
            now,
            now,
        ),
    )
    return get_skill_asset_import(conn, import_id)


def get_skill_asset_import(conn: Any, import_id: str) -> dict[str, Any]:
    return _project_import_row(_load_import_row(conn, import_id))


def preflight_skill_asset_import(conn: Any, import_id: str) -> dict[str, Any]:
    row = _load_import_row(conn, import_id)
    package = _load_verified_package(str(row.get("manifest_path") or ""))
    _assert_import_package_hash_matches(row, package)
    return _summarize_verified_package(package)


def _mark_import_failed_autocommit(import_id: str, error_text: str) -> None:
    pool = get_pool()
    with pool.connection() as conn:
        previous_autocommit = bool(getattr(conn, "autocommit", False))
        conn.autocommit = True
        try:
            execute(
                conn,
                """
                UPDATE skill_asset_imports
                SET status = 'failed',
                    result_json = %s,
                    updated_at = %s
                WHERE import_id = %s
                  AND status NOT IN ('installed', 'activated')
                """,
                (
                    dumps_json(
                        {
                            "schema_version": SKILL_ASSET_IMPORT_RESULT_SCHEMA_VERSION,
                            "ok": False,
                            "error_text": error_text,
                        }
                    ),
                    utc_now_iso(),
                    import_id,
                ),
            )
        finally:
            conn.autocommit = previous_autocommit


def _load_bundle_json(method_files: Mapping[str, bytes], path: str, default: Any) -> Any:
    payload = method_files.get(path)
    if payload is None:
        return default
    try:
        return json.loads(_decode_text(payload))
    except json.JSONDecodeError as exc:
        raise SkillAssetImportError(f"method_json_invalid:{path}") from exc


def _method_runtime_deps(method_files: Mapping[str, bytes]) -> dict[str, Any]:
    deps = _load_bundle_json(method_files, "dependencies/runtime_dependencies.json", {})
    return deps if isinstance(deps, dict) else {}


def _source_skill_defaults(method_manifest: Mapping[str, Any], method_files: Mapping[str, bytes]) -> dict[str, Any]:
    source_skill = method_manifest.get("source_skill") if isinstance(method_manifest.get("source_skill"), dict) else {}
    source_version = method_manifest.get("source_version") if isinstance(method_manifest.get("source_version"), dict) else {}
    method = method_manifest.get("method") if isinstance(method_manifest.get("method"), dict) else {}
    parsed = parse_skill_md(_decode_text(method_files.get("SKILL.md", b"")))
    overrides = parsed.overrides
    skill_code = str(source_skill.get("skill_code") or "").strip()
    if not skill_code:
        fallback_name = str(source_skill.get("skill_name") or overrides.get("skill_name") or "imported_skill")
        skill_code = re.sub(r"[^a-zA-Z0-9_]+", "_", fallback_name).strip("_").lower() or f"imported_{uuid.uuid4().hex[:8]}"
    return {
        "skill_code": skill_code,
        "skill_name": str(source_skill.get("skill_name") or overrides.get("skill_name") or skill_code).strip(),
        "skill_category": str(overrides.get("skill_category") or "general").strip() or "general",
        "applicable_review_type": str(
            method.get("method_type") or overrides.get("applicable_review_type") or "general_review"
        ).strip()
        or "general_review",
        "execution_profile": str(source_skill.get("execution_profile") or overrides.get("execution_profile") or "general_flexible"),
        "skill_kind": str(source_skill.get("skill_kind") or overrides.get("skill_kind") or "package"),
        "domain_engine": str(source_skill.get("domain_engine") or overrides.get("domain_engine") or "clinical"),
        "capability_type": str(method.get("capability_type") or overrides.get("capability_type") or "").strip() or None,
        "version_label": str(source_version.get("version_label") or overrides.get("version_label") or "imported").strip()
        or "imported",
        "clinical_intent": str(overrides.get("clinical_intent") or "").strip() or None,
        "logic_notes": parsed.body,
        "method_version": source_version.get("method_version"),
        "method_compile_hash": source_version.get("method_compile_hash"),
        "runtime_adapter": str(method.get("runtime_adapter") or "clinical_case"),
    }


def _find_skill_by_code(conn: Any, skill_code: str) -> dict[str, Any] | None:
    return fetch_one(conn, "SELECT * FROM skills WHERE skill_code = %s LIMIT 1", (skill_code,))


def _disable_previous_imported_resources(conn: Any, skill_id: str) -> None:
    execute(
        conn,
        """
        UPDATE skill_kb_bindings
        SET enabled = FALSE
        WHERE skill_id = %s
          AND doc_id IN (
            SELECT d.doc_id
            FROM kb_documents d
            JOIN files f ON f.file_id = d.source_file_id
            WHERE f.source_channel = %s
          )
        """,
        (skill_id, SKILL_ASSET_IMPORT_SOURCE_CHANNEL),
    )
    execute(
        conn,
        """
        UPDATE skill_data_tables
        SET enabled = FALSE, updated_at = %s
        WHERE skill_id = %s
          AND source_file_id IN (
            SELECT file_id FROM files WHERE source_channel = %s
          )
        """,
        (utc_now_iso(), skill_id, SKILL_ASSET_IMPORT_SOURCE_CHANNEL),
    )


def _persist_external_interface(
    conn: Any,
    *,
    package: Mapping[str, Any],
    item: Mapping[str, Any],
    skill_id: str,
    version_id: str,
    created_by: str,
) -> dict[str, Any] | None:
    path = f"{item['asset_path']}/external_interface.json"
    files = package["files"]
    if path not in files:
        return None
    payload = _load_json_file(files, path)
    interface_json = payload.get("interface_json")
    if not isinstance(interface_json, dict):
        raise SkillAssetImportError(f"external_interface_invalid:{path}")
    schema_version = str(payload.get("schema_version") or interface_json.get("schema_version") or "").strip()
    if not schema_version:
        raise SkillAssetImportError(f"external_interface_schema_missing:{path}")
    now = utc_now_iso()
    execute(
        conn,
        """
        INSERT INTO skill_version_external_interfaces(
            skill_version_id, skill_id, schema_version, interface_json,
            source, created_by, created_at, updated_at
        )
        VALUES (%s, %s, %s, %s::jsonb, %s, %s, %s, %s)
        ON CONFLICT (skill_version_id) DO UPDATE SET
            skill_id = EXCLUDED.skill_id,
            schema_version = EXCLUDED.schema_version,
            interface_json = EXCLUDED.interface_json,
            source = EXCLUDED.source,
            updated_at = EXCLUDED.updated_at
        """,
        (
            version_id,
            skill_id,
            schema_version,
            dumps_json(interface_json),
            SKILL_ASSET_IMPORT_SOURCE_CHANNEL,
            created_by,
            now,
            now,
        ),
    )
    return {"schema_version": schema_version, "source": SKILL_ASSET_IMPORT_SOURCE_CHANNEL}


def _single_payload_file_under_prefix(files: Mapping[str, bytes], prefix: str, *, excluded_name: str) -> str:
    normalized_prefix = normalize_package_path(prefix).rstrip("/") + "/"
    matches = [
        path
        for path in sorted(files)
        if path.startswith(normalized_prefix) and PurePosixPath(path).name != excluded_name
    ]
    if len(matches) != 1:
        raise SkillAssetImportError(f"asset_payload_file_count_invalid:{prefix}")
    return matches[0]


def _verify_sha256(metadata: Mapping[str, Any], payload: bytes, *, path: str) -> None:
    expected = str(metadata.get("sha256") or "").strip()
    if expected and expected != sha256_uri(payload):
        raise SkillAssetImportError(f"asset_payload_hash_mismatch:{path}")


def _import_kb_docs(
    conn: Any,
    *,
    package: Mapping[str, Any],
    item: Mapping[str, Any],
    skill_id: str,
    created_by: str,
) -> list[dict[str, Any]]:
    imported: list[dict[str, Any]] = []
    for entry in item.get("kb_docs") or []:
        if not isinstance(entry, dict):
            raise SkillAssetImportError("kb_doc_entry_invalid")
        metadata_path = normalize_package_path(str(entry.get("metadata_path") or ""))
        metadata = _load_json_file(package["files"], metadata_path)
        prefix = PurePosixPath(metadata_path).parent.as_posix()
        payload_path = _single_payload_file_under_prefix(package["files"], prefix, excluded_name="metadata.json")
        payload = package["files"][payload_path]
        _verify_sha256(metadata, payload, path=payload_path)
        source_path = _asset_file_path(package["package_root"], payload_path)
        original_name = str(metadata.get("original_name") or PurePosixPath(payload_path).name)
        structured_runtime_name = first_structured_runtime_file_name([
            original_name,
            payload_path,
            source_path.as_posix(),
        ])
        if structured_runtime_name:
            raise SkillAssetImportError(f"structured_runtime_file_not_document:{structured_runtime_name}")
        file_record = register_copied_file(
            conn,
            source_path=source_path,
            original_name=original_name,
            user_id=created_by,
            source_channel=SKILL_ASSET_IMPORT_SOURCE_CHANNEL,
            visibility_scope="user",
            owner_user_id=created_by,
        )
        doc_meta = create_pending_kb_document(
            conn,
            file_record=file_record,
            doc_type=str(metadata.get("doc_type") or "other"),
            version_label=metadata.get("version_label"),
            kb_tier="personal",
        )
        binding = metadata.get("binding") if isinstance(metadata.get("binding"), dict) else {}
        bind_existing_doc(
            conn,
            skill_id,
            str(doc_meta["doc_id"]),
            binding_scope=str(binding.get("binding_scope") or "specific_skill"),
            enabled=True,
            priority=int(binding.get("priority") or 0),
            binding_role=str(binding.get("binding_role") or "reference"),
        )
        imported.append(
            {
                "source_doc_id": metadata.get("doc_id"),
                "doc_id": doc_meta["doc_id"],
                "file_id": file_record["file_id"],
                "original_name": original_name,
                "index_status": doc_meta.get("index_status"),
                "is_searchable": bool(doc_meta.get("is_searchable")),
            }
        )
    return imported


def _import_data_tables(
    conn: Any,
    *,
    package: Mapping[str, Any],
    item: Mapping[str, Any],
    skill_id: str,
    created_by: str,
) -> list[dict[str, Any]]:
    imported: list[dict[str, Any]] = []
    for entry in item.get("data_tables") or []:
        if not isinstance(entry, dict):
            raise SkillAssetImportError("data_table_entry_invalid")
        metadata_path = normalize_package_path(str(entry.get("metadata_path") or ""))
        metadata = _load_json_file(package["files"], metadata_path)
        prefix = PurePosixPath(metadata_path).parent.as_posix()
        payload_path = f"{prefix}/data.csv"
        payload = package["files"].get(payload_path)
        if payload is None:
            raise SkillAssetImportError(f"data_table_csv_missing:{metadata_path}")
        _verify_sha256(metadata, payload, path=payload_path)
        source_path = _asset_file_path(package["package_root"], payload_path)
        original_name = str(metadata.get("original_name") or "data.csv")
        file_record = register_copied_file(
            conn,
            source_path=source_path,
            original_name=original_name if original_name.lower().endswith(".csv") else f"{original_name}.csv",
            user_id=created_by,
            source_channel=SKILL_ASSET_IMPORT_SOURCE_CHANNEL,
            visibility_scope="user",
            owner_user_id=created_by,
        )
        tables = import_csv_as_table(
            conn,
            skill_id,
            file_record["file_id"],
            file_record,
            file_record["original_name"],
            owner_user_id=created_by,
        )
        imported.extend(
            {
                "source_table_id": metadata.get("table_id"),
                "table_id": table.get("table_id"),
                "pg_table_name": table.get("pg_table_name"),
                "row_count": table.get("row_count"),
                "source_file_id": file_record["file_id"],
            }
            for table in tables
        )
    return imported


def _materialize_method_package(
    conn: Any,
    *,
    package: Mapping[str, Any],
    item: Mapping[str, Any],
    import_id: str,
    created_by: str,
) -> dict[str, Any]:
    method_files = item["method_files"]
    method_manifest = item["method_manifest"]
    defaults = _source_skill_defaults(method_manifest, method_files)
    imported_package = import_local_skill_package(
        conn,
        owner_user_id=created_by,
        files=[
            LocalPackageUpload(filename=path, relative_path=path, content=payload)
            for path, payload in sorted(method_files.items())
        ],
    )
    package_id = str(imported_package["package_id"])
    package_row = fetch_one(conn, "SELECT * FROM skill_packages WHERE package_id = %s", (package_id,)) or {}

    skill_row = _find_skill_by_code(conn, defaults["skill_code"])
    created_skill = False
    if skill_row:
        skill_id = str(skill_row["skill_id"])
    else:
        skill_id = create_skill(
            conn,
            {
                "skill_name": defaults["skill_name"],
                "skill_code": defaults["skill_code"],
                "skill_category": defaults["skill_category"],
                "applicable_review_type": defaults["applicable_review_type"],
                "execution_profile": defaults["execution_profile"],
                "skill_kind": defaults["skill_kind"],
                "domain_engine": defaults["domain_engine"],
                "capability_type": defaults["capability_type"],
                "visibility_scope": "user",
                "owner_user_id": created_by,
                "updated_by": created_by,
            },
        )
        created_skill = True

    runtime_deps = _method_runtime_deps(method_files)
    version_id = create_skill_version(
        conn,
        skill_id,
        {
            "version_label": defaults["version_label"],
            "clinical_intent": defaults["clinical_intent"],
            "logic_notes": defaults["logic_notes"],
            "input_schema": _load_bundle_json(method_files, "source/input_schema.json", {}),
            "output_schema": _load_bundle_json(method_files, "source/output_schema.json", {}),
            # A package cannot grant itself external operations: the binding is
            # stripped here and only an explicit in-platform create-version can
            # add one back.
            "skill_config": strip_untrusted_external_operations(
                _load_bundle_json(method_files, "source/skill_config.json", {})
            ),
            "section_schema": _load_bundle_json(method_files, "source/section_schema.json", {}),
            "facts_contract": _load_bundle_json(method_files, "source/facts_contract.json", {}),
            "report_template": _load_bundle_json(method_files, "source/report_template.json", {}),
            "authoring_meta": _load_bundle_json(method_files, "source/authoring_meta.json", {}),
            "reasoning_schema": _load_bundle_json(method_files, "source/reasoning_schema.json", {}),
            "compiled_dsl": _load_bundle_json(method_files, "compiled/compiled_dsl.json", {}),
            "runtime_bundle": _load_bundle_json(method_files, "compiled/runtime_bundle.json", {}),
            "authoring_bundle": _load_bundle_json(method_files, "compiled/authoring_bundle.json", {}),
            "launch_contract": _load_bundle_json(method_files, "compiled/launch_contract.json", {}),
            "runtime_adapter": defaults["runtime_adapter"],
            "runtime_mode": str(runtime_deps.get("runtime_mode") or "default"),
            "execution_protocol": str(runtime_deps.get("execution_protocol") or "code_block_v1"),
            "validation_result": "ok",
            "validation_messages": ["skill_asset_import_verified"],
            "package_id": package_id,
            "method_version": defaults["method_version"],
            "method_compile_hash": defaults["method_compile_hash"],
        },
    )
    _apply_portable_method_payload_to_version(
        conn,
        version_id=version_id,
        bundle_files=method_files,
        manifest=method_manifest,
    )

    bundle_root_path = str(package_row.get("bundle_root_path") or "")
    skill_md_path = str(Path(bundle_root_path) / "SKILL.md") if bundle_root_path else None
    execute(
        conn,
        """
        UPDATE skill_versions
        SET input_schema_json = %s,
            output_schema_json = %s,
            pack_format = %s,
            skill_md_path = %s,
            runtime_mode = %s,
            execution_protocol = %s,
            bundle_root_path = %s,
            package_id = %s,
            source_ref = %s,
            source_type = %s,
            authoring_source = %s,
            compatibility_status = %s,
            compatibility_report_json = %s,
            bundle_status = %s
        WHERE skill_version_id = %s
        """,
        (
            dumps_json(_load_bundle_json(method_files, "source/input_schema.json", {})),
            dumps_json(_load_bundle_json(method_files, "source/output_schema.json", {})),
            str(method_manifest.get("pack_format") or "clinical_method_bundle"),
            skill_md_path,
            str(runtime_deps.get("runtime_mode") or "default"),
            str(runtime_deps.get("execution_protocol") or "code_block_v1"),
            bundle_root_path or None,
            package_id,
            f"skill_asset_import:{import_id}:{item['asset_path']}",
            SKILL_ASSET_IMPORT_SOURCE_CHANNEL,
            SKILL_ASSET_IMPORT_SOURCE_CHANNEL,
            package_row.get("compatibility_status"),
            package_row.get("compatibility_report_json"),
            "staging",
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
    return {
        "skill_id": skill_id,
        "skill_version_id": version_id,
        "skill_code": defaults["skill_code"],
        "skill_name": defaults["skill_name"],
        "version_label": defaults["version_label"],
        "package_id": package_id,
        "created_skill": created_skill,
    }


def _install_skill_item(
    conn: Any,
    *,
    package: Mapping[str, Any],
    item: Mapping[str, Any],
    import_id: str,
    created_by: str,
    resources_disabled_for: set[str],
) -> dict[str, Any]:
    materialized = _materialize_method_package(
        conn,
        package=package,
        item=item,
        import_id=import_id,
        created_by=created_by,
    )
    skill_id = str(materialized["skill_id"])
    if skill_id not in resources_disabled_for:
        _disable_previous_imported_resources(conn, skill_id)
        resources_disabled_for.add(skill_id)
    kb_docs = _import_kb_docs(conn, package=package, item=item, skill_id=skill_id, created_by=created_by)
    data_tables = _import_data_tables(conn, package=package, item=item, skill_id=skill_id, created_by=created_by)
    external_interface = _persist_external_interface(
        conn,
        package=package,
        item=item,
        skill_id=skill_id,
        version_id=str(materialized["skill_version_id"]),
        created_by=created_by,
    )
    return {
        **materialized,
        "asset_path": item.get("asset_path"),
        "asset_skill_hash": item.get("asset_skill_hash"),
        "method_package_hash": item.get("method_package_hash"),
        "kb_docs": kb_docs,
        "data_tables": data_tables,
        "external_interface": external_interface,
    }


def _activation_item_from_result(result: Mapping[str, Any], *, skill_id: str, version_id: str) -> dict[str, Any] | None:
    for item in result.get("skills") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("skill_id")) == skill_id and str(item.get("skill_version_id")) == version_id:
            return item
    return None


def activate_verified_package_version(
    conn: Any,
    *,
    import_id: str,
    skill_id: str,
    version_id: str,
    release_note: str | None = None,
    activated_by: str = "system",
) -> list[str]:
    import_row = _load_import_row(conn, import_id)
    import_status = str(import_row.get("status") or "")
    if import_status not in {"installed", "activated"}:
        raise SkillAssetImportError("verified_activation_requires_installed_import")
    import_result = loads_json(import_row.get("result_json"), {})
    activation_item = None
    if isinstance(import_result, dict):
        activation_item = _activation_item_from_result(
            import_result,
            skill_id=skill_id,
            version_id=version_id,
        )
    if not isinstance(import_result, dict) or activation_item is None:
        raise SkillAssetImportError("verified_activation_item_not_in_import_result")

    version = fetch_one(
        conn,
        """
        SELECT skill_version_id, package_id, validation_result, clinical_intent, rule_templates_json, input_schema_json,
               logic_notes, runtime_mode, execution_protocol, agent_policy_json, bundle_root_path,
               origin_listing_id, compiled_dsl_json,
               authoring_source, source_type, method_source_doc_id, source_doc_ids_json,
               method_version, method_compile_hash, last_dryrun_run_id, dryrun_approved_at,
               runtime_adapter, section_schema_json, facts_contract_json, report_template_json,
               facts_contract_id, catalog_id, catalog_version, catalog_hash, report_template_id,
               authoring_bundle_json, launch_contract_json
        FROM skill_versions
        WHERE skill_id = %s AND skill_version_id = %s
        """,
        (skill_id, version_id),
    )
    if not version:
        raise SkillAssetImportError("version_not_found")
    if str(version.get("source_type") or "") != SKILL_ASSET_IMPORT_SOURCE_CHANNEL:
        raise SkillAssetImportError("verified_activation_requires_imported_version")
    if not str(version.get("package_id") or "").strip():
        raise SkillAssetImportError("verified_activation_package_missing")
    launch_contract = loads_json(version.get("launch_contract_json"), None)
    if not isinstance(launch_contract, dict) or not launch_contract:
        raise SkillAssetImportError("verified_activation_launch_contract_missing")
    # Verified-package activation publishes a version without going through the
    # publish API, so it runs the same Child completion gate. A package whose v3
    # contract is invalid or whose mandatory family validator is not connected
    # must not become a delegatable published Child.
    from app.services.skill_normalizer.publish_gate import assert_child_completion_contract
    from app.services.skill_normalizer.publish_gate_errors import PublishGateError

    try:
        assert_child_completion_contract(conn, version, caller="verified_package_activation")
    except PublishGateError as exc:
        raise SkillAssetImportError(f"verified_activation_{exc}") from exc

    from app.services.general_workflow_v2_service import assert_no_workflow_v2_definition

    # An imported package carries no saved-version test proof, so it is never a
    # route to publish a V2 Workflow.
    try:
        assert_no_workflow_v2_definition(
            version.get("compiled_dsl_json"), caller="verified_package_activation"
        )
    except ValueError as exc:
        raise SkillAssetImportError(f"verified_activation_{exc}") from exc

    skill_row = fetch_one(
        conn,
        """
        SELECT skill_id, skill_code, status, archived_at, execution_profile, visibility_scope,
               owner_user_id, updated_by, publish_restricted, applicable_review_type, capability_type
          FROM skills
         WHERE skill_id = %s
        """,
        (skill_id,),
    )
    _assert_can_transition_to_published(skill_row)
    if bool((skill_row or {}).get("publish_restricted")):
        raise SkillAssetImportError("verified_activation_publish_restricted")
    _validate_referenced_skill_scripts(conn, version)

    conn.execute("SELECT skill_id FROM skills WHERE skill_id = %s FOR UPDATE", (skill_id,)).fetchone()
    execute(conn, "UPDATE skill_versions SET is_published = 0 WHERE skill_id = %s", (skill_id,))
    execute(
        conn,
        """
        UPDATE skill_versions
        SET is_published = 1,
            release_note = %s,
            launch_contract_json = %s
        WHERE skill_id = %s AND skill_version_id = %s
        """,
        (release_note or f"skill asset import {import_id}", dumps_json(launch_contract), skill_id, version_id),
    )
    execute(conn, "UPDATE skills SET status = %s, updated_by = %s, updated_at = %s WHERE skill_id = %s", ("published", activated_by, utc_now_iso(), skill_id))

    warnings: list[str] = []
    pending_kb_docs = [
        doc
        for doc in activation_item.get("kb_docs") or []
        if isinstance(doc, dict) and not bool(doc.get("is_searchable"))
    ]
    if pending_kb_docs:
        warnings.append(f"imported KB documents pending indexing: {len(pending_kb_docs)}")
    try:
        from app.services.skill_snapshot_service import create_version_snapshot

        snapshot_manifest = create_version_snapshot(conn, skill_id, version_id)
        snapshot_bundle_root = str(snapshot_manifest.get("bundle_root_path") or "").strip()
        if snapshot_bundle_root:
            execute(
                conn,
                """
                UPDATE skill_versions
                   SET bundle_root_path = %s, bundle_status = 'ready'
                 WHERE skill_id = %s AND skill_version_id = %s
                """,
                (snapshot_bundle_root, skill_id, version_id),
            )
            version = {**version, "bundle_root_path": snapshot_bundle_root, "bundle_status": "ready"}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Snapshot creation failed for imported %s/%s: %s", skill_id[:8], version_id[:8], exc)
        if _referenced_skill_scripts(version.get("logic_notes")):
            raise SkillAssetImportError(f"cannot activate: bundle snapshot failed: {exc}") from exc
        warnings.append("bundle snapshot failed (see server log)")

    runtime_mode = str(version.get("runtime_mode") or "default")
    if runtime_mode == "deep_agent":
        pf_status, pf_error = _run_deep_agent_preflight(conn, version_id, version)
        if pf_status == "failed":
            warnings.append(f"deep_agent preflight failed: {pf_error}")

    binding_count = fetch_one(
        conn,
        "SELECT COUNT(1) AS cnt FROM skill_kb_bindings WHERE skill_id = %s AND enabled IS TRUE AND (binding_role IS NULL OR binding_role = 'reference')",
        (skill_id,),
    )
    if not binding_count or int(binding_count.get("cnt", 0)) == 0:
        warnings.append("该 Skill 尚未绑定任何知识库文档，推理时将缺少指南证据支持")
    hook_warning = _run_external_interface_profile_publish_hook(conn, skill_id, version_id)
    if hook_warning:
        warnings.append(hook_warning)
    return warnings


def distribute_skill_asset_import(
    conn: Any,
    import_id: str,
    *,
    distribution_scope: str = "system",
    distributed_by: str = "system",
) -> dict[str, Any]:
    """Promote an activated skill asset import to an explicit distribution scope.

    1D-lite supports only system distribution. Import and activation remain
    private/staged; this command is the single place that widens visibility for
    imported skills and their bound runtime resources.
    """
    scope = str(distribution_scope or "").strip().lower()
    if scope != "system":
        raise SkillAssetImportError(f"unsupported_distribution_scope:{distribution_scope}")

    row = _load_import_row(conn, import_id)
    status = str(row.get("status") or "")
    if status != "activated":
        raise SkillAssetImportError("distribution_requires_activated_import")
    result = loads_json(row.get("result_json"), {})
    if not isinstance(result, dict):
        raise SkillAssetImportError("activated_import_result_missing")

    package_hash = str(result.get("package_hash") or row.get("package_hash") or "").strip()
    command_id = f"skill_asset_distribution:{import_id}:{scope}:{package_hash or 'unknown'}"
    now = utc_now_iso()
    receipt_skills: list[dict[str, Any]] = []

    for item in result.get("skills") or []:
        if not isinstance(item, dict):
            continue
        skill_id = str(item.get("skill_id") or "").strip()
        if not skill_id:
            continue
        previous_skill = fetch_one(
            conn,
            "SELECT visibility_scope FROM skills WHERE skill_id = %s",
            (skill_id,),
        ) or {}
        execute(
            conn,
            """
            UPDATE skills
               SET visibility_scope = 'system',
                   updated_by = %s,
                   updated_at = %s
             WHERE skill_id = %s
            """,
            (distributed_by, now, skill_id),
        )

        kb_doc_ids: list[str] = []
        file_ids: list[str] = []
        for doc in item.get("kb_docs") or []:
            if not isinstance(doc, dict):
                continue
            doc_id = str(doc.get("doc_id") or "").strip()
            file_id = str(doc.get("file_id") or "").strip()
            if doc_id:
                kb_doc_ids.append(doc_id)
                execute(
                    conn,
                    """
                    UPDATE kb_documents
                       SET visibility_scope = 'system',
                           kb_tier = 'system'
                     WHERE doc_id = %s
                    """,
                    (doc_id,),
                )
            if file_id:
                file_ids.append(file_id)

        data_table_owner_changes: list[dict[str, Any]] = []
        for table in item.get("data_tables") or []:
            if not isinstance(table, dict):
                continue
            table_id = str(table.get("table_id") or "").strip()
            if table_id:
                previous_table = fetch_one(
                    conn,
                    "SELECT owner_user_id FROM skill_data_tables WHERE table_id = %s",
                    (table_id,),
                ) or {}
                execute(
                    conn,
                    "UPDATE skill_data_tables SET owner_user_id = 'system' WHERE table_id = %s",
                    (table_id,),
                )
                data_table_owner_changes.append(
                    {
                        "table_id": table_id,
                        "previous_owner_user_id": previous_table.get("owner_user_id"),
                        "new_owner_user_id": "system",
                    }
                )
            file_id = str(table.get("source_file_id") or "").strip()
            if file_id:
                file_ids.append(file_id)

        seen_files: set[str] = set()
        for file_id in file_ids:
            if file_id in seen_files:
                continue
            seen_files.add(file_id)
            execute(
                conn,
                "UPDATE files SET visibility_scope = 'system' WHERE file_id = %s",
                (file_id,),
            )

        receipt_skills.append(
            {
                "skill_id": skill_id,
                "previous_visibility_scope": previous_skill.get("visibility_scope"),
                "new_visibility_scope": "system",
                "kb_doc_ids": kb_doc_ids,
                "file_ids": sorted(seen_files),
                "data_table_ids": [
                    str(table.get("table_id") or "")
                    for table in item.get("data_tables") or []
                    if isinstance(table, dict) and str(table.get("table_id") or "").strip()
                ],
                "data_table_owner_changes": data_table_owner_changes,
            }
        )

    receipt = {
        "schema_version": SKILL_ASSET_DISTRIBUTION_RECEIPT_SCHEMA_VERSION,
        "command_id": command_id,
        "import_id": import_id,
        "distribution_scope": "system",
        "actor_user_id": distributed_by,
        "package_hash": package_hash or None,
        "created_at": now,
        "skills": receipt_skills,
    }
    existing_receipts = [
        receipt_row
        for receipt_row in result.get("distribution_receipts") or []
        if isinstance(receipt_row, dict) and receipt_row.get("command_id") != command_id
    ]
    updated = {
        **result,
        "distributed": True,
        "distribution_scope": "system",
        "distribution_receipts": existing_receipts + [receipt],
    }
    _persist_import_result(conn, import_id, status="activated", result=updated)
    conn.commit()
    return updated


def _persist_import_result(conn: Any, import_id: str, *, status: str, result: Mapping[str, Any]) -> None:
    execute(
        conn,
        """
        UPDATE skill_asset_imports
        SET status = %s,
            result_json = %s,
            updated_at = %s
        WHERE import_id = %s
        """,
        (status, dumps_json(dict(result)), utc_now_iso(), import_id),
    )


def _imported_kb_doc_ids(result: Mapping[str, Any]) -> list[str]:
    doc_ids: list[str] = []
    seen: set[str] = set()
    for skill in result.get("skills") or []:
        if not isinstance(skill, dict):
            continue
        for doc in skill.get("kb_docs") or []:
            if not isinstance(doc, dict):
                continue
            doc_id = str(doc.get("doc_id") or "").strip()
            if not doc_id or doc_id in seen:
                continue
            seen.add(doc_id)
            doc_ids.append(doc_id)
    return doc_ids


def _enqueue_imported_kb_docs(conn: Any, result: Mapping[str, Any]) -> list[str]:
    doc_ids = _imported_kb_doc_ids(result)
    if not doc_ids:
        return []

    # Asset import is a canonical ingest entry point like any other (Phase 3.2):
    # it persists a request first and delivers `doc_id + request_id`, so a
    # replayed delivery resolves to the same request instead of a second parse.
    from app.services.document_ingest_contract import OPERATION_ENSURE
    from app.services.document_ingest_request_service import IngestRequestConflict
    from app.services.kb_service import enqueue_canonical_ingest

    warnings: list[str] = []
    for doc_id in doc_ids:
        row = fetch_one(
            conn,
            "SELECT doc_id, index_status, is_searchable, active_job_id FROM kb_documents WHERE doc_id = %s",
            (doc_id,),
        )
        if not row:
            warnings.append(f"imported KB document missing before enqueue: {doc_id}")
            continue
        if bool(row.get("is_searchable")) or str(row.get("index_status") or "") == "success":
            continue
        if str(row.get("active_job_id") or "").strip():
            continue
        try:
            enqueue_canonical_ingest(
                conn,
                doc_id=doc_id,
                operation_kind=OPERATION_ENSURE,
                created_by="skill_asset_import",
                job_action="asset-import",
            )
        except IngestRequestConflict:
            # Another request already owns this document; it will be indexed by
            # that request, so this import must not create a second version.
            conn.rollback()
            continue
        except Exception as exc:  # noqa: BLE001
            # enqueue_canonical_ingest already compensated the request row and
            # cleared active_job_id; only the import warning is left to record.
            warnings.append(f"imported KB enqueue failed: {doc_id}: {exc}")
    return warnings


def _append_import_warnings(conn: Any, import_id: str, result: Mapping[str, Any], warnings: list[str]) -> dict[str, Any]:
    if not warnings:
        return dict(result)
    updated = {
        **dict(result),
        "warnings": list(result.get("warnings") or []) + warnings,
    }
    try:
        _persist_import_result(
            conn,
            import_id,
            status="activated" if bool(updated.get("activated")) else "installed",
            result=updated,
        )
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        logger.warning("Failed to persist post-commit import KB enqueue warnings", exc_info=True)
    return updated


def import_skill_asset_import(conn: Any, import_id: str, *, activate: bool = False) -> dict[str, Any]:
    try:
        row = _load_import_row(conn, import_id)
        status = str(row.get("status") or "")
        if status not in _VALID_IMPORT_STATUSES:
            raise SkillAssetImportError(f"invalid_import_status:{status}")
        if status == "activated":
            result = loads_json(row.get("result_json"), {})
            return result if isinstance(result, dict) else get_skill_asset_import(conn, import_id)
        if status == "installed" and not activate:
            result = loads_json(row.get("result_json"), {})
            return result if isinstance(result, dict) else get_skill_asset_import(conn, import_id)

        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"skill_asset_import:{import_id}",)).fetchone()
        row = _load_import_row(conn, import_id)
        status = str(row.get("status") or "")
        if status == "activated":
            result = loads_json(row.get("result_json"), {})
            return result if isinstance(result, dict) else get_skill_asset_import(conn, import_id)
        if status == "installed":
            installed_result = loads_json(row.get("result_json"), {})
            if not isinstance(installed_result, dict):
                raise SkillAssetImportError("installed_import_result_missing")
        else:
            package = _load_verified_package(str(row.get("manifest_path") or ""))
            _assert_import_package_hash_matches(row, package)
            resources_disabled_for: set[str] = set()
            installed = [
                _install_skill_item(
                    conn,
                    package=package,
                    item=item,
                    import_id=import_id,
                    created_by=str(row.get("created_by") or "system"),
                    resources_disabled_for=resources_disabled_for,
                )
                for item in package["items"]
            ]
            manifest = package["manifest"]
            installed_result = {
                "schema_version": SKILL_ASSET_IMPORT_RESULT_SCHEMA_VERSION,
                "ok": True,
                "import_id": import_id,
                "source_export_id": manifest.get("export_id"),
                "source_git_repo": row.get("source_git_repo"),
                "source_git_commit_sha": row.get("source_git_commit_sha"),
                "manifest_path": _relative_repo_path(package["manifest_path"]),
                "package_hash": manifest.get("package_hash"),
                "activated": False,
                "skills": installed,
                "warnings": [],
            }
            _persist_import_result(conn, import_id, status="installed", result=installed_result)

        if activate:
            activation_warnings: list[str] = []
            for item in installed_result.get("skills") or []:
                if not isinstance(item, dict):
                    continue
                warnings = activate_verified_package_version(
                    conn,
                    import_id=import_id,
                    skill_id=str(item["skill_id"]),
                    version_id=str(item["skill_version_id"]),
                    activated_by=str(row.get("created_by") or "system"),
                )
                item["activation_warnings"] = warnings
                activation_warnings.extend(warnings)
            installed_result = {
                **installed_result,
                "activated": True,
                "warnings": list(installed_result.get("warnings") or []) + activation_warnings,
            }
            _persist_import_result(conn, import_id, status="activated", result=installed_result)

        conn.commit()
        try:
            enqueue_warnings = _enqueue_imported_kb_docs(conn, installed_result)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to enqueue imported KB documents", exc_info=True)
            enqueue_warnings = [f"imported KB enqueue failed: {exc}"]
        installed_result = _append_import_warnings(
            conn,
            import_id,
            installed_result,
            enqueue_warnings,
        )
        return installed_result
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            logger.warning("Failed to rollback skill asset import transaction", exc_info=True)
        try:
            _mark_import_failed_autocommit(import_id, str(exc))
        except Exception:
            logger.warning("Failed to persist skill asset import failure status", exc_info=True)
        raise
