#!/usr/bin/env bash
# Run one command with the local stack's environment (.env + backend/.env loaded
# the same way scripts/dev/lib-local-stack.sh does), without printing it.
# Purpose: let real-model evaluation scripts run without anyone reading the
# secret files. Usage: scripts/dev/run-with-local-env.sh <command> [args...]
set -Eeuo pipefail
local_stack_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
local_stack_host_home="${HOME:-}"
if [[ $# -eq 0 ]]; then
  echo "usage: $0 <command> [args...]" >&2
  exit 2
fi
set -a
# shellcheck disable=SC1091
source "$local_stack_root/.env"
# shellcheck disable=SC1091
[[ -f "$local_stack_root/backend/.env" ]] && source "$local_stack_root/backend/.env"
set +a
exec python3 -B "$local_stack_root/scripts/dev/with-local-home.py" \
  --root "$local_stack_root" --host-home "$local_stack_host_home" -- "$@"
