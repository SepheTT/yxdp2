#!/usr/bin/env bash
# Verify a hospital offline deployment after install + runtime seed import.
#
# PR4: formal deployment receipt. Three layers of checks, all collected into
# the offline-verify-report/v1 JSON (written on success AND failure):
#   1. system probes  - docker compose ps (all services recorded raw; compose
#      healthcheck status reused, no invented per-service HTTP endpoints),
#      plus /health via nginx.
#   2. platform layer - published skills, runtime/bundle status, external
#      interface materialization, active exposures (0519/0603 required;
#      insurance_appeal.v2 optional - never blocks when absent), optional
#      caller-token API visibility.
#   3. config & index - effective_config_summary (LLM/OCR/embedding static
#      summary; secrets only as configured:true/false) and
#      retrieval_index_summary (PG retrieval_chunks + Qdrant points, both
#      sides) produced by scripts shipped in the release package and executed
#      inside the backend container.
#
# Failing checks no longer abort on first hit: every check runs, failures are
# accumulated as blockers, and the receipt is always produced.
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DELIVERY_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/medai}"
HOSPITAL_ENV="${HOSPITAL_ENV:-$DELIVERY_DIR/hospital.env}"
BASE_URL="${BASE_URL:-http://127.0.0.1}"
REPORT_DIR="${REPORT_DIR:-}"

# shellcheck source=lib/offline-report.sh
. "$SCRIPT_DIR/lib/offline-report.sh"

log() { printf '[offline-verify] %s\n' "$*" >&2; }
die() {
  printf '[offline-verify][error] %s\n' "$*" >&2
  offline_report_die "$*"
}

usage() {
  cat <<'EOF'
Usage:
  ./verify.sh [--deploy-dir DIR] [--env PATH] [--base-url URL] [--report-dir DIR]

Checks system services (docker compose health), DB-published skills, active
external API exposures, effective runtime config summary and retrieval index
integrity. A JSON receipt is written to ./reports (success and failure).
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --deploy-dir)
      DEPLOY_DIR="${2:-}"; shift 2 ;;
    --env)
      HOSPITAL_ENV="${2:-}"; shift 2 ;;
    --base-url)
      BASE_URL="${2:-}"; shift 2 ;;
    --report-dir)
      REPORT_DIR="${2:-}"; shift 2 ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      die "unknown argument: $1" ;;
  esac
done

# --- report wiring (offline-verify-report/v1) ---
OFFLINE_REPORT_KIND="verify"
OFFLINE_REPORT_SCHEMA="offline-verify-report/v1"
offline_report_init
trap offline_report_on_unexpected_error ERR

CHECK_IDS=()
CHECK_STATUSES=()
CHECK_DETAILS=()
CHECK_NEXT_ACTIONS=()
VERIFY_FAILED=false
DB_SUMMARY_FILE=""
SERVICES_JSON_FILE=""
EFFECTIVE_CONFIG_FILE=""
RETRIEVAL_SUMMARY_FILE=""
DEPLOYMENT_PROFILE_FILE=""
EXTERNAL_API_READINESS_FILE=""
backend_container=""

cleanup() {
  rm -f ${DB_SUMMARY_FILE:+"$DB_SUMMARY_FILE"} \
        ${SERVICES_JSON_FILE:+"$SERVICES_JSON_FILE"} \
        ${EFFECTIVE_CONFIG_FILE:+"$EFFECTIVE_CONFIG_FILE"} \
        ${RETRIEVAL_SUMMARY_FILE:+"$RETRIEVAL_SUMMARY_FILE"} \
        ${EXTERNAL_API_READINESS_FILE:+"$EXTERNAL_API_READINESS_FILE"} \
        ${DEPLOYMENT_PROFILE_FILE:+"$DEPLOYMENT_PROFILE_FILE"} 2>/dev/null || true
  return 0
}
trap cleanup EXIT

# Record a check result. status: pass | warn | fail | skipped.
# Details/next_action must be single-line and must NEVER contain
# token/key/password material (the EXTERNAL_API_TOKEN value itself is never
# recorded). A fail also records a report blocker (+ next action) and marks
# the whole verification as failed; a warn records a report warning.
verify_check() {
  local id="$1" status="$2" detail="${3:-}" next="${4:-}"
  CHECK_IDS+=("$id")
  CHECK_STATUSES+=("$status")
  CHECK_DETAILS+=("${detail//$'\n'/ }")
  CHECK_NEXT_ACTIONS+=("${next//$'\n'/ }")
  if [[ "$status" == "fail" ]]; then
    VERIFY_FAILED=true
    report_blocker "check $id: ${detail:-failed}"
    if [[ -n "$next" ]]; then
      report_next "$next"
    fi
  elif [[ "$status" == "warn" ]]; then
    report_warn "check $id: ${detail:-warning}"
  fi
}

# Script-specific report fields: check list, DB summary, raw compose service
# states, effective config summary and retrieval index summary (statuses,
# ids and counts only - no secrets).
offline_report_build_extra() {
  OV_BASE_URL="$BASE_URL" \
  OV_CHECK_IDS="$(offline_joined ${CHECK_IDS[@]+"${CHECK_IDS[@]}"})" \
  OV_CHECK_STATUSES="$(offline_joined ${CHECK_STATUSES[@]+"${CHECK_STATUSES[@]}"})" \
  OV_CHECK_DETAILS="$(offline_joined ${CHECK_DETAILS[@]+"${CHECK_DETAILS[@]}"})" \
  OV_CHECK_NEXT_ACTIONS="$(offline_joined ${CHECK_NEXT_ACTIONS[@]+"${CHECK_NEXT_ACTIONS[@]}"})" \
  OV_DB_SUMMARY_FILE="$DB_SUMMARY_FILE" \
  OV_SERVICES_JSON_FILE="$SERVICES_JSON_FILE" \
  OV_EFFECTIVE_CONFIG_FILE="$EFFECTIVE_CONFIG_FILE" \
  OV_RETRIEVAL_SUMMARY_FILE="$RETRIEVAL_SUMMARY_FILE" \
  OV_EXTERNAL_API_READINESS_FILE="$EXTERNAL_API_READINESS_FILE" \
  OV_DEPLOYMENT_PROFILE_FILE="$DEPLOYMENT_PROFILE_FILE" \
  python3 - <<'PY'
import json
import os


# NOTE: $(offline_joined ...) strips the trailing newline(s), so we cannot
# rely on a terminator after the last item. Ids/statuses are never empty
# strings; details/next_actions MAY be empty (and trailing empty entries are
# eaten by the newline stripping), so pad them to the ids length.
def items(name: str):
    raw = os.environ.get(name, "")
    return raw.split("\n") if raw else []


def load_json_file(env_name: str):
    path = os.environ.get(env_name, "")
    if not path or not os.path.isfile(path) or os.path.getsize(path) == 0:
        return None
    try:
        return json.loads(open(path, encoding="utf-8").read())
    except Exception:
        return {"raw_output_unparsed": True}


ids = [n for n in items("OV_CHECK_IDS") if n]
statuses = [s for s in items("OV_CHECK_STATUSES") if s]
details = items("OV_CHECK_DETAILS")
details += [""] * (len(ids) - len(details))
next_actions = items("OV_CHECK_NEXT_ACTIONS")
next_actions += [""] * (len(ids) - len(next_actions))
checks = [
    {"id": i, "status": s, "detail": d, "next_action": a}
    for i, s, d, a in zip(ids, statuses, details, next_actions)
]

services = load_json_file("OV_SERVICES_JSON_FILE") or {}

print(json.dumps({
    "base_url": os.environ.get("OV_BASE_URL", ""),
    "checks": checks,
    "compose_services": services.get("list", []),
    "deployment_profile": load_json_file("OV_DEPLOYMENT_PROFILE_FILE"),
    "db_summary": load_json_file("OV_DB_SUMMARY_FILE"),
    "effective_config_summary": load_json_file("OV_EFFECTIVE_CONFIG_FILE"),
    "retrieval_index_summary": load_json_file("OV_RETRIEVAL_SUMMARY_FILE"),
    "external_api_readiness_summary": load_json_file("OV_EXTERNAL_API_READINESS_FILE"),
}, ensure_ascii=False))
PY
}

compose() {
  (
    cd "$DEPLOY_DIR"
    docker compose -f docker-compose.prod.yml --env-file .env.production "$@"
  )
}

read_env_value() {
  local key="$1"
  local path="$2"
  [[ -f "$path" ]] || return 0
  python3 - "$path" "$key" <<'PY'
from pathlib import Path
import sys
path = Path(sys.argv[1])
key = sys.argv[2]
for line in path.read_text(encoding="utf-8").splitlines():
    raw = line.strip()
    if not raw or raw.startswith("#") or "=" not in raw:
        continue
    k, v = raw.split("=", 1)
    if k.strip() == key:
        print(v.strip().strip("'\""))
        break
PY
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "missing command: $1"
}

# Read one normalized compose service entry ("state|health") from the
# captured compose ps JSON. Prints "absent|" when the service is not listed.
svc_state() {
  local service="$1"
  OV_SVC="$service" python3 - "$SERVICES_JSON_FILE" <<'PY'
import json
import os
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
svc = (data.get("services") or {}).get(os.environ["OV_SVC"])
if not svc:
    print("absent|")
else:
    print(f"{svc.get('state', '')}|{svc.get('health', '')}")
PY
}

# Check one compose service. mode=health requires compose healthcheck to be
# healthy; mode=running only requires state=running (services that have no
# healthcheck in docker-compose.prod.yml).
svc_check() {
  local id="$1" service="$2" mode="$3"
  # NOTE: ${service} braces are mandatory before CJK punctuation - macOS
  # bash 3.2 mis-parses an unbraced $var followed by multibyte chars as part
  # of the variable name ("unbound variable" abort under set -u).
  local next="检查容器: docker compose logs ${service}；修复后重跑 verify"
  if [[ ! -s "${SERVICES_JSON_FILE:-}" ]]; then
    verify_check "$id" "skipped" "compose ps unavailable; service $service not probed" \
      "先解决 compose_ps 失败项再重跑 verify"
    return 0
  fi
  local line state health
  line="$(svc_state "$service" 2>/dev/null || echo "absent|")"
  state="${line%%|*}"
  health="${line#*|}"
  if [[ "$state" == "absent" ]]; then
    verify_check "$id" "fail" "service $service is not present in compose ps" \
      "cd $DEPLOY_DIR && ./scripts/deploy.sh start（或 docker compose up -d ${service}）后重跑 verify"
    return 0
  fi
  if [[ "$state" != "running" ]]; then
    verify_check "$id" "fail" "service $service state=$state (expected running)" "$next"
    return 0
  fi
  if [[ "$mode" == "health" ]]; then
    case "$health" in
      healthy)
        verify_check "$id" "pass" "service $service running (compose healthcheck: healthy)" ;;
      starting)
        verify_check "$id" "warn" "service $service health=starting (healthcheck not settled yet)" \
          "稍候片刻重跑 verify；若长期 starting 查看 docker compose logs $service" ;;
      "")
        verify_check "$id" "warn" "service $service running but compose reports no health info" "$next" ;;
      *)
        verify_check "$id" "fail" "service $service health=$health" "$next" ;;
    esac
  else
    verify_check "$id" "pass" "service $service running"
  fi
}

report_stage "preflight"
require_cmd docker
require_cmd curl
require_cmd python3

DEPLOYMENT_PROFILE_FILE="$(mktemp)"
PROFILE_ERROR_FILE="$(mktemp)"
if python3 "$SCRIPT_DIR/lib/deployment_profile.py" "$DELIVERY_DIR/DEPLOYMENT_MANIFEST.json" --pretty >"$DEPLOYMENT_PROFILE_FILE" 2>"$PROFILE_ERROR_FILE"; then
  profile_id="$(python3 - "$DEPLOYMENT_PROFILE_FILE" <<'PY'
import json
import sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
print(data.get("profile_id") or "unknown")
PY
)"
  profile_warnings="$(python3 - "$DEPLOYMENT_PROFILE_FILE" <<'PY'
import json
import sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
print(len(data.get("warnings") or []))
PY
)"
  if [[ "$profile_warnings" == "0" ]]; then
    verify_check "deployment_profile" "pass" "profile=$profile_id"
  else
    verify_check "deployment_profile" "warn" "profile=$profile_id with $profile_warnings warning(s)" \
      "检查 DEPLOYMENT_MANIFEST.json deployment_profile 字段；旧 manifest 会回退 hospital-core-qc 默认值"
  fi
else
  profile_error="$(cat "$PROFILE_ERROR_FILE" 2>/dev/null || true)"
  verify_check "deployment_profile" "fail" "invalid deployment profile: ${profile_error:-unknown error}" \
    "修复 DEPLOYMENT_MANIFEST.json deployment_profile 后重跑 verify"
  printf '{"profile_id":"invalid","external_skills":[],"expected_external_skill_ids":[],"warnings":["invalid deployment profile"]}\n' >"$DEPLOYMENT_PROFILE_FILE"
fi
rm -f "$PROFILE_ERROR_FILE"

[[ -d "$DEPLOY_DIR" ]] || die "deploy dir not found: $DEPLOY_DIR"
[[ -f "$DEPLOY_DIR/docker-compose.prod.yml" ]] || die "missing docker-compose.prod.yml in $DEPLOY_DIR"
[[ -f "$DEPLOY_DIR/.env.production" ]] || die "missing .env.production in $DEPLOY_DIR"

# Keep the storage manifest copy in sync with the delivery dir (best-effort).
offline_manifest_sync_check

log "deploy status"
if [[ -x "$DEPLOY_DIR/scripts/deploy.sh" ]]; then
  (
    cd "$DEPLOY_DIR"
    ./scripts/deploy.sh status || true
  )
else
  log "deploy.sh not found in $DEPLOY_DIR/scripts; skipping status print"
fi

# --- 1. system probes: compose service states (healthchecks reused) --------
report_stage "check_compose_services"
log "capturing docker compose service states"
COMPOSE_PS_RAW="$(mktemp)"
SERVICES_JSON_FILE="$(mktemp)"
compose_ps_ok=false
# -a includes exited/crashed containers (default ps hides them entirely).
if compose ps -a --format json >"$COMPOSE_PS_RAW" 2>/dev/null; then
  # Normalize: compose v2 emits either NDJSON (one object per line, >=2.21)
  # or a single JSON array (older v2). Keep the full raw list in the report;
  # per-service checks read the normalized map.
  if python3 - "$COMPOSE_PS_RAW" "$SERVICES_JSON_FILE" <<'PY'
import json
import sys

raw = open(sys.argv[1], encoding="utf-8").read().strip()
entries = []
if raw:
    try:
        parsed = json.loads(raw)
        entries = parsed if isinstance(parsed, list) else [parsed]
    except json.JSONDecodeError:
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            entries.append(json.loads(line))


def field(entry, *names):
    for name in names:
        if name in entry:
            return entry.get(name)
        lowered = {k.lower(): v for k, v in entry.items()}
        if name.lower() in lowered:
            return lowered[name.lower()]
    return None


services = {}
listing = []
for entry in entries:
    if not isinstance(entry, dict):
        continue
    service = str(field(entry, "Service") or "")
    item = {
        "service": service,
        "name": str(field(entry, "Name") or ""),
        "state": str(field(entry, "State") or ""),
        "health": str(field(entry, "Health") or ""),
        "status": str(field(entry, "Status") or ""),
        "exit_code": field(entry, "ExitCode"),
    }
    listing.append(item)
    if service:
        services.setdefault(service, item)

with open(sys.argv[2], "w", encoding="utf-8") as fh:
    json.dump({"services": services, "list": listing}, fh, ensure_ascii=False)
PY
  then
    compose_ps_ok=true
    svc_count="$(python3 -c 'import json,sys;print(len(json.load(open(sys.argv[1]))["list"]))' "$SERVICES_JSON_FILE" 2>/dev/null || echo 0)"
    verify_check "compose_ps" "pass" "docker compose ps readable ($svc_count container(s) listed; full states recorded in compose_services)"
  else
    : >"$SERVICES_JSON_FILE"
    verify_check "compose_ps" "fail" "cannot parse docker compose ps output" \
      "检查 docker compose 版本与 $DEPLOY_DIR 下 compose 配置后重跑 verify"
  fi
else
  : >"$SERVICES_JSON_FILE"
  verify_check "compose_ps" "fail" "docker compose ps failed (docker down or compose project unreadable)" \
    "确认 docker 服务运行、$DEPLOY_DIR/docker-compose.prod.yml 与 .env.production 存在后重跑 verify"
fi
rm -f "$COMPOSE_PS_RAW"

# Per-service checks. Services WITH a compose healthcheck use it (postgres
# pg_isready / redis PING / qdrant TCP probe - note qdrant has no /health
# HTTP path, the HTTP equivalent is /healthz, so we deliberately rely on the
# compose TCP healthcheck instead of curling it / backend + ocr-adapter HTTP
# self-probes). Services WITHOUT a healthcheck only need state=running.
# scheduler / scheduled-worker / sandbox-build-worker / hmac-proxy / nanobot
# are not gated item-by-item; their raw states are in compose_services.
svc_check "svc_postgres" "postgres" "health"
svc_check "svc_redis" "redis" "health"
svc_check "svc_qdrant" "qdrant" "health"
svc_check "svc_ocr_adapter" "ocr-adapter" "health"
svc_check "svc_backend" "backend" "health"
svc_check "svc_worker" "worker" "running"
svc_check "svc_external_worker" "external-worker" "running"
svc_check "svc_kb_worker" "kb-worker" "running"
svc_check "svc_frontend" "frontend" "running"
svc_check "svc_nginx" "nginx" "running"

report_stage "check_health"
log "checking /health"
if curl -fsS "$BASE_URL/health" >/dev/null 2>&1; then
  verify_check "health_endpoint" "pass" "$BASE_URL/health reachable"
else
  verify_check "health_endpoint" "fail" "$BASE_URL/health unreachable" \
    "确认 nginx/backend 容器运行且 BASE_URL ($BASE_URL) 正确后重跑 verify"
fi

report_stage "check_backend_container"
backend_container="$(compose ps -q backend 2>/dev/null || true)"
if [[ -z "$backend_container" ]]; then
  verify_check "backend_container" "fail" "backend container is not running" \
    "cd $DEPLOY_DIR && ./scripts/deploy.sh start 后重跑 verify"
else
  verify_check "backend_container" "pass" ""
fi

# Helper scripts ship inside the release package ($DEPLOY_DIR/scripts) and run
# INSIDE the backend container because they need the backend's real env / DB /
# Qdrant view.
CONTAINER_TMP="/tmp/offline-verify-pr4"

copy_script_to_backend() {
  local name="$1"
  docker exec "$backend_container" mkdir -p "$CONTAINER_TMP" >/dev/null 2>&1 || return 1
  docker cp "$DEPLOY_DIR/scripts/$name" "$backend_container:$CONTAINER_TMP/$name" >/dev/null 2>&1 || return 1
}

# --- 2. platform layer: skills / exposures in DB ----------------------------
report_stage "check_db_skills_exposures"
if [[ -z "$backend_container" ]]; then
  verify_check "db_skills_exposures" "skipped" "backend container not running; DB check not executed" \
    "先恢复 backend 容器再重跑 verify"
  verify_check "insurance_appeal_exposure" "skipped" "backend container not running"
else
  log "checking published skills and external exposures in database"
  DB_SUMMARY_FILE="$(mktemp)"
  db_errors_file="$(mktemp)"
  db_check_ok=true
  deployment_profile_json="$(python3 - "$DEPLOYMENT_PROFILE_FILE" <<'PY'
import json
import sys
print(json.dumps(json.load(open(sys.argv[1], encoding="utf-8")), ensure_ascii=False))
PY
)"
  docker exec -e PYTHONPATH=/app -e DEPLOYMENT_PROFILE_JSON="$deployment_profile_json" "$backend_container" python - >"$DB_SUMMARY_FILE" 2>"$db_errors_file" <<'PY' || db_check_ok=false
from __future__ import annotations

import json
import os
import sys

import psycopg
from psycopg.rows import dict_row

profile = json.loads(os.environ.get("DEPLOYMENT_PROFILE_JSON") or "{}")
profile_items = [
    item for item in (profile.get("external_skills") or [])
    if isinstance(item, dict) and item.get("external_skill_id") and item.get("skill_code")
]
required_items = [item for item in profile_items if item.get("requiredness") == "required"]
optional_items = [item for item in profile_items if item.get("requiredness") == "optional"]
errors: list[str] = []
summary: dict[str, object] = {
    "deployment_profile": profile,
    "skills": {},
    "exposures": [],
    "profile_results": [],
    "optional_exposures": {},
}
if not profile_items:
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    print("[offline-verify] FAILED", file=sys.stderr)
    print("  - deployment profile contains no external skills", file=sys.stderr)
    raise SystemExit(1)

with psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row) as conn:
    skill_codes = sorted({str(item["skill_code"]) for item in profile_items})
    external_ids = sorted({str(item["external_skill_id"]) for item in profile_items})
    skill_rows = conn.execute(
        """
        SELECT s.skill_id, s.skill_code, s.skill_name, s.status AS skill_status,
               sv.skill_version_id, sv.is_published, sv.runtime_adapter,
               sv.runtime_mode, sv.runtime_status, sv.bundle_status,
               EXISTS (
                   SELECT 1
                     FROM skill_version_external_interfaces ei
                    WHERE ei.skill_version_id = sv.skill_version_id
               ) AS external_interface_materialized
          FROM skills s
          JOIN skill_versions sv ON sv.skill_id = s.skill_id
         WHERE s.skill_code = ANY(%s)
           AND sv.is_published = 1
         ORDER BY s.skill_code, sv.created_at DESC, sv.skill_version_id DESC
        """,
        (skill_codes,),
    ).fetchall()
    by_code: dict[str, dict] = {}
    for row in skill_rows:
        by_code.setdefault(str(row["skill_code"]), dict(row))

    for item in profile_items:
        code = str(item["skill_code"])
        external_skill_id = str(item["external_skill_id"])
        requiredness = str(item.get("requiredness") or "optional")
        row = by_code.get(code)
        result = {
            "external_skill_id": external_skill_id,
            "skill_code": code,
            "display_name": item.get("display_name"),
            "requiredness": requiredness,
            "skill_status": "missing",
            "exposure_status": "unknown",
        }
        if not row:
            if requiredness == "required":
                errors.append(f"missing published required skill: {code}")
            result["status"] = "blocker" if requiredness == "required" else "skipped"
            summary["profile_results"].append(result)
            continue
        summary["skills"][code] = row
        result["skill_status"] = "published"
        result["published_version_id"] = row.get("skill_version_id")
        if row.get("skill_status") != "published":
            result["skill_status"] = row.get("skill_status")
            if requiredness == "required":
                errors.append(f"{code} skill_status={row.get('skill_status')}")
        if int(row.get("is_published") or 0) != 1:
            if requiredness == "required":
                errors.append(f"{code} is_published is not 1")
        # None/"" are acceptable for runtime/bundle status (legacy rows);
        # only an explicit non-ready value is an error. Keep this semantic.
        if row.get("runtime_status") not in (None, "", "ready"):
            if requiredness == "required":
                errors.append(f"{code} runtime_status={row.get('runtime_status')}")
        if row.get("bundle_status") not in (None, "", "ready"):
            if requiredness == "required":
                errors.append(f"{code} bundle_status={row.get('bundle_status')}")
        if not row.get("external_interface_materialized"):
            if requiredness == "required":
                errors.append(f"{code} external interface is not materialized")
        summary["profile_results"].append(result)

    exposure_rows = conn.execute(
        """
        SELECT e.exposure_id, e.tenant_id, t.tenant_name, e.external_skill_id,
               e.skill_id, e.skill_version_id, e.status, e.adapter_kind
          FROM external_skill_exposures e
          LEFT JOIN external_tenants t ON t.tenant_id = e.tenant_id
         WHERE e.external_skill_id = ANY(%s)
         ORDER BY e.external_skill_id, t.tenant_name NULLS LAST
        """,
        (external_ids,),
    ).fetchall()
    summary["exposures"] = [dict(row) for row in exposure_rows]
    for result in summary["profile_results"]:
        ext_id = str(result["external_skill_id"])
        rows_for = [r for r in exposure_rows if str(r.get("external_skill_id")) == ext_id]
        global_rows = [r for r in rows_for if r.get("tenant_id") is None]
        active_global = [r for r in global_rows if r.get("status") == "active"]
        result["tenant_exposure_count"] = max(0, len(rows_for) - len(global_rows))
        if active_global:
            result["exposure_status"] = "active"
            result["exposure_id"] = active_global[0].get("exposure_id")
        elif global_rows:
            result["exposure_status"] = "inactive"
        else:
            result["exposure_status"] = "absent"
        if result["tenant_exposure_count"]:
            result.setdefault("warnings", []).append("per-tenant exposures also exist; global exposure used for offline readiness")
        if result["requiredness"] == "required" and not active_global:
            errors.append(f"missing active global external exposure: {ext_id}")

    # Optional exposures are summarized (absent | active | inactive) but do
    # not feed `errors`; the host-side check decides skipped/pass/fail.
    for item in optional_items:
        ext_id = str(item["external_skill_id"])
        matching_result = next((r for r in summary["profile_results"] if r["external_skill_id"] == ext_id), None)
        exposure_status = matching_result.get("exposure_status") if matching_result else "absent"
        if exposure_status == "absent":
            summary["optional_exposures"][ext_id] = "absent"
        elif exposure_status == "active":
            summary["optional_exposures"][ext_id] = "active"
        else:
            summary["optional_exposures"][ext_id] = "inactive"

print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
if errors:
    print("[offline-verify] FAILED", file=sys.stderr)
    for error in errors:
        print(f"  - {error}", file=sys.stderr)
    raise SystemExit(1)
PY
  cat "$DB_SUMMARY_FILE"
  if [[ "$db_check_ok" == true ]]; then
    verify_check "db_skills_exposures" "pass" "published skills + active exposures OK"
    rm -f "$db_errors_file"
  else
    cat "$db_errors_file" >&2
    verify_check "db_skills_exposures" "fail" "see blockers" \
      "按 blockers 中的缺失项补 publish/exposure 后重跑 verify"
    # Pull the "  - <error>" lines emitted by the in-container check into the
    # report blockers; fall back to a generic blocker (e.g. DB connect failure).
    found_detail=false
    while IFS= read -r line; do
      case "$line" in
        "  - "*)
          report_blocker "db check: ${line#  - }"
          found_detail=true
          ;;
      esac
    done <"$db_errors_file"
    rm -f "$db_errors_file"
    if [[ "$found_detail" != true ]]; then
      report_blocker "db check failed before producing results (see terminal log)"
    fi
  fi

  # Optional: insurance_appeal.v2 exposure. Only enforced when the deployment
  # actually contains it; absent => skipped and never blocks first delivery.
  ins_status="$(python3 - "$DB_SUMMARY_FILE" <<'PY' 2>/dev/null || echo unknown
import json
import sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
print((data.get("optional_exposures") or {}).get("insurance_appeal.v2", "unknown"))
PY
)"
  case "$ins_status" in
    active)
      verify_check "insurance_appeal_exposure" "pass" "insurance_appeal.v2 exposure active (optional)" ;;
    inactive)
      verify_check "insurance_appeal_exposure" "warn" "insurance_appeal.v2 optional exposure exists but is not active" \
        "如本次交付包含医保申诉，请激活 insurance_appeal.v2 exposure；否则可忽略该 optional warning" ;;
    absent)
      verify_check "insurance_appeal_exposure" "skipped" "insurance_appeal.v2 not part of this deployment (optional, non-blocking)" ;;
    *)
      verify_check "insurance_appeal_exposure" "skipped" "db summary unavailable; optional exposure not evaluated" ;;
  esac
fi

report_stage "check_external_api_token"
token="${EXTERNAL_API_TOKEN:-$(read_env_value EXTERNAL_API_TOKEN "$HOSPITAL_ENV")}"
if [[ -n "$token" ]]; then
  log "checking /api/v1/external/skills with EXTERNAL_API_TOKEN"
  tmp="$(mktemp)"
  if ! curl -fsS "$BASE_URL/api/v1/external/skills" \
    -H "Authorization: Bearer $token" >"$tmp" 2>/dev/null; then
    rm -f "$tmp"
    verify_check "external_api_token" "fail" "GET /api/v1/external/skills failed with EXTERNAL_API_TOKEN" \
      "确认 token 有效且 backend/nginx 正常后重跑 verify"
  elif python3 - "$tmp" "$DEPLOYMENT_PROFILE_FILE" <<'PY'
import json, sys
payload = json.load(open(sys.argv[1], encoding="utf-8"))
profile = json.load(open(sys.argv[2], encoding="utf-8"))
required_ids = [
    str(item.get("external_skill_id"))
    for item in (profile.get("external_skills") or [])
    if item.get("requiredness") == "required" and item.get("external_skill_id")
]
text = json.dumps(payload, ensure_ascii=False)
missing = [item for item in required_ids if item not in text]
if missing:
    print(f"[offline-verify][error] external skills missing from API response: {missing}", file=sys.stderr)
    raise SystemExit(1)
print(f"[offline-verify] external API skill list contains required external skills: {required_ids}")
PY
  then
    verify_check "external_api_token" "pass" "external skill list contains required external skills"
    rm -f "$tmp"
  else
    rm -f "$tmp"
    verify_check "external_api_token" "fail" "expected external skills missing from API response" \
      "检查 exposure 激活状态与 token 所属租户授权后重跑 verify"
  fi
else
  log "EXTERNAL_API_TOKEN not set; skipped caller-token API check"
  verify_check "external_api_token" "skipped" "EXTERNAL_API_TOKEN not set" \
    "在 $HOSPITAL_ENV 中设置 EXTERNAL_API_TOKEN（或导出同名环境变量）后重跑 verify 可校验外部 API 可见性"
fi

report_stage "check_external_api_readiness"
EXTERNAL_API_READINESS_FILE="$(mktemp)"
if [[ -z "$backend_container" ]]; then
  verify_check "external_api_readiness" "skipped" "backend container not running; external API readiness report not produced" \
    "先恢复 backend 容器再重跑 verify"
elif [[ ! -f "$DEPLOY_DIR/scripts/report_external_api_readiness.py" ]]; then
  verify_check "external_api_readiness" "fail" "report_external_api_readiness.py missing in $DEPLOY_DIR/scripts (release package too old?)" \
    "确认发布包版本包含 Phase 2 readiness 脚本（scripts/build.sh 白名单）后重装并重跑 verify"
elif ! copy_script_to_backend "report_external_api_readiness.py"; then
  verify_check "external_api_readiness" "fail" "cannot copy external API readiness script into backend container" \
    "检查 backend 容器状态后重跑 verify"
else
  log "producing external API readiness report (in-container)"
  deployment_profile_json="$(python3 - "$DEPLOYMENT_PROFILE_FILE" <<'PY'
import json
import sys
print(json.dumps(json.load(open(sys.argv[1], encoding="utf-8")), ensure_ascii=False))
PY
)"
  docker exec -e PYTHONPATH=/app -e DEPLOYMENT_PROFILE_JSON="$deployment_profile_json" \
    -e DEPLOY_DIR="$DEPLOY_DIR" -e DELIVERY_DIR="$DELIVERY_DIR" \
    "$backend_container" python "$CONTAINER_TMP/report_external_api_readiness.py" \
    >"$EXTERNAL_API_READINESS_FILE" 2>/dev/null || true
  if python3 -m json.tool "$EXTERNAL_API_READINESS_FILE" >/dev/null 2>&1; then
    readiness_blockers="$(python3 -c 'import json,sys;print(len(json.load(open(sys.argv[1])).get("blockers",[])))' "$EXTERNAL_API_READINESS_FILE" 2>/dev/null || echo unparsed)"
    readiness_warnings="$(python3 -c 'import json,sys;print(len(json.load(open(sys.argv[1])).get("warnings",[])))' "$EXTERNAL_API_READINESS_FILE" 2>/dev/null || echo unparsed)"
    # Publish a standalone Phase 2 receipt next to the regular verify report
    # so the read-only external API status page can show it independently.
    external_api_readiness_name="offline-external-api-readiness-report-${OFFLINE_REPORT_TS}.json"
    mkdir -p "$REPORT_DIR" 2>/dev/null || true
    cp -p "$EXTERNAL_API_READINESS_FILE" "$REPORT_DIR/$external_api_readiness_name" 2>/dev/null || true
    storage_root="$(offline_storage_root)" || storage_root=""
    if [[ -n "$storage_root" && -d "$storage_root" ]] && mkdir -p "$storage_root/offline-reports" 2>/dev/null; then
      cp -p "$EXTERNAL_API_READINESS_FILE" "$storage_root/offline-reports/$external_api_readiness_name" 2>/dev/null \
        || report_warn "external API readiness report not published to storage offline-reports"
    else
      report_warn "external API readiness report not published; storage root missing or not writable"
    fi
    if [[ "$readiness_blockers" == "0" ]]; then
      if [[ "$readiness_warnings" == "0" ]]; then
        verify_check "external_api_readiness" "pass" "external API readiness report produced"
      else
        verify_check "external_api_readiness" "warn" "external API readiness report produced with $readiness_warnings warning(s)"
      fi
    else
      verify_check "external_api_readiness" "fail" "external API readiness has $readiness_blockers blocker(s)" \
        "查看 offline-external-api-readiness-report 回执，修复 required exposure/readiness 后重跑 verify"
    fi
  else
    : >"$EXTERNAL_API_READINESS_FILE"
    verify_check "external_api_readiness" "fail" "external API readiness output is not valid JSON" \
      "docker exec 进 backend 容器手动运行 report_external_api_readiness.py 定位错误"
  fi
fi

# --- OCR backend self-check ---
# verify 脚本不 source env（用 read_env_value 读真实 .env.production）；ocr-adapter 是
# expose 非 host port，宿主机 curl 不通，须 compose exec 在容器内查 /ready。
report_stage "check_ocr_adapter"
ocr_backend="$(read_env_value OCR_BACKEND "$DEPLOY_DIR/.env.production")"
if [[ "$ocr_backend" == "mineru_selfhost" ]]; then
  log "checking ocr-adapter /ready reports mineru_selfhost (in-container)"
  base="$(read_env_value MINERU_SELFHOST_API_BASE "$DEPLOY_DIR/.env.production")"
  if [[ -z "$base" ]]; then
    verify_check "ocr_adapter_ready" "fail" "OCR_BACKEND=mineru_selfhost but MINERU_SELFHOST_API_BASE missing" \
      "在 .env.production 补 MINERU_SELFHOST_API_BASE 后重启 ocr-adapter 并重跑 verify"
  elif compose exec -T ocr-adapter python -c \
    "import json,urllib.request as u; d=json.load(u.urlopen('http://127.0.0.1:8090/ready')); assert d.get('backend')=='mineru_selfhost', d; print('ocr-adapter ready:', d['backend'])"
  then
    verify_check "ocr_adapter_ready" "pass" "ocr-adapter /ready backend=mineru_selfhost"
  else
    verify_check "ocr_adapter_ready" "fail" "ocr-adapter /ready backend != mineru_selfhost (in-container probe)" \
      "检查 ocr-adapter 容器日志与 OCR_BACKEND/MINERU_SELFHOST_* 配置后重跑 verify"
  fi
else
  verify_check "ocr_adapter_ready" "skipped" "OCR_BACKEND=${ocr_backend:-unset} (in-container /ready check only for mineru_selfhost)"
fi

# --- 3a. effective runtime config summary (static; no resolver) -------------
report_stage "check_effective_config"
EFFECTIVE_CONFIG_FILE="$(mktemp)"
if [[ -z "$backend_container" ]]; then
  verify_check "effective_config" "skipped" "backend container not running; config summary not produced" \
    "先恢复 backend 容器再重跑 verify"
elif [[ ! -f "$DEPLOY_DIR/scripts/report_effective_offline_config.py" ]]; then
  verify_check "effective_config" "fail" "report_effective_offline_config.py missing in $DEPLOY_DIR/scripts (release package too old?)" \
    "确认发布包版本包含 PR4 脚本（scripts/build.sh 白名单）后重装并重跑 verify"
elif ! copy_script_to_backend "report_effective_offline_config.py"; then
  verify_check "effective_config" "fail" "cannot copy config summary script into backend container" \
    "检查 backend 容器状态后重跑 verify"
else
  log "producing effective config summary (in-container)"
  # The backend container cannot see ocr-adapter service env; inject the
  # adapter-side values from the same .env.production compose reads, so the
  # summary reflects the adapter's effective view.
  ocr_env_args=()
  v="$(read_env_value OCR_BACKEND "$DEPLOY_DIR/.env.production")"
  if [[ -n "$v" ]]; then
    ocr_env_args+=(-e "OCR_BACKEND=$v")
  fi
  v="$(read_env_value VLLM_MAX_PAGES "$DEPLOY_DIR/.env.production")"
  if [[ -n "$v" ]]; then
    ocr_env_args+=(-e "VLLM_MAX_PAGES=$v")
  fi
  if docker exec -e PYTHONPATH=/app ${ocr_env_args[@]+"${ocr_env_args[@]}"} \
    "$backend_container" python "$CONTAINER_TMP/report_effective_offline_config.py" \
    >"$EFFECTIVE_CONFIG_FILE" 2>/dev/null; then
    cfg_warnings="$(python3 -c 'import json,sys;print(len(json.load(open(sys.argv[1])).get("warnings",[])))' "$EFFECTIVE_CONFIG_FILE" 2>/dev/null || echo unparsed)"
    if [[ "$cfg_warnings" == "0" ]]; then
      verify_check "effective_config" "pass" "LLM/OCR/embedding summary produced, no config warnings"
    elif [[ "$cfg_warnings" == "unparsed" ]]; then
      : >"$EFFECTIVE_CONFIG_FILE"
      verify_check "effective_config" "fail" "config summary output is not valid JSON" \
        "检查 backend 容器内 report_effective_offline_config.py 运行日志"
    else
      verify_check "effective_config" "warn" "config summary produced with $cfg_warnings warning(s) (see effective_config_summary.warnings)"
    fi
  else
    : >"$EFFECTIVE_CONFIG_FILE"
    verify_check "effective_config" "fail" "report_effective_offline_config.py failed inside backend container" \
      "docker exec 进 backend 容器手动运行该脚本定位错误后重跑 verify"
  fi
fi

# --- 3b. retrieval index integrity (PG + Qdrant, both sides) ----------------
report_stage "check_retrieval_index"
RETRIEVAL_SUMMARY_FILE="$(mktemp)"
if [[ -z "$backend_container" ]]; then
  verify_check "retrieval_index" "skipped" "backend container not running; index integrity not checked" \
    "先恢复 backend 容器再重跑 verify"
elif [[ ! -f "$DEPLOY_DIR/scripts/check_retrieval_index_integrity.py" ]]; then
  verify_check "retrieval_index" "fail" "check_retrieval_index_integrity.py missing in $DEPLOY_DIR/scripts (release package too old?)" \
    "确认发布包版本包含 PR4 脚本（scripts/build.sh 白名单）后重装并重跑 verify"
elif ! copy_script_to_backend "check_retrieval_index_integrity.py"; then
  verify_check "retrieval_index" "fail" "cannot copy index integrity script into backend container" \
    "检查 backend 容器状态后重跑 verify"
else
  log "checking retrieval index integrity (in-container, read-only)"
  if docker exec -e PYTHONPATH=/app "$backend_container" \
    python "$CONTAINER_TMP/check_retrieval_index_integrity.py" \
    >"$RETRIEVAL_SUMMARY_FILE" 2>/dev/null; then
    ri_status="$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("status","fail"))' "$RETRIEVAL_SUMMARY_FILE" 2>/dev/null || echo unparsed)"
    ri_detail="$(python3 -c 'import json,sys;print("; ".join(json.load(open(sys.argv[1])).get("reasons",[]))[:600])' "$RETRIEVAL_SUMMARY_FILE" 2>/dev/null || true)"
    # Surface the script's remediation steps (reingest prerequisites, the
    # reindex command, the wait-then-re-verify sequence) as next actions.
    if [[ "$ri_status" != "pass" && "$ri_status" != "unparsed" ]]; then
      while IFS= read -r line; do
        if [[ -n "$line" ]]; then
          report_next "retrieval index: $line"
        fi
      done < <(python3 -c 'import json,sys;[print(a) for a in json.load(open(sys.argv[1])).get("next_actions",[])]' "$RETRIEVAL_SUMMARY_FILE" 2>/dev/null || true)
    fi
    case "$ri_status" in
      pass)
        verify_check "retrieval_index" "pass" "$ri_detail" ;;
      warn)
        verify_check "retrieval_index" "warn" "$ri_detail" ;;
      skipped)
        verify_check "retrieval_index" "skipped" "$ri_detail"
        report_warn "retrieval index check skipped: $ri_detail" ;;
      fail)
        verify_check "retrieval_index" "fail" "$ri_detail" ;;
      *)
        : >"$RETRIEVAL_SUMMARY_FILE"
        verify_check "retrieval_index" "fail" "index integrity output is not valid JSON" \
          "docker exec 进 backend 容器手动运行 check_retrieval_index_integrity.py 定位错误" ;;
    esac
  else
    : >"$RETRIEVAL_SUMMARY_FILE"
    verify_check "retrieval_index" "fail" "check_retrieval_index_integrity.py failed inside backend container" \
      "docker exec 进 backend 容器手动运行该脚本定位错误后重跑 verify"
  fi
fi

# Best-effort cleanup of the in-container temp dir (never affects outcome).
if [[ -n "$backend_container" ]]; then
  docker exec "$backend_container" rm -rf "$CONTAINER_TMP" >/dev/null 2>&1 || true
fi

# --- finalize ----------------------------------------------------------------
# Stage name appears as failed_stage when any check failed; checks[] carries
# the per-item attribution (no single stage "broke" in the aggregate model).
report_stage "aggregate_check_results"
if [[ "$VERIFY_FAILED" == true ]]; then
  fail_count=0
  for s in ${CHECK_STATUSES[@]+"${CHECK_STATUSES[@]}"}; do
    if [[ "$s" == "fail" ]]; then
      fail_count=$((fail_count + 1))
    fi
  done
  offline_report_write false
  log "verification FAILED: $fail_count check(s) failed (see report blockers)"
  exit 1
fi
offline_report_write true
log "verification passed"
