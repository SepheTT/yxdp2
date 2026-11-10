#!/usr/bin/env bash
set -euo pipefail
TASK_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$TASK_ROOT"
if [[ -z "${PYTHON_BIN:-}" ]]; then
  PYTHON_BIN="$TASK_ROOT/backend/.venv/bin/python"
  if [[ ! -x "$PYTHON_BIN" ]]; then
    TASK_COMMON="$(git rev-parse --path-format=absolute --git-common-dir)"
    PYTHON_BIN="$(dirname "$TASK_COMMON")/backend/.venv/bin/python"
  fi
fi
export PYTHONDONTWRITEBYTECODE=1
exec "$PYTHON_BIN" -B "$TASK_ROOT/scripts/dev/suite_runner.py" affected "$@"
