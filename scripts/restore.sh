#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT_DIR/docker-compose.prod.yml"
ENV_FILE="$ROOT_DIR/.env.production"
STATE_DIR="$ROOT_DIR/.deploy"
BACKUP_TRACK_FILE="$STATE_DIR/last_backup_path.txt"

# shellcheck source=lib/agent-runtime-production.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/agent-runtime-production.sh"
# shellcheck source=lib/backup-restore-compose.sh
source "$ROOT_DIR/scripts/lib/backup-restore-compose.sh"

RESTORE_DIR=""
USE_LATEST=false
CONTENT_RESTORE_HANDOFF=""

log() {
  printf '[restore] %s\n' "$*"
}

warn() {
  printf '[restore][warn] %s\n' "$*" >&2
}

die() {
  printf '[restore][error] %s\n' "$*" >&2
  exit 1
}

env_true() {
  case "${1:-}" in
    1|true|TRUE|True|yes|YES|on|ON) return 0 ;;
    *) return 1 ;;
  esac
}

load_env() {
  [[ -f "$ENV_FILE" ]] || die "未找到 $ENV_FILE"
  set -a
  # shellcheck disable=SC1090
  source "$ENV_FILE"
  set +a

  configure_agent_runtime_compose_profile
  local agent_runtime_env_status=0
  validate_agent_runtime_production_env || agent_runtime_env_status=$?
  [[ "$agent_runtime_env_status" == "0" ]] \
    || die "Agent Runtime 生产配置校验失败（code=$agent_runtime_env_status）"

  export STORAGE_HOST_PATH="${STORAGE_HOST_PATH:-/var/yxdp2/storage}"
  if [[ -z "${SANDBOX_HOST_STORAGE_ROOT:-}" ]]; then
    export SANDBOX_HOST_STORAGE_ROOT="$STORAGE_HOST_PATH"
  fi
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || die "缺少必需命令: $1"
}

ensure_prereqs() {
  require_command docker
  require_command python3
  require_command tar
  require_command gunzip
  require_command curl
  docker compose version >/dev/null 2>&1 || die "需要 Docker Compose V2"
}

buildable_services() {
  local services=(backend frontend worker document-distillation-worker kb-worker external-worker)
  if agent_runtime_enabled; then
    services+=(agent-runtime)
  fi
  if env_true "${FEATURE_SCHEDULER:-false}"; then
    services+=(scheduler scheduled-worker)
  fi
  if env_true "${FEATURE_MCP:-false}"; then
    services+=(hmac-proxy nanobot)
  fi
  if env_true "${ENABLE_SANDBOX_BUILD_WORKER:-false}"; then
    services+=(sandbox-build-worker)
  fi
  printf '%s\n' "${services[@]}"
}

runtime_services() {
  local services=(frontend worker document-distillation-worker kb-worker external-worker)
  local record_service
  while IFS= read -r record_service; do
    [[ -n "$record_service" ]] && services+=("$record_service")
  done < <(record_worker_services)
  if env_true "${FEATURE_SCHEDULER:-false}"; then
    services+=(scheduler scheduled-worker)
  fi
  if env_true "${FEATURE_MCP:-false}"; then
    services+=(hmac-proxy nanobot)
  fi
  if env_true "${ENABLE_SANDBOX_BUILD_WORKER:-false}"; then
    services+=(sandbox-build-worker)
  fi
  printf '%s\n' "${services[@]}"
}

image_ref_for_service() {
  local service="$1"
  local tag="$2"
  case "$service" in
    backend) printf 'medai-backend:%s\n' "$tag" ;;
    agent-runtime) printf 'medai-agent-runtime:%s\n' "$tag" ;;
    frontend) printf 'medai-frontend:%s\n' "$tag" ;;
    worker|document-distillation-worker) printf 'medai-worker:%s\n' "$tag" ;;
    kb-worker) printf 'medai-kb-worker:%s\n' "$tag" ;;
    external-worker) printf 'medai-external-worker:%s\n' "$tag" ;;
    scheduler) printf 'medai-scheduler:%s\n' "$tag" ;;
    scheduled-worker) printf 'medai-scheduled-worker:%s\n' "$tag" ;;
    sandbox-build-worker) printf 'medai-sandbox-build-worker:%s\n' "$tag" ;;
    hmac-proxy) printf 'medai-hmac-proxy:%s\n' "$tag" ;;
    nanobot) printf 'medai-nanobot:%s\n' "$tag" ;;
    *) die "未知服务镜像映射: $service" ;;
  esac
}

images_exist_for_tag() {
  local tag="$1"
  local service ref
  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    ref="$(image_ref_for_service "$service" "$tag")"
    if ! docker image inspect "$ref" >/dev/null 2>&1; then
      return 1
    fi
  done < <(buildable_services)
}

wait_for_service_state() {
  local service="$1"
  local timeout="${2:-180}"
  local started_at="$SECONDS"
  local container_id status

  while (( SECONDS - started_at < timeout )); do
    container_id="$(compose ps -q "$service" 2>/dev/null || true)"
    if [[ -n "$container_id" ]]; then
      status="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$container_id" 2>/dev/null || true)"
      case "$status" in
        healthy|running) return 0 ;;
        unhealthy|exited|dead) warn "服务 $service 当前状态: $status" ;;
      esac
    fi
    sleep 2
  done

  die "等待服务 $service 就绪超时"
}

wait_for_backend_http() {
  local timeout="${1:-180}"
  local started_at="$SECONDS"
  while (( SECONDS - started_at < timeout )); do
    if compose exec -T backend python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)" >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  die "backend /health 检查超时"
}

resolve_backup_dir() {
  if [[ "$USE_LATEST" == "true" ]]; then
    if [[ -f "$BACKUP_TRACK_FILE" ]]; then
      RESTORE_DIR="$(cat "$BACKUP_TRACK_FILE")"
    else
      RESTORE_DIR="$(find "$ROOT_DIR/backups" -mindepth 1 -maxdepth 1 -type d | sort | tail -n 1)"
    fi
  fi

  [[ -n "$RESTORE_DIR" ]] || die "请提供备份目录，或使用 --latest"
  [[ -d "$RESTORE_DIR" ]] || die "备份目录不存在: $RESTORE_DIR"
  [[ -f "$RESTORE_DIR/postgres.sql.gz" ]] || die "备份目录缺少 postgres.sql.gz"
}

detect_image_tag_from_manifest() {
  if [[ -n "${IMAGE_TAG:-}" ]]; then
    return 0
  fi

  local manifest_sha
  manifest_sha="$(python3 - "$RESTORE_DIR/manifest.json" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
if not path.exists():
    print("")
else:
    payload = json.loads(path.read_text(encoding="utf-8"))
    print(payload.get("git_sha", ""))
PY
)"
  if [[ -n "$manifest_sha" ]] && images_exist_for_tag "$manifest_sha"; then
    export IMAGE_TAG="$manifest_sha"
    log "根据 manifest 选择镜像标签: $IMAGE_TAG"
  else
    export IMAGE_TAG=latest
    warn "未找到 manifest 对应镜像，回退到 latest"
  fi
}

parse_args() {
  while (($# > 0)); do
    case "$1" in
      --latest)
        USE_LATEST=true
        ;;
      --content-restore-handoff)
        shift
        [[ $# -gt 0 ]] || die "--content-restore-handoff 需要 JSON 文件路径"
        CONTENT_RESTORE_HANDOFF="$1"
        ;;
      *)
        if [[ -z "$RESTORE_DIR" ]]; then
          RESTORE_DIR="$1"
        else
          die "未知参数: $1"
        fi
        ;;
    esac
    shift
  done
}

write_content_restore_result() {
  local mode="${1:-write}"
  [[ -n "$CONTENT_RESTORE_HANDOFF" ]] || return 0
  [[ -f "$CONTENT_RESTORE_HANDOFF" ]] || die "内容恢复交接文件不存在: $CONTENT_RESTORE_HANDOFF"
  [[ -f "$RESTORE_DIR/backup-receipt.json" ]] || die "备份目录缺少 backup-receipt.json"

  python3 - "$RESTORE_DIR" "$CONTENT_RESTORE_HANDOFF" "$mode" <<'PY'
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

backup_dir = Path(sys.argv[1]).resolve(strict=True)
handoff = json.loads(Path(sys.argv[2]).resolve(strict=True).read_text(encoding="utf-8"))
backup = json.loads((backup_dir / "backup-receipt.json").read_text(encoding="utf-8"))
mode = sys.argv[3]


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value):
    return "sha256:" + hashlib.sha256(value).hexdigest()


handoff_body = dict(handoff)
handoff_hash = handoff_body.pop("handoff_hash", None)
if handoff.get("schema_version") != "yxdp2_content_restore_handoff/v1" or handoff_hash != digest(canonical(handoff_body)):
    raise SystemExit("content restore handoff is invalid")
backup_body = dict(backup)
backup_hash = backup_body.pop("receipt_hash", None)
if backup.get("schema_version") != "yxdp2_content_backup_receipt/v1" or backup_hash != digest(canonical(backup_body)):
    raise SystemExit("content backup receipt is invalid")
manifest_hash = digest((backup_dir / "manifest.json").read_bytes())
if not all((
    backup.get("status") == "verified",
    backup.get("backup_id") == backup_dir.name,
    backup.get("backup_id") == handoff.get("to_backup_id"),
    backup.get("manifest_hash") == manifest_hash,
    backup.get("manifest_hash") == handoff.get("backup_manifest_hash"),
    backup.get("target_environment_key") == handoff.get("target_environment_key"),
)):
    raise SystemExit("content restore evidence does not match the selected backup")
if mode == "preflight":
    raise SystemExit(0)
result = {
    "schema_version": "yxdp2_restore_result/v1",
    "status": "success",
    "backup_id": backup.get("backup_id"),
    "target_environment_key": backup.get("target_environment_key"),
    "handoff_hash": handoff_hash,
    "backup_manifest_hash": manifest_hash,
    "completed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
}
result["restore_result_hash"] = digest(canonical(result))
target = backup_dir / "restore-result.json"
target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(target)
PY
}

clear_storage_paths() {
  # 完整 storage 备份必须替换全部子项（含新 namespace 和隐藏文件），保留挂载根目录。
  local storage_path
  storage_path="$(python3 - "${STORAGE_HOST_PATH:-}" "$ROOT_DIR" "$RESTORE_DIR" <<'PY_STORAGE'
from pathlib import Path
import sys

storage = Path(sys.argv[1]).resolve()
anchors = [Path(value).resolve() for value in sys.argv[2:]]
if not sys.argv[1] or storage == Path(storage.anchor) or any(
    storage == anchor or storage in anchor.parents for anchor in anchors
):
    raise SystemExit("unsafe storage restore path")
print(storage)
PY_STORAGE
)" || die "拒绝清理不安全的 storage 路径"
  mkdir -p "$storage_path"
  find "$storage_path" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
}

clear_qdrant_runtime() {
  find "$ROOT_DIR/infra/qdrant" -mindepth 1 -maxdepth 1 ! -name 'README.md' -exec rm -rf {} +
}

restore_postgres() {
  log "恢复 PostgreSQL"
  compose exec -T -e PGPASSWORD="$POSTGRES_PASSWORD" postgres \
    psql -h 127.0.0.1 -U postgres -d postgres -v ON_ERROR_STOP=1 \
    -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'pharmacy_review' AND pid <> pg_backend_pid();" >/dev/null
  compose exec -T -e PGPASSWORD="$POSTGRES_PASSWORD" postgres \
    psql -h 127.0.0.1 -U postgres -d postgres -v ON_ERROR_STOP=1 \
    -c "DROP DATABASE IF EXISTS pharmacy_review;" >/dev/null
  compose exec -T -e PGPASSWORD="$POSTGRES_PASSWORD" postgres \
    psql -h 127.0.0.1 -U postgres -d postgres -v ON_ERROR_STOP=1 \
    -c "CREATE DATABASE pharmacy_review;" >/dev/null
  agent_runtime_bootstrap_role_only
  gunzip -c "$RESTORE_DIR/postgres.sql.gz" | \
    compose exec -T -e PGPASSWORD="$POSTGRES_PASSWORD" postgres \
      psql -h 127.0.0.1 -U postgres -d pharmacy_review -v ON_ERROR_STOP=1 >/dev/null
  agent_runtime_verify_restored_schema
}

restore_qdrant() {
  local snapshot_dir="$RESTORE_DIR/qdrant-snapshots"
  [[ -d "$snapshot_dir" ]] || return 0

  log "恢复 Qdrant snapshots"
  compose run --rm --no-deps -T \
    --volume "$RESTORE_DIR:/restore:ro" \
    backend python - <<'PY'
import http.client
import json
import os
import urllib.parse
from pathlib import Path

restore_root = Path("/restore/qdrant-snapshots")
manifest_path = restore_root / "manifest.json"
base = urllib.parse.urlparse(os.environ.get("QDRANT_URL", "http://qdrant:6333"))
api_key = os.environ.get("QDRANT_API_KEY", "").strip()
base_path = base.path.rstrip("/")


def iter_items():
    if manifest_path.exists():
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        for collection, meta in payload.items():
            rel_path = meta.get("relative_path")
            if not rel_path:
                continue
            yield collection, restore_root / rel_path, meta.get("checksum")
        return

    for collection_dir in sorted(p for p in restore_root.iterdir() if p.is_dir()):
        files = sorted(p for p in collection_dir.iterdir() if p.is_file())
        if files:
            yield collection_dir.name, files[-1], None


for collection, file_path, checksum in iter_items():
    boundary = "----MedAIRestoreBoundary"
    preamble = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="snapshot"; filename="{file_path.name}"\r\n'
        "Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8")
    epilogue = f"\r\n--{boundary}--\r\n".encode("utf-8")
    content_length = len(preamble) + file_path.stat().st_size + len(epilogue)
    query = "wait=true&priority=snapshot"
    if checksum:
        query += "&checksum=" + urllib.parse.quote(str(checksum), safe="")

    request_path = (
        f"{base_path}/collections/{urllib.parse.quote(collection, safe='')}/snapshots/upload?{query}"
        if base_path else
        f"/collections/{urllib.parse.quote(collection, safe='')}/snapshots/upload?{query}"
    )

    conn = http.client.HTTPConnection(base.hostname or "qdrant", base.port or 80, timeout=600)
    conn.putrequest("POST", request_path)
    conn.putheader("Content-Type", f"multipart/form-data; boundary={boundary}")
    conn.putheader("Content-Length", str(content_length))
    if api_key:
        conn.putheader("api-key", api_key)
    conn.endheaders()
    conn.send(preamble)
    with file_path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            conn.send(chunk)
    conn.send(epilogue)
    response = conn.getresponse()
    payload = response.read().decode("utf-8", errors="replace")
    if response.status >= 300:
        raise RuntimeError(f"restore failed for {collection}: {response.status} {payload}")
    conn.close()
PY
}

start_application_layer() {
  compose up -d backend
  wait_for_service_state backend 180
  wait_for_backend_http 180

  if agent_runtime_enabled; then
    compose up -d --force-recreate agent-runtime
    wait_for_service_state agent-runtime 180
    verify_agent_runtime_container_contract || die "Agent Runtime 容器 env/secret 契约验证失败"
    verify_agent_runtime_topology || die "Agent Runtime shared-netns/readiness 验证失败"
  fi

  local services=()
  local service
  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    services+=("$service")
  done < <(runtime_services)

  if ((${#services[@]} > 0)); then
    compose up -d "${services[@]}"
  fi
  compose up -d nginx
}

wait_for_public_health() {
  local base_url="$1"
  local deadline=$((SECONDS + 120))
  while ((SECONDS < deadline)); do
    if curl -fsS --connect-timeout 2 --max-time 5 "$base_url/health" >/dev/null 2>&1; then
      return 0
    fi
    sleep 2
  done
  die "nginx /health 就绪检查超时（120 秒）"
}

run_acceptance_gates() {
  local base_url="http://127.0.0.1"
  local username="${INITIAL_ADMIN_USERNAME:-admin}"
  local password="${INITIAL_ADMIN_PASSWORD:-}"
  local login_payload login_output

  wait_for_public_health "$base_url"
  if agent_runtime_enabled; then
    verify_agent_runtime_container_contract || die "Agent Runtime 容器 env/secret 契约验证失败"
    verify_agent_runtime_topology || die "Agent Runtime shared-netns/readiness 验证失败"
  fi
  curl -fsS "$base_url/api/v1/features" >/dev/null

  login_payload="$(python3 - "$username" "$password" <<'PY'
import json
import sys
print(json.dumps({"username": sys.argv[1], "password": sys.argv[2]}))
PY
)"
  login_output="$(mktemp)"
  curl -fsS \
    -H 'Content-Type: application/json' \
    -d "$login_payload" \
    "$base_url/api/v1/auth/login" >"$login_output"
  python3 - "$login_output" <<'PY'
import json
import sys
payload = json.load(open(sys.argv[1], encoding="utf-8"))
if not payload.get("success") or not payload.get("data", {}).get("token"):
    raise SystemExit(1)
PY
  rm -f "$login_output"

  curl -fsS "$base_url/" >/dev/null
  docker image inspect skill-runtime:latest >/dev/null
}

main() {
  parse_args "$@"
  ensure_prereqs
  load_env
  resolve_backup_dir
  detect_image_tag_from_manifest
  write_content_restore_result preflight

  log "停止全部服务"
  compose down --remove-orphans

  if [[ -f "$RESTORE_DIR/redis.rdb" ]]; then
    mkdir -p "$ROOT_DIR/infra/redis"
    # appendonly=yes 不会加载独立 RDB。用 Redis 原生 legacy-AOF/RDB-preamble
    # 兼容路径载入备份；启动时 Redis 自行迁移为 multipart AOF，保持 appendonly=yes。
    rm -rf "$ROOT_DIR/infra/redis/appendonlydir" "$ROOT_DIR/infra/redis/appendonly.aof"
    cp "$RESTORE_DIR/redis.rdb" "$ROOT_DIR/infra/redis/dump.rdb"
    cp "$RESTORE_DIR/redis.rdb" "$ROOT_DIR/infra/redis/appendonly.aof"
  fi

  if [[ -f "$RESTORE_DIR/storage.tar.gz" ]]; then
    log "恢复 storage/ (-> $STORAGE_HOST_PATH)"
    # 先确认备份包能完整读出，再清空现有 storage；损坏的包不能先删后失败。
    tar -tzf "$RESTORE_DIR/storage.tar.gz" >/dev/null || die "storage.tar.gz 无法完整读出，未清理现有 storage"
    clear_storage_paths
    # 兼容两种 tar 格式：
    #   - 老格式：tar 内 ./storage/uploads/...（来自 4-18 之前的 backup.sh）
    #   - 新格式：tar 内 ./<basename($STORAGE_HOST_PATH)>/uploads/...
    # --strip-components=1 一律抹掉首层，把内容直接落进 $STORAGE_HOST_PATH
    tar -xzf "$RESTORE_DIR/storage.tar.gz" --strip-components=1 -C "$STORAGE_HOST_PATH"
  fi

  clear_qdrant_runtime

  log "启动基础服务"
  compose up -d postgres redis qdrant
  wait_for_service_state postgres 180
  wait_for_service_state redis 180
  wait_for_service_state qdrant 180

  restore_postgres
  restore_qdrant
  start_application_layer
  run_acceptance_gates

  printf '%s\n' "$RESTORE_DIR" >"$BACKUP_TRACK_FILE"
  write_content_restore_result
  log "恢复完成: $RESTORE_DIR"
}

main "$@"
