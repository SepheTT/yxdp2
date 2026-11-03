#!/usr/bin/env bash
# Foreground frontend entry, with the same HOME boundary as the managed stack.
set -Eeuo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/lib-local-stack.sh"
exec python3 -B "$SCRIPT_DIR/with-local-home.py" \
  --root "$ROOT_DIR" --host-home "${HOME:-}" -- \
  npm --prefix "$ROOT_DIR/frontend" run dev
