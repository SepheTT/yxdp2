#!/usr/bin/env bash
# Invoke BEFORE either machine's build/package generation. Operates locally only.
set -euo pipefail
: "${1:?用法：pre-deploy-tests.sh <拟部署的 main 完整 SHA>}"
[[ $# -eq 1 ]] || { echo "只接受一个 main 完整 SHA；部署门禁没有跳过/选测选项。" >&2; exit 2; }
exec /bin/bash "$HOME/.yxdp2/bin/test-nightly.sh" --purpose predeploy --revision "$1"
