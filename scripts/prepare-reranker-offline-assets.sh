#!/usr/bin/env bash
# Build a supplemental offline asset pack for source/venv deployments.
#
# Docker releases already bake FlagEmbedding and the BGE model into backend and
# worker images. This script is for operators who also need a no-network
# wheelhouse + model directory for manual venv installs.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-python3}"
RERANKER_PACKAGE="${RERANKER_PACKAGE:-FlagEmbedding==1.4.0}"
RERANKER_TRANSFORMERS_PACKAGE="${RERANKER_TRANSFORMERS_PACKAGE:-transformers==4.57.6}"
RERANKER_MODEL_REPO="${RERANKER_MODEL_REPO:-BAAI/bge-reranker-v2-m3}"
RERANKER_MODEL_DIR_NAME="${RERANKER_MODEL_DIR_NAME:-bge-reranker-v2-m3}"
RERANKER_TARGET_PLATFORM="${RERANKER_TARGET_PLATFORM:-manylinux2014_x86_64}"
RERANKER_TARGET_PYTHON_VERSION="${RERANKER_TARGET_PYTHON_VERSION:-3.11}"
RERANKER_TARGET_IMPLEMENTATION="${RERANKER_TARGET_IMPLEMENTATION:-cp}"
RERANKER_TARGET_ABI="${RERANKER_TARGET_ABI:-cp311}"
RERANKER_DOWNLOAD_CURRENT_PLATFORM="${RERANKER_DOWNLOAD_CURRENT_PLATFORM:-false}"
OUT_DIR="${1:-$ROOT_DIR/releases/reranker-offline-assets-$(date -u +%Y%m%dT%H%M%SZ)}"

log() { printf '[reranker-assets] %s\n' "$*"; }
die() { printf '[reranker-assets][error] %s\n' "$*" >&2; exit 1; }

command -v "$PYTHON_BIN" >/dev/null 2>&1 || die "缺少 Python: $PYTHON_BIN"
"$PYTHON_BIN" -m pip --version >/dev/null 2>&1 || die "$PYTHON_BIN 不可执行 pip"

mkdir -p "$OUT_DIR/wheelhouse" "$OUT_DIR/models"

log "下载 Python wheels: $RERANKER_PACKAGE"
pip_download_args=(--dest "$OUT_DIR/wheelhouse")
if [[ "$RERANKER_DOWNLOAD_CURRENT_PLATFORM" == "true" ]]; then
  log "使用当前机器平台下载 wheels（仅适合同 OS/arch 目标机）"
else
  log "目标 wheel 平台: platform=$RERANKER_TARGET_PLATFORM python=$RERANKER_TARGET_PYTHON_VERSION abi=$RERANKER_TARGET_ABI"
  pip_download_args+=(
    --platform "$RERANKER_TARGET_PLATFORM"
    --python-version "$RERANKER_TARGET_PYTHON_VERSION"
    --implementation "$RERANKER_TARGET_IMPLEMENTATION"
    --abi "$RERANKER_TARGET_ABI"
    --only-binary=:all:
  )
fi
"$PYTHON_BIN" -m pip download \
  "${pip_download_args[@]}" \
  "$RERANKER_PACKAGE" \
  "$RERANKER_TRANSFORMERS_PACKAGE" \
  "huggingface-hub>=0.23.0"

TMP_VENV="$OUT_DIR/.prefetch-venv"
log "创建临时 venv 用于下载 HuggingFace 模型"
"$PYTHON_BIN" -m venv "$TMP_VENV"
"$TMP_VENV/bin/python" -m pip install --upgrade pip >/dev/null
"$TMP_VENV/bin/python" -m pip install "huggingface-hub>=0.23.0" >/dev/null

log "下载 BGE reranker 模型: $RERANKER_MODEL_REPO"
HF_HUB_DISABLE_TELEMETRY=1 "$TMP_VENV/bin/python" - "$RERANKER_MODEL_REPO" "$OUT_DIR/models/$RERANKER_MODEL_DIR_NAME" <<'PY'
from __future__ import annotations

import sys

from huggingface_hub import snapshot_download

repo = sys.argv[1]
local_dir = sys.argv[2]
snapshot_download(repo_id=repo, local_dir=local_dir, local_dir_use_symlinks=False)
print(f"model={repo} local_dir={local_dir}")
PY
rm -rf "$TMP_VENV"

cat >"$OUT_DIR/README.txt" <<EOF
MedAI BGE reranker offline assets

Package:
  $RERANKER_PACKAGE
  $RERANKER_TRANSFORMERS_PACKAGE

Model:
  $RERANKER_MODEL_REPO

Install on a no-network source/venv host:
  ./scripts/install-reranker-offline-assets.sh $OUT_DIR

Wheel target:
  platform=$RERANKER_TARGET_PLATFORM
  python=$RERANKER_TARGET_PYTHON_VERSION
  implementation=$RERANKER_TARGET_IMPLEMENTATION
  abi=$RERANKER_TARGET_ABI

Recommended runtime env:
  RERANKER_ENABLED=true
  RERANKER_MODEL_NAME=<installed model directory>
  RERANKER_USE_FP16=false
  EVIDENCE_RERANK_STRATEGY=hybrid
  EVIDENCE_RERANK_LLM_FALLBACK_ENABLED=false
  HF_HUB_OFFLINE=1
  TRANSFORMERS_OFFLINE=1
EOF

TARBALL="$OUT_DIR.tar.gz"
tar -czf "$TARBALL" -C "$(dirname "$OUT_DIR")" "$(basename "$OUT_DIR")"
log "离线资产目录: $OUT_DIR"
log "离线资产包: $TARBALL"
