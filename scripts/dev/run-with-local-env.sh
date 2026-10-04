#!/usr/bin/env bash
# Run one command with the local stack's environment (.env + backend/.env loaded
# the same way scripts/dev/lib-local-stack.sh does), without printing it.
# Purpose: let real-model evaluation scripts run without anyone reading the
# secret files. Usage: scripts/dev/run-with-local-env.sh <command> [args...]
set -Eeuo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
if [[ $# -eq 0 ]]; then
  echo "usage: $0 <command> [args...]" >&2
  exit 2
fi
set -a
# shellcheck disable=SC1091
source "$ROOT_DIR/.env"
# shellcheck disable=SC1091
[[ -f "$ROOT_DIR/backend/.env" ]] && source "$ROOT_DIR/backend/.env"
set +a
exec "$@"
