#!/usr/bin/env bash
# MEDAI_COMPOSE_ARGS replaces the default -f argument; parse quoting, never eval.
compose() {
  (
    cd "$ROOT_DIR"
    if [[ -z "${MEDAI_COMPOSE_ARGS:-}" ]]; then
      docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" "$@"
      return
    fi
    local parsed arg
    local args=()
    parsed="$(python3 - <<'PY'
import os
import shlex
import sys
try:
    args = shlex.split(os.environ['MEDAI_COMPOSE_ARGS'])
    if not args or any(not arg or '\n' in arg or '\r' in arg or '\0' in arg for arg in args):
        raise ValueError()
except ValueError:
    sys.exit('MEDAI_COMPOSE_ARGS: invalid argument quoting or empty/multiline argument')
print('\n'.join(args))
PY
    )" || return 1
    while IFS= read -r arg; do args+=("$arg"); done <<< "$parsed"
    docker compose "${args[@]}" --env-file "$ENV_FILE" "$@"
  )
}
