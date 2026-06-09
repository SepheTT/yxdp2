#!/usr/bin/env bash
# Install or update MedAI from an offline delivery directory on a hospital host.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DELIVERY_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/medai}"
OFFLINE_DIR="${OFFLINE_DIR:-/opt/medai-offline}"
HOSPITAL_ENV="${HOSPITAL_ENV:-$DELIVERY_DIR/hospital.env}"
MODE="${MODE:-auto}"
RELEASE_PACKAGE="${RELEASE_PACKAGE:-}"

log() { printf '[offline-install] %s\n' "$*" >&2; }
die() { printf '[offline-install][error] %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage:
  ./install.sh [--env PATH] [--deploy-dir DIR] [--offline-dir DIR] [--release PATH] [--mode auto|install|update]

Defaults:
  env:         ./hospital.env
  deploy dir:  /opt/medai
  offline dir: /opt/medai-offline
  release:     ./medai-release-*.tar.gz
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env)
      HOSPITAL_ENV="${2:-}"; shift 2 ;;
    --deploy-dir)
      DEPLOY_DIR="${2:-}"; shift 2 ;;
    --offline-dir)
      OFFLINE_DIR="${2:-}"; shift 2 ;;
    --release)
      RELEASE_PACKAGE="${2:-}"; shift 2 ;;
    --mode)
      MODE="${2:-}"; shift 2 ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      die "unknown argument: $1" ;;
  esac
done

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "missing command: $1"
}

detect_package() {
  local pattern="$1"
  local matches=()
  while IFS= read -r path; do
    matches+=("$path")
  done < <(compgen -G "$pattern" || true)
  if (( ${#matches[@]} == 0 )); then
    die "package not found: $pattern"
  fi
  if (( ${#matches[@]} > 1 )); then
    printf '%s\n' "${matches[@]}" >&2
    die "multiple packages matched; pass --release explicitly"
  fi
  printf '%s\n' "${matches[0]}"
}

copy_if_needed() {
  local src="$1"
  local dest="$2"
  if [[ -f "$dest" ]] && [[ "$(sha256sum "$src" | awk '{print $1}')" == "$(sha256sum "$dest" | awk '{print $1}')" ]]; then
    log "already copied: $dest"
    return 0
  fi
  cp -p "$src" "$dest"
}

manifest_value() {
  local key="$1"
  local manifest="$DELIVERY_DIR/DEPLOYMENT_MANIFEST.json"
  [[ -f "$manifest" ]] || return 0
  python3 - "$manifest" "$key" <<'PY'
import json, sys
payload = json.load(open(sys.argv[1], encoding="utf-8"))
cur = payload
for part in sys.argv[2].split("."):
    cur = cur.get(part) if isinstance(cur, dict) else None
print(cur or "")
PY
}

merge_env() {
  local template="$1"
  local overrides="$2"
  local output="$3"
  python3 - "$template" "$overrides" "$output" <<'PY'
from __future__ import annotations

import re
import sys
from pathlib import Path


def parse_env(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        if raw.startswith("export "):
            raw = raw[len("export "):].strip()
        if "=" not in raw:
            continue
        key, value = raw.split("=", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        result[key] = value
    return result


template = Path(sys.argv[1])
overrides = parse_env(Path(sys.argv[2]))
# This token is only for verify.sh to call /api/v1/external/skills from the
# operator shell. It is intentionally not written into .env.production.
overrides.pop("EXTERNAL_API_TOKEN", None)
output = Path(sys.argv[3])
lines = template.read_text(encoding="utf-8").splitlines()
seen: set[str] = set()
rendered: list[str] = []
for line in lines:
    match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
    if match:
        key = match.group(1)
        if key in overrides:
            rendered.append(f"{key}={overrides[key]}")
            seen.add(key)
            continue
    rendered.append(line)

missing = [key for key in overrides if key not in seen]
if missing:
    rendered.append("")
    rendered.append("# === Hospital offline overrides not present in template ===")
    for key in missing:
        rendered.append(f"{key}={overrides[key]}")

output.write_text("\n".join(rendered).rstrip() + "\n", encoding="utf-8")
PY
}

case "$MODE" in
  auto|install|update) ;;
  *) die "--mode must be auto/install/update" ;;
esac

require_cmd docker
require_cmd python3
require_cmd tar
require_cmd sha256sum
docker compose version >/dev/null 2>&1 || die "Docker Compose V2 is required"

[[ -f "$HOSPITAL_ENV" ]] || die "env file not found: $HOSPITAL_ENV"
"$SCRIPT_DIR/hospital-offline-check-env.sh" --env "$HOSPITAL_ENV"

if [[ -z "$RELEASE_PACKAGE" ]]; then
  RELEASE_PACKAGE="$(detect_package "$DELIVERY_DIR/medai-release-*.tar.gz")"
fi
[[ -f "$RELEASE_PACKAGE" ]] || die "release package not found: $RELEASE_PACKAGE"

expected_sha="$(manifest_value application.release_sha256 || true)"
actual_sha="$(sha256sum "$RELEASE_PACKAGE" | awk '{print $1}')"
if [[ -n "$expected_sha" && "$actual_sha" != "$expected_sha" ]]; then
  die "release sha256 mismatch: expected $expected_sha actual $actual_sha"
fi

mkdir -p "$DEPLOY_DIR" "$OFFLINE_DIR"

release_name="$(basename "$RELEASE_PACKAGE")"
offline_release="$OFFLINE_DIR/$release_name"
copy_if_needed "$RELEASE_PACKAGE" "$offline_release"

seed_package="$(detect_package "$DELIVERY_DIR/runtime-seed-*.tar.gz")"
seed_name="$(basename "$seed_package")"
offline_seed="$OFFLINE_DIR/$seed_name"
copy_if_needed "$seed_package" "$offline_seed"

log "bootstrapping release files into $DEPLOY_DIR"
tar -xzf "$offline_release" --strip-components=1 -C "$DEPLOY_DIR"
chmod +x "$DEPLOY_DIR"/scripts/*.sh

storage_host_path="$(
  python3 - "$HOSPITAL_ENV" <<'PY'
from pathlib import Path
import sys
value = "/var/yxdp2/storage"
for line in Path(sys.argv[1]).read_text(encoding="utf-8").splitlines():
    raw = line.strip()
    if raw.startswith("STORAGE_HOST_PATH="):
        value = raw.split("=", 1)[1].strip().strip("'\"") or value
print(value)
PY
)"
mkdir -p "$storage_host_path"

log "writing $DEPLOY_DIR/.env.production from hospital.env"
merge_env "$DEPLOY_DIR/.env.production.template" "$HOSPITAL_ENV" "$DEPLOY_DIR/.env.production"
chmod 600 "$DEPLOY_DIR/.env.production" 2>/dev/null || true

if [[ "$MODE" == "auto" ]]; then
  if [[ -f "$DEPLOY_DIR/.deploy/current_release.json" ]]; then
    MODE="update"
  else
    MODE="install"
  fi
fi

log "running deploy.sh $MODE"
(
  cd "$DEPLOY_DIR"
  ./scripts/deploy.sh "$MODE" "$offline_release"
)

log "install/update finished"
log "next: ./import-seed.sh --execute"
