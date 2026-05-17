#!/usr/bin/env bash
# =============================================================================
# 把 skill bundle tarball 同步到生产 STORAGE_HOST_PATH/bundles/。
#
# 用法:
#   ./scripts/sync-bundles.sh <bundles.tar.gz>
#   ./scripts/sync-bundles.sh <data-export-dir>     # 自动找 storage.tar.gz
#
# 在源端 (Mac) 打 tar 的推荐姿势 (避免 AppleDouble ._* 元数据)：
#   COPYFILE_DISABLE=1 tar -czf /tmp/bundles.tar.gz \
#     --exclude='.tmp' --exclude='.DS_Store' --exclude='._*' \
#     -C <yxdp2_repo>/storage bundles/
#
# 安全特性:
#   - 只覆盖 bundles/ 目录，不动 PostgreSQL / Qdrant / Redis
#   - 现有 bundles/ 自动备份为 bundles.bak.<timestamp>/
#   - 解压后自动 chown:1000 + chmod a+rX，匹配 sandbox 容器用户
#   - 完成后自动调 validate-bundles.sh 验证
#
# 设计意图:
#   restore.sh 会 drop DB，太激进；sync-bundles.sh 只补磁盘文件。
#   适合"DB 已迁好但 storage/bundles 漏迁"这种场景。
# =============================================================================
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT_DIR/.env.production"

log()  { printf '[sync-bundles] %s\n' "$*"; }
warn() { printf '[sync-bundles][warn] %s\n' "$*" >&2; }
die()  { printf '[sync-bundles][error] %s\n' "$*" >&2; exit 1; }

usage() {
  sed -n '2,/^# =============/p' "$0" | sed 's/^# \?//'
}

[[ $# -ge 1 ]] || { usage; exit 1; }

INPUT="$1"
[[ -e "$INPUT" ]] || die "输入路径不存在: $INPUT"

# 解析输入：tarball 或 data-export 目录
if [[ -d "$INPUT" ]]; then
  TARBALL="$INPUT/storage.tar.gz"
  [[ -f "$TARBALL" ]] || die "目录里没找到 storage.tar.gz: $TARBALL"
  log "data-export 目录模式，使用 $TARBALL"
elif [[ -f "$INPUT" ]]; then
  TARBALL="$INPUT"
else
  die "输入既不是文件也不是目录: $INPUT"
fi

# 加载 STORAGE_HOST_PATH
[[ -f "$ENV_FILE" ]] || die "未找到 $ENV_FILE"
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a
STORAGE_HOST_PATH="${STORAGE_HOST_PATH:-/var/yxdp2/storage}"

[[ -d "$STORAGE_HOST_PATH" ]] || die "STORAGE_HOST_PATH 不存在: $STORAGE_HOST_PATH"

# 探测 tar 内的顶层目录结构，决定怎么解压
log "探测 tar 内部结构..."
TOP_ENTRIES=$(tar -tzf "$TARBALL" 2>/dev/null | head -5)
log "$TOP_ENTRIES"

# 准备目标目录
TARGET="$STORAGE_HOST_PATH/bundles"
if [[ -d "$TARGET" ]]; then
  BAK="$STORAGE_HOST_PATH/bundles.bak.$(date +%F_%H%M%S)"
  log "备份现有 bundles → $BAK"
  sudo mv "$TARGET" "$BAK"
fi
sudo mkdir -p "$TARGET"

# 解压策略：
#   - storage.tar.gz （来自 export-dev-data.sh）顶层是 storage/bundles/...
#   - 纯 bundles.tar.gz 顶层是 bundles/...
TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

log "解压到临时目录: $TMP_DIR"
sudo tar -xzf "$TARBALL" -C "$TMP_DIR"

# 找 bundles 目录在哪
if [[ -d "$TMP_DIR/storage/bundles" ]]; then
  SRC="$TMP_DIR/storage/bundles"
elif [[ -d "$TMP_DIR/bundles" ]]; then
  SRC="$TMP_DIR/bundles"
else
  die "tar 内既没有 storage/bundles/ 也没有 bundles/，格式不识别"
fi

log "搬运 $SRC → $TARGET"
sudo cp -a "$SRC/." "$TARGET/"

# 清理 macOS AppleDouble / .DS_Store 残留（如果源端是 Mac 直接 tar 出来的）
appledouble_count=$(sudo find "$TARGET" \( -name '._*' -o -name '.DS_Store' \) -type f 2>/dev/null | wc -l | tr -d ' ')
if (( appledouble_count > 0 )); then
  log "清理 $appledouble_count 个 macOS 元数据文件 (._* / .DS_Store)"
  sudo find "$TARGET" \( -name '._*' -o -name '.DS_Store' \) -type f -delete
fi

log "修权限：chown 1000:1000 + chmod a+rX"
sudo chown -R 1000:1000 "$TARGET"
sudo chmod -R a+rX "$TARGET"

file_count=$(sudo find "$TARGET" -type f | wc -l | tr -d ' ')
size=$(sudo du -sh "$TARGET" | cut -f1)
log "完成：$TARGET 共 $file_count 个文件，$size"

# 自动跑校验
if [[ -x "$ROOT_DIR/scripts/validate-bundles.sh" ]]; then
  log "运行 validate-bundles.sh 复查..."
  if "$ROOT_DIR/scripts/validate-bundles.sh"; then
    log "✅ 同步 + 校验完成"
  else
    warn "校验未完全通过，看上面的告警决定是否还需要进一步操作"
    exit 2
  fi
fi
