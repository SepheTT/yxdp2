#!/usr/bin/env bash
# Install the supplemental reranker offline asset pack into a source/venv host.
# Safety invariant: this script only deletes a dedicated bge-reranker-* model
# directory after path validation; it must never rm arbitrary operator input.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${PYTHON_BIN:-$ROOT_DIR/backend/.venv/bin/python}"
TARGET_MODEL_DIR="${TARGET_MODEL_DIR:-$HOME/.cache/medai/models/bge-reranker-v2-m3}"
ASSET_INPUT="${1:-}"
WORK_DIR=""

log() { printf '[reranker-install] %s\n' "$*"; }
die() { printf '[reranker-install][error] %s\n' "$*" >&2; exit 1; }

validate_target_model_dir() {
  local normalized
  normalized="$("$PYTHON_BIN" - "$TARGET_MODEL_DIR" <<'PY'
from __future__ import annotations

from pathlib import Path
import sys

target = Path(sys.argv[1]).expanduser().resolve(strict=False)
home = Path.home().resolve(strict=False)
blocked = {Path("/"), Path("/opt"), Path("/usr"), Path("/var"), Path("/tmp"), home}
if (
    target in blocked
    or len(target.parts) < 4
    or "bge-reranker" not in target.name
):
    raise SystemExit(
        f"unsafe TARGET_MODEL_DIR={target}; expected a dedicated .../bge-reranker-* model directory"
    )
print(target)
PY
)" || die "TARGET_MODEL_DIR 不安全: $TARGET_MODEL_DIR"
  TARGET_MODEL_DIR="$normalized"
}

cleanup() {
  if [[ -n "${WORK_DIR:-}" && -d "$WORK_DIR" ]]; then
    rm -rf "$WORK_DIR"
  fi
}
trap cleanup EXIT

[[ -n "$ASSET_INPUT" ]] || die "用法: $0 <reranker-offline-assets-dir-or-tar.gz>"
[[ -x "$PYTHON_BIN" ]] || die "Python 不存在或不可执行: $PYTHON_BIN"
validate_target_model_dir

if [[ -d "$ASSET_INPUT" ]]; then
  ASSET_DIR="$ASSET_INPUT"
elif [[ -f "$ASSET_INPUT" ]]; then
  WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/reranker-assets.XXXXXX")"
  tar -xzf "$ASSET_INPUT" -C "$WORK_DIR"
  ASSET_DIR="$(find "$WORK_DIR" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
else
  die "资产路径不存在: $ASSET_INPUT"
fi

[[ -d "$ASSET_DIR/wheelhouse" ]] || die "资产包缺少 wheelhouse: $ASSET_DIR"
[[ -d "$ASSET_DIR/models" ]] || die "资产包缺少 models: $ASSET_DIR"

log "离线安装 FlagEmbedding 到 $PYTHON_BIN"
"$PYTHON_BIN" -m pip install --no-index --find-links "$ASSET_DIR/wheelhouse" \
  "FlagEmbedding==1.4.0" "transformers==4.57.6" "huggingface-hub>=0.23.0"

MODEL_SRC="$(find "$ASSET_DIR/models" -mindepth 1 -maxdepth 1 -type d | head -n 1)"
[[ -n "$MODEL_SRC" ]] || die "资产包 models/ 下没有模型目录"
mkdir -p "$(dirname "$TARGET_MODEL_DIR")"
rm -rf "$TARGET_MODEL_DIR"
cp -R "$MODEL_SRC" "$TARGET_MODEL_DIR"
log "模型已安装到: $TARGET_MODEL_DIR"

log "验证 BGE reranker 可加载"
PYTHONPATH="$ROOT_DIR/backend:${PYTHONPATH:-}" \
RERANKER_ENABLED=true \
RERANKER_MODEL_NAME="$TARGET_MODEL_DIR" \
RERANKER_USE_FP16=false \
EVIDENCE_RERANK_STRATEGY=hybrid \
EVIDENCE_RERANK_LLM_FALLBACK_ENABLED=false \
HF_HUB_OFFLINE=1 \
TRANSFORMERS_OFFLINE=1 \
"$PYTHON_BIN" -m app.cli.reranker_check --load-model

cat <<EOF

请把以下配置写入对应运行环境：
  RERANKER_ENABLED=true
  RERANKER_MODEL_NAME=$TARGET_MODEL_DIR
  RERANKER_USE_FP16=false
  EVIDENCE_RERANK_STRATEGY=hybrid
  EVIDENCE_RERANK_LLM_FALLBACK_ENABLED=false
  HF_HUB_OFFLINE=1
  TRANSFORMERS_OFFLINE=1

并重启 backend worker / backend API 进程。
EOF
