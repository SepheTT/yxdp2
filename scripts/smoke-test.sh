#!/usr/bin/env bash
# Quick smoke test for the production offline docker-compose deployment.
#
# This is intentionally lighter than post-deploy-check.sh:
# - verifies expected compose services are running/healthy
# - verifies nginx-exposed backend and frontend endpoints
# - verifies skill-runtime image exists
# - verifies BGE reranker loads when enabled
#
# Environment variables:
#   SMOKE_BASE_URL        default: http://127.0.0.1
#   SMOKE_ENV_FILE        default: .env.production
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/docker-compose.prod.yml"
ENV_FILE="${SMOKE_ENV_FILE:-$ROOT_DIR/.env.production}"
BASE_URL="${SMOKE_BASE_URL:-http://127.0.0.1}"

log() { printf '[smoke] %s\n' "$*"; }
die() { printf '[smoke][error] %s\n' "$*" >&2; exit 1; }

if [[ -f "$ENV_FILE" ]]; then
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a
else
  die "未找到环境文件: $ENV_FILE"
fi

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
  log "$service => $state"
  case "$service" in
    postgres|redis|qdrant|ocr-adapter|backend|hmac-proxy)
      [[ "$state" == "healthy" ]] || die "$service 未就绪，期望 healthy，实际 $state"
      ;;
    *)
      [[ "$state" == "running" || "$state" == "healthy" ]] || die "$service 未运行，实际 $state"
      ;;
  esac
}

check_json_status_ok() {
  local url="$1"
  curl -fsS "$url" | python3 -c "import json,sys; d=json.load(sys.stdin); assert d.get('status') == 'ok', d"
}

log "1) 检查 compose 服务状态"
while IFS= read -r service; do
  [[ -n "$service" ]] || continue
  assert_service_ready "$service"
done < <(expected_services)

log "2) 检查 OCR Adapter /ready"
compose exec -T ocr-adapter python -c "import json,urllib.request; d=json.load(urllib.request.urlopen('http://127.0.0.1:8090/ready', timeout=2)); assert d.get('status') == 'ready', d" >/dev/null

log "3) 检查 backend /health via nginx"
check_json_status_ok "$BASE_URL/health"

log "4) 检查 /api/v1/features via nginx"
curl -fsS "$BASE_URL/api/v1/features" >/dev/null

log "5) 检查前端首页 via nginx"
curl -fsS "$BASE_URL/" >/dev/null

log "6) 检查 skill-runtime 镜像"
docker image inspect "${SANDBOX_IMAGE:-skill-runtime:latest}" >/dev/null

if env_true "${RERANKER_ENABLED:-true}" && [[ "${EVIDENCE_RERANK_STRATEGY:-hybrid}" != "llm" ]]; then
  if env_true "${EVIDENCE_RERANK_LLM_FALLBACK_ENABLED:-false}"; then
    die "EVIDENCE_RERANK_LLM_FALLBACK_ENABLED=true 会在 BGE 缺失时退回高成本 LLM rerank"
  fi
  log "7) 检查 worker 内 BGE reranker 可加载"
  compose exec -T worker python -m app.cli.reranker_check --load-model >/dev/null
fi

log "Smoke test passed"
