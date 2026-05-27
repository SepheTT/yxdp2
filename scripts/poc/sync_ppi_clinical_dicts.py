#!/usr/bin/env python3
"""Sync PPI clinical_dictionaries assets across runtime fallback and method package.

Usage:
    python3 scripts/poc/sync_ppi_clinical_dicts.py --check    # verify mirrors match
    python3 scripts/poc/sync_ppi_clinical_dicts.py --apply    # push runtime-fallback contents into package source + compiled bundles

The runtime fallback at
    backend/app/skills_runtime/prescription_review_engine/data/clinical_dictionaries/
is treated as the source of truth. The package source/ + compiled/ copies are
brought into agreement, and checksums.json is rebuilt from the package files.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_DICTS = REPO_ROOT / "backend/app/skills_runtime/prescription_review_engine/data/clinical_dictionaries"
PACKAGE_ROOT = REPO_ROOT / "backend/app/chart_platform/method_packages/ppi_table_batch_v1"
PACKAGE_SOURCE_DICTS = PACKAGE_ROOT / "source/clinical_dictionaries"
PACKAGE_AUTHORING_BUNDLE = PACKAGE_ROOT / "compiled/authoring_bundle.json"
PACKAGE_RUNTIME_BUNDLE = PACKAGE_ROOT / "compiled/runtime_bundle.json"
PACKAGE_CHECKSUMS = PACKAGE_ROOT / "checksums.json"

DICT_FILES = sorted(p.name for p in RUNTIME_DICTS.glob("*.json"))

# The rule_pack also has copies in compiled_dsl + source/rule_pack.json.
RUNTIME_RULE_YAML_DIR = REPO_ROOT / "backend/app/skills_runtime/prescription_review_engine/data"
PACKAGE_SOURCE_RULE_PACK = PACKAGE_ROOT / "source/rule_pack.json"
PACKAGE_COMPILED_DSL = PACKAGE_ROOT / "compiled/compiled_dsl.json"


def _sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return "sha256:" + h.hexdigest()


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, payload: dict) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    path.write_text(text, encoding="utf-8")


def sync_clinical_dictionaries(*, apply: bool) -> list[str]:
    """Mirror runtime fallback dictionaries into package source + compiled bundles."""
    diffs: list[str] = []
    for filename in DICT_FILES:
        runtime_path = RUNTIME_DICTS / filename
        source_path = PACKAGE_SOURCE_DICTS / filename
        runtime_content = _read_json(runtime_path)
        # 1) source/clinical_dictionaries/*
        if not source_path.exists() or _read_json(source_path) != runtime_content:
            diffs.append(f"source/{filename}")
            if apply:
                _write_json(source_path, runtime_content)
    # 2) compiled/authoring_bundle.json -> clinical_dictionaries
    authoring = _read_json(PACKAGE_AUTHORING_BUNDLE)
    auth_cd = authoring.get("clinical_dictionaries") or {}
    auth_changed = False
    for filename in DICT_FILES:
        key = filename.replace(".json", "")
        runtime_content = _read_json(RUNTIME_DICTS / filename)
        if auth_cd.get(key) != runtime_content:
            auth_cd[key] = runtime_content
            auth_changed = True
    if auth_changed:
        diffs.append("compiled/authoring_bundle.json")
        if apply:
            authoring["clinical_dictionaries"] = auth_cd
            _write_json(PACKAGE_AUTHORING_BUNDLE, authoring)
    # 3) compiled/runtime_bundle.json -> clinical_dictionaries
    runtime_bundle = _read_json(PACKAGE_RUNTIME_BUNDLE)
    rt_cd = runtime_bundle.get("clinical_dictionaries") or {}
    rt_changed = False
    for filename in DICT_FILES:
        key = filename.replace(".json", "")
        runtime_content = _read_json(RUNTIME_DICTS / filename)
        if rt_cd.get(key) != runtime_content:
            rt_cd[key] = runtime_content
            rt_changed = True
    if rt_changed:
        diffs.append("compiled/runtime_bundle.json")
        if apply:
            runtime_bundle["clinical_dictionaries"] = rt_cd
            _write_json(PACKAGE_RUNTIME_BUNDLE, runtime_bundle)
    return diffs


def sync_rule_pack(*, apply: bool) -> list[str]:
    """Ensure package source/rule_pack.json + compiled_dsl rules match.

    NOTE: rules in the YAML fallback (ppi_ddi_core.yaml) are not synced here;
    rule_pack.json is treated as the authoritative source for the package and
    must be hand-edited to mirror YAML changes. compiled_dsl.json embeds the
    same rules list and is mirrored from rule_pack.json by this script.
    """
    diffs: list[str] = []
    rule_pack = _read_json(PACKAGE_SOURCE_RULE_PACK)
    rules = rule_pack.get("rules") or []
    compiled_dsl = _read_json(PACKAGE_COMPILED_DSL)
    if compiled_dsl.get("rules") != rules:
        diffs.append("compiled/compiled_dsl.json::rules")
        if apply:
            compiled_dsl["rules"] = copy.deepcopy(rules)
            _write_json(PACKAGE_COMPILED_DSL, compiled_dsl)
    return diffs


def regenerate_checksums(*, apply: bool) -> list[str]:
    """Recompute package checksums.json + skill.pkg.json file hashes + package_hash.

    Uses portable_method_package_contract.{compute_package_hash, build_checksums_manifest}
    to guarantee the same canonical-payload semantics the validator uses on import.
    Converges in a single pass by composing the final manifest in memory before
    computing package_hash and writing both at once.
    """
    import sys as _sys
    backend_path = (REPO_ROOT / "backend").resolve()
    if str(backend_path) not in _sys.path:
        _sys.path.insert(0, str(backend_path))
    from app.services.portable_method_package_contract import (
        compute_package_hash,
        build_checksums_manifest,
    )

    package_root = PACKAGE_ROOT
    manifest_path = package_root / "skill.pkg.json"
    diffs: list[str] = []

    manifest_before = _read_json(manifest_path)
    # Load all on-disk files (current state).
    on_disk_files: dict[str, bytes] = {}
    for path in sorted(package_root.rglob("*")):
        if not path.is_file():
            continue
        rel_path = path.relative_to(package_root).as_posix()
        on_disk_files[rel_path] = path.read_bytes()

    # 1) Compute up-to-date file hashes for each non-manifest, non-checksums file.
    refreshed_checksums = build_checksums_manifest(on_disk_files)
    file_hash_by_path = {entry["path"]: entry["sha256"] for entry in refreshed_checksums["files"]}

    # 2) Build the prospective skill.pkg.json with updated files[] (drop package_hash for a moment).
    candidate_manifest = dict(manifest_before)
    existing_paths_in_manifest: set[str] = set()
    new_manifest_files = []
    for entry in manifest_before.get("files") or []:
        rel_path = entry.get("path")
        existing_paths_in_manifest.add(rel_path)
        new_hash = file_hash_by_path.get(rel_path)
        if new_hash and new_hash != entry.get("sha256"):
            diffs.append(f"skill.pkg.json#/files/{rel_path}")
            new_manifest_files.append({**entry, "sha256": new_hash})
        else:
            new_manifest_files.append(entry)
    # Auto-add any on-disk source/clinical_dictionaries/*.json (or other tracked files in
    # the manifest's expected scope) that the existing manifest has not yet listed. Keeps
    # the package manifest in sync with the contract's PPI_TABLE_BATCH_CLINICAL_DICTIONARY_FILES
    # registry whenever a new structured asset is dropped into the source tree.
    for rel_path in sorted(file_hash_by_path.keys()):
        if rel_path in existing_paths_in_manifest:
            continue
        if rel_path in {"skill.pkg.json", "checksums.json"}:
            continue
        if not rel_path.startswith("source/clinical_dictionaries/"):
            # Only auto-register clinical_dictionaries assets for now; other file kinds
            # (e.g. examples/, signoff/) should be added explicitly to avoid surprises.
            continue
        new_manifest_files.append({"path": rel_path, "sha256": file_hash_by_path[rel_path]})
        diffs.append(f"skill.pkg.json#/files/{rel_path}+added")
    # Keep the manifest deterministic — sort entries by path for stable diffs.
    new_manifest_files.sort(key=lambda e: e.get("path", ""))
    candidate_manifest["files"] = new_manifest_files
    candidate_manifest.pop("package_hash", None)

    # 3) Serialize the candidate manifest the same way `_write_json` does, then compute package_hash
    #    using that exact byte representation (so the on-disk bytes match what we just hashed).
    candidate_bytes_no_hash = (
        json.dumps(candidate_manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")
    files_for_hash: dict[str, bytes] = dict(on_disk_files)
    files_for_hash["skill.pkg.json"] = candidate_bytes_no_hash
    new_package_hash = compute_package_hash(files_for_hash)

    final_manifest = dict(candidate_manifest)
    final_manifest["package_hash"] = new_package_hash
    final_bytes = (
        json.dumps(final_manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")

    if manifest_before.get("package_hash") != new_package_hash:
        diffs.append("skill.pkg.json#/package_hash")

    if apply and (
        manifest_before.get("files") != final_manifest.get("files")
        or manifest_before.get("package_hash") != new_package_hash
    ):
        manifest_path.write_bytes(final_bytes)

    # 4) Rebuild checksums.json using the final on-disk state (now includes the manifest we just wrote).
    final_files: dict[str, bytes] = {}
    for path in sorted(package_root.rglob("*")):
        if not path.is_file():
            continue
        rel_path = path.relative_to(package_root).as_posix()
        if rel_path == "checksums.json":
            continue
        if rel_path == "skill.pkg.json":
            final_files[rel_path] = final_bytes if apply else on_disk_files.get(rel_path, path.read_bytes())
        else:
            final_files[rel_path] = on_disk_files.get(rel_path, path.read_bytes())
    new_checksums = build_checksums_manifest(final_files)
    current_checksums = _read_json(PACKAGE_CHECKSUMS)
    if current_checksums != new_checksums:
        diffs.append("checksums.json")
        if apply:
            _write_json(PACKAGE_CHECKSUMS, new_checksums)

    return diffs


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="Report drifts only")
    parser.add_argument("--apply", action="store_true", help="Apply sync writes")
    args = parser.parse_args()
    if not args.check and not args.apply:
        parser.error("Provide --check or --apply")
    apply = args.apply
    dict_diffs = sync_clinical_dictionaries(apply=apply)
    rule_diffs = sync_rule_pack(apply=apply)
    # Loop checksum regeneration until convergence (single pass leaves package_hash stale
    # when the manifest's files[] also changed; the second pass picks up the new files[] state).
    checksum_diffs = regenerate_checksums(apply=apply)
    if apply:
        for _ in range(4):
            followup = regenerate_checksums(apply=True)
            if not followup:
                break
            checksum_diffs = list(dict.fromkeys(checksum_diffs + followup))
    report = {
        "mode": "apply" if apply else "check",
        "dict_diffs": dict_diffs,
        "rule_diffs": rule_diffs,
        "checksum_diffs": checksum_diffs,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if (dict_diffs or rule_diffs or checksum_diffs) and not apply else 0


if __name__ == "__main__":
    sys.exit(main())
