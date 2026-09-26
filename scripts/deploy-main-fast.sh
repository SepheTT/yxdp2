#!/usr/bin/env bash
# Fast deploy the middle-machine source checkout to the latest main commit.
#
# This is for the test/staging middle machine. It builds images directly on the
# machine and recreates only the affected application services. It does not
# create or load an offline release package.
set -euo pipefail

export DOCKER_BUILDKIT="${DOCKER_BUILDKIT:-1}"

SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SOURCE_DIR_EXPLICIT=false
DEPLOY_DIR="${DEPLOY_DIR:-/opt/medai-validation}"
BRANCH="${BRANCH:-main}"
REMOTE="${REMOTE:-origin}"
BUNDLE_PATH=""
SKIP_GIT=false
SCOPE="auto"
RUN_CHECKS=true
RUN_BACKUP=false
ALLOW_DIRTY=false
RUN_MIGRATIONS=false
SEED_PACKAGE_PATH=""
SEED_FORCE=false
SYNC_BUNDLES_PATH=""
RUN_REINDEX_KB=false
REINDEX_KB_ALL=false
PREFETCH_RERANKER_MODEL="${PREFETCH_RERANKER_MODEL:-0}"
RERANKER_MODEL_REPO="${RERANKER_MODEL_REPO:-BAAI/bge-reranker-v2-m3}"
RERANKER_MODEL_LOCAL_PATH="${RERANKER_MODEL_LOCAL_PATH:-/opt/medai/models/bge-reranker-v2-m3}"
PYTHON_BIN="${PYTHON_BIN:-}"

SHA_FULL=""
SHA_SHORT=""
DEPLOYED_SHA=""
CHANGED_FILES=""

BUILD_SKILL_RUNTIME=false
BUILD_BACKEND=false
BUILD_WORKER=false
BUILD_FRONTEND=false
BUILD_OCR=false
BUILD_HMAC=false
BUILD_NANOBOT=false
BUILD_AGENT_RUNTIME=false
RESTART_ALL=false
RESTART_NGINX=false

RESTART_SERVICES=()

log() { printf '[fast-deploy] %s\n' "$*"; }
warn() { printf '[fast-deploy][warn] %s\n' "$*" >&2; }
die() { printf '[fast-deploy][error] %s\n' "$*" >&2; exit 1; }

# shellcheck source=lib/ocr-backend-env.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/ocr-backend-env.sh"
# shellcheck source=lib/agent-runtime-production.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/agent-runtime-production.sh"

usage() {
  cat <<'EOF'
Usage:
  scripts/deploy-main-fast.sh [options]

Options:
  --source-dir DIR       Source repo on the middle machine. Default: script repo.
  --deploy-dir DIR       Runtime deploy dir. Default: /opt/medai-validation.
  --branch NAME          Branch to fast-forward. Default: main.
  --remote NAME          Remote name. Default: origin.
  --bundle PATH          Fetch branch from a git bundle instead of the remote.
  --skip-git             Do not fetch/merge; deploy current source HEAD.
  --scope auto|all|backend|frontend|ocr|infra|none
                         Build/restart scope. Default: auto.
  --backup               Run scripts/backup.sh before recreating services.
  --migrate-db           Run Alembic migrations with the target backend image.
  --seed-package PATH    Import a seed package for DB/skills/KB files.
  --seed-force           Overwrite existing seed records when importing.
  --sync-bundles PATH    Sync bundles.tar.gz or data-export dir to storage.
  --reindex-kb           Enqueue pending/failed KB docs for reindexing.
  --reindex-kb-all       Enqueue all KB docs for reindexing.
  --no-check             Skip post-deploy checks.
  --allow-dirty          Allow tracked local changes in the source checkout.
  -h, --help             Show this help.

Typical middle-machine usage:
  cd /opt/yxdp2-main.new
  PYTHON_BIN=python3.10 PREFETCH_RERANKER_MODEL=0 \
    ./scripts/deploy-main-fast.sh --bundle /tmp/yxdp2-origin-main.bundle
EOF
}

while (($#)); do
  case "$1" in
    --source-dir)
      SOURCE_DIR="$2"; SOURCE_DIR_EXPLICIT=true; shift 2 ;;
    --deploy-dir)
      DEPLOY_DIR="$2"; shift 2 ;;
    --branch)
      BRANCH="$2"; shift 2 ;;
    --remote)
      REMOTE="$2"; shift 2 ;;
    --bundle)
      BUNDLE_PATH="$2"; shift 2 ;;
    --skip-git)
      SKIP_GIT=true; shift ;;
    --scope)
      SCOPE="$2"; shift 2 ;;
    --backup)
      RUN_BACKUP=true; shift ;;
    --migrate-db)
      RUN_MIGRATIONS=true; shift ;;
    --seed-package)
      SEED_PACKAGE_PATH="$2"; shift 2 ;;
    --seed-force)
      SEED_FORCE=true; shift ;;
    --sync-bundles)
      SYNC_BUNDLES_PATH="$2"; shift 2 ;;
    --reindex-kb)
      RUN_REINDEX_KB=true; shift ;;
    --reindex-kb-all)
      RUN_REINDEX_KB=true; REINDEX_KB_ALL=true; shift ;;
    --no-check)
      RUN_CHECKS=false; shift ;;
    --allow-dirty)
      ALLOW_DIRTY=true; shift ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      die "unknown argument: $1" ;;
  esac
done

case "$SCOPE" in
  auto|all|backend|frontend|ocr|infra|none) ;;
  *) die "--scope must be one of auto/all/backend/frontend/ocr/infra/none" ;;
esac

if [[ "$SOURCE_DIR_EXPLICIT" == "false" && ! -d "$SOURCE_DIR/.git" && -d /opt/yxdp2-main.new/.git ]]; then
  SOURCE_DIR="/opt/yxdp2-main.new"
fi

SOURCE_DIR="$(cd "$SOURCE_DIR" && pwd)"
DEPLOY_DIR="$(cd "$DEPLOY_DIR" && pwd)"
COMPOSE_FILE="$DEPLOY_DIR/docker-compose.prod.yml"
RERANKER_MODEL_COMPOSE_FILE="$DEPLOY_DIR/docker-compose.reranker-local.yml"
ENV_FILE="$DEPLOY_DIR/.env.production"
ROOT_DIR="$DEPLOY_DIR"

require_command() {
  command -v "$1" >/dev/null 2>&1 || die "missing required command: $1"
}

pick_python() {
  if [[ -n "$PYTHON_BIN" ]]; then
    command -v "$PYTHON_BIN" >/dev/null 2>&1 || die "PYTHON_BIN not found: $PYTHON_BIN"
  else
    local candidate
    for candidate in python3.12 python3.11 python3.10 python3; do
      if command -v "$candidate" >/dev/null 2>&1; then
        PYTHON_BIN="$candidate"
        break
      fi
    done
  fi

  [[ -n "$PYTHON_BIN" ]] || die "missing python3"
  "$PYTHON_BIN" - <<'PY' || die "Python 3.10+ is required"
import sys
raise SystemExit(0 if sys.version_info >= (3, 10) else 1)
PY
}

check_prereqs() {
  require_command git
  require_command docker
  require_command curl
  docker compose version >/dev/null 2>&1 || die "Docker Compose V2 is required"
  pick_python
  [[ -f "$ENV_FILE" ]] || die "missing deploy env file: $ENV_FILE"
  [[ -f "$COMPOSE_FILE" ]] || die "missing compose file: $COMPOSE_FILE"
  log "using source=$SOURCE_DIR deploy=$DEPLOY_DIR python=$PYTHON_BIN"
}

compose() {
  (
    cd "$DEPLOY_DIR"
    local compose_files=(-f "$COMPOSE_FILE")
    if [[ -n "${RERANKER_LOCAL_MODEL_HOST_ROOT:-}" ]]; then
      compose_files+=(-f "$RERANKER_MODEL_COMPOSE_FILE")
    fi
    IMAGE_TAG="$SHA_SHORT" IMAGE_PULL_POLICY=never \
      docker compose "${compose_files[@]}" --env-file "$ENV_FILE" "$@"
  )
}

validate_reranker_model_mount() {
  [[ -n "${RERANKER_LOCAL_MODEL_HOST_ROOT:-}" ]] || return 0
  [[ "$RERANKER_LOCAL_MODEL_HOST_ROOT" == /* && -d "$RERANKER_LOCAL_MODEL_HOST_ROOT" ]] \
    || die "RERANKER_LOCAL_MODEL_HOST_ROOT must be an existing absolute directory"
  [[ "${RERANKER_MODEL_NAME:-/opt/medai/models/bge-reranker-v2-m3}" == "/opt/medai/models/bge-reranker-v2-m3" ]] \
    || die "host-mounted reranker requires RERANKER_MODEL_NAME=/opt/medai/models/bge-reranker-v2-m3"
  local model_dir="$RERANKER_LOCAL_MODEL_HOST_ROOT/bge-reranker-v2-m3"
  [[ -r "$model_dir/config.json" && -r "$model_dir/model.safetensors" ]] \
    || die "host-mounted reranker model files are missing or unreadable in $model_dir"
  [[ -f "$SOURCE_DIR/docker-compose.reranker-local.yml" ]] \
    || die "missing reranker model compose overlay in source checkout"
}

env_true() {
  case "${1:-}" in
    1|true|TRUE|True|yes|YES|on|ON) return 0 ;;
    *) return 1 ;;
  esac
}

abs_existing_path() {
  local raw="$1"
  if [[ -d "$raw" ]]; then
    (cd "$raw" && pwd)
  elif [[ -f "$raw" ]]; then
    local dir
    dir="$(cd "$(dirname "$raw")" && pwd)"
    printf '%s/%s\n' "$dir" "$(basename "$raw")"
  else
    return 1
  fi
}

normalize_data_paths() {
  if [[ -n "$SEED_PACKAGE_PATH" ]]; then
    SEED_PACKAGE_PATH="$(abs_existing_path "$SEED_PACKAGE_PATH")" \
      || die "seed package not found: $SEED_PACKAGE_PATH"
    [[ -f "$SEED_PACKAGE_PATH" ]] || die "--seed-package must be a file: $SEED_PACKAGE_PATH"
  fi

  if [[ -n "$SYNC_BUNDLES_PATH" ]]; then
    SYNC_BUNDLES_PATH="$(abs_existing_path "$SYNC_BUNDLES_PATH")" \
      || die "bundle sync input not found: $SYNC_BUNDLES_PATH"
  fi
}

data_ops_requested() {
  [[ "$RUN_MIGRATIONS" == "true" ]] && return 0
  [[ -n "$SEED_PACKAGE_PATH" ]] && return 0
  [[ -n "$SYNC_BUNDLES_PATH" ]] && return 0
  [[ "$RUN_REINDEX_KB" == "true" ]] && return 0
  return 1
}

backend_runner_needed() {
  [[ "$RUN_MIGRATIONS" == "true" ]] && return 0
  [[ -n "$SEED_PACKAGE_PATH" ]] && return 0
  [[ "$RUN_REINDEX_KB" == "true" ]] && return 0
  return 1
}

load_env() {
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
  validate_reranker_model_mount
  configure_agent_runtime_compose_profile
  local agent_runtime_env_status=0
  validate_agent_runtime_production_env || agent_runtime_env_status=$?
  [[ "$agent_runtime_env_status" == "0" ]] \
    || die "Agent Runtime production environment is invalid (code=$agent_runtime_env_status)"
}

validate_ocr_backend_env() {
  # Provider-specific OCR env validation lives in scripts/lib/ocr-backend-env.sh
  # （return-style，统一允许 mineru_api / mineru_selfhost / zhipu_cloud / vllm）。
  local _e
  _e="$(check_ocr_backend_env)" || die "$_e"
}

ensure_clean_checkout() {
  if [[ "$ALLOW_DIRTY" == "true" ]]; then
    return 0
  fi
  if ! git -C "$SOURCE_DIR" diff --quiet || ! git -C "$SOURCE_DIR" diff --cached --quiet; then
    die "source checkout has tracked local changes; commit/stash them or pass --allow-dirty"
  fi
}

fetch_bundle_ref() {
  local bundle="$1"
  [[ -f "$bundle" ]] || die "bundle not found: $bundle"
  git -C "$SOURCE_DIR" bundle verify "$bundle" >/dev/null

  local ref=""
  if git -C "$SOURCE_DIR" bundle list-heads "$bundle" | awk '{print $2}' | grep -qx "refs/heads/$BRANCH"; then
    ref="refs/heads/$BRANCH"
  elif git -C "$SOURCE_DIR" bundle list-heads "$bundle" | awk '{print $2}' | grep -qx "refs/remotes/$REMOTE/$BRANCH"; then
    ref="refs/remotes/$REMOTE/$BRANCH"
  elif git -C "$SOURCE_DIR" bundle list-heads "$bundle" | awk '{print $2}' | grep -qx "refs/remotes/origin/$BRANCH"; then
    ref="refs/remotes/origin/$BRANCH"
  else
    warn "bundle heads:"
    git -C "$SOURCE_DIR" bundle list-heads "$bundle" >&2 || true
    die "bundle does not contain $BRANCH"
  fi

  log "fetching $ref from bundle into refs/remotes/$REMOTE/$BRANCH"
  git -C "$SOURCE_DIR" fetch "$bundle" "$ref:refs/remotes/$REMOTE/$BRANCH"
}

update_source() {
  ensure_clean_checkout

  local current_branch
  current_branch="$(git -C "$SOURCE_DIR" rev-parse --abbrev-ref HEAD)"
  [[ "$current_branch" == "$BRANCH" ]] || die "source checkout is on $current_branch, expected $BRANCH"

  if [[ "$SKIP_GIT" != "true" ]]; then
    if [[ -n "$BUNDLE_PATH" ]]; then
      fetch_bundle_ref "$BUNDLE_PATH"
    else
      log "fetching $REMOTE $BRANCH"
      git -C "$SOURCE_DIR" fetch "$REMOTE" "$BRANCH:refs/remotes/$REMOTE/$BRANCH"
    fi
    log "fast-forwarding $BRANCH to $REMOTE/$BRANCH"
    git -C "$SOURCE_DIR" merge --ff-only "$REMOTE/$BRANCH"
  else
    log "skip git update; deploying current HEAD"
  fi

  SHA_FULL="$(git -C "$SOURCE_DIR" rev-parse HEAD)"
  SHA_SHORT="$(git -C "$SOURCE_DIR" rev-parse --short=8 HEAD)"
  log "target sha=$SHA_SHORT"
}

read_deployed_sha() {
  "$PYTHON_BIN" - "$DEPLOY_DIR/.deploy/current_release.json" "$DEPLOY_DIR/RELEASE.json" <<'PY' || true
import json
import sys
from pathlib import Path

for raw in sys.argv[1:]:
    path = Path(raw)
    if not path.exists():
        continue
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        continue
    value = payload.get("sha") or payload.get("git_sha")
    if value:
        print(value)
        raise SystemExit(0)
PY
}

read_deployed_image_tag() {
  "$PYTHON_BIN" - "$DEPLOY_DIR/.deploy/current_release.json" "$DEPLOY_DIR/RELEASE.json" <<'PY' || true
import json
import sys
from pathlib import Path

for raw in sys.argv[1:]:
    path = Path(raw)
    if not path.exists():
        continue
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        continue
    value = payload.get("image_tag") or payload.get("sha_short")
    if value:
        print(value)
        raise SystemExit(0)
PY
}

detect_changes() {
  DEPLOYED_SHA="$(read_deployed_sha || true)"
  if [[ -n "$DEPLOYED_SHA" ]] \
    && git -C "$SOURCE_DIR" cat-file -e "$DEPLOYED_SHA^{commit}" 2>/dev/null \
    && git -C "$SOURCE_DIR" merge-base --is-ancestor "$DEPLOYED_SHA" "$SHA_FULL"; then
    CHANGED_FILES="$(git -C "$SOURCE_DIR" diff --name-only "$DEPLOYED_SHA..$SHA_FULL")"
    log "deployed sha=${DEPLOYED_SHA:0:12}; changed files=$(printf '%s\n' "$CHANGED_FILES" | sed '/^$/d' | wc -l | tr -d ' ')"
  else
    CHANGED_FILES="__all__"
    if [[ -n "$DEPLOYED_SHA" ]]; then
      warn "deployed sha ${DEPLOYED_SHA:0:12} is not available/ancestor; falling back to --scope all"
    else
      warn "no deployed sha found; falling back to --scope all"
    fi
  fi
}

add_restart_service() {
  local service="$1"
  local existing
  for existing in "${RESTART_SERVICES[@]}"; do
    [[ "$existing" == "$service" ]] && return 0
  done
  RESTART_SERVICES+=("$service")
}

service_enabled() {
  case "$1" in
    agent-runtime)
      if agent_runtime_enabled; then
        return 0
      fi
      return 1 ;;
    scheduler|scheduled-worker)
      env_true "${FEATURE_SCHEDULER:-false}" ;;
    hmac-proxy|nanobot)
      env_true "${FEATURE_MCP:-false}" ;;
    sandbox-build-worker)
      env_true "${ENABLE_SANDBOX_BUILD_WORKER:-false}" ;;
    *)
      return 0 ;;
  esac
}

add_backend_restart_set() {
  add_restart_service backend
  service_enabled agent-runtime && add_restart_service agent-runtime
  add_restart_service worker
  add_restart_service document-distillation-worker
  add_restart_service kb-worker
  add_restart_service external-worker
  service_enabled scheduler && add_restart_service scheduler
  service_enabled scheduled-worker && add_restart_service scheduled-worker
  service_enabled sandbox-build-worker && add_restart_service sandbox-build-worker
  return 0
}

add_worker_restart_set() {
  add_restart_service worker
  add_restart_service document-distillation-worker
  add_restart_service kb-worker
  add_restart_service external-worker
  service_enabled scheduler && add_restart_service scheduler
  return 0
}

add_all_application_services() {
  add_restart_service ocr-adapter
  add_restart_service backend
  service_enabled agent-runtime && add_restart_service agent-runtime
  add_restart_service frontend
  add_restart_service worker
  add_restart_service document-distillation-worker
  add_restart_service kb-worker
  add_restart_service external-worker
  service_enabled scheduler && add_restart_service scheduler
  service_enabled scheduled-worker && add_restart_service scheduled-worker
  service_enabled sandbox-build-worker && add_restart_service sandbox-build-worker
  service_enabled hmac-proxy && add_restart_service hmac-proxy
  service_enabled nanobot && add_restart_service nanobot
  add_restart_service nginx
}

derive_work_from_scope() {
  load_env
  validate_ocr_backend_env

  case "$SCOPE" in
    all)
      BUILD_SKILL_RUNTIME=true
      BUILD_BACKEND=true
      BUILD_WORKER=true
      BUILD_FRONTEND=true
      BUILD_OCR=true
      [[ -f "$SOURCE_DIR/infra/hmac-proxy/Dockerfile" ]] && BUILD_HMAC=true
      [[ -f "$SOURCE_DIR/infra/nanobot/Dockerfile" ]] && BUILD_NANOBOT=true
      RESTART_ALL=true
      add_all_application_services
      return 0 ;;
    backend)
      BUILD_BACKEND=true
      BUILD_WORKER=true
      add_backend_restart_set
      return 0 ;;
    frontend)
      BUILD_FRONTEND=true
      add_restart_service frontend
      add_restart_service nginx
      return 0 ;;
    ocr)
      BUILD_OCR=true
      add_restart_service ocr-adapter
      add_backend_restart_set
      return 0 ;;
    infra)
      BUILD_HMAC=true
      BUILD_NANOBOT=true
      BUILD_AGENT_RUNTIME=true
      RESTART_NGINX=true
      service_enabled hmac-proxy && add_restart_service hmac-proxy
      service_enabled nanobot && add_restart_service nanobot
      add_restart_service nginx
      return 0 ;;
    none)
      return 0 ;;
    auto) ;;
  esac

  if [[ "$CHANGED_FILES" == "__all__" ]]; then
    SCOPE="all"
    derive_work_from_scope
    return 0
  fi

  local file
  while IFS= read -r file; do
    [[ -n "$file" ]] || continue
    case "$file" in
      backend/Dockerfile.sandbox|backend/app/services/sandbox_package_metadata.py)
        BUILD_SKILL_RUNTIME=true ;;
    esac

    case "$file" in
      backend/app/contracts/agent-runtime/*)
        BUILD_BACKEND=true
        BUILD_WORKER=true
        BUILD_AGENT_RUNTIME=true
        add_backend_restart_set
        service_enabled agent-runtime && add_restart_service agent-runtime ;;
      backend/*)
        BUILD_BACKEND=true
        BUILD_WORKER=true
        add_backend_restart_set ;;
      agent-runtime/*|third_party/pi/*)
        BUILD_AGENT_RUNTIME=true
        service_enabled agent-runtime && add_restart_service agent-runtime ;;
      frontend/*)
        BUILD_FRONTEND=true
        add_restart_service frontend
        add_restart_service nginx ;;
      ocr-adapter/*)
        BUILD_OCR=true
        add_restart_service ocr-adapter
        add_backend_restart_set ;;
      infra/hmac-proxy/*)
        BUILD_HMAC=true
        service_enabled hmac-proxy && add_restart_service hmac-proxy ;;
      infra/nanobot/*)
        BUILD_NANOBOT=true
        service_enabled nanobot && add_restart_service nanobot ;;
      infra/nginx/*)
        RESTART_NGINX=true
        add_restart_service nginx ;;
      docker-compose.prod.yml|.env.production.template)
        RESTART_ALL=true
        add_all_application_services ;;
      docker-compose.reranker-local.yml)
        add_restart_service backend
        # Agent Runtime shares backend's network namespace and must rejoin it.
        service_enabled agent-runtime && add_restart_service agent-runtime
        add_restart_service worker ;;
    esac
  done <<<"$CHANGED_FILES"
  return 0
}

derive_data_work() {
  if ! data_ops_requested; then
    return 0
  fi

  if [[ "$RUN_BACKUP" != "true" ]]; then
    RUN_BACKUP=true
    log "data operation requested; backup is enabled"
  fi

  if [[ "$RUN_MIGRATIONS" == "true" ]]; then
    add_backend_restart_set
  fi

  if backend_runner_needed && [[ "$BUILD_BACKEND" != "true" ]]; then
    if ! docker image inspect "medai-backend:$SHA_SHORT" >/dev/null 2>&1; then
      log "target backend image is missing; scheduling backend build for data operation"
      BUILD_BACKEND=true
      add_restart_service backend
    fi
  fi
}

reranker_build_args() {
  printf '%s\n' \
    --build-arg "YXDP2_GIT_COMMIT=$SHA_FULL" \
    --build-arg "RERANKER_MODEL_REPO=$RERANKER_MODEL_REPO" \
    --build-arg "RERANKER_MODEL_LOCAL_PATH=$RERANKER_MODEL_LOCAL_PATH" \
    --build-arg "PREFETCH_RERANKER_MODEL=$PREFETCH_RERANKER_MODEL"
  if [[ -n "${HF_ENDPOINT:-}" ]]; then
    printf '%s\n' --build-arg "HF_ENDPOINT=$HF_ENDPOINT"
  fi
}

tag_latest() {
  local image="$1"
  docker tag "$image:$SHA_SHORT" "$image:latest"
}

build_skill_runtime() {
  local sr_dir
  sr_dir="$(mktemp -d)"
  log "building skill-runtime:latest"
  "$PYTHON_BIN" -c "
import sys; sys.path.insert(0, '$SOURCE_DIR/backend')
from app.services.sandbox_package_metadata import DEFAULT_PYTHON_PACKAGES, DEFAULT_NPM_PACKAGES
with open('$sr_dir/sandbox-requirements.txt', 'w', encoding='utf-8') as f:
    if DEFAULT_PYTHON_PACKAGES:
        f.write('\\n'.join(DEFAULT_PYTHON_PACKAGES) + '\\n')
with open('$sr_dir/sandbox-npm-packages.txt', 'w', encoding='utf-8') as f:
    if DEFAULT_NPM_PACKAGES:
        f.write('\\n'.join(DEFAULT_NPM_PACKAGES) + '\\n')
"
  cp "$SOURCE_DIR/backend/Dockerfile.sandbox" "$sr_dir/"
  local -a platform_args=()
  if [[ -n "${SKILL_RUNTIME_PLATFORM:-}" ]]; then
    platform_args+=(--platform "$SKILL_RUNTIME_PLATFORM")
  fi
  docker build "${platform_args[@]}" -f "$sr_dir/Dockerfile.sandbox" -t skill-runtime:latest "$sr_dir"
  rm -rf "$sr_dir"
}

build_backend_and_worker() {
  local -a args=()
  mapfile -t args < <(reranker_build_args)
  if [[ "$BUILD_BACKEND" == "true" || "$BUILD_WORKER" == "true" ]]; then
    log "building medai-backend:$SHA_SHORT"
    docker build "${args[@]}" -t "medai-backend:$SHA_SHORT" -f "$SOURCE_DIR/backend/Dockerfile" "$SOURCE_DIR/backend"
    tag_latest medai-backend
    docker tag "medai-backend:$SHA_SHORT" "medai-worker:$SHA_SHORT"
    docker tag "medai-backend:$SHA_SHORT" "medai-kb-worker:$SHA_SHORT"
    docker tag "medai-backend:$SHA_SHORT" "medai-scheduler:$SHA_SHORT"
    docker tag "medai-backend:$SHA_SHORT" "medai-external-worker:$SHA_SHORT"
    docker tag "medai-backend:$SHA_SHORT" "medai-scheduled-worker:$SHA_SHORT"
    docker tag "medai-backend:$SHA_SHORT" "medai-sandbox-build-worker:$SHA_SHORT"
    tag_latest medai-worker
    tag_latest medai-kb-worker
    tag_latest medai-scheduler
    tag_latest medai-external-worker
    tag_latest medai-scheduled-worker
    tag_latest medai-sandbox-build-worker
  fi
}

build_frontend() {
  [[ "$BUILD_FRONTEND" == "true" ]] || return 0
  log "building medai-frontend:$SHA_SHORT"
  docker build -t "medai-frontend:$SHA_SHORT" \
    --build-arg NEXT_PUBLIC_API_BASE_URL=/api/v1 \
    --build-arg "NEXT_PUBLIC_DEFAULT_AGENT_COMPOSABLE_QFO_ENABLED=${NEXT_PUBLIC_DEFAULT_AGENT_COMPOSABLE_QFO_ENABLED:-false}" \
    --build-arg "NEXT_PUBLIC_DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED=${NEXT_PUBLIC_DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED:-false}" \
    --build-arg "NEXT_PUBLIC_MEDICAL_KB_DOCTOR_TEST_ENABLED=${NEXT_PUBLIC_MEDICAL_KB_DOCTOR_TEST_ENABLED:-false}" \
    -f "$SOURCE_DIR/frontend/Dockerfile" "$SOURCE_DIR/frontend"
  tag_latest medai-frontend
}

build_ocr() {
  [[ "$BUILD_OCR" == "true" ]] || return 0
  log "building medai-ocr-adapter:$SHA_SHORT"
  docker build -t "medai-ocr-adapter:$SHA_SHORT" -f "$SOURCE_DIR/ocr-adapter/Dockerfile" "$SOURCE_DIR/ocr-adapter"
  tag_latest medai-ocr-adapter
}

build_optional_infra() {
  if [[ "$BUILD_HMAC" == "true" && -f "$SOURCE_DIR/infra/hmac-proxy/Dockerfile" ]]; then
    log "building medai-hmac-proxy:$SHA_SHORT"
    docker build -t "medai-hmac-proxy:$SHA_SHORT" -f "$SOURCE_DIR/infra/hmac-proxy/Dockerfile" "$SOURCE_DIR/infra/hmac-proxy"
    tag_latest medai-hmac-proxy
  fi
  if [[ "$BUILD_NANOBOT" == "true" && -f "$SOURCE_DIR/infra/nanobot/Dockerfile" ]]; then
    log "building medai-nanobot:$SHA_SHORT"
    docker build -t "medai-nanobot:$SHA_SHORT" -f "$SOURCE_DIR/infra/nanobot/Dockerfile" "$SOURCE_DIR/infra/nanobot"
    tag_latest medai-nanobot
  fi
}

build_agent_runtime() {
  [[ "$BUILD_AGENT_RUNTIME" == "true" ]] || return 0
  log "building and validating medai-agent-runtime:$SHA_SHORT without network"
  NPM_CACHE_DIR="${NPM_CACHE_DIR:-$HOME/.npm}" \
    AGENT_RUNTIME_VALIDATION_REPORT_DIR="$DEPLOY_DIR/validation-artifacts/agent-runtime-phase6" \
    "$SOURCE_DIR/scripts/validate_agent_runtime_offline_delivery.sh" \
      --image-tag "medai-agent-runtime:$SHA_SHORT"
  tag_latest medai-agent-runtime
}

ensure_image_tag() {
  local image="$1"
  local fallback_image="${2:-}"
  local required="${3:-required}"
  local previous_tag="${4:-}"
  local -a candidates=()
  local candidate

  if docker image inspect "$image:$SHA_SHORT" >/dev/null 2>&1; then
    return 0
  fi

  [[ -n "$fallback_image" ]] && candidates+=("$fallback_image:$SHA_SHORT")
  [[ -n "$previous_tag" ]] && candidates+=("$image:$previous_tag")
  [[ -n "$fallback_image" && -n "$previous_tag" ]] && candidates+=("$fallback_image:$previous_tag")
  candidates+=("$image:latest")
  [[ -n "$fallback_image" ]] && candidates+=("$fallback_image:latest")

  for candidate in "${candidates[@]}"; do
    if docker image inspect "$candidate" >/dev/null 2>&1; then
      log "tagging $image:$SHA_SHORT from $candidate"
      docker tag "$candidate" "$image:$SHA_SHORT"
      tag_latest "$image"
      return 0
    fi
  done

  if [[ "$required" == "required" ]]; then
    die "missing image for $image:$SHA_SHORT and no fallback image was found"
  fi

  warn "missing optional image for $image:$SHA_SHORT; skipping tag"
}

ensure_target_image_tags() {
  local previous_tag
  previous_tag="$(read_deployed_image_tag || true)"
  previous_tag="${previous_tag:-latest}"

  log "ensuring target image tags exist"
  ensure_image_tag medai-backend "" required "$previous_tag"
  ensure_image_tag medai-frontend "" required "$previous_tag"
  ensure_image_tag medai-ocr-adapter "" required "$previous_tag"

  # Do not merely fill missing aliases: overwrite any stale, separately-built
  # worker tags so every service is guaranteed to use the same runtime image ID.
  local alias
  for alias in \
    medai-worker medai-kb-worker medai-scheduler medai-external-worker \
    medai-scheduled-worker medai-sandbox-build-worker; do
    docker tag "medai-backend:$SHA_SHORT" "$alias:$SHA_SHORT"
    tag_latest "$alias"
  done

  if service_enabled agent-runtime; then
    ensure_image_tag medai-agent-runtime "" required "$previous_tag"
  fi

  if service_enabled hmac-proxy; then
    ensure_image_tag medai-hmac-proxy "" required "$previous_tag"
  else
    ensure_image_tag medai-hmac-proxy "" optional "$previous_tag"
  fi

  if service_enabled nanobot; then
    ensure_image_tag medai-nanobot "" required "$previous_tag"
  else
    ensure_image_tag medai-nanobot "" optional "$previous_tag"
  fi
}

copy_deploy_files() {
  log "copying deploy files"
  cp "$SOURCE_DIR/docker-compose.prod.yml" "$DEPLOY_DIR/docker-compose.prod.yml"
  cp "$SOURCE_DIR/docker-compose.reranker-local.yml" "$RERANKER_MODEL_COMPOSE_FILE"
  if [[ -f "$SOURCE_DIR/.env.production.template" ]]; then
    cp "$SOURCE_DIR/.env.production.template" "$DEPLOY_DIR/.env.production.template"
  fi

  mkdir -p "$DEPLOY_DIR/scripts"
  find "$SOURCE_DIR/scripts" -maxdepth 1 -type f \( -name '*.sh' -o -name '*.py' \) -exec cp {} "$DEPLOY_DIR/scripts/" \;
  # scripts/lib/ (sourced libraries — find -maxdepth 1 skips them; must copy or deploy scripts fail)
  if [[ -d "$SOURCE_DIR/scripts/lib" ]]; then
    mkdir -p "$DEPLOY_DIR/scripts/lib"
    find "$SOURCE_DIR/scripts/lib" -maxdepth 1 -type f \( -name '*.sh' -o -name '*.py' \) \
      -exec cp {} "$DEPLOY_DIR/scripts/lib/" \;
  fi
  chmod +x "$DEPLOY_DIR/scripts/"*.sh 2>/dev/null || true

  if [[ -d "$SOURCE_DIR/infra/nginx" ]]; then
    mkdir -p "$DEPLOY_DIR/infra/nginx"
    cp -r "$SOURCE_DIR/infra/nginx/." "$DEPLOY_DIR/infra/nginx/"
  fi
}

generate_release_json() {
  log "writing RELEASE.json"
  local timestamp
  timestamp="$(git -C "$SOURCE_DIR" log -1 --format='%aI' "$SHA_FULL")"
  "$PYTHON_BIN" - "$DEPLOY_DIR/RELEASE.json" "$SHA_FULL" "$SHA_SHORT" "$BRANCH" "$timestamp" "$RERANKER_MODEL_REPO" "$RERANKER_MODEL_LOCAL_PATH" <<'PY'
import json
import sys
from datetime import datetime, timezone

output, sha, short, branch, timestamp, reranker_repo, reranker_path = sys.argv[1:]

release = {
    "version": 1,
    "sha": sha,
    "sha_short": short,
    "branch": branch,
    "timestamp": timestamp,
    "build_time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "image_tag": short,
    "images": {
        "built": [
            "medai-backend",
            "medai-frontend",
            "medai-ocr-adapter",
            "medai-hmac-proxy",
            "medai-nanobot",
        ],
        "retagged": {
            "medai-worker": "medai-backend",
            "medai-kb-worker": "medai-backend",
            "medai-scheduler": "medai-backend",
            "medai-external-worker": "medai-backend",
            "medai-scheduled-worker": "medai-backend",
            "medai-sandbox-build-worker": "medai-backend",
        },
        "infra": [
            "postgres:16-alpine",
            "redis:7-alpine",
            "qdrant/qdrant:v1.11.0",
            "nginx:1.27-alpine",
        ],
        "sandbox": ["skill-runtime:latest"],
    },
    "reranker": {
        "package": "FlagEmbedding==1.4.0",
        "transformers": "transformers==4.57.6",
        "model_repo": reranker_repo,
        "model_path": reranker_path,
        "llm_fallback_default": False,
    },
}

with open(output, "w", encoding="utf-8") as f:
    json.dump(release, f, ensure_ascii=False, indent=2)
    f.write("\n")
PY
}

record_release_state() {
  mkdir -p "$DEPLOY_DIR/.deploy"
  if [[ -f "$DEPLOY_DIR/.deploy/current_release.json" ]]; then
    cp "$DEPLOY_DIR/.deploy/current_release.json" "$DEPLOY_DIR/.deploy/previous_release.json"
  fi

  "$PYTHON_BIN" - "$DEPLOY_DIR/RELEASE.json" "$DEPLOY_DIR/.deploy/current_release.json" <<'PY'
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

release_file = Path(sys.argv[1])
target = Path(sys.argv[2])
payload = json.loads(release_file.read_text(encoding="utf-8"))
payload["deployed_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
payload["services"] = [
    "ocr-adapter",
    "backend",
    "frontend",
    "worker",
    "kb-worker",
    "external-worker",
    "nginx",
]
payload["features"] = {
    "FEATURE_CHAT": os.environ.get("FEATURE_CHAT", "false"),
    "FEATURE_SKILL_STUDIO": os.environ.get("FEATURE_SKILL_STUDIO", "false"),
    "FEATURE_MCP": os.environ.get("FEATURE_MCP", "false"),
    "FEATURE_SCHEDULER": os.environ.get("FEATURE_SCHEDULER", "false"),
    "ENABLE_SANDBOX_BUILD_WORKER": os.environ.get("ENABLE_SANDBOX_BUILD_WORKER", "false"),
}
target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
}

service_state() {
  local service="$1"
  local container_id
  container_id="$(compose ps -q "$service" 2>/dev/null || true)"
  if [[ -z "$container_id" ]]; then
    printf 'not_created\n'
    return 0
  fi
  docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container_id" 2>/dev/null || printf 'unknown\n'
}

wait_for_service() {
  local service="$1"
  local timeout="${2:-180}"
  local started_at="$SECONDS"
  local state
  while (( SECONDS - started_at < timeout )); do
    state="$(service_state "$service")"
    case "$service:$state" in
      postgres:healthy|redis:healthy|qdrant:healthy|ocr-adapter:healthy|backend:healthy|hmac-proxy:healthy)
        return 0 ;;
      *:running|*:healthy)
        case "$service" in
          postgres|redis|qdrant|ocr-adapter|backend|hmac-proxy) ;;
          *) return 0 ;;
        esac ;;
    esac
    sleep 2
  done
  die "service $service did not become ready; last state=$state"
}

run_backup_if_requested() {
  [[ "$RUN_BACKUP" == "true" ]] || return 0
  local current_tag
  current_tag="$("$PYTHON_BIN" - "$DEPLOY_DIR/RELEASE.json" <<'PY' || true
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
if path.exists():
    try:
        print(json.loads(path.read_text(encoding="utf-8")).get("image_tag", "latest"))
    except Exception:
        print("latest")
else:
    print("latest")
PY
)"
  current_tag="${current_tag:-latest}"
  log "running backup before fast deploy"
  (
    cd "$DEPLOY_DIR"
    IMAGE_TAG="$current_tag" IMAGE_PULL_POLICY=never "$DEPLOY_DIR/scripts/backup.sh"
  )
}

run_db_migrations() {
  [[ "$RUN_MIGRATIONS" == "true" ]] || return 0
  log "running database migrations"
  compose up -d postgres
  wait_for_service postgres 180
  compose run --rm --no-deps backend sh -lc "PYTHONPATH=/app alembic -c /app/alembic.ini upgrade head"
}

run_seed_import() {
  [[ -n "$SEED_PACKAGE_PATH" ]] || return 0
  [[ -f "$DEPLOY_DIR/scripts/import_seed.py" ]] || die "missing deploy script: $DEPLOY_DIR/scripts/import_seed.py"

  local force_arg=""
  [[ "$SEED_FORCE" == "true" ]] && force_arg=" --force"

  log "importing seed package: $SEED_PACKAGE_PATH"
  compose up -d postgres
  wait_for_service postgres 180
  compose run --rm --no-deps \
    --volume "$DEPLOY_DIR/scripts:/host-scripts:ro" \
    --volume "$SEED_PACKAGE_PATH:/tmp/seed-package.tar.gz:ro" \
    backend sh -lc "PYTHONPATH=/app python /host-scripts/import_seed.py --package /tmp/seed-package.tar.gz$force_arg"
}

run_sync_bundles() {
  [[ -n "$SYNC_BUNDLES_PATH" ]] || return 0
  [[ -x "$DEPLOY_DIR/scripts/sync-bundles.sh" ]] || die "missing deploy script: $DEPLOY_DIR/scripts/sync-bundles.sh"
  log "syncing skill bundles from: $SYNC_BUNDLES_PATH"
  "$DEPLOY_DIR/scripts/sync-bundles.sh" "$SYNC_BUNDLES_PATH"
}

run_kb_reindex() {
  [[ "$RUN_REINDEX_KB" == "true" ]] || return 0
  [[ -f "$DEPLOY_DIR/scripts/reindex_kb.py" ]] || die "missing deploy script: $DEPLOY_DIR/scripts/reindex_kb.py"

  local all_arg=""
  [[ "$REINDEX_KB_ALL" == "true" ]] && all_arg=" --all"

  log "enqueueing KB reindex jobs"
  compose up -d postgres redis kb-worker
  wait_for_service postgres 180
  wait_for_service redis 180
  wait_for_service kb-worker 180
  compose run --rm --no-deps \
    --volume "$DEPLOY_DIR/scripts:/host-scripts:ro" \
    backend sh -lc "PYTHONPATH=/app python /host-scripts/reindex_kb.py$all_arg"
}

run_bundle_validation() {
  if [[ -z "$SEED_PACKAGE_PATH" && -z "$SYNC_BUNDLES_PATH" ]]; then
    return 0
  fi
  if [[ -x "$DEPLOY_DIR/scripts/validate-bundles.sh" ]]; then
    log "validating skill bundle paths"
    "$DEPLOY_DIR/scripts/validate-bundles.sh"
  else
    warn "validate-bundles.sh not found; skipping bundle validation"
  fi
}

restart_services() {
  if ((${#RESTART_SERVICES[@]} == 0)); then
    log "no service restart required"
    return 0
  fi

  log "ensuring base services are up"
  compose up -d postgres redis qdrant
  wait_for_service postgres 180
  wait_for_service redis 180
  wait_for_service qdrant 180

  local service
  for service in ocr-adapter backend agent-runtime worker document-distillation-worker kb-worker external-worker scheduler scheduled-worker sandbox-build-worker frontend hmac-proxy nanobot nginx; do
    local should=false
    local candidate
    for candidate in "${RESTART_SERVICES[@]}"; do
      [[ "$candidate" == "$service" ]] && should=true
    done
    [[ "$should" == "true" ]] || continue
    if ! service_enabled "$service"; then
      warn "skip disabled service: $service"
      continue
    fi
    log "recreating $service"
    if [[ "$service" == "agent-runtime" ]]; then
      agent_runtime_bootstrap_schema
    fi
    compose up -d --force-recreate "$service"
    wait_for_service "$service" 180
    if [[ "$service" == "agent-runtime" ]]; then
      verify_agent_runtime_container_contract || die "Agent Runtime container contract failed"
      verify_agent_runtime_topology || die "Agent Runtime shared-netns/readiness failed"
    fi
  done
}

run_checks() {
  [[ "$RUN_CHECKS" == "true" ]] || return 0
  if [[ -x "$DEPLOY_DIR/scripts/post-deploy-check.sh" ]]; then
    log "running post-deploy checks"
    (
      cd "$DEPLOY_DIR"
      IMAGE_TAG="$SHA_SHORT" IMAGE_PULL_POLICY=never "$DEPLOY_DIR/scripts/post-deploy-check.sh"
    )
  else
    warn "post-deploy-check.sh not found; using /health only"
    curl -fsS http://127.0.0.1/health >/dev/null
  fi
}

print_plan() {
  log "plan:"
  log "  build skill-runtime=$BUILD_SKILL_RUNTIME backend=$BUILD_BACKEND worker=$BUILD_WORKER frontend=$BUILD_FRONTEND ocr=$BUILD_OCR hmac=$BUILD_HMAC nanobot=$BUILD_NANOBOT agent-runtime=$BUILD_AGENT_RUNTIME"
  log "  data migrate-db=$RUN_MIGRATIONS seed-package=${SEED_PACKAGE_PATH:-<none>} seed-force=$SEED_FORCE sync-bundles=${SYNC_BUNDLES_PATH:-<none>} reindex-kb=$RUN_REINDEX_KB reindex-all=$REINDEX_KB_ALL"
  if ((${#RESTART_SERVICES[@]} > 0)); then
    log "  restart services=${RESTART_SERVICES[*]}"
  else
    log "  restart services=<none>"
  fi
}

no_work_needed() {
  [[ "$SCOPE" == "auto" ]] || return 1
  ! data_ops_requested || return 1
  [[ "$CHANGED_FILES" == "" ]] || return 1
  [[ "$BUILD_SKILL_RUNTIME" == "false" ]] || return 1
  [[ "$BUILD_BACKEND" == "false" ]] || return 1
  [[ "$BUILD_WORKER" == "false" ]] || return 1
  [[ "$BUILD_FRONTEND" == "false" ]] || return 1
  [[ "$BUILD_OCR" == "false" ]] || return 1
  [[ "$BUILD_HMAC" == "false" ]] || return 1
  [[ "$BUILD_NANOBOT" == "false" ]] || return 1
  [[ "$BUILD_AGENT_RUNTIME" == "false" ]] || return 1
  ((${#RESTART_SERVICES[@]} == 0))
}

main() {
  check_prereqs
  normalize_data_paths
  update_source
  detect_changes
  derive_work_from_scope
  derive_data_work
  print_plan

  if no_work_needed; then
    log "target sha is already deployed; no build or restart needed"
    run_checks
    return 0
  fi

  run_backup_if_requested
  [[ "$BUILD_SKILL_RUNTIME" == "true" ]] && build_skill_runtime
  build_backend_and_worker
  build_frontend
  build_ocr
  build_optional_infra
  build_agent_runtime
  ensure_target_image_tags

  copy_deploy_files
  load_env
  validate_ocr_backend_env
  export IMAGE_TAG="$SHA_SHORT"
  run_db_migrations
  run_seed_import
  run_sync_bundles
  generate_release_json
  restart_services
  record_release_state
  run_kb_reindex
  run_bundle_validation
  run_checks
  log "fast deploy complete: $SHA_SHORT"
}

main "$@"
