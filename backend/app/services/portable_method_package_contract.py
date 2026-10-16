from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from typing import Any, Mapping, Optional


PORTABLE_CHECKSUMS_SCHEMA_VERSION = "portable-package-checksums/v1"


# Runtime currently consumes sheet_name; user_select is reserved for V2+ UI semantics.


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
