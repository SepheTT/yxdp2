#!/bin/bash
set -e
for argument in "$@"; do
  case "$argument" in --test-reporter*) NODE_OPTIONS="${NODE_OPTIONS//--test-reporter=spec/}"; export NODE_OPTIONS;; esac
done
exec /Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules/.bin/tsx "$@"
