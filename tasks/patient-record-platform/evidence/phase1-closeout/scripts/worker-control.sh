#!/usr/bin/env bash
# 仅Claude沙箱外执行：bash worker-control.sh stop|start
# 预期只操作prworker及其识别子进程；不动后端、普通worker、分类worker或主环境。
set -euo pipefail
WT=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
LOG=/Users/ryan/.yxdp2/prp-dev-logs
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
case "${1:-}" in
stop)
 pid=$(cat "$LOG/prworker.pid")
 command=$(ps -p "$pid" -o command=)
 [[ "$command" == *'app.patient_record_worker.PatientRecordWorkerSettings'* ]] || { echo 'PID不匹配，停止'; exit 1; }
 # 从子到父杀掉明确的进程树，避免OCR子进程继续发布。模拟硬中断，不让优雅退出掩盖恢复问题。
 kill_tree() { local task_pid="$1"; local child; for child in $(pgrep -P "$task_pid" || true); do kill_tree "$child"; done; kill -KILL "$task_pid"; }
 kill_tree "$pid"
 ;;
start)
 if [[ -f "$LOG/prworker.pid" ]] && kill -0 "$(cat "$LOG/prworker.pid")" 2>/dev/null; then echo '已有worker，拒绝重复启动'; exit 1; fi
 export PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_dev
 export REDIS_URL=redis://127.0.0.1:6379/7 STORAGE_ROOT=/Users/ryan/.yxdp2/storage-prp-dev
 export PYTHONPATH="$WT/backend" PYTHONPYCACHEPREFIX=/tmp/pycache-prp-dev
 export SETTINGS_ENCRYPTION_KEY="$(cat /Users/ryan/.yxdp2/prp-dev.settings-key)"
 cd "$WT/backend"
 nohup "$PY" -m arq app.patient_record_worker.PatientRecordWorkerSettings >> "$LOG/prworker.log" 2>&1 &
 echo $! > "$LOG/prworker.pid"
 echo 'prworker已启动；等待原租约到期，禁止修改数据库加速'
 ;;
*) echo '用法：worker-control.sh stop|start';exit 2;;
esac
