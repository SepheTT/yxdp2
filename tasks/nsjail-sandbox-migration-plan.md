# nsjail 沙盒迁移方案：替代 Docker 实现多租户轻量沙盒

> 状态：待评审
> 日期：2026-03-12
> 优先级：高（多租户上线前置条件）

## 1. 问题背景

当前 deep agent 沙盒（`sandbox_backend_adapter.py` → `DockerSandboxSession`）每次执行 skill 都经历完整的容器生命周期：

```
docker run -d → docker exec ×N → docker cp → docker rm -f
```

单用户可接受，但多租户场景下：

- **50 并发用户** → 50 个容器同时运行 → ~25GB 内存（512MB × 50）
- 每次任务 ~2s 容器创建/销毁开销，deep agent 12 步任务总阻塞 ~2s+
- Docker daemon 成为单点瓶颈，高并发下 `docker run` 排队
- DinD（Docker-in-Docker）路径映射（`SANDBOX_HOST_STORAGE_ROOT`）增加运维复杂度

## 2. 目标

| 指标 | 当前（Docker） | 目标（nsjail） |
|------|--------------|---------------|
| 沙盒启动时间 | ~1.5s | < 50ms |
| 每沙盒内存开销 | ~500MB（独立 Python 进程 + overlay 层） | ~50-100MB（共享运行时） |
| 50 并发内存总量 | ~25GB | ~3-5GB |
| 外部依赖 | Docker daemon 常驻 | nsjail 二进制（静态编译，~2MB） |
| DinD 路径映射 | 需要 `SANDBOX_HOST_STORAGE_ROOT` | 不需要（原生进程，路径一致） |
| 清理成本 | `docker rm -f`（~0.5s） | 进程退出即清理（~0ms） |

## 3. nsjail 简介

nsjail 是 Google 开源的轻量级进程隔离工具，基于 Linux namespace + seccomp + cgroups。与 Docker 的核心区别：

- **无 daemon**：直接 fork 子进程，设置 namespace 后 exec 目标程序
- **无镜像层**：通过 bind mount 组装文件系统视图，不需要 overlayfs
- **无网络栈开销**：`CLONE_NEWNET` 创建空网络 namespace，比 Docker `--network none` 更轻
- **隔离级别等同**：PID / mount / network / user namespace + cgroup 限制，与 Docker 相同底层机制

Google 在 Nsjail 的基础上构建了面向公网的代码沙盒（如 Google Colab 后端），安全性经过实战验证。

## 4. 架构设计

### 4.1 运行时环境准备（一次性）

不再依赖 Docker 镜像，改为宿主机目录作为 rootfs：

```
/opt/skill-runtime/              ← 沙盒根文件系统（只读）
├── usr/                         ← 从 python:3.11-slim 镜像导出，或直接宿主机 /usr
├── lib/
├── lib64/
├── bin/
├── etc/
│   ├── passwd                   ← sandbox 用户
│   └── resolv.conf              ← 空文件（禁网时）或真实 DNS
└── opt/
    └── skill-packages/          ← pip install 的 duckdb, pandas, openpyxl, tabulate
        └── ...
```

两种建立方式（任选其一）：

**方式 A — 从现有 Docker 镜像导出（推荐初期迁移）：**
```bash
CID=$(docker create skill-runtime:latest)
docker export $CID | tar -C /opt/skill-runtime -xf -
docker rm $CID
```

**方式 B — 直接在宿主机构建（推荐最终方案）：**
```bash
# 用 debootstrap 或直接复用宿主机 /usr（如果宿主机已有 Python 3.11）
mkdir -p /opt/skill-runtime
# Python + Node.js + packages 安装到此目录
python3 -m venv /opt/skill-runtime/opt/venv
/opt/skill-runtime/opt/venv/bin/pip install duckdb openpyxl pandas tabulate
```

### 4.2 nsjail 配置文件

创建 `infra/nsjail/skill-sandbox.cfg`：

```protobuf
name: "skill-sandbox"
description: "Deep agent skill execution sandbox"

mode: ONCE                        # 执行完即退出
time_limit: 120                   # 总超时（秒），可被代码覆盖

# ── 隔离 ──
clone_newnet: true                # 网络隔离（默认禁网）
clone_newuser: true               # user namespace
clone_newns: true                 # mount namespace
clone_newpid: true                # PID namespace
clone_newipc: true                # IPC namespace
clone_newuts: true                # UTS namespace

# ── 资源限制 ──
rlimit_as_type: SOFT              # 虚拟内存：跟随 cgroup
rlimit_cpu_type: SOFT
rlimit_fsize: 1024                # 最大单文件 1GB
rlimit_nofile: 256                # 最大打开文件数
cgroup_mem_max: 536870912         # 512 MB
cgroup_cpu_ms_per_sec: 1000       # 1 核

# ── 用户映射 ──
uidmap { inside_id: "1000" outside_id: "" count: 1 }
gidmap { inside_id: "1000" outside_id: "" count: 1 }

# ── 文件系统（静态部分） ──
mount {
    src: "/opt/skill-runtime"
    dst: "/"
    is_bind: true
    rw: false                     # rootfs 只读
}
mount {
    dst: "/tmp"
    fstype: "tmpfs"
    rw: true
    options: "size=64m"           # 临时文件限制 64MB
}
mount {
    dst: "/proc"
    fstype: "proc"
}
mount {
    dst: "/dev"
    fstype: "tmpfs"
    rw: true
    options: "size=8m"
}

# ── 动态挂载由代码注入（input_dir, work_dir, output_dir, skill_dir） ──

# ── seccomp ──
seccomp_string: ""                # 默认允许所有 syscall（可收紧）
# 未来可收紧为白名单，禁止 ptrace / mount / reboot 等
```

### 4.3 新的 NsjailSandboxSession

替换 `backend/app/services/sandbox_backend_adapter.py`：

```python
"""Pluggable sandbox backend adapter for deep agent execution.

Supports two backends:
  - nsjail (default, lightweight, multi-tenant friendly)
  - docker (legacy, for environments without nsjail)

Selected via SANDBOX_BACKEND env var ("nsjail" | "docker").
"""
from __future__ import annotations
import logging, os, shutil, subprocess, tempfile
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


# ─── 统一接口 ────────────────────────────────────────────────────

class SandboxSession:
    """沙盒会话基类 / 接口协议"""

    def __enter__(self) -> "SandboxSession":
        raise NotImplementedError

    def __exit__(self, *args) -> None:
        raise NotImplementedError

    def execute_command(self, command: str, timeout: int = 30) -> tuple[int, str, str]:
        raise NotImplementedError

    def collect_output_artifacts(self, host_output_dir: str) -> list[dict]:
        raise NotImplementedError

    def copy_from_runtime(self, container_path: str, host_path: str) -> bool:
        raise NotImplementedError


# ─── nsjail 后端 ──────────────────────────────────────────────────

class NsjailSandboxSession(SandboxSession):
    """nsjail-based sandbox — 多租户友好，无 Docker 依赖。

    每次 execute_command 调用 = 一个 nsjail 子进程 = 一个隔离的 namespace。
    进程退出即清理，无需容器生命周期管理。
    """

    NSJAIL_BIN = os.getenv("NSJAIL_BIN", "/usr/local/bin/nsjail")
    NSJAIL_CFG = os.getenv("NSJAIL_CFG", "/etc/nsjail/skill-sandbox.cfg")
    ROOTFS = os.getenv("NSJAIL_ROOTFS", "/opt/skill-runtime")

    def __init__(
        self,
        *,
        image: str = "",             # 忽略，兼容 Docker 接口
        input_dir: str,
        skill_dir: Optional[str] = None,
        timeout: int = 120,
        network_disabled: bool = True,
        memory_limit: str = "512m",
        cpu_limit: float = 1.0,
    ):
        self.input_dir = input_dir
        self.skill_dir = skill_dir
        self.timeout = timeout
        self.network_disabled = network_disabled
        self.memory_limit = memory_limit
        self.cpu_limit = cpu_limit
        # 每个 session 独立的 work/output 目录（宿主机上）
        self._work_dir: Optional[Path] = None
        self._output_dir: Optional[Path] = None

    def __enter__(self) -> "NsjailSandboxSession":
        # 在宿主机上创建临时 work 和 output 目录
        self._work_dir = Path(tempfile.mkdtemp(prefix="sandbox-work-"))
        self._output_dir = Path(tempfile.mkdtemp(prefix="sandbox-output-"))
        return self

    def __exit__(self, *args) -> None:
        # 清理 work 目录（output 由调用方 collect 后清理）
        if self._work_dir and self._work_dir.exists():
            shutil.rmtree(str(self._work_dir), ignore_errors=True)

    def execute_command(self, command: str, timeout: int = 30) -> tuple[int, str, str]:
        effective_timeout = min(timeout, self.timeout)

        cmd = [
            self.NSJAIL_BIN,
            "--config", self.NSJAIL_CFG,
            "--time_limit", str(effective_timeout),
            # 动态挂载
            "--bindmount_ro", f"{self.input_dir}:/input",
            "--bindmount", f"{str(self._work_dir)}:/work",
            "--bindmount", f"{str(self._output_dir)}:/output",
        ]

        if self.skill_dir:
            cmd.extend(["--bindmount_ro", f"{self.skill_dir}:/skill"])

        # 网络：cfg 里默认禁网，如果要开启则覆盖
        if not self.network_disabled:
            cmd.extend(["--disable_clone_newnet"])

        # 内存限制覆盖（解析 "512m" → bytes）
        mem_bytes = self._parse_memory(self.memory_limit)
        if mem_bytes:
            cmd.extend(["--cgroup_mem_max", str(mem_bytes)])

        # CPU 限制
        cpu_ms = int(self.cpu_limit * 1000)
        cmd.extend(["--cgroup_cpu_ms_per_sec", str(cpu_ms)])

        cmd.extend(["--", "sh", "-c", command])

        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=effective_timeout + 5,   # 留 5s 给 nsjail 自身
            )
            return result.returncode, result.stdout[:16000], result.stderr[:4000]
        except subprocess.TimeoutExpired:
            return 137, "", "nsjail: execution timed out"
        except FileNotFoundError:
            raise RuntimeError(
                f"nsjail not found at {self.NSJAIL_BIN}. "
                f"Install: apt install nsjail 或 从源码编译。"
            )

    def collect_output_artifacts(self, host_output_dir: str) -> list[dict]:
        """直接从宿主机 output 目录收集，无需 docker cp。"""
        if not self._output_dir:
            return []

        output_path = Path(host_output_dir)
        output_path.mkdir(parents=True, exist_ok=True)

        # 移动文件到目标目录
        artifacts = []
        for f in self._output_dir.rglob("*"):
            if f.is_file():
                rel = f.relative_to(self._output_dir)
                dest = output_path / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(f), str(dest))
                artifacts.append({
                    "name": dest.name,
                    "path": str(rel),
                    "size_bytes": dest.stat().st_size,
                })
        return artifacts

    def copy_from_runtime(self, container_path: str, host_path: str) -> bool:
        if not container_path.startswith("/output"):
            return False
        rel = container_path[len("/output"):].lstrip("/")
        src = self._output_dir / rel if self._output_dir else None
        if src and src.is_file():
            shutil.copy2(str(src), host_path)
            return True
        return False

    @staticmethod
    def _parse_memory(mem_str: str) -> Optional[int]:
        mem_str = mem_str.strip().lower()
        if mem_str.endswith("g"):
            return int(float(mem_str[:-1]) * 1024 * 1024 * 1024)
        if mem_str.endswith("m"):
            return int(float(mem_str[:-1]) * 1024 * 1024)
        if mem_str.isdigit():
            return int(mem_str)
        return None


# ─── Docker 后端（保留，向后兼容）──────────────────────────────────

class DockerSandboxSession(SandboxSession):
    """原有 Docker 沙盒，代码不变，仅移入统一接口。"""
    # ... 保留现有 DockerSandboxSession 的全部代码 ...
    pass  # 省略，实际代码保持不动


# ─── 工厂函数 ─────────────────────────────────────────────────────

def create_sandbox_session(**kwargs) -> SandboxSession:
    """根据 SANDBOX_BACKEND 配置创建对应的沙盒会话。"""
    backend = os.getenv("SANDBOX_BACKEND", "nsjail").strip().lower()
    if backend == "docker":
        return DockerSandboxSession(**kwargs)
    elif backend == "nsjail":
        return NsjailSandboxSession(**kwargs)
    else:
        raise ValueError(f"Unknown SANDBOX_BACKEND: {backend}")
```

### 4.4 general_agent_runtime_service.py 改动

仅一处 import 变更：

```python
# 旧代码（第 230 行）
from app.services.sandbox_backend_adapter import DockerSandboxSession

# 新代码
from app.services.sandbox_backend_adapter import create_sandbox_session
```

以及创建会话处（第 245 行）：

```python
# 旧代码
with DockerSandboxSession(image=image, input_dir=host_input_dir, ...) as session:

# 新代码
with create_sandbox_session(image=image, input_dir=host_input_dir, ...) as session:
```

### 4.5 DinD 路径映射的消除

nsjail 以宿主机原生进程运行，`_to_host_path()` 映射不再需要：

```python
# 旧代码（general_agent_runtime_service.py 第 235-237 行）
host_input_dir = _to_host_path(str(input_dir))
if skill_dir:
    skill_dir = _to_host_path(skill_dir)

# 新代码（nsjail 模式下直接用原始路径）
host_input_dir = str(input_dir)
# skill_dir 保持原值
```

`_to_host_path()` 函数保留但仅在 Docker 后端时调用。可在工厂函数层自动处理。

### 4.6 config.py 新增配置项

```python
# 新增
sandbox_backend: str           # "nsjail" | "docker"，默认 "nsjail"
nsjail_bin: str                # nsjail 二进制路径，默认 "/usr/local/bin/nsjail"
nsjail_cfg: str                # nsjail 配置文件路径
nsjail_rootfs: str             # rootfs 目录，默认 "/opt/skill-runtime"

# 保留（Docker 后端兼容）
sandbox_image: str
sandbox_host_storage_root: str
```

对应环境变量：
```bash
SANDBOX_BACKEND=nsjail           # 或 "docker" 回退
NSJAIL_BIN=/usr/local/bin/nsjail
NSJAIL_CFG=/etc/nsjail/skill-sandbox.cfg
NSJAIL_ROOTFS=/opt/skill-runtime
```

## 5. 部署步骤

### 5.1 安装 nsjail（宿主机或服务器）

```bash
# Ubuntu/Debian
apt install -y nsjail

# 或从源码编译（推荐，获取最新版）
git clone https://github.com/google/nsjail.git
cd nsjail && make && cp nsjail /usr/local/bin/
```

### 5.2 准备 rootfs

```bash
# 从现有 Docker 镜像导出（零额外工作）
docker build -t skill-runtime:latest infra/skill-runtime/
CID=$(docker create skill-runtime:latest)
mkdir -p /opt/skill-runtime
docker export $CID | tar -C /opt/skill-runtime -xf -
docker rm $CID

# 验证
ls /opt/skill-runtime/usr/bin/python3    # 存在
ls /opt/skill-runtime/usr/bin/node       # 存在（如需 Node.js）
```

### 5.3 部署 nsjail 配置

```bash
mkdir -p /etc/nsjail
cp infra/nsjail/skill-sandbox.cfg /etc/nsjail/
```

### 5.4 切换后端

```bash
# .env
SANDBOX_BACKEND=nsjail
```

### 5.5 验证

```bash
# 手动测试 nsjail 隔离
nsjail --config /etc/nsjail/skill-sandbox.cfg \
  --bindmount_ro /tmp/test-input:/input \
  --bindmount /tmp/test-work:/work \
  --bindmount /tmp/test-output:/output \
  -- python3 -c "
import os
print('input files:', os.listdir('/input'))
with open('/output/result.txt', 'w') as f:
    f.write('hello from sandbox')
print('done')
"
```

## 6. 需要改动的文件清单

| 文件 | 改动类型 | 说明 |
|------|---------|------|
| `backend/app/services/sandbox_backend_adapter.py` | **重写** | 新增 `NsjailSandboxSession` + `create_sandbox_session` 工厂；保留 `DockerSandboxSession` |
| `backend/app/services/general_agent_runtime_service.py` | **微调** | import 改为 `create_sandbox_session`，nsjail 模式跳过 `_to_host_path` |
| `backend/app/core/config.py` | **新增字段** | `sandbox_backend`, `nsjail_bin`, `nsjail_cfg`, `nsjail_rootfs` |
| `infra/nsjail/skill-sandbox.cfg` | **新增** | nsjail 配置文件 |
| `infra/skill-runtime/Dockerfile` | **保留** | 用于导出 rootfs，以及 Docker 后端回退 |
| `docker-compose.yml` | **可选** | backend 服务去掉 `docker.sock` 挂载（nsjail 模式不需要） |
| `backend/tests/unit/test_deep_agent_runtime.py` | **扩展** | 增加 nsjail 后端的 mock 测试 |

## 7. 回退方案

随时可通过一个环境变量切回 Docker：

```bash
SANDBOX_BACKEND=docker
```

代码完全兼容，`DockerSandboxSession` 原封不动保留。

## 8. 文件路径影响评估（逐层追踪）

### 8.1 路径流转全景

沙盒内有 4 个挂载点，LLM 生成的代码通过这些路径操作文件：

```
沙盒内路径          读写     来源                              宿主机真实路径
────────────────────────────────────────────────────────────────────────────
/input/{file}      只读     stage_input_files() 暂存目录       storage/sandbox_staged/{run_id}/input/
/skill/{file}      只读     version_meta["bundle_root_path"]   storage/skill_bundles/{version_id}/
/work/             读写     沙盒内工作目录                      (Docker: 容器内 tmpfs / nsjail: 宿主机 tempdir)
/output/{file}     读写     产出文件 → collect_output_artifacts storage/sandbox_staged/{run_id}/output/ → storage/artifacts/{run_id}/
```

### 8.2 逐路径分析

#### `/input` — ✅ 无影响

**Docker 现状：**
```python
# general_agent_runtime_service.py:217
input_dir = stage_input_files(run_id, bound_files, ...)
# → 宿主机路径: storage/sandbox_staged/{run_id}/input/

# general_agent_runtime_service.py:235 (DinD 映射)
host_input_dir = _to_host_path(str(input_dir))
# → Docker: docker run -v {host_input_dir}:/input:ro
```

**nsjail 后：**
```python
# nsjail: --bindmount_ro {input_dir}:/input
# input_dir 就是宿主机路径，不需要 _to_host_path 转换
```

**沙盒内代码视角不变：** LLM 生成的代码始终用 `/input/contacts.csv`，和 Docker 完全一样。`stage_input_files()` 拷贝文件到暂存目录的逻辑不变，`_stage_file_list()` 不变，暂存目录结构不变。

**LLM prompt 中的文件列表（第 253-261 行）不变：**
```python
f"- /input/{bf.get('_staged_name') or bf.get('original_name', ...)}"
```

#### `/skill` — ✅ 无影响

**Docker 现状：**
```python
# sandbox_backend_adapter.py:67
cmd.extend(["-v", f"{self.skill_dir}:/skill:ro"])
```

**nsjail 后：**
```python
# --bindmount_ro {skill_dir}:/skill
```

**沙盒内代码视角不变：** 脚本引用 `/skill/scripts/xxx.cjs` 等路径完全不变。`compatibility_scanner.py:462` 的路径检查逻辑 (`/skill/`, `/input/`, `/work/`) 也不受影响——它检查的是沙盒内路径，不是宿主机路径。

#### `/work` — ⚠️ 行为微变，但对 LLM 代码透明

**Docker 现状：**
```python
# sandbox_backend_adapter.py:92
self._exec_raw("mkdir -p /work /output")
# /work 是容器内的目录，容器销毁即消失
```

**nsjail 后：**
```python
# NsjailSandboxSession.__enter__()
self._work_dir = Path(tempfile.mkdtemp(prefix="sandbox-work-"))
# nsjail: --bindmount {self._work_dir}:/work
# 沙盒内 /work 指向宿主机的 /tmp/sandbox-work-xxxx
```

**差异：** Docker 下 `/work` 是容器内的 overlay 层目录；nsjail 下是宿主机 tmpdir 被 bind mount 进去。但沙盒内的代码看到的都是 `/work`，行为完全一致。`__exit__` 时 `shutil.rmtree` 清理，和 Docker `rm -f` 效果相同。

**注意点：** `general_agent_runtime_service.py:343-347` 里 LLM 代码执行时的 `cd /work &&` 前缀不受影响。

#### `/output` — ⚠️ 收集方式变化，但接口兼容

**Docker 现状：**
```python
# sandbox_backend_adapter.py:143
# 需要 docker cp 把容器内 /output 拷贝到宿主机
["docker", "cp", f"{self.container_id}:/output/.", str(output_path)]
```

**nsjail 后：**
```python
# /output 本身就在宿主机上（通过 --bindmount 映射）
# collect_output_artifacts 直接 shutil.move，无需跨越容器边界
```

**对上层代码的影响：** `collect_output_artifacts(host_output_dir)` 的接口签名和返回值格式完全不变，`_persist_artifacts()` 拿到的 artifact list 结构也不变。`general_agent_runtime_service.py:374` 调用处无需改动。

**性能改善：** 去掉了 `docker cp`（涉及 tar 打包/解包），大文件产出速度会显著提升。

### 8.3 涉及路径的代码位置清单

| 文件 | 行号 | 路径引用 | 是否受影响 |
|------|-----|---------|-----------|
| `general_agent_runtime_service.py` | 253-261 | `/input/{file}` prompt 中的文件列表 | ❌ 不变 |
| `general_agent_runtime_service.py` | 266 | `/skill 目录下` prompt 描述 | ❌ 不变 |
| `general_agent_runtime_service.py` | 277 | `node /skill/scripts/xxx.cjs` prompt 示例 | ❌ 不变 |
| `general_agent_runtime_service.py` | 292-295 | `/input`、`/work`、`/output` prompt 描述 | ❌ 不变 |
| `general_agent_runtime_service.py` | 343-347 | `cd /work && python3 -c ...` 执行命令 | ❌ 不变 |
| `general_agent_runtime_service.py` | 235-237 | `_to_host_path()` DinD 映射 | ✅ nsjail 模式下跳过 |
| `sandbox_backend_adapter.py` | 59 | `-v {input_dir}:/input:ro` | ✅ 改为 `--bindmount_ro` |
| `sandbox_backend_adapter.py` | 67 | `-v {skill_dir}:/skill:ro` | ✅ 改为 `--bindmount_ro` |
| `sandbox_backend_adapter.py` | 60 | `-w /work` (workdir) | ✅ 改为 nsjail cwd 配置 |
| `sandbox_backend_adapter.py` | 92 | `mkdir -p /work /output` | ✅ 改为 `__enter__` 中 mkdtemp |
| `sandbox_backend_adapter.py` | 143 | `docker cp ... /output/.` | ✅ 改为直接文件操作 |
| `compatibility_scanner.py` | 462 | `/skill/`、`/input/`、`/work/` 检查 | ❌ 不变（检查沙盒内路径） |
| `github_import_service.py` | 61 | `allowed_paths: ["/input", "/work", "/output", "/skill"]` | ❌ 不变（策略声明） |
| `file_preview_service.py` | 124, 157 | `/input/` 目录描述文字 | ❌ 不变（UI 文案） |
| `general_task_service.py` | 215 | `/skill:ro mount` 注释 | ❌ 不变（注释） |

### 8.4 关键结论

**沙盒内的 4 个路径（`/input`、`/skill`、`/work`、`/output`）对 LLM 生成的代码完全透明。** Docker 的 `-v host:container` 和 nsjail 的 `--bindmount host:container` 做的是同一件事：把宿主机目录映射到沙盒内的固定路径。LLM 写出的代码不会知道底层是 Docker 还是 nsjail。

唯一需要改动的是 `sandbox_backend_adapter.py` 内部的映射实现，以及 `_to_host_path()` 的调用时机。这两处都封装在 adapter 层内部，不影响任何上层调用者。

### 8.5 需要额外关注的边界情况

#### ① `/work` 跨步骤状态保持

Docker 模式下容器常驻（`sleep $timeout`），12 步 `docker exec` 共享同一个容器内的 `/work`，中间步骤写入的文件在后续步骤可见。

nsjail 方案中有两种实现方式：

- **方式 A（推荐）：** 所有步骤共享同一个宿主机 `_work_dir`，每次 `execute_command` 用 `--bindmount` 挂载同一个目录。效果与 Docker 完全一致。**我们的方案已采用此方式。**
- **方式 B（不推荐）：** 每次 `execute_command` 创建新 nsjail 进程且用独立 work 目录。这会导致第 2 步看不到第 1 步写的文件，**破坏现有行为**。

验证点：确保 `NsjailSandboxSession` 中 `self._work_dir` 在整个 session 生命周期内不变，所有 `execute_command` 调用都挂载同一个目录。

#### ② `/output` 跨步骤累积

同理，`self._output_dir` 必须在整个 session 内不变。LLM 可能在第 3 步写入 `/output/chart.png`，第 5 步写入 `/output/report.xlsx`，`collect_output_artifacts` 最后一次性收集。

验证点：`_output_dir` 在 `__enter__` 时创建，`collect_output_artifacts` 在 `with` 块结束前调用（第 374 行），时序正确。

#### ③ 文件权限 / UID 映射

Docker 容器内默认以 root 运行，写入 `/work` 和 `/output` 的文件 owner 是 root。

nsjail 通过 `uidmap/gidmap` 映射，沙盒内 UID 1000 映射到宿主机的调用进程 UID。写入的文件 owner 是 backend 进程用户，`collect_output_artifacts` 和 `_persist_artifacts` 直接可读写，**反而比 Docker 更简单**（Docker 下 `docker cp` 出来的文件可能是 root 属主，需要额外 `chown`）。

验证点：确认 `nsjail.cfg` 中 `uidmap` 的 `outside_id` 设为空字符串（= 调用者 UID）。

#### ④ `/proc`、`/dev` 等特殊文件系统

部分 Python 库（如 `pandas`、`duckdb`）会读取 `/proc/meminfo`、`/proc/cpuinfo` 来决定并行度。nsjail 配置中已挂载 `proc` 文件系统（`fstype: "proc"`），但这是沙盒内的 proc，不会泄露宿主机信息。

验证点：运行 `pandas.read_csv()` + `duckdb.query()` 确认无 `/proc` 相关报错。

## 9. 后续演进

- **seccomp 白名单收紧**：限制系统调用为 Python/Node.js 运行所需的最小集合
- **per-skill rootfs overlay**：不同 skill 可挂载不同的 pip 包集合（无需重建镜像）
- **cgroup v2 精细计量**：按租户统计 CPU/内存/IO 用量，用于计费
- **Kubernetes 后端（v2）**：生产环境用 K8s Job + gVisor，nsjail 作为开发/单机后端
