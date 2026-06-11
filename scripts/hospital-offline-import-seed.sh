#!/usr/bin/env bash
# Import the runtime seed into an already installed hospital deployment.
#
# Writes a machine-readable receipt (offline-import-report/v1) to
# <delivery-dir>/reports/ (override with --report-dir) on success AND failure,
# and best-effort publishes it to ${STORAGE_HOST_PATH}/offline-reports/.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DELIVERY_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/medai}"
OFFLINE_DIR="${OFFLINE_DIR:-/opt/medai-offline}"
SEED_PACKAGE="${SEED_PACKAGE:-}"
EXECUTE="false"
REPLACE_RUNTIME="true"
REPORT_DIR="${REPORT_DIR:-}"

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
  ./import-seed.sh [--execute] [--seed PATH] [--deploy-dir DIR] [--offline-dir DIR] [--no-replace-runtime] [--report-dir DIR]

Without --execute this script validates the package and performs a dry-run only.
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
    --no-replace-runtime)
      REPLACE_RUNTIME="false"; shift ;;
    --report-dir)
      REPORT_DIR="${2:-}"; shift 2 ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      die "unknown argument: $1" ;;
  esac
done

# --- report wiring (offline-import-report/v1) ---
OFFLINE_REPORT_KIND="import"
OFFLINE_REPORT_SCHEMA="offline-import-report/v1"
offline_report_init
trap offline_report_on_unexpected_error ERR

SEED_SHA256=""
RESTARTED_SERVICES=()
DRYRUN_RESULT_FILE=""
IMPORT_RESULT_FILE=""

cleanup() {
  rm -f ${DRYRUN_RESULT_FILE:+"$DRYRUN_RESULT_FILE"} ${IMPORT_RESULT_FILE:+"$IMPORT_RESULT_FILE"} 2>/dev/null || true
  return 0
}
trap cleanup EXIT

# Script-specific report fields. dry_run_result / import_result embed the JSON
# emitted by import_runtime_seed.py (ok / copied_assets / table_results /
# warnings). The "backup" key is a reserved placeholder: PR3 adds backup and
# replace-scope audit fields here. No secrets: seed path/sha, flags, results.
offline_report_build_extra() {
  OI_SEED_PACKAGE="${SEED_PACKAGE:-}" \
  OI_SEED_SHA256="$SEED_SHA256" \
  OI_EXECUTE="$EXECUTE" \
  OI_REPLACE_RUNTIME="$REPLACE_RUNTIME" \
  OI_DRYRUN_FILE="$DRYRUN_RESULT_FILE" \
  OI_IMPORT_FILE="$IMPORT_RESULT_FILE" \
  OI_RESTARTED="$(offline_joined ${RESTARTED_SERVICES[@]+"${RESTARTED_SERVICES[@]}"})" \
  python3 - <<'PY'
import json
import os


def items(name: str):
    raw = os.environ.get(name, "")
    return [line for line in raw.split("\n") if line.strip()]


def load_result(name: str):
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


print(json.dumps({
    "seed_package": os.environ.get("OI_SEED_PACKAGE", ""),
    "seed_sha256": os.environ.get("OI_SEED_SHA256", ""),
    "execute": os.environ.get("OI_EXECUTE", "false") == "true",
    "replace_runtime": os.environ.get("OI_REPLACE_RUNTIME", "false") == "true",
    "dry_run_result": load_result("OI_DRYRUN_FILE"),
    "import_result": load_result("OI_IMPORT_FILE"),
    "restarted_services": items("OI_RESTARTED"),
    "backup": None,
}, ensure_ascii=False))
PY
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

report_stage "preflight"
# Host python3 is only used for rendering the JSON receipt; if it is missing
# the import would "succeed but exit non-zero with no receipt". Fail fast here.
command -v python3 >/dev/null 2>&1 || die "missing command: python3"
[[ -d "$DEPLOY_DIR" ]] || die "deploy dir not found: $DEPLOY_DIR"
[[ -f "$DEPLOY_DIR/docker-compose.prod.yml" ]] || die "missing docker-compose.prod.yml in $DEPLOY_DIR"
[[ -f "$DEPLOY_DIR/.env.production" ]] || die "missing .env.production in $DEPLOY_DIR"
[[ -d "$DEPLOY_DIR/scripts" ]] || die "missing scripts dir in $DEPLOY_DIR"

# Keep the storage manifest copy in sync with the delivery dir (best-effort).
offline_manifest_sync_check

report_stage "detect_seed"
if [[ -z "$SEED_PACKAGE" ]]; then
  SEED_PACKAGE="$(detect_seed)" || die "runtime seed package detection failed"
fi
[[ -f "$SEED_PACKAGE" ]] || die "runtime seed package not found: $SEED_PACKAGE"
SEED_SHA256="$(offline_sha256_file "$SEED_PACKAGE")"

report_stage "copy_seed_to_container"
backend_container="$(compose ps -q backend 2>/dev/null || true)"
[[ -n "$backend_container" ]] || die "backend container is not running; run ./install.sh first"

container_seed="/tmp/$(basename "$SEED_PACKAGE")"
container_worktree="/tmp/runtime-seed-worktree"

log "copying seed package to backend container"
docker cp "$SEED_PACKAGE" "$backend_container:$container_seed"
docker exec "$backend_container" rm -rf "$container_worktree"
docker exec "$backend_container" mkdir -p "$container_worktree"
docker cp "$DEPLOY_DIR/scripts" "$backend_container:$container_worktree/scripts"
docker exec "$backend_container" ln -sfn /app "$container_worktree/backend"

replace_flag=()
if [[ "$REPLACE_RUNTIME" == "true" ]]; then
  replace_flag=(--replace-runtime)
fi

run_in_backend() {
  local command="$1"
  docker exec -e PYTHONPATH=/app "$backend_container" sh -lc "cd '$container_worktree' && $command"
}

report_stage "validate_seed"
log "validating runtime seed package"
run_in_backend "python scripts/validate_runtime_seed.py --package '$container_seed'" \
  || die "runtime seed package validation failed (see output above)"

report_stage "dry_run_import"
log "dry-run import"
DRYRUN_RESULT_FILE="$(mktemp)"
run_in_backend "python scripts/import_runtime_seed.py --package '$container_seed' --dry-run --force ${replace_flag[*]}" \
  | tee "$DRYRUN_RESULT_FILE" \
  || die "dry-run import failed (see output above)"

if [[ "$EXECUTE" != "true" ]]; then
  report_next "review the dry-run result, then rerun ./import-seed.sh --execute"
  offline_report_write true
  log "dry-run completed; rerun with --execute to import"
  exit 0
fi

report_stage "execute_import"
log "executing runtime seed import"
IMPORT_RESULT_FILE="$(mktemp)"
run_in_backend "python scripts/import_runtime_seed.py --package '$container_seed' --force ${replace_flag[*]}" \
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
