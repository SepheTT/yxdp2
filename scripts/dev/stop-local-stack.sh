#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/dev/lib-local-stack.sh
source "$SCRIPT_DIR/lib-local-stack.sh"

main() {
  local stop_infra=false
  if [[ "${1:-}" == "--infra" || "${1:-}" == "--all" ]]; then
    stop_infra=true
  fi

  stop_host_apps
  if [[ "$stop_infra" == true ]]; then
    log "stopping managed native infra only; Colima VM and disk are preserved"
    stop_managed_native_infra
  else
    log "host app processes stopped; infra left running"
    log "use scripts/dev/stop-local-stack.sh --infra to also stop managed native postgres/redis/qdrant"
  fi
}

main "$@"
