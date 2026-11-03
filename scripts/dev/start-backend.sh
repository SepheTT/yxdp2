#!/usr/bin/env bash
# Start only the FastAPI backend against already-running local infra
# (Docker or native Postgres/Redis/Qdrant on the canonical ports).
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/dev/lib-local-stack.sh
source "$SCRIPT_DIR/lib-local-stack.sh"

require_env_files() {
  [[ -f "$ROOT_DIR/.env" ]] || die "missing $ROOT_DIR/.env (copy from .env.example)"
  [[ -f "$ROOT_DIR/backend/.env" ]] || die "missing $ROOT_DIR/backend/.env (copy from backend/.env.example)"
}

require_venv() {
  [[ -x "$ROOT_DIR/backend/.venv/bin/python" ]] || die \
    "missing backend/.venv; run: cd backend && python3 -m venv .venv && source .venv/bin/activate && pip install ."
}

require_infra() {
  postgres_ready || {
    show_port_owner 5432
    die "Postgres not ready at $PG_DSN (start docker compose postgres first)"
  }
  if ! "$(redis_cli_bin)" -h 127.0.0.1 -p 6379 ping 2>/dev/null | grep -q PONG; then
    show_port_owner 6379
    die "Redis not ready at 127.0.0.1:6379 (start docker compose redis first)"
  fi
  qdrant_ready || {
    show_port_owner 6333
    die "Qdrant not ready at 127.0.0.1:6333 (start docker compose qdrant first)"
  }
  log "infra ok: postgres / redis / qdrant"
}

start_backend_only() {
  ensure_dirs
  stop_pid_file backend
  stop_port_listeners backend 8000
  start_daemon backend \
    'cd '"$root_dir_quoted"' && '"$common_env"' && exec '"$app_home_exec"' backend/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload'
  wait_http "http://127.0.0.1:8000/health" "Backend" 120
}

main() {
  require_env_files
  require_venv
  require_infra
  assert_sentinel_skill
  start_backend_only
  log "backend ready: http://127.0.0.1:8000/health"
  log "logs: $LOG_DIR/backend.log / $LOG_DIR/backend.err.log"
}

main "$@"
