#!/usr/bin/env bash
# Prepare a hospital offline delivery directory on the middle machine.
#
# The output directory is meant to be copied as-is to the hospital server. It
# contains the verified release package, runtime seed, manifest, a minimal env
# template, and operational scripts.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

DEFAULT_RELEASE="/opt/yxdp2-main.new/releases/medai-release-fbf076d5.tar.gz"
DEFAULT_SEED="/var/lib/docker/volumes/medai-os-prod_storage_data/_data/offline-seed/2026-06-09-949668df-bound-strict/runtime-seed-949668df-20260609-bound.tar.gz"
DEFAULT_OUTPUT="/opt/yxdp2-main.new/offline-delivery/medai-offline-20260609"

RELEASE_PATH="${RELEASE_PATH:-$DEFAULT_RELEASE}"
SEED_PATH="${SEED_PATH:-$DEFAULT_SEED}"
OUTPUT_DIR="${OUTPUT_DIR:-$DEFAULT_OUTPUT}"
COPY_MODE="${COPY_MODE:-hardlink}"

# Version of this prepare script; recorded in DEPLOYMENT_MANIFEST.json as
# generated_by_script_version. Bump when the delivery layout changes.
PREPARE_SCRIPT_VERSION="prepare_hospital_offline_delivery/v2"
SEED_FORMAT_VERSION="runtime-seed/v1"

log() { printf '[prepare-offline] %s\n' "$*" >&2; }
die() { printf '[prepare-offline][error] %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage:
  scripts/prepare_hospital_offline_delivery.sh [--release PATH] [--seed PATH] [--output DIR] [--copy|--hardlink]

Defaults are the currently verified middle-machine artifacts:
  release: /opt/yxdp2-main.new/releases/medai-release-fbf076d5.tar.gz
  seed:    /var/lib/docker/volumes/medai-os-prod_storage_data/_data/offline-seed/2026-06-09-949668df-bound-strict/runtime-seed-949668df-20260609-bound.tar.gz
  output:  /opt/yxdp2-main.new/offline-delivery/medai-offline-20260609
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --release)
      RELEASE_PATH="${2:-}"; shift 2 ;;
    --seed)
      SEED_PATH="${2:-}"; shift 2 ;;
    --output)
      OUTPUT_DIR="${2:-}"; shift 2 ;;
    --copy)
      COPY_MODE="copy"; shift ;;
    --hardlink)
      COPY_MODE="hardlink"; shift ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      die "unknown argument: $1" ;;
  esac
done

[[ -f "$RELEASE_PATH" ]] || die "release package not found: $RELEASE_PATH"
[[ -f "$SEED_PATH" ]] || die "runtime seed package not found: $SEED_PATH"

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "missing command: $1"
}

require_cmd python3
require_cmd sha256sum
require_cmd cp
require_cmd ln

copy_artifact() {
  local src="$1"
  local dest="$2"
  rm -f "$dest"
  if [[ "$COPY_MODE" == "hardlink" ]]; then
    if ln "$src" "$dest" 2>/dev/null; then
      return 0
    fi
    log "hardlink failed for $src; falling back to copy"
  fi
  cp -p "$src" "$dest"
}

write_hospital_env_example() {
  local path="$1"
  cat >"$path" <<'EOF'
# Hospital-specific configuration. Fill only the values below, then run:
#   ./install.sh
#
# Keep this file private. It contains passwords and API keys.

# === Required basics ===
DOMAIN_NAME=
JWT_SECRET=
INITIAL_ADMIN_USERNAME=admin
INITIAL_ADMIN_PASSWORD=
POSTGRES_PASSWORD=
REDIS_PASSWORD=
SETTINGS_ENCRYPTION_KEY=
STORAGE_HOST_PATH=/var/yxdp2/storage

# === LLM route, recommended first rollout: legacy env route ===
MODEL_REGISTRY_ENABLED=false
LLM_MOCK_MODE=false
LLM_API_BASE=
LLM_API_KEY=
LLM_MODEL_NAME=

# === Embedding ===
EMBEDDING_API_BASE=
EMBEDDING_API_KEY=
EMBEDDING_MODEL_NAME=bge-m3
EMBEDDING_DIM=1024

# === OCR, recommended for closed hospital network: vllm ===
VLM_OCR_ENABLED=true
OCR_BACKEND=vllm
# Leave empty for a normal full release. OCR incremental packages may set this to
# a newer medai-ocr-adapter tag without changing backend/frontend image tags.
OCR_ADAPTER_IMAGE_TAG=
VLLM_URL=
VLLM_KEY=
VLLM_MODEL=glm-ocr
VLLM_MAX_PAGES=4
VLM_OCR_MAX_PAGES=4
VLM_OCR_RETRY_LOCAL_TIMEOUT=true
ADAPTER_INTERNAL_TOKEN=

# If the hospital can access cloud MinerU instead, switch to:
# OCR_BACKEND=mineru_api
# MINERU_API_BASE=https://mineru.net
# MINERU_API_TOKEN=<token>
# VLM_OCR_RETRY_LOCAL_TIMEOUT=false

# === Option: hospital self-hosted MinerU (open-source /tasks protocol) ===
# Uncomment the WHOLE block (do not drop the timeout lines — compose defaults
# 100/180 are too low for the selfhost 3-stage budget).
# OCR_BACKEND=mineru_selfhost
# MINERU_SELFHOST_API_BASE=http://<hospital-mineru-api>:8000
# MINERU_SELFHOST_TOKEN=
# MINERU_SELFHOST_BACKEND=hybrid-auto-engine
# MINERU_SELFHOST_AB_ENABLED=false  # A+B 页级分页默认关（待真机 return_content_list 样例 + 文本流归一化校准后再开；当前默认 pure-A：全文完整、页级定位退化为已知限制）
# VLM_OCR_RETRY_LOCAL_TIMEOUT=false
# MINERU_APPLY_TIMEOUT_SECONDS=15
# MINERU_POLL_TIMEOUT_SECONDS=300
# MINERU_DOWNLOAD_TIMEOUT_SECONDS=20
# VLM_OCR_TIMEOUT_SECONDS=360   # must be >= APPLY+POLL+DOWNLOAD+20

# Optional: put a caller token here to let verify.sh check /api/v1/external/skills.
EXTERNAL_API_TOKEN=
EOF
}

write_readme() {
  local path="$1"
  cat >"$path" <<'EOF'
# MedAI Hospital Offline Delivery

This directory is intended to be copied to the hospital server.

Start with:

- `hospital-offline-ops-execution-sheet-2026-06-09.md`

## Operator flow

1. Copy this directory to the hospital server.
2. Self-check the directory after transfer (no docker/DB needed):

```bash
./validate_offline_delivery_dir.sh
```

3. Edit `hospital.env`:

```bash
cp hospital.env.example hospital.env
vi hospital.env
```

4. Install the application:

```bash
./install.sh
```

5. Import runtime seed:

```bash
./import-seed.sh --execute
```

6. Verify services and APIs:

```bash
./verify.sh
```

## Notes

- `medai-release-fbf076d5.tar.gz` is the verified application package.
- `runtime-seed-949668df-20260609-bound.tar.gz` contains the verified runtime data for chart_qc_0519 and chart_qc_0603 external APIs.
- LLM/OCR/Embedding credentials must be entered in `hospital.env`; they are not exported in the seed package.
- install/import/verify write machine-readable JSON receipts into `reports/`
  (and best-effort into `${STORAGE_HOST_PATH}/offline-reports/`). Reports are
  written on failure too; attach the newest report when escalating issues.
EOF
}

mkdir -p "$OUTPUT_DIR"
mkdir -p "$OUTPUT_DIR/scripts"

release_name="$(basename "$RELEASE_PATH")"
seed_name="$(basename "$SEED_PATH")"
release_dest="$OUTPUT_DIR/$release_name"
seed_dest="$OUTPUT_DIR/$seed_name"

log "copying release package"
copy_artifact "$RELEASE_PATH" "$release_dest"
log "copying runtime seed package"
copy_artifact "$SEED_PATH" "$seed_dest"

for script in \
  hospital-offline-install.sh \
  hospital-offline-check-env.sh \
  hospital-offline-import-seed.sh \
  hospital-offline-verify.sh
do
  cp "$ROOT_DIR/scripts/$script" "$OUTPUT_DIR/scripts/$script"
  chmod +x "$OUTPUT_DIR/scripts/$script"
done

# Shared report helpers sourced by the hospital-offline-* scripts above, and
# the host-side safety checks used by import-seed (PR3: scope-audit binding,
# disk preflight, backup artifact verification, seed key modes).
mkdir -p "$OUTPUT_DIR/scripts/lib"
cp "$ROOT_DIR/scripts/lib/offline-report.sh" "$OUTPUT_DIR/scripts/lib/offline-report.sh"
cp "$ROOT_DIR/scripts/lib/import_seed_checks.py" "$OUTPUT_DIR/scripts/lib/import_seed_checks.py"

# Delivery directory self-check: runs on the middle machine before handover
# and on the hospital host before install (no docker/DB dependencies).
cp "$ROOT_DIR/scripts/validate_offline_delivery_dir.sh" "$OUTPUT_DIR/validate_offline_delivery_dir.sh"
chmod +x "$OUTPUT_DIR/validate_offline_delivery_dir.sh"

# install/import/verify/validate write JSON receipts here.
mkdir -p "$OUTPUT_DIR/reports"

cat >"$OUTPUT_DIR/install.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$DIR/scripts/hospital-offline-install.sh" "$@"
EOF
cat >"$OUTPUT_DIR/check-env.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$DIR/scripts/hospital-offline-check-env.sh" "$@"
EOF
cat >"$OUTPUT_DIR/import-seed.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$DIR/scripts/hospital-offline-import-seed.sh" "$@"
EOF
cat >"$OUTPUT_DIR/verify.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$DIR/scripts/hospital-offline-verify.sh" "$@"
EOF
chmod +x "$OUTPUT_DIR/install.sh" "$OUTPUT_DIR/check-env.sh" "$OUTPUT_DIR/import-seed.sh" "$OUTPUT_DIR/verify.sh"

write_hospital_env_example "$OUTPUT_DIR/hospital.env.example"
write_readme "$OUTPUT_DIR/README.md"
cp "$ROOT_DIR/docs/hospital-offline-ops-execution-sheet-2026-06-09.md" "$OUTPUT_DIR/hospital-offline-ops-execution-sheet-2026-06-09.md"
cp "$ROOT_DIR/docs/hospital-offline-deployment-runbook-2026-06-09.md" "$OUTPUT_DIR/hospital-offline-deployment-runbook-2026-06-09.md"

release_sha="$(sha256sum "$release_dest" | awk '{print $1}')"
seed_sha="$(sha256sum "$seed_dest" | awk '{print $1}')"

# Provenance for the manifest: source commit + self-identification of this
# prepare script (version + content hash).
delivery_source_commit="$(git -C "$ROOT_DIR" rev-parse HEAD 2>/dev/null || true)"
[[ -n "$delivery_source_commit" ]] || log "warning: cannot resolve git HEAD; delivery_source_commit left empty"
prepare_script_sha="$(sha256sum "${BASH_SOURCE[0]}" | awk '{print $1}')"

PM_SOURCE_COMMIT="$delivery_source_commit" \
PM_SCRIPT_VERSION="$PREPARE_SCRIPT_VERSION" \
PM_SCRIPT_SHA256="$prepare_script_sha" \
PM_SEED_FORMAT_VERSION="$SEED_FORMAT_VERSION" \
python3 - "$OUTPUT_DIR/DEPLOYMENT_MANIFEST.json" "$release_name" "$release_sha" "$seed_name" "$seed_sha" "$RELEASE_PATH" "$SEED_PATH" <<'PY'
import json
import os
import sys
from datetime import datetime, timezone

target, release_name, release_sha, seed_name, seed_sha, release_source, seed_source = sys.argv[1:]
manifest = {
    "schema_version": "hospital-offline-delivery/v1",
    "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "delivery_source_commit": os.environ.get("PM_SOURCE_COMMIT", ""),
    "generated_by_script_version": os.environ.get("PM_SCRIPT_VERSION", ""),
    "generated_by_script_sha256": os.environ.get("PM_SCRIPT_SHA256", ""),
    "seed_format_version": os.environ.get("PM_SEED_FORMAT_VERSION", "runtime-seed/v1"),
    "application": {
        "release_package": release_name,
        "release_sha256": release_sha,
        "release_git_sha": "fbf076d54ef75f6981eca6ad5cfb98a3deab73aa",
        "image_tag": "fbf076d5",
        "middle_machine_source_path": release_source,
    },
    "runtime_seed": {
        "seed_package": seed_name,
        "seed_sha256": seed_sha,
        "export_code_sha": "949668df699342af453f2144877dc2219c745932",
        "middle_machine_source_path": seed_source,
        "validated": {
            "ok": True,
            "missing_assets": 0,
            "reference_errors": [],
            "warnings": ["llm_provider skeleton mode; re-enter provider keys in hospital environment"],
        },
    },
    "expected_external_skill_ids": ["chart_qc_0519.v1", "chart_qc_0603.v1"],
    "docs_included": [
        "README.md",
        "hospital-offline-ops-execution-sheet-2026-06-09.md",
        "hospital-offline-deployment-runbook-2026-06-09.md",
    ],
    "scripts_included": [
        "check-env.sh",
        "install.sh",
        "import-seed.sh",
        "verify.sh",
        "validate_offline_delivery_dir.sh",
    ],
    "required_manual_inputs": [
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
        "OCR backend endpoint/key",
    ],
}
with open(target, "w", encoding="utf-8") as f:
    json.dump(manifest, f, ensure_ascii=False, indent=2)
    f.write("\n")
PY

# Pre-handover self-check: the same script ships in the delivery dir so the
# hospital side can rerun it after physical-media transfer, before install.
log "running delivery directory self-check"
"$OUTPUT_DIR/validate_offline_delivery_dir.sh" --delivery-dir "$OUTPUT_DIR" \
  || die "delivery directory self-check failed; see $OUTPUT_DIR/reports/"

log "delivery directory ready: $OUTPUT_DIR"
log "manifest: $OUTPUT_DIR/DEPLOYMENT_MANIFEST.json"
log "next: copy this directory to the hospital server, then run ./validate_offline_delivery_dir.sh and ./install.sh"
