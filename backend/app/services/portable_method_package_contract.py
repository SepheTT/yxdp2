from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from typing import Any, Mapping, Optional


PORTABLE_PACKAGE_SCHEMA_VERSION = "portable-skill-package/v1"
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


def validate_portable_manifest(
    manifest: Any,
    *,
    file_paths: Optional[set[str]] = None,
) -> list[PortablePackageIssue]:
    issues: list[PortablePackageIssue] = []
    if not isinstance(manifest, dict):
        return [PortablePackageIssue("manifest_not_object", "skill.pkg.json must be an object", "skill.pkg.json")]

    if manifest.get("schema_version") != PORTABLE_PACKAGE_SCHEMA_VERSION:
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
        for required in sorted(PORTABLE_PACKAGE_REQUIRED_FILES):
            if required not in normalized_file_paths:
                issues.append(PortablePackageIssue("package_required_file_missing", "portable package required file is missing", required))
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
        "export_kind": PORTABLE_PACKAGE_EXPORT_KIND,
        "export_modes": sorted(PORTABLE_PACKAGE_EXPORT_MODES),
        "required_files": sorted(PORTABLE_PACKAGE_REQUIRED_FILES),
        "checksums_schema_version": PORTABLE_CHECKSUMS_SCHEMA_VERSION,
    }
