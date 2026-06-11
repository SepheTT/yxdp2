#!/usr/bin/env bash
# Validate the hospital-specific env file before running an offline install.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DELIVERY_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ENV_FILE="${HOSPITAL_ENV:-$DELIVERY_DIR/hospital.env}"

log() { printf '[check-env] %s\n' "$*" >&2; }
die() { printf '[check-env][error] %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage:
  ./check-env.sh [--env PATH]

Validates hospital.env before install/import.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env)
      ENV_FILE="${2:-}"; shift 2 ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      die "unknown argument: $1" ;;
  esac
done

[[ -f "$ENV_FILE" ]] || die "env file not found: $ENV_FILE"
command -v python3 >/dev/null 2>&1 || die "missing command: python3"

python3 - "$ENV_FILE" <<'PY'
from __future__ import annotations

import base64
import re
import sys
from pathlib import Path


def parse_env(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        if raw.startswith("export "):
            raw = raw[len("export "):].strip()
        if "=" not in raw:
            print(f"[check-env][warn] ignore line {line_no}: no '='", file=sys.stderr)
            continue
        key, value = raw.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            print(f"[check-env][warn] ignore line {line_no}: invalid key {key!r}", file=sys.stderr)
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        result[key] = value
    return result


env_path = Path(sys.argv[1])
env = parse_env(env_path)
errors: list[str] = []
warnings: list[str] = []

required = [
    "DOMAIN_NAME",
    "JWT_SECRET",
    "INITIAL_ADMIN_PASSWORD",
    "POSTGRES_PASSWORD",
    "REDIS_PASSWORD",
    "SETTINGS_ENCRYPTION_KEY",
    "LLM_API_BASE",
    "LLM_API_KEY",
    "LLM_MODEL_NAME",
    "EMBEDDING_API_BASE",
    "EMBEDDING_API_KEY",
    "EMBEDDING_MODEL_NAME",
    "EMBEDDING_DIM",
    "ADAPTER_INTERNAL_TOKEN",
]
for name in required:
    if not env.get(name):
        errors.append(f"{name} is required")

if env.get("AUTH_DEBUG_MODE", "false") != "false":
    errors.append("AUTH_DEBUG_MODE must be false")
if env.get("LLM_MOCK_MODE", "false") != "false":
    errors.append("LLM_MOCK_MODE must be false")

registry = env.get("MODEL_REGISTRY_ENABLED", "false")
if registry not in {"false", "shadow", "true"}:
    errors.append("MODEL_REGISTRY_ENABLED must be one of false/shadow/true")

key = env.get("SETTINGS_ENCRYPTION_KEY", "")
if key:
    try:
        raw = base64.b64decode(key, validate=True)
    except Exception:
        errors.append("SETTINGS_ENCRYPTION_KEY must be valid base64")
    else:
        if len(raw) != 32:
            errors.append("SETTINGS_ENCRYPTION_KEY must decode to exactly 32 bytes")

dim = env.get("EMBEDDING_DIM", "")
if dim and not dim.isdigit():
    errors.append("EMBEDDING_DIM must be an integer")

ocr_backend = env.get("OCR_BACKEND", "mineru_api")
if ocr_backend == "mineru_api":
    if not env.get("MINERU_API_TOKEN"):
        errors.append("OCR_BACKEND=mineru_api requires MINERU_API_TOKEN")
    if env.get("VLM_OCR_RETRY_LOCAL_TIMEOUT", "true") != "false":
        errors.append("OCR_BACKEND=mineru_api requires VLM_OCR_RETRY_LOCAL_TIMEOUT=false")
elif ocr_backend == "mineru_selfhost":
    if not env.get("MINERU_SELFHOST_API_BASE"):
        errors.append("OCR_BACKEND=mineru_selfhost requires MINERU_SELFHOST_API_BASE")
    if not env.get("MINERU_SELFHOST_AB_ENABLED"):
        errors.append("OCR_BACKEND=mineru_selfhost requires explicit MINERU_SELFHOST_AB_ENABLED=false/true")
    elif env.get("MINERU_SELFHOST_AB_ENABLED") not in {"false", "true"}:
        errors.append("MINERU_SELFHOST_AB_ENABLED must be false or true")
    if env.get("VLM_OCR_RETRY_LOCAL_TIMEOUT", "true") != "false":
        errors.append("OCR_BACKEND=mineru_selfhost requires VLM_OCR_RETRY_LOCAL_TIMEOUT=false")
    # selfhost 要求三段 timeout + VLM_OCR_TIMEOUT 显式存在（勿用 compose 默认 100/180）。
    missing = [
        name
        for name in (
            "MINERU_APPLY_TIMEOUT_SECONDS",
            "MINERU_POLL_TIMEOUT_SECONDS",
            "MINERU_DOWNLOAD_TIMEOUT_SECONDS",
            "VLM_OCR_TIMEOUT_SECONDS",
        )
        if not env.get(name)
    ]
    if missing:
        errors.append(
            "OCR_BACKEND=mineru_selfhost requires explicit "
            + "/".join(missing)
            + " (do not rely on compose defaults)"
        )
    else:
        try:
            apply_ = int(float(env["MINERU_APPLY_TIMEOUT_SECONDS"]))
            poll = int(float(env["MINERU_POLL_TIMEOUT_SECONDS"]))
            dl = int(float(env["MINERU_DOWNLOAD_TIMEOUT_SECONDS"]))
            vlm = int(float(env["VLM_OCR_TIMEOUT_SECONDS"]))
            if vlm < apply_ + poll + dl + 20:
                errors.append(
                    "VLM_OCR_TIMEOUT_SECONDS must be >= MINERU_APPLY+POLL+DOWNLOAD_TIMEOUT_SECONDS + 20"
                )
            # 硬下限：院内解析 ~120s+，防 100/180 三段公式假绿。
            if poll < 300 or vlm < 360:
                errors.append(
                    "OCR_BACKEND=mineru_selfhost requires MINERU_POLL_TIMEOUT_SECONDS >= 300 and "
                    "VLM_OCR_TIMEOUT_SECONDS >= 360 (hospital parsing ~120s+; do not rely on 100/180)"
                )
        except ValueError:
            errors.append("MINERU_*_TIMEOUT_SECONDS / VLM_OCR_TIMEOUT_SECONDS must be numeric")
elif ocr_backend == "zhipu_cloud":
    if not env.get("ZHIPU_API_KEY"):
        errors.append("OCR_BACKEND=zhipu_cloud requires ZHIPU_API_KEY")
    if env.get("VLM_OCR_RETRY_LOCAL_TIMEOUT", "true") != "true":
        errors.append("OCR_BACKEND=zhipu_cloud requires VLM_OCR_RETRY_LOCAL_TIMEOUT=true")
elif ocr_backend == "vllm":
    if not env.get("VLLM_URL"):
        errors.append("OCR_BACKEND=vllm requires VLLM_URL")
    if env.get("VLM_OCR_RETRY_LOCAL_TIMEOUT", "true") != "true":
        errors.append("OCR_BACKEND=vllm requires VLM_OCR_RETRY_LOCAL_TIMEOUT=true")
    vlm_pages = env.get("VLM_OCR_MAX_PAGES")
    vllm_pages = env.get("VLLM_MAX_PAGES")
    if vlm_pages and vllm_pages:
        if not (vlm_pages.isdigit() and vllm_pages.isdigit()):
            errors.append("VLM_OCR_MAX_PAGES and VLLM_MAX_PAGES must be integers")
        elif int(vlm_pages) > int(vllm_pages):
            errors.append("VLM_OCR_MAX_PAGES must be <= VLLM_MAX_PAGES for OCR_BACKEND=vllm")
else:
    errors.append("OCR_BACKEND must be one of mineru_api/mineru_selfhost/zhipu_cloud/vllm")

for name, value in sorted(env.items()):
    if any(ch.isspace() for ch in value):
        warnings.append(f"{name} contains whitespace; make sure this is intentional")

for warning in warnings:
    print(f"[check-env][warn] {warning}", file=sys.stderr)

if errors:
    print("[check-env] FAILED", file=sys.stderr)
    for error in errors:
        print(f"  - {error}", file=sys.stderr)
    raise SystemExit(1)

print(f"[check-env] OK: {env_path}")
print(f"[check-env] OCR_BACKEND={ocr_backend} MODEL_REGISTRY_ENABLED={registry}")
PY

log "env validation passed"
