# Plan v4: macOS 上 nsjail 开发测试环境

> 基于三轮 Codex 评审修订。目标是给 macOS 开发者提供一个可复现、fail-closed 的 nsjail 验证模式，便于后续交给 Claude 做方案评审。

## Context

nsjail 依赖 Linux 内核特性，macOS 无法原生运行。本方案的思路是在 macOS 上使用本地 Linux 容器虚拟化环境承载 `backend-nsjail`，让 deep_agent 运行时真正走 `NsjailSandboxSession`，而不是 Docker fallback。

**本方案当前已验证的参考运行时**：
- macOS 15.4
- Colima 0.8.1
- Docker 27.5.1

**本方案不在当前文档中宣称已验证 Docker Desktop。** 如果团队使用 Docker Desktop，需要先用下文 Feasibility Gate 原样复测，通过后再沿用本方案。

本方案的核心要求只有一条：

**nsjail-dev 模式必须 fail-closed。**  
如果 nsjail 不可用，服务直接启动失败或运行时报错，不允许静默继续走 Docker。

---

## 0. 作用域与非目标

### 本期范围

- backend-only 验证模式
- 通过容器内 Python 验证脚本和公开健康检查验证 nsjail 路径
- 验证内容覆盖：
  - `resolve_effective_backend()`
  - `_check_nsjail_runnable()`
  - `NsjailSandboxSession.execute_command()`
  - `classify_exit()`
  - `general_agent_runtime_service.run_deep_agent()`

### 明确不在本期范围

- frontend / hmac-proxy 联动验证
- 生产部署方案
- seccomp 策略设计
- 多镜像 deep_agent 运行时兼容性
- 自定义 sandbox 包管理与 nsjail-dev 的完全一致性验证

### 运行边界

- `frontend` / `hmac-proxy` 在该模式下**不保证可用**
  - 它们仍硬编码依赖 compose 服务名 `backend`
  - `backend-nsjail` 不会自动接管该服务名
- 该模式只保证：
  - `backend-nsjail` 自身启动
  - 容器内验证脚本可执行
  - 本机可直连 `http://localhost:8000/health`

### 安全边界

- `privileged: true` + `cgroupns: host` 仅允许出现在本地单机开发环境
- 不可复制到共享开发机
- 不可复制到生产环境

---

## 1. Fail-Closed 合同

### 1.1 现有代码的真实行为

当前代码里，`resolve_effective_backend()` 在 `SANDBOX_BACKEND=nsjail` 且 nsjail probe 失败时：

- 如果 Docker 可用，会返回 `"docker"`
- 如果 Docker 不可用，会返回 `"none"`

也就是说，**strict 模式不会修改 resolver 的返回值语义**。

strict 模式真正的 fail-closed 发生在两个位置：

- `app.main.startup()`
  - 如果 effective backend 是 `"docker"` 且 `SANDBOX_NSJAIL_STRICT=true`，启动直接 `raise RuntimeError`
- `create_sandbox_session()`
  - 如果 configured=nsjail、effective=docker 且 strict=true，运行时直接 `raise RuntimeError`

### 1.2 本方案的决策

**不修改 `resolve_effective_backend()` 的现有语义。**

nsjail-dev 的 fail-closed 依赖：

- `SANDBOX_BACKEND=nsjail`
- `SANDBOX_NSJAIL_STRICT=true`
- startup guard
- runtime guard

**因此该模式的预期行为是：**

- nsjail 可用：服务正常启动，后续执行走 nsjail
- nsjail 不可用但 Docker 可用：服务启动失败，不会继续提供一个 Docker 版的“伪 nsjail-dev”
- nsjail 和 Docker 都不可用：服务启动失败

---

## 2. Feasibility Gate

### 2.1 参考环境

- macOS 15.4
- Colima 0.8.1
- Docker 27.5.1

### 2.2 复现命令

在 macOS 主机执行：

```bash
docker run --rm --privileged --cgroupns=host debian:bookworm bash -c '
  apt-get update -qq
  apt-get install -y -qq git build-essential pkg-config \
    libprotobuf-dev protobuf-compiler libnl-route-3-dev flex bison
  cd /tmp
  git clone --depth 1 https://github.com/google/nsjail.git
  cd nsjail
  make -j$(nproc)

  echo "=== namespace + cgroupv2 test ==="
  /tmp/nsjail/nsjail --mode o --chroot / --disable_proc \
    --use_cgroupv2 --cgroupv2_mount /sys/fs/cgroup \
    --cgroup_mem_max 536870912 --cgroup_cpu_ms_per_sec 1000 \
    --time_limit 5 -- /bin/echo PASS 2>&1
'
```

### 2.3 已记录输出

```text
Setting 'memory.max' to '536870912'
Setting 'cpu.max' to '1000000 1000000'
Executing '/bin/echo' for '[STANDALONE MODE]'
PASS
pid=4984 ([STANDALONE MODE]) exited with status: 0, (PIDs left: 0)
```

### 2.4 结论

| 特性 | 结果 | 必需条件 |
|------|------|----------|
| namespace 创建 | PASS | `--privileged` |
| `/proc` 挂载 | PASS | `--privileged` |
| cgroup v2 memory.max | PASS | `--privileged --cgroupns=host` + `--use_cgroupv2` |
| cgroup v2 cpu.max | PASS | 同上 |

### 2.5 已知失败配置

- 仅 `--cap-add SYS_ADMIN`，不加 `--privileged`：失败
- 不加 `--cgroupns=host`：失败
- 不加 `--use_cgroupv2`：失败

---

## 3. 代码与配置改动

### 3.1 `infra/nsjail/skill-sandbox.cfg`

追加 cgroup v2 配置：

```protobuf
# ── cgroup v2 (required for Colima/Docker-on-mac verification) ──
use_cgroupv2: true
cgroupv2_mount: "/sys/fs/cgroup"
```

这是当前计划中**唯一必须修改的 nsjail cfg 项**。

### 3.2 `backend/app/services/sandbox_backend_adapter.py`

**本期不改 resolver 语义。**

原因：

- 现有 strict 守卫已足以实现 fail-closed
- 修改 resolver 语义会波及当前 Docker fallback 的其他使用场景
- 本期目标是增加 macOS 开发验证模式，不是重构 backend resolution contract

`execute_command()` 与 `_check_nsjail_runnable()` 继续复用现有命令行参数：

- `--cgroup_mem_max`
- `--cgroup_cpu_ms_per_sec`

是否走 cgroup v2 由 cfg 中新增的：

- `use_cgroupv2: true`
- `cgroupv2_mount: "/sys/fs/cgroup"`

共同决定。

### 3.3 `backend/Dockerfile.nsjail-dev`

新增开发镜像，职责如下：

- 基于 repo 根上下文构建
- 安装 Docker CLI
  - 保留给 skill preflight / Node probe 使用
- 从源码编译 nsjail
- 将 `skill-runtime:latest` 整体复制到 `/opt/skill-runtime`
- 安装 backend Python 依赖
- 启动 `uvicorn --reload`

完整定义：

```dockerfile
# Sandbox nsjail development image.
# Verified on macOS + Colima. Fail-closed profile for backend-only testing.

FROM skill-runtime:latest AS rootfs

FROM python:3.11-slim

# Docker CLI (still needed for skill preflight/probe)
ARG TARGETARCH
RUN ARCH=$(case ${TARGETARCH:-$(dpkg --print-architecture)} in \
      amd64) echo x86_64 ;; \
      arm64) echo aarch64 ;; \
      *) echo x86_64 ;; \
    esac) && \
    pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn httpx && \
    python3 -c "import httpx,sys,tarfile,io; \
      url=f'https://download.docker.com/linux/static/stable/{sys.argv[1]}/docker-27.5.1.tgz'; \
      r=httpx.get(url,follow_redirects=True,timeout=60); \
      t=tarfile.open(fileobj=io.BytesIO(r.content)); \
      m=t.getmember('docker/docker'); \
      m.name='docker'; \
      t.extract(m,'/usr/local/bin')" "$ARCH" && \
    chmod +x /usr/local/bin/docker

# nsjail build deps + runtime deps
RUN apt-get update && apt-get install -y --no-install-recommends \
    git build-essential pkg-config libprotobuf-dev protobuf-compiler \
    libnl-route-3-dev flex bison ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Compile nsjail from source
RUN cd /tmp \
    && git clone --depth 1 https://github.com/google/nsjail.git \
    && cd nsjail \
    && make -j$(nproc) \
    && cp nsjail /usr/local/bin/ \
    && cd / \
    && rm -rf /tmp/nsjail

# Drop only build-time packages; keep protobuf/nl runtime libs
RUN apt-get purge -y git build-essential pkg-config flex bison \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Same Python dependency install shape as backend/Dockerfile
COPY backend/pyproject.toml ./
RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple --trusted-host pypi.tuna.tsinghua.edu.cn .

COPY --from=rootfs / /opt/skill-runtime/
COPY infra/nsjail/skill-sandbox.cfg /etc/nsjail/skill-sandbox.cfg
COPY backend/ .

CMD ["uvicorn", "app.main:app", "--reload", "--host", "0.0.0.0", "--port", "8000"]
```

### 3.4 `skill-runtime:latest` 的两条支持路径

#### 路径 A：与当前受管运行时保持一致（优先）

如果本地环境已经启用了 sandbox 包管理，并希望 nsjail-dev 验证的是**当前受管运行时**，则先在默认 Docker backend 下执行现有 rebuild 流程：

- 通过管理页面触发 rebuild，或
- 通过现有 backend + sandbox-build-worker 走 `sandbox_build_service`

该流程最终会把构建结果同时打到：

- 构建专用 tag
- `skill-runtime:latest`

随后再构建 `backend-nsjail`。

**这个路径是“与当前 active runtime 对齐”的首选路径。**

#### 路径 B：手工 bootstrap（仅默认包集合）

新增 `scripts/build-skill-runtime.sh` 作为**唯一手工 bootstrap 入口**。

它的行为是：

- 读取 `DEFAULT_PYTHON_PACKAGES`
- 读取 `DEFAULT_NPM_PACKAGES`
- 生成 `sandbox-requirements.txt`
- 生成 `sandbox-npm-packages.txt`
- 用 `backend/Dockerfile.sandbox` 构建 `skill-runtime:latest`

脚本内容：

```bash
#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."

TMPDIR=$(mktemp -d)
trap "rm -rf $TMPDIR" EXIT

python3 -c "
import sys; sys.path.insert(0, 'backend')
from app.services.sandbox_package_metadata import DEFAULT_PYTHON_PACKAGES, DEFAULT_NPM_PACKAGES
with open('$TMPDIR/sandbox-requirements.txt', 'w') as f:
    f.write('\n'.join(DEFAULT_PYTHON_PACKAGES) + '\n')
with open('$TMPDIR/sandbox-npm-packages.txt', 'w') as f:
    f.write('\n'.join(DEFAULT_NPM_PACKAGES) + '\n')
print(f'Generated: {len(DEFAULT_PYTHON_PACKAGES)} python, {len(DEFAULT_NPM_PACKAGES)} npm')
"

cp backend/Dockerfile.sandbox "$TMPDIR/"
docker build -f "$TMPDIR/Dockerfile.sandbox" -t skill-runtime:latest "$TMPDIR"
echo "Done: skill-runtime:latest"
```

**注意**：路径 B 只保证“默认包集合”的 `skill-runtime:latest`。  
如果当前系统已经通过包管理添加了额外依赖，路径 B 不保证与 active runtime 完全一致。

---

## 4. docker-compose 变更

### 4.1 `backend-nsjail`

实现方式：以当前 `backend` 服务为基线复制一份，并做如下明确改动：

- 服务名改为 `backend-nsjail`
- 增加 `profiles: ["nsjail-dev"]`
- `build.context` 改为 repo 根目录 `.`
- `build.dockerfile` 改为 `backend/Dockerfile.nsjail-dev`
- 增加：
  - `privileged: true`
  - `cgroupns: host`
- 强制覆盖沙箱相关环境变量：
  - `SANDBOX_BACKEND=nsjail`
  - `SANDBOX_NSJAIL_STRICT=true`
  - `SANDBOX_IMAGE=skill-runtime:latest`
  - `NSJAIL_BIN=/usr/local/bin/nsjail`
  - `NSJAIL_CFG=/etc/nsjail/skill-sandbox.cfg`
  - `NSJAIL_ROOTFS=/opt/skill-runtime`
- 保留现有 backend 的这些基础 wiring：
  - `depends_on`：`postgres`、`redis`、`qdrant`
  - `healthcheck`
  - `storage` 挂载
  - `docker.sock` 挂载
  - `nanobot_config` 挂载
  - 8000 端口映射
  - 非沙箱 feature env

**关键要求**：不要尝试“精简版 backend-nsjail”。它应尽量复制当前 `backend` 的基础运行形态，只替换与 nsjail 验证相关的部分。

### 4.2 `nsjail-verify`

新增独立的 profile 服务：

- 使用同一份 `backend/Dockerfile.nsjail-dev`
- 也使用：
  - `privileged: true`
  - `cgroupns: host`
- 入口改为：
  - `bash /etc/nsjail/poc-verify.sh`

### 4.3 运行注意事项

- `backend` 和 `backend-nsjail` 不能同时运行
- 切换到 nsjail-dev 前先执行：

```bash
docker compose stop backend
```

- 在 nsjail-dev 模式下：
  - 不运行 `frontend`
  - 不运行 `hmac-proxy`
  - 只做 backend-only 验证

---

## 5. 验收与验证

### 5.1 Gate 1: `poc-verify`

```bash
docker compose run --rm nsjail-verify
```

期望：

- 13/13 PASS

### 5.2 Gate 2: backend 启动 + strict 生效

```bash
docker compose stop backend
docker compose --profile nsjail-dev up backend-nsjail -d
curl -s http://localhost:8000/health
```

随后在容器内验证 effective backend 与包管理状态：

```bash
docker compose exec backend-nsjail python3 - <<'PY'
from app.services.sandbox_backend_adapter import resolve_effective_backend
from app.api.v1.settings import _sandbox_management_enabled

backend = resolve_effective_backend()
enabled, effective_backend, reason = _sandbox_management_enabled()

assert backend == "nsjail", backend
assert enabled is False, (enabled, effective_backend, reason)
assert effective_backend == "nsjail", (enabled, effective_backend, reason)

print("PASS: backend-nsjail started with effective backend = nsjail")
print("PASS: sandbox package management disabled under nsjail mode")
PY
```

如果 nsjail 不可用：

- 服务应直接启动失败，或
- 日志中出现 strict 拒绝信息并退出

**不得出现“成功启动但继续提供 Docker fallback 服务”的情况。**

### 5.3 Gate 3: 固定 deep_agent fixture

新增一个固定验证脚本 `scripts/verify-nsjail-deep-agent.py`，在 `backend-nsjail` 容器内运行。

脚本职责：

- 直接调用 `run_deep_agent()`
- 不依赖数据库中的任意现有 skill
- 不依赖任何 admin-only API
- 使用固定策略：
  - `allow_code_execution=True`
  - `max_steps=2`
  - `sandbox_image="skill-runtime:latest"`
- 使用固定 system prompt：
  - 让模型输出一个 Python 代码块
  - 代码块必须把 `fixture-ok` 写到 `/output/fixture.txt`
  - 同时把 `fixture-ok` 打印到 stdout

脚本断言：

- `result["trace"]["sandbox_backend"] == "nsjail"`
- `result["trace"]["sandbox_exit_reason"] == "success"`
- `result["trace"]["exec_count"] >= 1`
- `result["artifacts"]` 中包含 `fixture.txt`

运行方式：

```bash
docker compose exec backend-nsjail python3 scripts/verify-nsjail-deep-agent.py
```

**前置条件**：

- `LLM_API_KEY` / `LLM_MODEL_NAME` 等 deep_agent 所需 LLM 配置已可用

如果 Gate 3 因 LLM 配置失败：

- 可以继续完成 Gate 1 / Gate 2 / Gate 4
- 但**不能宣称 full deep_agent e2e 已验证完成**

### 5.4 Gate 4: adapter 层隔离与超时

在容器内执行：

```bash
docker compose exec backend-nsjail python3 - <<'PY'
import tempfile
from app.services.sandbox_backend_adapter import create_sandbox_session, classify_exit

inp = tempfile.mkdtemp(prefix="nsjail-dev-input-")

with create_sandbox_session(image="skill-runtime:latest", input_dir=inp) as s:
    rc, out, err = s.execute_command("echo hello", timeout=5)
    assert rc == 0 and "hello" in out
    print("PASS: basic execution")

    rc, out, err = s.execute_command("touch /input/test 2>&1 || echo readonly", timeout=5)
    assert "readonly" in out or rc != 0
    print("PASS: /input readonly")

    rc, out, err = s.execute_command("echo ok > /output/test.txt", timeout=5)
    assert rc == 0
    print("PASS: /output writable")

    rc, out, err = s.execute_command("sleep 10", timeout=1)
    assert classify_exit(rc, err) == "timeout", (rc, err)
    print("PASS: timeout classification")
PY
```

### 5.5 验收口径

只有满足以下条件，才能说 nsjail-dev 通过：

1. Gate 1 通过
2. Gate 2 通过
3. Gate 4 通过
4. Gate 3 通过，或明确记录“仅因 LLM 配置缺失未执行”

只有 Gate 3 也通过时，才能说：

**“full deep_agent nsjail path on macOS is verified.”**

---

## 6. 关键文件清单

| 文件 | 操作 | 说明 |
|------|------|------|
| `infra/nsjail/skill-sandbox.cfg` | 修改 | 追加 cgroup v2 配置 |
| `backend/Dockerfile.nsjail-dev` | 新建 | nsjail-dev 开发镜像 |
| `scripts/build-skill-runtime.sh` | 新建 | 手工 bootstrap `skill-runtime:latest` |
| `scripts/verify-nsjail-deep-agent.py` | 新建 | 固定 deep_agent 验证脚本 |
| `docker-compose.yml` | 修改 | 新增 `backend-nsjail` / `nsjail-verify` profile 服务 |

---

## 7. 日常使用速查

### 首次设置

如果只需要默认包集合：

```bash
./scripts/build-skill-runtime.sh
docker compose --profile nsjail-dev build backend-nsjail nsjail-verify
docker compose run --rm nsjail-verify
```

如果需要与当前受管 runtime 对齐：

1. 先在默认 Docker backend 下完成 sandbox rebuild  
2. 确认 `skill-runtime:latest` 已更新  
3. 再执行：

```bash
docker compose --profile nsjail-dev build backend-nsjail nsjail-verify
docker compose run --rm nsjail-verify
```

### 启动 nsjail-dev

```bash
docker compose stop backend
docker compose --profile nsjail-dev up backend-nsjail
```

### 切回默认 Docker backend

```bash
docker compose stop backend-nsjail
docker compose up backend
```

### 更新 rootfs

默认包集合：

```bash
./scripts/build-skill-runtime.sh
docker compose --profile nsjail-dev build --no-cache backend-nsjail nsjail-verify
```

受管 runtime：

1. 在默认 Docker backend 下 rebuild `skill-runtime:latest`
2. 然后：

```bash
docker compose --profile nsjail-dev build --no-cache backend-nsjail nsjail-verify
```
