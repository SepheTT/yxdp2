#!/usr/bin/env bash
# Verify a hospital offline deployment after install + runtime seed import.
#
# Writes a machine-readable receipt (offline-verify-report/v1) to
# <delivery-dir>/reports/ (override with --report-dir) on success AND failure,
# and best-effort publishes it to ${STORAGE_HOST_PATH}/offline-reports/.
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

Checks services, DB-published skills, active external API exposures, and
optionally /api/v1/external/skills when EXTERNAL_API_TOKEN is present.
A JSON receipt is written to ./reports (success and failure).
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

CHECK_NAMES=()
CHECK_STATUSES=()
CHECK_DETAILS=()
DB_SUMMARY_FILE=""

cleanup() {
  rm -f ${DB_SUMMARY_FILE:+"$DB_SUMMARY_FILE"} 2>/dev/null || true
  return 0
}
trap cleanup EXIT

# Record a check result. status: pass | fail | skipped.
# Details must be single-line and must NEVER contain token/key/password
# material (the EXTERNAL_API_TOKEN value itself is never recorded).
verify_check() {
  local detail="${3:-}"
  CHECK_NAMES+=("$1")
  CHECK_STATUSES+=("$2")
  CHECK_DETAILS+=("${detail//$'\n'/ }")
}

# Script-specific report fields: check list + DB summary (skills/exposures
# rows; contains statuses and ids only, no secrets).
offline_report_build_extra() {
  OV_BASE_URL="$BASE_URL" \
  OV_CHECK_NAMES="$(offline_joined ${CHECK_NAMES[@]+"${CHECK_NAMES[@]}"})" \
  OV_CHECK_STATUSES="$(offline_joined ${CHECK_STATUSES[@]+"${CHECK_STATUSES[@]}"})" \
  OV_CHECK_DETAILS="$(offline_joined ${CHECK_DETAILS[@]+"${CHECK_DETAILS[@]}"})" \
  OV_DB_SUMMARY_FILE="$DB_SUMMARY_FILE" \
  python3 - <<'PY'
import json
import os


# NOTE: $(offline_joined ...) strips the trailing newline(s), so we cannot
# rely on a terminator after the last item. Names/statuses are never empty
# strings; details MAY be empty (and trailing empty details are eaten by the
# newline stripping), so pad details to the names length to keep alignment.
def items(name: str):
    raw = os.environ.get(name, "")
    return raw.split("\n") if raw else []


names = [n for n in items("OV_CHECK_NAMES") if n]
statuses = [s for s in items("OV_CHECK_STATUSES") if s]
details = items("OV_CHECK_DETAILS")
details += [""] * (len(names) - len(details))
checks = [
    {"name": n, "status": s, "detail": d}
    for n, s, d in zip(names, statuses, details)
]

db_summary = None
path = os.environ.get("OV_DB_SUMMARY_FILE", "")
if path and os.path.isfile(path):
    try:
        db_summary = json.loads(open(path, encoding="utf-8").read())
    except Exception:
        db_summary = {"raw_output_unparsed": True}

print(json.dumps({
    "base_url": os.environ.get("OV_BASE_URL", ""),
    "checks": checks,
    "db_summary": db_summary,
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

report_stage "preflight"
require_cmd docker
require_cmd curl
require_cmd python3

[[ -d "$DEPLOY_DIR" ]] || die "deploy dir not found: $DEPLOY_DIR"
[[ -f "$DEPLOY_DIR/docker-compose.prod.yml" ]] || die "missing docker-compose.prod.yml in $DEPLOY_DIR"
[[ -f "$DEPLOY_DIR/.env.production" ]] || die "missing .env.production in $DEPLOY_DIR"

# Keep the storage manifest copy in sync with the delivery dir (best-effort).
offline_manifest_sync_check

log "deploy status"
(
  cd "$DEPLOY_DIR"
  ./scripts/deploy.sh status || true
)

report_stage "check_health"
log "checking /health"
if curl -fsS "$BASE_URL/health" >/dev/null; then
  verify_check "health" "pass" "$BASE_URL/health"
else
  verify_check "health" "fail" "$BASE_URL/health unreachable"
  die "health check failed: $BASE_URL/health"
fi

report_stage "check_backend_container"
backend_container="$(compose ps -q backend 2>/dev/null || true)"
if [[ -z "$backend_container" ]]; then
  verify_check "backend_container" "fail" "backend container is not running"
  die "backend container is not running"
fi
verify_check "backend_container" "pass" ""

report_stage "check_db_skills_exposures"
log "checking published skills and external exposures in database"
DB_SUMMARY_FILE="$(mktemp)"
db_errors_file="$(mktemp)"
db_check_ok=true
docker exec -e PYTHONPATH=/app "$backend_container" python - >"$DB_SUMMARY_FILE" 2>"$db_errors_file" <<'PY' || db_check_ok=false
from __future__ import annotations

import json
import os
import sys

import psycopg
from psycopg.rows import dict_row

expected = {
    "chart_qc_0519": "chart_qc_0519.v1",
    "chart_qc_0603": "chart_qc_0603.v1",
}
errors: list[str] = []
summary: dict[str, object] = {"skills": {}, "exposures": []}

with psycopg.connect(os.environ["PG_DSN"], row_factory=dict_row) as conn:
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
        (list(expected.keys()),),
    ).fetchall()
    by_code: dict[str, dict] = {}
    for row in skill_rows:
        by_code.setdefault(str(row["skill_code"]), dict(row))

    for code in expected:
        row = by_code.get(code)
        if not row:
            errors.append(f"missing published skill: {code}")
            continue
        summary["skills"][code] = row
        if row.get("skill_status") != "published":
            errors.append(f"{code} skill_status={row.get('skill_status')}")
        if int(row.get("is_published") or 0) != 1:
            errors.append(f"{code} is_published is not 1")
        if row.get("runtime_status") not in (None, "", "ready"):
            errors.append(f"{code} runtime_status={row.get('runtime_status')}")
        if row.get("bundle_status") not in (None, "", "ready"):
            errors.append(f"{code} bundle_status={row.get('bundle_status')}")
        if not row.get("external_interface_materialized"):
            errors.append(f"{code} external interface is not materialized")

    exposure_rows = conn.execute(
        """
        SELECT e.exposure_id, e.tenant_id, t.tenant_name, e.external_skill_id,
               e.skill_id, e.skill_version_id, e.status, e.adapter_kind
          FROM external_skill_exposures e
          LEFT JOIN external_tenants t ON t.tenant_id = e.tenant_id
         WHERE e.external_skill_id = ANY(%s)
         ORDER BY e.external_skill_id, t.tenant_name NULLS LAST
        """,
        (list(expected.values()),),
    ).fetchall()
    summary["exposures"] = [dict(row) for row in exposure_rows]
    active = {str(row["external_skill_id"]): dict(row) for row in exposure_rows if row.get("status") == "active"}
    for external_skill_id in expected.values():
        if external_skill_id not in active:
            errors.append(f"missing active external exposure: {external_skill_id}")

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
  verify_check "db_skills_exposures" "fail" "see blockers"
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
  die "database skill/exposure verification failed"
fi

report_stage "check_external_api_token"
token="${EXTERNAL_API_TOKEN:-$(read_env_value EXTERNAL_API_TOKEN "$HOSPITAL_ENV")}"
if [[ -n "$token" ]]; then
  log "checking /api/v1/external/skills with EXTERNAL_API_TOKEN"
  tmp="$(mktemp)"
  if ! curl -fsS "$BASE_URL/api/v1/external/skills" \
    -H "Authorization: Bearer $token" >"$tmp"; then
    rm -f "$tmp"
    verify_check "external_api_token" "fail" "GET /api/v1/external/skills failed with EXTERNAL_API_TOKEN"
    die "external API check failed: GET $BASE_URL/api/v1/external/skills"
  fi
  if python3 - "$tmp" <<'PY'
import json, sys
payload = json.load(open(sys.argv[1], encoding="utf-8"))
text = json.dumps(payload, ensure_ascii=False)
missing = [item for item in ("chart_qc_0519.v1", "chart_qc_0603.v1") if item not in text]
if missing:
    print(f"[offline-verify][error] external skills missing from API response: {missing}", file=sys.stderr)
    raise SystemExit(1)
print("[offline-verify] external API skill list contains chart_qc_0519.v1 and chart_qc_0603.v1")
PY
  then
    verify_check "external_api_token" "pass" "external skill list contains chart_qc_0519.v1 and chart_qc_0603.v1"
    rm -f "$tmp"
  else
    rm -f "$tmp"
    verify_check "external_api_token" "fail" "expected external skills missing from API response"
    die "external API skill list is missing expected entries"
  fi
else
  log "EXTERNAL_API_TOKEN not set; skipped caller-token API check"
  verify_check "external_api_token" "skipped" "EXTERNAL_API_TOKEN not set"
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
    verify_check "ocr_adapter_ready" "fail" "OCR_BACKEND=mineru_selfhost but MINERU_SELFHOST_API_BASE missing"
    die "OCR_BACKEND=mineru_selfhost 但 .env.production 缺 MINERU_SELFHOST_API_BASE"
  fi
  if compose exec -T ocr-adapter python -c \
    "import json,urllib.request as u; d=json.load(u.urlopen('http://127.0.0.1:8090/ready')); assert d.get('backend')=='mineru_selfhost', d; print('ocr-adapter ready:', d['backend'])"
  then
    verify_check "ocr_adapter_ready" "pass" "ocr-adapter /ready backend=mineru_selfhost"
  else
    verify_check "ocr_adapter_ready" "fail" "ocr-adapter /ready backend != mineru_selfhost"
    die "ocr-adapter /ready backend != mineru_selfhost（容器内查）"
  fi
else
  verify_check "ocr_adapter_ready" "skipped" "OCR_BACKEND=${ocr_backend:-unset} (in-container /ready check only for mineru_selfhost)"
fi

offline_report_write true
log "verification passed"
