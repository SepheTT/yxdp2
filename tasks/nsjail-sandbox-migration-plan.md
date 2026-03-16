# nsjail 沙盒迁移方案 v12

> 状态：待评审（第十二轮 Codex 评审后修订）
> 日期：2026-03-16
> 定位：Linux 原生部署的候选方案。非 Linux 保留 Docker fallback。生产切换需安全评审。

## 修订历史

| 版本 | 核心修订 |
|------|---------|
| v11→v12 | OLD_VERSION 采集（P1）、sandbox_start_ms 改 adapter 层（P1）、灰度分组写入 trace（P1）、cron source env（P1）、checksum cd basename（P1）、CI 前提同步 + DEBUG canary + 编号修正（P2） |
| v10→v11 | canary 成功/回滚分离（P0）、PoC 步骤重排（P1）、观测脚本补全指标（P1）、支持矩阵补 subgid（P1）、canary 安装主体 system（P1）、strict 请求级错误修正（P2）、canary 改完整脚本（P2）、trace schema 冻结（P2） |
| v9→v10 | sandbox_image 限制改按 effective backend（P1）、canary token 纳入受管配置（P1）、subgid + backend 用户检查（P1）、rootfs checksum（P1）、canary 超时 exit 1（P2）、灰度采集最小实现（P2） |
| v8→v9 | canary runbook 补认证/feature-flag 前提（P1）、构建机限定 Linux（P1）、canary 技能改受管种子数据（P1）、jq 路径修正（P2）、PoC /skill 夹具（P2）、Studio 文案三处定位（P2） |
| v7→v8 | runtime_status 语义冻结为发布时校验（P1）、canary API 改真实接口（P1）、CI 强制 strict（P1）、preflight 完整决策表（P1）、重启规则泛化（P2）、Studio /skill 正文补充（P2）、docs 同步纳入计划（P2） |
| v6→v7 | /skill 挂载合同补齐（P0）、rootfs 升级后 re-preflight（P1）、exit-code 纳入 PoC 冻结（P1）、构建/部署目录分离（P1）、resolve 错误语义统一（P1）、janitor find 括号修正（P2）、cron 用户 root（P2）、Studio /skill 文案（P2）、capability 措辞收紧（P2） |
| v5→v6 | Phase 0 恢复、rootfs 切换重启、janitor 补完、resolve_effective_backend、安全差异 |
| v4→v5 | 路径映射下沉 adapter（P0）、sandbox_image 限默认值、rootfs digest pin、启动 readiness |

## 1. 分阶段目标

| 阶段 | 目标 | 门禁 |
|------|------|------|
| Phase 0: PoC | Linux 稳定运行 nsjail | 13 项检查全通过 |
| Phase 1: 代码迁移 | adapter + 工厂 + fallback | 回归全通过 |
| Phase 2: 灰度 | 实例池切流 | 7 天观测达标（§12） |
| Phase 3: 默认切换 | 生产默认 nsjail | 安全评审通过（§6） |

性能目标（降低 sandbox 开销）：启动 ~1.5s → <50ms，内存 ~500MB → ~100MB/沙盒。

## 2. 支持矩阵

| 环境 | nsjail | 默认后端 | fallback |
|------|--------|---------|---------|
| 本地 macOS | ❌ | Docker | 自动 + warning |
| Compose 无特权 | ❌ | Docker | 自动 + warning |
| CI（自托管 Linux, privileged, subuid/subgid, uidmap/gidmap, 按 backend 用户配置） | ✅ | nsjail | strict: 不 fallback |
| 生产 Linux 原生 | ✅ | Phase 2+: nsjail | strict: 不 fallback |

## 3. Phase 0: PoC 验证门

### 3.1 宿主机准备

```bash
# 1. nsjail >= 3.1
apt install -y nsjail || (git clone https://github.com/google/nsjail && cd nsjail && make && cp nsjail /usr/local/bin/)

# 2. user namespace + uidmap/gidmap
sysctl user.max_user_namespaces  # > 0
apt install -y uidmap

# 检查实际 backend 运行用户（不是当前登录用户）
BACKEND_USER=$(systemctl show backend -p User --value 2>/dev/null || echo "$(whoami)")
grep "$BACKEND_USER" /etc/subuid   # 需有 subordinate UID 范围
grep "$BACKEND_USER" /etc/subgid   # 需有 subordinate GID 范围
# 如缺失，添加：
# echo "$BACKEND_USER:100000:65536" >> /etc/subuid
# echo "$BACKEND_USER:100000:65536" >> /etc/subgid

# 3. nsjail cfg（必须在 runnable 验证之前）
mkdir -p /etc/nsjail
cp infra/nsjail/skill-sandbox.cfg /etc/nsjail/

# 4. rootfs（必须在 runnable 验证之前，见 §9 构建流程）
sha256sum -c skill-runtime-$VERSION.tar.gz.sha256
tar xzf skill-runtime-$VERSION.tar.gz -C /opt/
ln -sfn /opt/skill-runtime-$VERSION /opt/skill-runtime

# 5. 最小 runnable 验证（以 backend 用户身份，cfg + rootfs 都已就绪）
sudo -u "$BACKEND_USER" nsjail --config /etc/nsjail/skill-sandbox.cfg \
  --bindmount_ro /opt/skill-runtime:/ --bindmount /tmp:/work --bindmount /tmp:/output \
  --bindmount_ro /tmp:/input -- /bin/true

# 6. janitor cron（覆盖写，幂等，以 root 运行）
cat > /etc/cron.hourly/sandbox-janitor << 'CRON'
#!/bin/bash
COUNT=$(find /tmp -maxdepth 1 \( -name "sandbox-work-*" -o -name "sandbox-output-*" \) | wc -l)
find /tmp -maxdepth 1 \( -name "sandbox-work-*" -o -name "sandbox-output-*" \) -mmin +180 -exec rm -rf {} +
REMAINING=$(find /tmp -maxdepth 1 \( -name "sandbox-work-*" -o -name "sandbox-output-*" \) | wc -l)
CLEANED=$(( COUNT - REMAINING ))
[ "$CLEANED" -gt 0 ] && logger -t sandbox-janitor "cleaned $CLEANED dirs"
[ "$CLEANED" -gt 50 ] && logger -t sandbox-janitor -p user.warning "cleaned $CLEANED dirs (>50, possible leak)"
CRON
chmod +x /etc/cron.hourly/sandbox-janitor
```

janitor 以 root 运行（`/etc/cron.hourly` 标准行为）。backend 进程创建的 tempdir 对 root 可删。

### 3.2 检查项

| # | 检查 | 通过条件 |
|---|------|---------|
| 1 | nsjail 版本 | >= 3.1 |
| 2 | cgroup | `stat -fc %T /sys/fs/cgroup/` 输出 cgroup2fs 或 tmpfs |
| 3 | user namespace | 沙盒内 `id` 输出 uid=1000 |
| 4 | Python + 包 | `python3 -c "import duckdb,pandas,openpyxl; print('ok')"` |
| 5 | Node | `node -e "console.log('ok')"` |
| 6 | /input 只读 | `touch /input/test` → Permission denied |
| 7 | /work 跨步骤 | 步骤 1 写 → 步骤 2 读 |
| 8 | /output 收集 | 沙盒写 → 宿主机读 |
| 9 | /skill 只读 | 准备最小 bundle：`mkdir -p /tmp/test-skill && echo "hello" > /tmp/test-skill/test.txt`，挂载 `--bindmount_ro /tmp/test-skill:/skill`，沙盒内 `cat /skill/test.txt` 成功 + `touch /skill/x` 失败 |
| 10 | 网络隔离 | 网络请求失败 |
| 11 | 超时 | `--time_limit 2` + `sleep 10` → **记录实际 returncode** |
| 12 | OOM | `--cgroup_mem_max 67108864` + 128MB → **记录实际 returncode** |
| 13 | 文件权限 | 产出文件 backend 用户可读写 |

**#11/#12 额外要求**：记录 nsjail 在超时/OOM 时的实际 returncode，用于冻结 `_classify_exit()` 的映射规则。不假设固定值，以 PoC 实测结果为准。

## 4. 路径映射与挂载合同（冻结）

### 4.1 路径映射下沉

`_to_host_path()` 在 adapter 内部，调用方只传原始路径。

### 4.2 NsjailSandboxSession 挂载合同

```python
def execute_command(self, command: str, timeout: int = 30) -> tuple[int, str, str]:
    cmd = [
        self.nsjail_bin,
        "--config", self.nsjail_cfg,
        "--time_limit", str(min(timeout, self.timeout)),
        # rootfs（只读）
        "--bindmount_ro", f"{self.rootfs}:/",
        # 运行时挂载
        "--bindmount_ro", f"{self.input_dir}:/input",
        "--bindmount", f"{str(self._work_dir)}:/work",
        "--bindmount", f"{str(self._output_dir)}:/output",
    ]
    # bundle 目录（只读，仅在有 skill_dir 时挂载）
    if self.skill_dir:
        cmd.extend(["--bindmount_ro", f"{self.skill_dir}:/skill"])
    # 网络
    if not self.network_disabled:
        cmd.extend(["--disable_clone_newnet"])
    # 资源限制
    ...
    cmd.extend(["--", "sh", "-c", command])
```

**5 个挂载点**：

| 沙盒路径 | 读写 | 来源 | 必须 |
|---------|------|------|------|
| `/` | 只读 | `settings.nsjail_rootfs` | 是 |
| `/input` | 只读 | `input_dir`（stage_input_files 产出） | 是 |
| `/work` | 读写 | tempdir（`_work_dir`） | 是 |
| `/output` | 读写 | tempdir（`_output_dir`） | 是 |
| `/skill` | 只读 | `skill_dir`（bundle_root_path） | 有 bundle 时 |

与 Docker 现有挂载完全对应（`-v input:/input:ro`, `-v skill:/skill:ro`）。

## 5. `resolve_effective_backend()` 与错误语义

### 5.1 统一入口

```python
_effective_backend: str | None = None

def resolve_effective_backend() -> str:
    """进程级缓存。只判断后端可用性，不抛异常。"""
    global _effective_backend
    if _effective_backend is not None:
        return _effective_backend
    settings = get_settings()
    if settings.sandbox_backend == "nsjail":
        if sys.platform == "linux" and _check_nsjail_runnable():
            _effective_backend = "nsjail"
            return "nsjail"
        # 不可用
        _effective_backend = "docker"
        return "docker"
    _effective_backend = "docker"
    return "docker"
```

### 5.2 各入口的行为（完整决策表）

`resolve_effective_backend()` 只返回 `"nsjail"` 或 `"docker"`，不抛异常。各入口根据 effective backend 决定行为：

| configured | effective | strict | 入口 | 行为 |
|-----------|-----------|--------|------|------|
| nsjail | nsjail | * | startup | 正常启动 |
| nsjail | nsjail | * | preflight | 跑 `_nsjail_preflight()` |
| nsjail | nsjail | * | 运行时 | 创建 NsjailSession |
| nsjail | docker | true | startup | **raise RuntimeError → 进程中止** |
| nsjail | docker | true | preflight | 不会到达（进程已中止） |
| nsjail | docker | true | 运行时 | 不会到达（进程已中止） |
| nsjail | docker | false | startup | warning 日志 |
| nsjail | docker | false | preflight | **跑 Docker preflight**（docker image inspect + Node probe）+ 附加 warning |
| nsjail | docker | false | 运行时 | 创建 DockerSession |
| docker | docker | * | 全部 | 现有行为不变 |

**关键**：fallback 到 Docker 时，preflight **仍然执行完整 Docker 校验**（不是只记 warning 跳过）。

## 6. 安全差异与 Phase 3 条件

### 6.1 差异

| 维度 | Docker + gVisor（当前基线） | nsjail（当前） | 差异 |
|------|--------------------------|---------------|------|
| 系统调用 | gVisor 内核级拦截 | **未启用 seccomp** | 高风险 |
| 内核 | 独立内核 | 共享宿主内核 | 中风险 |
| Capability | gVisor 额外隔离层限制 | **未显式限制** | 中风险 |
| 文件/网络/PID/资源 | namespace + cgroup | 等效 | 低 |

### 6.2 Phase 3 必须满足

- seccomp 白名单覆盖 Python/Node 最小 syscall
- 显式 drop 非必要 capability
- Phase 2 灰度 7 天无安全事件
- 安全团队签字

**满足前 Docker + gVisor 保持生产基线。**

## 7. `sandbox_image` 语义（冻结）

Docker 模式（effective=docker）：直接用作 `docker run` 镜像名，支持自定义值。
nsjail 模式（**effective**=nsjail）：仅允许 `skill-runtime:latest`，非默认 → preflight 422。

**关键**：判断条件是 `resolve_effective_backend()` 的结果，不是 `settings.sandbox_backend`。non-strict fallback 到 Docker 时不触发此限制。

Studio 文案更新：sandbox_image 说明 + `allowed_paths` 示例补 `/skill`。

## 8. rootfs 契约

### 8.1 布局

```
{rootfs}/usr/local/bin/python3
{rootfs}/usr/local/lib/python3.11/site-packages/
{rootfs}/usr/bin/node
{rootfs}/.rootfs_manifest
```

### 8.2 Preflight

直接在 rootfs 内执行验证（`_nsjail_exec` 用 `--bindmount_ro {rootfs}:/` 注入），不猜路径。

## 9. rootfs 构建与发布

**构建机**（必须 Linux——脚本含 nsjail smoke test，macOS 不可用）：

```bash
#!/bin/bash
# infra/nsjail/build-rootfs.sh — 需 docker 权限
set -euo pipefail

IMAGE="${1:-skill-runtime:latest}"  # 支持 IMAGE@sha256:...
OUTPUT_DIR="${2:-.}"                 # 默认当前目录（构建机不写 /opt）
NSJAIL_CFG="${NSJAIL_CFG:-$(dirname "$0")/skill-sandbox.cfg}"

DIGEST=$(docker inspect --format '{{.Id}}' "$IMAGE")
VERSION=$(echo "$DIGEST" | cut -c8-19)
TARGET="$OUTPUT_DIR/skill-runtime-$VERSION"

CID=$(docker create "$IMAGE")
trap "docker rm $CID 2>/dev/null" EXIT
mkdir -p "$TARGET"
docker export "$CID" | tar -C "$TARGET" -xf -

# Manifest
docker run --rm "$IMAGE" python3 --version > "$TARGET/.rootfs_manifest" 2>&1
docker run --rm "$IMAGE" node --version >> "$TARGET/.rootfs_manifest" 2>&1
echo "source=$IMAGE digest=$DIGEST build=$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$TARGET/.rootfs_manifest"

# Smoke test（挂载 $TARGET，不经过软链接）
mkdir -p /tmp/nsjail-smoke-{work,output,input,skill}
nsjail --config "$NSJAIL_CFG" \
  --bindmount_ro "$TARGET:/" --bindmount_ro /tmp/nsjail-smoke-input:/input \
  --bindmount_ro /tmp/nsjail-smoke-skill:/skill \
  --bindmount /tmp/nsjail-smoke-work:/work --bindmount /tmp/nsjail-smoke-output:/output \
  -- python3 -c "import duckdb,pandas,openpyxl; print('python ok')" \
  || { echo "FAILED"; rm -rf "$TARGET"; exit 1; }
nsjail --config "$NSJAIL_CFG" \
  --bindmount_ro "$TARGET:/" --bindmount_ro /tmp/nsjail-smoke-input:/input \
  --bindmount_ro /tmp/nsjail-smoke-skill:/skill \
  --bindmount /tmp/nsjail-smoke-work:/work --bindmount /tmp/nsjail-smoke-output:/output \
  -- node -e "console.log('node ok')" \
  || { echo "FAILED"; rm -rf "$TARGET"; exit 1; }
rm -rf /tmp/nsjail-smoke-{work,output,input,skill}

# 打包 + checksum（cd 确保 .sha256 里只有 basename，可搬运）
tar czf "$OUTPUT_DIR/skill-runtime-$VERSION.tar.gz" -C "$OUTPUT_DIR" "skill-runtime-$VERSION"
(cd "$OUTPUT_DIR" && sha256sum "skill-runtime-$VERSION.tar.gz" > "skill-runtime-$VERSION.tar.gz.sha256")
rm -rf "$TARGET"
echo "Artifact: skill-runtime-$VERSION.tar.gz"
echo "Checksum: $(cat "$OUTPUT_DIR/skill-runtime-$VERSION.tar.gz.sha256")"
```

**目标机部署**（需 root 写 /opt）：

```bash
# 校验完整性
cd /path/to/artifacts  # 构建产物所在目录
sha256sum -c skill-runtime-$VERSION.tar.gz.sha256 || { echo "CHECKSUM FAILED"; exit 1; }

# 记录旧版本（回滚用）
OLD_VERSION=$(basename "$(readlink -f /opt/skill-runtime)" 2>/dev/null || echo "none")
echo "Old rootfs: $OLD_VERSION"

tar xzf skill-runtime-$VERSION.tar.gz -C /opt/
ln -sfn /opt/skill-runtime-$VERSION /opt/skill-runtime
# 清理旧版本（保留 2 个）
ls -dt /opt/skill-runtime-* | grep -v "\.tar\.gz" | tail -n +3 | xargs -r rm -rf
# !! 必须重启 backend !!
systemctl restart backend
```

**重启规则**：任何影响 nsjail 可用性的变更后都必须重启 backend。`resolve_effective_backend()` 和 `_check_nsjail_runnable()` 是进程级缓存，不支持热刷新。包括：rootfs 切换、nsjail 二进制升级、cfg 修改、宿主机权限修复。

### 9.1 `runtime_status` 语义（冻结）

**决策：`runtime_status` 仅代表"发布时 preflight 通过"，不是运行时全局真相。**

rootfs 是全局共享运行时，升级后不批量重跑已发布版本的 preflight——量大且大部分版本无变化。rootfs 升级靠独立 canary gate 验证兼容性。

### 9.2 rootfs 升级后的 canary 回归

#### 前提条件

- `FEATURE_GENERAL_ENGINE=true`（general-tasks API 需要此 flag，否则返回 404）
- 认证方式二选一：
  - 生产：`Authorization: Bearer <user_token>`（AUTH_USER_TOKENS 中配置的 token）
  - 本地/DEBUG：`AUTH_DEBUG_MODE=true` + `X-User-Id: canary`

#### 受管 canary 技能

canary 技能由运维维护，ID 固定写入环境配置：

```bash
# /etc/backend/canary.env（运维维护，权限 600）
CANARY_PYTHON_SKILL=<python deep_agent skill_id>
CANARY_NODE_SKILL=<node deep_agent skill_id>
CANARY_BUNDLE_SKILL=<带 /skill 的 deep_agent skill_id>
CANARY_USER_TOKEN=<AUTH_USER_TOKENS 中配置的某个 token>
CANARY_API=http://localhost:8000/api/v1
```

**安装主体**：canary 技能必须安装在 `system` 用户下（`skill_installs.user_id='system'`），确保任何调用用户都能执行。

#### 执行脚本

完整可复制脚本（成功/失败/回滚路径分离）：

```bash
#!/bin/bash
# infra/nsjail/canary-check.sh — rootfs 升级后执行
set -euo pipefail

source /etc/backend/canary.env
AUTH_HEADER="Authorization: Bearer $CANARY_USER_TOKEN"

run_canary() {
  local LABEL="$1" SKILL_ID="$2"
  echo "=== Canary: $LABEL ==="

  RUN_ID=$(curl -sf -X POST "$CANARY_API/general-tasks" \
    -H "Content-Type: application/json" -H "$AUTH_HEADER" \
    -d "{\"skill_id\": \"$SKILL_ID\", \"input_text\": \"canary test\"}" \
    | jq -r '.data.run_id')
  echo "  run_id: $RUN_ID"

  for i in $(seq 1 18); do
    STATUS=$(curl -sf "$CANARY_API/general-tasks/$RUN_ID" -H "$AUTH_HEADER" \
      | jq -r '.data.status')
    echo "  [$i] status: $STATUS"
    [ "$STATUS" = "success" ] && return 0
    [ "$STATUS" = "failed" ] && echo "FAILED" && return 1
    sleep 10
  done
  echo "TIMEOUT" && return 1
}

# 执行 3 个 canary
run_canary "Python"  "$CANARY_PYTHON_SKILL" || { echo ">>> CANARY FAILED, see rollback below"; exit 1; }
run_canary "Node"    "$CANARY_NODE_SKILL"   || { echo ">>> CANARY FAILED, see rollback below"; exit 1; }
run_canary "Bundle"  "$CANARY_BUNDLE_SKILL" || { echo ">>> CANARY FAILED, see rollback below"; exit 1; }

echo "=== ALL CANARY PASSED ==="
```

#### 成功后

无需额外操作，rootfs 已在线上生效。

#### 失败时回滚

```bash
# 单独执行（仅在 canary 失败时）
# OLD_VERSION 在部署步骤中已记录
ln -sfn /opt/$OLD_VERSION /opt/skill-runtime
systemctl restart backend
echo "Rolled back to $OLD_VERSION"
```

## 10. nsjail 配置

cfg（不含 rootfs mount）：见 `infra/nsjail/skill-sandbox.cfg`。rootfs/input/work/output/skill 全部由 adapter 运行时注入。所有路径走 `get_settings()`。

## 11. 清理

- 正常：`__exit__` 清 `_work_dir` + `_output_dir`
- 崩溃：cron janitor（§3.1 §5）每小时清 180 分钟前残留。以 root 运行，backend tempdir 对 root 可删
- OOM/超时结构化映射：`_classify_exit(returncode)` 基于 Phase 0 实测冻结的 returncode 映射，不做 stderr 文本匹配

```python
# 值由 Phase 0 #11/#12 实测后填入
_EXIT_MAP = {
    # 137: "oom",   ← Phase 0 实测 OOM 的实际 returncode
    # 109: "timeout", ← Phase 0 实测超时的实际 returncode
}

def _classify_exit(returncode: int) -> str:
    return _EXIT_MAP.get(returncode, "error" if returncode != 0 else "success")
```

## 12. 灰度

实例池切流，`SANDBOX_NSJAIL_STRICT=true`。

**7 天达标判定**：
- 最小样本：灰度 >= 100 次 deep_agent 执行
- 0 个 P0/P1 事件
- 所有指标在阈值内

**指标**：

| 指标 | 来源 | 阈值 |
|------|------|------|
| 启动 P95 | `agent_trace_json.sandbox_start_ms` | > 200ms |
| 失败率 | `general_runs.status='failed'` | 灰度 > 稳定 5% |
| OOM | `agent_trace_json.sandbox_exit_reason='oom'` | > 5/天 |
| 超时 | `agent_trace_json.sandbox_exit_reason='timeout'` | > 10% |
| janitor | syslog `sandbox-janitor` | 单次 > 50 |

**agent_trace_json 新增字段（冻结）**：

```json
{
  "steps": [...],
  "total_llm_calls": 3,
  "total_duration_ms": 5000,
  "sandbox_start_ms": 45,
  "sandbox_exit_reason": "success",
  "sandbox_backend": "nsjail"
}
```

- `sandbox_start_ms`：`SandboxSession.__enter__` 内部耗时（Docker: docker run 完成；nsjail: tempdir 创建）。纯 adapter 层测量，**不包含 LLM 调用或 prompt 构建时间**
- `sandbox_exit_reason`：`_classify_exit()` 的返回值（success/oom/timeout/error）
- `sandbox_backend`：`resolve_effective_backend()` 的结果（"nsjail" 或 "docker"），用于灰度 vs 稳定池分组对比

**最小采集实现**：cron SQL 查询，按 `sandbox_backend` 分组对比灰度 vs 稳定池。

```bash
cat > /etc/cron.daily/sandbox-metrics-report << 'METRICS'
#!/bin/bash
# 读取 backend 环境（与应用进程共享同一份 .env）
ENV_FILE="${BACKEND_ENV_FILE:-/etc/backend/backend.env}"
[ -f "$ENV_FILE" ] && set -a && source "$ENV_FILE" && set +a
PG="${PG_DSN:-postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review}"

psql "$PG" -c "
SELECT
  agent_trace_json::json->>'sandbox_backend' AS backend,
  count(*) AS total,
  count(*) FILTER (WHERE status='failed') AS failed,
  round(count(*) FILTER (WHERE status='failed')::numeric / NULLIF(count(*),0) * 100, 1) AS fail_pct,
  percentile_cont(0.95) WITHIN GROUP (
    ORDER BY (agent_trace_json::json->>'sandbox_start_ms')::int
  ) FILTER (WHERE agent_trace_json::json->>'sandbox_start_ms' IS NOT NULL) AS p95_start_ms,
  count(*) FILTER (WHERE agent_trace_json::json->>'sandbox_exit_reason' = 'oom') AS oom_count,
  count(*) FILTER (WHERE agent_trace_json::json->>'sandbox_exit_reason' = 'timeout') AS timeout_count
FROM general_runs
WHERE created_at > now() - interval '24 hours'
  AND agent_trace_json IS NOT NULL
GROUP BY agent_trace_json::json->>'sandbox_backend';
" | logger -t sandbox-metrics

journalctl -t sandbox-janitor --since "24 hours ago" --no-pager | logger -t sandbox-metrics-janitor
METRICS
chmod +x /etc/cron.daily/sandbox-metrics-report
```

**7 天汇总**：改 `interval '7 days'`。灰度 vs 稳定对比直接按 `sandbox_backend` 字段分组，无需依赖 hostname。

## 13. 代码改动

| 文件 | 改动 |
|------|------|
| `sandbox_backend_adapter.py` | **重写**：基类 + NsjailSession（含 /skill 挂载）+ DockerSession（内置 _to_host_path）+ resolve_effective_backend + _classify_exit |
| `general_agent_runtime_service.py` | 删调用方 `_to_host_path`，import → `create_sandbox_session`，trace 埋点：sandbox_start_ms（adapter 层）+ sandbox_exit_reason + sandbox_backend |
| `skill_service.py` | preflight 用 `resolve_effective_backend()`，nsjail: `_nsjail_preflight()` + sandbox_image 限制 |
| `skill_test.py` | 同 preflight |
| `config.py` | 新增 sandbox_backend, sandbox_nsjail_strict, nsjail_bin, nsjail_cfg, nsjail_rootfs |
| `main.py` | lifespan readiness check |
| `skill_studio.py` | 三处文案同步：① 沙箱环境正文补"/skill（只读，有 bundle 时）" ② allowed_paths 示例加 "/skill" ③ sandbox_image 说明改"当前仅支持 skill-runtime:latest" |
| `docs/skill-deepagents-llmsandbox.md` | 标注"当前基线为 Docker + gVisor；nsjail 候选方案见 tasks/nsjail-sandbox-migration-plan.md" |
| `infra/nsjail/skill-sandbox.cfg` | **新增** |
| `infra/nsjail/build-rootfs.sh` | **新增** |
| `tests/unit/test_sandbox_adapter.py` | **新增** |
| `tests/unit/test_deep_agent_runtime.py` | 扩展 |

不改：docker-compose.yml docker.sock（nanobot 需要）、compatibility_scanner.py、github_import_service.py。

## 14. 回退

### Linux 原生

编辑 backend 环境配置，将 `SANDBOX_BACKEND` 改为 `docker`。确认 Docker 可用。重启 backend。验证。

### Compose

编辑 `backend/.env`，将 `SANDBOX_BACKEND` 改为 `docker`。`docker-compose restart backend`。验证 `docker-compose logs backend`。

## 15. 错误模型

| 场景 | 码 | 文案 |
|------|---|------|
| nsjail 不可用 + strict（startup） | 进程中止 | RuntimeError |
| nsjail 不可用 + strict（请求，仅启动后配置被破坏时） | 500 | sandbox backend unavailable（正常情况下 startup 已拦截，此为防御性兜底） |
| nsjail 不可用 + non-strict | — | fallback Docker + warning 日志 |
| rootfs 缺失 | 500 | sandbox runtime not configured |
| preflight 失败 | 422 | deep_agent runtime check failed |
| 非默认 sandbox_image + nsjail | 422 | nsjail 仅支持默认运行时 |
| OOM | 500 | sandbox execution failed: out of memory |
| 超时 | 408 | sandbox execution timed out |

## 16. 测试

### 自动化

| 测试 | 覆盖 |
|------|------|
| NsjailSession 挂载合同：rootfs + input + work + output + skill | 验证完整 nsjail 命令行 |
| NsjailSession 无 skill_dir 时不挂 /skill | 条件挂载 |
| DockerSession 内置 _to_host_path | 路径映射在 adapter |
| resolve_effective_backend 缓存 | 两次调用一致 |
| 工厂 non-strict fallback → Docker 路径正确 | fallback 后仍映射 |
| 工厂 strict + 不可用 → RuntimeError | 灰度不降级 |
| __exit__ 清理 work + output | rmtree 两目录 |
| _classify_exit 映射 | 按 PoC 冻结值 |
| nsjail preflight | mock 成功/失败 |
| nsjail + 非默认 image → 422 | 拒绝 |
| resolve 在 preflight/test/startup 三入口一致 | 同一个函数 |

### 手工

| # | 场景 | 预期 |
|---|------|------|
| 1 | Python skill | 正确 |
| 2 | Node skill | 正确 |
| 3 | **带 bundle(/skill) 的 skill** | /skill 只读可访问 |
| 4 | 带 artifact | /output 收集 |
| 5 | 超时/OOM | 终止 + 结构化原因 |
| 6 | macOS | Docker fallback |
| 7 | 回退 Docker | 正常 |
| 8 | strict + 不可用 | 启动失败 |
| 9 | rootfs 切换 + 重启 + canary | re-check + 回归 |

### CI 集成

自托管 Linux runner，需满足完整前提（与支持矩阵一致）：`--privileged` 或 `CAP_SYS_ADMIN+CAP_NET_ADMIN`，subuid/subgid 配置，uidmap/gidmap 安装，按 CI 运行用户配置。

**环境变量**（CI 必须显式设置）：
```
SANDBOX_BACKEND=nsjail
SANDBOX_NSJAIL_STRICT=true
```

**集成测试开头断言**：
```python
from app.services.sandbox_backend_adapter import resolve_effective_backend
assert resolve_effective_backend() == "nsjail", "CI must run nsjail, not Docker fallback"
```

测试项：Python/Node/bundle skill/artifact/preflight。

### DEBUG 模式 canary（本地/预发）

```bash
# AUTH_DEBUG_MODE=true 时，用 X-User-Id 替代 Bearer token
AUTH_HEADER="X-User-Id: canary"
# 其余与 canary-check.sh 相同，替换 AUTH_HEADER 即可
```
