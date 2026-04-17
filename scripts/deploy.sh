#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE_BASE="$ROOT_DIR/docker-compose.prod.yml"
COMPOSE_FILE="$COMPOSE_FILE_BASE"
ENV_FILE="$ROOT_DIR/.env.production"
STATE_DIR="$ROOT_DIR/.deploy"
LAST_RELEASE_FILE="$STATE_DIR/last_successful_release.json"
PREVIOUS_RELEASE_FILE="$STATE_DIR/previous_release.json"
BACKUP_TRACK_FILE="$STATE_DIR/last_backup_path.txt"
COMPOSE_FILE_TMP=""

log() {
  printf '[deploy] %s\n' "$*"
}

warn() {
  printf '[deploy][warn] %s\n' "$*" >&2
}

die() {
  printf '[deploy][error] %s\n' "$*" >&2
  exit 1
}

cleanup() {
  if [[ -n "${COMPOSE_FILE_TMP:-}" && -f "$COMPOSE_FILE_TMP" ]]; then
    rm -f "$COMPOSE_FILE_TMP"
  fi
}

trap cleanup EXIT

compose() {
  (
    cd "$ROOT_DIR"
    docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" "$@"
  )
}

env_true() {
  case "${1:-}" in
    1|true|TRUE|True|yes|YES|on|ON) return 0 ;;
    *) return 1 ;;
  esac
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || die "缺少必需命令: $1"
}

load_env() {
  [[ -f "$ENV_FILE" ]] || die "未找到 $ENV_FILE，请先从 .env.production.template 复制生成"
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a

  export IMAGE_TAG="${IMAGE_TAG:-latest}"
  export OFFLINE_DEPLOY_MODE="${OFFLINE_DEPLOY_MODE:-false}"
  if env_true "${OFFLINE_DEPLOY_MODE:-false}"; then
    export IMAGE_PULL_POLICY="${IMAGE_PULL_POLICY:-never}"
  else
    export IMAGE_PULL_POLICY="${IMAGE_PULL_POLICY:-missing}"
  fi
  if [[ -z "${SANDBOX_HOST_STORAGE_ROOT:-}" ]]; then
    export SANDBOX_HOST_STORAGE_ROOT="$ROOT_DIR/storage"
  fi
}

prepare_compose_file() {
  COMPOSE_FILE="$COMPOSE_FILE_BASE"
  if ! env_true "${OFFLINE_DEPLOY_MODE:-false}"; then
    return 0
  fi

  COMPOSE_FILE_TMP="$(mktemp "${TMPDIR:-/tmp}/medai-compose-offline.XXXXXX.yml")"
  python3 - "$COMPOSE_FILE_BASE" "$COMPOSE_FILE_TMP" <<'PY'
from pathlib import Path
import re
import sys

source = Path(sys.argv[1]).read_text(encoding="utf-8").splitlines(keepends=True)
target = Path(sys.argv[2])
out = []
skipping = False

for line in source:
    if skipping:
        stripped = line.strip()
        indent = len(line) - len(line.lstrip(" "))
        if stripped and indent <= 4:
            skipping = False
        else:
            continue

    if re.match(r"^ {4}build:\s*$", line):
        skipping = True
        continue

    out.append(line)

target.write_text("".join(out), encoding="utf-8")
PY
  COMPOSE_FILE="$COMPOSE_FILE_TMP"
  log "离线模式启用，已跳过 build 段"
}

current_git_sha() {
  git -C "$ROOT_DIR" rev-parse HEAD
}

current_git_branch() {
  git -C "$ROOT_DIR" rev-parse --abbrev-ref HEAD
}

check_python_version() {
  python3 - <<'PY'
import sys
raise SystemExit(0 if sys.version_info >= (3, 9) else 1)
PY
}

check_prereqs() {
  [[ "$(uname -s)" == "Linux" ]] || die "部署脚本仅支持 Linux 宿主机"
  require_command docker
  require_command git
  require_command python3
  require_command curl
  require_command gzip
  require_command tar
  docker compose version >/dev/null 2>&1 || die "需要 Docker Compose V2"
  check_python_version || die "需要 Python 3.9+"

  local available_kb
  available_kb="$(df -Pk "$ROOT_DIR" | awk 'NR==2 {print $4}')"
  [[ -n "$available_kb" ]] || die "无法检测磁盘剩余空间"
  if (( available_kb < 52428800 )); then
    die "磁盘可用空间不足 50GB"
  fi
}

validate_required_env() {
  local required_vars=(
    DOMAIN_NAME
    JWT_SECRET
    INITIAL_ADMIN_PASSWORD
    POSTGRES_PASSWORD
    REDIS_PASSWORD
    LLM_API_BASE
    LLM_API_KEY
    LLM_MODEL_NAME
    EMBEDDING_API_BASE
    EMBEDDING_API_KEY
    EMBEDDING_MODEL_NAME
    EMBEDDING_DIM
  )
  local name
  for name in "${required_vars[@]}"; do
    [[ -n "${!name:-}" ]] || die "环境变量 $name 不能为空"
  done

  [[ "${AUTH_DEBUG_MODE:-false}" == "false" ]] || die "AUTH_DEBUG_MODE 必须为 false"
  [[ "${LLM_MOCK_MODE:-false}" == "false" ]] || die "LLM_MOCK_MODE 必须为 false"
  [[ "${SANDBOX_BACKEND:-docker}" == "docker" ]] || die "SANDBOX_BACKEND 必须固定为 docker"

  if env_true "${FEATURE_SKILL_STUDIO:-false}" || env_true "${FEATURE_MCP:-false}"; then
    [[ -n "${MCP_HMAC_SECRET:-}" ]] || die "启用 Skill Studio 或 MCP 时，MCP_HMAC_SECRET 不能为空"
  fi
}

ensure_directories() {
  mkdir -p \
    "$ROOT_DIR/storage/uploads" \
    "$ROOT_DIR/storage/parsed" \
    "$ROOT_DIR/storage/reports" \
    "$ROOT_DIR/storage/sandbox_staged" \
    "$ROOT_DIR/infra/postgres" \
    "$ROOT_DIR/infra/redis" \
    "$ROOT_DIR/infra/qdrant" \
    "$ROOT_DIR/backups" \
    "$STATE_DIR"
}

service_enabled() {
  case "$1" in
    scheduler|scheduled-worker)
      env_true "${FEATURE_SCHEDULER:-false}"
      ;;
    hmac-proxy|nanobot)
      env_true "${FEATURE_MCP:-false}"
      ;;
    sandbox-build-worker)
      env_true "${ENABLE_SANDBOX_BUILD_WORKER:-false}"
      ;;
    *)
      return 0
      ;;
  esac
}

buildable_services() {
  local services=(backend frontend worker kb-worker)
  if env_true "${FEATURE_SCHEDULER:-false}"; then
    services+=(scheduler scheduled-worker)
  fi
  if env_true "${FEATURE_MCP:-false}"; then
    services+=(hmac-proxy nanobot)
  fi
  if env_true "${ENABLE_SANDBOX_BUILD_WORKER:-false}"; then
    services+=(sandbox-build-worker)
  fi
  printf '%s\n' "${services[@]}"
}

runtime_services() {
  local services=(frontend worker kb-worker)
  if env_true "${FEATURE_SCHEDULER:-false}"; then
    services+=(scheduler scheduled-worker)
  fi
  if env_true "${FEATURE_MCP:-false}"; then
    services+=(hmac-proxy nanobot)
  fi
  if env_true "${ENABLE_SANDBOX_BUILD_WORKER:-false}"; then
    services+=(sandbox-build-worker)
  fi
  printf '%s\n' "${services[@]}"
}

application_layer_services() {
  local services=(backend frontend worker kb-worker nginx)
  if env_true "${FEATURE_SCHEDULER:-false}"; then
    services+=(scheduler scheduled-worker)
  fi
  if env_true "${FEATURE_MCP:-false}"; then
    services+=(hmac-proxy nanobot)
  fi
  if env_true "${ENABLE_SANDBOX_BUILD_WORKER:-false}"; then
    services+=(sandbox-build-worker)
  fi
  printf '%s\n' "${services[@]}"
}

image_ref_for_service() {
  local service="$1"
  local tag="$2"
  case "$service" in
    backend) printf 'medai-backend:%s\n' "$tag" ;;
    frontend) printf 'medai-frontend:%s\n' "$tag" ;;
    worker) printf 'medai-worker:%s\n' "$tag" ;;
    kb-worker) printf 'medai-kb-worker:%s\n' "$tag" ;;
    scheduler) printf 'medai-scheduler:%s\n' "$tag" ;;
    scheduled-worker) printf 'medai-scheduled-worker:%s\n' "$tag" ;;
    sandbox-build-worker) printf 'medai-sandbox-build-worker:%s\n' "$tag" ;;
    hmac-proxy) printf 'medai-hmac-proxy:%s\n' "$tag" ;;
    nanobot) printf 'medai-nanobot:%s\n' "$tag" ;;
    *) die "未知服务镜像映射: $service" ;;
  esac
}

tag_active_images() {
  local source_tag="$1"
  local target_tag="$2"
  local service source_ref target_ref
  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    source_ref="$(image_ref_for_service "$service" "$source_tag")"
    target_ref="$(image_ref_for_service "$service" "$target_tag")"
    docker image tag "$source_ref" "$target_ref"
  done < <(buildable_services)
}

images_exist_for_tag() {
  local tag="$1"
  local service ref
  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    ref="$(image_ref_for_service "$service" "$tag")"
    if ! docker image inspect "$ref" >/dev/null 2>&1; then
      return 1
    fi
  done < <(buildable_services)
}

wait_for_service_state() {
  local service="$1"
  local timeout="${2:-180}"
  local started_at="$SECONDS"
  local container_id status

  while (( SECONDS - started_at < timeout )); do
    container_id="$(compose ps -q "$service" 2>/dev/null || true)"
    if [[ -n "$container_id" ]]; then
      status="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container_id" 2>/dev/null || true)"
      case "$status" in
        healthy|running)
          return 0
          ;;
        unhealthy|exited|dead)
          warn "服务 $service 当前状态: $status"
          ;;
      esac
    fi
    sleep 2
  done

  die "等待服务 $service 就绪超时"
}

wait_for_backend_http() {
  local timeout="${1:-180}"
  local started_at="$SECONDS"
  while (( SECONDS - started_at < timeout )); do
    if compose exec -T backend python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)" >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  die "backend /health 检查超时"
}

ensure_skill_runtime_image() {
  if docker image inspect skill-runtime:latest >/dev/null 2>&1; then
    return 0
  fi

  if env_true "${OFFLINE_DEPLOY_MODE:-false}"; then
    die "离线模式缺少本地镜像 skill-runtime:latest，请先在有网机器构建并导入"
  fi

  log "未找到 skill-runtime:latest，开始自动构建"
  "$ROOT_DIR/scripts/build-skill-runtime.sh"
}

prepare_docker_cli_for_build() {
  local dest="$ROOT_DIR/backend/docker-cli-bin"
  local host_docker
  host_docker="$(command -v docker 2>/dev/null || true)"
  if [[ -z "$host_docker" ]]; then
    die "宿主机未安装 Docker CLI"
  fi
  cp "$host_docker" "$dest"
  log "已复制 Docker CLI 到构建上下文: $dest"
}

build_active_services() {
  if env_true "${OFFLINE_DEPLOY_MODE:-false}"; then
    log "离线模式：跳过业务镜像构建，直接使用本地现成镜像"
    return 0
  fi

  prepare_docker_cli_for_build

  local services=()
  local service
  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    services+=("$service")
  done < <(buildable_services)

  log "构建镜像: ${services[*]}"
  compose build "${services[@]}"
}

required_image_refs() {
  local service

  printf '%s\n' \
    "postgres:16-alpine" \
    "redis:7-alpine" \
    "qdrant/qdrant:v1.11.0" \
    "nginx:1.27-alpine" \
    "skill-runtime:latest"

  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    if [[ "$service" == "nginx" ]]; then
      continue
    fi
    image_ref_for_service "$service" "${IMAGE_TAG:-latest}"
  done < <(application_layer_services)
}

ensure_required_images_available() {
  local ref
  local missing=()
  while IFS= read -r ref; do
    [[ -n "$ref" ]] || continue
    if ! docker image inspect "$ref" >/dev/null 2>&1; then
      missing+=("$ref")
    fi
  done < <(required_image_refs)

  if ((${#missing[@]} > 0)); then
    die "离线模式缺少本地镜像: ${missing[*]}"
  fi
}

stop_optional_services_if_disabled() {
  local service
  for service in scheduler scheduled-worker hmac-proxy nanobot sandbox-build-worker; do
    if ! service_enabled "$service"; then
      compose stop "$service" >/dev/null 2>&1 || true
    fi
  done
}

stop_application_layer() {
  local services=()
  local service
  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    services+=("$service")
  done < <(application_layer_services)

  compose stop "${services[@]}" >/dev/null 2>&1 || true
}

start_stack() {
  local service
  local services=()

  log "启动基础服务: postgres redis qdrant"
  compose up -d postgres redis qdrant
  wait_for_service_state postgres 180
  wait_for_service_state redis 180
  wait_for_service_state qdrant 180

  log "启动 backend"
  compose up -d backend
  wait_for_service_state backend 180
  wait_for_backend_http 180

  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    services+=("$service")
  done < <(runtime_services)

  if ((${#services[@]} > 0)); then
    log "启动应用层服务: ${services[*]}"
    compose up -d "${services[@]}"
  fi

  log "启动 nginx"
  compose up -d nginx
}

reload_nginx_if_running() {
  local container_id
  container_id="$(compose ps -q nginx 2>/dev/null || true)"
  if [[ -n "$container_id" ]]; then
    compose exec -T nginx nginx -s reload >/dev/null 2>&1 || true
  fi
}

run_acceptance_gates() {
  local base_url="http://127.0.0.1"
  local username="${INITIAL_ADMIN_USERNAME:-admin}"
  local password="${INITIAL_ADMIN_PASSWORD:-}"
  local login_payload login_output

  log "执行自动验收: /health"
  curl -fsS "$base_url/health" >/dev/null

  log "执行自动验收: /api/v1/features"
  curl -fsS "$base_url/api/v1/features" >/dev/null

  log "执行自动验收: admin 登录"
  login_payload="$(python3 - "$username" "$password" <<'PY'
import json
import sys
print(json.dumps({"username": sys.argv[1], "password": sys.argv[2]}))
PY
)"
  login_output="$(mktemp)"
  curl -fsS \
    -H 'Content-Type: application/json' \
    -d "$login_payload" \
    "$base_url/api/v1/auth/login" >"$login_output"
  python3 - "$login_output" <<'PY'
import json
import sys
payload = json.load(open(sys.argv[1], encoding="utf-8"))
if not payload.get("success") or not payload.get("data", {}).get("token"):
    raise SystemExit(1)
PY
  rm -f "$login_output"

  log "执行自动验收: 前端首页"
  curl -fsS "$base_url/" >/dev/null

  log "执行自动验收: skill-runtime 镜像"
  docker image inspect skill-runtime:latest >/dev/null
}

record_release_state() {
  local target_file="$1"
  local backup_dir="${2:-}"
  local sha branch services_csv features_csv
  local -a services=()
  local service

  sha="$(current_git_sha)"
  branch="$(current_git_branch)"
  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    services+=("$service")
  done < <(application_layer_services)

  services_csv="$(IFS=,; printf '%s' "${services[*]}")"
  features_csv="FEATURE_CHAT=${FEATURE_CHAT:-false},FEATURE_SKILL_STUDIO=${FEATURE_SKILL_STUDIO:-false},FEATURE_MCP=${FEATURE_MCP:-false},FEATURE_SCHEDULER=${FEATURE_SCHEDULER:-false},ENABLE_SANDBOX_BUILD_WORKER=${ENABLE_SANDBOX_BUILD_WORKER:-false}"

  python3 - "$target_file" "$sha" "$branch" "$services_csv" "$features_csv" "$backup_dir" "${IMAGE_TAG:-latest}" <<'PY'
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

target = Path(sys.argv[1])
services = [s for s in sys.argv[4].split(",") if s]
features = {}
for item in sys.argv[5].split(","):
    if not item:
        continue
    key, value = item.split("=", 1)
    features[key] = value

payload = {
    "captured_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "git_sha": sys.argv[2],
    "git_branch": sys.argv[3],
    "services": services,
    "features": features,
    "backup_dir": sys.argv[6] or None,
    "image_tag": sys.argv[7],
}
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
}

copy_last_release_to_previous() {
  local backup_dir="$1"
  if [[ -f "$LAST_RELEASE_FILE" ]]; then
    python3 - "$LAST_RELEASE_FILE" "$PREVIOUS_RELEASE_FILE" "$backup_dir" <<'PY'
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

source = Path(sys.argv[1])
target = Path(sys.argv[2])
backup_dir = sys.argv[3]
payload = json.loads(source.read_text(encoding="utf-8"))
payload["backup_dir"] = backup_dir or payload.get("backup_dir")
payload["captured_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
  else
    record_release_state "$PREVIOUS_RELEASE_FILE" "$backup_dir"
  fi
}

latest_backup_dir() {
  if [[ -f "$BACKUP_TRACK_FILE" ]]; then
    cat "$BACKUP_TRACK_FILE"
    return 0
  fi
  find "$ROOT_DIR/backups" -mindepth 1 -maxdepth 1 -type d | sort | tail -n 1
}

print_release_summary() {
  local label="$1"
  local file="$2"
  if [[ ! -f "$file" ]]; then
    printf '%s: -\n' "$label"
    return 0
  fi
  python3 - "$file" "$label" <<'PY'
import json
import sys
payload = json.load(open(sys.argv[1], encoding="utf-8"))
print(f"{sys.argv[2]}: {payload.get('git_sha', '-')[:12]} ({payload.get('captured_at', '-')})")
PY
}

print_container_states() {
  local service container_id status
  printf 'containers:\n'
  for service in postgres redis qdrant backend frontend worker kb-worker scheduler scheduled-worker sandbox-build-worker hmac-proxy nanobot nginx; do
    container_id="$(compose ps -q "$service" 2>/dev/null || true)"
    if [[ -z "$container_id" ]]; then
      printf '  %-20s %s\n' "$service" "not_created"
      continue
    fi
    status="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container_id" 2>/dev/null || true)"
    [[ -n "$status" ]] || status="unknown"
    printf '  %-20s %s\n' "$service" "$status"
  done
}

cmd_deploy() {
  check_prereqs
  load_env
  validate_required_env
  prepare_compose_file
  ensure_directories
  ensure_skill_runtime_image
  if env_true "${OFFLINE_DEPLOY_MODE:-false}"; then
    ensure_required_images_available
  fi

  build_active_services
  if images_exist_for_tag "${IMAGE_TAG:-latest}"; then
    tag_active_images "${IMAGE_TAG:-latest}" "$(current_git_sha)"
  fi

  stop_optional_services_if_disabled
  start_stack
  run_acceptance_gates
  record_release_state "$LAST_RELEASE_FILE"
  log "部署完成"
}

cmd_update() {
  check_prereqs
  load_env
  validate_required_env
  prepare_compose_file
  ensure_directories

  "$ROOT_DIR/scripts/backup.sh"
  local backup_dir
  backup_dir="$(latest_backup_dir)"
  [[ -n "$backup_dir" ]] || die "update 前备份失败，未找到备份目录"
  copy_last_release_to_previous "$backup_dir"

  log "拉取最新代码"
  git -C "$ROOT_DIR" pull --ff-only

  load_env
  validate_required_env
  prepare_compose_file
  ensure_skill_runtime_image
  if env_true "${OFFLINE_DEPLOY_MODE:-false}"; then
    ensure_required_images_available
  fi

  build_active_services
  if images_exist_for_tag "${IMAGE_TAG:-latest}"; then
    tag_active_images "${IMAGE_TAG:-latest}" "$(current_git_sha)"
  fi

  stop_application_layer
  stop_optional_services_if_disabled
  start_stack
  reload_nginx_if_running
  run_acceptance_gates
  record_release_state "$LAST_RELEASE_FILE"
  log "更新完成"
}

cmd_rollback() {
  check_prereqs
  load_env
  validate_required_env
  prepare_compose_file
  ensure_directories

  [[ -f "$PREVIOUS_RELEASE_FILE" ]] || die "未找到 $PREVIOUS_RELEASE_FILE，无法回滚"

  local previous_sha backup_dir
  previous_sha="$(python3 - "$PREVIOUS_RELEASE_FILE" <<'PY'
import json, sys
payload = json.load(open(sys.argv[1], encoding="utf-8"))
print(payload.get("git_sha", ""))
PY
)"
  backup_dir="$(python3 - "$PREVIOUS_RELEASE_FILE" <<'PY'
import json, sys
payload = json.load(open(sys.argv[1], encoding="utf-8"))
print(payload.get("backup_dir", "") or "")
PY
)"
  [[ -n "$previous_sha" ]] || die "previous_release 中缺少 git_sha"
  [[ -n "$backup_dir" && -d "$backup_dir" ]] || die "previous_release 中缺少可用备份目录"

  if images_exist_for_tag "$previous_sha"; then
    export IMAGE_TAG="$previous_sha"
  else
    if env_true "${OFFLINE_DEPLOY_MODE:-false}"; then
      die "离线模式缺少 $previous_sha 对应镜像，无法自动重建，请先导入该 tag 镜像"
    fi
    warn "本地缺少 $previous_sha 对应镜像，开始基于 git SHA 重建"
    git -C "$ROOT_DIR" fetch --all --tags --prune
    git -C "$ROOT_DIR" checkout --detach "$previous_sha"
    load_env
    validate_required_env
    ensure_skill_runtime_image
    export IMAGE_TAG="$previous_sha"
    build_active_services
  fi

  "$ROOT_DIR/scripts/restore.sh" "$backup_dir"
  cp "$PREVIOUS_RELEASE_FILE" "$LAST_RELEASE_FILE"
  log "回滚完成"
}

cmd_status() {
  mkdir -p "$STATE_DIR"
  if [[ -f "$ENV_FILE" ]]; then
    load_env
    prepare_compose_file
  fi

  printf 'current_git: %s\n' "$(git -C "$ROOT_DIR" rev-parse --short HEAD 2>/dev/null || echo '-')"
  print_release_summary "current_release" "$LAST_RELEASE_FILE"
  print_release_summary "previous_release" "$PREVIOUS_RELEASE_FILE"

  local latest_backup
  latest_backup="$(latest_backup_dir 2>/dev/null || true)"
  printf 'latest_backup: %s\n' "${latest_backup:--}"
  printf 'sandbox_backend: %s\n' "${SANDBOX_BACKEND:-docker}"
  printf 'offline_deploy_mode: %s\n' "${OFFLINE_DEPLOY_MODE:-false}"
  printf 'image_tag: %s\n' "${IMAGE_TAG:-latest}"
  printf 'image_pull_policy: %s\n' "${IMAGE_PULL_POLICY:-missing}"
  printf 'feature_chat: %s\n' "${FEATURE_CHAT:-false}"
  printf 'feature_skill_studio: %s\n' "${FEATURE_SKILL_STUDIO:-false}"
  printf 'feature_mcp: %s\n' "${FEATURE_MCP:-false}"
  printf 'feature_scheduler: %s\n' "${FEATURE_SCHEDULER:-false}"
  printf 'enable_sandbox_build_worker: %s\n' "${ENABLE_SANDBOX_BUILD_WORKER:-false}"
  print_container_states
}

usage() {
  cat <<'EOF'
Usage:
  ./scripts/deploy.sh deploy
  ./scripts/deploy.sh update
  ./scripts/deploy.sh rollback
  ./scripts/deploy.sh status
EOF
}

main() {
  local command="${1:-}"
  case "$command" in
    deploy) cmd_deploy ;;
    update) cmd_update ;;
    rollback) cmd_rollback ;;
    status) cmd_status ;;
    *) usage; exit 1 ;;
  esac
}

main "$@"
