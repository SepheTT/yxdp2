#!/usr/bin/env bash
# Import the runtime seed into an already installed hospital deployment.
#
# Safety contract (Phase 1 PR3 - upgrade safety wiring):
#   - --replace-runtime is an EXPLICIT opt-in (the old "replace by default" is
#     gone). The replace-scope audit (audit_runtime_seed_replace_scope.py) runs
#     in-flight before any import:
#       * fresh install (has_hospital_data=false): replace is auto-enabled when
#         no replace flag was given, preserving the first-install experience;
#       * live DB (has_hospital_data=true): the import dies unless BOTH
#         --replace-runtime and a verified, human-signed --scope-audit report
#         are provided. --execute NEVER implies a replace on a live DB.
#   - The provided --scope-audit report is anti-forgery checked: seed sha256
#     binding, ok=true, manual sign-off when confirmation is required, and a
#     time-order check (warning only: offline clocks are untrusted).
#   - Schema compatibility audit (audit_offline_schema_compatibility.py) must
#     pass before the dry-run; ok=false blocks the import.
#   - Live DB + replace + --execute forces a FULL backup (scripts/backup.sh in
#     the deploy dir) with artifact verification before the import. --skip-backup
#     exists for verification-machine rehearsals ONLY and is forbidden at the
#     hospital (it is recorded as a loud warning in the receipt).
#   - --rollback <backup_dir> restores a backup via scripts/restore.sh
#     (destructive: compose down + wipe + restore). Without --execute it only
#     prechecks the backup dir and prints the planned actions.
#   - A mkdir() lock (portable, no flock binary needed) serializes concurrent
#     import/rollback runs.
#
# Writes a machine-readable receipt (offline-import-report/v1, or
# offline-rollback-report/v1 in rollback mode) to <delivery-dir>/reports/
# (override with --report-dir) on success AND failure, and best-effort
# publishes it to ${STORAGE_HOST_PATH}/offline-reports/.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DELIVERY_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/medai}"
OFFLINE_DIR="${OFFLINE_DIR:-/opt/medai-offline}"
SEED_PACKAGE="${SEED_PACKAGE:-}"
EXECUTE="false"
REPLACE_MODE="auto"   # auto | on (--replace-runtime) | off (--no-replace-runtime)
SCOPE_AUDIT_PATH=""
SKIP_BACKUP="false"
ROLLBACK_DIR=""
REPORT_DIR="${REPORT_DIR:-}"
LOCK_DIR="${IMPORT_SEED_LOCK_DIR:-/tmp/medai-import-seed.lock}"
CHECKS_PY="$SCRIPT_DIR/lib/import_seed_checks.py"
SUPPORTED_SEED_FORMATS=("runtime-seed/v1")

# shellcheck source=lib/offline-report.sh
. "$SCRIPT_DIR/lib/offline-report.sh"

log() { printf '[import-seed] %s\n' "$*" >&2; }
die() {
  printf '[import-seed][error] %s\n' "$*" >&2
  offline_report_die "$*"
}

usage() {
  cat <<'EOF'
Usage:
  ./import-seed.sh [--execute] [--seed PATH] [--deploy-dir DIR] [--offline-dir DIR]
                   [--replace-runtime] [--no-replace-runtime]
                   [--scope-audit PATH] [--skip-backup] [--report-dir DIR]
  ./import-seed.sh --rollback BACKUP_DIR [--execute] [--deploy-dir DIR] [--report-dir DIR]

Import (default):
  Without --execute this validates the package, runs the replace-scope and
  schema audits, and performs a dry-run only.
  --replace-runtime     explicitly enable the destructive replace import
                        (TRUNCATE of the seed runtime tables). On a fresh
                        install (no hospital data) replace is auto-enabled;
                        on a live DB it additionally requires --scope-audit.
  --no-replace-runtime  explicitly disable replace (also disables the
                        fresh-install auto-enable).
  --scope-audit PATH    human-signed replace-scope audit report
                        (runtime-seed-replace-scope-audit/v1) generated for
                        the SAME seed package; required on a live DB.
  --skip-backup         skip the forced pre-replace backup. REHEARSAL ONLY -
                        never use this at the hospital.

Rollback:
  --rollback BACKUP_DIR restore a scripts/backup.sh directory via
                        scripts/restore.sh (destructive). Without --execute
                        only prechecks and prints the planned actions.

A JSON receipt is written to ./reports (success and failure).
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --execute)
      EXECUTE="true"; shift ;;
    --seed)
      SEED_PACKAGE="${2:-}"; shift 2 ;;
    --deploy-dir)
      DEPLOY_DIR="${2:-}"; shift 2 ;;
    --offline-dir)
      OFFLINE_DIR="${2:-}"; shift 2 ;;
    --replace-runtime)
      REPLACE_MODE="on"; shift ;;
    --no-replace-runtime)
      REPLACE_MODE="off"; shift ;;
    --scope-audit)
      SCOPE_AUDIT_PATH="${2:-}"; shift 2 ;;
    --skip-backup)
      SKIP_BACKUP="true"; shift ;;
    --rollback)
      ROLLBACK_DIR="${2:-}"; shift 2 ;;
    --report-dir)
      REPORT_DIR="${2:-}"; shift 2 ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      printf '[import-seed][error] unknown argument: %s\n' "$1" >&2
      usage >&2
      exit 1 ;;
  esac
done

MODE="import"
if [[ -n "$ROLLBACK_DIR" ]]; then
  MODE="rollback"
fi

# --- report wiring (offline-import-report/v1 | offline-rollback-report/v1) ---
if [[ "$MODE" == "rollback" ]]; then
  OFFLINE_REPORT_KIND="rollback"
  OFFLINE_REPORT_SCHEMA="offline-rollback-report/v1"
else
  OFFLINE_REPORT_KIND="import"
  OFFLINE_REPORT_SCHEMA="offline-import-report/v1"
fi
offline_report_init
trap offline_report_on_unexpected_error ERR

SEED_SHA256=""
RESTARTED_SERVICES=()
DRYRUN_RESULT_FILE=""
IMPORT_RESULT_FILE=""
SEED_FORMAT_VERSION_VALUE=""
SEED_MODES_FILE=""
SCOPE_AUDIT_INFLIGHT_PATH=""
SCOPE_BINDING_RESULT_FILE=""
SCHEMA_AUDIT_PATH=""
SCHEMA_AUDIT_OK="false"
HAS_HOSPITAL_DATA=""
REPLACE_RUNTIME=""
REPLACE_DECISION=""
DISK_RESULT_FILE=""
BACKUP_REQUIRED="false"
BACKUP_STATUS="not_required"
BACKUP_DIR_PATH=""
BACKUP_ARTIFACTS_FILE=""
ROLLBACK_PRECHECK_FILE=""
ROLLBACK_EXECUTED="false"
LOCK_ACQUIRED="false"
backend_container=""

cleanup() {
  rm -f ${DRYRUN_RESULT_FILE:+"$DRYRUN_RESULT_FILE"} \
        ${IMPORT_RESULT_FILE:+"$IMPORT_RESULT_FILE"} \
        ${SEED_MODES_FILE:+"$SEED_MODES_FILE"} \
        ${SCOPE_BINDING_RESULT_FILE:+"$SCOPE_BINDING_RESULT_FILE"} \
        ${DISK_RESULT_FILE:+"$DISK_RESULT_FILE"} \
        ${BACKUP_ARTIFACTS_FILE:+"$BACKUP_ARTIFACTS_FILE"} \
        ${ROLLBACK_PRECHECK_FILE:+"$ROLLBACK_PRECHECK_FILE"} 2>/dev/null || true
  if [[ "$LOCK_ACQUIRED" == "true" ]]; then
    rm -rf "$LOCK_DIR" 2>/dev/null || true
  fi
  return 0
}
trap cleanup EXIT

# Script-specific report fields. All JSON is rendered by python3 from files /
# env vars; the shell never concatenates JSON. No secrets: seed path/sha,
# flags, audit subsets, backup artifact paths/sizes, results.
offline_report_build_extra() {
  OI_MODE="$MODE" \
  OI_SEED_PACKAGE="${SEED_PACKAGE:-}" \
  OI_SEED_SHA256="$SEED_SHA256" \
  OI_EXECUTE="$EXECUTE" \
  OI_REPLACE_RUNTIME="$REPLACE_RUNTIME" \
  OI_REPLACE_DECISION="$REPLACE_DECISION" \
  OI_SEED_FORMAT_VERSION="$SEED_FORMAT_VERSION_VALUE" \
  OI_SEED_MODES_FILE="$SEED_MODES_FILE" \
  OI_SCOPE_AUDIT_INFLIGHT="$SCOPE_AUDIT_INFLIGHT_PATH" \
  OI_SCOPE_AUDIT_PROVIDED="$SCOPE_AUDIT_PATH" \
  OI_SCOPE_BINDING_FILE="$SCOPE_BINDING_RESULT_FILE" \
  OI_SCHEMA_AUDIT_FILE="$SCHEMA_AUDIT_PATH" \
  OI_SCHEMA_AUDIT_OK="$SCHEMA_AUDIT_OK" \
  OI_DISK_FILE="$DISK_RESULT_FILE" \
  OI_BACKUP_REQUIRED="$BACKUP_REQUIRED" \
  OI_BACKUP_STATUS="$BACKUP_STATUS" \
  OI_BACKUP_DIR="$BACKUP_DIR_PATH" \
  OI_BACKUP_ARTIFACTS_FILE="$BACKUP_ARTIFACTS_FILE" \
  OI_SKIP_BACKUP="$SKIP_BACKUP" \
  OI_ROLLBACK_DIR="$ROLLBACK_DIR" \
  OI_ROLLBACK_EXECUTED="$ROLLBACK_EXECUTED" \
  OI_ROLLBACK_PRECHECK_FILE="$ROLLBACK_PRECHECK_FILE" \
  OI_DRYRUN_FILE="$DRYRUN_RESULT_FILE" \
  OI_IMPORT_FILE="$IMPORT_RESULT_FILE" \
  OI_RESTARTED="$(offline_joined ${RESTARTED_SERVICES[@]+"${RESTARTED_SERVICES[@]}"})" \
  python3 - <<'PY'
import json
import os


def items(name: str):
    raw = os.environ.get(name, "")
    return [line for line in raw.split("\n") if line.strip()]


def load_json(name: str):
    path = os.environ.get(name, "")
    if not path or not os.path.isfile(path):
        return None
    try:
        text = open(path, encoding="utf-8").read()
    except OSError:
        return None
    for candidate in (text, text[text.find("{"):] if "{" in text else ""):
        if not candidate:
            continue
        try:
            return json.loads(candidate)
        except Exception:
            continue
    return {"raw_output_unparsed": True}


def env_bool(name: str):
    return os.environ.get(name, "false") == "true"


mode = os.environ.get("OI_MODE", "import")

if mode == "rollback":
    print(json.dumps({
        "mode": "rollback",
        "execute": env_bool("OI_EXECUTE"),
        "rollback": {
            "backup_dir": os.environ.get("OI_ROLLBACK_DIR", ""),
            "executed": env_bool("OI_ROLLBACK_EXECUTED"),
            "precheck": load_json("OI_ROLLBACK_PRECHECK_FILE"),
        },
    }, ensure_ascii=False))
    raise SystemExit(0)

scope_inflight = load_json("OI_SCOPE_AUDIT_INFLIGHT")
replace_scope_audit = None
if scope_inflight is not None:
    assessment = scope_inflight.get("existing_data_assessment") or {}
    replace_scope_audit = {
        "report_path": os.environ.get("OI_SCOPE_AUDIT_INFLIGHT", ""),
        "ok": scope_inflight.get("ok"),
        "has_hospital_data": assessment.get("has_hospital_data"),
        "requires_manual_confirmation": scope_inflight.get("requires_manual_confirmation"),
    }

binding = load_json("OI_SCOPE_BINDING_FILE")
scope_audit_binding = None
if os.environ.get("OI_SCOPE_AUDIT_PROVIDED") or binding is not None:
    scope_audit_binding = {
        "provided": bool(os.environ.get("OI_SCOPE_AUDIT_PROVIDED")),
        "path": os.environ.get("OI_SCOPE_AUDIT_PROVIDED", ""),
        "ok": binding.get("ok") if binding else None,
        "errors": (binding or {}).get("errors") or [],
        "warnings": (binding or {}).get("warnings") or [],
        "checked": (binding or {}).get("checked") or {},
    }

schema = load_json("OI_SCHEMA_AUDIT_FILE")
schema_audit = None
if os.environ.get("OI_SCHEMA_AUDIT_FILE"):
    schema_audit = {
        "ok": env_bool("OI_SCHEMA_AUDIT_OK"),
        "report_path": os.environ.get("OI_SCHEMA_AUDIT_FILE", ""),
        "blockers": (schema or {}).get("blockers") or [],
    }

raw_replace = os.environ.get("OI_REPLACE_RUNTIME", "")
backup_artifacts = load_json("OI_BACKUP_ARTIFACTS_FILE")

print(json.dumps({
    "mode": "import",
    "seed_package": os.environ.get("OI_SEED_PACKAGE", ""),
    "seed_sha256": os.environ.get("OI_SEED_SHA256", ""),
    "seed_format_version": os.environ.get("OI_SEED_FORMAT_VERSION") or None,
    "execute": env_bool("OI_EXECUTE"),
    "replace_runtime": None if raw_replace == "" else raw_replace == "true",
    "replace_decision": os.environ.get("OI_REPLACE_DECISION") or None,
    "replace_scope_audit": replace_scope_audit,
    "scope_audit_binding": scope_audit_binding,
    "schema_audit": schema_audit,
    "runtime_seed_modes": load_json("OI_SEED_MODES_FILE"),
    "disk_preflight": load_json("OI_DISK_FILE"),
    "backup": {
        "required": env_bool("OI_BACKUP_REQUIRED"),
        "status": os.environ.get("OI_BACKUP_STATUS", "not_required"),
        "skip_backup_flag": env_bool("OI_SKIP_BACKUP"),
        "backup_dir": os.environ.get("OI_BACKUP_DIR") or None,
        "artifacts": (backup_artifacts or {}).get("artifacts"),
    },
    "dry_run_result": load_json("OI_DRYRUN_FILE"),
    "import_result": load_json("OI_IMPORT_FILE"),
    "restarted_services": items("OI_RESTARTED"),
}, ensure_ascii=False))
PY
}

# Read a (dotted-path) field from a JSON file; booleans print as true/false,
# null/missing prints empty.
json_field() {
  python3 - "$1" "$2" <<'PY'
import json
import sys

try:
    value = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    raise SystemExit(0)
for part in sys.argv[2].split("."):
    value = value.get(part) if isinstance(value, dict) else None
if value is True:
    print("true")
elif value is False:
    print("false")
elif value is not None:
    print(value)
PY
}

# Transcribe a JSON string-array field into report entries via $3
# (report_blocker / report_warn / report_next), prefixing each item with $4.
report_list_from_json() {
  local file="$1" key="$2" fn="$3" prefix="${4:-}" line
  [[ -f "$file" ]] || return 0
  while IFS= read -r line; do
    [[ -n "$line" ]] && "$fn" "${prefix}${line}"
  done < <(python3 - "$file" "$key" <<'PY'
import json
import sys

try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
except Exception:
    raise SystemExit(0)
for item in data.get(sys.argv[2]) or []:
    print(str(item).replace("\n", " "))
PY
  )
}

detect_seed() {
  local matches=()
  while IFS= read -r path; do
    matches+=("$path")
  done < <(compgen -G "$OFFLINE_DIR/runtime-seed-*.tar.gz" || true)
  if (( ${#matches[@]} == 0 )); then
    while IFS= read -r path; do
      matches+=("$path")
    done < <(compgen -G "$DELIVERY_DIR/runtime-seed-*.tar.gz" || true)
  fi
  if (( ${#matches[@]} == 0 )); then
    printf '[import-seed][error] runtime seed package not found in %s or %s\n' "$OFFLINE_DIR" "$DELIVERY_DIR" >&2
    return 1
  fi
  if (( ${#matches[@]} > 1 )); then
    printf '%s\n' "${matches[@]}" >&2
    printf '[import-seed][error] multiple runtime seed packages found; pass --seed explicitly\n' >&2
    return 1
  fi
  printf '%s\n' "${matches[0]}"
}

compose() {
  (
    cd "$DEPLOY_DIR"
    docker compose -f docker-compose.prod.yml --env-file .env.production "$@"
  )
}

restart_if_exists() {
  local service="$1"
  local container_id
  container_id="$(compose ps -q "$service" 2>/dev/null || true)"
  if [[ -n "$container_id" ]]; then
    log "restarting $service"
    compose restart "$service" >/dev/null
    RESTARTED_SERVICES+=("$service")
  fi
}

container_seed=""
container_worktree="/tmp/runtime-seed-worktree"

# Copy the seed package + scripts into the backend container. Re-runnable:
# backup.sh restarts the application layer, so the backend container is
# re-resolved (and the workspace re-prepared) after a backup.
prepare_container_workspace() {
  backend_container="$(compose ps -q backend 2>/dev/null || true)"
  [[ -n "$backend_container" ]] || die "backend container is not running; run ./install.sh first"
  container_seed="/tmp/$(basename "$SEED_PACKAGE")"
  log "copying seed package + scripts to backend container"
  docker cp "$SEED_PACKAGE" "$backend_container:$container_seed"
  docker exec "$backend_container" rm -rf "$container_worktree"
  docker exec "$backend_container" mkdir -p "$container_worktree"
  docker cp "$DEPLOY_DIR/scripts" "$backend_container:$container_worktree/scripts"
  docker exec "$backend_container" ln -sfn /app "$container_worktree/backend"
}

run_in_backend() {
  local command="$1"
  docker exec -e PYTHONPATH=/app "$backend_container" sh -lc "cd '$container_worktree' && $command"
}

# --- concurrency lock (mkdir is atomic and portable; macOS has no flock) -----
report_stage "acquire_lock"
if ! mkdir "$LOCK_DIR" 2>/dev/null; then
  die "another import/rollback appears to be running (lock exists: $LOCK_DIR). If you are SURE no other run is active, remove the lock dir and retry."
fi
LOCK_ACQUIRED="true"
printf '%s\n' "$$" >"$LOCK_DIR/pid" 2>/dev/null || true

# ==========================================================================
# Rollback mode
# ==========================================================================
if [[ "$MODE" == "rollback" ]]; then
  if [[ -n "$SEED_PACKAGE" || "$REPLACE_MODE" != "auto" || -n "$SCOPE_AUDIT_PATH" || "$SKIP_BACKUP" == "true" ]]; then
    die "--rollback is mutually exclusive with --seed/--replace-runtime/--no-replace-runtime/--scope-audit/--skip-backup"
  fi

  report_stage "rollback_precheck"
  command -v python3 >/dev/null 2>&1 || die "missing command: python3"
  [[ -f "$CHECKS_PY" ]] || die "missing helper: $CHECKS_PY"
  [[ -d "$DEPLOY_DIR" ]] || die "deploy dir not found: $DEPLOY_DIR"
  [[ -x "$DEPLOY_DIR/scripts/restore.sh" ]] || die "restore script missing or not executable: $DEPLOY_DIR/scripts/restore.sh"
  [[ -d "$ROLLBACK_DIR" ]] || die "backup dir not found: $ROLLBACK_DIR"

  ROLLBACK_PRECHECK_FILE="$(mktemp)"
  if ! python3 "$CHECKS_PY" verify-backup-artifacts --backup-dir "$ROLLBACK_DIR" --mode rollback >"$ROLLBACK_PRECHECK_FILE"; then
    report_list_from_json "$ROLLBACK_PRECHECK_FILE" errors report_blocker "rollback-precheck: "
    die "backup dir precheck failed: $ROLLBACK_DIR (manifest.json + postgres.sql.gz are required)"
  fi
  report_list_from_json "$ROLLBACK_PRECHECK_FILE" warnings report_warn "rollback-precheck: "

  if [[ "$EXECUTE" != "true" ]]; then
    log "rollback precheck passed for: $ROLLBACK_DIR"
    log "planned actions (restore.sh is DESTRUCTIVE):"
    log "  1. docker compose down --remove-orphans (full stop)"
    log "  2. wipe + restore storage from storage.tar.gz (if present)"
    log "  3. restore redis dump.rdb (if present)"
    log "  4. DROP DATABASE pharmacy_review; restore from postgres.sql.gz"
    log "  5. clear + restore Qdrant snapshots (if present)"
    log "  6. restart all services + acceptance gates"
    report_next "review the planned actions, then rerun ./import-seed.sh --rollback '$ROLLBACK_DIR' --execute"
    offline_report_write true
    exit 0
  fi

  report_stage "rollback_execute"
  log "executing rollback from: $ROLLBACK_DIR"
  "$DEPLOY_DIR/scripts/restore.sh" "$ROLLBACK_DIR" \
    || die "restore.sh failed (see output above); the deployment may be in a partial state - do NOT retry blindly, inspect services first"
  ROLLBACK_EXECUTED="true"

  report_next "run ./verify.sh"
  offline_report_write true
  log "rollback finished"
  log "next: ./verify.sh"
  exit 0
fi

# ==========================================================================
# Import mode
# ==========================================================================
report_stage "preflight"
# Host python3 is only used for rendering the JSON receipt and the host-side
# safety checks; fail fast if it is missing.
command -v python3 >/dev/null 2>&1 || die "missing command: python3"
[[ -f "$CHECKS_PY" ]] || die "missing helper: $CHECKS_PY"
[[ -d "$DEPLOY_DIR" ]] || die "deploy dir not found: $DEPLOY_DIR"
[[ -f "$DEPLOY_DIR/docker-compose.prod.yml" ]] || die "missing docker-compose.prod.yml in $DEPLOY_DIR"
[[ -f "$DEPLOY_DIR/.env.production" ]] || die "missing .env.production in $DEPLOY_DIR"
[[ -d "$DEPLOY_DIR/scripts" ]] || die "missing scripts dir in $DEPLOY_DIR"
# The audit scripts run INSIDE the backend container from a copy of
# $DEPLOY_DIR/scripts; fail fast on the host if the release predates them.
[[ -f "$DEPLOY_DIR/scripts/audit_offline_schema_compatibility.py" && -f "$DEPLOY_DIR/scripts/audit_runtime_seed_replace_scope.py" ]] \
  || die "release 过旧：缺少审计脚本，请先 ./install.sh --mode update 升级 release"
if [[ -n "$SCOPE_AUDIT_PATH" && ! -f "$SCOPE_AUDIT_PATH" ]]; then
  die "scope audit report not found: $SCOPE_AUDIT_PATH"
fi

# Keep the storage manifest copy in sync with the delivery dir (best-effort).
offline_manifest_sync_check

report_stage "seed_format_check"
delivery_manifest="$DELIVERY_DIR/DEPLOYMENT_MANIFEST.json"
if [[ ! -f "$delivery_manifest" ]]; then
  report_warn "DEPLOYMENT_MANIFEST.json missing in delivery dir; seed_format_version not checked"
else
  SEED_FORMAT_VERSION_VALUE="$(json_field "$delivery_manifest" seed_format_version || true)"
  if [[ -z "$SEED_FORMAT_VERSION_VALUE" ]]; then
    report_warn "delivery manifest has no seed_format_version (older delivery dir); format compatibility not checked"
  else
    format_supported="false"
    for fmt in "${SUPPORTED_SEED_FORMATS[@]}"; do
      [[ "$fmt" == "$SEED_FORMAT_VERSION_VALUE" ]] && format_supported="true"
    done
    if [[ "$format_supported" != "true" ]]; then
      report_next "deliver a matching release upgrade that supports seed format '$SEED_FORMAT_VERSION_VALUE', then rerun"
      die "seed format '$SEED_FORMAT_VERSION_VALUE' is not supported by this release (supported: ${SUPPORTED_SEED_FORMATS[*]}); the release must be upgraded together with the seed"
    fi
    log "seed format ok: $SEED_FORMAT_VERSION_VALUE"
  fi
fi

report_stage "detect_seed"
if [[ -z "$SEED_PACKAGE" ]]; then
  SEED_PACKAGE="$(detect_seed)" || die "runtime seed package detection failed"
fi
[[ -f "$SEED_PACKAGE" ]] || die "runtime seed package not found: $SEED_PACKAGE"
SEED_SHA256="$(offline_sha256_file "$SEED_PACKAGE")"

report_stage "seed_modes"
# Best-effort: key modes come from the seed manifest options (written by
# export_runtime_seed); used only for the receipt + operator hints.
SEED_MODES_FILE="$(mktemp)"
if ! python3 "$CHECKS_PY" seed-modes --package "$SEED_PACKAGE" >"$SEED_MODES_FILE" 2>/dev/null; then
  report_warn "could not read llm/external key modes from the seed manifest; runtime_seed_modes is best-effort"
fi
if [[ "$(json_field "$SEED_MODES_FILE" llm_key_mode)" == "skeleton" ]]; then
  report_next "re-enter LLM provider API keys after the import (seed shipped in skeleton mode)"
fi

report_stage "copy_seed_to_container"
prepare_container_workspace

report_stage "validate_seed"
log "validating runtime seed package"
run_in_backend "python scripts/validate_runtime_seed.py --package '$container_seed'" \
  || die "runtime seed package validation failed (see output above)"

report_stage "schema_compatibility_audit"
log "running schema compatibility audit"
# Audit copies live next to the receipt; REPORT_DIR itself is reserved by the
# report lib, so fall back to a temp dir without touching it.
audit_out_dir="$REPORT_DIR"
mkdir -p "$audit_out_dir" 2>/dev/null || audit_out_dir="$(mktemp -d)"
SCHEMA_AUDIT_PATH="$audit_out_dir/offline-schema-compatibility-audit-${OFFLINE_REPORT_TS}.json"
container_schema_audit="/tmp/offline-schema-compatibility-audit.json"
schema_rc=0
run_in_backend "python scripts/audit_offline_schema_compatibility.py --package '$container_seed' --output '$container_schema_audit'" \
  || schema_rc=$?
docker cp "$backend_container:$container_schema_audit" "$SCHEMA_AUDIT_PATH" 2>/dev/null \
  || { [[ "$schema_rc" -eq 0 ]] || die "schema compatibility audit failed and produced no report (exit=$schema_rc)"; \
       die "schema compatibility audit report could not be copied out of the container"; }
if [[ "$schema_rc" -ne 0 ]]; then
  report_list_from_json "$SCHEMA_AUDIT_PATH" blockers report_blocker "schema-audit: "
  report_list_from_json "$SCHEMA_AUDIT_PATH" next_actions report_next ""
  die "schema compatibility audit blocked the import (see $SCHEMA_AUDIT_PATH)"
fi
SCHEMA_AUDIT_OK="true"
report_list_from_json "$SCHEMA_AUDIT_PATH" warnings report_warn "schema-audit: "
log "schema compatibility audit ok: $SCHEMA_AUDIT_PATH"

report_stage "replace_scope_audit"
log "running replace-scope audit (read-only)"
SCOPE_AUDIT_INFLIGHT_PATH="$audit_out_dir/runtime-seed-replace-scope-audit-${OFFLINE_REPORT_TS}.json"
container_scope_audit="/tmp/runtime-seed-replace-scope-audit.json"
scope_rc=0
run_in_backend "python scripts/audit_runtime_seed_replace_scope.py --package '$container_seed' --output '$container_scope_audit'" \
  || scope_rc=$?
docker cp "$backend_container:$container_scope_audit" "$SCOPE_AUDIT_INFLIGHT_PATH" 2>/dev/null \
  || { [[ "$scope_rc" -eq 0 ]] || die "replace-scope audit failed and produced no report (exit=$scope_rc)"; \
       die "replace-scope audit report could not be copied out of the container"; }
if [[ "$scope_rc" -ne 0 ]]; then
  report_list_from_json "$SCOPE_AUDIT_INFLIGHT_PATH" blockers report_blocker "replace-scope-audit: "
  die "replace-scope audit reported hard failures (see $SCOPE_AUDIT_INFLIGHT_PATH)"
fi
HAS_HOSPITAL_DATA="$(json_field "$SCOPE_AUDIT_INFLIGHT_PATH" existing_data_assessment.has_hospital_data)"
inflight_requires_confirmation="$(json_field "$SCOPE_AUDIT_INFLIGHT_PATH" requires_manual_confirmation)"
[[ "$HAS_HOSPITAL_DATA" == "true" || "$HAS_HOSPITAL_DATA" == "false" ]] \
  || die "replace-scope audit did not yield existing_data_assessment.has_hospital_data (see $SCOPE_AUDIT_INFLIGHT_PATH)"
log "replace-scope audit ok: has_hospital_data=$HAS_HOSPITAL_DATA ($SCOPE_AUDIT_INFLIGHT_PATH)"

# Single source of truth for "is this a live DB?". The audit flags a live DB
# either by hospital data OR by demanding manual confirmation
# (requires_manual_confirmation=true can fire when has_hospital_data=false, e.g.
# TRUNCATE ... CASCADE would wipe rows in cascade-affected tables outside the
# seed table list). BOTH the replace gate AND the forced-backup trigger must use
# THIS variable — diverging the two conditions previously let a signed
# has_hospital_data=false + requires_confirmation=true replace run without a backup.
IS_LIVE_DB="false"
if [[ "$HAS_HOSPITAL_DATA" == "true" || "$inflight_requires_confirmation" == "true" ]]; then
  IS_LIVE_DB="true"
fi

report_stage "resolve_replace_mode"
if [[ "$IS_LIVE_DB" != "true" ]]; then
  case "$REPLACE_MODE" in
    on)
      REPLACE_RUNTIME="true"; REPLACE_DECISION="explicit" ;;
    off)
      REPLACE_RUNTIME="false"; REPLACE_DECISION="explicit_opt_out" ;;
    *)
      # Fresh install / empty business DB: keep the first-install experience.
      REPLACE_RUNTIME="true"; REPLACE_DECISION="auto_fresh_install"
      log "no hospital data detected: auto-enabling replace (fresh install)" ;;
  esac
else
  if [[ "$HAS_HOSPITAL_DATA" == "true" ]]; then
    live_reason="target DB contains hospital data"
  else
    live_reason="replace-scope audit set requires_manual_confirmation=true (treated as a live DB even though has_hospital_data=false)"
  fi
  if [[ "$REPLACE_MODE" != "on" || -z "$SCOPE_AUDIT_PATH" ]]; then
    report_next "1) review the in-flight replace-scope audit: $SCOPE_AUDIT_INFLIGHT_PATH (confirmation_required + existing_data_assessment.evidence)"
    report_next "2) after human sign-off, edit a copy of that audit report: set manual_confirmation.accepted=true and fill confirmed_by/confirmed_at"
    report_next "3) take/verify a full backup, then rerun: ./import-seed.sh --execute --replace-runtime --scope-audit <signed-audit.json>"
    die "$live_reason; refusing to import without explicit --replace-runtime AND a signed --scope-audit report (audit: $SCOPE_AUDIT_INFLIGHT_PATH)"
  fi
  REPLACE_RUNTIME="true"
  REPLACE_DECISION="explicit_with_signed_audit"
fi

# Anti-forgery verification of the operator-provided audit (whenever given).
if [[ -n "$SCOPE_AUDIT_PATH" ]]; then
  report_stage "scope_audit_binding"
  seed_mtime_epoch="$(python3 -c 'import os,sys; print(int(os.path.getmtime(sys.argv[1])))' "$SEED_PACKAGE")"
  require_signoff_args=()
  if [[ "$IS_LIVE_DB" == "true" ]]; then
    # Bind sign-off to the CURRENT DB state, not the (possibly stale /
    # other-environment) state recorded inside the provided audit.
    require_signoff_args=(--require-signoff)
  fi
  SCOPE_BINDING_RESULT_FILE="$(mktemp)"
  binding_rc=0
  python3 "$CHECKS_PY" verify-scope-audit \
    --audit "$SCOPE_AUDIT_PATH" \
    --seed-sha "$SEED_SHA256" \
    --seed-mtime-epoch "$seed_mtime_epoch" \
    ${require_signoff_args[@]+"${require_signoff_args[@]}"} \
    >"$SCOPE_BINDING_RESULT_FILE" || binding_rc=$?
  report_list_from_json "$SCOPE_BINDING_RESULT_FILE" warnings report_warn "scope-audit-binding: "
  if [[ "$binding_rc" -ne 0 ]]; then
    report_list_from_json "$SCOPE_BINDING_RESULT_FILE" errors report_blocker "scope-audit-binding: "
    die "scope audit binding verification FAILED; the provided --scope-audit report does not authorize this import"
  fi
  log "scope audit binding verified: $SCOPE_AUDIT_PATH"
fi

replace_flag=()
if [[ "$REPLACE_RUNTIME" == "true" ]]; then
  replace_flag=(--replace-runtime)
fi

# Backup is required whenever a destructive replace runs against a live DB.
# IS_LIVE_DB (not HAS_HOSPITAL_DATA) is the trigger: a signed replace on a DB
# flagged live solely via requires_manual_confirmation (cascade-affected rows,
# has_hospital_data=false) is still destructive and must be backed up first.
if [[ "$IS_LIVE_DB" == "true" && "$REPLACE_RUNTIME" == "true" ]]; then
  BACKUP_REQUIRED="true"
  BACKUP_STATUS="deferred_to_execute"
fi

report_stage "dry_run_import"
log "dry-run import"
DRYRUN_RESULT_FILE="$(mktemp)"
run_in_backend "python scripts/import_runtime_seed.py --package '$container_seed' --dry-run --force ${replace_flag[*]:-}" \
  | tee "$DRYRUN_RESULT_FILE" \
  || die "dry-run import failed (see output above)"

if [[ "$EXECUTE" != "true" ]]; then
  report_next "review the dry-run result, then rerun ./import-seed.sh --execute (live DB: plus --replace-runtime --scope-audit <signed-audit.json>)"
  offline_report_write true
  log "dry-run completed; rerun with --execute to import"
  exit 0
fi

if [[ "$BACKUP_REQUIRED" == "true" ]]; then
  if [[ "$SKIP_BACKUP" == "true" ]]; then
    report_stage "backup"
    BACKUP_STATUS="skipped"
    report_warn "WARNING: BACKUP SKIPPED via --skip-backup on a LIVE database with --replace-runtime. This is acceptable ONLY for verification-machine rehearsals and is FORBIDDEN at the hospital."
    log "WARNING: --skip-backup given; proceeding WITHOUT a backup (rehearsal only)"
  else
    report_stage "disk_preflight"
    storage_root="$(offline_storage_root)"
    estimated_kb=0
    storage_kb="$(du -sk "$storage_root" 2>/dev/null | awk '{print $1}' || true)"
    if [[ "$storage_kb" =~ ^[0-9]+$ ]]; then
      estimated_kb=$((estimated_kb + storage_kb))
    else
      report_warn "disk preflight: cannot measure storage size at $storage_root (du failed); item skipped in the estimate"
    fi
    pg_kb="$(du -sk "$DEPLOY_DIR/infra/postgres" 2>/dev/null | awk '{print $1}' || true)"
    if [[ "$pg_kb" =~ ^[0-9]+$ ]]; then
      estimated_kb=$((estimated_kb + pg_kb))
    else
      report_warn "disk preflight: cannot measure postgres data size at $DEPLOY_DIR/infra/postgres (du failed, may need root); item skipped in the estimate"
    fi
    qdrant_kb="$(du -sk "$DEPLOY_DIR/infra/qdrant" 2>/dev/null | awk '{print $1}' || true)"
    if [[ "$qdrant_kb" =~ ^[0-9]+$ ]]; then
      estimated_kb=$((estimated_kb + qdrant_kb))
    else
      report_warn "disk preflight: cannot measure qdrant data size at $DEPLOY_DIR/infra/qdrant (du failed, may need root); item skipped in the estimate"
    fi
    mkdir -p "$DEPLOY_DIR/backups" 2>/dev/null || true
    avail_kb="$(df -Pk "$DEPLOY_DIR/backups" 2>/dev/null | awk 'NR==2 {print $4}' || true)"
    if [[ ! "$avail_kb" =~ ^[0-9]+$ ]]; then
      report_warn "disk preflight: cannot measure free space for $DEPLOY_DIR/backups (df failed); preflight skipped"
    elif (( estimated_kb == 0 )); then
      report_warn "disk preflight: no usable size estimate (all du probes failed); preflight skipped"
    else
      DISK_RESULT_FILE="$(mktemp)"
      if ! python3 "$CHECKS_PY" check-disk \
          --estimated-bytes "$((estimated_kb * 1024))" \
          --available-bytes "$((avail_kb * 1024))" \
          --safety-factor 1.2 >"$DISK_RESULT_FILE"; then
        die "insufficient disk space for the pre-replace backup: estimated $((estimated_kb / 1024)) MiB x 1.2 = required $(( (estimated_kb * 12 / 10) / 1024 )) MiB, available $((avail_kb / 1024)) MiB on the filesystem of $DEPLOY_DIR/backups - free up space or mount a larger backup target"
      fi
      log "disk preflight ok: estimated=$((estimated_kb / 1024))MiB available=$((avail_kb / 1024))MiB"
    fi

    report_stage "backup"
    [[ -x "$DEPLOY_DIR/scripts/backup.sh" ]] || die "backup script missing or not executable: $DEPLOY_DIR/scripts/backup.sh"
    log "taking a FULL backup before the replace import (this stops the application layer temporarily)"
    if ! "$DEPLOY_DIR/scripts/backup.sh"; then
      BACKUP_STATUS="failed"
      die "backup.sh failed; import aborted (nothing was imported)"
    fi
    BACKUP_DIR_PATH="$(cat "$DEPLOY_DIR/.deploy/last_backup_path.txt" 2>/dev/null || true)"
    [[ -n "$BACKUP_DIR_PATH" && -d "$BACKUP_DIR_PATH" ]] \
      || { BACKUP_STATUS="failed"; die "backup completed but the backup directory could not be resolved from $DEPLOY_DIR/.deploy/last_backup_path.txt"; }
    BACKUP_ARTIFACTS_FILE="$(mktemp)"
    if ! python3 "$CHECKS_PY" verify-backup-artifacts --backup-dir "$BACKUP_DIR_PATH" --mode full >"$BACKUP_ARTIFACTS_FILE"; then
      BACKUP_STATUS="failed"
      report_list_from_json "$BACKUP_ARTIFACTS_FILE" errors report_blocker "backup-verify: "
      die "backup artifact verification failed for $BACKUP_DIR_PATH; import aborted (nothing was imported)"
    fi
    report_list_from_json "$BACKUP_ARTIFACTS_FILE" warnings report_warn "backup-verify: "
    BACKUP_STATUS="completed"
    log "backup verified: $BACKUP_DIR_PATH"
    report_next "rollback entry point if this upgrade goes wrong: ./import-seed.sh --rollback '$BACKUP_DIR_PATH' --execute"

    # backup.sh restarts the application layer; re-resolve the backend
    # container and re-prepare the workspace if the container changed.
    previous_backend_container="$backend_container"
    backend_container="$(compose ps -q backend 2>/dev/null || true)"
    [[ -n "$backend_container" ]] || die "backend container is not running after the backup"
    if [[ "$backend_container" != "$previous_backend_container" ]]; then
      log "backend container changed after backup; re-preparing the container workspace"
      prepare_container_workspace
    fi
  fi
fi

report_stage "execute_import"
log "executing runtime seed import"
IMPORT_RESULT_FILE="$(mktemp)"
run_in_backend "python scripts/import_runtime_seed.py --package '$container_seed' --force ${replace_flag[*]:-}" \
  | tee "$IMPORT_RESULT_FILE" \
  || die "runtime seed import failed (see output above)"

report_stage "restart_services"
for service in backend worker external-worker kb-worker frontend nginx ocr-adapter; do
  restart_if_exists "$service"
done

report_next "run ./verify.sh"
offline_report_write true

log "runtime seed import finished"
log "next: ./verify.sh"
