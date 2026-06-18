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
python3 - "$DELIVERY_DIR" "$REPORT_PATH" <<'PY' || status=$?
from __future__ import annotations

import hashlib
import json
import os
import sys
import tarfile
from datetime import datetime
from pathlib import Path

delivery = Path(sys.argv[1])
report_path = Path(sys.argv[2])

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
