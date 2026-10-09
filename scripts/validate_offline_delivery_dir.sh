#!/usr/bin/env bash
# Self-check a hospital offline delivery directory against DEPLOYMENT_MANIFEST.json.
#
# Designed to run in BOTH places:
#   1. on the middle machine, before handing the directory over;
#   2. on the hospital host, after physical-media transfer, BEFORE install.
# Therefore it only depends on the delivery directory itself plus standard
# unix tools and python3 — no docker, no database, no network.
#
# Checks:
#   - DEPLOYMENT_MANIFEST.json exists and parses
#   - release package exists and its SHA256 matches the manifest
#   - runtime seed package exists and its SHA256 matches the manifest
#   - scripts_included entries exist and are executable
#   - docs_included entries exist
#   - hospital.env.example exists
#   - inner scripts/ payload (hospital-offline-*.sh + lib) is present
#   - release package payload contains container-run scripts needed by verify,
#     KB reindex, Qdrant initialization, and business regression
#
# Output: JSON report (schema offline-delivery-dir-validate-report/v1) written
# to <delivery-dir>/reports/ and printed to stdout. Exit 0 iff no blockers.
set -Eeuo pipefail

DELIVERY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPORT_DIR=""
ALLOW_UNPROVABLE_RELEASE="false"

log() { printf '[validate-delivery] %s\n' "$*" >&2; }
die() { printf '[validate-delivery][error] %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage:
  ./validate_offline_delivery_dir.sh [--delivery-dir DIR] [--report-dir DIR]
                                     [--allow-unprovable-release]

Defaults:
  delivery dir: the directory containing this script
  report dir:   <delivery-dir>/reports

Validates the offline delivery directory against DEPLOYMENT_MANIFEST.json and
writes a JSON report (offline-delivery-dir-validate-report/v1). Needs only
standard unix tools + python3 (no docker, no DB); safe to run both on the
middle machine before handover and on the hospital host before install.

A release with no provable provenance (null application.release_git_sha, i.e.
no RELEASE.json sidecar) is a BLOCKER by default: such a release was likely
built before this Phase 1 work and will be rejected by import-seed.sh's preflight
at the hospital anyway, so we fail early at packaging time.
  --allow-unprovable-release  downgrade that blocker to a warning. REHEARSAL
                              ONLY (verification machine) - never ship an
                              unprovable release to a hospital.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --delivery-dir)
      DELIVERY_DIR="${2:-}"; shift 2 ;;
    --report-dir)
      REPORT_DIR="${2:-}"; shift 2 ;;
    --allow-unprovable-release)
      ALLOW_UNPROVABLE_RELEASE="true"; shift ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      die "unknown argument: $1" ;;
  esac
done

[[ -d "$DELIVERY_DIR" ]] || die "delivery dir not found: $DELIVERY_DIR"
DELIVERY_DIR="$(cd "$DELIVERY_DIR" && pwd)"
REPORT_DIR="${REPORT_DIR:-$DELIVERY_DIR/reports}"
command -v python3 >/dev/null 2>&1 || die "missing command: python3"

REPORT_PATH="$REPORT_DIR/offline-delivery-dir-validate-report-$(date +%Y%m%d-%H%M%S).json"

# Whole validation runs in python3: manifest parsing, SHA256 (hashlib),
# existence/executability checks, and JSON report rendering. Shell never
# concatenates JSON. The report contains no secrets by construction: only
# file names, SHA256 values and check results.
status=0
VALIDATE_ALLOW_UNPROVABLE_RELEASE="$ALLOW_UNPROVABLE_RELEASE" \
python3 - "$DELIVERY_DIR" "$REPORT_PATH" "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" <<'PY' || status=$?
from __future__ import annotations

import hashlib
import json
import os
import stat
import sys
import tarfile
import unicodedata
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

delivery = Path(sys.argv[1])
report_path = Path(sys.argv[2])
# Load rules beside this validator script, never from --delivery-dir data or the content ZIP.
validator_script_dir = Path(sys.argv[3])
validator_sources = [validator_script_dir / "scripts/lib/content-release-validator", validator_script_dir.parent / "backend"]
shared_validator_root = next((root for root in validator_sources
    if (root / "app/services/general_skill_release_codec.py").is_file()), None)

checks: list[dict] = []
warnings: list[str] = []
blockers: list[str] = []
next_actions: list[str] = []

DEFAULT_SCRIPTS = [
    "check-env.sh",
    "install.sh",
    "import-seed.sh",
    "verify.sh",
    "acceptance-harness.sh",
    "validate_offline_delivery_dir.sh",
]
DEFAULT_DOCS = [
    "README.md",
    "hospital-offline-ops-execution-sheet-2026-06-09.md",
    "hospital-offline-deployment-runbook-2026-06-09.md",
    "hospital-api-base-and-tls.md",
    "external-api-readiness-caller-guide-2026-06-13.md",
]
INNER_SCRIPTS = [
    "scripts/hospital-offline-install.sh",
    "scripts/hospital-offline-check-env.sh",
    "scripts/hospital-offline-import-seed.sh",
    "scripts/hospital-offline-verify.sh",
    "scripts/hospital-offline-acceptance-harness.sh",
    "scripts/report_external_api_readiness.py",
    "scripts/external_api_smoke.py",
]
INNER_FILES = [
    "scripts/lib/offline-report.sh",
    "scripts/lib/import_seed_checks.py",
    "scripts/lib/merge_hospital_env.py",
    "scripts/lib/deployment_profile.py",
]
RELEASE_REQUIRED_FILES = [
    "RELEASE.json",
    "docker-compose.prod.yml",
    ".env.production.template",
    "scripts/deploy.sh",
    "scripts/backup.sh",
    "scripts/restore.sh",
    "scripts/import_seed.py",
    "scripts/reindex_kb.py",
    "scripts/init_qdrant.py",
    "scripts/check_retrieval_index_integrity.py",
    "scripts/report_effective_offline_config.py",
    "scripts/report_external_api_readiness.py",
    "scripts/external_api_smoke.py",
    "scripts/run_yibao_appeal_regression.py",
    "tasks/regression/yibao-appeal/golden-assertions-v1.json",
    "backend/app/data/skill_templates/yibao_appeal/scripts/assemble_external_result.py",
    "backend/app/data/skill_templates/yibao_appeal/scripts/reconcile.py",
    "backend/tests/skill_templates/yibao_audit/fixtures.py",
]


def add_check(name: str, status: str, detail: str = "") -> None:
    checks.append({"name": name, "status": status, "detail": detail})


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def release_payload_names(path: Path) -> set[str]:
    names: set[str] = set()
    with tarfile.open(path, "r:gz") as tar:
        for member in tar:
            raw = member.name.strip("/")
            if not raw:
                continue
            parts = raw.split("/", 1)
            rel = parts[1] if len(parts) == 2 else parts[0]
            if rel:
                names.add(rel)
    return names


def canonical_json_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def sha256_uri(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()


def delivery_member_path(raw: str) -> Path:
    pure = PurePosixPath(raw)
    if not raw or pure.is_absolute() or any(part in {"", ".", ".."} for part in pure.parts):
        raise ValueError(f"unsafe delivery manifest path: {raw!r}")
    candidate = (delivery / pure.as_posix()).resolve(strict=False)
    candidate.relative_to(delivery.resolve(strict=True))
    return candidate


def validate_content_release_package(path: Path) -> dict:
    if shared_validator_root is not None:
        sys.path.insert(0, str(shared_validator_root))
        from app.services.content_release_contract import validate_content_archive
        validated = validate_content_archive(path)
        manifest = validated.manifest
        return {
            "release_id": manifest["release_id"],
            "target_environment_key": manifest["target_environment_key"],
            "desired_state_hash": manifest["desired_state_hash"],
            "manifest_hash": manifest["manifest_hash"],
            "target_git_commit_sha": manifest["target_requirements"]["git_commit_sha"],
            "schema_capabilities": manifest["target_requirements"]["schema_capabilities"],
            "asset_count": len(manifest["assets"]), "file_count": validated.file_count,
            "expanded_bytes": validated.expanded_bytes,
        }
    # Historical deliveries have no shared validator. Their old families retain
    # the v1 reader below; general_skill stays unsupported and fails closed.
    if path.stat().st_size <= 0 or path.stat().st_size > 256 * 1024 * 1024:
        raise ValueError("content release archive size is outside the supported range")
    with zipfile.ZipFile(path, "r") as package:
        infos = package.infolist()
        files = [item for item in infos if not item.is_dir()]
        if len(files) > 2_000:
            raise ValueError("content release archive contains too many files")
        names: set[str] = set()
        expanded = 0
        compressed = 0
        for info in infos:
            name = info.filename
            posix = PurePosixPath(name)
            if (
                not name
                or "\x00" in name
                or "\\" in name
                or posix.is_absolute()
                or any(part in {"", ".", ".."} for part in posix.parts)
            ):
                raise ValueError(f"unsafe content release path: {name!r}")
            if name in names:
                raise ValueError(f"duplicate content release path: {name}")
            names.add(name)
            if info.flag_bits & 0x1:
                raise ValueError("encrypted content release entries are unsupported")
            mode = info.external_attr >> 16
            if mode and stat.S_ISLNK(mode):
                raise ValueError("content release symlinks are forbidden")
            if info.is_dir():
                continue
            if name not in {"manifest.json", "CHECKSUMS.json"} and not name.startswith("payload/"):
                raise ValueError(f"unknown content release root entry: {name}")
            if info.file_size > 50 * 1024 * 1024:
                raise ValueError(f"content release member too large: {name}")
            expanded += info.file_size
            compressed += info.compress_size
            if expanded > 500 * 1024 * 1024:
                raise ValueError("content release expanded size exceeds limit")
            if info.file_size and (info.compress_size == 0 or info.file_size / info.compress_size > 100):
                raise ValueError(f"content release compression ratio exceeds limit: {name}")
        if expanded and compressed and expanded / compressed > 100:
            raise ValueError("content release total compression ratio exceeds limit")
        if not {"manifest.json", "CHECKSUMS.json"}.issubset(names):
            raise ValueError("content release contract files are missing")
        manifest = json.loads(package.read("manifest.json"))
        checksums = json.loads(package.read("CHECKSUMS.json"))
        if not isinstance(manifest, dict) or manifest.get("schema_version") != "yxdp2_content_release/v1":
            raise ValueError("unsupported content release manifest schema")
        if not isinstance(checksums, dict) or checksums.get("schema_version") != "yxdp2_content_checksums/v1":
            raise ValueError("unsupported content release checksums schema")
        projected = dict(manifest)
        expected_manifest_hash = projected.pop("manifest_hash", None)
        if expected_manifest_hash != sha256_uri(canonical_json_bytes(projected)):
            raise ValueError("content release manifest hash mismatch")
        manifest_files = manifest.get("files")
        checksum_files = checksums.get("files")
        if not isinstance(manifest_files, list) or canonical_json_bytes(manifest_files) != canonical_json_bytes(checksum_files):
            raise ValueError("content release checksum inventory mismatch")
        expected_paths: set[str] = set()
        for item in manifest_files:
            if not isinstance(item, dict):
                raise ValueError("invalid content release file entry")
            member = str(item.get("path") or "")
            if not member.startswith("payload/"):
                raise ValueError(f"invalid content release payload path: {member}")
            if member in expected_paths:
                raise ValueError(f"duplicate content release manifest path: {member}")
            expected_paths.add(member)
            data = package.read(member)
            if len(data) != item.get("size_bytes") or sha256_uri(data) != item.get("sha256"):
                raise ValueError(f"content release payload verification failed: {member}")
        actual_paths = {name for name in names if name.startswith("payload/")}
        if actual_paths != expected_paths:
            raise ValueError("content release payload inventory mismatch")
        assets = manifest.get("assets")
        if not isinstance(assets, list) or not assets:
            raise ValueError("content release assets are missing")
        supported = {
            "clinical_method_bundle",
            "general_workflow_v2",
            "uploaded_knowledge",
            "distilled_knowledge",
        }
        if any(not isinstance(item, dict) or item.get("family") not in supported for item in assets):
            raise ValueError("content release contains an unsupported asset family")
        return {
            "release_id": manifest.get("release_id"),
            "target_environment_key": manifest.get("target_environment_key"),
            "desired_state_hash": manifest.get("desired_state_hash"),
            "manifest_hash": manifest.get("manifest_hash"),
            "target_git_commit_sha": (manifest.get("target_requirements") or {}).get("git_commit_sha"),
            "schema_capabilities": (manifest.get("target_requirements") or {}).get("schema_capabilities") or [],
            "asset_count": len(assets),
            "file_count": len(files),
            "expanded_bytes": expanded,
        }


manifest = None
manifest_path = delivery / "DEPLOYMENT_MANIFEST.json"
if not manifest_path.is_file():
    add_check("manifest_exists", "fail", str(manifest_path))
    blockers.append(f"DEPLOYMENT_MANIFEST.json not found: {manifest_path}")
else:
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        add_check("manifest_exists", "fail", f"invalid JSON: {exc}")
        blockers.append(f"DEPLOYMENT_MANIFEST.json is not valid JSON: {exc}")
    else:
        add_check("manifest_exists", "pass", str(manifest_path))
        schema = manifest.get("schema_version")
        if schema != "hospital-offline-delivery/v1":
            warnings.append(f"unexpected manifest schema_version: {schema!r}")

if isinstance(manifest, dict):
    # Surface provenance gaps here (delivery time) rather than only at hospital
    # import: the hard gate is import-seed.sh's preflight, but seeing this in the
    # validate report lets the deliverer rebuild before shipping.
    for pw in manifest.get("provenance_warnings") or []:
        warnings.append(f"provenance: {pw}")
    app_provenance = manifest.get("application") or {}
    allow_unprovable = os.environ.get("VALIDATE_ALLOW_UNPROVABLE_RELEASE") == "true"
    if not app_provenance.get("release_git_sha"):
        msg = (
            "release_git_sha is null: cannot prove which code revision this release "
            "was built from (no RELEASE.json sidecar). An unprovable release is "
            "almost certainly pre-Phase-1 and import-seed.sh will reject it at the "
            "hospital; rebuild it with the current build.sh."
        )
        if allow_unprovable:
            warnings.append(msg + " [--allow-unprovable-release: downgraded to warning]")
        else:
            blockers.append(msg)
            next_actions.append(
                "rebuild the release with the current build.sh (it writes a RELEASE.json "
                "sidecar), or pass --allow-unprovable-release for a verification-machine "
                "rehearsal only (never for a hospital delivery)"
            )

    # --- deployment profile ---
    profile = manifest.get("deployment_profile")
    if not isinstance(profile, dict):
        add_check("deployment_profile", "fail", "manifest deployment_profile missing or not an object")
        blockers.append("manifest deployment_profile missing or invalid")
    else:
        external_skills = profile.get("external_skills")
        if not isinstance(external_skills, list) or not external_skills:
            add_check("deployment_profile", "fail", "deployment_profile.external_skills missing or empty")
            blockers.append("manifest deployment_profile.external_skills missing or empty")
        else:
            # Deep schema validation is intentionally centralized in
            # scripts/lib/deployment_profile.py. This directory self-check only
            # verifies the manifest carries a profile payload; verify.sh calls
            # the canonical helper and will reject malformed profile entries.
            add_check(
                "deployment_profile",
                "pass",
                f"profile_id={profile.get('profile_id') or 'unknown'} external_skills={len(external_skills)}",
            )
            if not isinstance(manifest.get("expected_external_skill_ids"), list):
                warnings.append(
                    "manifest lacks expected_external_skill_ids legacy compatibility field "
                    "(required-only ids; full list lives in deployment_profile.external_skills)"
                )

if isinstance(manifest, dict):
    # --- release package ---
    app = manifest.get("application") or {}
    release_name = app.get("release_package") or ""
    release_sha = app.get("release_sha256") or ""
    if not release_name:
        add_check("release_package_exists", "fail", "manifest application.release_package missing")
        blockers.append("manifest does not declare application.release_package")
    else:
        release_path = delivery / release_name
        if not release_path.is_file():
            add_check("release_package_exists", "fail", str(release_path))
            blockers.append(f"release package missing: {release_name}")
        else:
            add_check("release_package_exists", "pass", release_name)
            actual = sha256_file(release_path)
            if not release_sha:
                add_check("release_package_sha256", "fail", "manifest application.release_sha256 missing")
                blockers.append("manifest does not declare application.release_sha256")
            elif actual != release_sha:
                add_check("release_package_sha256", "fail", f"expected {release_sha} actual {actual}")
                blockers.append(
                    f"release package SHA256 mismatch: expected {release_sha} actual {actual} ({release_name})"
                )
            else:
                add_check("release_package_sha256", "pass", actual)
                try:
                    payload = release_payload_names(release_path)
                except Exception as exc:  # noqa: BLE001
                    add_check("release_payload_readable", "fail", f"{type(exc).__name__}: {exc}")
                    blockers.append(
                        f"cannot inspect release package payload ({release_name}): {type(exc).__name__}: {exc}"
                    )
                else:
                    add_check(
                        "release_payload_readable",
                        "pass",
                        f"entries={len(payload)} required={len(RELEASE_REQUIRED_FILES)}",
                    )
                    for rel in RELEASE_REQUIRED_FILES:
                        if rel in payload:
                            add_check(f"release_payload:{rel}", "pass", "")
                        else:
                            add_check(f"release_payload:{rel}", "fail", "missing")
                            blockers.append(f"release package missing required payload file: {rel}")

    # --- runtime seed package ---
    seed = manifest.get("runtime_seed") or {}
    seed_name = seed.get("seed_package") or ""
    seed_sha = seed.get("seed_sha256") or ""
    if not seed_name:
        add_check("seed_package_exists", "fail", "manifest runtime_seed.seed_package missing")
        blockers.append("manifest does not declare runtime_seed.seed_package")
    else:
        seed_path = delivery / seed_name
        if not seed_path.is_file():
            add_check("seed_package_exists", "fail", str(seed_path))
            blockers.append(f"runtime seed package missing: {seed_name}")
        else:
            add_check("seed_package_exists", "pass", seed_name)
            actual = sha256_file(seed_path)
            if not seed_sha:
                add_check("seed_package_sha256", "fail", "manifest runtime_seed.seed_sha256 missing")
                blockers.append("manifest does not declare runtime_seed.seed_sha256")
            elif actual != seed_sha:
                add_check("seed_package_sha256", "fail", f"expected {seed_sha} actual {actual}")
                blockers.append(
                    f"runtime seed SHA256 mismatch: expected {seed_sha} actual {actual} ({seed_name})"
                )
            else:
                add_check("seed_package_sha256", "pass", actual)

    # --- optional content release package ---
    content_release = manifest.get("content_release")
    if content_release is not None:
        if not isinstance(content_release, dict):
            add_check("content_release", "fail", "manifest content_release is not an object")
            blockers.append("manifest content_release is invalid")
        else:
            package_name = str(content_release.get("package") or "")
            package_sha = str(content_release.get("package_sha256") or "")
            checksum_name = str(content_release.get("checksum_file") or "")
            checksum_sha = str(content_release.get("checksum_file_sha256") or "")
            try:
                package_path = delivery_member_path(package_name)
                checksum_path = delivery_member_path(checksum_name)
            except (ValueError, OSError) as exc:
                add_check("content_release_paths", "fail", str(exc))
                blockers.append("content release manifest paths are unsafe")
                package_path = delivery / "__invalid_content_release__"
                checksum_path = delivery / "__invalid_content_checksum__"
            if not package_name or not package_path.is_file():
                add_check("content_release_package_exists", "fail", package_name or "missing manifest path")
                blockers.append("content release package is declared but missing")
            elif sha256_file(package_path) != package_sha:
                add_check("content_release_package_sha256", "fail", package_name)
                blockers.append("content release package SHA256 mismatch")
            else:
                add_check("content_release_package_sha256", "pass", package_sha)
                try:
                    metadata = validate_content_release_package(package_path)
                except Exception as exc:  # noqa: BLE001
                    add_check("content_release_contract", "fail", f"{type(exc).__name__}: {exc}")
                    blockers.append(f"content release package validation failed: {type(exc).__name__}: {exc}")
                else:
                    declared_metadata = {
                        key: content_release.get(key)
                        for key in (
                            "release_id",
                            "target_environment_key",
                            "desired_state_hash",
                            "manifest_hash",
                            "target_git_commit_sha",
                            "schema_capabilities",
                        )
                    }
                    if metadata != {**metadata, **declared_metadata}:
                        add_check("content_release_manifest_binding", "fail", "outer delivery metadata differs from content manifest")
                        blockers.append("content release outer manifest metadata does not match the inner manifest")
                    else:
                        add_check("content_release_manifest_binding", "pass", json.dumps(metadata, ensure_ascii=False, sort_keys=True))
                    add_check("content_release_contract", "pass", json.dumps(metadata, ensure_ascii=False, sort_keys=True))
            if not checksum_name or not checksum_path.is_file():
                add_check("content_release_checksum_exists", "fail", checksum_name or "missing manifest path")
                blockers.append("content release checksum sidecar is declared but missing")
            elif sha256_file(checksum_path) != checksum_sha:
                add_check("content_release_checksum_sha256", "fail", checksum_name)
                blockers.append("content release checksum sidecar SHA256 mismatch")
            else:
                sidecar_parts = checksum_path.read_text(encoding="ascii").strip().split()
                if not sidecar_parts or sidecar_parts[0] != package_sha:
                    add_check("content_release_checksum_binding", "fail", checksum_name)
                    blockers.append("content release checksum sidecar does not bind the declared package hash")
                else:
                    add_check("content_release_checksum_binding", "pass", package_sha)

    # --- scripts_included: exist + executable ---
    scripts_included = manifest.get("scripts_included")
    if not isinstance(scripts_included, list) or not scripts_included:
        warnings.append("manifest lacks scripts_included; falling back to the default expected list")
        scripts_included = DEFAULT_SCRIPTS
    for name in scripts_included:
        path = delivery / str(name)
        if not path.is_file():
            add_check(f"script:{name}", "fail", "missing")
            blockers.append(f"script listed in manifest missing: {name}")
        elif not os.access(path, os.X_OK):
            add_check(f"script:{name}", "fail", "not executable")
            blockers.append(f"script is not executable: {name} (chmod +x needed)")
        else:
            add_check(f"script:{name}", "pass", "")

    # --- docs_included: exist ---
    docs_included = manifest.get("docs_included")
    if not isinstance(docs_included, list) or not docs_included:
        warnings.append("manifest lacks docs_included; falling back to the default expected list")
        docs_included = DEFAULT_DOCS
    for name in docs_included:
        path = delivery / str(name)
        if not path.is_file():
            add_check(f"doc:{name}", "fail", "missing")
            blockers.append(f"doc listed in manifest missing: {name}")
        else:
            add_check(f"doc:{name}", "pass", "")

# --- hospital.env.example ---
env_example = delivery / "hospital.env.example"
if env_example.is_file():
    add_check("hospital_env_example_exists", "pass", "")
else:
    add_check("hospital_env_example_exists", "fail", str(env_example))
    blockers.append("hospital.env.example missing")

# --- inner scripts payload (targets of the top-level wrappers) ---
for rel in INNER_SCRIPTS:
    path = delivery / rel
    if not path.is_file():
        add_check(f"script:{rel}", "fail", "missing")
        blockers.append(f"inner script missing: {rel}")
    elif not os.access(path, os.X_OK):
        add_check(f"script:{rel}", "fail", "not executable")
        blockers.append(f"inner script is not executable: {rel} (chmod +x needed)")
    else:
        add_check(f"script:{rel}", "pass", "")
for rel in INNER_FILES:
    path = delivery / rel
    if not path.is_file():
        add_check(f"file:{rel}", "fail", "missing")
        blockers.append(f"inner file missing: {rel}")
    else:
        add_check(f"file:{rel}", "pass", "")

ok = not blockers
if not ok:
    next_actions.append(
        "fix the blockers above (re-generate the delivery directory or re-transfer it), "
        "then rerun ./validate_offline_delivery_dir.sh"
    )

report = {
    "schema_version": "offline-delivery-dir-validate-report/v1",
    "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    "environment": "hospital-offline",
    "deploy_dir": "",
    "delivery_dir": str(delivery),
    "ok": ok,
    "warnings": warnings,
    "blockers": blockers,
    "next_actions": next_actions,
    "checks": checks,
}
payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
sys.stdout.write(payload)
try:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(payload, encoding="utf-8")
    print(f"[validate-delivery] report written: {report_path}", file=sys.stderr)
except OSError as exc:
    print(f"[validate-delivery][warn] could not write report file ({exc}); JSON printed to stdout only", file=sys.stderr)

raise SystemExit(0 if ok else 1)
PY
if [[ $status -eq 0 ]]; then
  log "delivery directory OK: $DELIVERY_DIR"
else
  log "delivery directory FAILED validation: $DELIVERY_DIR"
fi
exit "$status"
