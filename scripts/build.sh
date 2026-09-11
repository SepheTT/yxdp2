#!/usr/bin/env bash
# =============================================================================
# 构建脚本 — 在有网 Linux 机器上构建所有 Docker 镜像并打包为离线发布包
#
# Usage:
#   ./scripts/build.sh [git-ref]
#
# 参数:
#   git-ref   可选，默认 HEAD。支持 branch/tag/SHA。
#
# 输出:
#   releases/medai-release-<sha-short>.tar.gz
# =============================================================================
set -euo pipefail

# BuildKit 是 --mount=type=cache 所必需的
export DOCKER_BUILDKIT=1

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# ---------------------------------------------------------------------------
# 全局变量（在 resolve_git_ref 中赋值）
# ---------------------------------------------------------------------------
SHA_FULL=""
SHA_SHORT=""
BRANCH=""
TIMESTAMP=""
TMPDIR_BUILD=""
AGENT_RUNTIME_VALIDATION_DIR=""
RERANKER_MODEL_REPO="${RERANKER_MODEL_REPO:-BAAI/bge-reranker-v2-m3}"
RERANKER_MODEL_LOCAL_PATH="${RERANKER_MODEL_LOCAL_PATH:-/opt/medai/models/bge-reranker-v2-m3}"
PREFETCH_RERANKER_MODEL="${PREFETCH_RERANKER_MODEL:-1}"
# Hospital delivery targets the x86_64 cdai214 host.  Docker's implicit
# default does not apply to `docker pull`, so keep every saved image on one
# explicitly selected platform when building on a different host architecture.
OFFLINE_IMAGE_PLATFORM="${OFFLINE_IMAGE_PLATFORM:-${DOCKER_DEFAULT_PLATFORM:-linux/amd64}}"

# ---------------------------------------------------------------------------
# 日志工具
# ---------------------------------------------------------------------------
log() {
  printf '[build] %s\n' "$*"
}

warn() {
  printf '[build][warn] %s\n' "$*" >&2
}

die() {
  printf '[build][error] %s\n' "$*" >&2
  exit 1
}

# ---------------------------------------------------------------------------
# 清理（trap EXIT）
# ---------------------------------------------------------------------------
cleanup() {
  if [[ -n "${TMPDIR_BUILD:-}" && -d "$TMPDIR_BUILD" ]]; then
    rm -rf "$TMPDIR_BUILD"
  fi
  if [[ -n "${AGENT_RUNTIME_VALIDATION_DIR:-}" && -d "$AGENT_RUNTIME_VALIDATION_DIR" ]]; then
    rm -rf "$AGENT_RUNTIME_VALIDATION_DIR"
  fi
}

trap cleanup EXIT

# ---------------------------------------------------------------------------
# 1. check_prereqs — 检查必需工具
# ---------------------------------------------------------------------------
check_prereqs() {
  local cmd
  for cmd in docker git python3 tar gzip npm rg; do
    command -v "$cmd" >/dev/null 2>&1 || die "缺少必需命令: $cmd"
  done
  docker compose version >/dev/null 2>&1 || die "需要 Docker Compose V2"
  python3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" \
    || die "需要 Python 3.10+"
  log "前置检查通过"
}

prepare_agent_runtime_base() {
  local context
  context="$(mktemp -d)"
  log "物化锁定 Agent Runtime Node base ($OFFLINE_IMAGE_PLATFORM)"
  docker build --provenance=false --platform "$OFFLINE_IMAGE_PLATFORM" \
    -t node:22.19.0-bookworm-slim -f - "$context" <<'EOF'
ARG TARGETPLATFORM
FROM --platform=$TARGETPLATFORM node:22.19.0-bookworm-slim
EOF
  rm -rf "$context"
}

# ---------------------------------------------------------------------------
# 2. resolve_git_ref — 解析 git ref 到 SHA / 分支 / 时间戳
# ---------------------------------------------------------------------------
resolve_git_ref() {
  local ref="${1:-HEAD}"

  SHA_FULL="$(git -C "$ROOT_DIR" rev-parse "$ref")"
  SHA_SHORT="$(git -C "$ROOT_DIR" rev-parse --short=8 "$ref")"
  BRANCH="$(git -C "$ROOT_DIR" rev-parse --abbrev-ref "$ref" 2>/dev/null || echo "detached")"
  TIMESTAMP="$(git -C "$ROOT_DIR" log -1 --format='%aI' "$SHA_FULL")"

  log "Git ref=$ref  SHA=$SHA_SHORT  分支=$BRANCH  时间=$TIMESTAMP"
}

# ---------------------------------------------------------------------------
# 3. build_skill_runtime — 生成包列表并构建 skill-runtime:latest
# ---------------------------------------------------------------------------
build_skill_runtime() {
  local sr_dir
  sr_dir="$(mktemp -d)"

  log "生成 skill-runtime 包列表..."
  python3 -c "
import sys; sys.path.insert(0, '$ROOT_DIR/backend')
from app.services.sandbox_package_metadata import DEFAULT_PYTHON_PACKAGES, DEFAULT_NPM_PACKAGES
with open('$sr_dir/sandbox-requirements.txt', 'w') as f:
    if DEFAULT_PYTHON_PACKAGES:
        f.write('\n'.join(DEFAULT_PYTHON_PACKAGES) + '\n')
with open('$sr_dir/sandbox-npm-packages.txt', 'w') as f:
    if DEFAULT_NPM_PACKAGES:
        f.write('\n'.join(DEFAULT_NPM_PACKAGES) + '\n')
print(f'  Python: {len(DEFAULT_PYTHON_PACKAGES)} packages')
print(f'  npm:    {len(DEFAULT_NPM_PACKAGES)} packages')
"

  cp "$ROOT_DIR/backend/Dockerfile.sandbox" "$sr_dir/"

  log "构建 skill-runtime:latest..."
  docker build --provenance=false --platform "$OFFLINE_IMAGE_PLATFORM" -f "$sr_dir/Dockerfile.sandbox" -t "skill-runtime:latest" "$sr_dir"
  rm -rf "$sr_dir"
  log "skill-runtime:latest 构建完成"
}

# ---------------------------------------------------------------------------
# 5. build_images — 构建全部业务镜像，retag 别名，附加 :latest
# ---------------------------------------------------------------------------
build_images() {
  local tag="$SHA_SHORT"
  local -a reranker_build_args=(
    --build-arg "YXDP2_GIT_COMMIT=$SHA_FULL"
    --build-arg "RERANKER_MODEL_REPO=$RERANKER_MODEL_REPO"
    --build-arg "RERANKER_MODEL_LOCAL_PATH=$RERANKER_MODEL_LOCAL_PATH"
    --build-arg "PREFETCH_RERANKER_MODEL=$PREFETCH_RERANKER_MODEL"
  )
  if [[ -n "${HF_ENDPOINT:-}" ]]; then
    reranker_build_args+=(--build-arg "HF_ENDPOINT=$HF_ENDPOINT")
  fi

  # backend 与所有 worker 服务运行同一份代码和依赖，只构建一次；
  # 各服务的启动命令由 compose command 覆盖。
  log "构建 medai-backend:$tag ..."
  docker build --provenance=false --platform "$OFFLINE_IMAGE_PLATFORM" "${reranker_build_args[@]}" -t "medai-backend:$tag" -f "$ROOT_DIR/backend/Dockerfile" "$ROOT_DIR/backend"

  log "构建 medai-frontend:$tag ..."
  docker build --provenance=false --platform "$OFFLINE_IMAGE_PLATFORM" -t "medai-frontend:$tag" \
    --build-arg NEXT_PUBLIC_API_BASE_URL=/api/v1 \
    --build-arg "NEXT_PUBLIC_DEFAULT_AGENT_COMPOSABLE_QFO_ENABLED=${NEXT_PUBLIC_DEFAULT_AGENT_COMPOSABLE_QFO_ENABLED:-false}" \
    --build-arg "NEXT_PUBLIC_DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED=${NEXT_PUBLIC_DOCUMENT_SOURCE_QUOTE_EXPERIMENT_ENABLED:-false}" \
    --build-arg "NEXT_PUBLIC_MEDICAL_KB_DOCTOR_TEST_ENABLED=${NEXT_PUBLIC_MEDICAL_KB_DOCTOR_TEST_ENABLED:-false}" \
    -f "$ROOT_DIR/frontend/Dockerfile" "$ROOT_DIR/frontend"

  if [[ -f "$ROOT_DIR/infra/hmac-proxy/Dockerfile" ]]; then
    log "构建 medai-hmac-proxy:$tag ..."
    docker build --provenance=false --platform "$OFFLINE_IMAGE_PLATFORM" -t "medai-hmac-proxy:$tag" -f "$ROOT_DIR/infra/hmac-proxy/Dockerfile" "$ROOT_DIR/infra/hmac-proxy"
  else
    die "infra/hmac-proxy/Dockerfile 不存在；中间机仓库不完整，先 git pull 再重试"
  fi

  if [[ -f "$ROOT_DIR/infra/nanobot/Dockerfile" ]]; then
    log "构建 medai-nanobot:$tag ..."
    docker build --provenance=false --platform "$OFFLINE_IMAGE_PLATFORM" -t "medai-nanobot:$tag" -f "$ROOT_DIR/infra/nanobot/Dockerfile" "$ROOT_DIR/infra/nanobot"
  else
    die "infra/nanobot/Dockerfile 不存在；中间机仓库不完整，先 git pull 再重试"
  fi

  if [[ -f "$ROOT_DIR/ocr-adapter/Dockerfile" ]]; then
    log "构建 medai-ocr-adapter:$tag ..."
    docker build --provenance=false --platform "$OFFLINE_IMAGE_PLATFORM" -t "medai-ocr-adapter:$tag" -f "$ROOT_DIR/ocr-adapter/Dockerfile" "$ROOT_DIR/ocr-adapter"
  else
    die "ocr-adapter/Dockerfile 不存在；OCR Adapter 构建上下文不完整，先 git pull 再重试"
  fi

  AGENT_RUNTIME_VALIDATION_DIR="$(mktemp -d)"
  log "构建并执行 Agent Runtime 断网交付验证..."
  NPM_CACHE_DIR="${NPM_CACHE_DIR:-$HOME/.npm}" \
    AGENT_RUNTIME_VALIDATION_REPORT_DIR="$AGENT_RUNTIME_VALIDATION_DIR" \
    "$ROOT_DIR/scripts/validate_agent_runtime_offline_delivery.sh" \
      --prime-cache \
      --platform "$OFFLINE_IMAGE_PLATFORM" \
      --image-tag "medai-agent-runtime:$tag"

  # --- retag: 同镜像复用的服务别名 ---
  # 保留既有服务镜像名以兼容 compose；所有 worker 别名都指向同一 backend image ID。
  log "创建 retag 别名..."
  docker tag "medai-backend:$tag" "medai-worker:$tag"
  docker tag "medai-backend:$tag" "medai-kb-worker:$tag"
  docker tag "medai-backend:$tag" "medai-scheduler:$tag"
  docker tag "medai-backend:$tag" "medai-external-worker:$tag"
  docker tag "medai-backend:$tag" "medai-scheduled-worker:$tag"
  docker tag "medai-backend:$tag" "medai-sandbox-build-worker:$tag"

  # --- 所有镜像附加 :latest ---
  local img
  for img in \
    medai-backend medai-worker medai-frontend \
    medai-ocr-adapter medai-agent-runtime \
    medai-kb-worker medai-scheduler medai-external-worker medai-scheduled-worker medai-sandbox-build-worker; do
    docker tag "$img:$tag" "$img:latest"
  done

  if docker image inspect "medai-hmac-proxy:$tag" >/dev/null 2>&1; then
    docker tag "medai-hmac-proxy:$tag" "medai-hmac-proxy:latest"
  fi
  if docker image inspect "medai-nanobot:$tag" >/dev/null 2>&1; then
    docker tag "medai-nanobot:$tag" "medai-nanobot:latest"
  fi

  log "全部业务镜像构建完成"
}

verify_reranker_image() {
  local tag="$SHA_SHORT"
  if [[ "${PREFETCH_RERANKER_MODEL:-1}" != "1" ]]; then
    warn "PREFETCH_RERANKER_MODEL=${PREFETCH_RERANKER_MODEL}，跳过统一 backend runtime 镜像内 BGE 模型加载校验"
    return 0
  fi
  log "校验 medai-backend:$tag 内 BGE reranker 可加载..."
  docker run --rm "medai-backend:$tag" python -m app.cli.reranker_check --load-model
  log "BGE reranker 镜像校验通过"
}

# ---------------------------------------------------------------------------
# 6. pull_infra_images — 拉取基础设施镜像
# ---------------------------------------------------------------------------
INFRA_IMAGES=(
  "postgres:16-alpine"
  "redis:7-alpine"
  "qdrant/qdrant:v1.11.0"
  "nginx:1.27-alpine"
)

pull_infra_images() {
  # A direct `docker pull --platform` keeps an existing manifest-list tag on
  # some ARM Docker daemons.  Rebuilding a zero-change leaf image from the
  # selected platform replaces that tag with an archiveable image config.
  local context
  context="$(mktemp -d)"

  log "物化基础设施镜像..."
  local img
  for img in "${INFRA_IMAGES[@]}"; do
    log "  物化 $img ($OFFLINE_IMAGE_PLATFORM)"
    docker build --provenance=false --platform "$OFFLINE_IMAGE_PLATFORM" -t "$img" -f - "$context" <<EOF
ARG TARGETPLATFORM
FROM --platform=\$TARGETPLATFORM $img
EOF
  done
  rm -rf "$context"
  log "基础设施镜像就绪"
}

# ---------------------------------------------------------------------------
# 7. save_images — 导出所有镜像到 images.tar（自动去重共享层）
# ---------------------------------------------------------------------------
save_images() {
  local output="$1"
  local tag="$SHA_SHORT"
  local -a all_images=()

  # 业务镜像 (:sha + :latest) — 必须全部存在，缺一即 fail
  local img
  for img in \
    medai-backend medai-worker medai-frontend \
    medai-ocr-adapter medai-agent-runtime \
    medai-kb-worker medai-scheduler medai-external-worker medai-scheduled-worker medai-sandbox-build-worker \
    medai-hmac-proxy medai-nanobot; do
    docker image inspect "$img:$tag" >/dev/null 2>&1 \
      || die "缺少必需镜像: $img:$tag（build_images 应该已构建，可能 docker build 失败被忽略）"
    all_images+=("$img:$tag" "$img:latest")
  done

  # 基础设施镜像
  all_images+=("${INFRA_IMAGES[@]}")

  # sandbox
  all_images+=("skill-runtime:latest")

  log "导出 ${#all_images[@]} 个镜像标签到 images.tar ..."
  docker save "${all_images[@]}" -o "$output"

  local size_mb
  size_mb="$(du -m "$output" | cut -f1)"
  log "images.tar 大小: ${size_mb}MB"
}

# ---------------------------------------------------------------------------
# 8. generate_image_size_report — 记录归档实测大小，并按 image ID 去重别名
# ---------------------------------------------------------------------------
generate_image_size_report() {
  local output="$1"
  local archive="$2"
  local tag="$SHA_SHORT"
  local -a image_refs=(
    "medai-backend:$tag"
    "medai-worker:$tag"
    "medai-frontend:$tag"
    "medai-ocr-adapter:$tag"
    "medai-agent-runtime:$tag"
    "medai-kb-worker:$tag"
    "medai-scheduler:$tag"
    "medai-external-worker:$tag"
    "medai-scheduled-worker:$tag"
    "medai-sandbox-build-worker:$tag"
    "medai-hmac-proxy:$tag"
    "medai-nanobot:$tag"
    "${INFRA_IMAGES[@]}"
    "skill-runtime:latest"
  )

  python3 - "$output" "$archive" "$OFFLINE_IMAGE_PLATFORM" "${image_refs[@]}" <<'PY'
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

output_path = Path(sys.argv[1])
archive_path = Path(sys.argv[2])
platform = sys.argv[3]
refs = sys.argv[4:]

by_id = {}
for ref in refs:
    raw = subprocess.check_output(
        ["docker", "image", "inspect", ref],
        text=True,
    )
    inspected = json.loads(raw)[0]
    image_id = inspected["Id"]
    entry = by_id.setdefault(
        image_id,
        {
            "image_id": image_id,
            "logical_size_bytes": int(inspected.get("Size") or 0),
            "aliases": [],
        },
    )
    entry["aliases"].append(ref)

images = sorted(by_id.values(), key=lambda item: item["aliases"][0])
for image in images:
    image["aliases"].sort()

report = {
    "schema_version": "yxdp2_image_size_report/v1",
    "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "platform": platform,
    "archive": {
        "name": archive_path.name,
        "size_bytes": archive_path.stat().st_size,
    },
    "requested_tag_count": len(refs),
    "unique_image_count": len(images),
    "logical_size_bytes_sum_by_unique_image_id": sum(
        item["logical_size_bytes"] for item in images
    ),
    "images": images,
}
output_path.write_text(
    json.dumps(report, ensure_ascii=False, indent=2) + "\n",
    encoding="utf-8",
)
PY
  log "镜像体积报告已生成: $(basename "$output")"
}

# ---------------------------------------------------------------------------
# 9. generate_release_json — 生成 RELEASE.json
# ---------------------------------------------------------------------------
generate_release_json() {
  local output="$1"
  local tag="$SHA_SHORT"

  local has_hmac="false"
  local has_nanobot="false"
  docker image inspect "medai-hmac-proxy:$tag" >/dev/null 2>&1 && has_hmac="true"
  docker image inspect "medai-nanobot:$tag" >/dev/null 2>&1 && has_nanobot="true"

  python3 - "$output" "$SHA_FULL" "$SHA_SHORT" "$BRANCH" "$TIMESTAMP" "$has_hmac" "$has_nanobot" "$RERANKER_MODEL_REPO" "$RERANKER_MODEL_LOCAL_PATH" <<'PY'
import json
import sys
from datetime import datetime, timezone

output_path = sys.argv[1]
sha_full = sys.argv[2]
sha_short = sys.argv[3]
branch = sys.argv[4]
timestamp = sys.argv[5]
has_hmac = sys.argv[6] == "true"
has_nanobot = sys.argv[7] == "true"
reranker_model_repo = sys.argv[8]
reranker_model_path = sys.argv[9]

built = ["medai-backend", "medai-frontend", "medai-ocr-adapter"]
built.append("medai-agent-runtime")
if has_hmac:
    built.append("medai-hmac-proxy")
if has_nanobot:
    built.append("medai-nanobot")

retagged = {
    "medai-worker": "medai-backend",
    "medai-kb-worker": "medai-backend",
    "medai-scheduler": "medai-backend",
    "medai-external-worker": "medai-backend",
    "medai-scheduled-worker": "medai-backend",
    "medai-sandbox-build-worker": "medai-backend",
}

infra = [
    "postgres:16-alpine",
    "redis:7-alpine",
    "qdrant/qdrant:v1.11.0",
    "nginx:1.27-alpine",
]

release = {
    "version": 1,
    "sha": sha_full,
    "sha_short": sha_short,
    "branch": branch,
    "timestamp": timestamp,
    "build_time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "image_tag": sha_short,
    "images": {
        "built": built,
        "retagged": retagged,
        "infra": infra,
        "sandbox": ["skill-runtime:latest"],
    },
    "reranker": {
        "package": "FlagEmbedding==1.4.0",
        "transformers": "transformers==4.57.6",
        "model_repo": reranker_model_repo,
        "model_path": reranker_model_path,
        "llm_fallback_default": False,
    },
}

with open(output_path, "w", encoding="utf-8") as f:
    json.dump(release, f, ensure_ascii=False, indent=2)
    f.write("\n")
PY
  log "RELEASE.json 已生成"
}

# ---------------------------------------------------------------------------
# 10. assemble_package — 组装发布包 tar.gz
# ---------------------------------------------------------------------------
assemble_package() {
  TMPDIR_BUILD="$(mktemp -d)"
  local pkg_dir="$TMPDIR_BUILD/medai-release-$SHA_SHORT"
  mkdir -p "$pkg_dir"

  log "组装发布包..."

  # images.tar
  save_images "$pkg_dir/images.tar"

  # RELEASE.json
  generate_release_json "$pkg_dir/RELEASE.json"

  # IMAGE_SIZE_REPORT.json — images.tar 实测大小与镜像别名去重视图
  generate_image_size_report "$pkg_dir/IMAGE_SIZE_REPORT.json" "$pkg_dir/images.tar"

  # docker-compose.prod.yml
  cp "$ROOT_DIR/docker-compose.prod.yml" "$pkg_dir/"

  # .env.production.template
  if [[ -f "$ROOT_DIR/.env.production.template" ]]; then
    cp "$ROOT_DIR/.env.production.template" "$pkg_dir/"
  fi

  # scripts/
  mkdir -p "$pkg_dir/scripts"
  # scripts/lib/ (sourced libraries — must be packaged or deploy scripts fail)
  if [[ -d "$ROOT_DIR/scripts/lib" ]]; then
    mkdir -p "$pkg_dir/scripts/lib"
    cp "$ROOT_DIR/scripts/lib/"*.sh "$pkg_dir/scripts/lib/"
  fi
  for script in deploy.sh deploy-main-fast.sh backup.sh restore.sh healthcheck.sh post-deploy-check.sh smoke-test.sh validate-bundles.sh sync-bundles.sh prepare-reranker-offline-assets.sh install-reranker-offline-assets.sh bootstrap-agent-runtime-db-role.sh validate_agent_runtime_offline_delivery.sh; do
    if [[ -f "$ROOT_DIR/scripts/$script" ]]; then
      cp "$ROOT_DIR/scripts/$script" "$pkg_dir/scripts/"
    fi
  done
  if [[ -n "$AGENT_RUNTIME_VALIDATION_DIR" && -d "$AGENT_RUNTIME_VALIDATION_DIR" ]]; then
    mkdir -p "$pkg_dir/validation-artifacts/agent-runtime-phase6"
    cp -r "$AGENT_RUNTIME_VALIDATION_DIR/." "$pkg_dir/validation-artifacts/agent-runtime-phase6/"
  fi
  # NOTE: import-seed.sh and verify.sh docker-cp scripts from
  # $DEPLOY_DIR/scripts into the backend container and run them there (audit
  # scripts, PR4 config-summary/index-integrity scripts), so every
  # container-run python script must be whitelisted here or the release is
  # broken. scripts/lib/import_seed_checks.py and merge_hospital_env.py are
  # NOT needed here: they run on the HOST from the delivery dir
  # ($SCRIPT_DIR/lib), packaged by prepare_hospital_offline_delivery.sh
  # (.env.production is only ever generated on the host, never in containers).
  for script in import_seed.py reindex_kb.py init_qdrant.py runtime_seed_lib.py export_runtime_seed.py import_runtime_seed.py validate_runtime_seed.py report_runtime_seed_gaps.py audit_runtime_seed_replace_scope.py audit_offline_schema_compatibility.py check_retrieval_index_integrity.py report_effective_offline_config.py report_external_api_readiness.py external_api_smoke.py run_yibao_appeal_regression.py; do
    if [[ -f "$ROOT_DIR/scripts/$script" ]]; then
      cp "$ROOT_DIR/scripts/$script" "$pkg_dir/scripts/"
    fi
  done

  # Deterministic business regression assets. These are intentionally small and
  # let the offline acceptance harness prove the packaged yibao scripts still
  # satisfy the reviewed product assertions without real PHI/live data.
  if [[ -d "$ROOT_DIR/tasks/regression/yibao-appeal" ]]; then
    mkdir -p "$pkg_dir/tasks/regression/yibao-appeal"
    cp -r "$ROOT_DIR/tasks/regression/yibao-appeal/." "$pkg_dir/tasks/regression/yibao-appeal/"
  fi
  if [[ -d "$ROOT_DIR/backend/app/data/skill_templates/yibao_appeal/scripts" ]]; then
    mkdir -p "$pkg_dir/backend/app/data/skill_templates/yibao_appeal/scripts"
    cp -r "$ROOT_DIR/backend/app/data/skill_templates/yibao_appeal/scripts/." "$pkg_dir/backend/app/data/skill_templates/yibao_appeal/scripts/"
  fi
  if [[ -d "$ROOT_DIR/backend/tests/skill_templates/yibao_audit" ]]; then
    mkdir -p "$pkg_dir/backend/tests/skill_templates/yibao_audit"
    cp -r "$ROOT_DIR/backend/tests/skill_templates/yibao_audit/." "$pkg_dir/backend/tests/skill_templates/yibao_audit/"
  fi

  # infra/nginx/
  if [[ -d "$ROOT_DIR/infra/nginx" ]]; then
    mkdir -p "$pkg_dir/infra/nginx"
    cp -r "$ROOT_DIR/infra/nginx/." "$pkg_dir/infra/nginx/"
  fi

  # infra/nanobot/config/
  if [[ -d "$ROOT_DIR/infra/nanobot/config" ]]; then
    mkdir -p "$pkg_dir/infra/nanobot/config"
    cp -r "$ROOT_DIR/infra/nanobot/config/." "$pkg_dir/infra/nanobot/config/"
  fi

  # 打包
  mkdir -p "$ROOT_DIR/releases"
  local tarball="$ROOT_DIR/releases/medai-release-${SHA_SHORT}.tar.gz"
  tar -czf "$tarball" -C "$TMPDIR_BUILD" "medai-release-$SHA_SHORT"

  # Sidecar provenance: a copy of RELEASE.json next to the tarball so the
  # offline-delivery prep step can read the real git sha / image_tag WITHOUT
  # decompressing the multi-GB tarball to reach the in-package RELEASE.json.
  # prepare_hospital_offline_delivery.sh reads "<tarball-without-.tar.gz>.RELEASE.json".
  cp "$pkg_dir/RELEASE.json" "${tarball%.tar.gz}.RELEASE.json"
  # Keep the measured image-size report beside the multi-GB archive so operators
  # can compare releases without extracting the package first.
  cp "$pkg_dir/IMAGE_SIZE_REPORT.json" "${tarball%.tar.gz}.IMAGE_SIZE_REPORT.json"

  local size_mb
  size_mb="$(du -m "$tarball" | cut -f1)"
  log "发布包已生成: $tarball (${size_mb}MB)"
  log "  provenance sidecar: ${tarball%.tar.gz}.RELEASE.json"
  log "  image size sidecar: ${tarball%.tar.gz}.IMAGE_SIZE_REPORT.json"
}

# ---------------------------------------------------------------------------
# 11. main — 编排全流程
# ---------------------------------------------------------------------------
main() {
  local git_ref="${1:-HEAD}"

  log "========================================="
  log "MedAI 离线发布包构建"
  log "========================================="

  check_prereqs
  resolve_git_ref "$git_ref"

  build_skill_runtime
  prepare_agent_runtime_base
  build_images
  verify_reranker_image
  pull_infra_images
  assemble_package

  log "========================================="
  log "构建完成！"
  log "========================================="
  log "  Git SHA:   $SHA_FULL"
  log "  短 SHA:    $SHA_SHORT"
  log "  分支:      $BRANCH"
  log "  镜像标签:  $SHA_SHORT"
  log "  发布包:    releases/medai-release-${SHA_SHORT}.tar.gz"
  log "========================================="
}

main "$@"
