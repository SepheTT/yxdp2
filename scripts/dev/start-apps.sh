#!/usr/bin/env bash
# Start every host app process (OCR adapter, backend, agent runtime, workers,
# scheduler, frontend) against infra that is already running elsewhere
# (Docker Postgres/Redis/Qdrant on the canonical ports). Never starts infra.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/dev/lib-local-stack.sh
source "$SCRIPT_DIR/lib-local-stack.sh"

require_external_infra() {
  postgres_ready || { show_port_owner 5432; die "Postgres not ready at $PG_DSN (start docker postgres first)"; }
  # redis_ready only accepts a native redis-server listener; Docker's listener is OrbStack.
  "$(redis_cli_bin)" -h 127.0.0.1 -p 6379 ping 2>/dev/null | grep -q PONG || { show_port_owner 6379; die "Redis not ready at 127.0.0.1:6379 (start docker redis first)"; }
  qdrant_ready || { show_port_owner 6333; die "Qdrant not ready at 127.0.0.1:6333 (start docker qdrant first)"; }
  log "infra ok: postgres / redis / qdrant"
}

main() {
  require_external_infra
  assert_sentinel_skill
  start_host_apps
  wait_host_apps
  print_health_status
  log "apps ready: http://127.0.0.1:3000"
}

main "$@"
