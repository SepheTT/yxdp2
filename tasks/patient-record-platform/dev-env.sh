#!/usr/bin/env bash
# 病历中心阶段 1 的隔离开发环境（只用于浏览器验收）。
# 与主目录完全隔离：独立数据库、存储目录、Redis 库号和端口。.env 链接自主目录，下面的变量会覆盖它。
# 用法：dev-env.sh start|stop|status
set -euo pipefail
WT=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
PY=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python
LOG=/Users/ryan/.yxdp2/prp-dev-logs
mkdir -p "$LOG"

export PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_dev
export REDIS_URL=redis://127.0.0.1:6379/7
# 向量库集合与主系统隔离（默认集合 pharmacy_review_chunks 是共用的）
export QDRANT_COLLECTION=pharmacy_review_prp_dev_chunks
export STORAGE_ROOT=/Users/ryan/.yxdp2/storage-prp-dev
export PYTHONPATH=$WT/backend
export PYTHONPYCACHEPREFIX=/tmp/pycache-prp-dev
# 隔离环境专用的新密钥（不是主系统的密钥），只用于 pharmacy_review_prp_dev 这个库
# 开发用云端模型、不与其他服务争用显卡，并发调高；院内默认值为 2×4，见 README
export PATIENT_RECORD_FACT_MAX_JOBS=3 PATIENT_RECORD_FACT_CONCURRENCY=8
# 录制模型原始输出，用于离线重放回归（M4 fix8）
export PATIENT_RECORD_FACT_RECORD_CALLS=true
# 录制病历问答的模型调用，用于离线重放（阶段 2 M2）。含病历原文，存放在仓库外，不提交
export PATIENT_RECORD_QA_RECORD_CALLS=/Users/ryan/.yxdp2/prp-qa-recordings
# 阶段 2 试验：病历问答复用资料问答链路（evidence/p2-sourceqa-trial/RUN.md）。默认六步流程时删掉这几行
export PATIENT_RECORD_QA_ENGINE=source_qa
export PATIENT_RECORD_SOURCEQA_RETRIEVAL_ENDPOINTS=https://aiapi.chocwell.com/v1,http://127.0.0.1:6333
# 本机 CPU 重排整张表格的候选约 14 秒，知识库的 8 秒检索时限不够；仅病历试验放宽
export PATIENT_RECORD_SOURCEQA_RETRIEVAL_DEADLINE_SECONDS=30
# 与六步流程的 300 秒全局上限对齐（资料问答默认 180 秒）
export PATIENT_RECORD_SOURCEQA_DEADLINE_SECONDS=300
export SETTINGS_ENCRYPTION_KEY="$(cat /Users/ryan/.yxdp2/prp-dev.settings-key)"
# M3 起使用真实模型：供应商配置来自链接的 backend/.env（经 aiapi.chocwell.com；仅测试数据）；病历任务固定路由 qwen3.8-27b。
# 如需回到模拟模式：export LLM_MOCK_MODE=true MODEL_REGISTRY_ENABLED=false

start() {
  cd "$WT/backend"
  nohup "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port 8100 > "$LOG/backend.log" 2>&1 &
  echo $! > "$LOG/backend.pid"
  # 等后端启动（含建表、补字段）完成后再启动 worker：启动时的 ALTER TABLE 会拿表级锁，
  # 与正在读表的 worker 并发会死锁（2026-09-27 实际发生，根因修复见 README 待办）。
  for _ in $(seq 1 90); do
    curl -s -o /dev/null http://127.0.0.1:8100/docs && break
    kill -0 "$(cat "$LOG/backend.pid")" 2>/dev/null || { echo "backend failed to start, see $LOG/backend.log"; return 1; }
    sleep 1
  done
  nohup "$PY" -m arq app.worker.WorkerSettings > "$LOG/worker.log" 2>&1 &
  echo $! > "$LOG/worker.pid"
  nohup "$PY" -m arq app.patient_record_worker.PatientRecordWorkerSettings > "$LOG/prworker.log" 2>&1 &
  echo $! > "$LOG/prworker.pid"
  nohup "$PY" -m arq app.patient_record_worker.PatientRecordFactsWorkerSettings > "$LOG/prfactsworker.log" 2>&1 &
  echo $! > "$LOG/prfactsworker.pid"
  cd "$WT/frontend"
  NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8100/api/v1 API_PROXY_TARGET=http://127.0.0.1:8100 \
    nohup node scripts/start-next-dev.mjs --port 3100 > "$LOG/frontend.log" 2>&1 &
  echo $! > "$LOG/frontend.pid"
  echo "started: backend :8100, worker, prworker, prfactsworker, frontend :3100 (logs in $LOG)"
}

stop() {
  for s in frontend prfactsworker prworker worker backend; do
    if [ -f "$LOG/$s.pid" ]; then kill "$(cat "$LOG/$s.pid")" 2>/dev/null || true; rm -f "$LOG/$s.pid"; fi
  done
  # next dev / uvicorn 会派生子进程：按端口兜底清理，只清本环境用的 3100 和 8100
  for port in 3100 8100; do
    pids=$(lsof -ti tcp:$port -sTCP:LISTEN 2>/dev/null || true)
    [ -n "$pids" ] && kill $pids 2>/dev/null || true
  done
  echo stopped
}

status() {
  for s in backend worker prworker prfactsworker frontend; do
    if [ -f "$LOG/$s.pid" ] && kill -0 "$(cat "$LOG/$s.pid")" 2>/dev/null; then echo "$s: running"; else echo "$s: stopped"; fi
  done
}

"${1:-status}"
