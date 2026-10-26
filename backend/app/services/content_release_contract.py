from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import unicodedata
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Mapping


CONTENT_RELEASE_SCHEMA_VERSION = "yxdp2_content_release/v1"
CONTENT_RECEIPT_SCHEMA_VERSION = "yxdp2_content_receipt/v1"
CONTENT_CHECKSUMS_SCHEMA_VERSION = "yxdp2_content_checksums/v1"

SUPPORTED_ASSET_FAMILIES = frozenset(
    {
        "general_workflow_v2",
        "general_skill",
        "uploaded_knowledge",
        "distilled_knowledge",
    }
)

MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_TOTAL_EXPANDED_BYTES = 500 * 1024 * 1024
MAX_FILE_COUNT = 2_000
MAX_COMPRESSION_RATIO = 100

_ROOT_FILES = frozenset({"manifest.json", "CHECKSUMS.json"})
_ERROR_CATEGORIES = frozenset(
    {"fatal", "retryable", "remediation_required", "restore_required"}
)


class ContentReleaseError(ValueError):
    """Stable, non-PHI content release failure."""

    def __init__(
        self,
        code: str,
        *,
        category: str = "fatal",
        detail: str | None = None,
        current_state: str | None = None,
        target_step: int | None = None,
        blockers: Iterable[Mapping[str, Any]] | None = None,
        removals: Iterable[Mapping[str, Any]] | None = None,
    ) -> None:
        if category not in _ERROR_CATEGORIES:
            raise ValueError("invalid_content_release_error_category")
        self.code = str(code)
        self.category = category
        self.detail = detail or self.code
        self.current_state = current_state
        self.target_step = target_step
        self.blockers = [dict(item) for item in (blockers or [])]
        self.removals = None if removals is None else [dict(item) for item in removals]
        super().__init__(self.code)

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "category": self.category,
            "detail": self.detail,
            "current_state": self.current_state,
            "target_step": self.target_step,
            "blockers": self.blockers,
            **({"removals": self.removals} if self.removals is not None else {}),
        }


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def sha256_uri(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def normalize_asset_key(value: Any) -> str:
    key = unicodedata.normalize("NFC", str(value or "").strip())
    if not key:
        raise ContentReleaseError("asset_key_required")
    if len(key.encode("utf-8")) > 512:
        raise ContentReleaseError("asset_key_too_long")
    if any(ord(char) < 32 or ord(char) == 127 for char in key):
        raise ContentReleaseError("asset_key_contains_control_character")
    return key


def _asset_identity(asset: Mapping[str, Any]) -> tuple[str, str]:
    asset_type = str(asset.get("asset_type") or "").strip()
    if not asset_type:
        raise ContentReleaseError("asset_type_required")
    return asset_type, normalize_asset_key(asset.get("asset_key"))


def desired_state_hash(assets: Iterable[Mapping[str, Any]]) -> str:
    normalized: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for raw in assets:
        asset = dict(raw)
        identity = _asset_identity(asset)
        if identity in seen:
            raise ContentReleaseError("duplicate_asset_key")
        seen.add(identity)
        family = str(asset.get("family") or "").strip()
        if family not in SUPPORTED_ASSET_FAMILIES:
            raise ContentReleaseError("unsupported_asset_family")
        content_hash = str(asset.get("content_hash") or "").strip()
        _require_sha256_uri(content_hash, "asset_content_hash_invalid")
        dependencies = sorted(
            {
                normalize_asset_key(item)
                for item in (asset.get("dependencies") or [])
            }
        )
        normalized.append(
            {
                "asset_type": identity[0],
                "asset_key": identity[1],
                "family": family,
                "content_hash": content_hash,
                "required": bool(asset.get("required", True)),
                "dependencies": dependencies,
            }
        )
    normalized.sort(key=lambda item: (item["asset_type"], item["asset_key"]))
    return sha256_uri(canonical_json_bytes(normalized))


def _require_sha256_uri(value: str, code: str) -> None:
    if len(value) != 71 or not value.startswith("sha256:"):
        raise ContentReleaseError(code)
    try:
        int(value[7:], 16)
    except ValueError as exc:
        raise ContentReleaseError(code) from exc


def manifest_hash(manifest: Mapping[str, Any]) -> str:
    projected = dict(manifest)
    projected.pop("manifest_hash", None)
    return sha256_uri(canonical_json_bytes(projected))


def validate_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    value = dict(manifest)
    if value.get("schema_version") != CONTENT_RELEASE_SCHEMA_VERSION:
        raise ContentReleaseError("content_release_schema_unsupported")
    for field in (
        "release_id",
        "source_environment_key",
        "target_environment_key",
        "created_at",
    ):
        if not str(value.get(field) or "").strip():
            raise ContentReleaseError(f"manifest_{field}_required")

    assets = value.get("assets")
    if not isinstance(assets, list) or not assets:
        raise ContentReleaseError("manifest_assets_required")
    calculated_state_hash = desired_state_hash(assets)
    if value.get("desired_state_hash") != calculated_state_hash:
        raise ContentReleaseError("desired_state_hash_mismatch")
    asset_keys = {
        normalize_asset_key(asset.get("asset_key"))
        for asset in assets
        if isinstance(asset, dict)
    }
    for asset in assets:
        if not isinstance(asset, dict):
            continue
        for dependency in asset.get("dependencies") or []:
            if normalize_asset_key(dependency) not in asset_keys:
                raise ContentReleaseError("manifest_dependency_asset_missing")

    target = value.get("target_requirements")
    if not isinstance(target, dict):
        raise ContentReleaseError("target_requirements_required")
    if not str(target.get("git_commit_sha") or "").strip():
        raise ContentReleaseError("target_git_commit_required")
    capabilities = target.get("schema_capabilities")
    if not isinstance(capabilities, list) or not capabilities:
        raise ContentReleaseError("target_schema_capabilities_required")

    # Defined here but deliberately not advertised by the target until PR4.
    from app.services.general_skill_release_codec import GENERAL_SKILL_CAPABILITY
    general_keys = {item["asset_key"] for item in assets if item.get("family") == "general_skill"}
    if general_keys and not {"content_release_v1", GENERAL_SKILL_CAPABILITY}.issubset(capabilities):
        raise ContentReleaseError("general_skill_target_capability_required")
    for item in assets:
        if item.get("family") == "general_skill":
            prefix = _validate_member_name(str(item.get("payload_prefix") or ""), payload_only=True)
            if prefix.endswith("/") or item.get("asset_type") != "skill":
                raise ContentReleaseError("general_skill_asset_identity_invalid")
            if any(other is not item and str(other.get("payload_prefix") or "").startswith(prefix + "/")
                   for other in assets):
                raise ContentReleaseError("general_skill_payload_prefix_overlap")
            if sum(other.get("payload_prefix") == prefix for other in assets) != 1:
                raise ContentReleaseError("general_skill_payload_prefix_overlap")

    based_on = value.get("based_on")
    if based_on is not None:
        if not isinstance(based_on, dict):
            raise ContentReleaseError("based_on_invalid")
        if not str(based_on.get("receipt_id") or "").strip():
            raise ContentReleaseError("based_on_receipt_required")
        _require_sha256_uri(
            str(based_on.get("desired_state_hash") or ""),
            "based_on_desired_state_hash_invalid",
        )

    file_entries = value.get("files")
    if not isinstance(file_entries, list) or not file_entries:
        raise ContentReleaseError("manifest_files_required")
    seen_paths: set[str] = set()
    for entry in file_entries:
        if not isinstance(entry, dict):
            raise ContentReleaseError("manifest_file_entry_invalid")
        path = _validate_member_name(str(entry.get("path") or ""), payload_only=True)
        if path in seen_paths:
            raise ContentReleaseError("manifest_file_duplicate")
        seen_paths.add(path)
        _require_sha256_uri(str(entry.get("sha256") or ""), "manifest_file_hash_invalid")
        size = entry.get("size_bytes")
        if not isinstance(size, int) or size < 0 or size > MAX_FILE_BYTES:
            raise ContentReleaseError("manifest_file_size_invalid")

    expected_manifest_hash = value.get("manifest_hash")
    _require_sha256_uri(str(expected_manifest_hash or ""), "manifest_hash_invalid")
    if expected_manifest_hash != manifest_hash(value):
        raise ContentReleaseError("manifest_hash_mismatch")
    return value


def build_manifest(
    *,
    release_id: str,
    source_environment_key: str,
    target_environment_key: str,
    created_at: str,
    target_git_commit_sha: str,
    target_schema_capabilities: Iterable[str],
    assets: Iterable[Mapping[str, Any]],
    files: Iterable[Mapping[str, Any]],
    based_on: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    projected_assets = [dict(asset) for asset in assets]
    projected_files = sorted(
        [dict(entry) for entry in files], key=lambda item: str(item.get("path") or "")
    )
    manifest: dict[str, Any] = {
        "schema_version": CONTENT_RELEASE_SCHEMA_VERSION,
        "release_id": str(release_id),
        "source_environment_key": str(source_environment_key),
        "target_environment_key": str(target_environment_key),
        "created_at": str(created_at),
        "based_on": dict(based_on) if based_on else None,
        "target_requirements": {
            "git_commit_sha": str(target_git_commit_sha),
            "schema_capabilities": sorted({str(item) for item in target_schema_capabilities}),
        },
        "assets": projected_assets,
        "desired_state_hash": desired_state_hash(projected_assets),
        "files": projected_files,
    }
    manifest["manifest_hash"] = manifest_hash(manifest)
    return validate_manifest(manifest)


def build_checksums(files: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    projected = sorted(
        [
            {
                "path": _validate_member_name(str(item.get("path") or ""), payload_only=True),
                "sha256": str(item.get("sha256") or ""),
                "size_bytes": int(item.get("size_bytes") or 0),
            }
            for item in files
        ],
        key=lambda item: item["path"],
    )
    for item in projected:
        _require_sha256_uri(item["sha256"], "checksums_file_hash_invalid")
    return {"schema_version": CONTENT_CHECKSUMS_SCHEMA_VERSION, "files": projected}


def _validate_member_name(name: str, *, payload_only: bool = False) -> str:
    if not name or "\x00" in name or "\\" in name:
        raise ContentReleaseError("archive_path_unsafe")
    if any(part in {"", ".", ".."} for part in name.rstrip("/").split("/")):
        raise ContentReleaseError("archive_path_unsafe")
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ContentReleaseError("archive_path_unsafe")
    normalized = path.as_posix()
    if payload_only and not normalized.startswith("payload/"):
        raise ContentReleaseError("archive_payload_path_required")
    return normalized


def _is_zip_symlink(info: zipfile.ZipInfo) -> bool:
    mode = info.external_attr >> 16
    return bool(mode and stat.S_ISLNK(mode))


@dataclass(frozen=True)
class ValidatedArchive:
    archive_sha256: str
    archive_bytes: int
    expanded_bytes: int
    file_count: int
    manifest: dict[str, Any]


def validate_content_archive(
    archive_path: Path,
    *,
    max_archive_bytes: int = MAX_ARCHIVE_BYTES,
    max_file_bytes: int = MAX_FILE_BYTES,
    max_total_expanded_bytes: int = MAX_TOTAL_EXPANDED_BYTES,
    max_file_count: int = MAX_FILE_COUNT,
    max_compression_ratio: int = MAX_COMPRESSION_RATIO,
) -> ValidatedArchive:
    path = archive_path.resolve(strict=True)
    archive_bytes = path.stat().st_size
    if archive_bytes <= 0:
        raise ContentReleaseError("archive_empty")
    if archive_bytes > max_archive_bytes:
        raise ContentReleaseError("archive_too_large")

    try:
        package = zipfile.ZipFile(path, "r")
    except (zipfile.BadZipFile, OSError) as exc:
        raise ContentReleaseError("archive_invalid") from exc

    with package:
        infos = package.infolist()
        file_infos = [info for info in infos if not info.is_dir()]
        if len(file_infos) > max_file_count:
            raise ContentReleaseError("archive_file_count_exceeded")
        names: set[str] = set()
        expanded_bytes = 0
        compressed_bytes = 0
        for info in infos:
            name = _validate_member_name(info.filename)
            if name in names:
                raise ContentReleaseError("archive_duplicate_path")
            names.add(name)
            if info.flag_bits & 0x1:
                raise ContentReleaseError("archive_encrypted_entry_unsupported")
            if _is_zip_symlink(info):
                raise ContentReleaseError("archive_symlink_forbidden")
            if info.is_dir():
                continue
            if name not in _ROOT_FILES and not name.startswith("payload/"):
                raise ContentReleaseError("archive_unknown_root_entry")
            if info.file_size > max_file_bytes:
                raise ContentReleaseError("archive_file_too_large")
            expanded_bytes += info.file_size
            compressed_bytes += info.compress_size
            if expanded_bytes > max_total_expanded_bytes:
                raise ContentReleaseError("archive_expanded_size_exceeded")
            if info.file_size and info.compress_size == 0:
                raise ContentReleaseError("archive_compression_ratio_exceeded")
            if info.compress_size and info.file_size / info.compress_size > max_compression_ratio:
                raise ContentReleaseError("archive_compression_ratio_exceeded")
        if expanded_bytes and compressed_bytes and expanded_bytes / compressed_bytes > max_compression_ratio:
            raise ContentReleaseError("archive_compression_ratio_exceeded")
        if not _ROOT_FILES.issubset(names):
            raise ContentReleaseError("archive_contract_files_missing")

        try:
            manifest = json.loads(package.read("manifest.json"))
            checksums = json.loads(package.read("CHECKSUMS.json"))
        except (KeyError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ContentReleaseError("archive_contract_json_invalid") from exc
        if not isinstance(manifest, dict) or not isinstance(checksums, dict):
            raise ContentReleaseError("archive_contract_json_invalid")
        validated_manifest = validate_manifest(manifest)
        if checksums.get("schema_version") != CONTENT_CHECKSUMS_SCHEMA_VERSION:
            raise ContentReleaseError("checksums_schema_unsupported")
        checksum_entries = checksums.get("files")
        if not isinstance(checksum_entries, list):
            raise ContentReleaseError("checksums_files_invalid")
        manifest_files = validated_manifest["files"]
        if canonical_json_bytes(checksum_entries) != canonical_json_bytes(manifest_files):
            raise ContentReleaseError("checksums_manifest_mismatch")
        expected_payload_paths = {str(item["path"]) for item in manifest_files}
        actual_payload_paths = {name for name in names if name.startswith("payload/")}
        if expected_payload_paths != actual_payload_paths:
            raise ContentReleaseError("archive_payload_inventory_mismatch")
        for item in manifest_files:
            member = str(item["path"])
            data = package.read(member)
            if len(data) != int(item["size_bytes"]):
                raise ContentReleaseError("archive_payload_size_mismatch")
            if sha256_uri(data) != item["sha256"]:
                raise ContentReleaseError("archive_payload_hash_mismatch")
        _validate_general_skill_archive_payloads(package, validated_manifest)

    return ValidatedArchive(
        archive_sha256=sha256_file(path),
        archive_bytes=archive_bytes,
        expanded_bytes=expanded_bytes,
        file_count=len(file_infos),
        manifest=validated_manifest,
    )


def _validate_general_skill_archive_payloads(package: zipfile.ZipFile, manifest: dict) -> None:
    from app.services.general_skill_release_codec import validate_general_skill_payload, validate_source_provenance

    paths = {item["path"] for item in manifest["files"]}
    for asset in manifest["assets"]:
        if asset.get("family") != "general_skill":
            continue
        prefix = asset["payload_prefix"] + "/"
        asset_path = prefix + "asset.json"
        provenance_path = prefix + "source-provenance.json"
        if not {asset_path, provenance_path}.issubset(paths):
            raise ContentReleaseError("general_skill_payload_files_missing")
        try:
            payload = json.loads(package.read(asset_path))
            provenance = json.loads(package.read(provenance_path))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ContentReleaseError("general_skill_payload_json_invalid") from exc
        if not isinstance(payload, dict):
            raise ContentReleaseError("general_skill_payload_json_invalid")
        validate_source_provenance(provenance)
        bundle_prefix = prefix + "bundle/"
        bundle = {path[len(bundle_prefix):]: package.read(path) for path in paths if path.startswith(bundle_prefix)}
        if {path for path in paths if path.startswith(prefix)} != {asset_path, provenance_path} | {bundle_prefix + key for key in bundle}:
            raise ContentReleaseError("general_skill_payload_inventory_mismatch")
        validate_general_skill_payload(payload, asset=asset, manifest_assets=manifest["assets"], bundle_bytes=bundle)
    # Only the new bounded automatic-batch payload uses this projection. Existing
    # pilot workflow archives keep their original transport contract.
    from app.services.general_skill_release_codec import project_general_batch_content, general_skill_judge_content_hash
    for asset in manifest["assets"]:
        if asset.get("family") != "general_workflow_v2":
            continue
        path = str(asset.get("payload_prefix") or "") + "/workflow.json"
        if path not in package.namelist():
            continue
        try:
            payload = json.loads(package.read(path))
        except (ValueError, UnicodeDecodeError) as exc:
            raise ContentReleaseError("general_skill_batch_payload_invalid") from exc
        if not isinstance(payload, dict):
            raise ContentReleaseError("general_skill_batch_payload_invalid")
        if payload.get("projection_version") != "general_batch_content/v1":
            continue
        projection = project_general_batch_content(payload)
        digest = sha256_uri(canonical_json_bytes(projection))
        if digest != payload.get("content_hash") or digest != asset["content_hash"]:
            raise ContentReleaseError("general_skill_batch_content_hash_mismatch")
        dependency = payload["judge_dependency"]
        if asset.get("dependencies") != [dependency["asset_key"]]:
            raise ContentReleaseError("general_skill_batch_judge_mismatch")
        matches = [item for item in manifest["assets"] if item["asset_key"] == dependency["asset_key"] and item["family"] == "general_skill"]
        if len(matches) != 1:
            raise ContentReleaseError("general_skill_batch_judge_mismatch")
        judge = json.loads(package.read(matches[0]["payload_prefix"] + "/asset.json"))
        if general_skill_judge_content_hash(judge) != dependency["content_hash"]:
            raise ContentReleaseError("general_skill_batch_judge_mismatch")
        identity = matches[0].get("source_identity") or {}
        def visit(graph):
            for node in graph.get("nodes") or []:
                if node.get("type") == "skill" and any(node["config"].get(key) != identity.get(key) for key in ("skill_id", "skill_version_id")):
                    raise ContentReleaseError("general_skill_batch_judge_mismatch")
                if node.get("config", {}).get("body") is not None:
                    visit(node["config"]["body"])
        visit(payload["editable_definition"])
        validate_source_provenance(payload)


def extract_validated_content_archive(archive_path: Path, destination: Path) -> ValidatedArchive:
    validated = validate_content_archive(archive_path)
    destination = destination.resolve(strict=False)
    destination.mkdir(parents=True, exist_ok=False)
    try:
        with zipfile.ZipFile(archive_path, "r") as package:
            for info in package.infolist():
                if info.is_dir():
                    continue
                relative = _validate_member_name(info.filename)
                target = (destination / relative).resolve(strict=False)
                try:
                    target.relative_to(destination)
                except ValueError as exc:
                    raise ContentReleaseError("archive_path_unsafe") from exc
                target.parent.mkdir(parents=True, exist_ok=True)
                with package.open(info, "r") as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)
                os.chmod(target, 0o600)
    except Exception:
        shutil.rmtree(destination, ignore_errors=True)
        raise
    return validated
