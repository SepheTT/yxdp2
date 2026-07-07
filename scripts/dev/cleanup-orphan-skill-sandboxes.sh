#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/dev/lib-local-stack.sh
source "$SCRIPT_DIR/lib-local-stack.sh"

CONFIRM=0
MIN_AGE_HOURS=2

usage() {
  cat <<'EOF'
Usage: scripts/dev/cleanup-orphan-skill-sandboxes.sh [--confirm] [--min-age-hours N]

Safely remove historical legacy sandbox containers that:
  - have a Docker name starting with skill-sandbox-
  - do NOT have yxdp2.purpose or yxdp2.run_id labels
  - are at least N hours old (default: 2)

Without --confirm this script is a dry-run.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --confirm)
      CONFIRM=1
      shift
      ;;
    --min-age-hours)
      [[ $# -ge 2 ]] || die "--min-age-hours requires a value"
      MIN_AGE_HOURS="$2"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "unknown argument: $1"
      ;;
  esac
done

if ! [[ "$MIN_AGE_HOURS" =~ ^[0-9]+$ ]]; then
  die "--min-age-hours must be a non-negative integer"
fi

if ! command -v docker >/dev/null 2>&1; then
  die "docker CLI not found"
fi

ids="$(docker ps -a -q --filter 'name=skill-sandbox-' || true)"
if [[ -z "$ids" ]]; then
  log "legacy skill-sandbox containers: none found"
  exit 0
fi

tmp="$(mktemp)"
eligible_tmp="$(mktemp)"
trap 'rm -f "$tmp" "$eligible_tmp"' EXIT

# shellcheck disable=SC2086
if ! docker inspect $ids >"$tmp" 2>/dev/null; then
  warn "docker inspect failed; one or more candidate containers may have disappeared, rerun to refresh"
  exit 0
fi

python3 - "$tmp" "$MIN_AGE_HOURS" >"$eligible_tmp" <<'PY'
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

path = sys.argv[1]
min_age_hours = int(sys.argv[2])
with open(path, "r", encoding="utf-8") as fh:
    containers = json.load(fh)

now = datetime.now(timezone.utc)

def parse_dt(raw: str | None) -> datetime | None:
    if not raw:
        return None
    value = raw
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)

for item in containers:
    labels = item.get("Config", {}).get("Labels") or {}
    name = str(item.get("Name") or "").lstrip("/")
    if not name.startswith("skill-sandbox-"):
        continue
    if labels.get("yxdp2.purpose") or labels.get("yxdp2.run_id"):
        continue
    created = parse_dt(item.get("Created"))
    if created is None:
        continue
    age_hours = int(max(0, (now - created).total_seconds()) // 3600)
    if age_hours < min_age_hours:
        continue
    state = item.get("State", {}).get("Status", "")
    print(f"{item.get('Id', '')[:12]}\t{item.get('Id', '')}\t{age_hours}h\t{state}\t{name}")
PY

if [[ ! -s "$eligible_tmp" ]]; then
  log "no eligible legacy unlabeled skill-sandbox containers older than ${MIN_AGE_HOURS}h"
  exit 0
fi

log "eligible legacy unlabeled skill-sandbox containers:"
printf 'CONTAINER ID  AGE   STATE      NAME\n'
awk -F '\t' '{printf "%-12s  %-4s  %-9s  %s\n", $1, $3, $4, $5}' "$eligible_tmp"

if [[ "$CONFIRM" != "1" ]]; then
  warn "dry-run only; rerun with --confirm to remove these containers"
  exit 0
fi

while IFS=$'\t' read -r short_id full_id _age _state name; do
  [[ -n "$full_id" ]] || continue
  log "removing legacy sandbox container $short_id ($name)"
  docker rm -f "$full_id" >/dev/null
done <"$eligible_tmp"

log "cleanup complete"
