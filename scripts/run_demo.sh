#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ALLOW_DIRTY=0

for arg in "$@"; do
  case "$arg" in
    --allow-dirty)
      ALLOW_DIRTY=1
      ;;
    --help|-h)
      cat <<'EOF'
Usage: scripts/run_demo.sh [--allow-dirty]

Runs chart-qc demo preflight in a dedicated worktree flow.
EOF
      exit 0
      ;;
  esac
done

CMD=(python3 -m app.qc_runtime.dirty_preflight)
if [[ "$ALLOW_DIRTY" -eq 1 ]]; then
  CMD+=(--allow-dirty)
fi

cd "$ROOT/backend"
"${CMD[@]}"
echo "demo preflight passed"
