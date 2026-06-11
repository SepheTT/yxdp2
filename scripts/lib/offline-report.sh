# shellcheck shell=bash
# =============================================================================
# Shared JSON report helpers for hospital offline deployment scripts
# (hospital-offline-install.sh / hospital-offline-import-seed.sh /
#  hospital-offline-verify.sh). Sourced, not executed.
#
# Unified report envelope (Phase 1 PR2), every report must contain:
#   schema_version / created_at / environment="hospital-offline" /
#   deploy_dir / delivery_dir / ok / warnings / blockers / next_actions
#   plus stages_completed / failed_stage for failure attribution.
#
# Hard rules:
#   - Reports must also be written on FAILURE (callers wire die() and an ERR
#     trap into offline_report_die / offline_report_on_unexpected_error).
#   - Reports must NEVER contain key/token/password/SETTINGS_ENCRYPTION_KEY
#     plaintext. Allowed: configured-or-not booleans, masked previews
#     (sk-...abcd), hashes, provider names, paths, commits, SHAs, service
#     states. Callers must not put env-file contents into report fields.
#   - JSON is always rendered by python3 json.dumps from environment
#     variables; shell never concatenates JSON strings.
#
# Storage publication (read by the PR6 read-only status UI):
#   - Every report is best-effort copied to ${STORAGE_HOST_PATH}/offline-reports/.
#   - IMPORTANT: the directory MUST be named "offline-reports". Never rename it
#     to "reports": ${STORAGE_HOST_PATH}/reports is inside the restore.sh
#     storage clear whitelist (clear_storage_paths) and would be wiped on
#     rollback, losing all delivery receipts.
#   - Publication is best-effort: when the storage root does not exist or is
#     not writable (e.g. install failed early), only a warning + stdout hint
#     is emitted; a successful step is never re-judged as failed.
#   - Retention: keep the newest OFFLINE_REPORT_RETENTION (default 30) files
#     per report kind in the storage dir; the manifest keeps only the latest
#     copy (single overwritten file).
#
# Contract with the sourcing script (set before offline_report_init):
#   OFFLINE_REPORT_KIND     e.g. install | import | verify
#   OFFLINE_REPORT_SCHEMA   e.g. offline-install-report/v1
#   DELIVERY_DIR, DEPLOY_DIR
# Optional:
#   REPORT_DIR              default: $DELIVERY_DIR/reports
#   HOSPITAL_ENV            used as STORAGE_HOST_PATH fallback source
#   offline_report_build_extra  function printing a JSON object with
#                               script-specific fields (merged top-level)
#
# Exported API (what callers may use; everything else is lib-internal):
#   report_stage / report_warn / report_blocker / report_next
#   offline_report_write / offline_report_die / offline_report_on_unexpected_error
#   offline_manifest_publish / offline_manifest_sync_check
#   offline_sha256_file / offline_env_value
# Standard wiring (three lines):
#   . "$SCRIPT_DIR/lib/offline-report.sh"
#   offline_report_init
#   trap offline_report_on_unexpected_error ERR
# Note: bash has a single ERR trap slot. A script that needs custom ERR
# behavior must NOT install a second trap; it must call
# offline_report_on_unexpected_error from inside its own ERR handler.
#
# Reserved names: the report_* function names and the REPORT_DIR variable are
# reserved by this lib; sourcing scripts must not redefine/repurpose them.
# =============================================================================

# Include guard: prevent a double source from resetting in-flight report state
# (warnings/blockers arrays, READY/WRITTEN flags).
[[ -n "${_OFFLINE_REPORT_SOURCED:-}" ]] && return 0
_OFFLINE_REPORT_SOURCED=1

OFFLINE_REPORT_RETENTION="${OFFLINE_REPORT_RETENTION:-30}"
OFFLINE_REPORT_READY=false
OFFLINE_REPORT_WRITTEN=false

offline_report_log() { printf '[offline-report] %s\n' "$*" >&2; }

offline_sha256_file() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    shasum -a 256 "$1" | awk '{print $1}'
  fi
}

# Newline-join array items (bash 3.2 + set -u safe; call with ${ARR[@]+"${ARR[@]}"}).
offline_joined() {
  local out="" item
  for item in "$@"; do out+="$item"$'\n'; done
  printf '%s' "$out"
}

# Read KEY=VALUE from an env file without sourcing it (never echoes secrets).
offline_env_value() {
  local key="$1" path="$2"
  [[ -f "$path" ]] || return 0
  python3 - "$path" "$key" <<'PY'
from pathlib import Path
import sys
path, key = Path(sys.argv[1]), sys.argv[2]
for line in path.read_text(encoding="utf-8").splitlines():
    raw = line.strip()
    if not raw or raw.startswith("#") or "=" not in raw:
        continue
    k, v = raw.split("=", 1)
    if k.strip() == key:
        print(v.strip().strip("'\""))
        break
PY
}

# Resolve STORAGE_HOST_PATH: .env.production first, then hospital.env (covers
# install-early-failure before .env.production exists), then the default.
offline_storage_root() {
  local value=""
  value="$(offline_env_value STORAGE_HOST_PATH "$DEPLOY_DIR/.env.production")"
  if [[ -z "$value" ]]; then
    value="$(offline_env_value STORAGE_HOST_PATH "${HOSPITAL_ENV:-$DELIVERY_DIR/hospital.env}")"
  fi
  printf '%s\n' "${value:-/var/yxdp2/storage}"
}

offline_report_init() {
  : "${OFFLINE_REPORT_KIND:?offline_report_init: OFFLINE_REPORT_KIND unset}"
  : "${OFFLINE_REPORT_SCHEMA:?offline_report_init: OFFLINE_REPORT_SCHEMA unset}"
  : "${DELIVERY_DIR:?offline_report_init: DELIVERY_DIR unset}"
  : "${DEPLOY_DIR:?offline_report_init: DEPLOY_DIR unset (offline-report.sh requires DEPLOY_DIR)}"
  REPORT_DIR="${REPORT_DIR:-$DELIVERY_DIR/reports}"
  OFFLINE_REPORT_TS="$(date +%Y%m%d-%H%M%S)"
  OFFLINE_REPORT_NAME="offline-${OFFLINE_REPORT_KIND}-report-${OFFLINE_REPORT_TS}.json"
  OFFLINE_REPORT_PATH="$REPORT_DIR/$OFFLINE_REPORT_NAME"
  OFFLINE_REPORT_WARNINGS=()
  OFFLINE_REPORT_BLOCKERS=()
  OFFLINE_REPORT_NEXT_ACTIONS=()
  OFFLINE_REPORT_STAGES_DONE=()
  OFFLINE_REPORT_STAGE=""
  OFFLINE_REPORT_WRITTEN=false
  OFFLINE_REPORT_READY=true
}

# Mark a new stage; the previous stage is recorded as completed.
report_stage() {
  if [[ -n "$OFFLINE_REPORT_STAGE" ]]; then
    OFFLINE_REPORT_STAGES_DONE+=("$OFFLINE_REPORT_STAGE")
  fi
  OFFLINE_REPORT_STAGE="$1"
}

# Messages are newline-joined into env vars and split per line by the JSON
# renderer; flatten embedded newlines so one call always yields ONE entry.
report_warn() { OFFLINE_REPORT_WARNINGS+=("${1//$'\n'/ }"); }
report_blocker() { OFFLINE_REPORT_BLOCKERS+=("${1//$'\n'/ }"); }
report_next() { OFFLINE_REPORT_NEXT_ACTIONS+=("${1//$'\n'/ }"); }

# Render the report JSON to $OFFLINE_REPORT_PATH (local copy only).
_offline_report_render() {
  local ok="$1"
  local extra_json="{}"
  if declare -F offline_report_build_extra >/dev/null; then
    extra_json="$(offline_report_build_extra)" || extra_json="{}"
  fi
  if ! mkdir -p "$REPORT_DIR" 2>/dev/null; then
    # Read-only delivery media etc: still emit a report somewhere findable.
    REPORT_DIR="$(mktemp -d)"
    OFFLINE_REPORT_PATH="$REPORT_DIR/$OFFLINE_REPORT_NAME"
    offline_report_log "report dir not writable; falling back to $OFFLINE_REPORT_PATH"
  fi
  OR_SCHEMA="$OFFLINE_REPORT_SCHEMA" \
  OR_OK="$ok" \
  OR_DEPLOY_DIR="${DEPLOY_DIR:-}" \
  OR_DELIVERY_DIR="$DELIVERY_DIR" \
  OR_STAGE="$OFFLINE_REPORT_STAGE" \
  OR_STAGES_DONE="$(offline_joined ${OFFLINE_REPORT_STAGES_DONE[@]+"${OFFLINE_REPORT_STAGES_DONE[@]}"})" \
  OR_WARNINGS="$(offline_joined ${OFFLINE_REPORT_WARNINGS[@]+"${OFFLINE_REPORT_WARNINGS[@]}"})" \
  OR_BLOCKERS="$(offline_joined ${OFFLINE_REPORT_BLOCKERS[@]+"${OFFLINE_REPORT_BLOCKERS[@]}"})" \
  OR_NEXT_ACTIONS="$(offline_joined ${OFFLINE_REPORT_NEXT_ACTIONS[@]+"${OFFLINE_REPORT_NEXT_ACTIONS[@]}"})" \
  OR_EXTRA_JSON="$extra_json" \
  python3 - "$OFFLINE_REPORT_PATH" <<'PY'
import json
import os
import sys
from datetime import datetime


def items(name: str):
    raw = os.environ.get(name, "")
    return [line for line in raw.split("\n") if line.strip()]


ok = os.environ.get("OR_OK", "false") == "true"
stage = os.environ.get("OR_STAGE", "")
stages = items("OR_STAGES_DONE")
if ok and stage:
    stages.append(stage)

report = {
    "schema_version": os.environ.get("OR_SCHEMA", ""),
    "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    "environment": "hospital-offline",
    "deploy_dir": os.environ.get("OR_DEPLOY_DIR", ""),
    "delivery_dir": os.environ.get("OR_DELIVERY_DIR", ""),
    "ok": ok,
    "stages_completed": stages,
    "failed_stage": "" if ok else stage,
    "warnings": items("OR_WARNINGS"),
    "blockers": items("OR_BLOCKERS"),
    "next_actions": items("OR_NEXT_ACTIONS"),
}

raw_extra = os.environ.get("OR_EXTRA_JSON") or "{}"
try:
    extra = json.loads(raw_extra)
    if not isinstance(extra, dict):
        extra = {"extra": extra}
except Exception:
    extra = {"extra_parse_error": True}
for key, value in extra.items():
    report.setdefault(key, value)

with open(sys.argv[1], "w", encoding="utf-8") as fh:
    fh.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
PY
}

# Keep only the newest OFFLINE_REPORT_RETENTION reports of THIS kind in $1.
# Deliberately simple: prefix-matched files of the current kind only.
offline_report_prune() {
  local dir="$1"
  local prefix="offline-${OFFLINE_REPORT_KIND}-report-"
  local old
  # Guard the arithmetic below against a non-numeric/zero retention override.
  [[ "$OFFLINE_REPORT_RETENTION" =~ ^[0-9]+$ ]] && (( OFFLINE_REPORT_RETENTION >= 1 )) || OFFLINE_REPORT_RETENTION=30
  while IFS= read -r old; do
    [[ -n "$old" ]] && rm -f "$old"
  done < <(ls -1 "$dir/$prefix"*.json 2>/dev/null | sort -r | tail -n +"$((OFFLINE_REPORT_RETENTION + 1))")
}

# Best-effort copy of the just-written report into the storage volume so the
# read-only UI can serve it. Returns non-zero on failure; never exits.
offline_report_publish() {
  local storage_root dest_dir
  storage_root="$(offline_storage_root)" || return 1
  # MUST stay "offline-reports" — see header comment (restore.sh wipes "reports").
  dest_dir="$storage_root/offline-reports"
  if [[ ! -d "$storage_root" ]]; then
    offline_report_log "storage root missing ($storage_root); report kept locally only: $OFFLINE_REPORT_PATH"
    return 1
  fi
  if ! mkdir -p "$dest_dir" 2>/dev/null; then
    offline_report_log "cannot create $dest_dir; report kept locally only: $OFFLINE_REPORT_PATH"
    return 1
  fi
  if ! cp -p "$OFFLINE_REPORT_PATH" "$dest_dir/$OFFLINE_REPORT_NAME" 2>/dev/null; then
    offline_report_log "cannot copy report into $dest_dir; report kept locally only: $OFFLINE_REPORT_PATH"
    return 1
  fi
  offline_report_prune "$dest_dir"
  offline_report_log "report published: $dest_dir/$OFFLINE_REPORT_NAME"
  return 0
}

# Write the report (local) and publish it (best-effort). A publish failure is
# recorded as a warning in the local copy but never changes ok/exit status.
offline_report_write() {
  local ok="$1"
  _offline_report_render "$ok"
  OFFLINE_REPORT_WRITTEN=true
  offline_report_log "report written: $OFFLINE_REPORT_PATH"
  if ! offline_report_publish; then
    report_warn "report not published to \${STORAGE_HOST_PATH}/offline-reports (storage missing or not writable); local copy: $OFFLINE_REPORT_PATH"
    _offline_report_render "$ok" || true
  fi
}

# die() helper: write a failure report (once) and exit 1.
offline_report_die() {
  if [[ "$OFFLINE_REPORT_READY" == true && "$OFFLINE_REPORT_WRITTEN" != true ]]; then
    report_blocker "$1"
    offline_report_write false || true
  fi
  exit 1
}

# ERR trap for unexpected failures under `set -Eeuo pipefail`.
offline_report_on_unexpected_error() {
  local code=$?
  # Subshells (command substitution) also trigger ERR under set -E, but their
  # state does not propagate; only the top-level shell may write the report.
  (( BASH_SUBSHELL == 0 )) || exit "$code"
  trap - ERR
  if [[ "$OFFLINE_REPORT_READY" == true && "$OFFLINE_REPORT_WRITTEN" != true ]]; then
    report_blocker "script failed unexpectedly (exit=$code, stage=${OFFLINE_REPORT_STAGE:-unknown}); see terminal log"
    offline_report_write false || true
  fi
  exit "$code"
}

# install.sh: publish the delivery manifest into the storage volume after
# .env.production has been generated. Best-effort; warning on failure.
# Only the latest manifest copy is kept (single file, overwritten).
offline_manifest_publish() {
  local src="$DELIVERY_DIR/DEPLOYMENT_MANIFEST.json"
  local storage_root dest_dir
  if [[ ! -f "$src" ]]; then
    report_warn "delivery manifest not found ($src); nothing published to offline-reports"
    return 0
  fi
  storage_root="$(offline_storage_root)" || storage_root=""
  # MUST stay "offline-reports" — see header comment (restore.sh wipes "reports").
  dest_dir="${storage_root:+$storage_root/offline-reports}"
  if [[ -z "$storage_root" || ! -d "$storage_root" ]]; then
    report_warn "storage root missing (${storage_root:-unknown}); manifest not published to offline-reports"
    return 0
  fi
  if mkdir -p "$dest_dir" 2>/dev/null && cp -p "$src" "$dest_dir/DEPLOYMENT_MANIFEST.json" 2>/dev/null; then
    offline_report_log "manifest published: $dest_dir/DEPLOYMENT_MANIFEST.json"
  else
    report_warn "manifest publish failed (storage not writable): $dest_dir/DEPLOYMENT_MANIFEST.json"
    offline_report_log "manifest publish failed; continuing (best-effort)"
  fi
}

# import/verify: if the storage manifest copy is missing or differs from the
# delivery dir manifest, best-effort refresh it and record a warning.
offline_manifest_sync_check() {
  local src="$DELIVERY_DIR/DEPLOYMENT_MANIFEST.json"
  local storage_root dest
  [[ -f "$src" ]] || { report_warn "delivery manifest missing: $src"; return 0; }
  storage_root="$(offline_storage_root)" || return 0
  # MUST stay "offline-reports" — see header comment (restore.sh wipes "reports").
  dest="$storage_root/offline-reports/DEPLOYMENT_MANIFEST.json"
  if [[ ! -d "$storage_root" ]]; then
    report_warn "storage root missing ($storage_root); manifest consistency check skipped"
    return 0
  fi
  if [[ -f "$dest" ]] && cmp -s "$src" "$dest"; then
    return 0
  fi
  if mkdir -p "$storage_root/offline-reports" 2>/dev/null && cp -p "$src" "$dest" 2>/dev/null; then
    report_warn "storage manifest copy was missing or stale; refreshed from delivery dir"
    offline_report_log "storage manifest refreshed: $dest"
  else
    report_warn "storage manifest copy is missing or stale and refresh failed: $dest"
  fi
}
