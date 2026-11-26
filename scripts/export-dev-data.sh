#!/usr/bin/env bash
# =============================================================================
# 从本地开发环境导出数据，输出格式与 restore.sh 兼容。
#
# 用法:
#   ./scripts/export-dev-data.sh [--db-only]
#
# 输出:
#   data-export/<timestamp>/ 目录，可直接用于生产环境 restore.sh 导入
#
# 前提:
#   本地 docker-compose 的 postgres/qdrant/redis 正在运行
# =============================================================================
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DB_ONLY=false

log() { printf '[export] %s\n' "$*"; }
warn() { printf '[export][warn] %s\n' "$*" >&2; }
die() { printf '[export][error] %s\n' "$*" >&2; exit 1; }

# ──────────────────────────────────────────
# 本地开发环境参数
# ──────────────────────────────────────────
PG_HOST="${PG_HOST:-127.0.0.1}"
PG_PORT="${PG_PORT:-5432}"
PG_USER="${PG_USER:-postgres}"
PG_PASSWORD="${PG_PASSWORD:-postgres}"
PG_DB="${PG_DB:-pharmacy_review}"

QDRANT_URL="${QDRANT_URL:-http://127.0.0.1:6333}"
QDRANT_API_KEY="${QDRANT_API_KEY:-}"

REDIS_HOST="${REDIS_HOST:-127.0.0.1}"
REDIS_PORT="${REDIS_PORT:-6379}"
STORAGE_ROOT="${HOST_STORAGE_ROOT:-${STORAGE_ROOT:-$HOME/.yxdp2/storage}}"

# ──────────────────────────────────────────
# 参数解析
# ──────────────────────────────────────────
while (($# > 0)); do
  case "$1" in
    --db-only) DB_ONLY=true ;;
    *) die "未知参数: $1" ;;
  esac
  shift
done

# ──────────────────────────────────────────
# 前置检查
# ──────────────────────────────────────────
command -v python3 >/dev/null 2>&1 || die "需要 python3"
command -v gzip >/dev/null 2>&1 || die "需要 gzip"
command -v tar >/dev/null 2>&1 || die "需要 tar"

# 检查 pg_dump (可能在 Docker 里或本机)
if command -v pg_dump >/dev/null 2>&1; then
  PG_DUMP_CMD="pg_dump"
elif docker exec pharmacy_review_pg pg_dump --version >/dev/null 2>&1; then
  PG_DUMP_CMD="docker"
else
  die "需要 pg_dump 命令，或本地 Docker 中有 pharmacy_review_pg 容器"
fi

# ──────────────────────────────────────────
# 创建输出目录
# ──────────────────────────────────────────
TIMESTAMP="$(date +%F_%H%M%S)"
EXPORT_DIR="$ROOT_DIR/data-export/$TIMESTAMP"
mkdir -p "$EXPORT_DIR"

log "=========================================="
log "导出本地开发数据"
log "输出目录: $EXPORT_DIR"
log "=========================================="

# ──────────────────────────────────────────
# 1. 导出 PostgreSQL
# ──────────────────────────────────────────
log "导出 PostgreSQL ($PG_DB)"
if [[ "$PG_DUMP_CMD" == "docker" ]]; then
  docker exec -e PGPASSWORD="$PG_PASSWORD" pharmacy_review_pg \
    pg_dump -h 127.0.0.1 -U "$PG_USER" "$PG_DB" | gzip > "$EXPORT_DIR/postgres.sql.gz"
else
  PGPASSWORD="$PG_PASSWORD" pg_dump -h "$PG_HOST" -p "$PG_PORT" -U "$PG_USER" "$PG_DB" \
    | gzip > "$EXPORT_DIR/postgres.sql.gz"
fi
log "PostgreSQL 导出完成: $(du -h "$EXPORT_DIR/postgres.sql.gz" | cut -f1)"

# ──────────────────────────────────────────
# 2. 导出 Qdrant snapshots
# ──────────────────────────────────────────
if [[ "$DB_ONLY" == "false" ]]; then
  log "导出 Qdrant snapshots"
  mkdir -p "$EXPORT_DIR/qdrant-snapshots"
  python3 - "$EXPORT_DIR/qdrant-snapshots" "$QDRANT_URL" "$QDRANT_API_KEY" <<'PY'
import json
import os
import shutil
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from urllib.error import HTTPError, URLError

backup_root = Path(sys.argv[1])
base = sys.argv[2].rstrip("/")
api_key = sys.argv[3].strip() if len(sys.argv) > 3 else ""


def open_url(path, method="GET"):
    req = urllib.request.Request(base + path, method=method)
    if api_key:
        req.add_header("api-key", api_key)
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.load(resp)


try:
    payload = open_url("/collections")
except (HTTPError, URLError, OSError) as exc:
    print(f"Qdrant 不可达 ({exc})，跳过 snapshot 导出", file=sys.stderr)
    raise SystemExit(0)

collections = [
    item["name"]
    for item in payload.get("result", {}).get("collections", [])
    if item.get("name")
]
if not collections:
    print("无 Qdrant collection，跳过", file=sys.stderr)
    raise SystemExit(0)

manifest = {}
for collection in collections:
    quoted = urllib.parse.quote(collection, safe="")
    try:
        snap_resp = open_url(f"/collections/{quoted}/snapshots?wait=true", method="POST")
    except HTTPError as exc:
        print(f"  跳过 {collection}: {exc}", file=sys.stderr)
        continue

    snap_meta = snap_resp.get("result") or {}
    snap_name = snap_meta.get("name")
    if not snap_name:
        print(f"  跳过 {collection}: snapshot 创建失败", file=sys.stderr)
        continue

    snapshot_path = f"/collections/{quoted}/snapshots/{urllib.parse.quote(snap_name, safe='')}"
    try:
        target_dir = backup_root / collection
        target_dir.mkdir(parents=True, exist_ok=True)
        target_path = target_dir / snap_name

        req = urllib.request.Request(base + snapshot_path, method="GET")
        if api_key:
            req.add_header("api-key", api_key)
        with urllib.request.urlopen(req, timeout=600) as resp, target_path.open("wb") as fh:
            shutil.copyfileobj(resp, fh)
    finally:
        try:
            open_url(f"{snapshot_path}?wait=true", method="DELETE")
        except Exception as exc:
            print(f"Warning: failed to delete Qdrant snapshot {collection!r}/{snap_name!r}: {exc}", file=sys.stderr)

    manifest[collection] = {
        "snapshot_name": snap_name,
        "relative_path": str(target_path.relative_to(backup_root)),
        "checksum": snap_meta.get("checksum"),
    }
    print(f"  {collection}: {snap_name}")

if manifest:
    (backup_root / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
PY
  log "Qdrant 导出完成"
fi

# ──────────────────────────────────────────
# 3. 导出 Redis RDB
# ──────────────────────────────────────────
if [[ "$DB_ONLY" == "false" ]]; then
  log "导出 Redis RDB"
  # 触发 BGSAVE 并等待完成
  if command -v redis-cli >/dev/null 2>&1; then
    local_before="$(redis-cli -h "$REDIS_HOST" -p "$REDIS_PORT" LASTSAVE 2>/dev/null || true)"
    redis-cli -h "$REDIS_HOST" -p "$REDIS_PORT" BGSAVE >/dev/null 2>&1 || true
    for _i in $(seq 1 30); do
      local_after="$(redis-cli -h "$REDIS_HOST" -p "$REDIS_PORT" LASTSAVE 2>/dev/null || true)"
      [[ "$local_after" != "$local_before" ]] && break
      sleep 1
    done
  elif docker exec pharmacy_review_redis redis-cli ping >/dev/null 2>&1; then
    docker exec pharmacy_review_redis sh -c '
      before="$(redis-cli LASTSAVE)"
      redis-cli BGSAVE >/dev/null
      for i in $(seq 1 30); do
        [ "$(redis-cli LASTSAVE)" != "$before" ] && break
        sleep 1
      done
    '
  fi

  # 找到 Redis 数据文件
  local_redis_rdb=""
  if docker exec pharmacy_review_redis test -f /data/dump.rdb 2>/dev/null; then
    docker cp pharmacy_review_redis:/data/dump.rdb "$EXPORT_DIR/redis.rdb"
    local_redis_rdb="$EXPORT_DIR/redis.rdb"
  elif [[ -f "$ROOT_DIR/infra/redis/dump.rdb" ]]; then
    cp "$ROOT_DIR/infra/redis/dump.rdb" "$EXPORT_DIR/redis.rdb"
    local_redis_rdb="$EXPORT_DIR/redis.rdb"
  fi

  if [[ -n "$local_redis_rdb" ]]; then
    log "Redis 导出完成: $(du -h "$local_redis_rdb" | cut -f1)"
  else
    warn "未找到 Redis RDB 文件，跳过"
  fi
fi

# ──────────────────────────────────────────
# 4. 打包 storage/
# ──────────────────────────────────────────
if [[ "$DB_ONLY" == "false" && -d "$STORAGE_ROOT" ]]; then
  log "打包 storage/ ($STORAGE_ROOT)"
  tar -czf "$EXPORT_DIR/storage.tar.gz" -C "$STORAGE_ROOT" .
  log "storage 打包完成: $(du -h "$EXPORT_DIR/storage.tar.gz" | cut -f1)"
fi

# ──────────────────────────────────────────
# 5. 生成 manifest.json
# ──────────────────────────────────────────
python3 - "$EXPORT_DIR" "$DB_ONLY" <<'PY'
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

export_dir = Path(sys.argv[1])
db_only = sys.argv[2] == "true"

payload = {
    "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "source": "dev-export",
    "git_sha": "dev",
    "git_branch": "dev",
    "db_only": db_only,
    "image_tag": "latest",
    "files": {
        "postgres": "postgres.sql.gz",
        "qdrant": "qdrant-snapshots" if (export_dir / "qdrant-snapshots").exists() else None,
        "redis": "redis.rdb" if (export_dir / "redis.rdb").exists() else None,
        "storage": "storage.tar.gz" if (export_dir / "storage.tar.gz").exists() else None,
    },
}
if (export_dir / "qdrant-snapshots" / "manifest.json").exists():
    payload["qdrant"] = json.loads(
        (export_dir / "qdrant-snapshots" / "manifest.json").read_text(encoding="utf-8")
    )

(export_dir / "manifest.json").write_text(
    json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
PY

# ──────────────────────────────────────────
# 完成
# ──────────────────────────────────────────
log "=========================================="
log "导出完成!"
log "目录: $EXPORT_DIR"
log "内容:"
ls -lh "$EXPORT_DIR/"
log "=========================================="
log ""
log "部署到生产环境:"
log "  1. 将 $EXPORT_DIR 传到生产服务器"
log "  2. 在生产服务器执行: ./scripts/deploy.sh install <release.tar.gz>"
log "  3. 导入数据: ./scripts/restore.sh <export-dir-path>"
log ""
