#!/usr/bin/env bash
# =============================================================================
# 中间机同步脚本（bundle 路径）：把已对齐 origin/main 的本机 main 分支打成
# git bundle，上传中间机并以 ff-only 方式合并，输出 middle-sync-report/v1 报告。
#
# 流程（规范见 docs/middle-machine-sync-policy.md）:
#   1. 本机确认当前分支是 main
#   2. git fetch origin main，确认本地 main == origin/main，否则拒绝继续
#   3. git bundle create 生成 main bundle，计算 SHA256
#   4. scp 上传 bundle 到中间机 --remote-bundle-dir，并在中间机复核 SHA256
#   5. 中间机预检：仓库存在、当前分支 main、工作树无未提交改动（脏树 fail-fast）
#   6. 中间机执行 git fetch <bundle> main && git merge --ff-only FETCH_HEAD
#   7. 校验 middle_after_commit == remote_main_commit
#   8. 本地写 tasks/middle-sync-report-<timestamp>.json，
#      并尽量在中间机 <middle-repo>/tasks/ 同名归档一份
#
# 安全约束:
#   - 绝不执行 reset / 强制 checkout，不覆盖中间机未提交改动
#   - ff-only 合并失败时中间机工作树保持原状
#   - 任何失败都输出报告 (ok=false + blockers)
#   - 报告中不包含任何 key/token/密码明文
# =============================================================================
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

MIDDLE_HOST=""
MIDDLE_PORT="22"
SSH_KEY=""
MIDDLE_REPO="/opt/yxdp2-main.new"
REMOTE_BUNDLE_DIR="/opt/yxdp2-sync-bundles"
OPERATOR=""
REPORT_DIR="$ROOT_DIR/tasks"
DRY_RUN=false

log()  { printf '[middle-sync] %s\n' "$*" >&2; }
warn() { printf '[middle-sync][warn] %s\n' "$*" >&2; }
die()  { printf '[middle-sync][error] %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
用法:
  ./scripts/sync_middle_from_main_bundle.sh --host [user@]HOST [选项]

把远端 main（以已对齐 origin/main 的本机 main 为载体）通过 git bundle 同步到
中间机，并输出 middle-sync-report/v1 同步报告。规范: docs/middle-machine-sync-policy.md

选项:
  --host [user@]HOST       中间机 SSH 地址（必填）
  --port PORT              SSH 端口（默认 22）
  --ssh-key PATH           SSH 私钥路径（可选，缺省走 ssh 默认配置）
  --middle-repo DIR        中间机仓库路径（默认 /opt/yxdp2-main.new）
  --remote-bundle-dir DIR  bundle 在中间机的上传目录
                           （默认 /opt/yxdp2-sync-bundles，放在仓库外避免污染工作树）
  --operator NAME          报告中的操作人（默认 git config user.name，退而取当前用户名）
  --report-dir DIR         本地报告输出目录（默认 <repo>/tasks）
  --dry-run                打印将执行的全部命令而不执行远程操作；只做本地只读
                           git 查询，不写报告文件（报告以预览形式打印到 stdout）
  -h, --help               显示帮助

示例:
  ./scripts/sync_middle_from_main_bundle.sh --host ops@10.0.0.8 --port 22022 \
    --ssh-key ~/.ssh/id_middle --middle-repo /opt/yxdp2-main.new

报告: tasks/middle-sync-report-<timestamp>.json（schema middle-sync-report/v1，
      成功失败都会输出；成功时尽量在中间机 <middle-repo>/tasks/ 归档一份）
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --host)
      MIDDLE_HOST="${2:-}"; shift 2 ;;
    --port)
      MIDDLE_PORT="${2:-}"; shift 2 ;;
    --ssh-key)
      SSH_KEY="${2:-}"; shift 2 ;;
    --middle-repo)
      MIDDLE_REPO="${2:-}"; shift 2 ;;
    --remote-bundle-dir)
      REMOTE_BUNDLE_DIR="${2:-}"; shift 2 ;;
    --operator)
      OPERATOR="${2:-}"; shift 2 ;;
    --report-dir)
      REPORT_DIR="${2:-}"; shift 2 ;;
    --dry-run)
      DRY_RUN=true; shift ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      die "unknown argument: $1" ;;
  esac
done

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "missing command: $1"
}

require_cmd git
require_cmd python3
require_cmd ssh
require_cmd scp
command -v sha256sum >/dev/null 2>&1 || command -v shasum >/dev/null 2>&1 \
  || die "missing command: sha256sum/shasum"

[[ -n "$MIDDLE_HOST" ]] || { usage; die "--host 必填"; }
[[ "$MIDDLE_HOST" != -* ]] || die "--host 不能以 - 开头"
[[ -n "$MIDDLE_REPO" ]] || die "--middle-repo 不能为空"
[[ -n "$REMOTE_BUNDLE_DIR" ]] || die "--remote-bundle-dir 不能为空"

if [[ -z "$OPERATOR" ]]; then
  OPERATOR="$(git -C "$ROOT_DIR" config user.name 2>/dev/null || true)"
  [[ -n "$OPERATOR" ]] || OPERATOR="$(id -un)"
fi

# BatchMode=yes: 强制免密 SSH（密钥/agent），禁止交互式密码导致挂死
# ConnectTimeout=10: 路由黑洞/主机不可达时快速失败，保证失败也能输出报告
SSH_OPTS=(-p "$MIDDLE_PORT" -o BatchMode=yes -o ConnectTimeout=10)
SCP_OPTS=(-P "$MIDDLE_PORT" -o BatchMode=yes -o ConnectTimeout=10)
if [[ -n "$SSH_KEY" ]]; then
  SSH_OPTS+=(-i "$SSH_KEY")
  SCP_OPTS+=(-i "$SSH_KEY")
fi

sha256_file() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  else
    shasum -a 256 "$1" | awk '{print $1}'
  fi
}

# 远程命令统一入口：dry-run 时只打印，不执行
remote_exec() {
  if [[ "$DRY_RUN" == true ]]; then
    log "[dry-run] ssh ${SSH_OPTS[*]} $MIDDLE_HOST \"$1\""
    return 0
  fi
  ssh "${SSH_OPTS[@]}" "$MIDDLE_HOST" "$1"
}

# --- 报告状态（middle-sync-report/v1） ---
TIMESTAMP="$(date +%Y%m%d-%H%M%S)"
REPORT_NAME="middle-sync-report-$TIMESTAMP.json"
REPORT_PATH="$REPORT_DIR/$REPORT_NAME"
REMOTE_MAIN_COMMIT=""
LOCAL_MAIN_COMMIT=""
MIDDLE_BEFORE_COMMIT=""
MIDDLE_AFTER_COMMIT=""
BUNDLE_REMOTE_PATH=""
BUNDLE_SHA256=""
WARNINGS=()
BLOCKERS=()
NEXT_ACTIONS=()
REPORT_WRITTEN=false
TMP_DIR=""

joined() {
  # 把数组项用换行拼接（兼容 bash 3.2 的空数组 + set -u）
  local out="" item
  for item in "$@"; do out+="$item"$'\n'; done
  printf '%s' "$out"
}

write_report() {
  # $1: true/false; $2: 输出目标（文件路径，或 - 表示打印到 stdout）
  local ok="$1" target="$2"
  if [[ "$target" != "-" ]]; then
    mkdir -p "$(dirname "$target")"
    REPORT_WRITTEN=true
  fi
  MS_OK="$ok" \
  MS_CREATED_AT="$(python3 -c 'from datetime import datetime; print(datetime.now().astimezone().isoformat(timespec="seconds"))')" \
  MS_REMOTE_MAIN_COMMIT="$REMOTE_MAIN_COMMIT" \
  MS_LOCAL_MAIN_COMMIT="$LOCAL_MAIN_COMMIT" \
  MS_MIDDLE_BEFORE_COMMIT="$MIDDLE_BEFORE_COMMIT" \
  MS_MIDDLE_AFTER_COMMIT="$MIDDLE_AFTER_COMMIT" \
  MS_BUNDLE_PATH="$BUNDLE_REMOTE_PATH" \
  MS_BUNDLE_SHA256="$BUNDLE_SHA256" \
  MS_OPERATOR="$OPERATOR" \
  MS_WARNINGS="$(joined ${WARNINGS[@]+"${WARNINGS[@]}"})" \
  MS_BLOCKERS="$(joined ${BLOCKERS[@]+"${BLOCKERS[@]}"})" \
  MS_NEXT_ACTIONS="$(joined ${NEXT_ACTIONS[@]+"${NEXT_ACTIONS[@]}"})" \
  python3 - "$target" <<'PY'
import json
import os
import sys


def items(name: str):
    raw = os.environ.get(name, "")
    return [line for line in raw.split("\n") if line.strip()]


report = {
    "schema_version": "middle-sync-report/v1",
    "created_at": os.environ.get("MS_CREATED_AT", ""),
    "source_mode": "local_bundle",
    "remote_main_commit": os.environ.get("MS_REMOTE_MAIN_COMMIT", ""),
    "local_main_commit": os.environ.get("MS_LOCAL_MAIN_COMMIT", ""),
    "middle_before_commit": os.environ.get("MS_MIDDLE_BEFORE_COMMIT", ""),
    "middle_after_commit": os.environ.get("MS_MIDDLE_AFTER_COMMIT", ""),
    "bundle_path": os.environ.get("MS_BUNDLE_PATH", ""),
    "bundle_sha256": os.environ.get("MS_BUNDLE_SHA256", ""),
    "operator": os.environ.get("MS_OPERATOR", ""),
    "ok": os.environ.get("MS_OK", "false") == "true",
    "warnings": items("MS_WARNINGS"),
    "blockers": items("MS_BLOCKERS"),
    "next_actions": items("MS_NEXT_ACTIONS"),
}
payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
target = sys.argv[1]
if target == "-":
    sys.stdout.write(payload)
else:
    with open(target, "w", encoding="utf-8") as fh:
        fh.write(payload)
PY
}

fail_with_report() {
  # $1: blocker 描述; $2(可选): 建议下一步
  BLOCKERS+=("$1")
  if [[ -n "${2:-}" ]]; then
    NEXT_ACTIONS+=("$2")
  fi
  if [[ "$DRY_RUN" == true ]]; then
    warn "[dry-run] 真实运行将在此处失败，报告预览如下"
    write_report false -
    exit 1
  fi
  write_report false "$REPORT_PATH"
  warn "失败报告已写入: $REPORT_PATH"
  die "$1"
}

on_unexpected_error() {
  local code=$?
  # set -E 下 $( ) 命令替换子 shell 内也会触发 ERR trap，而子 shell 的
  # REPORT_WRITTEN 不会回传，会导致顶层再次写报告（双重写入）。
  # 只允许顶层 shell 执行写报告逻辑（BASH_SUBSHELL 为 bash 3.0+ 内建变量）。
  (( BASH_SUBSHELL == 0 )) || exit "$code"
  trap - ERR
  if [[ "$REPORT_WRITTEN" != true && "$DRY_RUN" != true ]]; then
    BLOCKERS+=("脚本在未预期位置失败 (exit=$code)，详见终端日志")
    write_report false "$REPORT_PATH" || true
    warn "失败报告已写入: $REPORT_PATH"
  fi
  exit "$code"
}
trap on_unexpected_error ERR

cleanup() {
  if [[ -n "$TMP_DIR" ]]; then
    rm -rf "$TMP_DIR"
  fi
}
trap cleanup EXIT

# --- 1. 本机确认当前分支是 main ---
current_branch="$(git -C "$ROOT_DIR" rev-parse --abbrev-ref HEAD)"
if [[ "$current_branch" != "main" ]]; then
  if [[ "$DRY_RUN" == true ]]; then
    WARNINGS+=("dry-run: 当前分支是 $current_branch 而非 main，真实运行将拒绝继续")
    warn "当前分支是 $current_branch 而非 main（dry-run 放行，仅记 warning）"
  else
    fail_with_report "当前分支是 ${current_branch}，必须在 main 分支上执行同步" \
      "git checkout main 后重试"
  fi
fi

# --- 2. fetch origin main 并确认本地 main == origin/main ---
if [[ "$DRY_RUN" == true ]]; then
  log "[dry-run] git -C $ROOT_DIR fetch origin main"
else
  log "git fetch origin main ..."
  if ! git -C "$ROOT_DIR" fetch origin main; then
    fail_with_report "git fetch origin main 失败（网络或权限问题）" \
      "确认本机能访问 GitHub 后重试"
  fi
fi

LOCAL_MAIN_COMMIT="$(git -C "$ROOT_DIR" rev-parse --verify --quiet refs/heads/main || true)"
REMOTE_MAIN_COMMIT="$(git -C "$ROOT_DIR" rev-parse --verify --quiet refs/remotes/origin/main || true)"

if [[ -z "$LOCAL_MAIN_COMMIT" || -z "$REMOTE_MAIN_COMMIT" ]]; then
  if [[ "$DRY_RUN" == true ]]; then
    WARNINGS+=("dry-run: 无法解析本地 main 或 origin/main，真实运行将拒绝继续")
    warn "无法解析本地 main 或 origin/main（dry-run 放行，仅记 warning）"
  else
    fail_with_report "无法解析本地 main 或 origin/main 引用" \
      "确认本仓库存在 main 分支且 origin 指向 GitHub（git remote -v）"
  fi
elif [[ "$LOCAL_MAIN_COMMIT" != "$REMOTE_MAIN_COMMIT" ]]; then
  if [[ "$DRY_RUN" == true ]]; then
    WARNINGS+=("dry-run: 本地 main ($LOCAL_MAIN_COMMIT) != origin/main ($REMOTE_MAIN_COMMIT)，真实运行将拒绝继续")
    warn "本地 main 与 origin/main 不一致（dry-run 放行，仅记 warning）"
  else
    fail_with_report "本地 main ($LOCAL_MAIN_COMMIT) 与 origin/main ($REMOTE_MAIN_COMMIT) 不一致，bundle 不能代表远端 main，拒绝继续" \
      "在本机执行 git merge --ff-only origin/main 对齐后重试，或排查本地 main 上的多余提交"
  fi
else
  log "本地 main 已对齐 origin/main: $LOCAL_MAIN_COMMIT"
fi

# --- 3. 生成 bundle 并计算 SHA256 ---
commit_short="${REMOTE_MAIN_COMMIT:0:8}"
BUNDLE_NAME="yxdp2-main-${commit_short:-unknown}-$TIMESTAMP.bundle"
BUNDLE_REMOTE_PATH="$REMOTE_BUNDLE_DIR/$BUNDLE_NAME"

if [[ "$DRY_RUN" == true ]]; then
  LOCAL_BUNDLE="<mktemp-dir>/$BUNDLE_NAME"
  log "[dry-run] git -C $ROOT_DIR bundle create $LOCAL_BUNDLE main"
  log "[dry-run] sha256sum $LOCAL_BUNDLE"
else
  TMP_DIR="$(mktemp -d)"
  LOCAL_BUNDLE="$TMP_DIR/$BUNDLE_NAME"
  log "生成 bundle: $LOCAL_BUNDLE"
  if ! git -C "$ROOT_DIR" bundle create "$LOCAL_BUNDLE" main; then
    fail_with_report "git bundle create 失败"
  fi
  BUNDLE_SHA256="$(sha256_file "$LOCAL_BUNDLE")"
  log "bundle sha256: $BUNDLE_SHA256"
fi

# --- 4. 中间机预检：仓库存在、分支 main、工作树干净 ---
printf -v CMD_GITDIR 'git -C %q rev-parse --git-dir' "$MIDDLE_REPO"
printf -v CMD_HEAD 'git -C %q rev-parse HEAD' "$MIDDLE_REPO"
printf -v CMD_BRANCH 'git -C %q rev-parse --abbrev-ref HEAD' "$MIDDLE_REPO"
printf -v CMD_DIRTY 'git -C %q status --porcelain --untracked-files=no' "$MIDDLE_REPO"
printf -v CMD_UNTRACKED 'git -C %q status --porcelain' "$MIDDLE_REPO"
printf -v CMD_MKDIR_BUNDLE_DIR 'mkdir -p %q' "$REMOTE_BUNDLE_DIR"
printf -v CMD_REMOTE_SHA 'sha256sum %q 2>/dev/null || shasum -a 256 %q' \
  "$BUNDLE_REMOTE_PATH" "$BUNDLE_REMOTE_PATH"
printf -v CMD_FETCH_BUNDLE 'git -C %q fetch %q main' "$MIDDLE_REPO" "$BUNDLE_REMOTE_PATH"
printf -v CMD_MERGE_FFONLY 'git -C %q merge --ff-only FETCH_HEAD' "$MIDDLE_REPO"
printf -v CMD_MKDIR_TASKS 'mkdir -p %q' "$MIDDLE_REPO/tasks"

if ! remote_exec "$CMD_GITDIR" >/dev/null; then
  fail_with_report "中间机仓库不存在或不是 git 仓库: $MIDDLE_REPO" \
    "确认 --middle-repo 路径与 SSH 连通性后重试"
fi

if ! MIDDLE_BEFORE_COMMIT="$(remote_exec "$CMD_HEAD")"; then
  fail_with_report "无法读取中间机 HEAD（${MIDDLE_REPO}）"
fi

middle_branch="$(remote_exec "$CMD_BRANCH")" || middle_branch="__remote_query_failed__"
dirty_status="$(remote_exec "$CMD_DIRTY")" || dirty_status="__remote_query_failed__"

if [[ "$DRY_RUN" != true ]]; then
  if [[ "$middle_branch" == "__remote_query_failed__" ]]; then
    fail_with_report "无法读取中间机当前分支（${MIDDLE_REPO}）" \
      "确认 SSH 连通性与中间机仓库状态后重跑"
  fi
  log "中间机同步前 HEAD: $MIDDLE_BEFORE_COMMIT (branch=$middle_branch)"
  if [[ "$middle_branch" != "main" ]]; then
    fail_with_report "中间机当前分支是 ${middle_branch:-unknown} 而非 main，拒绝继续" \
      "人工确认后在中间机切回 main（前提工作树干净），再重跑同步"
  fi
  if [[ "$dirty_status" == "__remote_query_failed__" ]]; then
    fail_with_report "无法检查中间机工作树状态"
  fi
  if [[ -n "$dirty_status" ]]; then
    fail_with_report "中间机工作树存在未提交改动（已跟踪文件），fail-fast，绝不覆盖" \
      "在中间机人工处理未提交改动（需要保留的按热修流程 commit 并回推远端 main），干净后重跑"
  fi
  untracked_count="$(remote_exec "$CMD_UNTRACKED" | grep -c '^??' || true)"
  if [[ "${untracked_count:-0}" -gt 0 ]]; then
    WARNINGS+=("中间机存在 $untracked_count 个未跟踪文件（不阻塞；若 ff-only 合并将覆盖其中文件，git 会自行中止）")
  fi
else
  remote_exec "$CMD_UNTRACKED"
fi

# --- 5. 上传 bundle 并复核 SHA256 ---
printf -v BUNDLE_REMOTE_PATH_Q '%q' "$BUNDLE_REMOTE_PATH"
if [[ "$DRY_RUN" == true ]]; then
  remote_exec "$CMD_MKDIR_BUNDLE_DIR"
  log "[dry-run] scp ${SCP_OPTS[*]} $LOCAL_BUNDLE $MIDDLE_HOST:$BUNDLE_REMOTE_PATH_Q"
  remote_exec "$CMD_REMOTE_SHA"
else
  if ! remote_exec "$CMD_MKDIR_BUNDLE_DIR"; then
    fail_with_report "无法在中间机创建 bundle 目录: $REMOTE_BUNDLE_DIR"
  fi
  log "上传 bundle 到 $MIDDLE_HOST:$BUNDLE_REMOTE_PATH"
  if ! scp "${SCP_OPTS[@]}" "$LOCAL_BUNDLE" "$MIDDLE_HOST:$BUNDLE_REMOTE_PATH_Q"; then
    fail_with_report "bundle 上传失败（scp）" "确认网络与中间机磁盘空间后重跑"
  fi
  remote_sha="$(remote_exec "$CMD_REMOTE_SHA" | awk '{print $1}')" || remote_sha=""
  if [[ "$remote_sha" != "$BUNDLE_SHA256" ]]; then
    fail_with_report "中间机 bundle SHA256 不一致 (local=$BUNDLE_SHA256 remote=${remote_sha:-empty})，疑似传输损坏" \
      "删除中间机 $BUNDLE_REMOTE_PATH 后重跑同步"
  fi
  log "中间机 bundle SHA256 复核通过"
fi

# --- 6. 中间机 ff-only 合并（fetch 与 merge 分开执行，便于错误归因） ---
if ! remote_exec "$CMD_FETCH_BUNDLE"; then
  fail_with_report "中间机 git fetch bundle 失败（bundle 损坏或传输问题，工作树未受影响）" \
    "删除中间机残留 bundle ($BUNDLE_REMOTE_PATH) 后重跑同步（重新生成 + 上传）"
fi
if ! remote_exec "$CMD_MERGE_FFONLY"; then
  fail_with_report "中间机 ff-only 合并失败（非 fast-forward；工作树保持原状，未做任何强制操作）" \
    "若中间机存在未回推的热修提交，先按规范回推远端 main 再重新同步；详见 docs/middle-machine-sync-policy.md 第 6 节"
fi

# --- 7. 校验同步后对齐 ---
if [[ "$DRY_RUN" != true ]]; then
  if ! MIDDLE_AFTER_COMMIT="$(remote_exec "$CMD_HEAD")"; then
    fail_with_report "合并后无法读取中间机 HEAD"
  fi
  if [[ "$MIDDLE_AFTER_COMMIT" != "$REMOTE_MAIN_COMMIT" ]]; then
    fail_with_report "同步后中间机 HEAD ($MIDDLE_AFTER_COMMIT) != 远端 main ($REMOTE_MAIN_COMMIT)，对齐未达成"
  fi
  log "对齐确认: middle_after_commit == remote_main_commit == $MIDDLE_AFTER_COMMIT"
fi

# --- 7.5 清理远端 bundle（用完即弃，见 policy 第 7 节；失败不阻塞，只记 warning） ---
printf -v CMD_RM_BUNDLE 'rm -f %q' "$BUNDLE_REMOTE_PATH"
if remote_exec "$CMD_RM_BUNDLE"; then
  [[ "$DRY_RUN" == true ]] || log "已清理远端 bundle: $BUNDLE_REMOTE_PATH"
else
  WARNINGS+=("远端 bundle 清理失败（不阻塞），请人工删除: $BUNDLE_REMOTE_PATH")
  warn "远端 bundle 清理失败（不阻塞），请人工删除: $BUNDLE_REMOTE_PATH"
fi

# --- 8. 输出报告（本地 + 中间机归档） ---
if [[ "$DRY_RUN" == true ]]; then
  remote_exec "$CMD_MKDIR_TASKS"
  log "[dry-run] scp ${SCP_OPTS[*]} $REPORT_PATH $MIDDLE_HOST:$(printf '%q' "$MIDDLE_REPO/tasks/$REPORT_NAME")"
  log "[dry-run] 结束。报告预览（真实运行将写入 ${REPORT_PATH}）:"
  write_report true -
  exit 0
fi

write_report true "$REPORT_PATH"
log "报告已写入: $REPORT_PATH"

# 尽量在中间机同路径归档一份（失败不阻塞，只记 warning）
archived=true
remote_exec "$CMD_MKDIR_TASKS" || archived=false
if [[ "$archived" == true ]]; then
  scp "${SCP_OPTS[@]}" "$REPORT_PATH" \
    "$MIDDLE_HOST:$(printf '%q' "$MIDDLE_REPO/tasks/$REPORT_NAME")" || archived=false
fi
if [[ "$archived" == true ]]; then
  log "报告已在中间机归档: $MIDDLE_REPO/tasks/$REPORT_NAME"
else
  WARNINGS+=("报告未能在中间机归档（仅本地保留）: $MIDDLE_REPO/tasks/$REPORT_NAME")
  write_report true "$REPORT_PATH"
  warn "报告未能在中间机归档，仅本地保留: $REPORT_PATH"
fi

log "同步完成: $MIDDLE_HOST:$MIDDLE_REPO 已对齐远端 main ($REMOTE_MAIN_COMMIT)"
