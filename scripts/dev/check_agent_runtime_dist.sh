#!/usr/bin/env bash
# 检查提交的 agent-runtime/dist 是否与当前源码编译结果一致。
# 发布包直接取 git 里的 dist（git archive），dist 落后于源码会让运行时改动漏发。
# 用法: scripts/dev/check_agent_runtime_dist.sh [仓库根目录]，需要 agent-runtime/node_modules。
set -euo pipefail
ROOT=$(cd "${1:-$(dirname "$0")/../..}" && pwd)
cd "$ROOT/agent-runtime"
# 与 dist 同层级，保证 source map 里的相对路径一致。
OUT=.dist-check
rm -rf "$OUT"
trap 'rm -rf "$OUT"' EXIT
node node_modules/typescript/bin/tsc -p tsconfig.json --outDir "$OUT"
if ! diff -rq dist "$OUT" > "$OUT.diff" 2>&1; then
  echo "agent-runtime/dist 与源码编译结果不一致："
  sed "s#$OUT#编译结果#g" "$OUT.diff"
  rm -f "$OUT.diff"
  echo "修复：cd agent-runtime && npm run build，然后提交 agent-runtime/dist。"
  exit 1
fi
rm -f "$OUT.diff"
echo "agent-runtime/dist 与源码一致"
