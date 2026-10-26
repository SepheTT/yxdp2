#!/usr/bin/env bash
# Run a full offline delivery acceptance rehearsal from the delivery directory.
#
# Default mode is static-only and safe: it validates the package layout and
# hospital.env, then writes an acceptance receipt. Destructive/installing work
# requires --execute and is intended for a dedicated validation machine before
# a package is handed to hospital ops.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DELIVERY_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/medai}"
OFFLINE_DIR="${OFFLINE_DIR:-/opt/medai-offline}"
HOSPITAL_ENV="${HOSPITAL_ENV:-$DELIVERY_DIR/hospital.env}"
BASE_URL="${BASE_URL:-http://127.0.0.1}"
REPORT_DIR="${REPORT_DIR:-}"
EXECUTE="false"
DEDICATED_VALIDATION_MACHINE="false"
REPLACE_RUNTIME="true"
SKIP_BACKUP="false"
SMOKE_FILE=""
EXTERNAL_API_TOKEN_ARG=""
EXTERNAL_API_TOKEN_FILE=""
ACCEPT_SKIPPED_SMOKE="false"
WAIT_SECONDS=900
POLL_INTERVAL=15
REQUIRE_MODEL=""
CONTENT_MANIFEST_ONLY="false"

# shellcheck source=lib/offline-report.sh
. "$SCRIPT_DIR/lib/offline-report.sh"

log() { printf '[offline-acceptance] %s\n' "$*" >&2; }
die() {
  printf '[offline-acceptance][error] %s\n' "$*" >&2
  offline_report_die "$*"
}

usage() {
  cat <<'EOF'
Usage:
  ./acceptance-harness.sh [--delivery-dir DIR] [--env PATH]
                          [--deploy-dir DIR] [--offline-dir DIR]
                          [--base-url URL] [--report-dir DIR]
                          [--execute --dedicated-validation-machine]
                          [--smoke-file PDF] [--external-api-token TOKEN]
                          [--external-api-token-file PATH]
                          [--accept-skipped-smoke]
                          [--require-model NAME]

What this does:
  Static mode (default):
    - validate the delivery directory and release-tar payload
    - validate hospital.env
    - write offline-acceptance-report/v1

  Execute mode (dedicated validation machine only):
    - install the release
    - dry-run + execute seed import with explicit replace-runtime
    - initialize Qdrant collection
    - reindex KB through ARQ and verify Redis queue type is zset/none
    - wait for retrieval_chunks + Qdrant integrity to pass
    - run verify.sh, external API smoke/dry-run, and yibao fixture regression

Safety:
  --execute requires --dedicated-validation-machine. This script never performs
  generic machine cleanup and never hand-patches SQL or delivery files.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --delivery-dir)
      DELIVERY_DIR="${2:-}"; shift 2 ;;
    --env)
      HOSPITAL_ENV="${2:-}"; shift 2 ;;
    --deploy-dir)
      DEPLOY_DIR="${2:-}"; shift 2 ;;
    --offline-dir)
      OFFLINE_DIR="${2:-}"; shift 2 ;;
    --base-url)
      BASE_URL="${2:-}"; shift 2 ;;
    --report-dir)
      REPORT_DIR="${2:-}"; shift 2 ;;
    --content-manifest-only)
      CONTENT_MANIFEST_ONLY="true"; shift ;;
    --execute)
      EXECUTE="true"; shift ;;
    --dedicated-validation-machine)
      DEDICATED_VALIDATION_MACHINE="true"; shift ;;
    --replace-runtime)
      REPLACE_RUNTIME="true"; shift ;;
    --no-replace-runtime)
      REPLACE_RUNTIME="false"; shift ;;
    --skip-backup)
      SKIP_BACKUP="true"; shift ;;
    --no-skip-backup)
      SKIP_BACKUP="false"; shift ;;
    --smoke-file)
      SMOKE_FILE="${2:-}"; shift 2 ;;
    --external-api-token)
      EXTERNAL_API_TOKEN_ARG="${2:-}"; shift 2 ;;
    --external-api-token-file)
      EXTERNAL_API_TOKEN_FILE="${2:-}"; shift 2 ;;
    --accept-skipped-smoke)
      ACCEPT_SKIPPED_SMOKE="true"; shift ;;
    --wait-seconds)
      WAIT_SECONDS="${2:-}"; shift 2 ;;
    --poll-interval)
      POLL_INTERVAL="${2:-}"; shift 2 ;;
    --require-model)
      REQUIRE_MODEL="${2:-}"; shift 2 ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      die "unknown argument: $1" ;;
  esac
done

[[ -d "$DELIVERY_DIR" ]] || die "delivery dir not found: $DELIVERY_DIR"
DELIVERY_DIR="$(cd "$DELIVERY_DIR" && pwd)"
SCRIPT_DIR="$DELIVERY_DIR/scripts"
[[ -d "$SCRIPT_DIR" ]] || die "delivery scripts dir not found: $SCRIPT_DIR"
# Offline inspection only: no environment files, services or remote commands.
if [[ "$CONTENT_MANIFEST_ONLY" == "true" ]]; then
  [[ "$EXECUTE" == "false" ]] || die "--content-manifest-only 不能与 --execute 同用"
  exec python3 "$SCRIPT_DIR/lib/deployment_profile.py" "$DELIVERY_DIR/DEPLOYMENT_MANIFEST.json" --pretty
fi

if [[ -z "$REPORT_DIR" ]]; then
  REPORT_DIR="$DELIVERY_DIR/reports"
fi

# Report wiring.
OFFLINE_REPORT_KIND="acceptance"
OFFLINE_REPORT_SCHEMA="offline-acceptance-report/v1"
offline_report_init
trap offline_report_on_unexpected_error ERR

CHECK_IDS=()
CHECK_STATUSES=()
CHECK_DETAILS=()
CHECK_PATHS=()
CHECK_NEXT_ACTIONS=()
REPORT_PATHS=()
REDIS_QUEUE_TYPE_BEFORE=""
REDIS_QUEUE_TYPE_AFTER=""
RETRIEVAL_FINAL_STATUS=""
RETRIEVAL_FINAL_REPORT=""
SKIPPED_REAL_SMOKE="false"

cleanup() {
  return 0
}
trap cleanup EXIT

record_check() {
  local id="$1" status="$2" detail="${3:-}" path="${4:-}" next="${5:-}"
  CHECK_IDS+=("$id")
  CHECK_STATUSES+=("$status")
  CHECK_DETAILS+=("${detail//$'\n'/ }")
  CHECK_PATHS+=("$path")
  CHECK_NEXT_ACTIONS+=("${next//$'\n'/ }")
  if [[ "$status" == "fail" ]]; then
    report_blocker "check $id: ${detail:-failed}"
    if [[ -n "$next" ]]; then report_next "$next"; fi
  elif [[ "$status" == "warn" ]]; then
    report_warn "check $id: ${detail:-warning}"
  fi
  if [[ -n "$path" ]]; then
    REPORT_PATHS+=("$path")
  fi
}

latest_report() {
  python3 - "$REPORT_DIR" "$1" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1])
pattern = sys.argv[2]
matches = sorted(root.glob(pattern), key=lambda p: p.stat().st_mtime if p.exists() else 0)
print(matches[-1] if matches else "")
PY
}

json_field() {
  python3 - "$1" "$2" <<'PY'
import json
import sys
path, dotted = sys.argv[1], sys.argv[2]
try:
    cur = json.load(open(path, encoding="utf-8"))
    for part in dotted.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            cur = None
            break
    if isinstance(cur, bool):
        print("true" if cur else "false")
    elif cur is None:
        print("")
    else:
        print(cur)
except Exception:
    print("")
PY
}

run_logged() {
  local id="$1"
  shift
  local logfile="$REPORT_DIR/offline-acceptance-${id}-${OFFLINE_REPORT_TS}.log"
  mkdir -p "$REPORT_DIR"
  log "running $id (log: $logfile)"
  if "$@" >"$logfile" 2>&1; then
    record_check "$id" "pass" "command succeeded" "$logfile" ""
    return 0
  fi
  local rc=$?
  record_check "$id" "fail" "command failed exit=$rc (see log)" "$logfile" "查看 $logfile，修复后重跑 acceptance harness"
  return "$rc"
}

RUN_LOGGED_CAPTURE_LOG=""
RUN_LOGGED_CAPTURE_RC=0
run_logged_capture() {
  local id="$1"
  shift
  local logfile="$REPORT_DIR/offline-acceptance-${id}-${OFFLINE_REPORT_TS}.log"
  RUN_LOGGED_CAPTURE_LOG="$logfile"
  mkdir -p "$REPORT_DIR"
  log "running $id (log: $logfile)"
  trap - ERR
  set +e
  "$@" >"$logfile" 2>&1
  RUN_LOGGED_CAPTURE_RC=$?
  set -e
  trap offline_report_on_unexpected_error ERR
  return 0
}

compose() {
  (
    cd "$DEPLOY_DIR"
    docker compose -f docker-compose.prod.yml --env-file .env.production "$@"
  )
}

backend_container_id() {
  compose ps -q backend 2>/dev/null | head -n 1
}

copy_release_script_to_backend() {
  local script="$1"
  local container="$2"
  [[ -f "$DEPLOY_DIR/scripts/$script" ]] || return 1
  docker cp "$DEPLOY_DIR/scripts/$script" "$container:/tmp/$script" >/dev/null
}

run_backend_script_logged() {
  local id="$1" script="$2"
  shift 2
  local container
  container="$(backend_container_id)"
  if [[ -z "$container" ]]; then
    record_check "$id" "fail" "backend container not found" "" "确认 install/deploy 已成功并启动 backend"
    return 1
  fi
  if ! copy_release_script_to_backend "$script" "$container"; then
    record_check "$id" "fail" "$DEPLOY_DIR/scripts/$script not found" "" "交付包缺脚本，回最新 main 重新生成完整包"
    return 1
  fi
  run_logged "$id" compose exec -T backend sh -lc "cd /app && PYTHONPATH=/app python /tmp/$script $*"
}

redis_queue_type() {
  compose exec -T redis sh -lc 'if [ -n "${REDIS_PASSWORD:-}" ]; then redis-cli -a "$REDIS_PASSWORD" --no-auth-warning TYPE arq:kb_ingest; else redis-cli TYPE arq:kb_ingest; fi' \
    2>/dev/null | tr -d '\r' | tail -n 1
}

signed_scope_audit_copy() {
  local source="$1"
  local dest="$2"
  python3 - "$source" "$dest" <<'PY'
import json
import sys
from datetime import datetime, timezone
src, dest = sys.argv[1], sys.argv[2]
data = json.load(open(src, encoding="utf-8"))
data["manual_confirmation"] = {
    "accepted": True,
    "confirmed_by": "offline-acceptance-harness dedicated validation machine",
    "confirmed_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
    "autosigned_validation_only": True,
    "note": "Auto-signed only for dedicated validation-machine rehearsal; never use this for hospital production import.",
}
with open(dest, "w", encoding="utf-8") as fh:
    fh.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
PY
}

run_retrieval_integrity_once() {
  local output="$1"
  local container
  container="$(backend_container_id)"
  if [[ -z "$container" ]]; then
    return 1
  fi
  if ! copy_release_script_to_backend "check_retrieval_index_integrity.py" "$container"; then
    return 1
  fi
  compose exec -T backend sh -lc "cd /app && PYTHONPATH=/app python /tmp/check_retrieval_index_integrity.py --output /tmp/retrieval-integrity.json" >/dev/null 2>&1 || return 1
  docker cp "$container:/tmp/retrieval-integrity.json" "$output" >/dev/null 2>&1 || return 1
}

wait_for_retrieval_pass() {
  local deadline now report status
  deadline=$(( $(date +%s) + WAIT_SECONDS ))
  while true; do
    report="$REPORT_DIR/offline-retrieval-integrity-${OFFLINE_REPORT_TS}.json"
    if run_retrieval_integrity_once "$report"; then
      status="$(json_field "$report" status)"
      RETRIEVAL_FINAL_STATUS="$status"
      RETRIEVAL_FINAL_REPORT="$report"
      if [[ "$status" == "pass" ]]; then
        record_check "retrieval_integrity_wait" "pass" "retrieval status=pass" "$report" ""
        return 0
      fi
    fi
    now="$(date +%s)"
    if (( now >= deadline )); then
      record_check "retrieval_integrity_wait" "fail" "retrieval did not reach pass (last status=${RETRIEVAL_FINAL_STATUS:-unknown})" "$report" "查看 KB worker/embedding/Qdrant 后重跑 verify/retrieval integrity"
      return 1
    fi
    sleep "$POLL_INTERVAL"
  done
}

validate_required_model() {
  local verify_report="$1"
  [[ -n "$REQUIRE_MODEL" ]] || return 0
  local models models_inline
  models="$(python3 - "$verify_report" <<'PY'
import json, sys
try:
    data = json.load(open(sys.argv[1], encoding="utf-8"))
    llm = (((data.get("effective_config_summary") or {}).get("llm")) or {})
    values = []
    if llm.get("default_model"):
        values.append(str(llm["default_model"]))
    task = llm.get("task_default_models") or {}
    values.extend(str(x) for x in task.get("distinct_models") or [])
    print("\n".join(values))
except Exception:
    print("")
PY
)"
  models_inline="${models//$'\n'/,}"
  if printf '%s\n' "$models" | grep -Fx -- "$REQUIRE_MODEL" >/dev/null 2>&1; then
    record_check "required_model" "pass" "configuration-level exact model match: $REQUIRE_MODEL" "$verify_report" ""
  else
    record_check "required_model" "fail" "effective config does not exactly match required model: $REQUIRE_MODEL (configured=${models_inline:-none})" "$verify_report" "修正 hospital.env / model registry 后重跑 verify；不能只看 UI 展示；真实运行模型仍需 external smoke/运行诊断证明"
    return 1
  fi
}

offline_report_build_extra() {
  OA_CHECK_IDS="$(offline_joined ${CHECK_IDS[@]+"${CHECK_IDS[@]}"})" \
  OA_CHECK_STATUSES="$(offline_joined ${CHECK_STATUSES[@]+"${CHECK_STATUSES[@]}"})" \
  OA_CHECK_DETAILS="$(offline_joined ${CHECK_DETAILS[@]+"${CHECK_DETAILS[@]}"})" \
  OA_CHECK_PATHS="$(offline_joined ${CHECK_PATHS[@]+"${CHECK_PATHS[@]}"})" \
  OA_CHECK_NEXT="$(offline_joined ${CHECK_NEXT_ACTIONS[@]+"${CHECK_NEXT_ACTIONS[@]}"})" \
  OA_REPORT_PATHS="$(offline_joined ${REPORT_PATHS[@]+"${REPORT_PATHS[@]}"})" \
  OA_EXECUTE="$EXECUTE" \
  OA_DEDICATED="$DEDICATED_VALIDATION_MACHINE" \
  OA_BASE_URL="$BASE_URL" \
  OA_REDIS_BEFORE="$REDIS_QUEUE_TYPE_BEFORE" \
  OA_REDIS_AFTER="$REDIS_QUEUE_TYPE_AFTER" \
  OA_RETRIEVAL_STATUS="$RETRIEVAL_FINAL_STATUS" \
  OA_RETRIEVAL_REPORT="$RETRIEVAL_FINAL_REPORT" \
  OA_SKIPPED_REAL_SMOKE="$SKIPPED_REAL_SMOKE" \
  python3 - <<'PY'
import json
import os

def split(name):
    raw = os.environ.get(name, "")
    return raw.split("\n") if raw else []

ids = [x for x in split("OA_CHECK_IDS") if x]
statuses = split("OA_CHECK_STATUSES")
details = split("OA_CHECK_DETAILS")
paths = split("OA_CHECK_PATHS")
nexts = split("OA_CHECK_NEXT")
def pad(values):
    return values + [""] * (len(ids) - len(values))
statuses, details, paths, nexts = map(pad, (statuses, details, paths, nexts))
checks = [
    {"id": i, "status": s, "detail": d, "report_or_log": p, "next_action": n}
    for i, s, d, p, n in zip(ids, statuses, details, paths, nexts)
]
report_paths = [p for p in split("OA_REPORT_PATHS") if p]
print(json.dumps({
    "mode": "execute" if os.environ.get("OA_EXECUTE") == "true" else "static",
    "dedicated_validation_machine": os.environ.get("OA_DEDICATED") == "true",
    "base_url": os.environ.get("OA_BASE_URL", ""),
    "checks": checks,
    "report_paths": report_paths,
    "redis_queue_type": {
        "before_reindex": os.environ.get("OA_REDIS_BEFORE", ""),
        "after_reindex": os.environ.get("OA_REDIS_AFTER", ""),
    },
    "retrieval_integrity": {
        "final_status": os.environ.get("OA_RETRIEVAL_STATUS", ""),
        "report": os.environ.get("OA_RETRIEVAL_REPORT", ""),
    },
    "external_smoke": {
        "real_smoke_skipped": os.environ.get("OA_SKIPPED_REAL_SMOKE") == "true",
    },
}, ensure_ascii=False))
PY
}

if [[ "$EXECUTE" == "true" && "$DEDICATED_VALIDATION_MACHINE" != "true" ]]; then
  die "--execute requires --dedicated-validation-machine; refusing to mutate a non-validation target"
fi
if ! [[ "$WAIT_SECONDS" =~ ^[0-9]+$ && "$POLL_INTERVAL" =~ ^[0-9]+$ ]]; then
  die "--wait-seconds and --poll-interval must be positive integers"
fi

report_stage "validate_delivery_dir"
run_logged "validate_delivery_dir" "$DELIVERY_DIR/validate_offline_delivery_dir.sh" \
  --delivery-dir "$DELIVERY_DIR" --report-dir "$REPORT_DIR" \
  || die "delivery directory validation failed; rebuild from latest main, do not patch files by hand"
validate_report="$(latest_report 'offline-delivery-dir-validate-report-*.json')"
if [[ -n "$validate_report" ]]; then REPORT_PATHS+=("$validate_report"); fi

report_stage "check_env"
if [[ -f "$HOSPITAL_ENV" ]]; then
  run_logged "check_env" "$DELIVERY_DIR/check-env.sh" --env "$HOSPITAL_ENV" --report-dir "$REPORT_DIR" \
    || die "hospital.env validation failed"
  check_env_report="$(latest_report 'offline-config-check-report-*.json')"
  if [[ -n "$check_env_report" ]]; then REPORT_PATHS+=("$check_env_report"); fi
else
  record_check "check_env" "fail" "hospital.env not found: $HOSPITAL_ENV" "" "cp hospital.env.example hospital.env 并填写后重跑"
  die "hospital.env not found"
fi

if [[ "$EXECUTE" != "true" ]]; then
  report_next "static checks completed; run with --execute --dedicated-validation-machine on a clean validation host for full rehearsal"
  offline_report_write true
  log "static acceptance completed: $OFFLINE_REPORT_PATH"
  exit 0
fi

report_stage "install"
run_logged "install" "$DELIVERY_DIR/install.sh" --env "$HOSPITAL_ENV" \
  --deploy-dir "$DEPLOY_DIR" --offline-dir "$OFFLINE_DIR" --report-dir "$REPORT_DIR" \
  || die "install failed"
install_report="$(latest_report 'offline-install-report-*.json')"
if [[ -n "$install_report" ]]; then REPORT_PATHS+=("$install_report"); fi

report_stage "import_seed_dry_run"
dry_args=(--deploy-dir "$DEPLOY_DIR" --offline-dir "$OFFLINE_DIR" --report-dir "$REPORT_DIR")
if [[ "$REPLACE_RUNTIME" == "true" ]]; then dry_args+=(--replace-runtime); else dry_args+=(--no-replace-runtime); fi

trap - ERR
set +e
run_logged_capture "import_seed_dry_run" "$DELIVERY_DIR/import-seed.sh" "${dry_args[@]}"
dry_run_rc=$RUN_LOGGED_CAPTURE_RC
if (( dry_run_rc == 0 )); then
  record_check "import_seed_dry_run" "pass" "command succeeded" "$RUN_LOGGED_CAPTURE_LOG" ""
else
  # If the only missing bit is a signed replace-scope audit on a dedicated
  # validation machine, sign a copy and continue. This never runs without the
  # explicit dedicated flag required for --execute.
  latest_scope="$(latest_report 'runtime-seed-replace-scope-audit-*.json')"
  if [[ "$DEDICATED_VALIDATION_MACHINE" == "true" && -n "$latest_scope" ]]; then
    record_check "import_seed_dry_run" "warn" "initial dry-run requested signed replace-scope audit (exit=$dry_run_rc)" "$RUN_LOGGED_CAPTURE_LOG" "医院生产导入必须人工签署 scope audit；验证机可继续使用自动签署副本"
    signed_scope="$REPORT_DIR/runtime-seed-replace-scope-audit-signed-${OFFLINE_REPORT_TS}.json"
    signed_scope_audit_copy "$latest_scope" "$signed_scope"
    signed_copy_rc=$?
    if (( signed_copy_rc != 0 )); then
      set -e
      trap offline_report_on_unexpected_error ERR
      record_check "scope_audit_autosign" "fail" "failed to write auto-signed scope audit exit=$signed_copy_rc" "$latest_scope" "检查 scope audit JSON 后重跑 acceptance"
      die "failed to auto-sign scope audit"
    fi
    record_check "scope_audit_autosign" "warn" "auto-signed replace-scope audit for dedicated validation rehearsal only" "$signed_scope" "医院生产导入必须人工签署 scope audit，不能使用此自动签名文件"
    dry_args+=(--scope-audit "$signed_scope")
    run_logged_capture "import_seed_dry_run_signed" env OFFLINE_ACCEPTANCE_AUTOSIGN_OK=1 "$DELIVERY_DIR/import-seed.sh" "${dry_args[@]}"
    signed_dry_run_rc=$RUN_LOGGED_CAPTURE_RC
    if (( signed_dry_run_rc == 0 )); then
      record_check "import_seed_dry_run_signed" "pass" "command succeeded" "$RUN_LOGGED_CAPTURE_LOG" ""
    else
      set -e
      trap offline_report_on_unexpected_error ERR
      record_check "import_seed_dry_run_signed" "fail" "command failed exit=$signed_dry_run_rc (see log)" "$RUN_LOGGED_CAPTURE_LOG" "查看 $RUN_LOGGED_CAPTURE_LOG，修复后重跑 acceptance harness"
      die "signed dry-run import failed"
    fi
  else
    set -e
    trap offline_report_on_unexpected_error ERR
    record_check "import_seed_dry_run" "fail" "command failed exit=$dry_run_rc (see log)" "$RUN_LOGGED_CAPTURE_LOG" "查看 $RUN_LOGGED_CAPTURE_LOG，修复后重跑 acceptance harness"
    die "dry-run import failed"
  fi
fi
set -e
trap offline_report_on_unexpected_error ERR
import_dry_report="$(latest_report 'offline-import-report-*.json')"
if [[ -n "$import_dry_report" ]]; then REPORT_PATHS+=("$import_dry_report"); fi

report_stage "import_seed_execute"
exec_args=(--execute --deploy-dir "$DEPLOY_DIR" --offline-dir "$OFFLINE_DIR" --report-dir "$REPORT_DIR")
if [[ "$REPLACE_RUNTIME" == "true" ]]; then exec_args+=(--replace-runtime); else exec_args+=(--no-replace-runtime); fi
if [[ "$SKIP_BACKUP" == "true" ]]; then exec_args+=(--skip-backup); fi
if [[ -n "${signed_scope:-}" ]]; then exec_args+=(--scope-audit "$signed_scope"); fi
if [[ -n "${signed_scope:-}" ]]; then
  run_logged "import_seed_execute" env OFFLINE_ACCEPTANCE_AUTOSIGN_OK=1 "$DELIVERY_DIR/import-seed.sh" "${exec_args[@]}" \
    || die "seed import failed"
else
  run_logged "import_seed_execute" "$DELIVERY_DIR/import-seed.sh" "${exec_args[@]}" \
    || die "seed import failed"
fi
import_exec_report="$(latest_report 'offline-import-report-*.json')"
if [[ -n "$import_exec_report" ]]; then REPORT_PATHS+=("$import_exec_report"); fi

report_stage "qdrant_init"
run_backend_script_logged "qdrant_init" "init_qdrant.py" "--skip-arq" \
  || report_next "确认 Qdrant_URL/embedding 维度后重跑 acceptance"

report_stage "kb_reindex"
REDIS_QUEUE_TYPE_BEFORE="$(redis_queue_type || true)"
if [[ "$REDIS_QUEUE_TYPE_BEFORE" == "list" ]]; then
  record_check "redis_queue_type_before" "fail" "arq:kb_ingest is list before reindex" "" "这是旧坏包污染；验证机应清理本项目 Redis 数据后重跑，生产勿现场 workaround"
else
  record_check "redis_queue_type_before" "pass" "arq:kb_ingest type=${REDIS_QUEUE_TYPE_BEFORE:-unknown}" "" ""
fi
run_backend_script_logged "kb_reindex" "reindex_kb.py" "--all" \
  || report_next "确认 kb_documents 原始文件、Redis、kb-worker、embedding 配置后重跑"
REDIS_QUEUE_TYPE_AFTER="$(redis_queue_type || true)"
if [[ "$REDIS_QUEUE_TYPE_AFTER" == "list" ]]; then
  record_check "redis_queue_type_after" "fail" "arq:kb_ingest became list after reindex" "" "reindex_kb.py/包版本不对；停止部署并回最新 main 重打包"
else
  record_check "redis_queue_type_after" "pass" "arq:kb_ingest type=${REDIS_QUEUE_TYPE_AFTER:-unknown}" "" ""
fi

report_stage "retrieval_integrity_wait"
wait_for_retrieval_pass || true

report_stage "verify"
run_logged "verify" "$DELIVERY_DIR/verify.sh" --deploy-dir "$DEPLOY_DIR" \
  --env "$HOSPITAL_ENV" --base-url "$BASE_URL" --report-dir "$REPORT_DIR" || true
verify_report="$(latest_report 'offline-verify-report-*.json')"
if [[ -n "$verify_report" ]]; then
  REPORT_PATHS+=("$verify_report")
  validate_required_model "$verify_report" || true
fi

report_stage "external_api_smoke"
token_args=()
if [[ -n "$EXTERNAL_API_TOKEN_ARG" ]]; then
  token_args+=(--token "$EXTERNAL_API_TOKEN_ARG")
elif [[ -n "$EXTERNAL_API_TOKEN_FILE" ]]; then
  token_args+=(--token-file "$EXTERNAL_API_TOKEN_FILE")
elif [[ -n "${EXTERNAL_API_TOKEN:-}" ]]; then
  token_args+=(--token "$EXTERNAL_API_TOKEN")
fi
profile_file="$REPORT_DIR/content-deployment-profile.json"
python3 "$SCRIPT_DIR/lib/deployment_profile.py" "$DELIVERY_DIR/DEPLOYMENT_MANIFEST.json" --pretty >"$profile_file" \
  || die "内容发布清单校验失败"
smoke_ids_file="$REPORT_DIR/content-external-ids.txt"
python3 "$SCRIPT_DIR/lib/deployment_profile.py" "$DELIVERY_DIR/DEPLOYMENT_MANIFEST.json" --external-ids >"$smoke_ids_file" \
  || die "内容发布清单校验失败"
if [[ ! -s "$smoke_ids_file" ]]; then
  record_check "real_external_smoke" "warn" "内容发布清单没有声明待验外部接口；未执行接口冒烟，技能发布状态由 verify 检查" "$profile_file" "需要接口验收时在部署档案中明确声明内容技能的外部接口"
fi
while IFS= read -r skill_id; do
  [[ -n "$skill_id" ]] || continue
  smoke_args=(--base-url "$BASE_URL" --external-skill-id "$skill_id" --report-dir "$REPORT_DIR" --timeout 180)
  if [[ -n "$SMOKE_FILE" && ( -n "$EXTERNAL_API_TOKEN_ARG" || -n "$EXTERNAL_API_TOKEN_FILE" || -n "${EXTERNAL_API_TOKEN:-}" ) ]]; then
    smoke_args+=(--file "$SMOKE_FILE")
    smoke_args+=("${token_args[@]}")
  else
    smoke_args+=(--dry-run)
    SKIPPED_REAL_SMOKE="true"
  fi
  run_logged "external_smoke_${skill_id//./_}" python3 "$DEPLOY_DIR/scripts/external_api_smoke.py" "${smoke_args[@]}" || true
done <"$smoke_ids_file"
if [[ ! -s "$smoke_ids_file" ]]; then
  :
elif [[ "$SKIPPED_REAL_SMOKE" == "true" ]]; then
  if [[ "$ACCEPT_SKIPPED_SMOKE" == "true" ]]; then
    record_check "real_external_smoke" "warn" "real external API smoke skipped by explicit --accept-skipped-smoke" "" "正式验收仍建议提供 --smoke-file 和 token 跑真实 0519/0603 调用"
  else
    record_check "real_external_smoke" "fail" "real external API smoke skipped (missing --smoke-file and/or token)" "" "提供 --smoke-file 与 external API token 后重跑；若只是离线静态演练，显式加 --accept-skipped-smoke"
  fi
else
  record_check "real_external_smoke" "pass" "real external API smoke attempted for content release declarations" "" ""
fi
while IFS= read -r path; do
  [[ -n "$path" ]] && REPORT_PATHS+=("$path")
done < <(python3 - "$REPORT_DIR" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1])
for path in sorted(root.glob("offline-external-api-smoke-receipt-*.json"))[-4:]:
    print(path)
PY
)

report_stage "yibao_fixture_regression"
run_logged "yibao_fixture_regression" python3 "$DEPLOY_DIR/scripts/run_yibao_appeal_regression.py" \
  --fixture-only --report-dir "$REPORT_DIR" || true
while IFS= read -r path; do
  [[ -n "$path" ]] && REPORT_PATHS+=("$path")
done < <(python3 - "$REPORT_DIR" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1])
for path in sorted(root.glob("yibao-appeal-regression-*.json"))[-2:]:
    print(path)
PY
)

if (( ${#OFFLINE_REPORT_BLOCKERS[@]} > 0 )); then
  offline_report_write false
  log "acceptance failed: $OFFLINE_REPORT_PATH"
  exit 1
fi

offline_report_write true
log "acceptance passed: $OFFLINE_REPORT_PATH"
