#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CACHE_DIR="${NPM_CACHE_DIR:-${HOME:-}/.npm}"
IMAGE_TAG="medai-agent-runtime:phase6-validation"
REPORT_DIR="${AGENT_RUNTIME_VALIDATION_REPORT_DIR:-$ROOT_DIR/tasks/validation-artifacts/agent-runtime-phase6}"
PLATFORM=""
PRIME_CACHE=false

while (($#)); do
  case "$1" in
    --cache) CACHE_DIR="$2"; shift 2 ;;
    --image-tag) IMAGE_TAG="$2"; shift 2 ;;
    --report-dir) REPORT_DIR="$2"; shift 2 ;;
    --platform) PLATFORM="$2"; shift 2 ;;
    --prime-cache) PRIME_CACHE=true; shift ;;
    *) printf '[agent-runtime-offline][error] unknown argument: %s\n' "$1" >&2; exit 2 ;;
  esac
done

if [[ "$PRIME_CACHE" != "true" && ! -d "$CACHE_DIR" ]]; then
  printf '[agent-runtime-offline][error] npm cache missing: %s\n' "$CACHE_DIR" >&2
  exit 1
fi
command -v docker >/dev/null 2>&1 || { printf '[agent-runtime-offline][error] docker is required\n' >&2; exit 1; }
command -v rg >/dev/null 2>&1 || { printf '[agent-runtime-offline][error] rg is required for the forbidden-provider scan\n' >&2; exit 1; }
docker image inspect node:22.19.0-bookworm-slim >/dev/null 2>&1 \
  || { printf '[agent-runtime-offline][error] locked base image is not preloaded: node:22.19.0-bookworm-slim\n' >&2; exit 1; }

tmp_dir="$(mktemp -d)"
cleanup() { rm -rf "$tmp_dir"; }
trap cleanup EXIT
mkdir -p "$tmp_dir/context/agent-runtime/.offline/npm-cache" "$tmp_dir/context/backend/app/contracts/agent-runtime" "$tmp_dir/context/third_party/pi"
cp -R "$ROOT_DIR/agent-runtime/." "$tmp_dir/context/agent-runtime/"
rm -rf "$tmp_dir/context/agent-runtime/node_modules" "$tmp_dir/context/agent-runtime/dist"
cp -R "$ROOT_DIR/backend/app/contracts/agent-runtime/v1" "$tmp_dir/context/backend/app/contracts/agent-runtime/v1"
cp -R "$ROOT_DIR/third_party/pi/0.84.1-yxdp.5" "$tmp_dir/context/third_party/pi/0.84.1-yxdp.5"

effective_cache_dir="$CACHE_DIR"
if [[ "$PRIME_CACHE" == "true" ]]; then
  command -v npm >/dev/null 2>&1 || { printf '[agent-runtime-offline][error] npm is required to prime cache\n' >&2; exit 1; }
  effective_cache_dir="$tmp_dir/minimal-npm-cache"
  mkdir -p "$effective_cache_dir"
  (cd "$tmp_dir/context/agent-runtime" && npm ci --ignore-scripts --cache "$effective_cache_dir")
  rm -rf "$tmp_dir/context/agent-runtime/node_modules" "$tmp_dir/context/agent-runtime/dist"
fi
cp -R "$effective_cache_dir/." "$tmp_dir/context/agent-runtime/.offline/npm-cache/"

python3 - "$ROOT_DIR/third_party/pi/0.84.1-yxdp.5" <<'PY'
import hashlib, json, sys
from pathlib import Path

root = Path(sys.argv[1])
manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
for artifact in manifest["artifacts"]:
    data = (root / artifact["filename"]).read_bytes()
    if hashlib.sha256(data).hexdigest() != artifact["sha256"]:
        raise SystemExit(f"sha256 mismatch: {artifact['filename']}")
    if hashlib.sha512(data).hexdigest() != artifact["sha512"]:
        raise SystemExit(f"sha512 mismatch: {artifact['filename']}")
PY

marker="mini""max"
if rg -ni "$marker|api[.]minim" \
  "$ROOT_DIR/agent-runtime/src" "$ROOT_DIR/agent-runtime/package-lock.json" \
  "$ROOT_DIR/third_party/pi/0.84.1-yxdp.5"; then
  printf '[agent-runtime-offline][error] forbidden provider marker found\n' >&2
  exit 1
fi

docker_build() {
  if [[ -n "$PLATFORM" ]]; then
    docker build --platform "$PLATFORM" "$@"
  else
    docker build "$@"
  fi
}
docker_run() {
  if [[ -n "$PLATFORM" ]]; then
    docker run --platform "$PLATFORM" "$@"
  else
    docker run "$@"
  fi
}
docker_build --network=none -f "$tmp_dir/context/agent-runtime/Dockerfile" -t "$IMAGE_TAG" "$tmp_dir/context"

user_value="$(docker image inspect -f '{{.Config.User}}' "$IMAGE_TAG")"
[[ "$user_value" == "10001:10001" ]] || { printf '[agent-runtime-offline][error] image user drift: %s\n' "$user_value" >&2; exit 1; }

actual_keys="$(docker_run --rm --entrypoint env "$IMAGE_TAG" | cut -d= -f1 | sort -u)"
expected_keys=$'HOME\nHOSTNAME\nNODE_ENV\nNODE_VERSION\nPATH\nYARN_VERSION'
[[ "$actual_keys" == "$expected_keys" ]] || {
  printf '[agent-runtime-offline][error] base image env allowlist drift\nexpected:\n%s\nactual:\n%s\n' "$expected_keys" "$actual_keys" >&2
  exit 1
}

docker_run --rm --entrypoint node "$IMAGE_TAG" -e \
  "const fs=require('node:fs'),c=require('node:crypto');const p='/app/contracts/agent-runtime/v1';for(const f of ['hash-preimages.json','runtime-constants.json','committed-messages.schema.json','assistant-finalization-receipt.schema.json','default-agent-assets/system-prompt.md','default-agent-assets/scripts/spreadsheet_profile.py']){if(!fs.statSync(p+'/'+f).isFile())process.exit(2)}const k=JSON.parse(fs.readFileSync(p+'/runtime-constants.json','utf8'));const h=c.createHash('sha256').update(fs.readFileSync(p+'/default-agent-assets/system-prompt.md')).digest('hex');if(h!==k.DEFAULT_AGENT_SYSTEM_PROMPT_SHA256)process.exit(3)"

mkdir -p "$REPORT_DIR"
docker_run --rm --entrypoint cat "$IMAGE_TAG" /app/agent-runtime-phase6.cdx.json \
  > "$REPORT_DIR/agent-runtime-phase6.cdx.json"
(cd "$tmp_dir/context/agent-runtime" && npm audit --offline --omit=dev --json --cache "$effective_cache_dir") \
  > "$REPORT_DIR/agent-runtime-phase6-npm-audit.json" || {
    status=$?
    [[ "$status" == "1" ]] || exit "$status"
  }
docker image inspect "$IMAGE_TAG" > "$REPORT_DIR/agent-runtime-phase6-image-inspect.json"
docker image inspect -f '{{json .RepoDigests}} {{.Id}}' "$IMAGE_TAG" > "$REPORT_DIR/agent-runtime-phase6-image-digest.txt"
python3 - "$effective_cache_dir" "$REPORT_DIR/agent-runtime-phase6-npm-cache-manifest.json" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
files = []
for path in sorted(item for item in root.rglob("*") if item.is_file()):
    data = path.read_bytes()
    files.append({
        "path": path.relative_to(root).as_posix(),
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    })
Path(sys.argv[2]).write_text(json.dumps({"files": files}, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
PY
python3 - "$ROOT_DIR" "$REPORT_DIR/agent-runtime-phase6-integrity.json" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
pi_manifest = root / "third_party/pi/0.84.1-yxdp.5/manifest.json"
paths = [
    root / "agent-runtime/package-lock.json",
    root / "agent-runtime/Dockerfile",
    pi_manifest,
]
payload = {
    "schema_version": "agent-runtime.phase6.delivery-integrity/v1",
    "forbidden_provider_scan": "passed",
    "files": {
        path.relative_to(root).as_posix(): {
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "size": path.stat().st_size,
        }
        for path in paths
    },
    "pi_artifacts": json.loads(pi_manifest.read_text(encoding="utf-8"))["artifacts"],
}
Path(sys.argv[2]).write_text(json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
PY

printf '[agent-runtime-offline] validation passed image=%s report_dir=%s\n' "$IMAGE_TAG" "$REPORT_DIR"
