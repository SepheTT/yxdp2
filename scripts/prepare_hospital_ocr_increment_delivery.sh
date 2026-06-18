#!/usr/bin/env bash
# Prepare an OCR-only incremental offline delivery package for hospital hosts.
#
# This package is intended for hosts that already installed a full MedAI release.
# It loads a newer medai-ocr-adapter image, copies OCR-related deploy files, and
# updates only OCR environment keys.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATE_STAMP="$(date -u +%Y%m%d)"
DEFAULT_IMAGE_TAG="$(git -C "$ROOT_DIR" rev-parse --short=8 HEAD)"
IMAGE_TAG="${IMAGE_TAG:-$DEFAULT_IMAGE_TAG}"
OUTPUT_DIR="${OUTPUT_DIR:-$ROOT_DIR/offline-delivery/medai-ocr-increment-${IMAGE_TAG}-${DATE_STAMP}}"
BUILD_IF_MISSING="${BUILD_IF_MISSING:-1}"

log() { printf '[prepare-ocr-increment] %s\n' "$*" >&2; }
die() { printf '[prepare-ocr-increment][error] %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage:
  scripts/prepare_hospital_ocr_increment_delivery.sh [--image-tag TAG] [--output DIR] [--no-build]

Creates:
  <output>/
  <output>.tar.gz

The generated package updates only OCR deployment files and medai-ocr-adapter.
It assumes the hospital host already has a full MedAI deployment.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --image-tag)
      IMAGE_TAG="${2:-}"; shift 2 ;;
    --output)
      OUTPUT_DIR="${2:-}"; shift 2 ;;
    --no-build)
      BUILD_IF_MISSING=0; shift ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      die "unknown argument: $1" ;;
  esac
done

[[ -n "$IMAGE_TAG" ]] || die "empty image tag"

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "missing command: $1"
}

require_cmd docker
require_cmd git
require_cmd python3
require_cmd sha256sum
require_cmd tar
require_cmd gzip

if ! docker image inspect "medai-ocr-adapter:$IMAGE_TAG" >/dev/null 2>&1; then
  if [[ "$BUILD_IF_MISSING" != "1" ]]; then
    die "missing image medai-ocr-adapter:$IMAGE_TAG; rebuild it first or omit --no-build"
  fi
  log "building medai-ocr-adapter:$IMAGE_TAG"
  docker build -t "medai-ocr-adapter:$IMAGE_TAG" -f "$ROOT_DIR/ocr-adapter/Dockerfile" "$ROOT_DIR/ocr-adapter"
fi
docker tag "medai-ocr-adapter:$IMAGE_TAG" medai-ocr-adapter:latest

rm -rf "$OUTPUT_DIR"
mkdir -p "$OUTPUT_DIR/scripts/lib" "$OUTPUT_DIR/probe"

image_tar="$OUTPUT_DIR/medai-ocr-adapter-${IMAGE_TAG}.tar.gz"
log "saving OCR image: $image_tar"
docker save "medai-ocr-adapter:$IMAGE_TAG" "medai-ocr-adapter:latest" | gzip -c >"$image_tar"

cp "$ROOT_DIR/docker-compose.prod.yml" "$OUTPUT_DIR/docker-compose.prod.yml"
cp "$ROOT_DIR/.env.production.template" "$OUTPUT_DIR/.env.production.template"
cp "$ROOT_DIR/scripts/lib/ocr-backend-env.sh" "$OUTPUT_DIR/scripts/lib/ocr-backend-env.sh"
cp "$ROOT_DIR/scripts/mineru_contract_probe.py" "$OUTPUT_DIR/scripts/mineru_contract_probe.py"
cp "$ROOT_DIR/scripts/hospital-offline-verify.sh" "$OUTPUT_DIR/scripts/hospital-offline-verify.sh"
chmod +x "$OUTPUT_DIR/scripts/"*.py "$OUTPUT_DIR/scripts/"*.sh "$OUTPUT_DIR/scripts/lib/"*.sh 2>/dev/null || true

if [[ -f "$ROOT_DIR/backend/tests/fixtures/external_facade/insurance_appeal_smoke.pdf" ]]; then
  cp "$ROOT_DIR/backend/tests/fixtures/external_facade/insurance_appeal_smoke.pdf" "$OUTPUT_DIR/probe/insurance_appeal_smoke.pdf"
fi

cat >"$OUTPUT_DIR/hospital-ocr.env.example" <<EOF
# OCR-only incremental configuration.
# Copy to hospital-ocr.env, edit MINERU_SELFHOST_API_BASE, then run:
#   ./install-ocr-increment.sh --env hospital-ocr.env
#
# Important:
# - Do not use 127.0.0.1 here unless MinerU runs inside the ocr-adapter container.
# - If MinerU runs on the same physical server, use a Docker-reachable host IP
#   such as the server LAN IP or Docker bridge gateway.

OCR_BACKEND=mineru_selfhost
OCR_ADAPTER_IMAGE_TAG=$IMAGE_TAG
MINERU_SELFHOST_API_BASE=http://<hospital-mineru-api>:18000
MINERU_SELFHOST_TOKEN=
MINERU_SELFHOST_BACKEND=pipeline
MINERU_SELFHOST_AB_ENABLED=false
VLM_OCR_RETRY_LOCAL_TIMEOUT=false
VLM_OCR_MAX_PAGES=100
VLM_OCR_BATCH_MAX_PAGES=100
VLM_OCR_BATCH_MAX_SIZE_MB=50
MINERU_APPLY_TIMEOUT_SECONDS=15
MINERU_POLL_TIMEOUT_SECONDS=600
MINERU_DOWNLOAD_TIMEOUT_SECONDS=20
VLM_OCR_TIMEOUT_SECONDS=700
EOF

cat >"$OUTPUT_DIR/install-ocr-increment.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/medai}"
ENV_FILE="${OCR_ENV:-$DIR/hospital-ocr.env}"
IMAGE_TAR="${IMAGE_TAR:-}"

log() { printf '[ocr-increment-install] %s\n' "$*" >&2; }
die() { printf '[ocr-increment-install][error] %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'USAGE'
Usage:
  ./install-ocr-increment.sh [--deploy-dir DIR] [--env PATH] [--image-tar PATH]

Defaults:
  deploy dir: /opt/medai
  env:        ./hospital-ocr.env
  image tar:  ./medai-ocr-adapter-*.tar.gz
USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --deploy-dir)
      DEPLOY_DIR="${2:-}"; shift 2 ;;
    --env)
      ENV_FILE="${2:-}"; shift 2 ;;
    --image-tar)
      IMAGE_TAR="${2:-}"; shift 2 ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      die "unknown argument: $1" ;;
  esac
done

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "missing command: $1"
}

detect_one() {
  local pattern="$1"
  local matches=()
  while IFS= read -r path; do
    matches+=("$path")
  done < <(compgen -G "$pattern" || true)
  if (( ${#matches[@]} == 0 )); then
    die "file not found: $pattern"
  fi
  if (( ${#matches[@]} > 1 )); then
    printf '%s\n' "${matches[@]}" >&2
    die "multiple files matched; pass explicit path"
  fi
  printf '%s\n' "${matches[0]}"
}

read_env_value() {
  local path="$1"
  local key="$2"
  python3 - "$path" "$key" <<'PY'
from pathlib import Path
import re
import sys

path = Path(sys.argv[1])
key = sys.argv[2]
if not path.exists():
    raise SystemExit(0)
for line in path.read_text(encoding="utf-8").splitlines():
    raw = line.strip()
    if not raw or raw.startswith("#") or "=" not in raw:
        continue
    if raw.startswith("export "):
        raw = raw[len("export "):].strip()
    k, v = raw.split("=", 1)
    if k.strip() == key:
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in {"'", '"'}:
            v = v[1:-1]
        print(v)
        break
PY
}

upsert_env() {
  local target="$1"
  local overrides="$2"
  local image_tag="$3"
  python3 - "$target" "$overrides" "$image_tag" <<'PY'
from __future__ import annotations

import re
import sys
from pathlib import Path

target = Path(sys.argv[1])
overrides_path = Path(sys.argv[2])
image_tag = sys.argv[3]


def parse_env(path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        if raw.startswith("export "):
            raw = raw[len("export "):].strip()
        if "=" not in raw:
            print(f"[ocr-increment-install][warn] ignored line {line_no}: missing '='", file=sys.stderr)
            continue
        key, value = raw.split("=", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            print(f"[ocr-increment-install][warn] ignored invalid key {key!r}", file=sys.stderr)
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        result[key] = value
    return result


updates = parse_env(overrides_path)
updates["OCR_ADAPTER_IMAGE_TAG"] = updates.get("OCR_ADAPTER_IMAGE_TAG") or image_tag
required = [
    "OCR_BACKEND",
    "OCR_ADAPTER_IMAGE_TAG",
    "MINERU_SELFHOST_API_BASE",
    "MINERU_SELFHOST_BACKEND",
    "MINERU_SELFHOST_AB_ENABLED",
    "VLM_OCR_RETRY_LOCAL_TIMEOUT",
    "VLM_OCR_MAX_PAGES",
    "VLM_OCR_BATCH_MAX_PAGES",
    "VLM_OCR_BATCH_MAX_SIZE_MB",
    "MINERU_APPLY_TIMEOUT_SECONDS",
    "MINERU_POLL_TIMEOUT_SECONDS",
    "MINERU_DOWNLOAD_TIMEOUT_SECONDS",
    "VLM_OCR_TIMEOUT_SECONDS",
]
missing = [k for k in required if not updates.get(k)]
if missing:
    raise SystemExit("missing required OCR override(s): " + ", ".join(missing))
if updates["OCR_BACKEND"] != "mineru_selfhost":
    raise SystemExit("OCR_BACKEND must be mineru_selfhost for this OCR increment")
if updates["MINERU_SELFHOST_AB_ENABLED"] not in {"false", "true"}:
    raise SystemExit("MINERU_SELFHOST_AB_ENABLED must be false or true")
if updates["VLM_OCR_RETRY_LOCAL_TIMEOUT"] != "false":
    raise SystemExit("VLM_OCR_RETRY_LOCAL_TIMEOUT must be false")

lines = target.read_text(encoding="utf-8").splitlines()
seen: set[str] = set()
rendered: list[str] = []
for line in lines:
    match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", line)
    if match and match.group(1) in updates:
        key = match.group(1)
        rendered.append(f"{key}={updates[key]}")
        seen.add(key)
    else:
        rendered.append(line)

missing_keys = [key for key in updates if key not in seen]
if missing_keys:
    if rendered and rendered[-1].strip():
        rendered.append("")
    rendered.append("# === OCR selfhost increment overrides ===")
    for key in missing_keys:
        rendered.append(f"{key}={updates[key]}")

target.write_text("\n".join(rendered).rstrip() + "\n", encoding="utf-8")
PY
}

compose() {
  (
    cd "$DEPLOY_DIR"
    docker compose -f docker-compose.prod.yml --env-file .env.production "$@"
  )
}

require_cmd docker
require_cmd python3
docker compose version >/dev/null 2>&1 || die "Docker Compose V2 is required"

[[ -d "$DEPLOY_DIR" ]] || die "deploy dir not found: $DEPLOY_DIR (install the full offline package first)"
[[ -f "$DEPLOY_DIR/.env.production" ]] || die "missing $DEPLOY_DIR/.env.production"
[[ -f "$ENV_FILE" ]] || die "env file not found: $ENV_FILE; copy hospital-ocr.env.example to hospital-ocr.env first"

if [[ -z "$IMAGE_TAR" ]]; then
  IMAGE_TAR="$(detect_one "$DIR/medai-ocr-adapter-*.tar.gz")"
fi
[[ -f "$IMAGE_TAR" ]] || die "image tar not found: $IMAGE_TAR"

image_tag="$(basename "$IMAGE_TAR" | sed -E 's/^medai-ocr-adapter-([A-Za-z0-9._-]+)\.tar\.gz$/\1/')"
[[ -n "$image_tag" && "$image_tag" != "$(basename "$IMAGE_TAR")" ]] || die "cannot infer image tag from $IMAGE_TAR"

backup_dir="$DEPLOY_DIR/.deploy/ocr-increment-backup-$(date +%Y%m%d%H%M%S)"
mkdir -p "$backup_dir"
log "backup current OCR deploy files to $backup_dir"
cp -p "$DEPLOY_DIR/docker-compose.prod.yml" "$backup_dir/docker-compose.prod.yml" 2>/dev/null || true
cp -p "$DEPLOY_DIR/.env.production.template" "$backup_dir/.env.production.template" 2>/dev/null || true
cp -p "$DEPLOY_DIR/.env.production" "$backup_dir/.env.production" 2>/dev/null || true

log "loading OCR image from $IMAGE_TAR"
docker load -i "$IMAGE_TAR" >/dev/null

log "copying updated compose/template/OCR scripts"
cp "$DIR/docker-compose.prod.yml" "$DEPLOY_DIR/docker-compose.prod.yml"
cp "$DIR/.env.production.template" "$DEPLOY_DIR/.env.production.template"
mkdir -p "$DEPLOY_DIR/scripts/lib"
cp "$DIR/scripts/lib/ocr-backend-env.sh" "$DEPLOY_DIR/scripts/lib/ocr-backend-env.sh"
cp "$DIR/scripts/mineru_contract_probe.py" "$DEPLOY_DIR/scripts/mineru_contract_probe.py"
cp "$DIR/scripts/hospital-offline-verify.sh" "$DEPLOY_DIR/scripts/hospital-offline-verify.sh" 2>/dev/null || true
chmod +x "$DEPLOY_DIR/scripts/mineru_contract_probe.py" "$DEPLOY_DIR/scripts/"*.sh "$DEPLOY_DIR/scripts/lib/"*.sh 2>/dev/null || true

log "updating $DEPLOY_DIR/.env.production with OCR selfhost settings"
upsert_env "$DEPLOY_DIR/.env.production" "$ENV_FILE" "$image_tag"
chmod 600 "$DEPLOY_DIR/.env.production" 2>/dev/null || true

log "validating compose and OCR env"
(
  set -a
  # shellcheck disable=SC1091
  . "$DEPLOY_DIR/.env.production"
  set +a
  # shellcheck disable=SC1091
  . "$DEPLOY_DIR/scripts/lib/ocr-backend-env.sh"
  msg="$(check_ocr_backend_env)" || die "$msg"
)
compose config >/dev/null

services="$(compose config --services)"
targets=()
for service in ocr-adapter backend worker kb-worker external-worker; do
  if grep -qx "$service" <<<"$services"; then
    targets+=("$service")
  fi
done
(( ${#targets[@]} > 0 )) || die "no target services found in compose"

log "recreating services: ${targets[*]}"
compose up -d --no-deps --force-recreate "${targets[@]}"

log "waiting for ocr-adapter readiness"
ready=0
for _ in $(seq 1 90); do
  if compose exec -T ocr-adapter python - <<'PY' >/dev/null 2>&1
import json
import urllib.request
d = json.load(urllib.request.urlopen("http://127.0.0.1:8090/ready", timeout=3))
assert d.get("status") == "ready", d
assert d.get("backend") == "mineru_selfhost", d
PY
  then
    ready=1
    break
  fi
  sleep 2
done
[[ "$ready" == "1" ]] || die "ocr-adapter did not become ready with backend=mineru_selfhost"

if grep -qx backend <<<"$services"; then
  log "checking backend OCR timeout/retry env"
  compose exec -T backend python - <<'PY'
import os
assert os.environ.get("VLM_OCR_RETRY_LOCAL_TIMEOUT") == "false", os.environ.get("VLM_OCR_RETRY_LOCAL_TIMEOUT")
assert int(float(os.environ.get("VLM_OCR_TIMEOUT_SECONDS", "0"))) >= 360, os.environ.get("VLM_OCR_TIMEOUT_SECONDS")
print("backend OCR env ok")
PY
fi

log "OCR increment installed successfully"
log "next: ./verify-ocr-increment.sh --deploy-dir $DEPLOY_DIR --probe"
EOF

cat >"$OUTPUT_DIR/verify-ocr-increment.sh" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_DIR="${DEPLOY_DIR:-/opt/medai}"
RUN_PROBE=0
PROBE_PDF="${PROBE_PDF:-$DIR/probe/insurance_appeal_smoke.pdf}"

log() { printf '[ocr-increment-verify] %s\n' "$*" >&2; }
die() { printf '[ocr-increment-verify][error] %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'USAGE'
Usage:
  ./verify-ocr-increment.sh [--deploy-dir DIR] [--probe] [--probe-pdf PATH]

Without --probe this checks only service readiness and env.
With --probe it submits a small PDF through /api/paas/v4/layout_parsing.
USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --deploy-dir)
      DEPLOY_DIR="${2:-}"; shift 2 ;;
    --probe)
      RUN_PROBE=1; shift ;;
    --probe-pdf)
      PROBE_PDF="${2:-}"; shift 2 ;;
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

[[ -d "$DEPLOY_DIR" ]] || die "deploy dir not found: $DEPLOY_DIR"
[[ -f "$DEPLOY_DIR/.env.production" ]] || die "missing $DEPLOY_DIR/.env.production"

log "service status"
compose ps

log "ocr-adapter /ready"
compose exec -T ocr-adapter python - <<'PY'
import json
import urllib.request
d = json.load(urllib.request.urlopen("http://127.0.0.1:8090/ready", timeout=5))
print(json.dumps(d, ensure_ascii=False, indent=2))
assert d.get("status") == "ready", d
assert d.get("backend") == "mineru_selfhost", d
PY

log "ocr-adapter runtime settings"
compose exec -T ocr-adapter python - <<'PY'
from app.config import get_settings
s = get_settings()
print("ocr_backend=", s.ocr_backend)
print("mineru_selfhost_api_base=", s.mineru_selfhost_api_base)
print("mineru_selfhost_backend=", s.mineru_selfhost_backend)
print("mineru_selfhost_ab_enabled=", s.mineru_selfhost_ab_enabled)
assert s.ocr_backend == "mineru_selfhost"
assert s.mineru_selfhost_api_base
PY

if [[ "$RUN_PROBE" == "1" ]]; then
  [[ -f "$PROBE_PDF" ]] || die "probe PDF not found: $PROBE_PDF"
  log "running adapter probe with $PROBE_PDF"
  cid="$(compose ps -q ocr-adapter)"
  [[ -n "$cid" ]] || die "ocr-adapter container not found"
  docker cp "$PROBE_PDF" "$cid":/tmp/ocr-increment-probe.pdf >/dev/null
  docker exec -i "$cid" python - <<'PY'
import base64
import json
import os
import urllib.request

pdf = open("/tmp/ocr-increment-probe.pdf", "rb").read()
payload = json.dumps({
    "model": "glm-ocr",
    "file": "data:application/pdf;base64," + base64.b64encode(pdf).decode("ascii"),
}).encode("utf-8")
req = urllib.request.Request(
    "http://127.0.0.1:8090/api/paas/v4/layout_parsing",
    data=payload,
    headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + os.environ["ADAPTER_INTERNAL_TOKEN"],
        "X-Trace-Context": json.dumps({"X-Request-Id": "hospital-ocr-increment-probe"}),
    },
    method="POST",
)
with urllib.request.urlopen(req, timeout=420) as r:
    data = json.load(r)
summary = {
    "md_len": len(data.get("md_results") or ""),
    "layout_details_count": len(data.get("layout_details") or []),
    "data_info": data.get("data_info"),
}
print(json.dumps(summary, ensure_ascii=False, indent=2))
assert summary["data_info"].get("backend") == "mineru_selfhost", summary
assert summary["md_len"] > 0, summary
PY
fi

log "OCR increment verification passed"
EOF

chmod +x "$OUTPUT_DIR/install-ocr-increment.sh" "$OUTPUT_DIR/verify-ocr-increment.sh"

cat >"$OUTPUT_DIR/README.md" <<EOF
# MedAI OCR 增量包（MinerU selfhost）

这个包只更新 OCR 相关内容，适用于**已经完成全量 MedAI 离线部署**的院内服务器。

## 包内文件

- \`medai-ocr-adapter-${IMAGE_TAG}.tar.gz\`：新的 OCR Adapter 镜像。
- \`docker-compose.prod.yml\`：补齐 \`OCR_ADAPTER_IMAGE_TAG\` 与 \`MINERU_SELFHOST_AB_ENABLED\` 注入。
- \`.env.production.template\`：补齐 OCR 增量配置模板。
- \`hospital-ocr.env.example\`：运维需要复制并填写的 OCR 增量配置。
- \`install-ocr-increment.sh\`：安装/更新 OCR 增量。
- \`verify-ocr-increment.sh\`：验证 OCR 是否实际走院内 MinerU。
- \`probe/insurance_appeal_smoke.pdf\`：可选 OCR 探针 PDF。

## 运维操作步骤

假设全量系统已经安装在 \`/opt/medai\`。

1. 把整个增量包目录或 \`medai-ocr-increment-${IMAGE_TAG}-${DATE_STAMP}.tar.gz\` 拷贝到院内服务器。

2. 解压并进入目录：

\`\`\`bash
tar -xzf medai-ocr-increment-${IMAGE_TAG}-${DATE_STAMP}.tar.gz -C /opt
cd /opt/medai-ocr-increment-${IMAGE_TAG}-${DATE_STAMP}
\`\`\`

3. 生成 OCR 配置：

\`\`\`bash
cp hospital-ocr.env.example hospital-ocr.env
vi hospital-ocr.env
\`\`\`

必须修改：

\`\`\`env
MINERU_SELFHOST_API_BASE=http://<院内MinerU服务IP或Docker可访问网关>:18000
\`\`\`

不要写 \`http://127.0.0.1:18000\`，因为 OCR Adapter 在容器里运行，容器内的 \`127.0.0.1\` 不是宿主机 MinerU。

4. 安装增量：

\`\`\`bash
./install-ocr-increment.sh --deploy-dir /opt/medai --env hospital-ocr.env
\`\`\`

脚本会：

- 备份 \`/opt/medai/docker-compose.prod.yml\`、\`.env.production.template\`、\`.env.production\`；
- 加载新的 \`medai-ocr-adapter\` 镜像；
- 只更新 OCR 相关配置；
- 重启 \`ocr-adapter\`、\`backend\`、\`worker\`、\`kb-worker\`、\`external-worker\`；
- 验证 \`ocr-adapter /ready\` 返回 \`mineru_selfhost\`。

5. 验证：

\`\`\`bash
./verify-ocr-increment.sh --deploy-dir /opt/medai
\`\`\`

如果要做一次真实 OCR 调用探针：

\`\`\`bash
./verify-ocr-increment.sh --deploy-dir /opt/medai --probe
\`\`\`

真实探针会提交一个小 PDF 到院内 MinerU，通常需要几十秒。

## 期望结果

\`verify-ocr-increment.sh --probe\` 最终应看到：

\`\`\`json
"backend": "mineru_selfhost"
\`\`\`

并且 \`md_len\` 大于 0。
EOF

image_sha="$(sha256sum "$image_tar" | awk '{print $1}')"
compose_sha="$(sha256sum "$OUTPUT_DIR/docker-compose.prod.yml" | awk '{print $1}')"
template_sha="$(sha256sum "$OUTPUT_DIR/.env.production.template" | awk '{print $1}')"
git_sha="$(git -C "$ROOT_DIR" rev-parse HEAD)"

python3 - "$OUTPUT_DIR/OCR_INCREMENT_MANIFEST.json" "$git_sha" "$IMAGE_TAG" "$image_sha" "$compose_sha" "$template_sha" <<'PY'
import json
import sys
from datetime import datetime, timezone

target, git_sha, image_tag, image_sha, compose_sha, template_sha = sys.argv[1:]
manifest = {
    "schema_version": "medai-ocr-increment/v1",
    "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "git_sha": git_sha,
    "ocr_adapter_image": {
        "name": "medai-ocr-adapter",
        "tag": image_tag,
        "archive": f"medai-ocr-adapter-{image_tag}.tar.gz",
        "sha256": image_sha,
    },
    "deploy_files": {
        "docker_compose_sha256": compose_sha,
        "env_template_sha256": template_sha,
    },
    "expected_env": {
        "OCR_BACKEND": "mineru_selfhost",
        "MINERU_SELFHOST_BACKEND": "pipeline",
        "MINERU_SELFHOST_AB_ENABLED": "false",
        "VLM_OCR_RETRY_LOCAL_TIMEOUT": "false",
        "VLM_OCR_MAX_PAGES": "100",
        "VLM_OCR_BATCH_MAX_PAGES": "100",
        "VLM_OCR_BATCH_MAX_SIZE_MB": "50",
        "MINERU_POLL_TIMEOUT_SECONDS": "600",
        "VLM_OCR_TIMEOUT_SECONDS": "700",
    },
}
with open(target, "w", encoding="utf-8") as f:
    json.dump(manifest, f, ensure_ascii=False, indent=2)
    f.write("\n")
PY

tarball="${OUTPUT_DIR}.tar.gz"
rm -f "$tarball"
tar -czf "$tarball" -C "$(dirname "$OUTPUT_DIR")" "$(basename "$OUTPUT_DIR")"

log "delivery directory ready: $OUTPUT_DIR"
log "delivery package ready: $tarball"
log "manifest: $OUTPUT_DIR/OCR_INCREMENT_MANIFEST.json"
