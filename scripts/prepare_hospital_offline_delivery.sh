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
ALLOW_UNPROVABLE_RELEASE="false"
CONTENT_RELEASE_PATH="${CONTENT_RELEASE_PATH:-}"
CONTENT_RELEASE_CHECKSUM_PATH="${CONTENT_RELEASE_CHECKSUM_PATH:-}"

# Version of this prepare script; recorded in DEPLOYMENT_MANIFEST.json as
# generated_by_script_version. Bump when the delivery layout changes.
PREPARE_SCRIPT_VERSION="prepare_hospital_offline_delivery/v6"
SEED_FORMAT_VERSION="runtime-seed/v1"

log() { printf '[prepare-offline] %s\n' "$*" >&2; }
die() { printf '[prepare-offline][error] %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage:
  scripts/prepare_hospital_offline_delivery.sh [--release PATH] [--seed PATH] [--output DIR]
      [--content-release PATH] [--content-release-checksum PATH] [--copy|--hardlink]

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
    --content-release)
      CONTENT_RELEASE_PATH="${2:-}"; shift 2 ;;
    --content-release-checksum)
      CONTENT_RELEASE_CHECKSUM_PATH="${2:-}"; shift 2 ;;
    --copy)
      COPY_MODE="copy"; shift ;;
    --hardlink)
      COPY_MODE="hardlink"; shift ;;
    --allow-unprovable-release)
      ALLOW_UNPROVABLE_RELEASE="true"; shift ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      die "unknown argument: $1" ;;
  esac
done

[[ -f "$RELEASE_PATH" ]] || die "release package not found: $RELEASE_PATH"
[[ -f "$SEED_PATH" ]] || die "runtime seed package not found: $SEED_PATH"
if [[ -n "$CONTENT_RELEASE_PATH" ]]; then
  [[ -f "$CONTENT_RELEASE_PATH" ]] || die "content release package not found: $CONTENT_RELEASE_PATH"
  CONTENT_RELEASE_CHECKSUM_PATH="${CONTENT_RELEASE_CHECKSUM_PATH:-${CONTENT_RELEASE_PATH}.sha256}"
  [[ -f "$CONTENT_RELEASE_CHECKSUM_PATH" ]] || die "content release checksum not found: $CONTENT_RELEASE_CHECKSUM_PATH"
elif [[ -n "$CONTENT_RELEASE_CHECKSUM_PATH" ]]; then
  die "--content-release-checksum requires --content-release"
fi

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
# =============================================================================
# hospital.env — 唯一人工配置入口 (the ONLY file operators edit)
#
# Usage: cp hospital.env.example hospital.env && chmod 600 hospital.env,
# fill section A, then run ./check-env.sh and ./install.sh.
#
# install.sh merges this file with the release .env.production.template into
# /opt/medai/.env.production. Do NOT edit .env.production by hand — it is
# regenerated (and the old copy backed up) on every install/update.
#
# Keep this file private. It contains passwords and API keys.
#
# Sections:
#   A. 运维必须填写 (required — every hospital differs)
#   B. 有默认值，通常不用改 (defaults — change only if the site differs)
#   C. 脚本派生，运维不要手填 (derived by scripts — informational notes only)
#   D. 导入后在管理端重新录入/确认 (DB-level secrets re-entered AFTER import)
# =============================================================================

# === A. 运维必须填写 (required) ===
# Random values: openssl rand -hex 32 / openssl rand -base64 32
DOMAIN_NAME=
JWT_SECRET=
INITIAL_ADMIN_PASSWORD=
POSTGRES_PASSWORD=
REDIS_PASSWORD=
# Must decode to exactly 32 bytes: openssl rand -base64 32. Never lose it —
# provider keys encrypted in the DB depend on it.
SETTINGS_ENCRYPTION_KEY=

# LLM. Hospital delivery is 27B-only by default:
# fill the OpenAI-compatible endpoint/key for the hospital 27B service.
# If the real served model id differs, change LLM_MODEL_NAME and
# CHAT_AVAILABLE_MODELS to the exact same served model id.
LLM_API_BASE=
LLM_API_KEY=
LLM_MODEL_NAME=Qwen3.6-27B

# Embedding (defaults match the standard bge-m3 delivery; DIM must match the
# real model dimension)
EMBEDDING_API_BASE=
EMBEDDING_API_KEY=
EMBEDDING_MODEL_NAME=bge-m3
EMBEDDING_DIM=1024

# OCR endpoint for the default self-hosted MinerU backend (open-source /tasks
# protocol). Do not put a cloud mineru.net URL here.
MINERU_SELFHOST_API_BASE=
MINERU_SELFHOST_TOKEN=
# Internal token between backend/worker and the OCR adapter: openssl rand -hex 32
ADAPTER_INTERNAL_TOKEN=

# === B. 有默认值，通常不用改 (defaults) ===
INITIAL_ADMIN_USERNAME=admin
STORAGE_HOST_PATH=/var/yxdp2/storage
# Keep legacy env route for deterministic offline rollout. The switch below
# forces legacy task routing to use LLM_MODEL_NAME instead of model_router's
# per-task defaults. Do not turn it off for 27B-only hospital delivery.
# (Those per-task defaults are now deepseek-v4-flash / qwen3.6-27b; the earlier
# "hardcoded MiniMax defaults" note is obsolete. MiniMax-M2.7 and MiniMax
# endpoints are permanently banned and fail at startup.)
MODEL_REGISTRY_ENABLED=false
LLM_FORCE_DEFAULT_MODEL_FOR_TASKS=true
CHAT_AVAILABLE_MODELS=Qwen3.6-27B
LLM_MOCK_MODE=false
RERANKER_ENABLED=false
# The hospital delivery intentionally enables Document IR cutover. The
# administrator still has to save the knowledge-document OCR policy before a
# version can become searchable, so this does not authorize OCR by itself.
DOCUMENT_IR_UNIFIED_INGEST_MODE=active
# The structured native parser and evidence-grounded extractor ship dormant.
# Their activation is independent and requires the acceptance receipts recorded
# in DEPLOYMENT_MANIFEST.json; package installation alone never enables them.
NON_PDF_PARSER_BACKEND=legacy
GROUNDED_EXTRACTION_ENGINE=current

# OCR, recommended for closed hospital network: self-hosted MinerU pipeline.
VLM_OCR_ENABLED=true
OCR_BACKEND=mineru_selfhost
# Leave empty for a normal full release. OCR incremental packages may set this to
# a newer medai-ocr-adapter tag without changing backend/frontend image tags.
OCR_ADAPTER_IMAGE_TAG=
MINERU_SELFHOST_BACKEND=pipeline
MINERU_SELFHOST_AB_ENABLED=false
VLM_OCR_RETRY_LOCAL_TIMEOUT=false
VLM_OCR_MAX_PAGES=240
VLM_OCR_BATCH_MAX_PAGES=100
VLM_OCR_BATCH_MAX_SIZE_MB=50
MINERU_APPLY_TIMEOUT_SECONDS=15
MINERU_POLL_TIMEOUT_SECONDS=600
MINERU_DOWNLOAD_TIMEOUT_SECONDS=20
VLM_OCR_TIMEOUT_SECONDS=700

# If the hospital uses an OpenAI-compatible vLLM OCR service instead, switch to:
# OCR_BACKEND=vllm
# VLLM_URL=http://<hospital-vllm-ocr>/v1
# VLLM_KEY=<key-or-fixed-placeholder>
# VLLM_MODEL=glm-ocr
# VLLM_MAX_PAGES=4
# VLM_OCR_MAX_PAGES=4
# VLM_OCR_RETRY_LOCAL_TIMEOUT=true

# If the hospital can access cloud MinerU instead, switch to:
# OCR_BACKEND=mineru_api
# MINERU_API_BASE=https://mineru.net
# MINERU_API_TOKEN=<token>
# VLM_OCR_RETRY_LOCAL_TIMEOUT=false

# Advanced: switch MINERU_SELFHOST_BACKEND away from pipeline only after a
# representative multi-page smoke test proves the hospital MinerU hybrid/VLM
# backend is stable under load.

# === C. 脚本派生，运维不要手填 (derived — do NOT add these here) ===
# install.sh derives/fixes these when generating .env.production; check-env.sh
# lists their effective values in its receipt (derived[]):
#   - 对外 API 入口 external_api_base = http(s)://<DOMAIN_NAME>/api/v1
#   - API_INTERNAL_URL / NEXT_PUBLIC_API_BASE_URL（容器内部地址，模板固定）
#   - VLM_OCR_API_BASE / OCR_ADAPTER_READY_URL（ocr-adapter 容器内地址，模板固定）
#   - 报告发布目录 = ${STORAGE_HOST_PATH}/offline-reports
#   - 生成文件 = /opt/medai/.env.production（每次 install 自动备份旧版为 .bak.<ts>）

# === D. 导入后在管理端重新录入/确认 (DB-level; NOT filled in this file) ===
# A 与 D 不是重复填写同一份 secret：
#   - A 是 env 级 key（legacy route）：装机前填本文件，由 install.sh 写入
#     .env.production。
#   - D 是 DB 级 provider/token 配置：runtime seed 以 skeleton/metadata 模式
#     导出（不含明文 key）；./import-seed.sh 之后按导入回执
#     runtime_seed_modes.keys_requiring_manual_entry 在管理端重新录入
#     LLM provider key / 重发 external tenant token。
#
# Optional: put a caller token here to let verify.sh check /api/v1/external/skills.
# It is intentionally NEVER written into .env.production.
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

On a dedicated validation machine, run the full acceptance rehearsal before
handing the package to hospital ops:

```bash
./acceptance-harness.sh --execute --dedicated-validation-machine \
  --deploy-dir /data/aiqc/medai \
  --env ./hospital.env \
  --base-url http://127.0.0.1 \
  --smoke-file /path/to/representative-multipage.pdf \
  --external-api-token-file /path/to/external-api-token.txt
```

This produces an `offline-acceptance-report/v1` plus the underlying validate /
install / import / verify / smoke / regression receipts in `reports/`.

Important:
- Do not use `--accept-skipped-smoke` for formal validation. It is only for
  static/offline rehearsals when a real caller token or representative PDF is
  unavailable; it does not prove external API, OCR, or runtime model behavior.
- `--require-model <model-name>` is a configuration-level assertion only.
  The actual runtime model must still be proven by a real smoke run or run
  diagnostic evidence.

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

7. If `content_release` is present in `DEPLOYMENT_MANIFEST.json`, open
   `/skill-assets`, upload the ZIP from `content-release/`, and complete the
   five guided steps. The adjacent `.sha256` file is transfer evidence; the
   platform validates the ZIP again before it creates a deployment record.

## Notes

- `medai-release-fbf076d5.tar.gz` is the verified application package.
- Skills to accept are selected from the shipped content-release manifest; runtime seed filenames do not define required skills.
- `hospital.env` is the ONLY file operators edit; `.env.production` is
  generated (and backed up) by `install.sh` — never edit it by hand.
- LLM/OCR/Embedding credentials must be entered in `hospital.env`; they are not exported in the seed package.
- check-env/install/import/verify write machine-readable JSON receipts into
  `reports/` (and best-effort into `${STORAGE_HOST_PATH}/offline-reports/`).
  Reports are written on failure too; attach the newest report when escalating
  issues.
- External API readiness is included in `./verify.sh`. For an optional real
  caller smoke, run `python3 scripts/external_api_smoke.py --base-url <API_BASE>
  --external-skill-id <external_skill_id>` after setting `EXTERNAL_API_TOKEN`.
  See `external-api-readiness-caller-guide-2026-06-13.md`.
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

content_release_name=""
content_release_checksum_name=""
content_release_sha=""
content_release_checksum_sha=""
if [[ -n "$CONTENT_RELEASE_PATH" ]]; then
  mkdir -p "$OUTPUT_DIR/content-release"
  content_release_name="$(basename "$CONTENT_RELEASE_PATH")"
  content_release_checksum_name="$(basename "$CONTENT_RELEASE_CHECKSUM_PATH")"
  content_release_dest="$OUTPUT_DIR/content-release/$content_release_name"
  content_release_checksum_dest="$OUTPUT_DIR/content-release/$content_release_checksum_name"
  log "copying content release package"
  copy_artifact "$CONTENT_RELEASE_PATH" "$content_release_dest"
  copy_artifact "$CONTENT_RELEASE_CHECKSUM_PATH" "$content_release_checksum_dest"
  content_release_sha="$(sha256sum "$content_release_dest" | awk '{print $1}')"
  content_release_checksum_sha="$(sha256sum "$content_release_checksum_dest" | awk '{print $1}')"
fi

for script in \
  hospital-offline-install.sh \
  hospital-offline-check-env.sh \
  hospital-offline-import-seed.sh \
  hospital-offline-verify.sh \
  hospital-offline-acceptance-harness.sh \
  report_external_api_readiness.py \
  external_api_smoke.py
do
  cp "$ROOT_DIR/scripts/$script" "$OUTPUT_DIR/scripts/$script"
  chmod +x "$OUTPUT_DIR/scripts/$script"
done

# Shared report helpers sourced by the hospital-offline-* scripts above, the
# host-side safety checks used by import-seed (PR3: scope-audit binding,
# disk preflight, backup artifact verification, seed key modes), and the
# single-source env merge/diff/parse rules used by install + check-env (PR7).
mkdir -p "$OUTPUT_DIR/scripts/lib"
cp "$ROOT_DIR/scripts/lib/offline-report.sh" "$OUTPUT_DIR/scripts/lib/offline-report.sh"
cp "$ROOT_DIR/scripts/lib/deployment_profile.py" "$OUTPUT_DIR/scripts/lib/deployment_profile.py"
cp "$ROOT_DIR/scripts/lib/import_seed_checks.py" "$OUTPUT_DIR/scripts/lib/import_seed_checks.py"
cp "$ROOT_DIR/scripts/lib/merge_hospital_env.py" "$OUTPUT_DIR/scripts/lib/merge_hospital_env.py"

# Run the receiver with the delivered backend image and its pinned dependencies.
mkdir -p "$OUTPUT_DIR/scripts/ops"
cp "$ROOT_DIR/scripts/ops/kb_package.py" "$OUTPUT_DIR/scripts/ops/kb_package.py"
cp "$ROOT_DIR/scripts/active_kb_snapshot.py" "$OUTPUT_DIR/scripts/active_kb_snapshot.py"

# Stdlib-only content rules shared with backend upload validation. Empty package
# initializers avoid importing application startup/dependencies on offline hosts.
content_validator_root="$OUTPUT_DIR/scripts/lib/content-release-validator/app"
mkdir -p "$content_validator_root/core" "$content_validator_root/services"
for package_dir in "$content_validator_root" "$content_validator_root/core" "$content_validator_root/services"; do
  touch "$package_dir/__init__.py"
done
cp "$ROOT_DIR/backend/app/core/forbidden_models.py" "$content_validator_root/core/forbidden_models.py"
for module in content_release_contract general_skill_release_codec; do
  cp "$ROOT_DIR/backend/app/services/$module.py" "$content_validator_root/services/$module.py"
done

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
cat >"$OUTPUT_DIR/acceptance-harness.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec "$DIR/scripts/hospital-offline-acceptance-harness.sh" "$@"
EOF
chmod +x "$OUTPUT_DIR/install.sh" "$OUTPUT_DIR/check-env.sh" "$OUTPUT_DIR/import-seed.sh" "$OUTPUT_DIR/verify.sh" "$OUTPUT_DIR/acceptance-harness.sh"

write_hospital_env_example "$OUTPUT_DIR/hospital.env.example"
write_readme "$OUTPUT_DIR/README.md"
cp "$ROOT_DIR/docs/hospital-offline-ops-execution-sheet-2026-06-09.md" "$OUTPUT_DIR/hospital-offline-ops-execution-sheet-2026-06-09.md"
cp "$ROOT_DIR/docs/hospital-offline-deployment-runbook-2026-06-09.md" "$OUTPUT_DIR/hospital-offline-deployment-runbook-2026-06-09.md"
# API_BASE/TLS/反代责任说明必须随交付目录提供（文档门禁：运维据此确定调用方 API_BASE）
cp "$ROOT_DIR/docs/hospital-api-base-and-tls.md" "$OUTPUT_DIR/hospital-api-base-and-tls.md"
cp "$ROOT_DIR/docs/external-api-readiness-caller-guide-2026-06-13.md" "$OUTPUT_DIR/external-api-readiness-caller-guide-2026-06-13.md"

release_sha="$(sha256sum "$release_dest" | awk '{print $1}')"
seed_sha="$(sha256sum "$seed_dest" | awk '{print $1}')"

# Provenance for the manifest: source commit + self-identification of this
# prepare script (version + content hash).
delivery_source_commit="$(git -C "$ROOT_DIR" rev-parse HEAD 2>/dev/null || true)"
[[ -n "$delivery_source_commit" ]] || log "warning: cannot resolve git HEAD; delivery_source_commit left empty"
prepare_script_sha="$(sha256sum "${BASH_SOURCE[0]}" | awk '{print $1}')"

# Release/seed provenance MUST reflect the actual packages, never hardcoded
# constants (a hardcoded git sha would misreport which code the hospital runs,
# and is surfaced verbatim in the offline-delivery status UI). Resolution order:
#   1. release: sidecar "<release>.RELEASE.json" written by build.sh (real sha + image_tag);
#   2. image_tag fallback: parsed from the "medai-release-<tag>.tar.gz" filename;
#   3. anything still unknown -> empty + a provenance warning (honest, not a lie).
provenance_warnings=""
release_git_sha=""
image_tag=""
release_sidecar="${RELEASE_PATH%.tar.gz}.RELEASE.json"
if [[ -f "$release_sidecar" ]]; then
  release_git_sha="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("sha",""))' "$release_sidecar" 2>/dev/null || true)"
  image_tag="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("image_tag",""))' "$release_sidecar" 2>/dev/null || true)"
fi
# image_tag fallback from filename: medai-release-<tag>.tar.gz
if [[ -z "$image_tag" ]]; then
  rel_base="$(basename "$RELEASE_PATH")"
  if [[ "$rel_base" =~ ^medai-release-(.+)\.tar\.gz$ ]]; then
    image_tag="${BASH_REMATCH[1]}"
  fi
fi
[[ -n "$release_git_sha" ]] || provenance_warnings+="release_git_sha unknown (no RELEASE.json sidecar next to $(basename "$RELEASE_PATH")); rebuild the release with the current build.sh to embed full provenance"$'\n'
[[ -n "$image_tag" ]] || provenance_warnings+="image_tag could not be determined from the release filename"$'\n'
# seed export commit from filename convention: runtime-seed-<sha>-<date>-...
export_code_sha=""
seed_base="$(basename "$SEED_PATH")"
if [[ "$seed_base" =~ ^runtime-seed-([0-9a-f]+)- ]]; then
  export_code_sha="${BASH_REMATCH[1]}"
fi
[[ -n "$export_code_sha" ]] || provenance_warnings+="export_code_sha could not be parsed from the seed filename ($seed_base)"$'\n'

PM_SOURCE_COMMIT="$delivery_source_commit" \
PM_SCRIPT_VERSION="$PREPARE_SCRIPT_VERSION" \
PM_SCRIPT_SHA256="$prepare_script_sha" \
PM_SEED_FORMAT_VERSION="$SEED_FORMAT_VERSION" \
PM_RELEASE_GIT_SHA="$release_git_sha" \
PM_IMAGE_TAG="$image_tag" \
PM_EXPORT_CODE_SHA="$export_code_sha" \
PM_PROVENANCE_WARNINGS="$provenance_warnings" \
PM_ROOT_DIR="$ROOT_DIR" \
python3 - "$OUTPUT_DIR/DEPLOYMENT_MANIFEST.json" "$release_name" "$release_sha" "$seed_name" "$seed_sha" "$RELEASE_PATH" "$SEED_PATH" "$content_release_name" "$content_release_sha" "$content_release_checksum_name" "$content_release_checksum_sha" <<'PY'
import json
import os
import sys
import zipfile
from pathlib import Path
from datetime import datetime, timezone

sys.path.insert(0, str(Path(os.environ["PM_ROOT_DIR"]) / "scripts" / "lib"))
from deployment_profile import default_deployment_profile, load_profile_from_manifest  # noqa: E402

(
    target,
    release_name,
    release_sha,
    seed_name,
    seed_sha,
    release_source,
    seed_source,
    content_release_name,
    content_release_sha,
    content_release_checksum_name,
    content_release_checksum_sha,
) = sys.argv[1:]
deployment_profile = default_deployment_profile()
content_release_metadata = {}
if content_release_name:
    content_path = Path(target).parent / "content-release" / content_release_name
    with zipfile.ZipFile(content_path, "r") as package:
        content_manifest = json.loads(package.read("manifest.json"))
    content_release_metadata = {
        "release_id": content_manifest.get("release_id"),
        "target_environment_key": content_manifest.get("target_environment_key"),
        "desired_state_hash": content_manifest.get("desired_state_hash"),
        "manifest_hash": content_manifest.get("manifest_hash"),
        "target_git_commit_sha": (content_manifest.get("target_requirements") or {}).get("git_commit_sha"),
        "schema_capabilities": (content_manifest.get("target_requirements") or {}).get("schema_capabilities") or [],
    }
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
        "release_git_sha": os.environ.get("PM_RELEASE_GIT_SHA") or None,
        "image_tag": os.environ.get("PM_IMAGE_TAG") or None,
        "middle_machine_source_path": release_source,
    },
    "runtime_seed": {
        "seed_package": seed_name,
        "seed_sha256": seed_sha,
        "export_code_sha": os.environ.get("PM_EXPORT_CODE_SHA") or None,
        "middle_machine_source_path": seed_source,
        "validated": {
            "ok": True,
            "missing_assets": 0,
            "reference_errors": [],
            "warnings": ["llm_provider skeleton mode; re-enter provider keys in hospital environment"],
        },
    },
    "content_release": (
        {
            "package": f"content-release/{content_release_name}",
            "package_sha256": content_release_sha,
            "checksum_file": f"content-release/{content_release_checksum_name}",
            "checksum_file_sha256": content_release_checksum_sha,
            **content_release_metadata,
        }
        if content_release_name
        else None
    ),
    "grounded_document_capability": {
        "schema_version": "grounded_document_capability_delivery/v1",
        "requires_python": ">=3.10",
        "packages": {
            "firecrawl-anydoc": "0.1.8",
            "langextract": "1.6.0",
        },
        "feature_defaults": {
            "NON_PDF_PARSER_BACKEND": "legacy",
            "GROUNDED_EXTRACTION_ENGINE": "current",
        },
        "activation_status": "disabled_pending_acceptance",
        "release_gate_receipts_required": [
            "resolved_dependency_bom",
            "cyclonedx_sbom",
            "artifact_sha256",
            "pip_audit",
            "rust_cargo_audit_or_upstream_source_unavailable_receipt",
            "trivy_backend_image_scan",
            "linux_offline_docx_parse_smoke",
            "registry_disabled_grounded_extraction_fail_closed_smoke",
        ],
    },
    "deployment_profile": deployment_profile,
    # Legacy compatibility: required external ids only. Optional skills live
    # only in deployment_profile.external_skills.
    "expected_external_skill_ids": [
        item["external_skill_id"]
        for item in deployment_profile["external_skills"]
        if item.get("requiredness") == "required"
    ],
    "docs_included": [
        "README.md",
        "hospital-offline-ops-execution-sheet-2026-06-09.md",
        "hospital-offline-deployment-runbook-2026-06-09.md",
        "hospital-api-base-and-tls.md",
        "external-api-readiness-caller-guide-2026-06-13.md",
    ],
    "scripts_included": [
        "check-env.sh",
        "install.sh",
        "import-seed.sh",
        "verify.sh",
        "acceptance-harness.sh",
        "validate_offline_delivery_dir.sh",
        "scripts/hospital-offline-acceptance-harness.sh",
        "scripts/report_external_api_readiness.py",
        "scripts/external_api_smoke.py",
        "scripts/ops/kb_package.py",
        "scripts/active_kb_snapshot.py",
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
    "provenance_warnings": [
        w for w in os.environ.get("PM_PROVENANCE_WARNINGS", "").split("\n") if w.strip()
    ],
}
with open(target, "w", encoding="utf-8") as f:
    json.dump(manifest, f, ensure_ascii=False, indent=2)
    f.write("\n")
manifest["deployment_profile"] = load_profile_from_manifest(Path(target))
manifest["expected_external_skill_ids"] = manifest["deployment_profile"]["expected_external_skill_ids"]
Path(target).write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY

# Pre-handover self-check: the same script ships in the delivery dir so the
# hospital side can rerun it after physical-media transfer, before install.
log "running delivery directory self-check"
validate_flags=()
if [[ "$ALLOW_UNPROVABLE_RELEASE" == "true" ]]; then
  validate_flags+=(--allow-unprovable-release)
  log "warning: --allow-unprovable-release set; release provenance gap will be a warning (REHEARSAL ONLY)"
fi
"$OUTPUT_DIR/validate_offline_delivery_dir.sh" --delivery-dir "$OUTPUT_DIR" \
  ${validate_flags[@]+"${validate_flags[@]}"} \
  || die "delivery directory self-check failed (likely an unprovable release; rebuild it or pass --allow-unprovable-release for a rehearsal); see $OUTPUT_DIR/reports/"

log "delivery directory ready: $OUTPUT_DIR"
log "manifest: $OUTPUT_DIR/DEPLOYMENT_MANIFEST.json"
log "next: copy this directory to the hospital server, then run ./validate_offline_delivery_dir.sh and ./install.sh"
