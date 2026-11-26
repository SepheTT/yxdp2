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

DB_ONLY=false
RETENTION=7
APP_STOPPED=0
CONTENT_STATE_RECEIPT=""

log() {
  printf '[backup] %s\n' "$*"
}

warn() {
  printf '[backup][warn] %s\n' "$*" >&2
}

die() {
  printf '[backup][error] %s\n' "$*" >&2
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

  export IMAGE_TAG="${IMAGE_TAG:-latest}"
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
  require_command gzip
  require_command tar
  docker compose version >/dev/null 2>&1 || die "需要 Docker Compose V2"
}

ensure_directories() {
  # storage/* 由具名卷 storage_data → STORAGE_HOST_PATH 承载，不再创建在 repo 树下
  mkdir -p \
    "$ROOT_DIR/backups" \
    "$ROOT_DIR/infra/postgres" \
    "$ROOT_DIR/infra/redis" \
    "$ROOT_DIR/infra/qdrant" \
    "$STATE_DIR"
}

application_layer_services() {
  local services=(backend frontend worker document-distillation-worker kb-worker external-worker nginx)
  local record_service
  while IFS= read -r record_service; do
    [[ -n "$record_service" ]] && services+=("$record_service")
  done < <(record_worker_services)
  if agent_runtime_enabled; then
    services+=(agent-runtime)
  fi
  if env_true "${FEATURE_SCHEDULER:-false}"; then
    services+=(scheduler scheduled-worker)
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
  if env_true "${ENABLE_SANDBOX_BUILD_WORKER:-false}"; then
    services+=(sandbox-build-worker)
  fi
  printf '%s\n' "${services[@]}"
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

stop_application_layer() {
  local services=()
  local service
  while IFS= read -r service; do
    [[ -n "$service" ]] || continue
    services+=("$service")
  done < <(application_layer_services)

  log "停止应用层写入"
  compose stop "${services[@]}" >/dev/null 2>&1 || true
  APP_STOPPED=1
}

start_application_layer() {
  log "恢复应用层服务"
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
  APP_STOPPED=0
}

cleanup_on_exit() {
  if (( APP_STOPPED == 1 )); then
    warn "备份过程中断，尝试恢复应用层服务"
    start_application_layer || true
  fi
}

backup_qdrant() {
  local target_dir="$1"
  mkdir -p "$target_dir"

  log "创建 Qdrant snapshots"
  compose run --rm --no-deps -T \
    --volume "$target_dir:/backup" \
    backend python - <<'PY'
import hashlib
import json
import os
import shutil
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from urllib.error import HTTPError

backup_root = Path("/backup")
backup_root.mkdir(parents=True, exist_ok=True)
base = os.environ.get("QDRANT_URL", "http://qdrant:6333").rstrip("/")
api_key = os.environ.get("QDRANT_API_KEY", "").strip()


def open_json(path: str, method: str = "GET") -> dict:
    req = urllib.request.Request(base + path, method=method)
    if api_key:
        req.add_header("api-key", api_key)
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.load(resp)


def collection_exists(name: str) -> bool:
    quoted = urllib.parse.quote(name, safe="")
    try:
        open_json(f"/collections/{quoted}")
        return True
    except HTTPError as exc:
        if exc.code == 404:
            return False
        raise


payload = open_json("/collections")
collections = [item["name"] for item in payload.get("result", {}).get("collections", []) if item.get("name")]
if not collections:
    fallback = os.environ.get("QDRANT_COLLECTION", "").strip()
    if fallback and collection_exists(fallback):
        collections = [fallback]

if not collections:
    print("No Qdrant collections found; skipping snapshot backup.", file=sys.stderr)
    # Record an EXPLICIT skip marker so backup verification can distinguish a
    # legitimate empty-Qdrant deployment from a failed/missing Qdrant backup.
    (backup_root / "SKIPPED").write_text("no_collections\n", encoding="utf-8")
    raise SystemExit(0)

manifest: dict[str, dict[str, str | None]] = {}
for collection in collections:
    quoted_collection = urllib.parse.quote(collection, safe="")
    try:
        snapshot_resp = open_json(f"/collections/{quoted_collection}/snapshots?wait=true", method="POST")
    except HTTPError as exc:
        if exc.code == 404:
            print(f"Qdrant collection {collection!r} has no snapshot endpoint or no longer exists; skipping.", file=sys.stderr)
            continue
        raise
    snapshot_meta = snapshot_resp.get("result") or {}
    snapshot_name = snapshot_meta.get("name")
    if not snapshot_name:
        raise RuntimeError(f"snapshot creation failed for collection {collection}: {snapshot_resp}")

    snapshot_path = f"/collections/{quoted_collection}/snapshots/{urllib.parse.quote(snapshot_name, safe='')}"
    try:
        target_dir = backup_root / collection
        target_dir.mkdir(parents=True, exist_ok=True)
        target_path = target_dir / snapshot_name

        req = urllib.request.Request(base + snapshot_path, method="GET")
        if api_key:
            req.add_header("api-key", api_key)
        with urllib.request.urlopen(req, timeout=600) as resp, target_path.open("wb") as fh:
            shutil.copyfileobj(resp, fh)

        expected_size = snapshot_meta.get("size")
        expected_checksum = snapshot_meta.get("checksum")
        if expected_size is not None:
            actual_size = target_path.stat().st_size
            if actual_size != expected_size:
                raise RuntimeError(f"Qdrant snapshot {collection!r}/{snapshot_name!r} size mismatch: "
                                   f"expected {expected_size}, got {actual_size}")
        elif expected_checksum:
            with target_path.open("rb") as fh:
                actual_checksum = hashlib.file_digest(fh, "sha256").hexdigest()
            if actual_checksum != expected_checksum:
                raise RuntimeError(f"Qdrant snapshot {collection!r}/{snapshot_name!r} checksum mismatch")
    finally:
        try:
            open_json(f"{snapshot_path}?wait=true", method="DELETE")
        except Exception as exc:
            print(f"Warning: failed to delete Qdrant snapshot {collection!r}/{snapshot_name!r}: {exc}", file=sys.stderr)

    manifest[collection] = {
        "snapshot_name": snapshot_name,
        "relative_path": str(target_path.relative_to(backup_root)),
        "checksum": snapshot_meta.get("checksum"),
    }

if not manifest:
    print("No Qdrant snapshots were created; skipping snapshot backup.", file=sys.stderr)
    (backup_root / "SKIPPED").write_text("no_snapshots_created\n", encoding="utf-8")
    raise SystemExit(0)

(backup_root / "manifest.json").write_text(
    json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
PY
  if ! find "$target_dir" -mindepth 1 -print -quit | grep -q .; then
    rmdir "$target_dir" 2>/dev/null || true
  fi
}

backup_redis() {
  local target_file="$1"
  log "生成 Redis RDB"
  compose exec -T redis sh -lc '
    before="$(redis-cli -a "$REDIS_PASSWORD" LASTSAVE)"
    redis-cli -a "$REDIS_PASSWORD" BGSAVE >/dev/null
    while [ "$(redis-cli -a "$REDIS_PASSWORD" LASTSAVE)" = "$before" ]; do
      sleep 1
    done
  '
  cp "$ROOT_DIR/infra/redis/dump.rdb" "$target_file"
}

write_manifest() {
  local backup_dir="$1"
  local qdrant_manifest=""
  local agent_runtime_policy_hash=""
  if agent_runtime_enabled; then
    agent_runtime_policy_hash="$(agent_runtime_role_policy_hash)"
  fi
  if [[ -f "$backup_dir/qdrant-snapshots/manifest.json" ]]; then
    qdrant_manifest="$backup_dir/qdrant-snapshots/manifest.json"
  fi

  python3 - "$backup_dir" "$qdrant_manifest" "$DB_ONLY" "${IMAGE_TAG:-latest}" "$agent_runtime_policy_hash" <<'PY'
import json
from datetime import datetime, timezone
from pathlib import Path
import sys

backup_dir = Path(sys.argv[1])
qdrant_manifest_path = Path(sys.argv[2]) if sys.argv[2] else None
db_only = sys.argv[3] == "true"
image_tag = sys.argv[4]
agent_runtime_role_policy_hash = sys.argv[5] or None

# Read SHA/branch from deployment release record (no git needed on production)
_release_file = backup_dir.parent.parent / ".deploy" / "current_release.json"
_sha = "unknown"
_branch = "unknown"
if _release_file.exists():
    try:
        _rel = json.loads(_release_file.read_text(encoding="utf-8"))
        _sha = _rel.get("sha", "unknown")
        _branch = _rel.get("branch", "unknown")
    except Exception:
        pass

# Qdrant: a real snapshot writes qdrant-snapshots/manifest.json; an empty-Qdrant
# deployment (no collections) writes qdrant-snapshots/SKIPPED with a reason. Keep
# files.qdrant null on skip and record the explicit reason so backup verification
# can accept it (a null with no reason still fails — that's an unexplained gap).
_qdrant_dir = backup_dir / "qdrant-snapshots"
_qdrant_inner = _qdrant_dir / "manifest.json"
_qdrant_skipped = _qdrant_dir / "SKIPPED"
qdrant_skipped_reason = None
if _qdrant_inner.exists():
    qdrant_files_value = "qdrant-snapshots"
elif _qdrant_skipped.exists():
    qdrant_files_value = None
    qdrant_skipped_reason = _qdrant_skipped.read_text(encoding="utf-8").strip() or "skipped"
elif _qdrant_dir.exists() and any(_qdrant_dir.iterdir()):
    qdrant_files_value = "qdrant-snapshots"
else:
    qdrant_files_value = None

payload = {
    "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "git_sha": _sha,
    "git_branch": _branch,
    "db_only": db_only,
    "image_tag": image_tag,
    "agent_runtime_role_policy_hash": agent_runtime_role_policy_hash,
    "qdrant_skipped_reason": qdrant_skipped_reason,
    "files": {
        "postgres": "postgres.sql.gz",
        "qdrant": qdrant_files_value,
        "redis": "redis.rdb" if (backup_dir / "redis.rdb").exists() else None,
        "storage": "storage.tar.gz" if (backup_dir / "storage.tar.gz").exists() else None,
    },
}
if _qdrant_inner.exists():
    payload["qdrant"] = json.loads(_qdrant_inner.read_text(encoding="utf-8"))

(backup_dir / "manifest.json").write_text(
    json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
PY

  if [[ -n "$CONTENT_STATE_RECEIPT" ]]; then
    python3 - "$backup_dir" "$CONTENT_STATE_RECEIPT" <<'PY'
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

backup_dir = Path(sys.argv[1]).resolve(strict=True)
state_path = Path(sys.argv[2]).resolve(strict=True)
manifest_path = backup_dir / "manifest.json"
state = json.loads(state_path.read_text(encoding="utf-8"))
if not isinstance(state, dict) or state.get("schema_version") != "yxdp2_content_receipt/v1":
    raise SystemExit("content state receipt schema is unsupported")
if state.get("receipt_kind") not in {"activated", "restored"}:
    raise SystemExit("content state receipt is not a target-state receipt")


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value):
    return "sha256:" + hashlib.sha256(value).hexdigest()


state_without_hash = dict(state)
declared_state_hash = state_without_hash.pop("receipt_hash", None)
if declared_state_hash != digest(canonical(state_without_hash)):
    raise SystemExit("content state receipt hash mismatch")

manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
for name in (manifest.get("files") or {}).values():
    if name and not (backup_dir / str(name)).exists():
        raise SystemExit(f"backup manifest references a missing artifact: {name}")
manifest_hash = digest(manifest_path.read_bytes())
receipt = {
    "schema_version": "yxdp2_content_backup_receipt/v1",
    "status": "verified",
    "backup_id": backup_dir.name,
    "target_environment_key": state.get("target_environment_key"),
    "manifest_hash": manifest_hash,
    "current_release_id": state.get("release_id"),
    "current_desired_state_hash": state.get("desired_state_hash"),
    "current_receipt_id": state.get("receipt_id"),
    "current_receipt_hash": state.get("receipt_hash"),
    "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
}
if not all(receipt.get(field) for field in (
    "target_environment_key",
    "current_release_id",
    "current_desired_state_hash",
    "current_receipt_id",
)):
    raise SystemExit("content state receipt is missing a required state anchor")
receipt["receipt_hash"] = digest(canonical(receipt))
(backup_dir / "backup-receipt.json").write_text(
    json.dumps(receipt, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
PY
  fi
}

cleanup_old_backups() {
  (( RETENTION > 0 )) || return 0

  local all_dirs=()
  local dir index
  while IFS= read -r -d '' dir; do
    [[ -n "$dir" ]] || continue
    all_dirs+=("$dir")
  # Legacy and current backups use different directory names. Retain newest
  # directories by actual mtime, not name. Python is already a prerequisite;
  # NUL delimiters also preserve spaces/newlines on both Linux and macOS.
  done < <(python3 - "$ROOT_DIR/backups" <<'PY'
from pathlib import Path
import os
import sys

root = Path(sys.argv[1])
entries = [(p.stat().st_mtime_ns, p.name, p) for p in root.iterdir()
           if not p.is_symlink() and p.is_dir()]
for _, _, path in sorted(entries, reverse=True):
    sys.stdout.buffer.write(os.fsencode(path) + b"\0")
PY
  )

  if ((${#all_dirs[@]} <= RETENTION)); then
    return 0
  fi

  for (( index=RETENTION; index<${#all_dirs[@]}; index++ )); do
    rm -rf "${all_dirs[$index]}"
  done
}

parse_args() {
  while (($# > 0)); do
    case "$1" in
      --db-only)
        DB_ONLY=true
        ;;
      --retention)
        shift
        [[ $# -gt 0 ]] || die "--retention 需要一个数字参数"
        RETENTION="$1"
        ;;
      --content-state-receipt)
        shift
        [[ $# -gt 0 ]] || die "--content-state-receipt 需要 JSON 文件路径"
        CONTENT_STATE_RECEIPT="$1"
        ;;
      *)
        die "未知参数: $1"
        ;;
    esac
    shift
  done
}

main() {
  parse_args "$@"
  ensure_prereqs
  load_env
  if [[ -n "$CONTENT_STATE_RECEIPT" ]]; then
    [[ -f "$CONTENT_STATE_RECEIPT" ]] || die "内容状态回执不存在: $CONTENT_STATE_RECEIPT"
  fi
  ensure_directories

  trap cleanup_on_exit EXIT

  compose up -d postgres redis qdrant
  wait_for_service_state postgres 180
  wait_for_service_state redis 180
  wait_for_service_state qdrant 180

  stop_application_layer

  local timestamp backup_dir
  timestamp="$(date +%F_%H%M%S)"
  backup_dir="$ROOT_DIR/backups/$timestamp"
  mkdir -p "$backup_dir"

  log "导出 PostgreSQL"
  compose exec -T -e PGPASSWORD="$POSTGRES_PASSWORD" postgres \
    pg_dump -h 127.0.0.1 -U postgres pharmacy_review | gzip -1 >"$backup_dir/postgres.sql.gz"

  if [[ "$DB_ONLY" == "false" ]]; then
    backup_qdrant "$backup_dir/qdrant-snapshots"
    backup_redis "$backup_dir/redis.rdb"

    if [[ -d "$STORAGE_HOST_PATH" ]]; then
      log "打包 storage/ (来自 $STORAGE_HOST_PATH)"
      # tar 第一级是 STORAGE_HOST_PATH 的 basename（默认 storage），
      # restore.sh 用 --strip-components=1 抹掉这层，兼容老的 ./storage/ 前缀格式
      tar -cf - \
        -C "$(dirname "$STORAGE_HOST_PATH")" \
        "$(basename "$STORAGE_HOST_PATH")" | gzip -1 >"$backup_dir/storage.tar.gz"
    else
      warn "STORAGE_HOST_PATH 不存在，跳过 storage 备份: $STORAGE_HOST_PATH"
    fi
  fi

  write_manifest "$backup_dir"
  printf '%s\n' "$backup_dir" >"$BACKUP_TRACK_FILE"

  start_application_layer
  trap - EXIT
  cleanup_old_backups

  log "备份完成: $backup_dir"
  if [[ -f "$backup_dir/backup-receipt.json" ]]; then
    log "内容增量备份回执: $backup_dir/backup-receipt.json"
  fi
  printf '%s\n' "$backup_dir"
}

main "$@"
