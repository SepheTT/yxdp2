#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
PIDS_DIR="$ROOT_DIR/storage/dev-processes"
LOG_DIR="$PIDS_DIR"
PG_DATA_DIR="${YXDP2_PG_DATA_DIR:-$ROOT_DIR/storage/dev-local/postgres}"
REDIS_DATA_DIR="${YXDP2_REDIS_DATA_DIR:-$ROOT_DIR/infra/redis}"
QDRANT_DATA_DIR="${YXDP2_QDRANT_DATA_DIR:-$ROOT_DIR/infra/qdrant}"
QDRANT_BIN="${YXDP2_QDRANT_BIN:-$ROOT_DIR/storage/dev-binaries/qdrant-v1.11.0/qdrant}"
COLIMA_EXPECTED_HOME="${YXDP2_COLIMA_HOME:-/Volumes/KIOXIA1T/colima}"
SENTINEL_SKILL_CODE="${YXDP2_SENTINEL_SKILL_CODE:-chart_qc_0603}"
PG_DSN="${YXDP2_PG_DSN:-postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review}"

APP_SERVICES=(
  ocr-adapter
  backend
  review-worker
  kb-worker
  document-distillation-worker
  external-worker
  scheduled-worker
  sandbox-build-worker
  scheduler-main
  frontend
)

HOST_NATIVE_INFRA=(
  postgres-local
  redis-local
  qdrant-local
)

export PATH="/opt/homebrew/opt/postgresql@16/bin:/opt/homebrew/opt/redis/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"

log() {
  printf '[yxdp2-dev] %s\n' "$*"
}

warn() {
  printf '[yxdp2-dev] WARN: %s\n' "$*" >&2
}

die() {
  printf '[yxdp2-dev] ERROR: %s\n' "$*" >&2
  exit 1
}

ensure_dirs() {
  mkdir -p "$PIDS_DIR" "$LOG_DIR" "$REDIS_DATA_DIR" "$QDRANT_DATA_DIR" "$(dirname "$PG_DATA_DIR")"
}

first_existing_executable() {
  local candidate
  for candidate in "$@"; do
    if [[ -x "$candidate" ]]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  return 1
}

postgres_bin() {
  if command -v postgres >/dev/null 2>&1; then
    command -v postgres
  else
    first_existing_executable /opt/homebrew/opt/postgresql@16/bin/postgres /opt/homebrew/bin/postgres \
      || die "postgres not found; install postgresql@16 or set PATH/YXDP2_PG_DATA_DIR"
  fi
}

pg_ctl_bin() {
  if command -v pg_ctl >/dev/null 2>&1; then
    command -v pg_ctl
  else
    first_existing_executable /opt/homebrew/opt/postgresql@16/bin/pg_ctl /opt/homebrew/bin/pg_ctl \
      || die "pg_ctl not found; install postgresql@16"
  fi
}

initdb_bin() {
  if command -v initdb >/dev/null 2>&1; then
    command -v initdb
  else
    first_existing_executable /opt/homebrew/opt/postgresql@16/bin/initdb /opt/homebrew/bin/initdb \
      || die "initdb not found; install postgresql@16"
  fi
}

createdb_bin() {
  if command -v createdb >/dev/null 2>&1; then
    command -v createdb
  else
    first_existing_executable /opt/homebrew/opt/postgresql@16/bin/createdb /opt/homebrew/bin/createdb \
      || die "createdb not found; install postgresql@16"
  fi
}

psql_bin() {
  if command -v psql >/dev/null 2>&1; then
    command -v psql
  else
    first_existing_executable /opt/homebrew/opt/postgresql@16/bin/psql /opt/homebrew/bin/psql \
      || die "psql not found; install postgresql@16"
  fi
}

redis_server_bin() {
  if command -v redis-server >/dev/null 2>&1; then
    command -v redis-server
  else
    first_existing_executable /opt/homebrew/opt/redis/bin/redis-server /opt/homebrew/bin/redis-server \
      || die "redis-server not found; install redis"
  fi
}

redis_cli_bin() {
  if command -v redis-cli >/dev/null 2>&1; then
    command -v redis-cli
  else
    first_existing_executable /opt/homebrew/opt/redis/bin/redis-cli /opt/homebrew/bin/redis-cli \
      || die "redis-cli not found; install redis"
  fi
}

qdrant_bin() {
  if [[ -x "$QDRANT_BIN" ]]; then
    printf '%s\n' "$QDRANT_BIN"
  elif command -v qdrant >/dev/null 2>&1; then
    command -v qdrant
  else
    die "qdrant binary not found at $QDRANT_BIN; set YXDP2_QDRANT_BIN"
  fi
}

canonical_path() {
  local path="$1"
  if [[ -L "$path" ]]; then
    local target
    target="$(readlink "$path")"
    if [[ "$target" != /* ]]; then
      target="$(cd "$(dirname "$path")" && cd "$(dirname "$target")" && pwd -P)/$(basename "$target")"
    fi
    printf '%s\n' "$target"
  elif [[ -e "$path" ]]; then
    cd "$path" && pwd -P
  else
    printf '%s\n' "$path"
  fi
}

check_colima_external_guard() {
  if [[ -e "$HOME/.colima" ]]; then
    local actual
    actual="$(canonical_path "$HOME/.colima")"
    if [[ "$actual" != "$COLIMA_EXPECTED_HOME" ]]; then
      warn "~/.colima points to $actual, expected $COLIMA_EXPECTED_HOME"
      return 1
    fi
    log "Colima guard OK: ~/.colima -> $actual"
    return 0
  fi
  warn "~/.colima missing; this script will not create, delete, reset, or prune Colima"
  return 1
}

process_running() {
  local pid="$1"
  [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null
}

descendant_pids() {
  local parent="$1"
  local child
  pgrep -P "$parent" 2>/dev/null | while read -r child; do
    printf '%s\n' "$child"
    descendant_pids "$child"
  done
}

stop_pid_tree() {
  local pid="$1"
  local descendants target
  [[ -n "$pid" ]] || return 0
  descendants="$(descendant_pids "$pid" | sort -u | tr '\n' ' ' || true)"
  kill -TERM -- "-$pid" 2>/dev/null || true
  for target in $descendants "$pid"; do
    kill "$target" 2>/dev/null || true
  done
  for _ in {1..20}; do
    local any_running=false
    for target in $descendants "$pid"; do
      if process_running "$target"; then
        any_running=true
        break
      fi
    done
    [[ "$any_running" == false ]] && return 0
    sleep 0.2
  done
  kill -KILL -- "-$pid" 2>/dev/null || true
  for target in $descendants "$pid"; do
    kill -9 "$target" 2>/dev/null || true
  done
}

pid_for() {
  local name="$1"
  local pidfile="$PIDS_DIR/$name.pid"
  [[ -f "$pidfile" ]] && sed -n '1p' "$pidfile" || true
}

stop_pid_file() {
  local name="$1"
  local pid pidfile
  pidfile="$PIDS_DIR/$name.pid"
  pid="$(pid_for "$name")"
  if process_running "$pid"; then
    log "stopping $name pid=$pid"
    stop_pid_tree "$pid"
  fi
  rm -f "$pidfile"
}

stop_port_listeners() {
  local label="$1"
  local port="$2"
  local pid
  for pid in $(lsof -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null | sort -u || true); do
    log "stopping stale $label listener on 127.0.0.1:$port pid=$pid"
    stop_pid_tree "$pid"
  done
}

stop_app_port_listeners() {
  stop_port_listeners ocr-adapter 8090
  stop_port_listeners backend 8000
  stop_port_listeners frontend 3000
}

stop_host_apps() {
  ensure_dirs
  for name in "${APP_SERVICES[@]}"; do
    stop_pid_file "$name"
  done
  stop_app_port_listeners
}

stop_managed_native_infra() {
  ensure_dirs
  for name in "${HOST_NATIVE_INFRA[@]}"; do
    stop_pid_file "$name"
  done
}

port_is_open() {
  local port="$1"
  python3 - "$port" <<'PY'
import socket
import sys
port = int(sys.argv[1])
s = socket.socket()
s.settimeout(0.3)
ok = s.connect_ex(("127.0.0.1", port)) == 0
s.close()
raise SystemExit(0 if ok else 1)
PY
}

show_port_owner() {
  local port="$1"
  lsof -nP -iTCP:"$port" -sTCP:LISTEN 2>/dev/null || true
}

start_daemon() {
  local name="$1"
  local command="$2"
  ensure_dirs
  stop_pid_file "$name"
  log "starting $name"
  python3 "$SCRIPT_DIR/spawn-daemon.py" \
    --cwd "$ROOT_DIR" \
    --pidfile "$PIDS_DIR/$name.pid" \
    --stdout "$LOG_DIR/$name.log" \
    --stderr "$LOG_DIR/$name.err.log" \
    -- /bin/zsh -lc "$command" >/dev/null
}

wait_http() {
  local url="$1"
  local label="$2"
  local timeout="${3:-60}"
  local start
  start="$(date +%s)"
  until curl -fsS --max-time 5 "$url" >/dev/null 2>&1; do
    if (( "$(date +%s)" - start > timeout )); then
      die "$label not ready at $url"
    fi
    sleep 1
  done
  log "$label ready: $url"
}

wait_port() {
  local port="$1"
  local label="$2"
  local timeout="${3:-60}"
  local start
  start="$(date +%s)"
  until port_is_open "$port"; do
    if (( "$(date +%s)" - start > timeout )); then
      die "$label port $port not open"
    fi
    sleep 1
  done
  log "$label port ready: $port"
}

postgres_ready() {
  PGCONNECT_TIMEOUT=2 "$(psql_bin)" "$PG_DSN" -t -A -c "select 1;" >/dev/null 2>&1
}

postgres_server_ready() {
  PGCONNECT_TIMEOUT=2 "$(psql_bin)" "postgresql://postgres:postgres@127.0.0.1:5432/postgres" -t -A -c "select 1;" >/dev/null 2>&1
}

redis_ready() {
  redis_listener_is_expected \
    && "$(redis_cli_bin)" -h 127.0.0.1 -p 6379 ping 2>/dev/null | grep -q PONG
}

redis_listener_pids() {
  lsof -tiTCP:6379 -sTCP:LISTEN 2>/dev/null || true
}

redis_listener_is_expected() {
  local listener_pids pid command_line command_path
  listener_pids="${1-}"
  if [[ -z "$listener_pids" ]]; then
    listener_pids="$(redis_listener_pids)"
  fi
  [[ -n "$listener_pids" ]] || return 1
  for pid in $listener_pids; do
    command_line="$(ps -p "$pid" -o comm= 2>/dev/null || true)"
    command_path="${command_line%% *}"
    if [[ "${command_path##*/}" != "redis-server" ]]; then
      return 1
    fi
  done
  return 0
}

wait_redis() {
  local timeout="${1:-30}"
  local start
  start="$(date +%s)"
  until redis_ready; do
    local listener_pids
    listener_pids="$(redis_listener_pids)"
    if [[ -n "$listener_pids" ]] && ! redis_listener_is_expected "$listener_pids"; then
      show_port_owner 6379
      die "port 6379 is owned by an unexpected process"
    fi
    if (( "$(date +%s)" - start > timeout )); then
      show_port_owner 6379
      die "Redis did not become ready within ${timeout}s"
    fi
    sleep 1
  done
  log "Redis ready: 127.0.0.1:6379"
}

qdrant_ready() {
  curl -fsS --max-time 5 "http://127.0.0.1:6333/healthz" >/dev/null 2>&1
}

init_postgres_if_needed() {
  if [[ -f "$PG_DATA_DIR/PG_VERSION" ]]; then
    return
  fi
  log "initializing local Postgres data dir: $PG_DATA_DIR"
  "$(initdb_bin)" -D "$PG_DATA_DIR" --username=postgres --auth-local=trust --auth-host=trust >/dev/null
}

ensure_postgres_database() {
  if PGCONNECT_TIMEOUT=2 "$(psql_bin)" "postgresql://postgres:postgres@127.0.0.1:5432/postgres" -t -A \
    -c "select 1 from pg_database where datname='pharmacy_review';" 2>/dev/null | grep -q 1; then
    return
  fi
  log "creating local database pharmacy_review"
  "$(createdb_bin)" -h 127.0.0.1 -p 5432 -U postgres pharmacy_review
}

start_postgres() {
  if port_is_open 5432; then
    postgres_ready || postgres_server_ready || {
      show_port_owner 5432
      die "port 5432 is open but not the expected local Postgres"
    }
    ensure_postgres_database
    postgres_ready || die "Postgres is reachable but $PG_DSN is not ready"
    log "Postgres already ready on 127.0.0.1:5432"
    return
  fi
  init_postgres_if_needed
  start_daemon postgres-local 'exec '"$(postgres_bin)"' -D '"$PG_DATA_DIR"' -p 5432 -c listen_addresses=127.0.0.1'
  wait_port 5432 "Postgres" 90
  postgres_server_ready || die "Postgres started but server-level readiness failed"
  ensure_postgres_database
  postgres_ready || die "Postgres started but $PG_DSN is not reachable"
}

start_redis() {
  if port_is_open 6379; then
    wait_redis 30
    return
  fi
  mkdir -p "$REDIS_DATA_DIR"
  start_daemon redis-local 'exec '"$(redis_server_bin)"' --bind 127.0.0.1 --port 6379 --dir '"$REDIS_DATA_DIR"' --appendonly yes --daemonize no'
  wait_redis 30
}

start_qdrant() {
  if port_is_open 6333; then
    qdrant_ready || {
      show_port_owner 6333
      die "port 6333 is open but Qdrant health failed"
    }
    log "Qdrant already ready on 127.0.0.1:6333"
    return
  fi
  mkdir -p "$QDRANT_DATA_DIR"
  start_daemon qdrant-local 'export QDRANT__SERVICE__HOST=127.0.0.1; export QDRANT__SERVICE__HTTP_PORT=6333; export QDRANT__SERVICE__GRPC_PORT=6334; export QDRANT__STORAGE__STORAGE_PATH='"$QDRANT_DATA_DIR"'; exec '"$(qdrant_bin)"' --disable-telemetry'
  wait_http "http://127.0.0.1:6333/healthz" "Qdrant" 60
}

start_infra() {
  ensure_dirs
  check_colima_external_guard || true
  start_postgres
  start_redis
  start_qdrant
}

wait_infra() {
  log "waiting for native infra services"
  postgres_ready || die "Postgres not ready at $PG_DSN"
  redis_ready || die "Redis not ready at 127.0.0.1:6379"
  qdrant_ready || die "Qdrant not ready at 127.0.0.1:6333"
}

check_sentinel_skill() {
  local result
  result="$(PGCONNECT_TIMEOUT=3 "$(psql_bin)" "$PG_DSN" -t -A \
    -c "select skill_id || '|' || skill_name || '|' || status from skills where skill_code='${SENTINEL_SKILL_CODE}' limit 1;" 2>/dev/null || true)"
  if [[ -z "$result" ]]; then
    warn "sentinel skill ${SENTINEL_SKILL_CODE} not found in local DB"
    return 1
  fi
  log "DB sentinel OK: $result"
}

assert_sentinel_skill() {
  check_sentinel_skill || die "refusing to start against the wrong/old DB"
}

common_env='set -a; source .env; source backend/.env; set +a; export PATH="/opt/homebrew/opt/postgresql@16/bin:/opt/homebrew/opt/redis/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"; export PYTHONPATH=backend'

start_host_apps() {
  stop_host_apps
  start_daemon ocr-adapter 'cd '"$ROOT_DIR"' && set -a; source .env; set +a; export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"; cd ocr-adapter && exec ../backend/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8090'
  start_daemon backend 'cd '"$ROOT_DIR"' && '"$common_env"' && exec backend/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload'
  start_daemon review-worker 'cd '"$ROOT_DIR"' && '"$common_env"' && exec backend/.venv/bin/python -m arq app.worker.WorkerSettings'
  start_daemon kb-worker 'cd '"$ROOT_DIR"' && '"$common_env"' && exec backend/.venv/bin/python -m arq app.kb_worker.KBWorkerSettings'
  start_daemon document-distillation-worker 'cd '"$ROOT_DIR"' && '"$common_env"' && exec backend/.venv/bin/python -m arq app.document_distillation_worker.DocumentDistillationWorkerSettings'
  start_daemon external-worker 'cd '"$ROOT_DIR"' && '"$common_env"' && exec backend/.venv/bin/python -m app.external.worker'
  start_daemon scheduled-worker 'cd '"$ROOT_DIR"' && '"$common_env"' && exec backend/.venv/bin/python -m arq app.scheduled_worker.ScheduledWorkerSettings'
  start_daemon sandbox-build-worker 'cd '"$ROOT_DIR"' && '"$common_env"' && exec backend/.venv/bin/python -m arq app.sandbox_build_worker.SandboxBuildWorkerSettings'
  start_daemon scheduler-main 'cd '"$ROOT_DIR"' && '"$common_env"' && exec backend/.venv/bin/python -m app.scheduler_main'
  start_daemon frontend 'cd '"$ROOT_DIR"'/frontend && export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"; export NEXT_PUBLIC_API_BASE_URL="http://127.0.0.1:8000/api/v1"; export API_INTERNAL_URL="http://127.0.0.1:8000/api/v1"; exec npm run dev'
}

wait_host_apps() {
  wait_http "http://127.0.0.1:8090/ready" "OCR adapter" 90
  wait_http "http://127.0.0.1:8000/health" "Backend" 120
  wait_http "http://127.0.0.1:3000/skill-studio?q=0603" "Frontend" 120
}

print_pid_status() {
  local name pid status
  for name in "${HOST_NATIVE_INFRA[@]}" "${APP_SERVICES[@]}"; do
    pid="$(pid_for "$name")"
    if process_running "$pid"; then
      status="RUNNING"
    else
      status="not-running"
    fi
    printf '%-22s %-12s %s\n' "$name" "$status" "${pid:-}"
  done
}

print_port_status() {
  local port
  for port in 3000 5432 6379 6333 8000 8090; do
    if port_is_open "$port"; then
      printf '[port] %s open\n' "$port"
      show_port_owner "$port" | sed 's/^/[port-owner] /'
    else
      printf '[port] %s closed\n' "$port"
    fi
  done
}

print_infra_status() {
  log "Native infra:"
  if postgres_ready; then
    printf '  postgres: ready (%s)\n' "$PG_DSN"
  else
    printf '  postgres: not-ready (%s)\n' "$PG_DSN"
  fi
  if redis_ready; then
    printf '  redis: ready (127.0.0.1:6379)\n'
  else
    printf '  redis: not-ready (127.0.0.1:6379)\n'
  fi
  if qdrant_ready; then
    printf '  qdrant: ready (127.0.0.1:6333)\n'
  else
    printf '  qdrant: not-ready (127.0.0.1:6333)\n'
  fi
}

print_health_status() {
  log "Health:"
  curl -fsS --max-time 5 "http://127.0.0.1:8090/ready" 2>/dev/null || true
  printf '\n'
  curl -fsS --max-time 5 "http://127.0.0.1:8000/health" 2>/dev/null || true
  printf '\n'
  if curl -fsS --max-time 10 "http://127.0.0.1:3000/skill-studio?q=0603" >/dev/null 2>&1; then
    printf 'frontend: ok\n'
  else
    printf 'frontend: not-ready\n'
  fi
}
