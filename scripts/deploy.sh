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

# shellcheck source=lib/ocr-backend-env.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/ocr-backend-env.sh"
# shellcheck source=lib/agent-runtime-production.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/agent-runtime-production.sh"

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
raise SystemExit(0 if sys.version_info >= (3, 10) else 1)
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
  check_python_version || die "需要 Python 3.10+"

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
  configure_agent_runtime_compose_profile

  # Storage 2A: 用户数据由具名卷 storage_data 承载，绑定到主机
  # STORAGE_HOST_PATH（默认 /var/yxdp2/storage）。这避免了
  # `git clean -fdx` 类操作能触达 storage/uploads（参考 2026-04-18 incident）。
  export STORAGE_HOST_PATH="${STORAGE_HOST_PATH:-/var/yxdp2/storage}"
  if [[ -z "${SANDBOX_HOST_STORAGE_ROOT:-}" ]]; then
    export SANDBOX_HOST_STORAGE_ROOT="$STORAGE_HOST_PATH"
  fi
}

# 校验 STORAGE_HOST_PATH 已存在并由当前用户可写。当前镜像默认以 root
# 运行；若未来切到非 root，需要同步调整宿主目录 owner。
ensure_storage_host_path() {
  local path="$STORAGE_HOST_PATH"
  if [[ ! -d "$path" ]]; then
    die "STORAGE_HOST_PATH 目录不存在: $path
请在生产主机上先创建目录：
  sudo mkdir -p '$path'
若 backend 镜像已切换为非 root，再按实际容器 UID/GID 执行 chown，例如：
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

  validate_ocr_adapter_env
  validate_reranker_env
  local agent_runtime_env_status=0
  validate_agent_runtime_production_env || agent_runtime_env_status=$?
  [[ "$agent_runtime_env_status" == "0" ]] \
    || die "Agent Runtime 生产配置校验失败（code=$agent_runtime_env_status）"
}

validate_ocr_adapter_env() {
  [[ -n "${ADAPTER_INTERNAL_TOKEN:-}" ]] || die "ADAPTER_INTERNAL_TOKEN 不能为空（backend/worker 调用 OCR Adapter 的内部令牌）"

  # Provider-specific OCR env validation lives in scripts/lib/ocr-backend-env.sh
  # （return-style，统一允许 mineru_api / mineru_selfhost / zhipu_cloud / vllm）。
  local _e
  _e="$(check_ocr_backend_env)" || die "$_e"

  # vllm 专属脚本级告警：单批页数超出 adapter 上限会被 413（库不负责，仅 warn）。
  if [[ "${OCR_BACKEND:-mineru_api}" == "vllm" ]] \
    && [[ -n "${VLM_OCR_MAX_PAGES:-}" && -n "${VLLM_MAX_PAGES:-}" ]] \
    && [[ "${VLM_OCR_MAX_PAGES}" =~ ^[0-9]+$ ]] \
    && [[ "${VLLM_MAX_PAGES}" =~ ^[0-9]+$ ]] \
    && (( VLM_OCR_MAX_PAGES > VLLM_MAX_PAGES )); then
    warn "VLM_OCR_MAX_PAGES=${VLM_OCR_MAX_PAGES} > VLLM_MAX_PAGES=${VLLM_MAX_PAGES}，超出 adapter 单批上限的批次会被 413"
  fi
}

validate_reranker_env() {
  if ! env_true "${RERANKER_ENABLED:-true}"; then
    return 0
  fi

  case "${EVIDENCE_RERANK_STRATEGY:-hybrid}" in
    llm|bge|hybrid) ;;
    *) die "EVIDENCE_RERANK_STRATEGY 取值非法（允许 llm / bge / hybrid）：${EVIDENCE_RERANK_STRATEGY}" ;;
  esac

  [[ -n "${RERANKER_MODEL_NAME:-}" ]] || die "RERANKER_ENABLED=true 时 RERANKER_MODEL_NAME 不能为空"
  case "${RERANKER_USE_FP16:-false}" in
    1|true|TRUE|True|yes|YES|on|ON|0|false|FALSE|False|no|NO|off|OFF) ;;
    *) die "RERANKER_USE_FP16 取值非法（允许 true / false）：${RERANKER_USE_FP16}" ;;
  esac

  if [[ "${EVIDENCE_RERANK_STRATEGY:-hybrid}" != "llm" ]] && env_true "${EVIDENCE_RERANK_LLM_FALLBACK_ENABLED:-false}"; then
    die "生产部署不允许 BGE 不可用时自动 fallback 到 LLM rerank。请设置 EVIDENCE_RERANK_LLM_FALLBACK_ENABLED=false；若确需纯 LLM 重排，请显式设置 EVIDENCE_RERANK_STRATEGY=llm。"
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
      chmod 600 "$ENV_FILE" 2>/dev/null || true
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

  # 验证当前配置会启动的全部镜像存在。不要只校验 backend/frontend：
  # worker/kb-worker/可选服务缺镜像时，deploy 必须在启动前失败。
  local tag="${IMAGE_TAG:-latest}"
  local required_images=()
  local img
  while IFS= read -r img; do
    [[ -n "$img" ]] || continue
    required_images+=("$img")
  done < <(required_image_refs_for_current_config "$tag")
  check_images_present "发布包缺少当前配置所需镜像" "${required_images[@]}"
  log "镜像导入完成"
}

# ──────────────────────────────────────────
# 服务管理
# ──────────────────────────────────────────

service_enabled() {
  case "$1" in
    agent-runtime)
      agent_runtime_enabled
      ;;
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
  local services=(frontend worker document-distillation-worker kb-worker external-worker)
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
  local services=(ocr-adapter backend frontend worker document-distillation-worker kb-worker external-worker nginx)
  if agent_runtime_enabled; then
    services+=(agent-runtime)
  fi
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

expected_services() {
  local services=(postgres redis qdrant ocr-adapter backend frontend worker document-distillation-worker kb-worker external-worker nginx)
  if agent_runtime_enabled; then
    services+=(agent-runtime)
  fi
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
  local tag="${2:-${IMAGE_TAG:-latest}}"
  case "$service" in
    postgres) printf 'postgres:16-alpine\n' ;;
    redis) printf 'redis:7-alpine\n' ;;
    qdrant) printf 'qdrant/qdrant:v1.11.0\n' ;;
    ocr-adapter) printf 'medai-ocr-adapter:%s\n' "$tag" ;;
    backend) printf 'medai-backend:%s\n' "$tag" ;;
    agent-runtime) printf 'medai-agent-runtime:%s\n' "$tag" ;;
    frontend) printf 'medai-frontend:%s\n' "$tag" ;;
    worker|document-distillation-worker) printf 'medai-worker:%s\n' "$tag" ;;
    kb-worker) printf 'medai-kb-worker:%s\n' "$tag" ;;
    external-worker) printf 'medai-external-worker:%s\n' "$tag" ;;
    scheduler) printf 'medai-scheduler:%s\n' "$tag" ;;
    scheduled-worker) printf 'medai-scheduled-worker:%s\n' "$tag" ;;
    sandbox-build-worker) printf 'medai-sandbox-build-worker:%s\n' "$tag" ;;
    hmac-proxy) printf 'medai-hmac-proxy:%s\n' "$tag" ;;
    nanobot) printf 'medai-nanobot:%s\n' "$tag" ;;
    nginx) printf 'nginx:1.27-alpine\n' ;;
    *) return 1 ;;
  esac
}

image_refs_for_services() {
  local tag="$1"
  shift
  local service ref seen=" "
  for service in "$@"; do
    ref="$(image_ref_for_service "$service" "$tag" 2>/dev/null || true)"
    [[ -n "$ref" ]] || continue
    case "$seen" in
      *" $ref "*) ;;
      *)
        printf '%s\n' "$ref"
        seen="${seen}${ref} "
        ;;
    esac
  done
}

required_image_refs_for_current_config() {
  local tag="${1:-${IMAGE_TAG:-latest}}"
  local services=()
  local service
  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    services+=("$service")
  done < <(expected_services)
  image_refs_for_services "$tag" "${services[@]}"
  printf 'skill-runtime:latest\n'
}

check_images_present() {
  local message="$1"
  shift
  local img missing=()
  for img in "$@"; do
    if ! docker image inspect "$img" >/dev/null 2>&1; then
      missing+=("$img")
    fi
  done
  if ((${#missing[@]} > 0)); then
    die "$message: ${missing[*]}"
  fi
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

service_state() {
  local service="$1"
  local container_id status
  container_id="$(compose ps -q "$service" 2>/dev/null || true)"
  if [[ -z "$container_id" ]]; then
    printf 'not_created\n'
    return 0
  fi
  status="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container_id" 2>/dev/null || true)"
  printf '%s\n' "${status:-unknown}"
}

assert_service_ready() {
  local service="$1"
  local state
  state="$(service_state "$service")"
  log "服务 $service => $state"
  case "$service" in
    postgres|redis|qdrant|ocr-adapter|backend|agent-runtime|hmac-proxy)
      [[ "$state" == "healthy" ]] || die "服务 $service 未就绪，期望 healthy，实际为 $state"
      ;;
    frontend|worker|document-distillation-worker|kb-worker|external-worker|scheduler|scheduled-worker|sandbox-build-worker|nanobot|nginx)
      [[ "$state" == "running" || "$state" == "healthy" ]] || die "服务 $service 未运行，实际为 $state"
      ;;
    *)
      [[ "$state" != "not_created" ]] || die "服务 $service 未创建"
      ;;
  esac
}

verify_expected_services_ready() {
  local service
  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    assert_service_ready "$service"
  done < <(expected_services)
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

check_postgres_memory_settings() {
  log "检查 PostgreSQL 内存参数实际生效值（期望均为 4GB）"
  local settings name setting unit pending_restart matches_expected count=0
  settings="$(compose exec -T postgres psql -X -U postgres -d pharmacy_review -At -v ON_ERROR_STOP=1 -c "
    SELECT name, setting, unit, pending_restart,
           setting::bigint * pg_size_bytes(unit) = pg_size_bytes('4GB')
    FROM pg_settings
    WHERE name IN ('shared_buffers', 'effective_cache_size')
    ORDER BY name;
  ")" || die "无法查询 PostgreSQL 内存参数"
  while IFS='|' read -r name setting unit pending_restart matches_expected; do
    [[ -n "$name" ]] || continue
    log "PostgreSQL $name: setting=$setting unit=$unit pending_restart=$pending_restart"
    [[ "$matches_expected" == "t" && "$pending_restart" == "f" ]] \
      || die "PostgreSQL $name 未生效：期望 4GB 且 pending_restart=false"
    count=$((count + 1))
  done <<< "$settings"
  [[ "$count" == "2" ]] || die "PostgreSQL 内存参数验收缺少 pg_settings 记录"
}

check_reranker_ready() {
  if ! env_true "${RERANKER_ENABLED:-true}"; then
    log "BGE reranker 已禁用，跳过模型加载校验"
    return 0
  fi
  if [[ "${EVIDENCE_RERANK_STRATEGY:-hybrid}" == "llm" ]]; then
    log "EVIDENCE_RERANK_STRATEGY=llm，跳过 BGE 模型加载校验"
    return 0
  fi
  log "执行自动验收: worker 内 BGE reranker 可加载"
  compose exec -T worker python -m app.cli.reranker_check --load-model
}

check_ocr_adapter_ready() {
  log "执行自动验收: OCR Adapter /ready"
  compose exec -T ocr-adapter python -c "import json,urllib.request; d=json.load(urllib.request.urlopen('http://127.0.0.1:8090/ready', timeout=2)); assert d.get('status') == 'ready', d"
}

stop_optional_services_if_disabled() {
  local service
  for service in agent-runtime scheduler scheduled-worker hmac-proxy nanobot sandbox-build-worker; do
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
  check_postgres_memory_settings
  wait_for_service_state redis 180
  wait_for_service_state qdrant 180

  log "启动 OCR Adapter"
  compose up -d ocr-adapter
  wait_for_service_state ocr-adapter 180
  check_ocr_adapter_ready

  log "启动 backend"
  compose up -d backend
  wait_for_service_state backend 180
  wait_for_backend_http 180

  if agent_runtime_enabled; then
    log "幂等 bootstrap Agent Runtime DB role/schema"
    agent_runtime_bootstrap_schema
    log "在 backend healthy 后重建 Agent Runtime"
    compose up -d --force-recreate agent-runtime
    wait_for_service_state agent-runtime 180
    verify_agent_runtime_container_contract || die "Agent Runtime 容器 env/secret 契约验证失败"
    verify_agent_runtime_topology || die "Agent Runtime shared-netns/readiness 验证失败"
  fi

  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    services+=("$service")
  done < <(runtime_services)

  if ((${#services[@]} > 0)); then
    log "启动应用层服务: ${services[*]}"
    compose up -d "${services[@]}"
    for service in "${services[@]}"; do
      wait_for_service_state "$service" 180
    done
  fi

  log "启动 nginx"
  compose up -d nginx
  wait_for_service_state nginx 60
}

run_acceptance_gates() {
  local base_url="http://127.0.0.1"
  local username="${INITIAL_ADMIN_USERNAME:-admin}"
  local password="${INITIAL_ADMIN_PASSWORD:-}"
  local login_payload login_output

  log "执行自动验收: 服务状态"
  verify_expected_services_ready

  if agent_runtime_enabled; then
    verify_agent_runtime_container_contract || die "Agent Runtime 容器 env/secret 契约验证失败"
    verify_agent_runtime_topology || die "Agent Runtime shared-netns/readiness 验证失败"
  fi

  check_ocr_adapter_ready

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

  check_reranker_ready

  log "执行自动验收: 服务状态复查"
  verify_expected_services_ready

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

previous_release_services() {
  python3 - "$PREVIOUS_RELEASE_FILE" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
if not path.exists():
    raise SystemExit(0)
payload = json.loads(path.read_text(encoding="utf-8"))
for service in payload.get("services") or []:
    if isinstance(service, str) and service:
        print(service)
PY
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
  for service in postgres redis qdrant ocr-adapter backend agent-runtime frontend worker document-distillation-worker kb-worker external-worker scheduler scheduled-worker sandbox-build-worker hmac-proxy nanobot nginx; do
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

  # 验证旧版镜像存在。不能只检查 backend；frontend/worker/可选服务缺镜像时，
  # restore 可能已改动数据后才在启动阶段失败。
  local services=()
  local service img image_refs=()
  services+=(postgres redis qdrant)
  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    services+=("$service")
  done < <(previous_release_services)
  if ((${#services[@]} == 3)); then
    while IFS= read -r service; do
      [[ -n "$service" ]] || continue
      services+=("$service")
    done < <(application_layer_services)
  fi
  while IFS= read -r img; do
    [[ -n "$img" ]] || continue
    image_refs+=("$img")
  done < <(image_refs_for_services "$previous_tag" "${services[@]}")
  image_refs+=("skill-runtime:latest")
  check_images_present "本地缺少回滚所需镜像，请先重新导入对应版本发布包" "${image_refs[@]}"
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
