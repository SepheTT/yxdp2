#!/usr/bin/env bash
# Shared production guards for the optional Pi Agent Runtime service.

agent_runtime_enabled() {
  case "${AGENT_RUNTIME_ENABLED:-false}" in
    1|true|TRUE|True|yes|YES|on|ON) return 0 ;;
    *) return 1 ;;
  esac
}

configure_agent_runtime_compose_profile() {
  agent_runtime_enabled || return 0
  case ",${COMPOSE_PROFILES:-}," in
    *,agent-runtime,*) ;;
    ,,) export COMPOSE_PROFILES="agent-runtime" ;;
    *) export COMPOSE_PROFILES="${COMPOSE_PROFILES},agent-runtime" ;;
  esac
}

validate_agent_runtime_production_env() {
  local node_token="${AGENT_RUNTIME_NODE_SERVICE_TOKEN:-}"
  local python_token="${AGENT_RUNTIME_PYTHON_SERVICE_TOKEN:-}"
  local grant_key="${AGENT_RUNTIME_GRANT_DERIVATION_KEY:-}"
  case "${DEFAULT_AGENT_RUNTIME_FOR_NEW_SESSIONS:-legacy}" in
    legacy|pi_v1) ;;
    *) return 20 ;;
  esac
  if [[ "${DEFAULT_AGENT_RUNTIME_FOR_NEW_SESSIONS:-legacy}" == "pi_v1" ]]; then
    [[ -n "${DEFAULT_AGENT_PI_V1_USER_ALLOWLIST:-}" ]] || return 24
    # Phase 6A-6C authorizes only explicit canary user ids. Global activation is 6D.
    [[ "${DEFAULT_AGENT_PI_V1_USER_ALLOWLIST}" != "*" ]] || return 25
  fi
  agent_runtime_enabled || return 0

  [[ ${#node_token} -ge 32 ]] || return 21
  [[ ${#python_token} -ge 32 ]] || return 22
  [[ ${#grant_key} -ge 32 ]] || return 23

  local secret_file="${AGENT_RUNTIME_PG_DSN_SECRET_FILE:-${ROOT_DIR:?}/secrets/agent_runtime_pg_dsn}"
  if [[ "$secret_file" != /* ]]; then
    secret_file="${ROOT_DIR:?}/${secret_file#./}"
  fi
  export AGENT_RUNTIME_PG_DSN_SECRET_FILE="$secret_file"
  [[ -f "$secret_file" && ! -L "$secret_file" ]] || return 26
  python3 - "$secret_file" <<'PY' || return 27
import os
import stat
import sys
from pathlib import Path
from urllib.parse import urlsplit

path = Path(sys.argv[1])
meta = os.stat(path, follow_symlinks=False)
dsn = urlsplit(path.read_text(encoding="utf-8").strip())
valid = (
    meta.st_uid == 0
    and meta.st_gid == 10001
    and stat.S_IMODE(meta.st_mode) == 0o440
    and dsn.scheme in {"postgres", "postgresql"}
    and dsn.username == "agent_runtime_app"
    and bool(dsn.password)
    and dsn.path == "/pharmacy_review"
    and not dsn.fragment
)
raise SystemExit(0 if valid else 1)
PY
}

agent_runtime_bootstrap_schema() {
  agent_runtime_enabled || return 0
  ENV_FILE="${ENV_FILE:?}" "${ROOT_DIR:?}/scripts/bootstrap-agent-runtime-db-role.sh" --ensure-schema
}

agent_runtime_bootstrap_role_only() {
  agent_runtime_enabled || return 0
  ENV_FILE="${ENV_FILE:?}" "${ROOT_DIR:?}/scripts/bootstrap-agent-runtime-db-role.sh" --role-only
}

agent_runtime_verify_restored_schema() {
  agent_runtime_enabled || return 0
  ENV_FILE="${ENV_FILE:?}" "${ROOT_DIR:?}/scripts/bootstrap-agent-runtime-db-role.sh" --verify
}

verify_agent_runtime_topology() {
  agent_runtime_enabled || return 0
  local backend_id runtime_id backend_pid runtime_pid backend_net runtime_net
  backend_id="$(compose ps -q backend)"
  runtime_id="$(compose ps -q agent-runtime)"
  [[ -n "$backend_id" && -n "$runtime_id" ]] || return 31
  backend_pid="$(docker inspect -f '{{.State.Pid}}' "$backend_id")"
  runtime_pid="$(docker inspect -f '{{.State.Pid}}' "$runtime_id")"
  backend_net="$(readlink "/proc/$backend_pid/ns/net")"
  runtime_net="$(readlink "/proc/$runtime_pid/ns/net")"
  [[ -n "$backend_net" && "$backend_net" == "$runtime_net" ]] || return 32

  compose exec -T backend python - <<'PY' || return 33
import urllib.request
with urllib.request.urlopen("http://127.0.0.1:8091/readyz", timeout=5) as response:
    assert response.status == 200
PY
  compose exec -T agent-runtime node -e \
    "fetch('http://127.0.0.1:8000/health').then(r=>{if(!r.ok)process.exit(1)}).catch(()=>process.exit(1))" \
    || return 34
  compose exec -T backend python - <<'PY' || return 35
import os
import urllib.parse
import urllib.request

token = os.environ["AGENT_RUNTIME_PYTHON_SERVICE_TOKEN"]
url = "http://127.0.0.1:8000/internal/agent-runtime/v1/ready?" + urllib.parse.urlencode(
    {"runtime_profile": "default_agent_v1"}
)
request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
with urllib.request.urlopen(request, timeout=10) as response:
    assert response.status == 200
PY
}

verify_agent_runtime_container_contract() {
  agent_runtime_enabled || return 0
  local actual_keys expected_keys secret_stat
  actual_keys="$(compose exec -T agent-runtime sh -c "tr '\\000' '\\n' < /proc/1/environ" | cut -d= -f1 | sort -u)"
  expected_keys=$'AGENT_RUNTIME_ENABLED\nAGENT_RUNTIME_HOST\nAGENT_RUNTIME_LEASE_HEARTBEAT_MS\nAGENT_RUNTIME_LEASE_TTL_MS\nAGENT_RUNTIME_PG_DSN_FILE\nAGENT_RUNTIME_PG_POOL_MAX\nAGENT_RUNTIME_PG_SCHEMA\nAGENT_RUNTIME_PORT\nAGENT_RUNTIME_PYTHON_GATEWAY_URL\nAGENT_RUNTIME_PYTHON_SERVICE_TOKEN\nAGENT_RUNTIME_SERVICE_TOKEN\nAGENT_RUNTIME_TEST_ONLY_EFFECT_PROBE_ENABLED\nHOME\nHOSTNAME\nNODE_ENV\nNODE_VERSION\nPATH\nYARN_VERSION'
  [[ "$actual_keys" == "$expected_keys" ]] || return 41
  secret_stat="$(compose exec -T agent-runtime stat -c '%u:%g:%a:%F' /run/secrets/agent_runtime_pg_dsn)"
  [[ "$secret_stat" == "0:10001:440:regular file" ]] || return 42
}

agent_runtime_role_policy_hash() {
  printf '%s' 'LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION|CONNECT:pharmacy_review|OWNER:agent_runtime|PUBLIC_DML:none' \
    | sha256sum | awk '{print "sha256:" $1}'
}
