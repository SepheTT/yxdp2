#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
AGENT_RUNTIME_HOME="$ROOT_DIR/storage/agent-runtime-home"
# Freeze host paths before any .env is sourced; quote arguments once for the
# daemon command strings. Sourcing this library never prepares/writes HOME.
printf -v root_dir_quoted '%q' "$ROOT_DIR"
printf -v app_home_exec '%q ' python3 -B "$SCRIPT_DIR/with-local-home.py" \
  --root "$ROOT_DIR" --host-home "${HOME:-}" --
PIDS_DIR="$ROOT_DIR/storage/dev-processes"
LOG_DIR="$PIDS_DIR"
PG_DATA_DIR="${YXDP2_PG_DATA_DIR:-$ROOT_DIR/storage/dev-local/postgres}"
REDIS_DATA_DIR="${YXDP2_REDIS_DATA_DIR:-$ROOT_DIR/infra/redis}"
QDRANT_DATA_DIR="${YXDP2_QDRANT_DATA_DIR:-$ROOT_DIR/infra/qdrant}"
QDRANT_BIN="${YXDP2_QDRANT_BIN:-$ROOT_DIR/storage/dev-binaries/qdrant-v1.11.0/qdrant}"
COLIMA_EXPECTED_HOME="${YXDP2_COLIMA_HOME:-/Volumes/KIOXIA1T/colima}"
SENTINEL_SKILL_CODE="${YXDP2_SENTINEL_SKILL_CODE:-platform_default_agent_chat}"
PG_DSN="${YXDP2_PG_DSN:-postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review}"

APP_SERVICES=(
  ocr-adapter
  backend
  agent-runtime
  review-worker
  kb-worker
  patient-record-worker
  patient-record-facts-worker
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

# ── document-distillation queue identity ───────────────────────────────────
#
# Two worktrees running the same code used to share one hard-coded ARQ queue, so
# a stale worker from another checkout could claim a job this backend submitted
# and then abandon it. The run instance is the *path*, not the branch: branches
# move between checkouts, the filesystem location is what actually separates two
# running stacks.
#
# Frozen rule: runtime_id = "local-" + first 20 hex of SHA-256(realpath(ROOT_DIR)).
# Python never re-derives this; it only reads and validates what is injected
# here, so there is exactly one implementation of the local id.

document_distillation_runtime_id_for_path() {
  local path="$1"
  local canonical digest
  canonical="$(cd "$path" && pwd -P)"
  digest="$(printf '%s' "$canonical" | shasum -a 256 | cut -d' ' -f1 | cut -c1-20)"
  printf 'local-%s\n' "$digest"
}

document_distillation_runtime_id() {
  document_distillation_runtime_id_for_path "$ROOT_DIR"
}

document_distillation_queue_name_for_runtime_id() {
  printf 'arq:document_distillation:%s\n' "$1"
}

document_distillation_queue_name() {
  document_distillation_queue_name_for_runtime_id "$(document_distillation_runtime_id)"
}

document_distillation_job_prefix() {
  printf 'document-distillation:%s\n' "$(document_distillation_runtime_id)"
}

DOCUMENT_WORKER_PROCESS_PATTERN='app.document_distillation_worker.DocumentDistillationWorkerSettings'

# Read-only: enumerate every document worker on this machine, whichever worktree
# it belongs to. Never kills, never touches Redis.
document_distillation_worker_pids() {
  pgrep -f "$DOCUMENT_WORKER_PROCESS_PATTERN" 2>/dev/null | sort -un || true
}

process_cwd() {
  local pid="$1"
  lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -1 || true
}

document_distillation_identity_receipt() {
  local role="$1"
  printf '%s\n' "$PIDS_DIR/$role.identity.json"
}

# Reads one non-sensitive field out of a live identity receipt. Uses the system
# python3 and stdlib only, so doctor/status keep working without the backend
# virtualenv.
identity_receipt_field() {
  local file="$1"
  local field="$2"
  [[ -f "$file" ]] || return 1
  python3 -B - "$file" "$field" <<'PY' 2>/dev/null || return 1
import json
import sys

try:
    with open(sys.argv[1], encoding="utf-8") as handle:
        payload = json.load(handle)
except Exception:
    raise SystemExit(1)
value = payload.get(sys.argv[2])
if value is None:
    raise SystemExit(1)
print(value)
PY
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
  stop_port_listeners agent-runtime 8091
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
  python3 -B - "$port" <<'PY'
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
  python3 -B "$SCRIPT_DIR/spawn-daemon.py" \
    --cwd "$ROOT_DIR" \
    --pidfile "$PIDS_DIR/$name.pid" \
    --stdout "$LOG_DIR/$name.log" \
    --stderr "$LOG_DIR/$name.err.log" \
    -- env -u BASH_ENV -u ENV /bin/bash --noprofile --norc -e -c "$command" >/dev/null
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

# DOCUMENT_DISTILLATION_RUNTIME_ID is exported *last*, after both .env files are
# sourced: a checked-in or leftover value in .env would otherwise silently put
# this stack back on the shared legacy queue — or on another worktree's — while
# every script still reports the canonical path-derived namespace.
common_env='set -a; source .env; source backend/.env; set +a; export PATH="/opt/homebrew/opt/postgresql@16/bin:/opt/homebrew/opt/redis/bin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"; export PYTHONPATH=backend; export DOCUMENT_DISTILLATION_RUNTIME_ID='"$(document_distillation_runtime_id)"

agent_runtime_enabled() {
  local raw
  if [[ -n "${AGENT_RUNTIME_ENABLED+x}" ]]; then
    raw="$AGENT_RUNTIME_ENABLED"
  else
    raw="$(
      cd "$ROOT_DIR"
      set +u
      set -a
      [[ -f .env ]] && source .env
      [[ -f backend/.env ]] && source backend/.env
      set +a
      printf '%s' "${AGENT_RUNTIME_ENABLED:-false}"
    )"
  fi
  case "$raw" in
    1|true|TRUE|True|yes|YES|Yes|on|ON|On) return 0 ;;
    *) return 1 ;;
  esac
}

resolve_agent_runtime_toolchain() {
  local candidate node_binary npm_cli node_version npm_version toolchain_dir
  local -a candidates=()
  mkdir -p "$AGENT_RUNTIME_HOME"
  chmod 700 "$AGENT_RUNTIME_HOME"
  toolchain_dir="${AGENT_RUNTIME_TOOLCHAIN_DIR:-}"
  if [[ -z "$toolchain_dir" ]]; then
    toolchain_dir="$(
      cd "$ROOT_DIR"
      set +u
      set -a
      [[ -f .env ]] && source .env
      [[ -f backend/.env ]] && source backend/.env
      set +a
      printf '%s' "${AGENT_RUNTIME_TOOLCHAIN_DIR:-}"
    )"
  fi
  [[ -z "$toolchain_dir" ]] || candidates+=("$toolchain_dir")
  candidates+=("$ROOT_DIR/third_party/node/22.19.0-npm-10.9.3")
  if [[ -n "${HOME:-}" ]]; then
    for candidate in "$HOME"/.npm/_npx/*; do
      [[ -d "$candidate" ]] && candidates+=("$candidate")
    done
  fi
  for candidate in "${candidates[@]}"; do
    if [[ -x "$candidate/bin/node" && -f "$candidate/lib/node_modules/npm/bin/npm-cli.js" ]]; then
      node_binary="$candidate/bin/node"
      npm_cli="$candidate/lib/node_modules/npm/bin/npm-cli.js"
    elif [[ -x "$candidate/node_modules/node/bin/node" && -f "$candidate/node_modules/npm/bin/npm-cli.js" ]]; then
      node_binary="$candidate/node_modules/node/bin/node"
      npm_cli="$candidate/node_modules/npm/bin/npm-cli.js"
    else
      continue
    fi
    node_version="$(env -i HOME="$AGENT_RUNTIME_HOME" PATH="$PATH" "$node_binary" --version 2>/dev/null || true)"
    npm_version="$(env -i HOME="$AGENT_RUNTIME_HOME" PATH="$(dirname "$node_binary"):$PATH" \
      NO_UPDATE_NOTIFIER=1 "$node_binary" "$npm_cli" --version 2>/dev/null || true)"
    if [[ "$node_version" == "v22.19.0" && "$npm_version" == "10.9.3" ]]; then
      AGENT_RUNTIME_TOOLCHAIN_NODE="$node_binary"
      AGENT_RUNTIME_TOOLCHAIN_NPM_CLI="$npm_cli"
      return 0
    fi
  done
  die "locked Agent Runtime toolchain not found; set AGENT_RUNTIME_TOOLCHAIN_DIR to an offline Node 22.19.0/npm 10.9.3 bundle"
}

build_agent_runtime() {
  local runtime_home runtime_path toolchain_path
  runtime_home="$AGENT_RUNTIME_HOME"
  runtime_path="$PATH"
  resolve_agent_runtime_toolchain
  toolchain_path="$(dirname "$AGENT_RUNTIME_TOOLCHAIN_NODE"):$runtime_path"
  log "building Agent Runtime with locked Node 22.19.0/npm 10.9.3"
  (
    cd "$ROOT_DIR/agent-runtime"
    env -i HOME="$runtime_home" PATH="$toolchain_path" NO_UPDATE_NOTIFIER=1 \
      npm_config_offline=true npm_config_audit=false npm_config_fund=false \
      "$AGENT_RUNTIME_TOOLCHAIN_NODE" "$AGENT_RUNTIME_TOOLCHAIN_NPM_CLI" run build
  )
}

start_agent_runtime() {
  local command runtime_node_quoted runtime_home_quoted
  build_agent_runtime
  printf -v runtime_node_quoted '%q' "$AGENT_RUNTIME_TOOLCHAIN_NODE"
  printf -v runtime_home_quoted '%q' "$AGENT_RUNTIME_HOME"
  command="cd $root_dir_quoted && $common_env && \
runtime_home=$runtime_home_quoted; \
runtime_path=\"\$PATH\"; \
runtime_service_token=\"\${AGENT_RUNTIME_NODE_SERVICE_TOKEN:-\${AGENT_RUNTIME_SERVICE_TOKEN:-}}\"; \
runtime_python_service_token=\"\${AGENT_RUNTIME_PYTHON_SERVICE_TOKEN:-}\"; \
runtime_python_gateway_url=\"\${AGENT_RUNTIME_PYTHON_GATEWAY_URL:-http://127.0.0.1:8000}\"; \
runtime_pg_dsn=\"\${AGENT_RUNTIME_PG_DSN:-\${PG_DSN:-postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review}}\"; \
runtime_pg_schema=\"\${AGENT_RUNTIME_PG_SCHEMA:-agent_runtime}\"; \
runtime_pg_pool_max=\"\${AGENT_RUNTIME_PG_POOL_MAX:-10}\"; \
runtime_host=\"\${AGENT_RUNTIME_HOST:-127.0.0.1}\"; \
runtime_port=\"\${AGENT_RUNTIME_PORT:-8091}\"; \
runtime_lease_ttl_ms=\"\${AGENT_RUNTIME_LEASE_TTL_MS:-30000}\"; \
runtime_lease_heartbeat_ms=\"\${AGENT_RUNTIME_LEASE_HEARTBEAT_MS:-10000}\"; \
cd agent-runtime; \
exec env -i \
HOME=\"\$runtime_home\" PATH=\"\$runtime_path\" NODE_ENV=development \
AGENT_RUNTIME_ENABLED=true \
AGENT_RUNTIME_SERVICE_TOKEN=\"\$runtime_service_token\" \
AGENT_RUNTIME_PYTHON_GATEWAY_URL=\"\$runtime_python_gateway_url\" \
AGENT_RUNTIME_PYTHON_SERVICE_TOKEN=\"\$runtime_python_service_token\" \
AGENT_RUNTIME_PG_DSN=\"\$runtime_pg_dsn\" \
AGENT_RUNTIME_PG_SCHEMA=\"\$runtime_pg_schema\" \
AGENT_RUNTIME_PG_POOL_MAX=\"\$runtime_pg_pool_max\" \
AGENT_RUNTIME_HOST=\"\$runtime_host\" AGENT_RUNTIME_PORT=\"\$runtime_port\" \
AGENT_RUNTIME_LEASE_TTL_MS=\"\$runtime_lease_ttl_ms\" \
AGENT_RUNTIME_LEASE_HEARTBEAT_MS=\"\$runtime_lease_heartbeat_ms\" \
AGENT_RUNTIME_TEST_ONLY_EFFECT_PROBE_ENABLED=false \
$runtime_node_quoted dist/server.js"
  start_daemon agent-runtime "$command"
  wait_http "http://127.0.0.1:8091/readyz" "Agent Runtime" 120
}

start_host_apps() {
  stop_host_apps
  log "document distillation namespace: $(document_distillation_queue_name)"
  start_daemon ocr-adapter 'cd '"$root_dir_quoted"' && set -a; source .env; set +a; export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"; cd ocr-adapter && exec '"$app_home_exec"' ../backend/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8090'
  start_daemon backend 'cd '"$root_dir_quoted"' && '"$common_env"' && exec '"$app_home_exec"' backend/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload'
  wait_http "http://127.0.0.1:8090/ready" "OCR adapter" 90
  wait_http "http://127.0.0.1:8000/health" "Backend" 120
  if agent_runtime_enabled; then
    start_agent_runtime
  else
    log "Agent Runtime disabled (AGENT_RUNTIME_ENABLED=false)"
  fi
  start_daemon review-worker 'cd '"$root_dir_quoted"' && '"$common_env"' && exec '"$app_home_exec"' backend/.venv/bin/python -m arq app.worker.WorkerSettings'
  start_daemon kb-worker 'cd '"$root_dir_quoted"' && '"$common_env"' && exec '"$app_home_exec"' backend/.venv/bin/python -m arq app.kb_worker.KBWorkerSettings'
  start_daemon patient-record-worker 'cd '"$root_dir_quoted"' && '"$common_env"' && exec '"$app_home_exec"' backend/.venv/bin/python -m arq app.patient_record_worker.PatientRecordWorkerSettings'
  start_daemon patient-record-facts-worker 'cd '"$root_dir_quoted"' && '"$common_env"' && exec '"$app_home_exec"' backend/.venv/bin/python -m arq app.patient_record_worker.PatientRecordFactsWorkerSettings'
  start_daemon document-distillation-worker 'cd '"$root_dir_quoted"' && '"$common_env"' && exec '"$app_home_exec"' backend/.venv/bin/python -m arq app.document_distillation_worker.DocumentDistillationWorkerSettings'
  start_daemon external-worker 'cd '"$root_dir_quoted"' && '"$common_env"' && exec '"$app_home_exec"' backend/.venv/bin/python -m app.external.worker'
  start_daemon scheduled-worker 'cd '"$root_dir_quoted"' && '"$common_env"' && exec '"$app_home_exec"' backend/.venv/bin/python -m arq app.scheduled_worker.ScheduledWorkerSettings'
  start_daemon sandbox-build-worker 'cd '"$root_dir_quoted"' && '"$common_env"' && exec '"$app_home_exec"' backend/.venv/bin/python -m arq app.sandbox_build_worker.SandboxBuildWorkerSettings'
  start_daemon scheduler-main 'cd '"$root_dir_quoted"' && '"$common_env"' && exec '"$app_home_exec"' backend/.venv/bin/python -m app.scheduler_main'
  start_daemon frontend 'cd '"$root_dir_quoted"'/frontend && export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"; export NEXT_PUBLIC_API_BASE_URL="http://127.0.0.1:8000/api/v1"; export API_INTERNAL_URL="http://127.0.0.1:8000/api/v1"; exec '"$app_home_exec"' npm run dev'
}

wait_host_apps() {
  wait_http "http://127.0.0.1:8090/ready" "OCR adapter" 90
  wait_http "http://127.0.0.1:8000/health" "Backend" 120
  if agent_runtime_enabled; then
    wait_http "http://127.0.0.1:8091/readyz" "Agent Runtime" 120
  fi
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
  for port in 3000 5432 6379 6333 8000 8090 8091; do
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

# Read-only. Reports queue ownership; never kills a process, never writes Redis,
# never deletes a pidfile or a stale receipt.
print_document_distillation_status() {
  local runtime_id queue_name job_prefix canonical_root problems=()
  runtime_id="$(document_distillation_runtime_id)"
  queue_name="$(document_distillation_queue_name)"
  job_prefix="$(document_distillation_job_prefix)"
  canonical_root="$(cd "$ROOT_DIR" && pwd -P)"

  log "Document distillation queue identity:"
  printf '  worktree:   %s\n' "$canonical_root"
  printf '  runtime_id: %s\n' "$runtime_id"
  printf '  queue:      %s\n' "$queue_name"
  printf '  job_prefix: %s\n' "$job_prefix"

  local pid cwd class canonical_count=0 unknown_count=0 foreign_count=0
  local managed_pid canonical_pids=""
  managed_pid="$(pid_for document-distillation-worker)"
  printf '  document workers on this machine:\n'
  local any_worker=false
  for pid in $(document_distillation_worker_pids); do
    any_worker=true
    cwd="$(process_cwd "$pid")"
    if [[ -z "$cwd" ]]; then
      class="unknown"
      unknown_count=$((unknown_count + 1))
    elif [[ "$cwd" == "$canonical_root" ]]; then
      class="canonical"
      canonical_count=$((canonical_count + 1))
      canonical_pids="$canonical_pids $pid"
    else
      class="foreign"
      foreign_count=$((foreign_count + 1))
    fi
    printf '    pid=%-7s class=%-9s cwd=%s\n' "$pid" "$class" "${cwd:-<unreadable>}"
  done
  [[ "$any_worker" == true ]] || printf '    (none running)\n'
  if (( foreign_count > 0 )); then
    warn "$foreign_count document worker(s) from another worktree are running; namespaced isolation keeps them off $queue_name, but they are not managed here"
  fi
  if (( unknown_count > 0 )); then
    problems+=("document_worker_cwd_unreadable")
  fi
  if (( canonical_count > 1 )); then
    # One namespace, one managed worker. Two workers on the same queue means the
    # receipt can only bind to one of them and ownership is unproven.
    problems+=("multiple_canonical_document_workers")
  fi
  if [[ -n "$managed_pid" ]] && ! process_running "$managed_pid"; then
    problems+=("managed_document_worker_not_running")
  fi
  if [[ -n "$managed_pid" ]] && (( canonical_count > 0 )) \
    && [[ " $canonical_pids " != *" $managed_pid "* ]]; then
    problems+=("managed_document_worker_pid_not_attributable")
  fi

  # ARQ's own health key proves the queue is being served; it carries no pid,
  # cwd or commit, so it is supplementary evidence and never an identity proof.
  if redis_ready; then
    local backlog health_ttl
    backlog="$("$(redis_cli_bin)" -h 127.0.0.1 -p 6379 ZCARD "$queue_name" 2>/dev/null || echo "?")"
    health_ttl="$("$(redis_cli_bin)" -h 127.0.0.1 -p 6379 TTL "$queue_name:health-check" 2>/dev/null || echo "?")"
    printf '  queued jobs: %s    health-check ttl: %s\n' "$backlog" "$health_ttl"
    if [[ "$health_ttl" == "-2" ]]; then
      printf '  note: no live worker health key for this namespace\n'
    fi
  else
    printf '  queued jobs: (redis not ready)\n'
  fi

  local backend_pids backend_pid=""
  backend_pids="$(lsof -tiTCP:8000 -sTCP:LISTEN 2>/dev/null | sort -un | tr '\n' ' ' || true)"
  # `uvicorn --reload` keeps the listening socket open in both the reloader and
  # the app child; the receipt is written by whichever one runs the app, so the
  # receipt pid must be *one of* the current listeners.
  local receipt_backend_pid
  receipt_backend_pid="$(identity_receipt_field "$(document_distillation_identity_receipt backend)" pid || true)"
  if [[ -n "$receipt_backend_pid" && " $backend_pids " == *" $receipt_backend_pid "* ]]; then
    backend_pid="$receipt_backend_pid"
  elif [[ -n "$backend_pids" ]]; then
    problems+=("backend_receipt_not_bound_to_port_8000_listener")
  fi

  _print_identity_receipt_verdict backend "$backend_pid" "$runtime_id" "$queue_name" "$canonical_root" || problems+=("backend_receipt_unhealthy")
  _print_identity_receipt_verdict document-distillation-worker "$managed_pid" "$runtime_id" "$queue_name" "$canonical_root" || problems+=("worker_receipt_unhealthy")

  local backend_commit worker_commit
  backend_commit="$(identity_receipt_field "$(document_distillation_identity_receipt backend)" git_commit || true)"
  worker_commit="$(identity_receipt_field "$(document_distillation_identity_receipt document-distillation-worker)" git_commit || true)"
  if [[ -n "$backend_commit" && -n "$worker_commit" && "$backend_commit" != "$worker_commit" ]]; then
    problems+=("producer_worker_code_commit_mismatch")
  fi

  if (( ${#problems[@]} == 0 )); then
    printf '  verdict: healthy (producer and worker share %s)\n' "$queue_name"
    return 0
  fi
  printf '  verdict: unhealthy (%s)\n' "${problems[*]}"
  return 1
}

# Delegates to the same Python verifier the unit tests exercise, so the shell and
# the tests cannot drift on what makes a receipt trustworthy. Uses the system
# python3: the verifier is stdlib-only by design.
_print_identity_receipt_verdict() {
  local role="$1" pid="$2" runtime_id="$3" queue_name="$4" cwd="$5"
  local args=(--role "$role" --runtime-id "$runtime_id" --queue-name "$queue_name" --cwd "$cwd" --receipt-dir "$PIDS_DIR")
  [[ -n "$pid" ]] && args+=(--pid "$pid")
  local output status
  output="$(cd "$ROOT_DIR" && PYTHONPATH=backend python3 -B -m app.services.document_distillation_process_identity verify "${args[@]}" 2>/dev/null)"
  status=$?
  if [[ -z "$output" ]]; then
    printf '  %s receipt: unverifiable (verifier unavailable)\n' "$role"
    return 1
  fi
  printf '  %s receipt: %s\n' "$role" "$(printf '%s' "$output" | python3 -B -c 'import json,sys; d=json.load(sys.stdin); print("ok" if d["ok"] else "PROBLEMS " + ",".join(d["problems"]))' 2>/dev/null || printf '%s' "$output")"
  return $status
}

print_health_status() {
  log "Health:"
  curl -fsS --max-time 5 "http://127.0.0.1:8090/ready" 2>/dev/null || true
  printf '\n'
  curl -fsS --max-time 5 "http://127.0.0.1:8000/health" 2>/dev/null || true
  printf '\n'
  if port_is_open 8091; then
    curl -fsS --max-time 5 "http://127.0.0.1:8091/readyz" 2>/dev/null || true
    printf '\n'
  elif agent_runtime_enabled; then
    printf 'agent-runtime: enabled-but-not-ready\n'
  else
    printf 'agent-runtime: disabled\n'
  fi
  if curl -fsS --max-time 10 "http://127.0.0.1:3000/skill-studio?q=0603" >/dev/null 2>&1; then
    printf 'frontend: ok\n'
  else
    printf 'frontend: not-ready\n'
  fi
}
