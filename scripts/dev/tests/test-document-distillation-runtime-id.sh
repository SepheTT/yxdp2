#!/usr/bin/env bash
#
# Contract for the local document-distillation runtime id.
#
# Run with:
#   bash scripts/dev/tests/test-document-distillation-runtime-id.sh
#
# The runtime id is the only thing that keeps two worktrees off each other's ARQ
# queue, so the two properties that matter are: identical for one path, and
# different for two paths. It is derived in Bash and merely *validated* in
# Python, so this also pins the cross-language agreement — a drift between the
# shell derivation and the Python resolver would produce a producer and a worker
# that each believe they are isolated while sharing a queue.
#
# Strictly read-only: this test never starts or stops the local stack, never
# signals a process, and never touches the developer's Redis or database. It
# creates only temporary directories, which it removes.

set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEV_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$DEV_DIR/../.." && pwd)"

PASSED=0
FAILED=0
TMP_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/doc-distill-runtime-id.XXXXXX")"

cleanup() {
  rm -rf "$TMP_ROOT"
}
trap cleanup EXIT

ok() {
  PASSED=$((PASSED + 1))
  printf '  ok   %s\n' "$1"
}

fail() {
  FAILED=$((FAILED + 1))
  printf '  FAIL %s\n' "$1" >&2
  [[ $# -gt 1 ]] && printf '       %s\n' "$2" >&2
  return 0
}

assert_eq() {
  if [[ "$2" == "$3" ]]; then
    ok "$1"
  else
    fail "$1" "expected [$3] got [$2]"
  fi
}

assert_ne() {
  if [[ "$2" != "$3" ]]; then
    ok "$1"
  else
    fail "$1" "both values are [$2]"
  fi
}

assert_match() {
  if [[ "$2" =~ $3 ]]; then
    ok "$1"
  else
    fail "$1" "[$2] does not match /$3/"
  fi
}

# A fake worktree that only needs the pieces `lib-local-stack.sh` reads: its own
# copy of the library (ROOT_DIR is derived from the library's location) and the
# two env files `common_env` sources.
make_fake_worktree() {
  local root="$1"
  mkdir -p "$root/scripts/dev" "$root/backend" "$root/storage/dev-processes"
  cp "$DEV_DIR/lib-local-stack.sh" "$root/scripts/dev/lib-local-stack.sh"
  : >"$root/.env"
  : >"$root/backend/.env"
  ( cd "$root" && pwd -P )
}

runtime_id_of() {
  # A subshell per call: sourcing the library must not leak state into the test.
  ( source "$1/scripts/dev/lib-local-stack.sh" >/dev/null 2>&1; document_distillation_runtime_id )
}

echo "[1] one path always yields one id"
A_ROOT="$TMP_ROOT/worktree-a"
B_ROOT="$TMP_ROOT/worktree-b"
A_CANONICAL="$(make_fake_worktree "$A_ROOT")"
B_CANONICAL="$(make_fake_worktree "$B_ROOT")"
A_ID_1="$(runtime_id_of "$A_ROOT")"
A_ID_2="$(runtime_id_of "$A_ROOT")"
assert_eq "same path, same id across calls" "$A_ID_1" "$A_ID_2"
assert_match "id shape is local-<20 hex>" "$A_ID_1" '^local-[0-9a-f]{20}$'
assert_match "id satisfies the frozen validation pattern" "$A_ID_1" '^[a-z0-9][a-z0-9._-]{0,63}$'

echo "[2] two worktrees never share an id"
B_ID="$(runtime_id_of "$B_ROOT")"
assert_ne "different paths, different ids" "$A_ID_1" "$B_ID"
assert_ne "different queues" \
  "$( ( source "$A_ROOT/scripts/dev/lib-local-stack.sh" >/dev/null 2>&1; document_distillation_queue_name ) )" \
  "$( ( source "$B_ROOT/scripts/dev/lib-local-stack.sh" >/dev/null 2>&1; document_distillation_queue_name ) )"

echo "[3] the id follows the real filesystem path, not the way it was spelled"
SYMLINK_ROOT="$TMP_ROOT/link-to-a"
ln -s "$A_ROOT" "$SYMLINK_ROOT"
assert_eq "symlinked path resolves to the same id" \
  "$( ( source "$SYMLINK_ROOT/scripts/dev/lib-local-stack.sh" >/dev/null 2>&1; document_distillation_runtime_id ) )" \
  "$A_ID_1"

echo "[4] Bash derivation and the Python resolver agree"
PY_QUEUE="$(cd "$REPO_ROOT" && PYTHONPATH=backend python3 -c "
import sys
from app.services.document_distillation_queue_identity import resolve_queue_identity
identity = resolve_queue_identity(sys.argv[1])
print(identity.queue_name)
print(identity.job_id_prefix)
print(identity.payload_version)
" "$A_ID_1")"
PY_QUEUE_NAME="$(printf '%s\n' "$PY_QUEUE" | sed -n '1p')"
PY_JOB_PREFIX="$(printf '%s\n' "$PY_QUEUE" | sed -n '2p')"
PY_PAYLOAD_VERSION="$(printf '%s\n' "$PY_QUEUE" | sed -n '3p')"
assert_eq "queue name matches the Python resolver" \
  "$( ( source "$A_ROOT/scripts/dev/lib-local-stack.sh" >/dev/null 2>&1; document_distillation_queue_name ) )" \
  "$PY_QUEUE_NAME"
assert_eq "job prefix matches the Python resolver" \
  "$( ( source "$A_ROOT/scripts/dev/lib-local-stack.sh" >/dev/null 2>&1; document_distillation_job_prefix ) )" \
  "$PY_JOB_PREFIX"
assert_eq "a namespaced runtime id selects the v2 payload" "$PY_PAYLOAD_VERSION" "2"

echo "[5] illegal explicit values fail loudly instead of falling back"
for bogus in "Local-Upper" "has space" "-leading-dash" "$(printf 'x%.0s' {1..70})"; do
  if (cd "$REPO_ROOT" && PYTHONPATH=backend python3 -c "
import sys
from app.services.document_distillation_queue_identity import resolve_queue_identity
resolve_queue_identity(sys.argv[1])
" "$bogus" >/dev/null 2>&1); then
    fail "illegal runtime id [$bogus] must be rejected"
  else
    ok "illegal runtime id [$bogus] rejected"
  fi
done
UNSET_QUEUE="$(cd "$REPO_ROOT" && PYTHONPATH=backend python3 -c "
from app.services.document_distillation_queue_identity import resolve_queue_identity
identity = resolve_queue_identity('')
print(identity.queue_name, identity.job_id_prefix, identity.payload_version)
")"
assert_eq "unset keeps the legacy queue, job prefix and payload" \
  "$UNSET_QUEUE" "arq:document_distillation document-distillation 1"

echo "[6] common_env applies the path-derived id last"
# A stale or checked-in value in .env must lose: otherwise a stack believes it is
# isolated while its producer still submits to the shared legacy queue.
printf 'DOCUMENT_DISTILLATION_RUNTIME_ID=local-stale-from-dotenv\n' >"$A_ROOT/.env"
printf 'DOCUMENT_DISTILLATION_RUNTIME_ID=local-stale-from-backend-dotenv\n' >"$A_ROOT/backend/.env"
EFFECTIVE_ID="$(
  cd "$A_ROOT"
  # shellcheck disable=SC1091
  source "$A_ROOT/scripts/dev/lib-local-stack.sh" >/dev/null 2>&1
  eval "$common_env" >/dev/null 2>&1
  printf '%s' "$DOCUMENT_DISTILLATION_RUNTIME_ID"
)"
assert_eq "common_env wins over both .env files" "$EFFECTIVE_ID" "$A_ID_1"
: >"$A_ROOT/.env"
: >"$A_ROOT/backend/.env"

echo "[7] the status report is read-only"
snapshot_workers() {
  local pid
  for pid in $(pgrep -f 'app.document_distillation_worker.DocumentDistillationWorkerSettings' 2>/dev/null | sort -un || true); do
    printf '%s\t%s\n' "$pid" "$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p' | head -1)"
  done
}
snapshot_receipts() {
  local file
  for file in "$REPO_ROOT"/storage/dev-processes/*.identity.json; do
    [[ -e "$file" ]] || continue
    printf '%s\t%s\n' "$file" "$(shasum -a 256 "$file" | cut -d' ' -f1)"
  done
}
WORKERS_BEFORE="$(snapshot_workers)"
RECEIPTS_BEFORE="$(snapshot_receipts)"
(
  # Run the real reporter against the real repo; it must observe, not act.
  # shellcheck disable=SC1091
  source "$DEV_DIR/lib-local-stack.sh" >/dev/null 2>&1
  print_document_distillation_status
) >"$TMP_ROOT/status.out" 2>"$TMP_ROOT/status.err" || true
WORKERS_AFTER="$(snapshot_workers)"
RECEIPTS_AFTER="$(snapshot_receipts)"
assert_eq "document worker pids/cwd unchanged" "$WORKERS_AFTER" "$WORKERS_BEFORE"
assert_eq "identity receipts unchanged" "$RECEIPTS_AFTER" "$RECEIPTS_BEFORE"
if grep -qE '^  (runtime_id|queue|job_prefix):' "$TMP_ROOT/status.out"; then
  ok "status prints this worktree's runtime id, queue and job prefix"
else
  fail "status must print the runtime id, queue and job prefix" "$(cat "$TMP_ROOT/status.out")"
fi
if grep -q 'document workers on this machine' "$TMP_ROOT/status.out"; then
  ok "status enumerates document workers regardless of worktree"
else
  fail "status must enumerate document workers" "$(cat "$TMP_ROOT/status.out")"
fi

echo "[8] the report and the stop path never reach for a foreign process"
# Structural, deliberately not executed: running stop-local-stack.sh here would
# take down the developer's stack. What must hold is that stopping is driven by
# this worktree's own pidfiles and its own three app ports, never by a pattern
# match over every document worker on the machine.
function_body() {
  awk -v name="$2" '
    $0 ~ "^" name "\\(\\) \\{" { inside = 1; next }
    inside && /^\}$/ { inside = 0 }
    inside { print }
  ' "$1"
}

for observer in print_document_distillation_status document_distillation_worker_pids process_cwd identity_receipt_field _print_identity_receipt_verdict; do
  if function_body "$DEV_DIR/lib-local-stack.sh" "$observer" | grep -qE '(^|[^_[:alnum:]])(kill|pkill)([^_[:alnum:]]|$)'; then
    fail "$observer must not signal any process"
  else
    ok "$observer only observes"
  fi
done

# A foreign worktree's document worker is reachable neither by pidfile (its
# pidfile lives under *its* storage/dev-processes) nor by port (a worker binds
# none), so stopping must stay driven by exactly those two things.
STOP_BODY="$(function_body "$DEV_DIR/lib-local-stack.sh" stop_host_apps)"
if printf '%s' "$STOP_BODY" | grep -qE 'pgrep|pkill|document_distillation_worker_pids'; then
  fail "stop_host_apps must not pattern-match processes machine-wide" "$STOP_BODY"
else
  ok "stop_host_apps targets only its own pidfiles and app ports"
fi
STOP_PORTS="$(function_body "$DEV_DIR/lib-local-stack.sh" stop_app_port_listeners | grep -oE '[0-9]{4}' | sort -u | tr '\n' ' ')"
assert_eq "stop only reclaims this stack's own app ports" "$STOP_PORTS" "3000 8000 8090 "
for redis_command in $(grep -oE 'redis_cli_bin\)" -h 127\.0\.0\.1 -p 6379 [A-Z]+' "$DEV_DIR/lib-local-stack.sh" | awk '{print $NF}' | sort -u); do
  case "$redis_command" in
    PING|ZCARD|TTL|GET|EXISTS) ok "redis command $redis_command is read-only" ;;
    *) fail "non read-only redis command in the status path: $redis_command" ;;
  esac
done

printf '\n%s passed, %s failed\n' "$PASSED" "$FAILED"
[[ "$FAILED" -eq 0 ]]
