#!/usr/bin/env bash
# Verify a hospital offline deployment after install + runtime seed import.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DELIVERY_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/medai}"
HOSPITAL_ENV="${HOSPITAL_ENV:-$DELIVERY_DIR/hospital.env}"
BASE_URL="${BASE_URL:-http://127.0.0.1}"

log() { printf '[offline-verify] %s\n' "$*" >&2; }
die() { printf '[offline-verify][error] %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage:
  ./verify.sh [--deploy-dir DIR] [--env PATH] [--base-url URL]

Checks services, DB-published skills, active external API exposures, and
optionally /api/v1/external/skills when EXTERNAL_API_TOKEN is present.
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
    -h|--help)
      usage; exit 0 ;;
    *)
      die "unknown argument: $1" ;;
  esac
done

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

require_cmd docker
require_cmd curl
require_cmd python3

[[ -d "$DEPLOY_DIR" ]] || die "deploy dir not found: $DEPLOY_DIR"
[[ -f "$DEPLOY_DIR/docker-compose.prod.yml" ]] || die "missing docker-compose.prod.yml in $DEPLOY_DIR"
[[ -f "$DEPLOY_DIR/.env.production" ]] || die "missing .env.production in $DEPLOY_DIR"

log "deploy status"
(
  cd "$DEPLOY_DIR"
  ./scripts/deploy.sh status || true
)

log "checking /health"
curl -fsS "$BASE_URL/health" >/dev/null

backend_container="$(compose ps -q backend 2>/dev/null || true)"
[[ -n "$backend_container" ]] || die "backend container is not running"

log "checking published skills and external exposures in database"
docker exec -e PYTHONPATH=/app "$backend_container" python - <<'PY'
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

token="${EXTERNAL_API_TOKEN:-$(read_env_value EXTERNAL_API_TOKEN "$HOSPITAL_ENV")}"
if [[ -n "$token" ]]; then
  log "checking /api/v1/external/skills with EXTERNAL_API_TOKEN"
  tmp="$(mktemp)"
  curl -fsS "$BASE_URL/api/v1/external/skills" \
    -H "Authorization: Bearer $token" >"$tmp"
  python3 - "$tmp" <<'PY'
import json, sys
payload = json.load(open(sys.argv[1], encoding="utf-8"))
text = json.dumps(payload, ensure_ascii=False)
missing = [item for item in ("chart_qc_0519.v1", "chart_qc_0603.v1") if item not in text]
if missing:
    print(f"[offline-verify][error] external skills missing from API response: {missing}", file=sys.stderr)
    raise SystemExit(1)
print("[offline-verify] external API skill list contains chart_qc_0519.v1 and chart_qc_0603.v1")
PY
  rm -f "$tmp"
else
  log "EXTERNAL_API_TOKEN not set; skipped caller-token API check"
fi

# --- OCR backend self-check ---
# verify 脚本不 source env（用 read_env_value 读真实 .env.production）；ocr-adapter 是
# expose 非 host port，宿主机 curl 不通，须 compose exec 在容器内查 /ready。
ocr_backend="$(read_env_value OCR_BACKEND "$DEPLOY_DIR/.env.production")"
if [[ "$ocr_backend" == "mineru_selfhost" ]]; then
  log "checking ocr-adapter /ready reports mineru_selfhost (in-container)"
  base="$(read_env_value MINERU_SELFHOST_API_BASE "$DEPLOY_DIR/.env.production")"
  [[ -n "$base" ]] || die "OCR_BACKEND=mineru_selfhost 但 .env.production 缺 MINERU_SELFHOST_API_BASE"
  compose exec -T ocr-adapter python -c \
    "import json,urllib.request as u; d=json.load(u.urlopen('http://127.0.0.1:8090/ready')); assert d.get('backend')=='mineru_selfhost', d; print('ocr-adapter ready:', d['backend'])" \
    || die "ocr-adapter /ready backend != mineru_selfhost（容器内查）"
fi

log "verification passed"
