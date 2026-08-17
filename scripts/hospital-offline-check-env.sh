#!/usr/bin/env bash
# Validate the hospital-specific env file before running an offline install.
#
# PR7: writes a machine-readable receipt (offline-config-check-report/v1) to
# <delivery-dir>/reports/ (override with --report-dir) on success AND failure.
# The receipt classifies configuration into four tiers matching
# hospital.env.example:
#   required[]              A. operator must fill (writes into .env.production)
#   optional_with_default[] B. shipped defaults, usually unchanged
#   derived[]               C. script/template derived; operator must NOT hand-fill
#   secrets[]               env-level secrets (masked; set/unset only) plus
#                           DB-level entries re-entered AFTER import-seed
#                           (source=secret_required_after_import)
# Secret VALUES never enter the report — only {key, set, masked} flags.
#
# Validation rules are unchanged from the pre-PR7 script (required keys,
# SETTINGS_ENCRYPTION_KEY base64/32-byte, OCR backend matrix incl. the
# vllm VLM_OCR_MAX_PAGES<=VLLM_MAX_PAGES gate and the mineru_selfhost
# timeout budget). Any error still exits 1 (and the receipt has ok=false).
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DELIVERY_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/medai}"
ENV_FILE="${HOSPITAL_ENV:-$DELIVERY_DIR/hospital.env}"
REPORT_DIR="${REPORT_DIR:-}"

# shellcheck source=lib/offline-report.sh
. "$SCRIPT_DIR/lib/offline-report.sh"

log() { printf '[check-env] %s\n' "$*" >&2; }
die() {
  printf '[check-env][error] %s\n' "$*" >&2
  offline_report_die "$*"
}

usage() {
  cat <<'EOF'
Usage:
  ./check-env.sh [--env PATH] [--report-dir DIR]

Validates hospital.env before install/import and writes a JSON receipt
(offline-config-check-report/v1) classifying required / default / derived /
secret configuration. Secret values never enter the receipt.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --env)
      ENV_FILE="${2:-}"; shift 2 ;;
    --report-dir)
      REPORT_DIR="${2:-}"; shift 2 ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      die "unknown argument: $1" ;;
  esac
done

# --- report wiring (offline-config-check-report/v1) ---
OFFLINE_REPORT_KIND="config-check"
OFFLINE_REPORT_SCHEMA="offline-config-check-report/v1"
HOSPITAL_ENV="$ENV_FILE"
offline_report_init
trap offline_report_on_unexpected_error ERR

RESULT_FILE="$(mktemp)"
trap 'rm -f "$RESULT_FILE"' EXIT

# Script-specific report fields: the classification groups produced by the
# validation python below. No secret values by construction (set/masked only).
offline_report_build_extra() {
  OC_RESULT_FILE="$RESULT_FILE" \
  OC_ENV_FILE="$ENV_FILE" \
  python3 - <<'PY'
import json
import os

extra = {
    "env_file": os.environ.get("OC_ENV_FILE", ""),
    "ocr_backend": "",
    "model_registry_enabled": "",
    "required": [],
    "optional_with_default": [],
    "derived": [],
    "secrets": [],
}
path = os.environ.get("OC_RESULT_FILE", "")
try:
    with open(path, encoding="utf-8") as fh:
        result = json.load(fh)
    for key in ("ocr_backend", "model_registry_enabled", "required",
                "optional_with_default", "derived", "secrets"):
        if key in result:
            extra[key] = result[key]
except Exception:
    pass
print(json.dumps(extra, ensure_ascii=False))
PY
}

report_stage "load_env"
[[ -f "$ENV_FILE" ]] || die "env file not found: $ENV_FILE"
command -v python3 >/dev/null 2>&1 || die "missing command: python3"
[[ -f "$SCRIPT_DIR/lib/merge_hospital_env.py" ]] \
  || die "missing lib: $SCRIPT_DIR/lib/merge_hospital_env.py (delivery dir incomplete; rerun ./validate_offline_delivery_dir.sh)"

report_stage "validate"
status=0
python3 - "$ENV_FILE" "$SCRIPT_DIR/lib" "$RESULT_FILE" "$DEPLOY_DIR" <<'PY' || status=$?
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

# Shared parser: same rules as the .env.production merge (lib/merge_hospital_env.py).
sys.path.insert(0, sys.argv[2])
from merge_hospital_env import parse_env  # noqa: E402

env_path = Path(sys.argv[1])
result_path = Path(sys.argv[3])
deploy_dir = sys.argv[4]

warnings: list[str] = []
errors: list[str] = []


def _ignored(line_no: int, reason: str) -> None:
    msg = f"ignore line {line_no}: {reason}"
    print(f"[check-env][warn] {msg}", file=sys.stderr)
    warnings.append(msg)


env = parse_env(env_path, on_ignored=_ignored)

# --- validation (unchanged rules; do not weaken) ---------------------------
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

task_overrides = env.get("LLM_TASK_MODEL_OVERRIDES_JSON", "")
if task_overrides:
    try:
        parsed_overrides = json.loads(task_overrides)
    except Exception:
        errors.append("LLM_TASK_MODEL_OVERRIDES_JSON must be valid JSON")
    else:
        if not isinstance(parsed_overrides, dict):
            errors.append("LLM_TASK_MODEL_OVERRIDES_JSON must be a JSON object")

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
    backend = env.get("MINERU_SELFHOST_BACKEND", "")
    if not backend:
        errors.append("OCR_BACKEND=mineru_selfhost requires MINERU_SELFHOST_BACKEND")
    elif backend != "pipeline":
        warnings.append(
            "MINERU_SELFHOST_BACKEND is not pipeline; hybrid/VLM selfhost must be proven with representative multi-page smoke"
        )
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
    vlm_pages = env.get("VLM_OCR_MAX_PAGES")
    if not vlm_pages:
        errors.append("OCR_BACKEND=mineru_selfhost requires VLM_OCR_MAX_PAGES >= 50")
    elif not vlm_pages.isdigit():
        errors.append("VLM_OCR_MAX_PAGES must be an integer")
    elif int(vlm_pages) < 50:
        errors.append(
            "OCR_BACKEND=mineru_selfhost requires VLM_OCR_MAX_PAGES >= 50 "
            "(do not inherit the vllm 4-page cap; Chart-QC PDFs often exceed 30 pages)"
        )
    for name in ("VLM_OCR_BATCH_MAX_PAGES", "VLM_OCR_BATCH_MAX_SIZE_MB"):
        value = env.get(name)
        if not value:
            errors.append(f"OCR_BACKEND=mineru_selfhost requires {name}")
        elif not value.isdigit() or int(value) <= 0:
            errors.append(f"{name} must be a positive integer")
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

# --- classification for the receipt (A/B/C/D tiers) ------------------------
# Secret values NEVER enter the report: items carry only key/set/masked flags.
SECRET_KEYS = {
    "JWT_SECRET",
    "INITIAL_ADMIN_PASSWORD",
    "POSTGRES_PASSWORD",
    "REDIS_PASSWORD",
    "SETTINGS_ENCRYPTION_KEY",
    "LLM_API_KEY",
    "EMBEDDING_API_KEY",
    "ADAPTER_INTERNAL_TOKEN",
    "MINERU_API_TOKEN",
    "MINERU_SELFHOST_TOKEN",
    "ZHIPU_API_KEY",
    "VLLM_KEY",
    "EXTERNAL_API_TOKEN",
}

OCR_REQUIRED_BY_BACKEND = {
    "vllm": ["VLLM_URL"],
    "mineru_api": ["MINERU_API_TOKEN"],
    "mineru_selfhost": [
        "MINERU_SELFHOST_API_BASE",
        "MINERU_SELFHOST_BACKEND",
        "MINERU_SELFHOST_AB_ENABLED",
        "VLM_OCR_MAX_PAGES",
        "VLM_OCR_BATCH_MAX_PAGES",
        "VLM_OCR_BATCH_MAX_SIZE_MB",
        "MINERU_APPLY_TIMEOUT_SECONDS",
        "MINERU_POLL_TIMEOUT_SECONDS",
        "MINERU_DOWNLOAD_TIMEOUT_SECONDS",
        "VLM_OCR_TIMEOUT_SECONDS",
    ],
    "zhipu_cloud": ["ZHIPU_API_KEY"],
}
OCR_SECRET_BY_BACKEND = {
    "vllm": "VLLM_KEY",
    "mineru_api": "MINERU_API_TOKEN",
    "mineru_selfhost": "MINERU_SELFHOST_TOKEN",
    "zhipu_cloud": "ZHIPU_API_KEY",
}


def manual_item(key: str) -> dict:
    is_set = bool(env.get(key))
    item = {
        "key": key,
        "set": is_set,
        "source": "manual",
        "writes_to_env_production": True,
        "masked": key in SECRET_KEYS,
    }
    if not is_set:
        item["next_action"] = f"edit hospital.env: set {key}"
    return item


required_items = [manual_item(k) for k in required]
required_items += [manual_item(k) for k in OCR_REQUIRED_BY_BACKEND.get(ocr_backend, [])]

OPTIONAL_DEFAULTS = [
    ("INITIAL_ADMIN_USERNAME", "admin"),
    ("STORAGE_HOST_PATH", "/var/yxdp2/storage"),
    ("MODEL_REGISTRY_ENABLED", "false"),
    ("LLM_FORCE_DEFAULT_MODEL_FOR_TASKS", "true"),
    ("LLM_MOCK_MODE", "false"),
    ("CHAT_AVAILABLE_MODELS", "Qwen3.6-27B"),
    ("VLM_OCR_ENABLED", "true"),
    ("OCR_BACKEND", "mineru_selfhost"),
    ("OCR_ADAPTER_IMAGE_TAG", "(empty: follow the release image tag)"),
    ("MINERU_SELFHOST_BACKEND", "pipeline"),
    ("MINERU_SELFHOST_AB_ENABLED", "false"),
    ("VLM_OCR_MAX_PAGES", "240"),
    ("VLM_OCR_BATCH_MAX_PAGES", "100"),
    ("VLM_OCR_BATCH_MAX_SIZE_MB", "50"),
    ("MINERU_APPLY_TIMEOUT_SECONDS", "15"),
    ("MINERU_POLL_TIMEOUT_SECONDS", "600"),
    ("MINERU_DOWNLOAD_TIMEOUT_SECONDS", "20"),
    ("VLM_OCR_TIMEOUT_SECONDS", "700"),
    ("VLM_OCR_RETRY_LOCAL_TIMEOUT", "false (mineru_*) / true (vllm/zhipu_cloud)"),
]
optional_items = [
    {
        "key": k,
        "set": bool(env.get(k)),
        "source": "default",
        "default": d,
        "writes_to_env_production": True,
        "masked": False,
    }
    for k, d in OPTIONAL_DEFAULTS
]

domain = env.get("DOMAIN_NAME", "")
storage = env.get("STORAGE_HOST_PATH") or "/var/yxdp2/storage"
derived_items = [
    {
        "key": "external_api_base",
        "value": (f"http://{domain}/api/v1" if domain else ""),
        "set": bool(domain),
        "source": "derived",
        "writes_to_env_production": False,
        "masked": False,
    },
    {
        "key": "API_INTERNAL_URL",
        "value": "http://backend:8000/api/v1",
        "set": True,
        "source": "derived",
        "writes_to_env_production": True,
        "masked": False,
    },
    {
        "key": "VLM_OCR_API_BASE",
        "value": "http://ocr-adapter:8090/api/paas/v4",
        "set": True,
        "source": "derived",
        "writes_to_env_production": True,
        "masked": False,
    },
    {
        "key": "OCR_ADAPTER_READY_URL",
        "value": "http://ocr-adapter:8090/ready",
        "set": True,
        "source": "derived",
        "writes_to_env_production": True,
        "masked": False,
    },
    {
        "key": "offline_reports_dir",
        "value": f"{storage}/offline-reports",
        "set": True,
        "source": "derived",
        "writes_to_env_production": False,
        "masked": False,
    },
    {
        "key": "env_production_path",
        "value": f"{deploy_dir}/.env.production",
        "set": True,
        "source": "derived",
        "writes_to_env_production": False,
        "masked": False,
    },
]
if not domain:
    derived_items[0]["next_action"] = "edit hospital.env: set DOMAIN_NAME (callers reach the API at http(s)://<DOMAIN_NAME>/api/v1)"

env_secret_keys = [
    "JWT_SECRET",
    "INITIAL_ADMIN_PASSWORD",
    "POSTGRES_PASSWORD",
    "REDIS_PASSWORD",
    "SETTINGS_ENCRYPTION_KEY",
    "LLM_API_KEY",
    "EMBEDDING_API_KEY",
    "ADAPTER_INTERNAL_TOKEN",
]
ocr_secret = OCR_SECRET_BY_BACKEND.get(ocr_backend)
if ocr_secret and ocr_secret not in env_secret_keys:
    env_secret_keys.append(ocr_secret)

secret_items = []
for k in env_secret_keys:
    item = {
        "key": k,
        "set": bool(env.get(k)),
        "source": "manual",
        "writes_to_env_production": True,
        "masked": True,
    }
    if not item["set"] and k in {x["key"] for x in required_items}:
        item["next_action"] = f"edit hospital.env: set {k}"
    secret_items.append(item)
secret_items.append({
    "key": "EXTERNAL_API_TOKEN",
    "set": bool(env.get("EXTERNAL_API_TOKEN")),
    "source": "manual",
    "writes_to_env_production": False,
    "masked": True,
    "next_action": "optional: only read by verify.sh for the caller-token API check; intentionally never written into .env.production",
})
# D-tier: DB-level secrets that CANNOT be supplied via hospital.env — the
# runtime seed ships skeleton providers / token hashes only. Re-enter them in
# the admin UI after ./import-seed.sh (see the import receipt field
# runtime_seed_modes.keys_requiring_manual_entry).
secret_items.append({
    "key": "db.llm_provider.api_key",
    "set": False,
    "source": "secret_required_after_import",
    "writes_to_env_production": False,
    "masked": True,
    "next_action": "after ./import-seed.sh: re-enter LLM provider API keys in the admin UI (seed is skeleton mode; see import receipt runtime_seed_modes.keys_requiring_manual_entry)",
})
secret_items.append({
    "key": "db.external_api_tokens",
    "set": False,
    "source": "secret_required_after_import",
    "writes_to_env_production": False,
    "masked": True,
    "next_action": "after ./import-seed.sh: re-issue tenant external API tokens if callers need new plaintext (seed exports metadata/hashes only; see import receipt runtime_seed_modes.keys_requiring_manual_entry)",
})

result = {
    "ocr_backend": ocr_backend,
    "model_registry_enabled": registry,
    "errors": errors,
    "warnings": warnings,
    "required": required_items,
    "optional_with_default": optional_items,
    "derived": derived_items,
    "secrets": secret_items,
}
result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

for warning in warnings:
    if not warning.startswith("ignore line "):  # ignore-line warnings already printed
        print(f"[check-env][warn] {warning}", file=sys.stderr)

if errors:
    print("[check-env] FAILED", file=sys.stderr)
    for error in errors:
        print(f"  - {error}", file=sys.stderr)
    raise SystemExit(1)

print(f"[check-env] OK: {env_path}")
print(f"[check-env] OCR_BACKEND={ocr_backend} MODEL_REGISTRY_ENABLED={registry}")
PY

# Fold the validation outcome into the receipt (errors -> blockers with
# next_actions; warnings -> warnings). Message strings only — never values.
# Deliberately NOT a new report_stage: a validation failure must be attributed
# to failed_stage="validate".
if [[ -s "$RESULT_FILE" ]]; then
  while IFS= read -r line; do
    [[ -n "$line" ]] && report_warn "$line"
  done < <(python3 -c 'import json,sys
for w in json.load(open(sys.argv[1], encoding="utf-8")).get("warnings", []):
    print(w)' "$RESULT_FILE")
  while IFS= read -r line; do
    [[ -n "$line" ]] && report_blocker "$line"
  done < <(python3 -c 'import json,sys
for e in json.load(open(sys.argv[1], encoding="utf-8")).get("errors", []):
    print(e)' "$RESULT_FILE")
elif (( status != 0 )); then
  report_blocker "check-env validation crashed before producing results (see terminal log)"
fi

if (( status != 0 )); then
  report_next "edit $ENV_FILE to fix the blockers above, then rerun ./check-env.sh"
  offline_report_write false
  exit 1
fi

offline_report_write true
log "env validation passed"
