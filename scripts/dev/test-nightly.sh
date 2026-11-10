#!/usr/bin/env bash
set -euo pipefail
TASK_BIN="$(cd "$(dirname "$0")" && pwd)"
exec /usr/bin/python3 -B "$TASK_BIN/test_nightly.py" "$@"
