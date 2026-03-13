# nsjail 替换 Deep Agent 沙盒 Docker 方案

> 状态：待评审（v5 — 已修复 v2×4P1 + v3×3P1+1P2 + v4×2P1+2P2 + v5×2P1+2P2，全部已合入）
> 日期：2026-03-12
> 范围：**仅替换** `sandbox_backend_adapter.py` 中 skill 执行时动态创建的临时 Docker 容器
> 不变：docker-compose 编排的外层基础设施（postgres / redis / qdrant / backend / worker / frontend / hmac-proxy / nanobot）

---

## 1. 当前架构与替换边界

```
docker-compose（不变）
  ├── postgres 容器
  ├── redis 容器
  ├── qdrant 容器
  ├── backend 容器 ──→ 内部调 docker CLI ──→ 创建 skill-sandbox-xxx 容器  ← 要替换的
  │                 ├── 同时通过 docker.sock 管理 nanobot 容器（保留）
  │                 └── 同时通过 docker CLI 做 preflight/probe（需改造）
  ├── worker 容器
  ├── frontend 容器
  ├── hmac-proxy 容器
  └── nanobot 容器
```

替换后：

```
docker-compose（不变）
  ├── postgres / redis / qdrant / worker / frontend / hmac-proxy / nanobot（全部不变）
  └── backend 容器（改动）
        ├── 内置 nsjail 二进制
        ├── 内置 /opt/skill-rootfs（skill 运行时 rootfs）
        ├── 保留 docker.sock（仅供 nanobot_admin_service 使用）
        ├── 保留 Docker CLI（仅供 nanobot_admin_service 使用，可选后续移除）
        └── 沙盒执行改用 nsjail 创建隔离进程 ← 替代原来的 docker run
```

### 1.1 docker.sock 不能直接删除

**问题：** `nanobot_admin_service.py` 通过 Docker SDK（`docker.from_env()`）查询和重启 nanobot 容器。这条链路明确依赖 `/var/run/docker.sock`。

```python
# nanobot_admin_service.py:14-17
def _get_container():
    import docker
    client = docker.from_env()                    # ← 需要 docker.sock
    name = get_settings().nanobot_container_name
    return client.containers.get(name)            # ← 查询 / 重启 nanobot
```

**决策：保留 docker.sock 挂载**，但限定仅供 nanobot 管理使用。沙盒执行走 nsjail，与 docker.sock 解耦。

**后续优化（非本次范围）：** 把 nanobot 管理改为 HTTP 健康检查 + docker-compose restart 命令，彻底去掉 docker.sock 依赖。

## 2. 核心技术挑战：nsjail 运行在 Docker 容器内部

这是本方案最关键的技术点。backend 本身跑在 Docker 容器里，nsjail 要在容器内创建 Linux namespace，这需要特殊权限。

### 2.1 nsjail 需要的 Linux capabilities

nsjail 创建沙盒进程时需要以下系统调用：

| 系统调用 | 用途 | 对应 capability |
|---------|------|----------------|
| `clone(CLONE_NEWNS)` | 挂载命名空间 | `CAP_SYS_ADMIN` |
| `clone(CLONE_NEWPID)` | PID 命名空间 | `CAP_SYS_ADMIN` |
| `clone(CLONE_NEWNET)` | 网络命名空间 | `CAP_SYS_ADMIN` |
| `clone(CLONE_NEWUTS)` | UTS 命名空间 | `CAP_SYS_ADMIN` |
| `clone(CLONE_NEWIPC)` | IPC 命名空间 | `CAP_SYS_ADMIN` |
| `mount()` | bind mount /input, /work 等 | `CAP_SYS_ADMIN` |
| `pivot_root()` | 切换沙盒根文件系统 | `CAP_SYS_ADMIN` |
| `setrlimit()` | 资源限制 | `CAP_SYS_RESOURCE` |
| `seccomp()` | syscall 过滤（可选） | `CAP_SYS_ADMIN` |

### 2.2 docker-compose.yml 需要的改动

```yaml
backend:
  build:
    context: ./backend
    dockerfile: Dockerfile
  # ─── 新增：给 backend 容器必要的 capabilities ───
  cap_add:
    - SYS_ADMIN      # namespace 创建 + mount + pivot_root
    - SYS_RESOURCE    # setrlimit
  security_opt:
    - apparmor:unconfined    # 某些发行版 AppArmor 会阻止 mount namespace
  volumes:
    - ./storage:/data/storage
    - ./infra/nanobot/config:/app/nanobot_config
    # ─── 保留：nanobot_admin_service 仍需要 docker.sock ───
    - /var/run/docker.sock:/var/run/docker.sock:ro
```

### 2.3 安全性对比

|  | 当前（docker.sock 用于沙盒 + nanobot） | 替换后（docker.sock 仅用于 nanobot） |
|--|--------------------------------------|-----------------------------------|
| docker.sock 用途 | 创建/销毁沙盒容器 + 管理 nanobot | **仅**管理 nanobot（查询状态/重启） |
| 沙盒创建方式 | `docker run`（需要 docker.sock） | nsjail（不需要 docker.sock） |
| 攻击面 | 沙盒逃逸 → docker.sock → 宿主机 root | 沙盒逃逸 → backend 容器内 → docker.sock 仍可达但沙盒无法直接触及 |
| 后续目标 | — | 将 nanobot 管理改为 HTTP 健康检查，**彻底移除** docker.sock |

**结论：** 虽然 docker.sock 暂时保留，但沙盒执行链路已与 docker.sock 完全解耦。沙盒内的代码无法触及 docker.sock（nsjail namespace 隔离 + rootfs 不包含 Docker CLI/socket）。

### 2.4 替代方案：如果不想给 SYS_ADMIN

如果对 `CAP_SYS_ADMIN` 有顾虑，有两个替代：

**方案 A — 使用 user namespace（无需额外 capability）：**

nsjail 支持 `clone_newuser: true`，在 user namespace 内创建其他 namespace 不需要真实的 `CAP_SYS_ADMIN`。但要求：
- 宿主机（或 backend 容器所在的 Docker host）启用了 `user.max_user_namespaces > 0`
- Docker daemon 启用了 `--userns-remap`（默认关闭）或 backend 容器以 `--privileged` 运行

实际上大多数 Linux 发行版默认允许非特权用户创建 user namespace（`sysctl kernel.unprivileged_userns_clone=1`），但 Docker 容器内部可能不一定放行。需要测试。

**方案 B — 用 bubblewrap (bwrap) 代替 nsjail：**

bwrap 对权限要求更低，部分操作可通过 setuid 完成。但功能不如 nsjail 完善（cgroup 限制、seccomp 集成等）。

**推荐：先用 `cap_add: SYS_ADMIN` 方案，这是最直接的路径。它比 docker.sock 安全，且改动最小。**

## 3. 文件路径影响评估

### 3.1 路径流转全景

```
阶段              宿主机（backend容器内）路径                    沙盒内路径     读写
──────────────────────────────────────────────────────────────────────────────────
输入文件暂存       /data/storage/sandbox_staged/{run_id}/input/  /input/       只读
技能资源包         /data/storage/skill_bundles/{version_id}/     /skill/       只读
工作目录          tempfile.mkdtemp() 在 backend 容器内           /work/        读写
产出目录          tempfile.mkdtemp() 在 backend 容器内           /output/      读写
产出持久化         /data/storage/artifacts/{run_id}/             (不挂入沙盒)
```

### 3.2 关键区别：DinD 路径映射不再需要

**当前 Docker 沙盒的痛点（`_to_host_path`）：**

```python
# general_agent_runtime_service.py:74-91
def _to_host_path(container_path: str) -> str:
    """backend 容器内路径 → 宿主机路径，用于 docker run -v"""
```

backend 容器内的路径是 `/data/storage/sandbox_staged/run-1/input`，但 `docker run -v` 需要宿主机路径（如 `/home/ryan/project/storage/sandbox_staged/run-1/input`），因此需要 `SANDBOX_HOST_STORAGE_ROOT` 做转换。

**nsjail 不需要这个转换**，因为 nsjail 运行在 backend 容器内部，`--bindmount_ro /data/storage/.../input:/input` 直接用容器内路径即可。

### 3.3 逐路径分析

#### `/input`（绑定文件，只读）

- **来源：** `stage_input_files()` 把 KB 绑定文件 + 用户上传文件拷贝到 `sandbox_staged/{run_id}/input/`
- **Docker 现状：** `docker run -v {_to_host_path(input_dir)}:/input:ro` — 需要路径转换
- **nsjail 后：** `--bindmount_ro {input_dir}:/input` — 直接用 backend 容器内路径
- **LLM 代码视角：** 始终 `/input/contacts.csv`，**不变**
- **`stage_input_files()` / `_stage_file_list()` / `cleanup_staged_dir()`：** **不变**

#### `/skill`（技能资源包，只读）

- **来源：** `version_meta["bundle_root_path"]`，如 `/data/storage/skill_bundles/sv-123/`
- **Docker 现状：** `docker run -v {_to_host_path(skill_dir)}:/skill:ro` — 需要路径转换
- **nsjail 后：** `--bindmount_ro {skill_dir}:/skill` — 直接用 backend 容器内路径
- **LLM 代码视角：** 始终 `/skill/scripts/xxx.cjs`，**不变**
- **`compatibility_scanner.py:462` 路径检查：** 检查的是沙盒内路径（`/skill/`、`/input/`），**不变**

#### `/work`（工作目录，读写）

- **Docker 现状：** 容器内 overlay 层的 `/work` 目录，`docker exec` 12 步共享同一个容器
- **nsjail 后：** backend 容器内 `tempfile.mkdtemp()` 创建临时目录，每次 `execute_command` 都 `--bindmount` 同一个目录
- **关键约束：** 同一个 session 的所有步骤必须共享同一个 `_work_dir`（第 1 步写的文件第 2 步要能看到）
- **LLM 代码视角：** 始终 `cd /work && python3 -c ...`，**不变**

#### `/output`（产出文件，读写）

- **Docker 现状：** 容器内 `/output`，最后通过 `docker cp` 拷贝到 backend 容器 → `_persist_artifacts()` 持久化
- **nsjail 后：** backend 容器内 `tempfile.mkdtemp()` 创建临时目录，沙盒写入后直接在 backend 容器内可见，**不需要 `docker cp`**
- **`collect_output_artifacts()` 返回值格式：** `[{"name": "report.xlsx", "path": "report.xlsx", "size_bytes": 12345}]`，**不变**
- **`_persist_artifacts()`：** 从 staged output 移动到 `storage/artifacts/{run_id}/`，**不变**

### 3.4 涉及路径的代码清单

| 文件 | 位置 | 内容 | 是否需改动 |
|------|-----|------|-----------|
| `sandbox_backend_adapter.py` | 59 | `-v {input_dir}:/input:ro` | ✅ 改为 `--bindmount_ro` |
| `sandbox_backend_adapter.py` | 67 | `-v {skill_dir}:/skill:ro` | ✅ 改为 `--bindmount_ro` |
| `sandbox_backend_adapter.py` | 60 | `-w /work` | ✅ 改为 `--cwd /work` 或 `--bindmount` |
| `sandbox_backend_adapter.py` | 92 | `mkdir -p /work /output`（容器内） | ✅ 改为 `__enter__` 中 `mkdtemp` |
| `sandbox_backend_adapter.py` | 143 | `docker cp .../:/output/.` | ✅ 改为直接文件操作（已在 backend 容器内） |
| `general_agent_runtime_service.py` | 230 | `from ... import DockerSandboxSession` | ✅ 改为 `create_sandbox_session` |
| `general_agent_runtime_service.py` | 235-237 | `_to_host_path()` 调用 | ✅ nsjail 模式跳过 |
| `general_agent_runtime_service.py` | 245 | `DockerSandboxSession(...)` | ✅ 改为 `create_sandbox_session(...)` |
| `general_agent_runtime_service.py` | 253-295 | LLM prompt 中的 `/input`、`/work`、`/output`、`/skill` | ❌ 不变 |
| `general_agent_runtime_service.py` | 343-347 | `cd /work && python3/node/bash` | ❌ 不变 |
| `general_agent_runtime_service.py` | 374 | `session.collect_output_artifacts(str(output_dir))` | ❌ 不变 |
| `compatibility_scanner.py` | 462 | `/skill/`、`/input/`、`/work/` 路径检查 | ❌ 不变 |
| `github_import_service.py` | 61 | `allowed_paths: ["/input", "/work", "/output", "/skill"]` | ❌ 不变 |
| `file_preview_service.py` | 124, 157 | `/input/` 目录描述文案 | ❌ 不变 |
| `config.py` | 92-96 | `sandbox_*` 配置项 | ✅ 新增 nsjail 相关配置 |

### 3.5 结论

**沙盒内 4 个路径对 LLM 代码、上层调用者、前端 UI 完全透明。** 所有改动封闭在 `sandbox_backend_adapter.py` 内部 + `general_agent_runtime_service.py` 的 2 行 import/调用处。

`_to_host_path()` 这个 DinD 专属的路径映射函数在 nsjail 模式下直接跳过，因为 nsjail 就运行在 backend 容器内部，路径不需要跨容器边界转换。

## 4. backend Dockerfile 改动

### 4.1 安装 nsjail（在现有 Docker CLI 之外新增）

注意：Docker CLI 保留，因为 `nanobot_admin_service.py` 仍通过 Docker SDK 管理 nanobot 容器。

```dockerfile
FROM python:3.11-slim AS base

# ─── 保留：Docker CLI（nanobot 管理仍需） ───
ARG TARGETARCH
RUN ARCH=$(case ${TARGETARCH:-$(dpkg --print-architecture)} in \
      amd64) echo x86_64 ;; arm64) echo aarch64 ;; *) echo x86_64 ;; esac) && \
    pip install --no-cache-dir httpx && \
    python3 -c "import httpx,sys,tarfile,io; \
      url=f'https://download.docker.com/linux/static/stable/{sys.argv[1]}/docker-27.5.1.tgz'; \
      r=httpx.get(url,follow_redirects=True,timeout=60); \
      t=tarfile.open(fileobj=io.BytesIO(r.content)); \
      m=t.getmember('docker/docker'); m.name='docker'; \
      t.extract(m,'/usr/local/bin')" "$ARCH" && \
    chmod +x /usr/local/bin/docker

# ─── 新增：安装 nsjail ───
RUN apt-get update && \
    apt-get install -y --no-install-recommends nsjail && \
    rm -rf /var/lib/apt/lists/*
# 如果发行版 nsjail 版本太旧（< 3.0），从源码编译（见注释）

WORKDIR /app
COPY pyproject.toml ./
RUN pip install --no-cache-dir .
COPY . .
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

### 4.2 将 skill-runtime rootfs 嵌入 backend 镜像

```dockerfile
# ─── 多阶段构建：先构建 skill-runtime rootfs ───
FROM python:3.11-slim AS skill-rootfs

RUN apt-get update && \
    apt-get install -y --no-install-recommends curl ca-certificates && \
    curl -fsSL https://deb.nodesource.com/setup_20.x | bash - && \
    apt-get install -y --no-install-recommends nodejs && \
    apt-get purge -y curl && \
    apt-get autoremove -y && \
    rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
    duckdb==1.2.1 \
    openpyxl==3.1.5 \
    pandas==2.2.3 \
    tabulate==0.9.0

RUN mkdir -p /input /work /output

# ─── 主镜像 ───
FROM python:3.11-slim AS base

# Docker CLI（保留，nanobot 管理用）
ARG TARGETARCH
RUN ARCH=$(case ${TARGETARCH:-$(dpkg --print-architecture)} in \
      amd64) echo x86_64 ;; arm64) echo aarch64 ;; *) echo x86_64 ;; esac) && \
    pip install --no-cache-dir httpx && \
    python3 -c "import httpx,sys,tarfile,io; \
      url=f'https://download.docker.com/linux/static/stable/{sys.argv[1]}/docker-27.5.1.tgz'; \
      r=httpx.get(url,follow_redirects=True,timeout=60); \
      t=tarfile.open(fileobj=io.BytesIO(r.content)); \
      m=t.getmember('docker/docker'); m.name='docker'; \
      t.extract(m,'/usr/local/bin')" "$ARCH" && \
    chmod +x /usr/local/bin/docker

# nsjail
RUN apt-get update && \
    apt-get install -y --no-install-recommends nsjail && \
    rm -rf /var/lib/apt/lists/*

# 从 skill-rootfs 阶段拷贝整个文件系统作为沙盒 rootfs
COPY --from=skill-rootfs / /opt/skill-rootfs

# nsjail 配置
COPY infra/nsjail/skill-sandbox.cfg /etc/nsjail/skill-sandbox.cfg

WORKDIR /app
COPY pyproject.toml ./
RUN pip install --no-cache-dir .
COPY . .
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

### 4.3 镜像大小影响

| 组件 | 大小（约） |
|------|----------|
| 当前 backend 镜像（含 Docker CLI） | ~350MB |
| Docker CLI 二进制 | ~50MB |
| nsjail 二进制 | ~2MB |
| skill-rootfs（python3.11-slim + node20 + pip 包） | ~450MB |
| **新 backend 镜像总计** | ~750MB |

镜像变大了约 400MB（因为嵌入了 rootfs），但：
- 不再需要单独构建/拉取 `skill-runtime:latest` 镜像（nsjail 主路径）
- 不再需要 `docker pull` 预热（nsjail 主路径）
- **注意：** 联网 skill 回退和 cgroup 不可用回退仍会走 Docker 后端，此时仍依赖 docker.sock 和宿主机 Docker daemon。完全脱离 Docker daemon 需要后续实现 slirp4netns 联网 + 确保 cgroup 委托可用

**优化手段（可选）：**
- rootfs 只保留必要文件（`/usr/bin/python3`、`/usr/lib/python3.11`、`/usr/bin/node`、pip 包目录），精简到 ~200MB
- 用 `squashfs` 压缩 rootfs，运行时只读挂载

## 5. nsjail 配置文件

新增 `infra/nsjail/skill-sandbox.cfg`：

```protobuf
name: "skill-sandbox"
description: "Deep agent skill execution sandbox"

mode: ONCE

# ── namespace 隔离 ──
clone_newns: true
clone_newpid: true
clone_newnet: true       # 默认禁网，代码中可按需覆盖
clone_newipc: true
clone_newuts: true
clone_newuser: false     # 在 Docker 容器内用 cap_add 代替

# ── 资源限制（默认值，代码中可覆盖） ──
time_limit: 120
rlimit_as_type: SOFT
rlimit_cpu_type: SOFT
rlimit_fsize: 1024
rlimit_nofile: 256
cgroup_mem_max: 536870912       # 512 MB
cgroup_cpu_ms_per_sec: 1000     # 1 核

# ── 沙盒根文件系统（只读） ──
mount {
  src: "/opt/skill-rootfs"
  dst: "/"
  is_bind: true
  rw: false
}

# ── 必要的虚拟文件系统 ──
mount { dst: "/proc"  fstype: "proc" }
mount { dst: "/dev"   fstype: "tmpfs"  rw: true  options: "size=8m" }
mount { dst: "/tmp"   fstype: "tmpfs"  rw: true  options: "size=64m" }

# ── 动态挂载由代码通过命令行参数注入 ──
# --bindmount_ro {input_dir}:/input
# --bindmount_ro {skill_dir}:/skill    (可选)
# --bindmount    {work_dir}:/work
# --bindmount    {output_dir}:/output

# ── 工作目录 ──
cwd: "/work"

# ── 执行身份 ──
# clone_newuser=false 时不能使用 uidmap/gidmap（它们依赖 user namespace）。
# 改用 --user / --group 直接指定沙盒进程的 UID/GID。
# 实际 UID 会等于 backend 容器进程的 UID（通常 root=0 或 app=1000）。
#
# 注意：这里不写 uidmap/gidmap，改为在代码中通过命令行参数注入：
#   nsjail ... --user 1000 --group 1000 ...
# 如果 backend 容器以 root 运行，沙盒进程会被降权到 UID 1000。
# 如果 backend 容器以 UID 1000 运行，沙盒进程保持 UID 1000。

# ── seccomp（暂不限制，后续可收紧） ──
# 默认允许所有 syscall
```

## 6. 代码改动设计

### 6.1 `sandbox_backend_adapter.py` — 新增 NsjailSandboxSession

保留 `DockerSandboxSession` 不动，新增 `NsjailSandboxSession`，通过工厂函数切换：

```python
"""Pluggable sandbox backend for deep agent execution.

Backends:
  - nsjail  (default) — lightweight process isolation, 多租户友好
  - docker  (legacy)  — container-based, 需要 docker.sock
"""

class SandboxSession:
    """接口协议：所有后端必须实现的方法"""
    def __enter__(self) -> "SandboxSession": ...
    def __exit__(self, *args) -> None: ...
    def execute_command(self, command: str, timeout: int = 30) -> tuple[int, str, str]: ...
    def collect_output_artifacts(self, host_output_dir: str) -> list[dict]: ...
    def copy_from_runtime(self, container_path: str, host_path: str) -> bool: ...


class NsjailSandboxSession(SandboxSession):
    """
    构造时与 DockerSandboxSession 接口参数兼容（image 参数会被忽略）。

    生命周期：
      __enter__:
        1. mkdtemp → self._work_dir
        2. mkdtemp → self._output_dir
        （无需启动任何后台进程）

      execute_command(cmd):
        1. 组装 nsjail 命令行
        2. subprocess.run → fork + namespace + exec
        3. 返回 (exit_code, stdout, stderr)
        （每次调用 = 一个 nsjail 子进程，进程退出即完全清理）
        （同一 session 的多次调用共享 _work_dir 和 _output_dir）

      __exit__:
        1. rmtree(_work_dir)
        2. rmtree(_output_dir, ignore_errors=True)  ← 兜底清理
        （无论 collect_output_artifacts 是否被调用，__exit__ 都会清理 _output_dir，
         防止异常路径残留文件和正常路径残留空目录）

      collect_output_artifacts(host_output_dir):
        1. 遍历 _output_dir，shutil.move 到 host_output_dir
        2. 返回 artifact list（格式与 Docker 版完全一致）
        3. rmtree(_output_dir)  ← 主动清理已搬空的目录
        （无需 docker cp，文件已在 backend 容器本地）
        （即使 collect 后忘记调 __exit__，目录也已清理；
         __exit__ 的 rmtree(ignore_errors=True) 保证不会因为目录已不存在而报错）
    """


class DockerSandboxSession(SandboxSession):
    """保持现有代码不动。"""


def create_sandbox_session(**kwargs) -> SandboxSession:
    """工厂函数：根据 resolve_actual_backend() 选择后端。

    关键设计：
    1. 后端决策委托给 resolve_actual_backend()（与 preflight 共享同一函数）
    2. 路径映射由工厂函数根据实际后端处理，调用方始终传入容器内路径
    3. 工厂绝不调用 __enter__，返回"未进入"的 session 对象
    """
    network_disabled = kwargs.get("network_disabled", True)
    actual = resolve_actual_backend(network_enabled=not network_disabled)

    # Docker 后端需要 DinD 路径映射（容器内路径 → 宿主机路径）
    if actual == "docker":
        kwargs["input_dir"] = _to_host_path(kwargs["input_dir"])
        if kwargs.get("skill_dir"):
            kwargs["skill_dir"] = _to_host_path(kwargs["skill_dir"])
        return DockerSandboxSession(**kwargs)

    return NsjailSandboxSession(**kwargs)
```

**关键变化：`_to_host_path()` 调用从 `general_agent_runtime_service.py` 下沉到工厂函数内部。** 这样无论全局后端是 nsjail 还是 docker，也无论是否因联网回退，路径映射都由实际使用的后端决定，不会出现"全局 nsjail 但回退 Docker 时路径不对"的问题。

### 6.2 `general_agent_runtime_service.py` — 改动更简洁

```python
# 改动 1：import（第 230 行）
# 旧：from app.services.sandbox_backend_adapter import DockerSandboxSession
# 新：
from app.services.sandbox_backend_adapter import create_sandbox_session

# 改动 2：删除 _to_host_path 调用（第 235-237 行）
# 旧：
host_input_dir = _to_host_path(str(input_dir))
if skill_dir:
    skill_dir = _to_host_path(skill_dir)
# 新（直接传容器内路径，工厂函数内部处理映射）：
host_input_dir = str(input_dir)

# 改动 3：创建 session（第 245 行）
# 旧：with DockerSandboxSession(image=image, ...) as session:
# 新：
with create_sandbox_session(image=image, input_dir=host_input_dir, ...) as session:
```

`_to_host_path()` 函数保留在 `general_agent_runtime_service.py` 中但不再被 `run_deep_agent()` 直接调用，改为被 `create_sandbox_session()` 导入使用。

### 6.3 `config.py` — 新增配置项

```python
# Settings dataclass 新增（第 91-96 行区域）
sandbox_backend: str            # "nsjail" | "docker"
nsjail_bin: str                 # nsjail 二进制路径
nsjail_cfg: str                 # 配置文件路径
nsjail_rootfs: str              # rootfs 目录

# get_settings() 新增
sandbox_backend=os.getenv("SANDBOX_BACKEND", "nsjail").strip().lower(),
nsjail_bin=os.getenv("NSJAIL_BIN", "/usr/bin/nsjail").strip(),
nsjail_cfg=os.getenv("NSJAIL_CFG", "/etc/nsjail/skill-sandbox.cfg").strip(),
nsjail_rootfs=os.getenv("NSJAIL_ROOTFS", "/opt/skill-rootfs").strip(),
```

### 6.4 preflight 和编辑器测试的 Docker 依赖改造

**问题：** 当前有 3 处代码在沙盒执行之外直接调用 Docker CLI，它们不走 `sandbox_backend_adapter.py`，因此不会被工厂函数自动切换：

| 位置 | 调用 | 用途 |
|------|------|------|
| `skill_service.py:1080` | `docker image inspect {image}` | 发布 preflight：检查沙盒镜像是否存在 |
| `skill_service.py:1115` | `docker run --rm {image} node --version` | 发布 preflight：探测 Node.js 可用性 |
| `skill_test.py:113` | `docker image inspect {image}` | 编辑器测试：验证沙盒镜像 |
| `skill_test.py:241` | `docker run --rm {image} node --version` | 编辑器测试：探测 Node.js 可用性 |

**改造方案：** 提取一个独立的 `sandbox_preflight.py` 模块。关键设计：preflight 必须感知 **per-skill 的实际执行后端**（联网 skill 会回退 Docker），不能只看全局 `SANDBOX_BACKEND`。

```python
# 新文件：backend/app/services/sandbox_preflight.py
#
# 注意：resolve_actual_backend() 不在此文件定义。
# 它和 _check_nsjail_available() 都定义在 sandbox_backend_adapter.py 中，
# 作为 preflight 和工厂函数的 **单一来源**（single source of truth）。
# preflight 从那里导入，不自行维护后端判定逻辑。

from app.services.sandbox_backend_adapter import resolve_actual_backend


def check_sandbox_runtime(image: str, *, network_enabled: bool = False) -> list[str]:
    """检查沙盒运行时是否可用。返回错误列表（空 = 通过）。

    根据 skill 的 network_enabled 决定检查 nsjail rootfs 还是 Docker 镜像。
    """
    actual = resolve_actual_backend(network_enabled=network_enabled)
    if actual == "nsjail":
        return _check_nsjail_rootfs()
    else:
        return _check_docker_image(image)


def _check_nsjail_rootfs() -> list[str]:
    """检查 nsjail rootfs 是否完整。"""
    errors = []
    rootfs = os.getenv("NSJAIL_ROOTFS", "/opt/skill-rootfs")
    if not Path(rootfs).is_dir():
        errors.append(f"nsjail rootfs not found: {rootfs}")
    elif not (Path(rootfs) / "usr/bin/python3").exists():
        errors.append(f"python3 not found in rootfs: {rootfs}")
    nsjail_bin = os.getenv("NSJAIL_BIN", "/usr/bin/nsjail")
    if not Path(nsjail_bin).exists():
        errors.append(f"nsjail binary not found: {nsjail_bin}")
    return errors


def _check_docker_image(image: str) -> list[str]:
    """原有逻辑：docker image inspect。"""
    # ... 保持现有代码 ...


def probe_node_available(image: str, *, network_enabled: bool = False) -> list[str]:
    """探测沙盒内 Node.js 是否可用。"""
    actual = resolve_actual_backend(network_enabled=network_enabled)
    if actual == "nsjail":
        return _probe_node_nsjail()
    else:
        return _probe_node_docker(image)


def _probe_node_nsjail() -> list[str]:
    """在 nsjail rootfs 内直接检查 node 二进制。"""
    rootfs = os.getenv("NSJAIL_ROOTFS", "/opt/skill-rootfs")
    node_bin = Path(rootfs) / "usr/bin/node"
    if not node_bin.exists():
        return ["Node.js not found in nsjail rootfs"]
    return []


def _probe_node_docker(image: str) -> list[str]:
    """原有逻辑：docker run --rm {image} node --version。"""
    # ... 保持现有代码 ...
```

**调用方需要传入 `network_enabled`**，这样 preflight 的检查分支和运行时的实际后端选择**完全一致**：

```python
# skill_service.py:_run_deep_agent_preflight() 中
from app.services.sandbox_preflight import check_sandbox_runtime, probe_node_available

network_enabled = policy.get("network_enabled", False)
errors.extend(check_sandbox_runtime(image, network_enabled=network_enabled))
if needs_node:
    errors.extend(probe_node_available(image, network_enabled=network_enabled))

# skill_test.py:_validate_deep_agent_policy() 同理
```

这确保了：联网 skill 的 preflight 会走 Docker 分支（检查 `sandbox_image` 是否存在 + Node.js probe），与运行时回退 Docker 执行的行为一致。

### 6.5 `sandbox_image` 字段的语义处理

**问题：** 当前 `agent_policy_json` 中的 `sandbox_image` 是必填字段，persisted 在数据库里。nsjail 模式下 `image` 参数被静默忽略，但用户仍能配置，造成行为不一致。

**改造方案：**

```
                          SANDBOX_BACKEND=docker    SANDBOX_BACKEND=nsjail
                          ─────────────────────     ─────────────────────
sandbox_image 字段         正常使用（选择镜像）     保留为元数据，不影响运行时
preflight 检查             docker image inspect     检查 nsjail rootfs 完整性
agent_policy 必填校验       仍然必填                 仍然必填（向后兼容）
NsjailSandboxSession       不使用                   忽略 image 参数，log warning
```

具体改动：
- `NsjailSandboxSession.__init__` 收到 `image` 参数时，`logger.debug` 记录一下（不 warn，避免日志噪音）
- `sandbox_preflight.py` 的 nsjail 分支不再检查 `docker image inspect`，改为检查 rootfs
- `agent_policy_json` 的 `sandbox_image` 字段在 nsjail 模式下 **仍然必填**（保持数据库 schema 和 API 契约不变），但 preflight 不再验证它是否是有效 Docker 镜像
- Skill Studio prompt（`skill_studio.py:135, 187`）中 `sandbox_image` 的描述文字不变，因为它也用于 Docker 回退模式

### 6.6 `docker-compose.yml` — backend 服务改动

```yaml
backend:
  build:
    context: ./backend
    dockerfile: Dockerfile
  cap_add:
    - SYS_ADMIN
    - SYS_RESOURCE
  security_opt:
    - apparmor:unconfined
  environment:
    # 新增
    SANDBOX_BACKEND: nsjail
    # 以下保持不变
    PG_DSN: ...
    REDIS_URL: ...
  volumes:
    - ./storage:/data/storage
    - ./infra/nanobot/config:/app/nanobot_config
    # 保留：nanobot_admin_service 仍需要 docker.sock
    - /var/run/docker.sock:/var/run/docker.sock:ro
    # SANDBOX_HOST_STORAGE_ROOT 在 nsjail 模式下不再需要，但保留配置项兼容 Docker 回退
```

## 7. 需要关注的边界情况

### 7.1 `/work` 跨步骤状态保持

**现状：** Docker 容器常驻（`sleep $timeout`），12 步 `docker exec` 共享同一个容器内的 `/work`

**nsjail：** 每次 `execute_command` 启动独立的 nsjail 进程，但 `--bindmount {self._work_dir}:/work` 始终指向同一个 backend 容器内的 tmpdir

**验证：** 第 1 步 `echo hello > /work/test.txt`，第 2 步 `cat /work/test.txt` 应输出 `hello`。
这在设计上已保证——`_work_dir` 在 `__enter__` 创建，整个 `with` 块内不变。

### 7.2 `/output` 跨步骤累积

同 `/work`，`_output_dir` 全 session 共享。第 3 步写 `/output/a.png`，第 7 步写 `/output/b.xlsx`，`collect_output_artifacts` 在 `with` 块末尾一次性收集全部。

### 7.3 文件权限 / UID

**Docker：** 沙盒内以 root 运行，产出文件 owner = root:root，`docker cp` 到 backend 容器后可能权限不一致

**nsjail：** 使用 `--user 1000 --group 1000` 指定沙盒进程的执行身份（不依赖 user namespace / uidmap）。如果 backend 容器以 root 运行，沙盒进程被降权到 UID 1000；如果 backend 容器本身以 UID 1000 运行，则沙盒进程保持一致。产出文件直接属于指定的 UID/GID，`shutil.move` 无权限问题。**这比 Docker 更好。**

**注意：** 不使用 `uidmap/gidmap`（它们需要 `clone_newuser: true` 即 user namespace）。`clone_newuser: false` + `cap_add: SYS_ADMIN` 是我们选择的方案，`--user/--group` 是与之匹配的正确方式。

### 7.4 cgroup v2 嵌套（⚠️ 硬要求）

如果 Docker host 使用 cgroup v2（现代 Linux 默认），backend 容器内的 nsjail 需要能创建子 cgroup。

需要在 docker-compose.yml 中确保 cgroup 委托：

```yaml
backend:
  cgroup: host   # 或者用 cgroup_parent
  # 或者在宿主机 /etc/docker/daemon.json 启用 cgroup 委托
```

**cgroup 是 nsjail 模式的硬要求，不允许静默降级。** 原因：多租户场景下，如果资源限制静默失效，单个 skill 执行可能吃满 backend 容器的全部内存/CPU，影响其他用户。这比功能不可用更危险。

**fail-closed 策略 — 模块级无副作用探测（不在 `__enter__` 中做）：**

cgroup 可用性检测作为**无副作用的模块级函数**，在工厂函数中**创建 session 之前**调用，而不是在 `__enter__` 中做。这避免了 factory 提前调用 `__enter__` 导致与调用方 `with` 语句的双重进入冲突。

```python
# sandbox_backend_adapter.py 模块级
# 这是 preflight 和工厂函数共享的 **单一 backend 决策入口**。

_nsjail_ok: bool | None = None   # lazy 缓存，进程生命周期内只探测一次

def _check_nsjail_available() -> bool:
    """无副作用地探测 nsjail 环境是否完整可用。
    覆盖：rootfs 存在、nsjail 二进制存在、config 有效、
    CAP_SYS_ADMIN 足够、cgroup 可用。
    结果全局缓存，避免每次 session 创建都 fork 探测进程。
    """
    global _nsjail_ok
    if _nsjail_ok is not None:
        return _nsjail_ok

    settings = get_settings()

    # 1. 基础文件检查
    if not Path(settings.nsjail_rootfs).is_dir():
        logger.warning("nsjail rootfs not found: %s", settings.nsjail_rootfs)
        _nsjail_ok = False
        return False
    if not Path(settings.nsjail_bin).exists():
        logger.warning("nsjail binary not found: %s", settings.nsjail_bin)
        _nsjail_ok = False
        return False

    # 2. 实际执行探测：运行最小命令验证整个链路
    #    （namespace 创建、pivot_root、cgroup、seccomp、AppArmor 等）
    skip_cgroup = os.getenv("NSJAIL_SKIP_CGROUP_CHECK", "").lower() == "true"
    probe_cmd = [
        settings.nsjail_bin, "--config", settings.nsjail_cfg,
        "--", "/bin/true",
    ]
    if not skip_cgroup:
        probe_cmd.insert(-2, "--cgroup_mem_max")
        probe_cmd.insert(-2, "1048576")   # 1MB，仅用于探测

    try:
        result = subprocess.run(
            probe_cmd, capture_output=True, text=True, timeout=10,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
        logger.warning("nsjail probe failed: %s", exc)
        _nsjail_ok = False
        return False

    if result.returncode != 0:
        # 任何非零退出都视为 nsjail 不可用，分类记录原因
        if "cgroup" in result.stderr.lower():
            logger.warning("nsjail probe failed: cgroup unavailable. stderr=%s", result.stderr[:200])
        elif "pivot_root" in result.stderr.lower() or "mount" in result.stderr.lower():
            logger.warning("nsjail probe failed: namespace/mount issue (CAP_SYS_ADMIN?). stderr=%s", result.stderr[:200])
        else:
            logger.warning("nsjail probe failed: exit=%d stderr=%s", result.returncode, result.stderr[:200])
        _nsjail_ok = False
        return False

    if skip_cgroup:
        logger.warning("NSJAIL_SKIP_CGROUP_CHECK=true: cgroup probe skipped (dev only)")

    _nsjail_ok = True
    return True


def resolve_actual_backend(*, network_enabled: bool = False) -> str:
    """确定某个 skill 实际会使用的沙盒后端。
    这是 preflight（§6.4）和工厂函数（§6.1）的 **单一来源**。
    覆盖所有回退轴：
      1. 全局配置 = docker → docker
      2. 联网 skill → docker（网络语义不等价）
      3. nsjail 环境不可用（rootfs / bin / cgroup / CAP 等任何问题）→ docker
    """
    backend = os.getenv("SANDBOX_BACKEND", "nsjail")
    if backend != "nsjail":
        return backend
    if network_enabled:
        return "docker"
    if not _check_nsjail_available():
        return "docker"
    return "nsjail"
```

**工厂函数直接调用 `resolve_actual_backend()`，不再自行维护回退逻辑：**

```python
def create_sandbox_session(**kwargs) -> SandboxSession:
    network_disabled = kwargs.get("network_disabled", True)
    actual = resolve_actual_backend(network_enabled=not network_disabled)

    if actual == "docker":
        kwargs["input_dir"] = _to_host_path(kwargs["input_dir"])
        if kwargs.get("skill_dir"):
            kwargs["skill_dir"] = _to_host_path(kwargs["skill_dir"])
        return DockerSandboxSession(**kwargs)

    # 返回未进入的 NsjailSandboxSession，由调用方 with 语句触发 __enter__
    return NsjailSandboxSession(**kwargs)
```

**关键设计：** 工厂函数**绝不**调用 `__enter__`，返回的 session 对象始终是"未进入"状态，由调用方 `with create_sandbox_session(...) as session:` 正常触发生命周期。

`resolve_actual_backend()` 是 preflight 和工厂函数共享的 **同一个函数**，彻底消除"两处判定逻辑可能分叉"的问题。preflight 通过 `from app.services.sandbox_backend_adapter import resolve_actual_backend` 导入它（见 §6.4）。

**开发环境 escape hatch：** 如果开发者明确知道不需要资源限制，可以设置 `SANDBOX_BACKEND=docker` 回退 Docker，或设置 `NSJAIL_SKIP_CGROUP_CHECK=true`（仅开发环境），但这不是默认行为。

### 7.5 `/proc` 和 `/dev` 对 Python 库的影响

`pandas` 读取 `/proc/cpuinfo` 确定并行度，`duckdb` 读取 `/proc/meminfo` 确定内存配额。

nsjail 挂载的 `/proc` 是沙盒内的 proc namespace，只显示沙盒自己的进程。`/proc/cpuinfo` 和 `/proc/meminfo` 依然可读（内核提供），但可能反映的是容器层面的值而非 cgroup 限制值。

**风险：低。** 即使 pandas/duckdb 读到的 CPU/内存信息不完全准确，也不会崩溃，只是并行策略可能非最优。

### 7.6 网络隔离的语义变化（⚠️ 重要）

**Docker 现状：**
- `--network none` → 完全禁网 ✅
- 不加 `--network none` → sandbox 容器接入 Docker 默认 bridge 网络，获得**独立的网络栈**，可以访问外网但**不能**直接访问 compose 内网的其他服务（如 postgres:5432、redis:6379）

**nsjail 替换后：**
- `clone_newnet: true` → 完全禁网 ✅（与 Docker 等价）
- `--disable_clone_newnet` → sandbox 进程**共享 backend 容器的网络命名空间**，这意味着它可以直接访问：
  - backend 自身的 `127.0.0.1:8000`
  - compose 内网的 `postgres:5432`、`redis:6379`、`qdrant:6333`
  - 外网（如果 backend 容器有外网权限）

**这是一个明确的权限扩大，不是透明替换。**

**改造方案 — 用 veth + netns 实现等价隔离：**

对于 `network_enabled=true` 的 skill，不直接用 `--disable_clone_newnet`，而是：

```python
# 方案 A（简单但限制大）：仅允许外网，屏蔽内网
# 使用 nsjail 的 clone_newnet=true + 在启动后手动创建 veth pair 接入桥接网络
# 复杂度高，不推荐

# 方案 B（推荐）：使用 slirp4netns 提供用户态网络栈
# slirp4netns 为沙盒进程提供独立的网络命名空间 + NAT 出站
# 沙盒可以访问外网，但无法访问宿主机/内网服务
cmd.extend([
    "--clone_newnet",                       # 仍然创建新 net namespace
    # 在 __enter__ 中启动 slirp4netns，为该 namespace 提供网络
])

# 方案 C（最简单 + 当前可行）：保留 clone_newnet + 通过 backend 代理网络请求
# 沙盒内代码如需联网，写入 /output/http_requests.json
# backend 在步骤间代为发送请求，结果写入 /input
# 完全避免沙盒直接联网，但改变了编程模型
```

**本次实施建议：**

| `network_enabled` 值 | Docker 行为 | nsjail 行为（本次） | 说明 |
|----------------------|-------------|-------------------|------|
| `false`（默认） | `--network none` | `clone_newnet: true` | **完全等价** |
| `true` | 独立 bridge 网络 | `clone_newnet: true` + `slirp4netns`（推荐）或暂不支持 | 见下方 |

**如果 `network_enabled=true` 的 skill 数量极少（或目前没有），建议本次先不支持联网模式**，nsjail 模式下统一禁网，遇到 `network_enabled=true` 的 skill 时打 warning 日志并回退到 Docker 后端执行。这样可以安全落地核心功能，联网支持作为后续迭代：

```python
# 注意：此处引用 §6.1 / §7.4 的工厂函数，不是独立实现。
# 工厂函数内部调用 resolve_actual_backend()（所有回退轴的单一来源），
# 所有 Docker 回退路径都经过 _to_host_path()。
# 完整代码见 §6.1 和 §7.4，此处不再重复。
```

## 8. 完整改动文件清单

| 文件 | 改动类型 | 说明 |
|------|---------|------|
| `backend/Dockerfile` | **重写** | 保留 Docker CLI（nanobot 管理仍需），加入 nsjail + skill-rootfs 多阶段构建 |
| `backend/app/services/sandbox_backend_adapter.py` | **扩展** | 新增 `NsjailSandboxSession` + `SandboxSession` 接口 + `create_sandbox_session` 工厂（含联网 skill 回退逻辑）；`DockerSandboxSession` 保留不动 |
| `backend/app/services/sandbox_preflight.py` | **新增** | 统一 preflight 检查：nsjail rootfs 完整性 / Docker image inspect 分支 + Node.js 探测 |
| `backend/app/services/skill_service.py` | **改动 2 处** | `_run_deep_agent_preflight()` 改为调用 `sandbox_preflight.check_sandbox_runtime()` 和 `probe_node_available()` |
| `backend/app/api/v1/skill_test.py` | **改动 2 处** | `_validate_deep_agent_policy()` 和 Node.js probe 改为调用 `sandbox_preflight` 模块 |
| `backend/app/services/general_agent_runtime_service.py` | **3 行改动** | import、`_to_host_path` 条件跳过、`create_sandbox_session` 调用 |
| `backend/app/core/config.py` | **新增 4 个字段** | `sandbox_backend`、`nsjail_bin`、`nsjail_cfg`、`nsjail_rootfs` |
| `docker-compose.yml` | **backend 服务改动** | `cap_add` + `security_opt`；**保留** `docker.sock`（nanobot 管理需要） |
| `infra/nsjail/skill-sandbox.cfg` | **新增** | nsjail 配置文件 |
| `infra/skill-runtime/Dockerfile` | **保留** | 仅用于多阶段构建的 rootfs 来源 + Docker 回退模式 |
| `backend/tests/unit/test_deep_agent_runtime.py` | **扩展** | 新增 nsjail 后端 mock 测试 + 联网 skill 回退测试 + preflight 分支测试 |
| `backend/tests/unit/test_skill_editor_backend.py` | **扩展** | preflight mock 适配 nsjail 分支 |

**不需要改动的：**
- `nanobot_admin_service.py` — 继续使用 Docker SDK + docker.sock，**不变**
- `compatibility_scanner.py` — 沙盒内路径检查不变
- `github_import_service.py` — `allowed_paths` 策略不变
- `file_preview_service.py` — UI 文案不变
- `general_task_service.py` — 不变
- `skill_studio.py` — `sandbox_image` 描述文字不变（字段仍必填，向后兼容）
- 所有前端代码 — 不变
- 所有 LLM prompt — 不变
- worker / frontend / hmac-proxy / nanobot — 不变

## 9. 测试方案

### 9.1 单元测试（mock 级别）

扩展 `test_deep_agent_runtime.py`：
- mock `NsjailSandboxSession`，验证 `create_sandbox_session` 工厂根据 `SANDBOX_BACKEND` 返回正确类型
- 验证 `execute_command` 组装的 nsjail 命令行参数正确
- 验证 `_to_host_path` 在 nsjail 模式下被跳过

### 9.2 集成测试（真实 nsjail）

```bash
# 在 backend 容器内手动测试
docker-compose exec backend nsjail \
  --config /etc/nsjail/skill-sandbox.cfg \
  --bindmount_ro /data/storage/sandbox_staged/test/input:/input \
  --bindmount /tmp/test-work:/work \
  --bindmount /tmp/test-output:/output \
  -- python3 -c "
import pandas as pd
import os
print('input:', os.listdir('/input'))
df = pd.DataFrame({'a': [1,2,3]})
df.to_csv('/output/result.csv', index=False)
print('done')
"
```

验证点：
- 沙盒进程能读 `/input`，能写 `/work` 和 `/output`
- `pandas`、`duckdb`、`openpyxl` 正常 import 和使用
- `/output/result.csv` 在 backend 容器内 `/tmp/test-output/` 可直接读取
- 网络默认隔离：`curl http://example.com` 应该失败

### 9.3 端到端测试

通过 API 触发一个 deep_agent 类型的 skill 执行，验证：
- 完整 12 步 agent 循环正常
- 跨步骤 `/work` 状态保持
- 产出文件正确持久化到 `storage/artifacts/`
- 审计 trace 正常记录

## 10. 回退方案

```bash
# .env 或 docker-compose.yml environment
SANDBOX_BACKEND=docker
```

docker.sock 在主路径中就已保留（nanobot 管理需要），回退时无需额外恢复。`cap_add: [SYS_ADMIN, SYS_RESOURCE]` 和 `security_opt: [apparmor:unconfined]` 可选移除（Docker 后端不需要这些），但保留也无副作用。

代码完全兼容，`DockerSandboxSession` 原封保留，零风险回退。

## 11. 实施步骤

1. **新增 `infra/nsjail/skill-sandbox.cfg`**
2. **改 `backend/Dockerfile`** — 多阶段构建，嵌入 nsjail + rootfs（保留 Docker CLI）
3. **新增 `sandbox_preflight.py`** — 统一 preflight 检查模块（nsjail/Docker 双分支）
4. **扩展 `sandbox_backend_adapter.py`** — 新增 NsjailSandboxSession + 工厂（含联网 skill 回退）
5. **改 `skill_service.py`** — preflight 改为调用 `sandbox_preflight` 模块
6. **改 `skill_test.py`** — 编辑器测试改为调用 `sandbox_preflight` 模块
7. **微调 `general_agent_runtime_service.py`** — 3 行
8. **扩展 `config.py`** — 4 个新字段
9. **改 `docker-compose.yml`** — backend 加 `cap_add`（保留 `docker.sock`）
10. **集成测试** — 在 backend 容器内手动跑 nsjail
11. **端到端测试** — 通过 API 触发 deep agent 执行（含联网 skill 回退验证）
12. **扩展单元测试** — nsjail mock + preflight 分支 + 联网回退

## 12. v2 review 修复摘要

| P1 issue | 问题 | 修复 |
|----------|------|------|
| docker.sock 不能删 | `nanobot_admin_service.py` 依赖 Docker SDK 管理 nanobot 容器 | **保留** docker.sock + Docker CLI；沙盒链路与 docker.sock 解耦 |
| preflight/编辑器 Docker 依赖 | `skill_service.py` 和 `skill_test.py` 直接调用 `docker image inspect` / `docker run node --version` | 新增 `sandbox_preflight.py` 模块，nsjail 分支检查 rootfs 而非 Docker 镜像 |
| `sandbox_image` 语义静默废弃 | nsjail 忽略 `image` 参数但字段仍可配置 | 字段保留为元数据（API 契约不变），preflight nsjail 分支不验证镜像有效性 |
| 联网语义权限扩大 | `--disable_clone_newnet` 共享 backend 网络命名空间 | 联网 skill 暂回退 Docker 后端；后续用 slirp4netns 实现独立网络栈 |

## 13. v3 review 修复摘要

| 级别 | 问题 | 修复 |
|------|------|------|
| P1 | 联网 skill 回退 Docker 时路径映射缺失：`_to_host_path()` 只在 `general_agent_runtime_service.py` 按全局后端判断，nsjail 全局时跳过，但回退 Docker 时没映射 | **`_to_host_path()` 下沉到 `create_sandbox_session()` 工厂函数内部**，根据实际选择的后端（而非全局配置）决定是否做路径映射（§6.1） |
| P1 | preflight 与运行时后端选择不一致：`sandbox_preflight.py` 只看全局 `SANDBOX_BACKEND`，但运行时联网 skill 会回退 Docker，导致 preflight 检查 rootfs 而实际执行走 Docker | **preflight 所有函数增加 `network_enabled` 参数**，内部调用 `resolve_actual_backend()` 与运行时逻辑完全一致（§6.4） |
| P1 | cgroup 不可用时静默降级：原计划允许 fallback 到 rlimit 软限制，但多租户场景下无资源限制 = 单个 skill 可耗尽全部资源 | **改为 fail-closed**：模块级 `_check_cgroup_available()` 探测 cgroup 可用性，工厂函数在创建 session 前调用，不可用时回退 Docker（§7.4） |
| P2 | UID 映射与 `clone_newuser: false` 不一致：`uidmap/gidmap` 需要 user namespace，但配置关闭了 `clone_newuser` | **移除 `uidmap/gidmap`，改用 `--user 1000 --group 1000` 命令行参数**，不依赖 user namespace（§5, §7.3） |

## 14. v4 review 修复摘要

| 级别 | 问题 | 修复 |
|------|------|------|
| P1 | preflight 的 `resolve_actual_backend()` 只覆盖联网回退，未覆盖 cgroup 不可用回退：非联网 skill 可能 preflight 走 nsjail rootfs 检查，运行时却因 cgroup 不可用回退 Docker，镜像缺失变成运行时错误 | **`resolve_actual_backend()` 增加 cgroup 可用性探测**（`_check_nsjail_env_available()`），与工厂函数的两条回退轴完全一致；探测结果全局缓存（§6.4） |
| P1 | 工厂函数在 cgroup 探测中手动调用了 `session.__enter__()`，但调用方的 `with` 语句会再调一次 `__enter__`，导致 tmpdir 双重初始化和 cgroup 双重探测 | **cgroup 探测改为无副作用的模块级函数 `_check_cgroup_available()`**，在工厂函数创建 session 之前调用；工厂函数绝不调用 `__enter__`，返回"未进入"的 session 对象（§7.4） |
| P2 | `_output_dir` 生命周期泄漏：`__enter__` 创建 tmpdir，`collect_output_artifacts()` 只 move 文件不删目录，`__exit__` 明确不清理 → 成功路径留空目录，异常路径残留文件 | **`collect_output_artifacts()` 末尾主动 `rmtree(_output_dir)`；`__exit__` 增加 `rmtree(_output_dir, ignore_errors=True)` 兜底**（§6.1 生命周期描述） |
| P2 | §7.6 的 Docker 回退代码示例直接 `return DockerSandboxSession(**kwargs)` 未做路径映射，与 §6.1 已修复的设计矛盾，实现者可能照抄引回 bug | **§7.6 示例改为完整版**，包含 `_to_host_path()` 路径映射 + cgroup 回退轴，并注明"完整版见 §6.1"（§7.6） |
| 措辞 | §4.3 "不再需要宿主机 Docker daemon 的任何配合"与保留 docker.sock + 联网/cgroup 回退仍依赖 Docker 的设计不一致 | **改为明确说明**：nsjail 主路径不需要，但回退路径仍依赖 Docker daemon（§4.3） |

## 15. v5 review 修复摘要

| 级别 | 问题 | 修复 |
|------|------|------|
| P1 | preflight 和运行时的后端决策仍未单源化：`resolve_actual_backend()` 定义在 `sandbox_preflight.py` 中包含 rootfs/bin 检查，但 `create_sandbox_session()` 的回退逻辑在 `sandbox_backend_adapter.py` 中单独维护，只处理联网和 cgroup 两条轴，不处理 rootfs/bin 缺失 → preflight 可能按 Docker 放行而运行时走 nsjail 然后炸 | **`resolve_actual_backend()` 和 `_check_nsjail_available()` 统一定义在 `sandbox_backend_adapter.py`**，工厂函数直接调用 `resolve_actual_backend()` 而不自行维护回退逻辑；`sandbox_preflight.py` 从 adapter 导入，不再自行判定后端（§6.1, §6.4, §7.4） |
| P1 | `_check_nsjail_env_available()` 只在 stderr 含 "cgroup" 时才判定失败：config 损坏、CAP_SYS_ADMIN 不足、pivot_root 失败、AppArmor 拦截等非 cgroup 的 nsjail 启动失败都被误判为"环境可用" | **改为任何非零退出都视为不可用**，cgroup 只是错误分类之一用于日志，不是唯一失败条件；同时增加 `TimeoutExpired` / `FileNotFoundError` 异常捕获（§7.4 `_check_nsjail_available()`） |
| P2 | §10 回退方案说"恢复 docker.sock 挂载"，但主路径已明确保留 docker.sock（nanobot 管理），回退时无需恢复 | **改为**：docker.sock 主路径已保留，回退只需切 `SANDBOX_BACKEND=docker`，`cap_add` 可选移除（§10） |
| P2 | §8 文件清单写 `sandbox_preflight.check_sandbox_image()` 但实际接口名是 `check_sandbox_runtime()` | **修正为 `check_sandbox_runtime()`**（§8） |
