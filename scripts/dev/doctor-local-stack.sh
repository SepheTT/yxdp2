#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/dev/lib-local-stack.sh
source "$SCRIPT_DIR/lib-local-stack.sh"

main() {
  log "doctor is read-only; it will not start, stop, delete, reset, or prune anything"
  log "repo: $ROOT_DIR"
  if [[ -e "$HOME/.colima" ]]; then
    log "~/.colima -> $(canonical_path "$HOME/.colima")"
  else
    log "~/.colima missing"
  fi
  log "expected Colima home: $COLIMA_EXPECTED_HOME"
  check_colima_external_guard || true
  print_infra_status
  log "Ports:"
  print_port_status
  log "Host process PIDs:"
  print_pid_status
  print_document_distillation_status || true
  log "Sandbox orphan report:"
  "$SCRIPT_DIR/list-orphan-skill-sandboxes.sh" --summary-only || true
  check_sentinel_skill || true
}

main "$@"
