#!/usr/bin/env bash
# ============================================================================
# MedAI OS 生产环境健康检查脚本
#
# 用法：bash scripts/healthcheck.sh [--env /path/to/.env]
#
# 检查项：
#   1. 环境变量完整性
#   2. PostgreSQL / Redis / Qdrant 连接
#   3. LLM / Embedding API 可达性
#   4. 存储目录权限
#   5. Docker / Sandbox 可用性
#   6. Backend / Frontend / Worker 进程
#   7. Feature flags 状态
# ============================================================================

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# ── 颜色 ──────────────────────────────────────────────────────────
RED='\033[0;31m'
YELLOW='\033[0;33m'
GREEN='\033[0;32m'
CYAN='\033[0;36m'
BOLD='\033[1m'
NC='\033[0m'

PASS=0
WARN=0
FAIL=0

pass()  { PASS=$((PASS+1)); echo -e "  ${GREEN}[PASS]${NC} $1"; }
warn()  { WARN=$((WARN+1)); echo -e "  ${YELLOW}[WARN]${NC} $1"; }
fail()  { FAIL=$((FAIL+1)); echo -e "  ${RED}[FAIL]${NC} $1"; }
info()  { echo -e "  ${CYAN}[INFO]${NC} $1"; }
header(){ echo -e "\n${BOLD}── $1 ──${NC}"; }

# ── 加载 .env ─────────────────────────────────────────────────────
ENV_FILE="${1:---env}"
if [[ "$ENV_FILE" == "--env" ]]; then
    shift 2>/dev/null || true
    ENV_FILE="${1:-}"
fi

# 自动查找 .env
if [[ -z "$ENV_FILE" ]]; then
    for candidate in .env backend/.env; do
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
    info "未找到 .env 文件，使用当前环境变量"
fi

# ── 辅助函数 ───────────────────────────────────────────────────────

# 检查环境变量是否设置且非空
check_var() {
    local var_name="$1"
    local description="$2"
    local severity="${3:-fail}"  # fail 或 warn
    local val="${!var_name:-}"
    if [[ -z "$val" ]]; then
        if [[ "$severity" == "warn" ]]; then
            warn "$var_name 未设置 — $description"
        else
            fail "$var_name 未设置 — $description"
        fi
        return 1
    fi
    pass "$var_name = ${val:0:60}$([ ${#val} -gt 60 ] && echo '...')"
    return 0
}

# 检查 URL 可达性
check_url() {
    local url="$1"
    local label="$2"
    local timeout="${3:-5}"
    if command -v curl &>/dev/null; then
        if curl -sf --connect-timeout "$timeout" --max-time "$((timeout+2))" "$url" &>/dev/null; then
            pass "$label 可达 ($url)"
            return 0
        fi
    elif command -v wget &>/dev/null; then
        if wget -q --timeout="$timeout" -O /dev/null "$url" 2>/dev/null; then
            pass "$label 可达 ($url)"
            return 0
        fi
    fi
    fail "$label 不可达 ($url)"
    return 1
}

# 检查命令是否存在
check_cmd() {
    local cmd="$1"
    local label="$2"
    if command -v "$cmd" &>/dev/null; then
        pass "$label 已安装 ($(command -v "$cmd"))"
        return 0
    fi
    fail "$label 未安装"
    return 1
}

# 检查目录存在且可写
check_dir() {
    local dir="$1"
    local label="$2"
    if [[ ! -d "$dir" ]]; then
        fail "$label 目录不存在: $dir"
        info "  修复: mkdir -p $dir"
        return 1
    fi
    if [[ ! -w "$dir" ]]; then
        fail "$label 目录不可写: $dir"
        info "  修复: chmod 755 $dir 或 chown \$(whoami) $dir"
        return 1
    fi
    pass "$label 目录正常: $dir"
    return 0
}

resolve_abs_path() {
    python3 - "$1" <<'PY'
from pathlib import Path
import sys
print(Path(sys.argv[1]).expanduser().resolve(strict=False))
PY
}

check_outside_git_worktree() {
    local var_name="$1"
    local raw_path="$2"
    local abs_path
    abs_path="$(resolve_abs_path "$raw_path")"
    if [[ "$abs_path" == "$ROOT_DIR" || "$abs_path" == "$ROOT_DIR/"* ]]; then
        fail "$var_name 位于 git worktree 内，上传源文件可能被清理命令删除: $abs_path"
        info "  修复: 设置 $var_name=$HOME/.yxdp2/storage，运行 scripts/migrate_storage_root.py；Docker Compose 还需使用 HOST_STORAGE_ROOT 挂载到 /data/storage"
        return 1
    fi
    pass "$var_name 位于 git worktree 外: $abs_path"
}

# ======================================================================
# 1. 核心环境变量
# ======================================================================
header "1. 核心环境变量"

# 数据库
check_var PG_DSN "PostgreSQL 连接字符串" || true

# Redis
check_var REDIS_URL "Redis 连接地址（ARQ 任务队列需要）" || true

# Qdrant
check_var QDRANT_URL "Qdrant 向量数据库地址" warn || true

# LLM
LLM_MOCK="${LLM_MOCK_MODE:-false}"
if [[ "$LLM_MOCK" == "true" ]]; then
    info "LLM_MOCK_MODE=true — 模拟模式，跳过 API 密钥检查"
else
    check_var LLM_API_KEY "LLM 推理 API 密钥（或设置 OPENAI_API_KEY）" || true
    if [[ -z "${LLM_API_KEY:-}" && -n "${OPENAI_API_KEY:-}" ]]; then
        pass "使用备用变量 OPENAI_API_KEY"
    fi
    check_var LLM_API_BASE "LLM API 地址（或设置 OPENAI_BASE_URL）" warn || true
fi

# Embedding
check_var EMBEDDING_API_BASE "Embedding API 地址" warn || true
check_var EMBEDDING_API_KEY "Embedding API 密钥" warn || true

# 存储
STORAGE_ROOT="${STORAGE_ROOT:-$HOME/.yxdp2/storage}"
check_var STORAGE_ROOT "文件存储根目录" warn || true
check_outside_git_worktree STORAGE_ROOT "$STORAGE_ROOT" || true

# Sandbox
check_var SANDBOX_HOST_STORAGE_ROOT "宿主机存储路径（Docker 挂载需要）" warn || true
HOST_STORAGE_ROOT="${HOST_STORAGE_ROOT:-${SANDBOX_HOST_STORAGE_ROOT:-$STORAGE_ROOT}}"
check_outside_git_worktree HOST_STORAGE_ROOT "$HOST_STORAGE_ROOT" || true

# JWT
if [[ -z "${JWT_SECRET:-}" ]]; then
    if [[ -f "$HOME/.medai_jwt_secret" ]]; then
        info "JWT_SECRET 未设置，但 ~/.medai_jwt_secret 文件存在（系统会自动读取）"
    else
        warn "JWT_SECRET 未设置且 ~/.medai_jwt_secret 不存在 — 每次重启会生成新密钥，导致现有 token 失效"
        info "  修复: echo \$(openssl rand -hex 32) > ~/.medai_jwt_secret"
    fi
fi

# ======================================================================
# 2. 服务连接检查
# ======================================================================
header "2. 服务连接"

# PostgreSQL
PG_DSN_VAL="${PG_DSN:-postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review}"
PG_HOST=$(echo "$PG_DSN_VAL" | sed -E 's|.*@([^:/]+).*|\1|')
PG_PORT=$(echo "$PG_DSN_VAL" | sed -E 's|.*:([0-9]+)/.*|\1|')
if command -v pg_isready &>/dev/null; then
    if pg_isready -h "$PG_HOST" -p "${PG_PORT:-5432}" -t 3 &>/dev/null; then
        pass "PostgreSQL 连接正常 ($PG_HOST:${PG_PORT:-5432})"
    else
        fail "PostgreSQL 连接失败 ($PG_HOST:${PG_PORT:-5432})"
        info "  修复: 确认 PostgreSQL 服务已启动，检查 PG_DSN 是否正确"
    fi
elif command -v psql &>/dev/null; then
    if psql "$PG_DSN_VAL" -c "SELECT 1" &>/dev/null; then
        pass "PostgreSQL 连接正常"
    else
        fail "PostgreSQL 连接失败"
    fi
else
    warn "未安装 pg_isready/psql，无法检查 PostgreSQL 连接"
    info "  修复: apt install -y postgresql-client"
fi

# Redis
REDIS_VAL="${REDIS_URL:-redis://127.0.0.1:6379}"
REDIS_HOST=$(echo "$REDIS_VAL" | sed -E 's|redis://([^:/]+).*|\1|')
REDIS_PORT=$(echo "$REDIS_VAL" | sed -E 's|redis://[^:]+:?([0-9]*).*|\1|')
REDIS_PORT="${REDIS_PORT:-6379}"
if command -v redis-cli &>/dev/null; then
    if redis-cli -h "$REDIS_HOST" -p "$REDIS_PORT" ping 2>/dev/null | grep -q PONG; then
        pass "Redis 连接正常 ($REDIS_HOST:$REDIS_PORT)"
    else
        fail "Redis 连接失败 ($REDIS_HOST:$REDIS_PORT)"
        info "  修复: 确认 Redis 服务已启动"
    fi
else
    # 尝试用 curl/nc 探测端口
    if (echo PING | nc -w 2 "$REDIS_HOST" "$REDIS_PORT" 2>/dev/null | grep -q PONG); then
        pass "Redis 端口可达 ($REDIS_HOST:$REDIS_PORT)"
    else
        warn "未安装 redis-cli，且端口探测失败 ($REDIS_HOST:$REDIS_PORT)"
        info "  修复: apt install -y redis-tools"
    fi
fi

# Qdrant
QDRANT_VAL="${QDRANT_URL:-}"
if [[ -n "$QDRANT_VAL" ]]; then
    check_url "${QDRANT_VAL}/healthz" "Qdrant" 5 || {
        info "  修复: 确认 Qdrant 服务已启动，检查 QDRANT_URL"
    }
else
    warn "QDRANT_URL 未设置，跳过 Qdrant 检查"
fi

# ======================================================================
# 3. LLM / Embedding API
# ======================================================================
header "3. API 可达性"

if [[ "$LLM_MOCK" != "true" ]]; then
    LLM_BASE="${LLM_API_BASE:-${OPENAI_BASE_URL:-}}"
    if [[ -n "$LLM_BASE" ]]; then
        # 尝试 /models 端点
        LLM_KEY="${LLM_API_KEY:-${OPENAI_API_KEY:-}}"
        if [[ -n "$LLM_KEY" ]]; then
            HTTP_CODE=$(curl -sf -o /dev/null -w "%{http_code}" \
                --connect-timeout 5 --max-time 10 \
                -H "Authorization: Bearer $LLM_KEY" \
                "${LLM_BASE}/models" 2>/dev/null || echo "000")
            if [[ "$HTTP_CODE" =~ ^2 ]]; then
                pass "LLM API 可达 (${LLM_BASE}/models → $HTTP_CODE)"
            elif [[ "$HTTP_CODE" == "401" || "$HTTP_CODE" == "403" ]]; then
                fail "LLM API 认证失败 ($HTTP_CODE) — 检查 LLM_API_KEY"
            elif [[ "$HTTP_CODE" == "000" ]]; then
                fail "LLM API 无法连接 ($LLM_BASE)"
                info "  修复: 检查网络连接和 LLM_API_BASE 地址"
            else
                warn "LLM API 返回 $HTTP_CODE ($LLM_BASE)"
            fi
        else
            warn "LLM_API_KEY 为空，跳过 API 认证检查"
        fi
    else
        warn "LLM_API_BASE 未设置，无法检查"
    fi
else
    info "LLM 模拟模式，跳过 API 检查"
fi

EMB_BASE="${EMBEDDING_API_BASE:-}"
if [[ -n "$EMB_BASE" ]]; then
    EMB_KEY="${EMBEDDING_API_KEY:-}"
    if [[ -n "$EMB_KEY" ]]; then
        HTTP_CODE=$(curl -sf -o /dev/null -w "%{http_code}" \
            --connect-timeout 5 --max-time 10 \
            -H "Authorization: Bearer $EMB_KEY" \
            "${EMB_BASE}/models" 2>/dev/null || echo "000")
        if [[ "$HTTP_CODE" =~ ^2 ]]; then
            pass "Embedding API 可达 ($HTTP_CODE)"
        elif [[ "$HTTP_CODE" == "000" ]]; then
            fail "Embedding API 无法连接 ($EMB_BASE)"
        else
            warn "Embedding API 返回 $HTTP_CODE"
        fi
    else
        warn "EMBEDDING_API_KEY 为空，跳过检查"
    fi
else
    warn "EMBEDDING_API_BASE 未设置，跳过 Embedding API 检查"
fi

# ======================================================================
# 4. 存储目录
# ======================================================================
header "4. 存储目录"

STORAGE="${STORAGE_ROOT:-$HOME/.yxdp2/storage}"
check_dir "$STORAGE" "存储根目录" || true
check_dir "$STORAGE/uploads" "上传文件目录" || true

for subdir in parsed reports artifacts sandbox_staged; do
    dir="$STORAGE/$subdir"
    if [[ -d "$dir" ]]; then
        check_dir "$dir" "$subdir" || true
    else
        info "$subdir 目录不存在 ($dir) — 首次使用时会自动创建"
    fi
done

# ======================================================================
# 5. Docker / Sandbox
# ======================================================================
header "5. Docker / Sandbox"

SANDBOX_BACKEND_VAL="${SANDBOX_BACKEND:-docker}"
info "Sandbox 后端: $SANDBOX_BACKEND_VAL"

if [[ "$SANDBOX_BACKEND_VAL" == "docker" ]]; then
    if check_cmd docker "Docker"; then
        if docker info &>/dev/null; then
            pass "Docker daemon 运行中"
        else
            fail "Docker daemon 未运行或当前用户无权限"
            info "  修复: systemctl start docker && usermod -aG docker \$(whoami)"
        fi

        SANDBOX_IMG="${SANDBOX_IMAGE:-skill-runtime:latest}"
        if docker image inspect "$SANDBOX_IMG" &>/dev/null; then
            pass "Sandbox 镜像存在: $SANDBOX_IMG"
        else
            fail "Sandbox 镜像不存在: $SANDBOX_IMG"
            info "  修复: docker build -f Dockerfile.sandbox -t $SANDBOX_IMG ."
        fi
    fi
elif [[ "$SANDBOX_BACKEND_VAL" == "nsjail" ]]; then
    NSJAIL_BIN_VAL="${NSJAIL_BIN:-/usr/local/bin/nsjail}"
    if [[ -x "$NSJAIL_BIN_VAL" ]]; then
        pass "nsjail 可执行: $NSJAIL_BIN_VAL"
    else
        fail "nsjail 不可执行: $NSJAIL_BIN_VAL"
    fi

    NSJAIL_CFG_VAL="${NSJAIL_CFG:-/etc/nsjail/skill-sandbox.cfg}"
    if [[ -f "$NSJAIL_CFG_VAL" ]]; then
        pass "nsjail 配置文件存在: $NSJAIL_CFG_VAL"
    else
        fail "nsjail 配置文件缺失: $NSJAIL_CFG_VAL"
    fi

    NSJAIL_ROOTFS_VAL="${NSJAIL_ROOTFS:-/opt/skill-runtime}"
    if [[ -d "$NSJAIL_ROOTFS_VAL" ]]; then
        pass "nsjail rootfs 存在: $NSJAIL_ROOTFS_VAL"
    else
        fail "nsjail rootfs 缺失: $NSJAIL_ROOTFS_VAL"
    fi
fi

# ======================================================================
# 6. 进程 / 服务状态
# ======================================================================
header "6. 服务状态"

# 检查方式：优先 docker-compose，其次 systemctl，最后进程检测
if command -v docker-compose &>/dev/null || docker compose version &>/dev/null 2>&1; then
    COMPOSE_CMD="docker compose"
    command -v docker-compose &>/dev/null && COMPOSE_CMD="docker-compose"

    for svc in backend frontend worker kb-worker scheduled-worker scheduler; do
        container=$($COMPOSE_CMD ps --format '{{.Name}}' 2>/dev/null | grep -E "[-_]${svc}[-_]" | head -1)
        if [[ -z "$container" ]]; then
            # 尝试用 docker ps 直接查找
            container=$(docker ps --format '{{.Names}}' 2>/dev/null | grep -E "[-_]${svc}[-_]" | head -1)
        fi
        if [[ -n "$container" ]]; then
            state=$(docker inspect --format '{{.State.Status}}' "$container" 2>/dev/null || echo "unknown")
            if [[ "$state" == "running" ]]; then
                pass "$svc 运行中 ($container)"
            else
                fail "$svc 状态异常: $state ($container)"
                info "  修复: docker compose up -d $svc"
            fi
        else
            warn "$svc 容器未找到"
            info "  修复: docker compose up -d $svc"
        fi
    done
else
    info "未检测到 docker compose，尝试检查本地进程"

    # Backend (uvicorn)
    if pgrep -f "uvicorn.*app.main" &>/dev/null; then
        pass "Backend (uvicorn) 运行中"
    else
        fail "Backend (uvicorn) 未运行"
        info "  修复: cd backend && uvicorn app.main:app --host 0.0.0.0 --port 8000"
    fi

    # Workers (arq)
    for worker_name in "app.worker" "app.kb_worker" "app.scheduled_worker"; do
        if pgrep -f "arq $worker_name" &>/dev/null; then
            pass "Worker ($worker_name) 运行中"
        else
            warn "Worker ($worker_name) 未运行"
            info "  修复: arq $worker_name.WorkerSettings"
        fi
    done
fi

# Backend API 健康检查
BACKEND_URL="${BACKEND_URL:-http://127.0.0.1:8000}"
check_url "$BACKEND_URL/health" "Backend API" 5 || {
    info "  修复: 检查 backend 容器日志 docker compose logs backend"
}

# Frontend
FRONTEND_URL="${FRONTEND_URL:-http://127.0.0.1:3000}"
check_url "$FRONTEND_URL" "Frontend" 5 || {
    info "  修复: 检查 frontend 容器日志 docker compose logs frontend"
}

# ======================================================================
# 7. Feature Flags
# ======================================================================
header "7. Feature Flags 状态"

declare -A FLAGS=(
    [FEATURE_CHAT]="AI 对话"
    [FEATURE_CHAT_ARTIFACTS]="对话 Artifact 渲染"
    [FEATURE_SKILL_MARKET]="技能市场"
    [FEATURE_SKILL_STUDIO]="Skill Studio"
    [FEATURE_MCP]="MCP 集成"
    [FEATURE_SCHEDULER]="定时任务调度器"
    [FEATURE_LINEARRAG]="LinearRAG 检索"
    [FEATURE_KB_FLEX_BINDING]="KB 灵活绑定"
    [CHAT_ORCHESTRATION_V2]="多技能编排 V2"
    [DEEP_AGENT_PLANNING]="Deep Agent 规划"
    [DEEP_AGENT_CONTEXT_COMPRESSION]="Deep Agent 上下文压缩"
    [RERANKER_ENABLED]="BGE 重排器"
    [VLM_OCR_ENABLED]="VLM OCR（在线）"
)

for flag in $(echo "${!FLAGS[@]}" | tr ' ' '\n' | sort); do
    val="${!flag:-}"
    label="${FLAGS[$flag]}"
    if [[ -z "$val" ]]; then
        info "$flag 未设置（使用默认值）— $label"
    elif [[ "$val" == "true" || "$val" == "1" ]]; then
        echo -e "  ${GREEN}[ON]${NC}  $flag — $label"
    else
        echo -e "  ${CYAN}[OFF]${NC} $flag — $label"
    fi
done

# ======================================================================
# 8. 常见配置错误检查
# ======================================================================
header "8. 配置一致性"

# CORS
CORS="${CORS_ALLOW_ORIGINS:-}"
if [[ -n "$CORS" ]]; then
    if echo "$CORS" | grep -q "127.0.0.1\|localhost"; then
        warn "CORS_ALLOW_ORIGINS 包含 localhost — 生产环境建议改为实际域名"
    else
        pass "CORS_ALLOW_ORIGINS 已配置: ${CORS:0:80}"
    fi
else
    warn "CORS_ALLOW_ORIGINS 未设置 — 使用默认值(localhost)，生产环境需要改为实际域名"
    info "  修复: 设置 CORS_ALLOW_ORIGINS=https://your-domain.com"
fi

# AUTH_DEBUG_MODE
if [[ "${AUTH_DEBUG_MODE:-}" == "true" ]]; then
    fail "AUTH_DEBUG_MODE=true — 生产环境必须关闭！任何人可伪造用户身份"
    info "  修复: 删除或设置 AUTH_DEBUG_MODE=false"
fi

# LLM_MOCK_MODE
if [[ "${LLM_MOCK_MODE:-}" == "true" ]]; then
    warn "LLM_MOCK_MODE=true — 所有 LLM 调用返回模拟数据，不适合生产环境"
fi

# MCP HMAC Secret
if [[ "${FEATURE_MCP:-}" == "true" && -z "${MCP_HMAC_SECRET:-}" ]]; then
    fail "FEATURE_MCP=true 但 MCP_HMAC_SECRET 未设置"
    info "  修复: 生成密钥 openssl rand -hex 32 并设置 MCP_HMAC_SECRET"
fi

# Sandbox host storage
if [[ "$SANDBOX_BACKEND_VAL" == "docker" && -z "${SANDBOX_HOST_STORAGE_ROOT:-}" ]]; then
    warn "SANDBOX_HOST_STORAGE_ROOT 未设置 — Sandbox 可能无法正确挂载存储卷"
    info "  修复: 设置 SANDBOX_HOST_STORAGE_ROOT 为宿主机上 STORAGE_ROOT 的绝对路径"
fi

# ======================================================================
# 总结
# ======================================================================
echo ""
echo -e "${BOLD}════════════════════════════════════════${NC}"
echo -e "${BOLD}  健康检查总结${NC}"
echo -e "${BOLD}════════════════════════════════════════${NC}"
echo -e "  ${GREEN}通过: $PASS${NC}"
echo -e "  ${YELLOW}警告: $WARN${NC}"
echo -e "  ${RED}失败: $FAIL${NC}"
echo ""

if [[ $FAIL -gt 0 ]]; then
    echo -e "  ${RED}${BOLD}存在 $FAIL 个失败项，请按上述提示修复后重新检查。${NC}"
    exit 1
elif [[ $WARN -gt 0 ]]; then
    echo -e "  ${YELLOW}${BOLD}有 $WARN 个警告项，建议检查是否需要处理。${NC}"
    exit 0
else
    echo -e "  ${GREEN}${BOLD}所有检查通过！${NC}"
    exit 0
fi
