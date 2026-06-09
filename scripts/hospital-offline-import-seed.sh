#!/usr/bin/env bash
# Import the runtime seed into an already installed hospital deployment.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DELIVERY_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/medai}"
OFFLINE_DIR="${OFFLINE_DIR:-/opt/medai-offline}"
SEED_PACKAGE="${SEED_PACKAGE:-}"
EXECUTE="false"
REPLACE_RUNTIME="true"

log() { printf '[import-seed] %s\n' "$*" >&2; }
die() { printf '[import-seed][error] %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage:
  ./import-seed.sh [--execute] [--seed PATH] [--deploy-dir DIR] [--offline-dir DIR] [--no-replace-runtime]

Without --execute this script validates the package and performs a dry-run only.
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
    -h|--help)
      usage; exit 0 ;;
    *)
      die "unknown argument: $1" ;;
  esac
done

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
    die "runtime seed package not found in $OFFLINE_DIR or $DELIVERY_DIR"
  fi
  if (( ${#matches[@]} > 1 )); then
    printf '%s\n' "${matches[@]}" >&2
    die "multiple runtime seed packages found; pass --seed explicitly"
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
  fi
}

[[ -d "$DEPLOY_DIR" ]] || die "deploy dir not found: $DEPLOY_DIR"
[[ -f "$DEPLOY_DIR/docker-compose.prod.yml" ]] || die "missing docker-compose.prod.yml in $DEPLOY_DIR"
[[ -f "$DEPLOY_DIR/.env.production" ]] || die "missing .env.production in $DEPLOY_DIR"
[[ -d "$DEPLOY_DIR/scripts" ]] || die "missing scripts dir in $DEPLOY_DIR"

if [[ -z "$SEED_PACKAGE" ]]; then
  SEED_PACKAGE="$(detect_seed)"
fi
[[ -f "$SEED_PACKAGE" ]] || die "runtime seed package not found: $SEED_PACKAGE"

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

log "validating runtime seed package"
run_in_backend "python scripts/validate_runtime_seed.py --package '$container_seed'"

log "dry-run import"
run_in_backend "python scripts/import_runtime_seed.py --package '$container_seed' --dry-run --force ${replace_flag[*]}"

if [[ "$EXECUTE" != "true" ]]; then
  log "dry-run completed; rerun with --execute to import"
  exit 0
fi

log "executing runtime seed import"
run_in_backend "python scripts/import_runtime_seed.py --package '$container_seed' --force ${replace_flag[*]}"

for service in backend worker external-worker kb-worker frontend nginx ocr-adapter; do
  restart_if_exists "$service"
done

log "runtime seed import finished"
log "next: ./verify.sh"
