#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/dev/lib-local-stack.sh
source "$SCRIPT_DIR/lib-local-stack.sh"

main() {
  log "standard mode: native local infra + native host app processes"
  log "Colima guard is read-only: no delete/reset/prune operations are used"
  start_infra
  wait_infra
  assert_sentinel_skill
  start_host_apps
  wait_host_apps
  print_pid_status
  print_health_status
  log "local stack ready: http://127.0.0.1:3000"
}

main "$@"
