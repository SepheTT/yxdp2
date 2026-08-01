#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/dev/lib-local-stack.sh
source "$SCRIPT_DIR/lib-local-stack.sh"

main() {
  check_colima_external_guard || true
  print_infra_status
  log "Ports:"
  print_port_status
  log "Host process PIDs:"
  print_pid_status
  print_document_distillation_status || true
  check_sentinel_skill || true
  print_health_status
}

main "$@"
