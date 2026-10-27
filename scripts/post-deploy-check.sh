#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/docker-compose.prod.yml"
RERANKER_MODEL_COMPOSE_FILE="$ROOT_DIR/docker-compose.reranker-local.yml"
ENV_FILE="$ROOT_DIR/.env.production"
BASE_URL="${POST_DEPLOY_BASE_URL:-http://127.0.0.1}"
PROXY_URL="${POST_DEPLOY_PROXY_URL:-http://127.0.0.1:9000}"

log() {
  printf '[post-deploy-check] %s\n' "$*"
}

die() {
  printf '[post-deploy-check][error] %s\n' "$*" >&2
  exit 1
}

# shellcheck source=lib/ocr-backend-env.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/ocr-backend-env.sh"

compose() {
  (
    cd "$ROOT_DIR"
    local compose_files=(-f "$COMPOSE_FILE")
    if [[ -n "${RERANKER_LOCAL_MODEL_HOST_ROOT:-}" ]]; then
      compose_files+=(-f "$RERANKER_MODEL_COMPOSE_FILE")
    fi
    docker compose "${compose_files[@]}" --env-file "$ENV_FILE" "$@"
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
  [[ -f "$ENV_FILE" ]] || die "未找到 $ENV_FILE，请先生成并填写生产环境变量"
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
  if [[ -n "${RERANKER_LOCAL_MODEL_HOST_ROOT:-}" && ! -f "$RERANKER_MODEL_COMPOSE_FILE" ]]; then
    die "缺少本地重排模型挂载配置: $RERANKER_MODEL_COMPOSE_FILE"
  fi
  export INITIAL_ADMIN_USERNAME="${INITIAL_ADMIN_USERNAME:-admin}"
}

gate_ocr_backend_env() {
  # Provider-specific OCR env validation lives in scripts/lib/ocr-backend-env.sh
  # （return-style；此处包成 die 式门禁）。
  local _e
  _e="$(check_ocr_backend_env)" || die "$_e"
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

expected_services() {
  local services=(postgres redis qdrant ocr-adapter backend frontend worker document-distillation-worker kb-worker external-worker nginx)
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
  log "服务 $service => $state"
  case "$service" in
    postgres|redis|qdrant|ocr-adapter|backend|hmac-proxy)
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

check_services() {
  local service
  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    assert_service_ready "$service"
  done < <(expected_services)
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

check_ocr_adapter_ready() {
  log "检查 OCR Adapter /ready"
  compose exec -T ocr-adapter python -c "import json,urllib.request; d=json.load(urllib.request.urlopen('http://127.0.0.1:8090/ready', timeout=2)); assert d.get('status') == 'ready', d"
}

check_skill_runtime_image() {
  log "检查 skill-runtime 镜像"
  docker image inspect skill-runtime:latest >/dev/null 2>&1 || die "未找到 skill-runtime:latest"
}

check_http_health() {
  log "检查 $BASE_URL/health"
  curl -fsS "$BASE_URL/health" | python3 -c "import json,sys; d=json.load(sys.stdin); assert d.get('status') == 'ok', d"
}

check_features_endpoint() {
  local tmp
  tmp="$(mktemp)"
  trap 'rm -f "$tmp"' RETURN
  log "检查 $BASE_URL/api/v1/features"
  curl -fsS "$BASE_URL/api/v1/features" >"$tmp"
  python3 - "$tmp" <<'PY'
import json
import os
import sys

def env_true(value: str) -> bool:
    return value.lower() in {"1", "true", "yes", "on"}

payload = json.load(open(sys.argv[1], encoding="utf-8"))
expected = {
    "chat": env_true(os.environ.get("FEATURE_CHAT", "false")),
    "skill_studio": env_true(os.environ.get("FEATURE_SKILL_STUDIO", "false")),
    "mcp": env_true(os.environ.get("FEATURE_MCP", "false")),
    "scheduler": env_true(os.environ.get("FEATURE_SCHEDULER", "false")),
}

for key, expected_value in expected.items():
    actual = payload.get(key)
    if actual != expected_value:
        raise SystemExit(f"features mismatch: {key} expected={expected_value} actual={actual}")

if "kb_pdf_engine_router_enabled" not in payload:
    raise SystemExit("features payload missing kb_pdf_engine_router_enabled")
PY
  rm -f "$tmp"
  trap - RETURN
}

admin_login() {
  local payload_file response_file http_code token
  payload_file="$(mktemp)"
  response_file="$(mktemp)"
  trap 'rm -f "$payload_file" "$response_file"' RETURN
  python3 - "$payload_file" "$INITIAL_ADMIN_USERNAME" "$INITIAL_ADMIN_PASSWORD" <<'PY'
import json
import sys
from pathlib import Path

Path(sys.argv[1]).write_text(
    json.dumps({"username": sys.argv[2], "password": sys.argv[3]}, ensure_ascii=False),
    encoding="utf-8",
)
PY
  log "检查管理员登录" >&2
  http_code="$(
    curl -sS \
    -o "$response_file" \
    -w '%{http_code}' \
    -H 'Content-Type: application/json' \
    -d @"$payload_file" \
    "$BASE_URL/api/v1/auth/login"
  )"
  if [[ "$http_code" != "200" ]]; then
    warn_msg="管理员登录失败（HTTP $http_code）"
    if [[ -s "$response_file" ]]; then
      warn_msg="$warn_msg，响应如下：$(tr '\n' ' ' < "$response_file")"
    fi
    die "$warn_msg。若刚执行过 restore，优先检查恢复后的管理员密码是否与 .env.production 中的 INITIAL_ADMIN_PASSWORD 一致。"
  fi
  token="$(python3 - "$response_file" <<'PY'
import json
import sys

try:
    payload = json.load(open(sys.argv[1], encoding="utf-8"))
except json.JSONDecodeError as exc:
    raise SystemExit(f"invalid login response json: {exc}")
assert payload.get("success") is True, payload
token = payload.get("data", {}).get("token")
assert token, payload
print(token)
PY
)"
  printf '%s\n' "$token"
  rm -f "$payload_file" "$response_file"
  trap - RETURN
}

check_current_user() {
  local token="$1"
  local tmp
  tmp="$(mktemp)"
  trap 'rm -f "$tmp"' RETURN
  log "检查 /api/v1/auth/me"
  curl -fsS \
    -H "Authorization: Bearer $token" \
    "$BASE_URL/api/v1/auth/me" >"$tmp"
  python3 - "$tmp" "$INITIAL_ADMIN_USERNAME" <<'PY'
import json
import sys

payload = json.load(open(sys.argv[1], encoding="utf-8"))
assert payload.get("success") is True, payload
data = payload.get("data") or {}
assert data.get("role") == "admin", data
assert data.get("username") == sys.argv[2], data
PY
  rm -f "$tmp"
  trap - RETURN
}

check_seeded_skills() {
  local token="$1"
  local tmp
  tmp="$(mktemp)"
  trap 'rm -f "$tmp"' RETURN
  log "检查默认 skills 是否存在"
  curl -fsS \
    -H "Authorization: Bearer $token" \
    "$BASE_URL/api/v1/skills" >"$tmp"
  python3 - "$tmp" <<'PY'
import json
import sys

expected = {
    "stroke-med-v1",
    "pneumonia-med-v1",
    "ppi-med-v1",
    "abx-med-v1",
}
payload = json.load(open(sys.argv[1], encoding="utf-8"))
assert payload.get("success") is True, payload
items = payload.get("data")
assert isinstance(items, list), type(items)
codes = {item.get("skill_code") for item in items if isinstance(item, dict)}
missing = sorted(expected - codes)
if missing:
    raise SystemExit(f"missing default skills: {', '.join(missing)}")
print(f"default_skills_ok={len(expected)} total_skills={len(items)}")
PY
  rm -f "$tmp"
  trap - RETURN
}

check_frontend() {
  log "检查前端首页"
  curl -fsS "$BASE_URL/" >/dev/null
}

# 只读 SQL 检查：如果 external_skill_runs 里存在 status='accepted' 且 created_at
# 已经超过 10 分钟仍未被 external-worker 认领，说明 worker 缺失或 stuck — 必须
# FAIL，避免部署在「服务全绿但 worker 实际未消费」的状态下放行。
check_external_runs_not_stuck_accepted() {
  log "检查 external_skill_runs 没有长期停留 accepted 的 run"
  if ! compose exec -T backend python - <<'PY'
import sys

from app.core.database import fetch_one, get_conn

with get_conn() as conn:
    row = fetch_one(
        conn,
        """
        SELECT count(*) AS stuck_count
        FROM external_skill_runs
        WHERE status = 'accepted'
          AND created_at < now() - interval '10 minutes'
        """,
    )

stuck = (row or {}).get("stuck_count", 0) or 0
if stuck:
    print(f"stuck_accepted_external_runs={stuck}", file=sys.stderr)
    sys.exit(1)
print("stuck_accepted_external_runs=0")
PY
  then
    die "external_skill_runs 存在 status=accepted 且超过 10 分钟未认领的记录 — 优先检查 external-worker 是否常驻"
  fi
}

check_optional_modules() {
  if env_true "${FEATURE_MCP:-false}"; then
    log "检查 MCP 代理健康状态"
    if compose ps -q hmac-proxy >/dev/null 2>&1; then
      compose exec -T hmac-proxy python -c "import json,urllib.request; d=json.load(urllib.request.urlopen('http://127.0.0.1:9000/health', timeout=2)); assert d.get('status') == 'ok', d"
    else
      curl -fsS "$PROXY_URL/health" | python3 -c "import json,sys; d=json.load(sys.stdin); assert d.get('status') == 'ok', d"
    fi
  fi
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
  if [[ "${EVIDENCE_RERANK_STRATEGY:-hybrid}" != "llm" ]] && env_true "${EVIDENCE_RERANK_LLM_FALLBACK_ENABLED:-false}"; then
    die "EVIDENCE_RERANK_LLM_FALLBACK_ENABLED=true 会让 BGE 缺失时退回高成本 LLM rerank；生产请改为 false"
  fi
  log "检查 worker 内 BGE reranker 可加载"
  compose exec -T worker python -m app.cli.reranker_check --load-model
}

check_host_reranker_model_mount() {
  [[ -n "${RERANKER_LOCAL_MODEL_HOST_ROOT:-}" ]] || return 0
  local service
  for service in backend worker; do
    compose exec -T "$service" test -r /opt/medai/models/bge-reranker-v2-m3/model.safetensors \
      || die "$service cannot read the host-provided reranker model"
  done
  # The active setting can still be remote. Probe the local model directly so
  # an offline switch is known to work before this deployment is accepted.
  compose exec -T worker python - <<'PY'
import math
from FlagEmbedding import FlagReranker

model = FlagReranker("/opt/medai/models/bge-reranker-v2-m3", use_fp16=False)
score = model.compute_score([["检索兼容性检查", "检索兼容性检查"]], normalize=True)
if hasattr(score, "tolist"):
    score = score.tolist()
if isinstance(score, (list, tuple)):
    score = score[0]
assert math.isfinite(float(score)), "local reranker returned a non-finite score"
print("host-provided local reranker scoring ready")
PY
}

main() {
  require_command docker
  require_command curl
  require_command python3
  load_env
  gate_ocr_backend_env

  local token
  check_skill_runtime_image
  check_services
  check_postgres_memory_settings
  check_ocr_adapter_ready
  check_http_health
  check_features_endpoint
  token="$(admin_login)"
  check_current_user "$token"
  check_seeded_skills "$token"
  check_frontend
  check_optional_modules
  check_reranker_ready
  check_host_reranker_model_mount
  check_external_runs_not_stuck_accepted
  log "全部检查通过"
}

main "$@"
