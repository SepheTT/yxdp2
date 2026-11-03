#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/dev/lib-local-stack.sh
source "$SCRIPT_DIR/lib-local-stack.sh"

SUMMARY_ONLY=0

usage() {
  cat <<'EOF'
Usage: scripts/dev/list-orphan-skill-sandboxes.sh [--summary-only]

Read-only report for yxdp2 tool-runtime sandbox containers.

Reports:
  - labeled containers: yxdp2.purpose=tool_runtime_sandbox
  - legacy unlabeled containers: Docker names starting with skill-sandbox-

This script never removes containers.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --summary-only)
      SUMMARY_ONLY=1
      shift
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

if ! command -v docker >/dev/null 2>&1; then
  warn "docker CLI not found; sandbox orphan report unavailable"
  exit 0
fi

ids="$(
  {
    docker ps -a -q --filter 'label=yxdp2.purpose=tool_runtime_sandbox' || true
    docker ps -a -q --filter 'name=skill-sandbox-' || true
  } | awk 'NF && !seen[$0]++'
)"

if [[ -z "$ids" ]]; then
  log "sandbox containers: none found"
  exit 0
fi

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT

# shellcheck disable=SC2086
if ! docker inspect $ids >"$tmp" 2>/dev/null; then
  warn "docker inspect failed; sandbox orphan report incomplete"
  exit 0
fi

python3 -B - "$tmp" "$SUMMARY_ONLY" <<'PY'
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

path = sys.argv[1]
summary_only = sys.argv[2] == "1"
with open(path, "r", encoding="utf-8") as fh:
    containers = json.load(fh)

now = datetime.now(timezone.utc)
labeled = 0
legacy_unlabeled = 0
rows = []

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
    names = [name.lstrip("/") for name in item.get("Name", "").split() if name]
    name = names[0] if names else item.get("Name", "").lstrip("/")
    purpose = labels.get("yxdp2.purpose", "")
    run_id = labels.get("yxdp2.run_id", "")
    is_labeled = purpose == "tool_runtime_sandbox"
    is_legacy_unlabeled = name.startswith("skill-sandbox-") and not purpose
    if is_labeled:
        labeled += 1
    if is_legacy_unlabeled:
        legacy_unlabeled += 1
    created = parse_dt(item.get("Created"))
    age = ""
    if created is not None:
        age = f"{max(0, int((now - created).total_seconds() // 3600))}h"
    state = item.get("State", {}).get("Status", "")
    rows.append(
        {
            "id": item.get("Id", "")[:12],
            "name": name,
            "state": state,
            "age": age,
            "kind": "legacy_unlabeled" if is_legacy_unlabeled else ("labeled" if is_labeled else "other"),
            "run_id": run_id,
        }
    )

print(f"[yxdp2-dev] sandbox containers: total={len(containers)} labeled={labeled} legacy_unlabeled={legacy_unlabeled}")
if summary_only:
    sys.exit(0)

print("CONTAINER ID  STATE      AGE   KIND              RUN_ID        NAME")
for row in sorted(rows, key=lambda r: (r["kind"], r["name"])):
    print(
        f"{row['id']:<12}  {row['state']:<9}  {row['age']:<4}  "
        f"{row['kind']:<16}  {row['run_id'][:12]:<12}  {row['name']}"
    )
PY
