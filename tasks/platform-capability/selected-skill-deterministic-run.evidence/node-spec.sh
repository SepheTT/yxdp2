#!/bin/sh
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-selectrun/agent-runtime
for selected_arg in "$@"; do
  if [ "$selected_arg" = "--test" ]; then
    exec /Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node --test-reporter=spec "$@"
  fi
done
exec /Users/ryan/.npm/_npx/707631dc084b9937/node_modules/node/bin/node "$@"
