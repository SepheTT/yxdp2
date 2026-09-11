#!/usr/bin/env bash
# ============================================================================
# MedAI OS production healthcheck.
#
# This script checks the offline docker-compose deployment shape used by
# docker-compose.prod.yml. It intentionally does not require PG_DSN/REDIS_URL on
# the host: those URLs are generated inside compose services.
#
# Usage:
#   ./scripts/healthcheck.sh [--env .env.production]
# ============================================================================
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/docker-compose.prod.yml"
ENV_FILE=""

RED='\033[0;31m'
YELLOW='\033[0;33m'
GREEN='\033[0;32m'
CYAN='\033[0;36m'
BOLD='\033[1m'
NC='\033[0m'

PASS=0
WARN=0
FAIL=0

pass() { PASS=$((PASS + 1)); echo -e "  ${GREEN}[PASS]${NC} $1"; }
warn() { WARN=$((WARN + 1)); echo -e "  ${YELLOW}[WARN]${NC} $1"; }
fail() { FAIL=$((FAIL + 1)); echo -e "  ${RED}[FAIL]${NC} $1"; }
info() { echo -e "  ${CYAN}[INFO]${NC} $1"; }
header() { echo -e "\n${BOLD}── $1 ──${NC}"; }

# shellcheck source=lib/ocr-backend-env.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/ocr-backend-env.sh"
# shellcheck source=lib/agent-runtime-production.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/agent-runtime-production.sh"

usage() {
  sed -n '2,/^# =============/p' "$0" | sed 's/^# \?//'
}

while (($# > 0)); do
  case "$1" in
    --env)
      shift
      [[ $# -gt 0 ]] || { echo "missing value for --env" >&2; exit 2; }
      ENV_FILE="$1"
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
  shift
done

if [[ -z "$ENV_FILE" ]]; then
  for candidate in "$ROOT_DIR/.env.production" "$ROOT_DIR/.env" "$ROOT_DIR/backend/.env"; do
    if [[ -f "$candidate" ]]; then
      ENV_FILE="$candidate"
      break
    fi
  done
fi

if [[ -n "$ENV_FILE" && -f "$ENV_FILE" ]]; then
  info "加载环境文件: $ENV_FILE"
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
else
  warn "未找到环境文件，使用当前 shell 环境变量"
fi
configure_agent_runtime_compose_profile

compose() {
  (
    cd "$ROOT_DIR"
    if [[ -n "$ENV_FILE" && -f "$ENV_FILE" ]]; then
      docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" "$@"
    else
      docker compose -f "$COMPOSE_FILE" "$@"
    fi
  )
}

env_true() {
  case "${1:-}" in
    1|true|TRUE|True|yes|YES|on|ON) return 0 ;;
    *) return 1 ;;
  esac
}

check_cmd() {
  local cmd="$1"
  local label="$2"
  if command -v "$cmd" >/dev/null 2>&1; then
    pass "$label 已安装 ($(command -v "$cmd"))"
    return 0
  fi
  fail "$label 未安装"
  return 1
}

check_var() {
  local name="$1"
  local desc="$2"
  local value="${!name:-}"
  if [[ -z "$value" ]]; then
    fail "$name 未设置 - $desc"
    return 1
  fi
  if [[ "$value" == REPLACE_ME* || "$value" == "changeme" || "$value" == "CHANGE_ME" ]]; then
    fail "$name 仍是占位值 - $desc"
    return 1
  fi
  pass "$name 已设置"
}

check_url() {
  local url="$1"
  local label="$2"
  local timeout="${3:-5}"
  local http_code
  http_code="$(curl -sS -o /dev/null -w '%{http_code}' --connect-timeout "$timeout" --max-time "$((timeout + 2))" "$url" 2>/dev/null || printf '000')"
  if [[ "$http_code" =~ ^2|^3 ]]; then
    pass "$label 可达 ($url -> $http_code)"
    return 0
  fi
  fail "$label 不可达 ($url -> $http_code)"
  return 1
}

check_dir() {
  local dir="$1"
  local label="$2"
  if [[ ! -d "$dir" ]]; then
    fail "$label 目录不存在: $dir"
    return 1
  fi
  if [[ ! -w "$dir" ]]; then
    warn "$label 当前用户不可写: ${dir}（容器用户可能仍可写）"
    return 0
  fi
  pass "$label 目录存在且当前用户可写: $dir"
}

resolve_abs_path() {
  python3 - "$1" <<'PY'
from pathlib import Path
import sys
print(Path(sys.argv[1]).expanduser().resolve(strict=False))
PY
}

check_outside_worktree() {
  local name="$1"
  local path="$2"
  local abs_path
  abs_path="$(resolve_abs_path "$path")"
  if [[ "$abs_path" == "$ROOT_DIR" || "$abs_path" == "$ROOT_DIR/"* ]]; then
    fail "$name 位于 git worktree 内，生产文件可能被清理命令误删: $abs_path"
  else
    pass "$name 位于 worktree 外: $abs_path"
  fi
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

assert_service_ready() {
  local service="$1"
  local state
  state="$(service_state "$service")"
  case "$service" in
    postgres|redis|qdrant|ocr-adapter|backend|agent-runtime|hmac-proxy)
      if [[ "$state" == "healthy" ]]; then
        pass "$service => $state"
      else
        fail "$service 未就绪，期望 healthy，实际 $state"
      fi
      ;;
    *)
      if [[ "$state" == "running" || "$state" == "healthy" ]]; then
        pass "$service => $state"
      else
        fail "$service 未运行，实际 $state"
      fi
      ;;
  esac
}

compose_exec_ok() {
  local service="$1"
  shift
  compose exec -T "$service" "$@" >/dev/null 2>&1
}

http_code_with_auth() {
  local url="$1"
  local key="$2"
  curl -sS -o /dev/null -w '%{http_code}' \
    --connect-timeout 5 --max-time 10 \
    -H "Authorization: Bearer $key" \
    "$url" 2>/dev/null || printf '000'
}

header "1. 宿主机前置条件"
check_cmd docker "Docker" || true
check_cmd python3 "Python 3" || true
check_cmd curl "curl" || true
check_cmd tar "tar" || true
docker compose version >/dev/null 2>&1 && pass "Docker Compose V2 可用" || fail "Docker Compose V2 不可用"
docker info >/dev/null 2>&1 && pass "Docker daemon 可用" || fail "Docker daemon 不可用或当前用户无权限"
[[ -f "$COMPOSE_FILE" ]] && pass "找到 docker-compose.prod.yml" || fail "缺少 docker-compose.prod.yml"

header "2. 生产环境变量"
for item in \
  "DOMAIN_NAME:访问域名/IP" \
  "JWT_SECRET:JWT 签名密钥" \
  "INITIAL_ADMIN_PASSWORD:初始 admin 密码" \
  "POSTGRES_PASSWORD:PostgreSQL 密码" \
  "REDIS_PASSWORD:Redis 密码" \
  "LLM_API_BASE:LLM 网关" \
  "LLM_API_KEY:LLM key" \
  "LLM_MODEL_NAME:LLM 模型名" \
  "EMBEDDING_API_BASE:Embedding 网关" \
  "EMBEDDING_API_KEY:Embedding key" \
  "EMBEDDING_MODEL_NAME:Embedding 模型名" \
  "EMBEDDING_DIM:Embedding 维度"; do
  check_var "${item%%:*}" "${item#*:}" || true
done

if [[ "${AUTH_DEBUG_MODE:-false}" == "false" ]]; then
  pass "AUTH_DEBUG_MODE=false"
else
  fail "AUTH_DEBUG_MODE 必须为 false"
fi

if [[ "${LLM_MOCK_MODE:-false}" == "false" ]]; then
  pass "LLM_MOCK_MODE=false"
else
  fail "LLM_MOCK_MODE 必须为 false"
fi

if [[ -n "${SETTINGS_ENCRYPTION_KEY:-}" ]]; then
  if python3 - "$SETTINGS_ENCRYPTION_KEY" <<'PY'
import base64
import sys
try:
    raw = base64.b64decode(sys.argv[1], validate=True)
except Exception:
    raise SystemExit(1)
raise SystemExit(0 if len(raw) == 32 else 1)
PY
  then
    pass "SETTINGS_ENCRYPTION_KEY 格式正确"
  else
    fail "SETTINGS_ENCRYPTION_KEY 必须 base64 解码后正好 32 字节"
  fi
else
  fail "SETTINGS_ENCRYPTION_KEY 未设置"
fi

case "${MODEL_REGISTRY_ENABLED:-false}" in
  false|shadow|true) pass "MODEL_REGISTRY_ENABLED=${MODEL_REGISTRY_ENABLED:-false}" ;;
  *) fail "MODEL_REGISTRY_ENABLED 只能是 false / shadow / true" ;;
esac

agent_runtime_env_status=0
validate_agent_runtime_production_env || agent_runtime_env_status=$?
if [[ "$agent_runtime_env_status" == "0" ]]; then
  pass "Agent Runtime selector/token/secret 前置契约通过"
else
  fail "Agent Runtime 生产配置校验失败（code=$agent_runtime_env_status）"
fi

if env_true "${FEATURE_SKILL_STUDIO:-false}" || env_true "${FEATURE_MCP:-false}"; then
  [[ -n "${MCP_HMAC_SECRET:-}" ]] && pass "MCP_HMAC_SECRET 已设置" || fail "启用 Skill Studio/MCP 时 MCP_HMAC_SECRET 必填"
fi

# check_var 会累加 FAIL；保留 `|| true` 让 healthcheck 汇总所有失败项后统一退出。
check_var "ADAPTER_INTERNAL_TOKEN" "OCR Adapter 内部调用令牌" || true
# Provider-specific OCR env validation lives in scripts/lib/ocr-backend-env.sh
# （return-style，保 healthcheck 汇总：成功 pass，失败 fail 不提前退出）。
if msg="$(check_ocr_backend_env)"; then
  pass "OCR_BACKEND=${OCR_BACKEND:-mineru_api}"
else
  fail "$msg"
fi

info "PG_DSN / REDIS_URL / QDRANT_URL 在 compose 内生成，宿主 .env.production 不要求填写"

header "3. 存储目录"
STORAGE_HOST_PATH="${STORAGE_HOST_PATH:-/var/yxdp2/storage}"
check_dir "$STORAGE_HOST_PATH" "STORAGE_HOST_PATH" || true
check_outside_worktree "STORAGE_HOST_PATH" "$STORAGE_HOST_PATH"
for subdir in uploads parsed reports sandbox_staged artifacts bundles; do
  if [[ -d "$STORAGE_HOST_PATH/$subdir" ]]; then
    check_dir "$STORAGE_HOST_PATH/$subdir" "storage/$subdir" || true
  else
    info "storage/$subdir 尚不存在，首次使用或 restore 时创建"
  fi
done

header "4. Compose 配置与服务状态"
if compose config >/dev/null 2>&1; then
  pass "docker compose config 通过"
else
  fail "docker compose config 失败"
fi

while IFS= read -r service; do
  [[ -n "$service" ]] || continue
  assert_service_ready "$service"
done < <(expected_services)

if agent_runtime_enabled; then
  if verify_agent_runtime_container_contract; then
    pass "Agent Runtime 容器 env allowlist 与 secret metadata 通过"
  else
    fail "Agent Runtime 容器 env allowlist 或 secret metadata 不合规"
  fi
  if verify_agent_runtime_topology; then
    pass "Agent Runtime shared netns、双向 loopback 与 product readiness 通过"
  else
    fail "Agent Runtime shared netns、双向 loopback 或 product readiness 失败"
  fi
fi

header "5. 容器内基础服务连通性"
if compose_exec_ok postgres pg_isready -U postgres -d pharmacy_review; then
  pass "PostgreSQL 容器内 pg_isready 通过"
else
  fail "PostgreSQL 容器内 pg_isready 失败"
fi

if compose_exec_ok redis sh -lc 'redis-cli -a "$REDIS_PASSWORD" ping | grep -q PONG'; then
  pass "Redis 容器内 ping 通过"
else
  fail "Redis 容器内 ping 失败"
fi

if compose_exec_ok qdrant bash -lc "exec 3<>/dev/tcp/127.0.0.1/6333"; then
  pass "Qdrant 容器内端口检查通过"
else
  fail "Qdrant 容器内端口检查失败"
fi

if compose_exec_ok ocr-adapter python -c "import json,urllib.request; d=json.load(urllib.request.urlopen('http://127.0.0.1:8090/ready', timeout=2)); assert d.get('status') == 'ready', d"; then
  pass "OCR Adapter /ready 通过"
else
  fail "OCR Adapter /ready 失败"
fi

header "6. HTTP 入口"
BASE_URL="${HEALTHCHECK_BASE_URL:-http://127.0.0.1}"
check_url "$BASE_URL/health" "Backend health via nginx" 5 || true
check_url "$BASE_URL/api/v1/features" "Features endpoint via nginx" 5 || true
check_url "$BASE_URL/" "Frontend via nginx" 5 || true

header "7. LLM / Embedding 网关"
if [[ "${LLM_MOCK_MODE:-false}" == "true" ]]; then
  fail "LLM_MOCK_MODE=true，生产不可接受"
else
  if [[ -n "${LLM_API_BASE:-}" && -n "${LLM_API_KEY:-}" ]]; then
    code="$(http_code_with_auth "${LLM_API_BASE%/}/models" "$LLM_API_KEY")"
    case "$code" in
      2*|3*) pass "LLM /models 可达 ($code)" ;;
      401|403) fail "LLM 网关认证失败 ($code)" ;;
      000) fail "LLM 网关不可达 (${LLM_API_BASE})" ;;
      *) warn "LLM /models 返回 $code；如内网网关不支持 /models，请以实际推理接口为准" ;;
    esac
  else
    fail "LLM_API_BASE 或 LLM_API_KEY 为空"
  fi
fi

if [[ -n "${EMBEDDING_API_BASE:-}" && -n "${EMBEDDING_API_KEY:-}" ]]; then
  code="$(http_code_with_auth "${EMBEDDING_API_BASE%/}/models" "$EMBEDDING_API_KEY")"
  case "$code" in
    2*|3*) pass "Embedding /models 可达 ($code)" ;;
    401|403) fail "Embedding 网关认证失败 ($code)" ;;
    000) fail "Embedding 网关不可达 (${EMBEDDING_API_BASE})" ;;
    *) warn "Embedding /models 返回 $code；如内网网关不支持 /models，请以实际 embedding 接口为准" ;;
  esac
else
  fail "EMBEDDING_API_BASE 或 EMBEDDING_API_KEY 为空"
fi

header "8. BGE Reranker"
if ! env_true "${RERANKER_ENABLED:-true}"; then
  warn "RERANKER_ENABLED=false，跳过 BGE reranker 检查"
elif [[ "${EVIDENCE_RERANK_STRATEGY:-hybrid}" == "llm" ]]; then
  warn "EVIDENCE_RERANK_STRATEGY=llm，当前使用 LLM rerank，不检查 BGE 模型"
else
  case "${EVIDENCE_RERANK_STRATEGY:-hybrid}" in
    bge|hybrid) pass "EVIDENCE_RERANK_STRATEGY=${EVIDENCE_RERANK_STRATEGY:-hybrid}" ;;
    *) fail "EVIDENCE_RERANK_STRATEGY 非法: ${EVIDENCE_RERANK_STRATEGY:-}" ;;
  esac
  if env_true "${EVIDENCE_RERANK_LLM_FALLBACK_ENABLED:-false}"; then
    fail "EVIDENCE_RERANK_LLM_FALLBACK_ENABLED=true 会在 BGE 缺失时退回高成本 LLM rerank"
  else
    pass "EVIDENCE_RERANK_LLM_FALLBACK_ENABLED=false"
  fi
  if compose_exec_ok worker python -m app.cli.reranker_check --load-model; then
    pass "worker 内 BGE reranker 可加载"
  else
    fail "worker 内 BGE reranker 不可加载，请检查 FlagEmbedding 与 ${RERANKER_MODEL_NAME:-/opt/medai/models/bge-reranker-v2-m3}"
  fi
fi

header "9. Sandbox 镜像"
SANDBOX_IMAGE="${SANDBOX_IMAGE:-skill-runtime:latest}"
if docker image inspect "$SANDBOX_IMAGE" >/dev/null 2>&1; then
  pass "Sandbox 镜像存在: $SANDBOX_IMAGE"
else
  fail "Sandbox 镜像不存在: $SANDBOX_IMAGE"
fi

echo ""
echo -e "${BOLD}════════════════════════════════════════${NC}"
echo -e "${BOLD}  健康检查总结${NC}"
echo -e "${BOLD}════════════════════════════════════════${NC}"
echo -e "  ${GREEN}通过: $PASS${NC}"
echo -e "  ${YELLOW}警告: $WARN${NC}"
echo -e "  ${RED}失败: $FAIL${NC}"
echo ""

if ((FAIL > 0)); then
  echo -e "  ${RED}${BOLD}存在 $FAIL 个失败项，请按上述提示修复后重新检查。${NC}"
  exit 1
fi

if ((WARN > 0)); then
  echo -e "  ${YELLOW}${BOLD}有 $WARN 个警告项，建议确认是否符合现场预期。${NC}"
  exit 0
fi

echo -e "  ${GREEN}${BOLD}所有检查通过。${NC}"
