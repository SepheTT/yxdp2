#!/usr/bin/env python3
"""Verify the three frozen Pi package artifacts against all Phase 0 evidence."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
from pathlib import Path, PurePosixPath
import tarfile


CONTRACT_ROOT = Path(__file__).resolve().parent
REPOSITORY_ROOT = CONTRACT_ROOT.parents[2]
RUNTIME_ROOT = REPOSITORY_ROOT / "agent-runtime"
PACKAGE_KEYS = {
    "@earendil-works/pi-agent-core": "pi-agent-core",
    "@earendil-works/pi-ai": "pi-ai",
    "@earendil-works/pi-telemetry": "pi-telemetry",
}


def read_json(path: Path) -> dict[str, object]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise AssertionError(f"json_object_required:{path.name}")
    return value


def digest(path: Path, algorithm: str) -> str:
    value = hashlib.new(algorithm)
    with path.open("rb") as artifact:
        for chunk in iter(lambda: artifact.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def collect_file_references(value: object) -> list[str]:
    if isinstance(value, dict):
        return [
            reference
            for child in value.values()
            for reference in collect_file_references(child)
        ]
    if isinstance(value, list):
        return [
            reference
            for child in value
            for reference in collect_file_references(child)
        ]
    if isinstance(value, str) and value.startswith("file:"):
        return [value]
    return []


def tarball_files(path: Path) -> list[str]:
    files: list[str] = []
    with tarfile.open(path, "r:gz") as archive:
        for member in archive.getmembers():
            member_path = PurePosixPath(member.name)
            if member_path.is_absolute() or ".." in member_path.parts:
                raise AssertionError(f"unsafe_tar_path:{path.name}:{member.name}")
            if not member.isfile():
                continue
            if not member_path.parts or member_path.parts[0] != "package":
                raise AssertionError(f"unexpected_tar_root:{path.name}:{member.name}")
            files.append(str(PurePosixPath(*member_path.parts[1:])))
    return sorted(files)


def sbom_component(
    sbom: dict[str, object], name: str, version: str
) -> dict[str, object]:
    components = sbom.get("components")
    if not isinstance(components, list):
        raise AssertionError("sbom_components_invalid")
    matches = [
        component
        for component in components
        if isinstance(component, dict)
        and component.get("name") == name
        and component.get("version") == version
    ]
    if len(matches) != 1:
        raise AssertionError(f"sbom_component_count_invalid:{name}:{len(matches)}")
    return matches[0]


def component_hash(component: dict[str, object], algorithm: str) -> str:
    hashes = component.get("hashes")
    if not isinstance(hashes, list):
        raise AssertionError(f"sbom_hashes_invalid:{component.get('name')}")
    values = [
        item.get("content")
        for item in hashes
        if isinstance(item, dict) and item.get("alg") == algorithm
    ]
    if len(values) != 1 or not isinstance(values[0], str):
        raise AssertionError(
            f"sbom_hash_count_invalid:{component.get('name')}:{algorithm}"
        )
    return values[0]


def verify_distribution_ref(component: dict[str, object], filename: str) -> None:
    references = component.get("externalReferences")
    if not isinstance(references, list):
        raise AssertionError(f"sbom_references_invalid:{component.get('name')}")
    distributions = [
        item.get("url")
        for item in references
        if isinstance(item, dict) and item.get("type") == "distribution"
    ]
    expected = f"urn:yxdp2:artifact:{filename}"
    if distributions != [expected]:
        raise AssertionError(f"sbom_distribution_ref_invalid:{component.get('name')}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--agent-core", type=Path, required=True)
    parser.add_argument("--ai", type=Path, required=True)
    parser.add_argument("--telemetry", type=Path, required=True)
    args = parser.parse_args()
    supplied = {
        "@earendil-works/pi-agent-core": args.agent_core,
        "@earendil-works/pi-ai": args.ai,
        "@earendil-works/pi-telemetry": args.telemetry,
    }

    dependencies = read_json(CONTRACT_ROOT / "offline-dependencies.json")
    pi_packages = dependencies.get("pi_fork_packages")
    if not isinstance(pi_packages, dict):
        raise AssertionError("offline_pi_packages_invalid")
    artifacts = pi_packages.get("artifacts")
    if not isinstance(artifacts, list):
        raise AssertionError("offline_pi_artifacts_invalid")
    expected_artifacts = {
        item["name"]: item for item in artifacts if isinstance(item, dict)
    }
    if set(expected_artifacts) != set(PACKAGE_KEYS):
        raise AssertionError("offline_pi_artifact_set_invalid")

    bundle_directories = {path.resolve().parent for path in supplied.values()}
    if len(bundle_directories) != 1:
        raise AssertionError("pi_bundle_directory_mismatch")
    bundle_directory = next(iter(bundle_directories))
    approved_bundle_root = (REPOSITORY_ROOT / "third_party" / "pi").resolve()
    if not bundle_directory.is_relative_to(approved_bundle_root):
        raise AssertionError("pi_bundle_outside_repository_policy")
    manifest = read_json(bundle_directory / "manifest.json")
    if (
        manifest.get("schema_version") != "yxdp2.pi-offline-bundle.v1"
        or manifest.get("fork_commit") != pi_packages.get("source_commit")
        or manifest.get("public_publish_allowed") is not False
        or manifest.get("registry_service_required") is not False
    ):
        raise AssertionError("pi_bundle_manifest_policy_invalid")
    manifest_artifacts_raw = manifest.get("artifacts")
    if not isinstance(manifest_artifacts_raw, list):
        raise AssertionError("pi_bundle_manifest_artifacts_invalid")
    manifest_artifacts = {
        item["name"]: item
        for item in manifest_artifacts_raw
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    }
    if set(manifest_artifacts) != set(PACKAGE_KEYS):
        raise AssertionError("pi_bundle_manifest_artifact_set_invalid")

    runtime_package = read_json(RUNTIME_ROOT / "package.json")
    runtime_lock_path = RUNTIME_ROOT / "package-lock.json"
    runtime_lock_text = runtime_lock_path.read_text(encoding="utf-8")
    if "file:/" in runtime_lock_text:
        raise AssertionError("runtime_lock_absolute_file_reference_forbidden")
    runtime_lock = json.loads(runtime_lock_text)
    if not isinstance(runtime_lock, dict):
        raise AssertionError("runtime_lock_invalid")
    runtime_dependencies = runtime_package.get("dependencies")
    lock_packages = runtime_lock.get("packages")
    if not isinstance(runtime_dependencies, dict) or not isinstance(lock_packages, dict):
        raise AssertionError("runtime_dependency_metadata_invalid")
    lock_root = lock_packages.get("")
    if not isinstance(lock_root, dict) or lock_root.get("dependencies") != runtime_dependencies:
        raise AssertionError("runtime_lock_root_dependencies_mismatch")
    expected_file_references = {
        f"file:../{item['relative_path']}" for item in expected_artifacts.values()
    }
    if set(collect_file_references(runtime_lock)) != expected_file_references:
        raise AssertionError("runtime_lock_file_reference_set_invalid")

    dry_run = read_json(CONTRACT_ROOT / "pi-package-dry-run-files.json")
    dry_packages = dry_run.get("packages")
    if not isinstance(dry_packages, dict):
        raise AssertionError("dry_run_packages_invalid")
    sbom_path = CONTRACT_ROOT / "pi-packages.cdx.json"
    sbom_text = sbom_path.read_text(encoding="utf-8")
    if "file:/" in sbom_text or "file:./" in sbom_text:
        raise AssertionError("sbom_local_file_reference_forbidden")
    sbom = json.loads(sbom_text)
    if not isinstance(sbom, dict) or sbom.get("specVersion") != "1.5":
        raise AssertionError("sbom_version_invalid")

    results: list[str] = []
    for name, path in supplied.items():
        expected = expected_artifacts[name]
        version = expected.get("version")
        filename = expected.get("filename")
        if not isinstance(version, str) or not isinstance(filename, str):
            raise AssertionError(f"offline_pi_artifact_fields_invalid:{name}")
        if path.name != filename or not path.is_file():
            raise AssertionError(f"artifact_path_invalid:{name}")

        sha256 = digest(path, "sha256")
        sha512 = digest(path, "sha512")
        sha1 = digest(path, "sha1")
        if sha256 != expected.get("sha256"):
            raise AssertionError(f"artifact_sha256_mismatch:{name}")
        manifest_artifact = manifest_artifacts[name]
        if (
            manifest_artifact.get("filename") != filename
            or manifest_artifact.get("sha256") != sha256
            or manifest_artifact.get("sha512") != sha512
        ):
            raise AssertionError(f"pi_bundle_manifest_artifact_mismatch:{name}")

        relative_path = expected.get("relative_path")
        if not isinstance(relative_path, str):
            raise AssertionError(f"offline_pi_relative_path_invalid:{name}")
        file_reference = f"file:../{relative_path}"
        if runtime_dependencies.get(name) != file_reference:
            raise AssertionError(f"runtime_package_reference_mismatch:{name}")
        lock_package = lock_packages.get(f"node_modules/{name}")
        if (
            not isinstance(lock_package, dict)
            or lock_package.get("version") != version
            or lock_package.get("resolved") != file_reference
        ):
            raise AssertionError(f"runtime_lock_package_mismatch:{name}")

        dry = dry_packages.get(PACKAGE_KEYS[name])
        if not isinstance(dry, dict):
            raise AssertionError(f"dry_run_package_missing:{name}")
        if (dry.get("name"), dry.get("version"), dry.get("filename")) != (
            name,
            version,
            filename,
        ):
            raise AssertionError(f"dry_run_identity_mismatch:{name}")
        dry_files = dry.get("files")
        if not isinstance(dry_files, list):
            raise AssertionError(f"dry_run_files_invalid:{name}")
        expected_files = sorted(
            item["path"]
            for item in dry_files
            if isinstance(item, dict) and isinstance(item.get("path"), str)
        )
        if len(expected_files) != len(dry_files) or len(set(expected_files)) != len(expected_files):
            raise AssertionError(f"dry_run_file_entries_invalid:{name}")
        if dry.get("fileCount") != len(expected_files):
            raise AssertionError(f"dry_run_file_count_mismatch:{name}")
        if expected_files != tarball_files(path):
            raise AssertionError(f"tarball_file_list_mismatch:{name}")
        if dry.get("size") != path.stat().st_size or dry.get("shasum") != sha1:
            raise AssertionError(f"dry_run_artifact_metadata_mismatch:{name}")
        integrity = "sha512-" + base64.b64encode(bytes.fromhex(sha512)).decode("ascii")
        if dry.get("integrity") != integrity:
            raise AssertionError(f"dry_run_integrity_mismatch:{name}")
        if lock_package.get("integrity") != integrity:
            raise AssertionError(f"runtime_lock_integrity_mismatch:{name}")

        component = sbom_component(sbom, name, version)
        if component_hash(component, "SHA-512") != sha512:
            raise AssertionError(f"sbom_sha512_mismatch:{name}")
        verify_distribution_ref(component, filename)
        results.append(f"{name}@{version}:sha256={sha256}:files={len(expected_files)}")

    print("pi_artifacts_ok " + " ".join(results))


if __name__ == "__main__":
    main()
