#!/usr/bin/env bash
# MedAI OS 生产部署脚本（离线模式）
#
# 使用方式:
#   ./scripts/deploy.sh install <release-package.tar.gz>   # 首次部署
#   ./scripts/deploy.sh update  <release-package.tar.gz>   # 升级
#   ./scripts/deploy.sh rollback                            # 回滚到上一版本
#   ./scripts/deploy.sh status                              # 查看状态
#
# 所有镜像从发布包离线加载，不需要 git、pip、npm 或外网访问。
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/docker-compose.prod.yml"
ENV_FILE="$ROOT_DIR/.env.production"
STATE_DIR="$ROOT_DIR/.deploy"
CURRENT_RELEASE_FILE="$STATE_DIR/current_release.json"
PREVIOUS_RELEASE_FILE="$STATE_DIR/previous_release.json"
BACKUP_TRACK_FILE="$STATE_DIR/last_backup_path.txt"
EXTRACT_DIR=""

# ──────────────────────────────────────────
# 通用工具
# ──────────────────────────────────────────

log() { printf '[deploy] %s\n' "$*" >&2; }
warn() { printf '[deploy][warn] %s\n' "$*" >&2; }
die() { printf '[deploy][error] %s\n' "$*" >&2; exit 1; }

cleanup() {
  if [[ -n "${EXTRACT_DIR:-}" && -d "${EXTRACT_DIR:-}" ]]; then
    rm -rf "$EXTRACT_DIR"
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

check_python_version() {
  python3 - <<'PY'
import sys
raise SystemExit(0 if sys.version_info >= (3, 9) else 1)
PY
}

# ──────────────────────────────────────────
# 前置检查
# ──────────────────────────────────────────

check_prereqs() {
  [[ "$(uname -s)" == "Linux" ]] || die "部署脚本仅支持 Linux 宿主机"
  require_command docker
  require_command python3
  require_command curl
  require_command tar
  docker compose version >/dev/null 2>&1 || die "需要 Docker Compose V2"
  check_python_version || die "需要 Python 3.9+"

  local available_kb
  available_kb="$(df -Pk "$ROOT_DIR" | awk 'NR==2 {print $4}')"
  [[ -n "$available_kb" ]] || die "无法检测磁盘剩余空间"
  if (( available_kb < 10485760 )); then
    die "磁盘可用空间不足 10GB"
  fi
}

# ──────────────────────────────────────────
# 环境变量
# ──────────────────────────────────────────

load_env() {
  [[ -f "$ENV_FILE" ]] || die "未找到 $ENV_FILE，请先从 .env.production.template 复制并编辑"
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a

  # IMAGE_TAG 从 RELEASE.json 自动设置，不依赖 .env.production
  export IMAGE_TAG="${IMAGE_TAG:-latest}"
  export IMAGE_PULL_POLICY=never

  # Storage 2A: 用户数据由具名卷 storage_data 承载，绑定到主机
  # STORAGE_HOST_PATH（默认 /var/yxdp2/storage）。这避免了
  # `git clean -fdx` 类操作能触达 storage/uploads（参考 2026-04-18 incident）。
  export STORAGE_HOST_PATH="${STORAGE_HOST_PATH:-/var/yxdp2/storage}"
  if [[ -z "${SANDBOX_HOST_STORAGE_ROOT:-}" ]]; then
    export SANDBOX_HOST_STORAGE_ROOT="$STORAGE_HOST_PATH"
  fi
}

# 校验 STORAGE_HOST_PATH 已存在并由当前用户可写。容器以非 root UID 运行，
# 若目录由 docker compose up 自动创建会落到 root，导致 backend 写失败。
ensure_storage_host_path() {
  local path="$STORAGE_HOST_PATH"
  if [[ ! -d "$path" ]]; then
    die "STORAGE_HOST_PATH 目录不存在: $path
请在生产主机上先创建并赋权（容器以 UID 1000 运行，按实际 backend 镜像用户调整）：
  sudo mkdir -p '$path'
  sudo chown -R 1000:1000 '$path'
然后确认 .env.production 中 STORAGE_HOST_PATH=$path（或留空使用默认值）。"
  fi
  if [[ ! -w "$path" ]]; then
    warn "STORAGE_HOST_PATH 在当前 shell 下不可写: $path（容器用户可能仍可写，继续）"
  fi
  # 子目录若已被 backend 容器初始化过则保留；首次安装时确保存在
  mkdir -p \
    "$path/uploads" \
    "$path/parsed" \
    "$path/reports" \
    "$path/sandbox_staged" 2>/dev/null || true
}

load_image_tag_from_release() {
  local release_file="$1"
  if [[ -f "$release_file" ]]; then
    local tag
    tag="$(python3 - "$release_file" <<'PY'
import json, sys
payload = json.load(open(sys.argv[1], encoding="utf-8"))
print(payload.get("image_tag", "latest"))
PY
)"
    export IMAGE_TAG="$tag"
    log "IMAGE_TAG=$tag（来自 RELEASE.json）"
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

  # SETTINGS_ENCRYPTION_KEY: 非 mock 模式下 backend preflight 强制要求。
  # 必须 base64 编码且解码后恰好 32 字节，否则 backend 启动会 exit(78)。
  if [[ "${LLM_MOCK_MODE:-false}" == "false" ]]; then
    [[ -n "${SETTINGS_ENCRYPTION_KEY:-}" ]] || \
      die "SETTINGS_ENCRYPTION_KEY 不能为空（非 mock 模式必填）。生成方式：openssl rand -base64 32"
    python3 - "$SETTINGS_ENCRYPTION_KEY" <<'PY' || die "SETTINGS_ENCRYPTION_KEY 格式错误：必须 base64 编码且解码后正好 32 字节"
import base64, sys
try:
    raw = base64.b64decode(sys.argv[1], validate=True)
except Exception:
    raise SystemExit(1)
sys.exit(0 if len(raw) == 32 else 1)
PY
  fi

  # MODEL_REGISTRY_ENABLED: 三态枚举校验，避免拼写错误导致 backend silent fallback
  case "${MODEL_REGISTRY_ENABLED:-false}" in
    false|shadow|true) ;;
    *) die "MODEL_REGISTRY_ENABLED 取值非法（允许 false / shadow / true）：${MODEL_REGISTRY_ENABLED}" ;;
  esac

  if env_true "${FEATURE_SKILL_STUDIO:-false}" || env_true "${FEATURE_MCP:-false}"; then
    [[ -n "${MCP_HMAC_SECRET:-}" ]] || die "启用 Skill Studio 或 MCP 时，MCP_HMAC_SECRET 不能为空"
  fi
}

ensure_directories() {
  # storage/* 不再放在 repo 树下：由具名卷 storage_data → STORAGE_HOST_PATH 承载
  mkdir -p \
    "$ROOT_DIR/infra/postgres" \
    "$ROOT_DIR/infra/redis" \
    "$ROOT_DIR/infra/qdrant" \
    "$ROOT_DIR/backups" \
    "$STATE_DIR"
  ensure_storage_host_path
}

# ──────────────────────────────────────────
# 发布包操作
# ──────────────────────────────────────────

extract_package() {
  local tar_gz="$1"
  [[ -f "$tar_gz" ]] || die "发布包不存在: $tar_gz"

  EXTRACT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/medai-deploy.XXXXXX")"
  log "解压发布包: $tar_gz"
  tar -xzf "$tar_gz" -C "$EXTRACT_DIR"

  # 找到解压后的目录（medai-release-<sha>/）
  local pkg_dir
  pkg_dir="$(find "$EXTRACT_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
  [[ -n "$pkg_dir" && -f "$pkg_dir/RELEASE.json" ]] || die "发布包格式无效：缺少 RELEASE.json"
  [[ -f "$pkg_dir/images.tar" ]] || die "发布包格式无效：缺少 images.tar"
  [[ -f "$pkg_dir/docker-compose.prod.yml" ]] || die "发布包格式无效：缺少 docker-compose.prod.yml"

  printf '%s\n' "$pkg_dir"
}

install_files() {
  local pkg_dir="$1"
  local first_install="${2:-false}"

  log "安装部署文件"

  # 始终覆盖
  cp "$pkg_dir/docker-compose.prod.yml" "$ROOT_DIR/docker-compose.prod.yml"
  cp "$pkg_dir/RELEASE.json" "$ROOT_DIR/RELEASE.json"
  cp -r "$pkg_dir/scripts/"* "$ROOT_DIR/scripts/"
  chmod +x "$ROOT_DIR/scripts/"*.sh

  # nginx config 始终覆盖
  mkdir -p "$ROOT_DIR/infra/nginx/conf.d"
  if [[ -d "$pkg_dir/infra/nginx" ]]; then
    cp -r "$pkg_dir/infra/nginx/"* "$ROOT_DIR/infra/nginx/"
  fi

  # nanobot config 仅首次安装时复制（不覆盖已有配置）
  if [[ "$first_install" == "true" && -d "$pkg_dir/infra/nanobot/config" ]]; then
    mkdir -p "$ROOT_DIR/infra/nanobot/config"
    cp -rn "$pkg_dir/infra/nanobot/config/"* "$ROOT_DIR/infra/nanobot/config/" 2>/dev/null || true
  fi

  # env template 始终更新
  if [[ -f "$pkg_dir/.env.production.template" ]]; then
    cp "$pkg_dir/.env.production.template" "$ROOT_DIR/.env.production.template"
  fi

  # 首次安装：如果 .env.production 不存在，从 template 复制
  if [[ "$first_install" == "true" && ! -f "$ENV_FILE" ]]; then
    if [[ -f "$ROOT_DIR/.env.production.template" ]]; then
      cp "$ROOT_DIR/.env.production.template" "$ENV_FILE"
      warn "已从 template 创建 $ENV_FILE，请编辑填写必需配置后重新运行"
      die "请先编辑 $ENV_FILE"
    fi
  fi
}

load_images() {
  local pkg_dir="$1"
  local images_tar="$pkg_dir/images.tar"

  log "导入 Docker 镜像（这可能需要几分钟）"
  docker load -i "$images_tar"

  # 验证关键镜像存在
  local tag="${IMAGE_TAG:-latest}"
  local required_images=(
    "medai-backend:$tag"
    "medai-worker:$tag"
    "medai-frontend:$tag"
    "postgres:16-alpine"
    "redis:7-alpine"
    "qdrant/qdrant:v1.11.0"
    "nginx:1.27-alpine"
    "skill-runtime:latest"
  )
  local img missing=()
  for img in "${required_images[@]}"; do
    if ! docker image inspect "$img" >/dev/null 2>&1; then
      missing+=("$img")
    fi
  done
  if ((${#missing[@]} > 0)); then
    die "发布包缺少关键镜像: ${missing[*]}"
  fi
  log "镜像导入完成"
}

# ──────────────────────────────────────────
# 服务管理
# ──────────────────────────────────────────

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
        healthy|running) return 0 ;;
        unhealthy|exited|dead) warn "服务 $service 当前状态: $status" ;;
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

  log "停止应用层服务"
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

  # bundle 完整性校验：DB 中已发布 skill 的 bundle 必须在磁盘上真实存在且非空。
  # 这一步 warn-only：缺失不阻断 deploy，但醒目提示运维同步 bundle。
  if [[ -x "$ROOT_DIR/scripts/validate-bundles.sh" ]]; then
    log "执行自动验收: skill bundle 完整性"
    if "$ROOT_DIR/scripts/validate-bundles.sh"; then
      log "skill bundle 校验通过"
    else
      warn ""
      warn "================================================================"
      warn "⚠️  发现 skill bundle 残缺/缺失"
      warn ""
      warn "上面 validate-bundles 输出列出了具体问题。"
      warn "deploy 不会因此终止，但相关 skill 在用户调用时无法产出真实文件。"
      warn ""
      warn "修复："
      warn "  ./scripts/sync-bundles.sh <bundles.tar.gz>"
      warn "  或"
      warn "  ./scripts/sync-bundles.sh <data-export-dir>"
      warn "================================================================"
    fi
  fi
}

# ──────────────────────────────────────────
# 发布状态管理
# ──────────────────────────────────────────

record_release_state() {
  local release_json="$ROOT_DIR/RELEASE.json"
  local backup_dir="${1:-}"
  local service
  local -a services=()

  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    services+=("$service")
  done < <(application_layer_services)

  local services_csv
  services_csv="$(IFS=,; printf '%s' "${services[*]}")"
  local features_csv="FEATURE_CHAT=${FEATURE_CHAT:-false},FEATURE_SKILL_STUDIO=${FEATURE_SKILL_STUDIO:-false},FEATURE_MCP=${FEATURE_MCP:-false},FEATURE_SCHEDULER=${FEATURE_SCHEDULER:-false},ENABLE_SANDBOX_BUILD_WORKER=${ENABLE_SANDBOX_BUILD_WORKER:-false}"

  python3 - "$release_json" "$CURRENT_RELEASE_FILE" "$services_csv" "$features_csv" "$backup_dir" <<'PY'
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

release_file = Path(sys.argv[1])
target = Path(sys.argv[2])
services = [s for s in sys.argv[3].split(",") if s]
features = {}
for item in sys.argv[4].split(","):
    if not item:
        continue
    key, value = item.split("=", 1)
    features[key] = value
backup_dir = sys.argv[5] or None

# Read base data from RELEASE.json
payload = {}
if release_file.exists():
    payload = json.loads(release_file.read_text(encoding="utf-8"))

# Add deployment metadata
payload["deployed_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
payload["services"] = services
payload["features"] = features
payload["backup_dir"] = backup_dir

target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
}

copy_current_to_previous() {
  local backup_dir="$1"
  if [[ -f "$CURRENT_RELEASE_FILE" ]]; then
    python3 - "$CURRENT_RELEASE_FILE" "$PREVIOUS_RELEASE_FILE" "$backup_dir" <<'PY'
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

source = Path(sys.argv[1])
target = Path(sys.argv[2])
backup_dir = sys.argv[3]
payload = json.loads(source.read_text(encoding="utf-8"))
payload["backup_dir"] = backup_dir or payload.get("backup_dir")
target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
  fi
}

migrate_legacy_state() {
  # 兼容旧版 deploy.sh 的状态文件
  local legacy="$STATE_DIR/last_successful_release.json"
  if [[ -f "$legacy" && ! -f "$CURRENT_RELEASE_FILE" ]]; then
    log "检测到旧版部署状态，自动迁移"
    cp "$legacy" "$CURRENT_RELEASE_FILE"
  fi
}

latest_backup_dir() {
  if [[ -f "$BACKUP_TRACK_FILE" ]]; then
    cat "$BACKUP_TRACK_FILE"
    return 0
  fi
  find "$ROOT_DIR/backups" -mindepth 1 -maxdepth 1 -type d | sort | tail -n 1
}

# ──────────────────────────────────────────
# 状态查看
# ──────────────────────────────────────────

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
sha = payload.get("sha", payload.get("git_sha", "-"))[:12]
ts = payload.get("deployed_at", payload.get("captured_at", "-"))
print(f"{sys.argv[2]}: {sha} ({ts})")
PY
}

print_container_states() {
  local service container_id status
  printf 'containers:\n'
  for service in postgres redis qdrant backend frontend worker kb-worker scheduler scheduled-worker sandbox-build-worker hmac-proxy nanobot nginx; do
    container_id="$(compose ps -q "$service" 2>/dev/null || true)"
    if [[ -z "$container_id" ]]; then
      printf '  %-24s %s\n' "$service" "not_created"
      continue
    fi
    status="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container_id" 2>/dev/null || true)"
    [[ -n "$status" ]] || status="unknown"
    printf '  %-24s %s\n' "$service" "$status"
  done
}

# ──────────────────────────────────────────
# 子命令
# ──────────────────────────────────────────

cmd_install() {
  local tar_gz="${1:-}"
  [[ -n "$tar_gz" ]] || die "用法: deploy.sh install <release-package.tar.gz>"

  check_prereqs

  local pkg_dir
  pkg_dir="$(extract_package "$tar_gz")"

  install_files "$pkg_dir" "true"
  load_env
  load_image_tag_from_release "$ROOT_DIR/RELEASE.json"
  validate_required_env
  ensure_directories
  load_images "$pkg_dir"

  stop_optional_services_if_disabled
  start_stack
  run_acceptance_gates
  record_release_state ""
  log "首次部署完成"
}

cmd_update() {
  local tar_gz="${1:-}"
  [[ -n "$tar_gz" ]] || die "用法: deploy.sh update <release-package.tar.gz>"

  check_prereqs
  migrate_legacy_state
  load_env
  if [[ -f "$ROOT_DIR/RELEASE.json" ]]; then
    load_image_tag_from_release "$ROOT_DIR/RELEASE.json"
  fi
  validate_required_env
  ensure_directories

  # 备份
  log "开始升级前备份"
  "$ROOT_DIR/scripts/backup.sh"
  local backup_dir
  backup_dir="$(latest_backup_dir)"
  [[ -n "$backup_dir" ]] || die "升级前备份失败，未找到备份目录"
  copy_current_to_previous "$backup_dir"

  # 解包 + 安装文件
  local pkg_dir
  pkg_dir="$(extract_package "$tar_gz")"
  install_files "$pkg_dir" "false"

  # 重新加载（IMAGE_TAG 可能变了）
  load_env
  load_image_tag_from_release "$ROOT_DIR/RELEASE.json"

  # 导入镜像
  load_images "$pkg_dir"

  # 重启
  stop_application_layer
  stop_optional_services_if_disabled
  start_stack
  run_acceptance_gates
  record_release_state "$backup_dir"
  log "升级完成"
}

cmd_rollback() {
  check_prereqs
  migrate_legacy_state
  load_env

  [[ -f "$PREVIOUS_RELEASE_FILE" ]] || die "未找到 $PREVIOUS_RELEASE_FILE，无法回滚"

  local previous_tag backup_dir
  previous_tag="$(python3 - "$PREVIOUS_RELEASE_FILE" <<'PY'
import json, sys
payload = json.load(open(sys.argv[1], encoding="utf-8"))
print(payload.get("image_tag", payload.get("git_sha", "")[:12]))
PY
)"
  backup_dir="$(python3 - "$PREVIOUS_RELEASE_FILE" <<'PY'
import json, sys
payload = json.load(open(sys.argv[1], encoding="utf-8"))
print(payload.get("backup_dir", "") or "")
PY
)"
  [[ -n "$previous_tag" ]] || die "previous_release 中缺少 image_tag"
  [[ -n "$backup_dir" && -d "$backup_dir" ]] || die "previous_release 中缺少可用备份目录: ${backup_dir:-<空>}"

  # 验证旧版镜像存在
  if ! docker image inspect "medai-backend:$previous_tag" >/dev/null 2>&1; then
    die "本地缺少 medai-backend:$previous_tag 镜像，无法回滚。请重新导入对应版本的发布包镜像。"
  fi
  export IMAGE_TAG="$previous_tag"

  log "回滚到 $previous_tag（备份: $backup_dir）"
  "$ROOT_DIR/scripts/restore.sh" "$backup_dir"
  cp "$PREVIOUS_RELEASE_FILE" "$CURRENT_RELEASE_FILE"
  log "回滚完成"
}

cmd_status() {
  mkdir -p "$STATE_DIR"
  migrate_legacy_state
  if [[ -f "$ENV_FILE" ]]; then
    load_env
    if [[ -f "$ROOT_DIR/RELEASE.json" ]]; then
      load_image_tag_from_release "$ROOT_DIR/RELEASE.json"
    fi
  fi

  print_release_summary "current_release" "$CURRENT_RELEASE_FILE"
  print_release_summary "previous_release" "$PREVIOUS_RELEASE_FILE"

  local latest_backup
  latest_backup="$(latest_backup_dir 2>/dev/null || true)"
  printf 'latest_backup: %s\n' "${latest_backup:--}"
  printf 'image_tag: %s\n' "${IMAGE_TAG:-latest}"
  printf 'feature_chat: %s\n' "${FEATURE_CHAT:-false}"
  printf 'feature_skill_studio: %s\n' "${FEATURE_SKILL_STUDIO:-false}"
  printf 'feature_mcp: %s\n' "${FEATURE_MCP:-false}"
  printf 'feature_scheduler: %s\n' "${FEATURE_SCHEDULER:-false}"
  printf 'enable_sandbox_build_worker: %s\n' "${ENABLE_SANDBOX_BUILD_WORKER:-false}"
  print_container_states
}

# ──────────────────────────────────────────
# 入口
# ──────────────────────────────────────────

usage() {
  cat <<'EOF'
MedAI OS 部署工具

用法:
  ./scripts/deploy.sh install <release-package.tar.gz>   首次部署
  ./scripts/deploy.sh update  <release-package.tar.gz>   升级
  ./scripts/deploy.sh rollback                            回滚到上一版本
  ./scripts/deploy.sh status                              查看当前状态
EOF
}

main() {
  local command="${1:-}"
  shift || true
  case "$command" in
    install)  cmd_install "$@" ;;
    update)   cmd_update "$@" ;;
    rollback) cmd_rollback "$@" ;;
    status)   cmd_status "$@" ;;
    *)        usage; exit 1 ;;
  esac
}

main "$@"
