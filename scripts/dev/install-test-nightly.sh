#!/usr/bin/env bash
# Local installation only; no immediate full run and no change to the main checkout.
set -euo pipefail
TASK_ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
TASK_LABEL="com.yxdp2.test-nightly"
TASK_PLIST="$HOME/Library/LaunchAgents/$TASK_LABEL.plist"
TASK_STAMP="$(date +%Y%m%d-%H%M%S)"
mkdir -p "$HOME/.yxdp2/bin" "$HOME/.yxdp2/logs/nightly-tests" "$HOME/Library/LaunchAgents"
if [[ -e "$TASK_PLIST" ]]; then
  cp -p "$TASK_PLIST" "$TASK_PLIST.bak-$TASK_STAMP"
fi
for TASK_NAME in test-nightly.sh test_nightly.py; do
  if [[ -e "$HOME/.yxdp2/bin/$TASK_NAME" ]]; then
    cp -p "$HOME/.yxdp2/bin/$TASK_NAME" "$HOME/.yxdp2/bin/$TASK_NAME.bak-$TASK_STAMP"
  fi
  cp "$TASK_ROOT/scripts/dev/$TASK_NAME" "$HOME/.yxdp2/bin/$TASK_NAME"
done
chmod +x "$HOME/.yxdp2/bin/test-nightly.sh"
/usr/bin/python3 - "$TASK_PLIST" "$HOME" <<'PY'
import pathlib, plistlib, sys
path, home = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
value = dict(Label='com.yxdp2.test-nightly',
    ProgramArguments=['/bin/bash',str(home / '.yxdp2/bin/test-nightly.sh')],
    StartCalendarInterval=dict(Hour=2, Minute=30),
    ProcessType='Background', LimitLoadToSessionType='Aqua',
    EnvironmentVariables=dict(PATH='/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin', PYTHONDONTWRITEBYTECODE='1'),
    StandardOutPath=str(home / '.yxdp2/logs/nightly-tests/launchd.log'),
    StandardErrorPath=str(home / '.yxdp2/logs/nightly-tests/launchd.err.log'))
path.write_bytes(plistlib.dumps(value))
PY
plutil -lint "$TASK_PLIST"
launchctl bootout "gui/$(id -u)/$TASK_LABEL" 2>/dev/null || true
launchctl enable "gui/$(id -u)/$TASK_LABEL"
launchctl bootstrap "gui/$(id -u)" "$TASK_PLIST"
launchctl print "gui/$(id -u)/$TASK_LABEL"
echo "停用：launchctl disable gui/$(id -u)/$TASK_LABEL && launchctl bootout gui/$(id -u)/$TASK_LABEL"
