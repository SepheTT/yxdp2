#!/usr/bin/env bash
# =============================================================================
# 校验所有 ready / published skill_version 的 bundle 文件在磁盘上真实存在且非空。
#
# 用法:
#   ./scripts/validate-bundles.sh                # 静默模式，仅报问题
#   ./scripts/validate-bundles.sh --verbose      # 列出所有 skill 的检查结果
#
# 退出码:
#   0  = 全部 OK
#   2  = 有 skill 的 bundle 缺失或为空
#   3  = 无法连接 DB / 配置错误
#
# 设计意图:
#   DB 中 skill_versions.bundle_status='ready' 但 bundle_root_path 在磁盘上
#   不存在/为空 → skill 调用时只会得到 LLM 文字描述，无真实产物。
#   这种情况 deploy.sh install/update 不会自然报错，需要专门校验。
# =============================================================================
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="$ROOT_DIR/.env.production"
COMPOSE_FILE="$ROOT_DIR/docker-compose.prod.yml"
VERBOSE=false

while (($# > 0)); do
  case "$1" in
    --verbose|-v) VERBOSE=true ;;
    -h|--help)
      sed -n '2,/^# =============/p' "$0" | sed 's/^# \?//'
      exit 0
      ;;
    *) printf '[validate-bundles][error] 未知参数: %s\n' "$1" >&2; exit 3 ;;
  esac
  shift
done

log()   { printf '[validate-bundles] %s\n' "$*"; }
warn()  { printf '[validate-bundles][warn] %s\n' "$*" >&2; }
die()   { printf '[validate-bundles][error] %s\n' "$*" >&2; exit "${2:-3}"; }

[[ -f "$ENV_FILE" ]] || die "未找到 $ENV_FILE"
set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

STORAGE_HOST_PATH="${STORAGE_HOST_PATH:-/var/yxdp2/storage}"

# 容器内 bundle_root_path 通常以 /data/storage/ 开头，剥离这个前缀后拼成宿主机路径
container_to_host() {
  local p="$1"
  case "$p" in
    /data/storage/*) printf '%s' "${p/#\/data\/storage/${STORAGE_HOST_PATH}}" ;;
    "$STORAGE_HOST_PATH"/*) printf '%s' "$p" ;;
    /Users/*|/home/*|/root/*)
      # dev 机绝对路径 — 不可达，单独打 tag
      printf 'DEV_PATH:%s' "$p"
      ;;
    *) printf '%s' "$p" ;;
  esac
}

cd "$ROOT_DIR"

# 拉取所有 ready 且 published 的版本
ROWS=$(docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" exec -T postgres \
  psql -U postgres -d pharmacy_review -t -A -F'|' -c \
  "SELECT s.skill_name, sv.skill_id, sv.skill_version_id, sv.bundle_root_path
   FROM skill_versions sv JOIN skills s ON s.skill_id=sv.skill_id
   WHERE sv.bundle_status='ready' AND sv.is_published=1
   ORDER BY s.skill_name;" 2>/dev/null) || die "无法连接 PostgreSQL（容器是否启动？）"

if [[ -z "$ROWS" ]]; then
  log "DB 中没有任何 ready+published 的 skill_version，跳过校验"
  exit 0
fi

declare -i ok_count=0 missing_count=0 empty_count=0 dev_path_count=0

while IFS='|' read -r skill_name skill_id version_id bundle_path; do
  [[ -z "$bundle_path" ]] && continue
  host_path=$(container_to_host "$bundle_path")

  if [[ "$host_path" == DEV_PATH:* ]]; then
    actual_path="${host_path#DEV_PATH:}"
    warn "🛠  $skill_name: bundle_root_path 是 dev 机绝对路径 ($actual_path)，请用 SQL 归一化为 /data/storage/..."
    dev_path_count+=1
    continue
  fi

  if [[ ! -d "$host_path" ]]; then
    warn "❌ $skill_name: bundle 目录不存在 ($host_path)"
    missing_count+=1
    continue
  fi

  file_count=$(find "$host_path" -type f 2>/dev/null | wc -l | tr -d ' ')
  if (( file_count == 0 )); then
    warn "⚠️  $skill_name: bundle 目录为空 ($host_path)"
    empty_count+=1
    continue
  fi

  ok_count+=1
  if [[ "$VERBOSE" == "true" ]]; then
    size=$(du -sh "$host_path" 2>/dev/null | cut -f1)
    log "✅ $skill_name (files=$file_count size=$size)"
  fi
done <<< "$ROWS"

total=$((ok_count + missing_count + empty_count + dev_path_count))
log "总计 $total 个 ready 版本：$ok_count OK / $missing_count 缺目录 / $empty_count 空目录 / $dev_path_count dev 路径"

if (( missing_count + empty_count + dev_path_count > 0 )); then
  warn ""
  warn "================================================================"
  warn "BUNDLE 校验未通过：上述 skill 调用时无法读取真实文件，会 fallback 到 LLM 文字模式。"
  warn ""
  warn "修复方法："
  warn "  1) 从开发机/中间机打包 bundles 目录："
  warn "       tar -czf /tmp/bundles.tar.gz --exclude='.tmp' -C <dev_storage_root> bundles"
  warn "  2) 拷到生产机后运行："
  warn "       ./scripts/sync-bundles.sh /tmp/bundles.tar.gz"
  warn "  3) 如有 dev 路径残留，运行 SQL 归一化："
  warn "       UPDATE skill_versions"
  warn "       SET bundle_root_path = REPLACE(bundle_root_path, '<dev_path_prefix>', '/data/storage')"
  warn "       WHERE bundle_root_path LIKE '<dev_path_prefix>/%';"
  warn "================================================================"
  exit 2
fi

log "全部 bundle 校验通过 ✅"
exit 0
