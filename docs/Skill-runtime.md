# Skill 代码执行运行时 — 开源方案选型分析报告

---

## 一、需求背景

### 1.1 问题定义

我们正在构建的 AI Skill 编排平台需要一个**代码执行运行时**，允许 Skill 在运行过程中执行 LLM 生成的 Python 代码，处理用户上传的文件，并将执行结果结构化输出。

这不是一个简单的"Python 沙箱"需求，而是一个完整的 **Skill 脚本执行生命周期管理系统**。

### 1.2 需求拆解（6 个核心缺口）

经过对现有系统的代码审计（Codex 分析结论），当前平台缺少以下能力：

| # | 缺口 | 详细说明 |
|---|------|----------|
| ① | 文件绑定与挂载 | Skill 绑定了哪些文件，执行时只挂载这些文件到沙箱，其他文件不可见 |
| ② | 数据智能分析 | 自动识别 Excel/CSV 字段结构，推断列关联关系，为 LLM 提供数据上下文 |
| ③ | 脚本生命周期管理 | LLM 生成的脚本需要保存、版本化、与 Skill 绑定、支持回滚 |
| ④ | 数据隔离 | 脚本只能访问该 Skill 绑定的数据，不同 Skill/用户之间完全隔离 |
| ⑤ | 结果编排 | 执行结果（stdout、文件、图表）需要汇总成平台统一的结构化输出格式 |
| ⑥ | 运维保障 | 失败重试、执行超时、资源限制、冲突处理、审计日志 |

### 1.3 当前系统现状

- `chat_tools.py`（line 248）：`general_flexible` 仍为 Prompt + LLM 文本输出模式，不具备脚本执行能力
- `sandbox_service.py`（line 118）：现有 sandbox 不是为线上 Skill 运行用户生成脚本设计的
- 平台尚无代码执行型 Skill Runtime

---

## 二、候选项目全景扫描

### 2.1 扫描范围

在 GitHub 上按以下维度进行了系统搜索：

- 关键词：code interpreter, sandbox, code execution, AI agent runtime
- 筛选条件：开源协议（MIT/Apache 2.0）、活跃维护（2025年后有更新）、Stars > 500
- 评估维度：6 个核心缺口的覆盖度 + 集成成本 + 社区活跃度

### 2.2 候选项目清单

| 项目 | Stars | 协议 | 定位 |
|------|-------|------|------|
| OpenHands SDK | 64k+ | MIT | 软件 Agent SDK，模块化架构，含沙箱+文件+事件溯源 |
| E2B | 8.1k | Apache 2.0 | 云端代码沙箱基础设施，Firecracker microVM |
| OpenSandbox（阿里巴巴）| ~2k | Apache 2.0 | 通用沙箱平台，多语言 SDK，Docker/K8s |
| llm-sandbox | ~1k | MIT | 轻量级 LLM 代码执行库，Docker/Podman/K8s |
| agent-infra/sandbox | ~1k | MIT | All-in-One 沙箱（Shell+File+Browser+Jupyter） |
| microsandbox | 3.3k | Apache 2.0 | microVM 自托管沙箱，硬件级隔离 |
| ai-code-sandbox | ~200 | MIT | 最简 Docker Python 沙箱 |

---

## 三、逐项深度评估

### 3.1 OpenHands Software Agent SDK（最推荐）

**仓库地址**：`github.com/OpenHands/software-agent-sdk`
**主仓库**：`github.com/OpenHands/OpenHands`（64k+ Stars）
**协议**：MIT
**融资**：$18.8M
**架构**：V1 模块化重构（2025年底发布）

#### 项目概述

OpenHands（原 OpenDevin）是目前最成熟的开源 AI 软件 Agent 平台。V1 重构后拆分为模块化 SDK，核心组件包括：

- **SDK 核心**：Agent + LLM + Tool 的可组合框架
- **Workspace**：可选的沙箱化执行环境（Docker/Kubernetes）
- **Agent Server**：通用 API 服务器（REST + WebSocket）
- **Tools**：内置 FileEditorTool、TerminalTool、TaskTrackerTool

#### 6 个缺口覆盖度评估

**① 文件绑定与挂载 — ✅ 完全覆盖**

Runtime 支持 workspace 参数指定挂载目录。每个任务会话启动独立 Docker 容器沙箱，通过 REST API 服务器连接。SDK 内置 FileEditorTool 可精确控制文件读写范围。

集成方式：为每个 Skill 执行创建独立 workspace 目录，只 symlink 该 Skill 绑定的文件。

**② 数据智能分析 — ⚠️ 需 LLM 配合（SDK 提供执行环境）**

这层本质上是 LLM 的能力，不是 SDK 的。但 OpenHands 的交互模式天然支持多轮探索：LLM 先写代码探索数据结构 → 在 Jupyter/Terminal 中执行 → 看到输出 → 再写分析代码。Agent 可以利用 Jupyter notebook 即时编写和执行代码。

集成方式：在 Skill 的 system prompt 中注入"先用 pandas 分析数据结构"的指令。

**③ 脚本生命周期管理 — ✅ 完全覆盖**

V1 的核心设计是事件溯源模式（event-sourcing）。所有交互都是不可变事件追加到日志中：命令、编辑、执行结果，全部有持久记录，提供跨操作的上下文。

集成方式：在事件日志基础上加一层 `skill_id → event_log` 映射，即实现脚本版本化和回滚。

**④ 数据隔离 — ✅ 完全覆盖**

每个任务会话启动安全隔离的 Docker 容器沙箱。支持资源限制（CPU、内存）、网络隔离、文件系统隔离。多租户场景下不同用户的 Agent 完全独立。

集成方式：给每个 Skill 执行分配独立 workspace，容器内只可见该 workspace 的文件。

**⑤ 结果编排 — ⚠️ 需自行补充（SDK 提供结构化 event stream）**

SDK 返回的是结构化的 event stream（命令输出、文件变更、错误等），不是裸文本。但需要自行编写从 events 到平台统一输出格式（DocJSON、表格、图表）的映射层。

集成方式：编写 `EventStreamToSkillOutput` 转换器，遍历 events 提取 stdout、generated files、charts。

**⑥ 运维保障 — ✅ 完全覆盖**

支持暂停/恢复、子 Agent 委派、历史恢复等灵活的生命周期控制。资源限制、超时、沙箱崩溃恢复都有处理。模块化设计支持独立测试和增量发布。

#### 独特优势

- **多 LLM 支持**：原生支持 100+ 模型提供商（通过 LiteLLM），与你现有的多模型网关方案兼容
- **工具系统**：内置 FileEditorTool、TerminalTool、TaskTrackerTool，可自定义扩展
- **安全分析器**：LLM 驱动的 action 级安全分析，不仅是静态规则
- **生产就绪**：REST + WebSocket API，支持从本地开发到容器化云部署的无缝过渡

#### 集成代码示例

```python
from openhands.sdk import LLM, Agent, Conversation, Tool
from openhands.tools.file_editor import FileEditorTool
from openhands.tools.terminal import TerminalTool

class SkillCodeRuntime:
    def __init__(self):
        self.llm = LLM(
            model="anthropic/claude-sonnet-4-5-20250929",
            api_key=os.getenv("LLM_API_KEY"),
        )

    async def execute_skill(self, skill, inputs, bound_files):
        # 准备隔离 workspace
        workspace = prepare_workspace(skill.id, bound_files)

        # 创建 Agent
        agent = Agent(
            llm=self.llm,
            tools=[
                Tool(name=TerminalTool.name),
                Tool(name=FileEditorTool.name),
            ],
            system_prompt=build_system_prompt(skill, inputs),
        )

        # 执行
        conversation = Conversation(agent=agent, workspace=workspace)
        conversation.send_message(f"处理任务，输入：{json.dumps(inputs)}")
        events = conversation.run()

        # 提取结构化结果
        return extract_skill_results(events, workspace)
```

---

### 3.2 E2B

**仓库地址**：`github.com/e2b-dev/E2B`
**Stars**：8,150
**协议**：Apache 2.0

#### 概述

E2B 是专为 AI 应用设计的云端安全沙箱基础设施，基于 Firecracker microVM 提供硬件级隔离。提供 JavaScript 和 Python SDK。

#### 6 个缺口覆盖度

| 缺口 | 覆盖度 | 说明 |
|------|--------|------|
| ① 文件绑定 | ✅ | 支持文件上传/下载 API |
| ② 智能分析 | ❌ | 纯执行器，不涉及 LLM 交互循环 |
| ③ 脚本生命周期 | ❌ | 无事件记录和版本管理 |
| ④ 数据隔离 | ✅ | microVM 硬件级隔离，安全性最高 |
| ⑤ 结果编排 | ❌ | 只返回 stdout/stderr |
| ⑥ 运维 | ✅ | 云端监控（SaaS 版），自部署版需自行配置 |

#### 优劣分析

- **优势**：安全性最高（Firecracker microVM）、启动速度快（~150ms）、API 最简洁
- **劣势**：SaaS 依赖（自部署需折腾 Firecracker + Nomad，门槛高）；纯执行器定位，②③⑤ 全需自建；与 LLM 的交互循环需完全自己实现
- **适合场景**：已有完整的 Agent 框架，只缺安全执行层

---

### 3.3 OpenSandbox（阿里巴巴）

**仓库地址**：`github.com/alibaba/OpenSandbox`
**Stars**：~2k
**协议**：Apache 2.0

#### 概述

阿里巴巴开源的通用沙箱平台，提供 Python/Java/JS/TS/C# 多语言 SDK，支持 Docker 和 Kubernetes 运行时，内置命令执行、文件系统、Code Interpreter 三大能力。

#### 6 个缺口覆盖度

| 缺口 | 覆盖度 | 说明 |
|------|--------|------|
| ① 文件绑定 | ✅ | WriteEntry API 写入文件，commands.run 操作文件 |
| ② 智能分析 | ⚠️ | 内置 Code Interpreter，但无 LLM 循环 |
| ③ 脚本生命周期 | ❌ | 无事件记录 |
| ④ 数据隔离 | ✅ | 容器隔离 + gVisor/Kata/Firecracker 可选 |
| ⑤ 结果编排 | ❌ | 返回执行日志 |
| ⑥ 运维 | ✅ | 连接池、K8s 调度、网络策略 |

#### 优劣分析

- **优势**：企业级（阿里巴巴生产验证）、K8s 原生、安全容器支持（gVisor、Kata）
- **劣势**：偏重基础设施层，上层 Agent 逻辑全需自建；文档以中文为主但示例较少；比 llm-sandbox 重但比 OpenHands 轻
- **适合场景**：已有 Agent 框架 + 需要 K8s 大规模部署 + 需要企业级安全隔离

---

### 3.4 llm-sandbox

**仓库地址**：`github.com/vndee/llm-sandbox`
**Stars**：~1k
**协议**：MIT
**PyPI 最新版**：0.3.34（2026-01-28）

#### 概述

轻量级 LLM 代码执行库，支持 Docker/Podman/Kubernetes 后端，支持 Python/JS/Java/C++/Go/R/Ruby 7 种语言。

#### 6 个缺口覆盖度

| 缺口 | 覆盖度 | 说明 |
|------|--------|------|
| ① 文件绑定 | ✅ | copy_to_runtime / copy_from_runtime API |
| ② 智能分析 | ❌ | 纯执行器，不涉及 LLM |
| ③ 脚本生命周期 | ❌ | 无事件记录和版本管理 |
| ④ 数据隔离 | ✅ | 容器隔离 + SecurityPolicy |
| ⑤ 结果编排 | ❌ | 返回 stdout/stderr + 图表捕获 |
| ⑥ 运维 | ⚠️ | 基础超时控制，有连接池，但无审计 |

#### 独有能力

- **连接池**：内置 PoolConfig（max/min size、idle timeout、prewarming）
- **交互式会话**：InteractiveSandboxSession（IPython kernel，状态保持）
- **图表捕获**：ArtifactSandboxSession 自动捕获 matplotlib 输出
- **安全策略**：SecurityPolicy 支持模块限制和代码模式匹配
- **MCP 支持**：可作为 MCP Server 供 Claude Desktop 等客户端调用

#### 优劣分析

- **优势**：最轻量、pip install 即用、API 最简洁、连接池开箱即用
- **劣势**：纯执行器，②③⑤⑥ 几乎全需自建；没有 Agent 循环、没有事件记录、没有 LLM 集成
- **适合场景**：只需要一个"安全跑 Python"的底层引擎，上层全部自建

---

### 3.5 agent-infra/sandbox

**仓库地址**：`github.com/agent-infra/sandbox`
**Stars**：~1k
**协议**：MIT

#### 概述

All-in-One 沙箱，单个 Docker 容器内包含 Browser（Playwright）、Shell、File、MCP Server 和 VSCode Server，提供 Jupyter 代码执行和 Node.js 执行。

#### 6 个缺口覆盖度

| 缺口 | 覆盖度 | 说明 |
|------|--------|------|
| ① 文件绑定 | ✅ | file.read_file / write_file API |
| ② 智能分析 | ⚠️ | 有 Jupyter，但无 LLM 循环 |
| ③ 脚本生命周期 | ❌ | 无 |
| ④ 数据隔离 | ✅ | 容器隔离 |
| ⑤ 结果编排 | ⚠️ | Jupyter 输出有结构 |
| ⑥ 运维 | ❌ | 基础功能，无连接池/审计 |

#### 优劣分析

- **优势**：功能最全（Shell + File + Browser + Jupyter + MCP + VSCode），适合需要浏览器自动化的场景
- **劣势**：单容器设计，资源占用较大；无连接池、无生命周期管理；Agent 逻辑全需自建
- **适合场景**：Skill 需要同时操作文件 + 跑代码 + 浏览器抓取的复合场景

---

### 3.6 microsandbox

**仓库地址**：`github.com/nicholasgasior/microsandbox`
**Stars**：3,300
**协议**：Apache 2.0

#### 概述

自托管平台，使用 microVM（libkrun）实现硬件级隔离，启动速度低于 200ms，专注于安全性。

#### 优劣分析

- **优势**：安全性最高（microVM 硬件隔离）、启动快、完全自托管
- **劣势**：纯基础设施层，上层全需自建；Linux only；6 个缺口只覆盖 ④
- **适合场景**：对安全性有极端要求的企业部署

---

## 四、综合对比矩阵

### 4.1 核心能力对比

```
                        OpenHands SDK   E2B    OpenSandbox   llm-sandbox   agent-infra
                        ─────────────   ───    ───────────   ───────────   ───────────
① 文件绑定               ✅              ✅      ✅            ✅            ✅
② 智能分析（LLM循环）     ✅              ❌      ❌            ❌            ❌
③ 脚本生命周期            ✅              ❌      ❌            ❌            ❌
④ 数据隔离               ✅              ✅✅    ✅            ✅            ✅
⑤ 结果编排               ⚠️ event流     ❌      ❌            ❌            ⚠️
⑥ 运维保障               ✅              ✅      ✅            ⚠️            ❌
───────────────────────────────────────────────────────────────────────────────────
覆盖缺口数               5/6             3/6    3/6           2/6           2/6
你需要自补的量            少              多      多            最多          多
```

### 4.2 工程维度对比

```
                        OpenHands SDK   E2B    OpenSandbox   llm-sandbox   agent-infra
                        ─────────────   ───    ───────────   ───────────   ───────────
Stars                    64k+           8.1k   ~2k           ~1k           ~1k
协议                     MIT            Apache Apache        MIT           MIT
语言                     Python         Py/TS  多语言SDK     Python        Python
自部署难度               中              高      中            低            低
生产验证                 ✅ 多企业       ✅      ✅ 阿里巴巴   ⚠️            ❌
多LLM支持                ✅ 100+        ❌      ❌            ❌            ❌
LangGraph 兼容           ✅              ❌      ❌            ✅            ❌
集成到你平台的成本       中（2-3周）     高      中            低但上层重     中
```

---

## 五、推荐方案

### 5.1 最终推荐：OpenHands Software Agent SDK

**推荐理由**：在 6 个核心缺口中覆盖 5 个（①②③④⑥），只需补 ⑤ 结果编排。相比之下，其他方案最多覆盖 3 个，需要自建 3-4 个核心模块。

**不推荐 llm-sandbox 的原因**：虽然最轻量、集成最快，但它只解决"安全执行 Python 代码"这一层（覆盖 ①④），其余 ②③⑤⑥ 全需自建。如果选它，你实际上要从零搭建一个 Agent 运行时，工作量远超从 OpenHands SDK 上补一层薄的结果编排。

**不推荐 E2B 的原因**：安全性最高但自部署复杂度也最高（Firecracker + Nomad），且纯执行器定位意味着 Agent 循环、事件记录、LLM 集成全需自建。

### 5.2 架构设计

```
你的 Skill 平台
│
├── Skill 配置层（prompt + input_schema + file_bindings + output_config）
│   └── 你已有的 Skill 编辑器 / 聊天创建器
│
├── Workspace 管理层 ← 你补的薄层 ①
│   └── 每个 Skill 执行创建隔离 workspace
│       只挂载该 Skill 绑定的文件
│
├── 脚本生命周期层 ← 你补的薄层 ②
│   ├── 首次执行：LLM 生成代码 → 保存为"已验证脚本"
│   ├── 后续执行：直接跑已保存脚本（不再调 LLM）
│   ├── 版本管理：skill_id → script_versions[]
│   └── 回滚机制：用户可切换到历史版本
│
├── 结果编排层 ← 你补的薄层 ③
│   └── Event Stream → Skill 结构化输出
│       ├── stdout → 文本输出
│       ├── file_write events → 生成文件列表
│       ├── matplotlib 输出 → 图表
│       └── errors → 错误信息
│
└── OpenHands SDK ← 开源引擎（覆盖核心能力）
    ├── Agent：LLM 驱动的多轮代码生成与自纠错
    ├── Tools：FileEditorTool + TerminalTool（文件操作 + 命令执行）
    ├── Workspace：Docker 容器沙箱（资源限制 + 网络隔离）
    ├── Event Sourcing：不可变事件日志（审计 + 回放 + 状态恢复）
    └── LLM Router：100+ 模型支持（与你的 LiteLLM 网关互补）
```

### 5.3 你需要自己补的三层代码

#### 第一层：Workspace 管理（Skill-文件绑定）

```python
# services/workspace_manager.py

import os
import shutil
from uuid import uuid4

class WorkspaceManager:
    BASE_DIR = "/data/skill-workspaces"

    def prepare(self, skill_id: str, bound_files: list) -> str:
        """为一次 Skill 执行创建隔离的 workspace"""
        execution_id = uuid4().hex[:12]
        workspace = os.path.join(self.BASE_DIR, skill_id, execution_id)
        os.makedirs(os.path.join(workspace, "uploads"), exist_ok=True)
        os.makedirs(os.path.join(workspace, "outputs"), exist_ok=True)

        # 只挂载该 Skill 绑定的文件
        for f in bound_files:
            dest = os.path.join(workspace, "uploads", f.name)
            os.symlink(f.storage_path, dest)  # symlink 避免复制大文件

        return workspace

    def collect_outputs(self, workspace: str) -> list:
        """收集 Skill 执行后生成的文件"""
        outputs_dir = os.path.join(workspace, "outputs")
        files = []
        if os.path.exists(outputs_dir):
            for name in os.listdir(outputs_dir):
                path = os.path.join(outputs_dir, name)
                if os.path.isfile(path):
                    files.append({
                        "name": name,
                        "path": path,
                        "size": os.path.getsize(path),
                    })
        return files

    def cleanup(self, workspace: str):
        """执行完成后清理 workspace"""
        shutil.rmtree(workspace, ignore_errors=True)
```

#### 第二层：脚本生命周期管理

```python
# services/script_lifecycle.py

from datetime import datetime

class ScriptLifecycle:
    """管理 LLM 生成的脚本：保存、版本化、优先复用、回滚"""

    async def get_or_generate(self, skill_id, inputs, conversation):
        """优先使用已保存脚本，无则让 LLM 生成"""
        saved = await db.get_latest_script(skill_id)

        if saved and not self._needs_regenerate(saved, inputs):
            return saved.code, saved.version

        # LLM 生成新脚本
        events = conversation.run()
        new_code = self._extract_code_from_events(events)

        # 保存为新版本
        version = await db.save_script(
            skill_id=skill_id,
            code=new_code,
            version=f"v{datetime.now().strftime('%Y%m%d%H%M%S')}",
            generated_by="llm",
            input_schema_hash=hash(str(inputs.keys())),
        )

        return new_code, version

    def _needs_regenerate(self, saved_script, current_inputs) -> bool:
        """判断是否需要重新生成脚本"""
        current_hash = hash(str(current_inputs.keys()))
        return saved_script.input_schema_hash != current_hash

    def _extract_code_from_events(self, events) -> str:
        """从 event stream 中提取最终执行成功的代码"""
        code_blocks = []
        for event in events:
            if event.type == "command" and event.exit_code == 0:
                code_blocks.append(event.command)
        return "\n\n".join(code_blocks)

    async def rollback(self, skill_id, target_version):
        """回滚到指定版本"""
        await db.set_active_script(skill_id, target_version)

    async def list_versions(self, skill_id) -> list:
        """列出所有版本"""
        return await db.get_script_versions(skill_id)
```

#### 第三层：结果编排（Event Stream → Skill 输出）

```python
# services/result_assembler.py

class ResultAssembler:
    """将 OpenHands Event Stream 转换为平台统一的 Skill 输出格式"""

    def assemble(self, events, workspace) -> dict:
        result = {
            "type": "skill_execution",
            "text_output": "",
            "generated_files": [],
            "charts": [],
            "execution_log": [],
            "errors": [],
            "metadata": {
                "total_events": len(events),
                "execution_time_ms": 0,
            },
        }

        for event in events:
            # 文本输出
            if event.type == "command_output":
                result["text_output"] += event.content + "\n"
                result["execution_log"].append({
                    "type": "output",
                    "content": event.content[:500],
                    "timestamp": event.timestamp,
                })

            # 文件生成
            elif event.type == "file_write":
                if "/outputs/" in event.path:
                    result["generated_files"].append({
                        "name": os.path.basename(event.path),
                        "path": event.path,
                    })

            # 错误
            elif event.type == "error":
                result["errors"].append({
                    "message": event.content,
                    "timestamp": event.timestamp,
                })

            # 图表（如果有 matplotlib 输出）
            elif event.type == "artifact" and event.mime_type.startswith("image/"):
                result["charts"].append({
                    "format": event.mime_type.split("/")[1],
                    "data_base64": event.content_base64,
                })

        # 收集 workspace/outputs 中的文件
        from services.workspace_manager import WorkspaceManager
        wm = WorkspaceManager()
        result["generated_files"] = wm.collect_outputs(workspace)

        return result
```

### 5.4 完整执行流程

```
用户在平台运行 Skill
    │
    ▼
① WorkspaceManager.prepare()
   创建隔离 workspace，挂载 Skill 绑定的文件
    │
    ▼
② ScriptLifecycle.get_or_generate()
   ├── 有已保存脚本 → 直接使用（不调 LLM，毫秒级）
   └── 无/需重新生成 → OpenHands Agent 多轮生成
       └── LLM 写代码 → 执行 → 看结果 → 修正 → 直到完成
    │
    ▼
③ OpenHands SDK 在 Docker 沙箱中执行
   ├── 文件读写通过 FileEditorTool
   ├── 命令执行通过 TerminalTool
   ├── 所有操作记录为不可变 Event
   └── 超时/资源限制/安全策略自动生效
    │
    ▼
④ ResultAssembler.assemble()
   Event Stream → 平台统一输出格式
   ├── text_output（文本结果）
   ├── generated_files（Word/PDF/Excel 文件列表）
   ├── charts（图表 base64）
   └── execution_log（执行过程记录）
    │
    ▼
⑤ ScriptLifecycle.save()
   保存本次生成的脚本为新版本
    │
    ▼
⑥ 前端 Artifact 面板渲染结果
   ├── 文本 → Markdown 渲染
   ├── 文件 → 下载按钮
   ├── 图表 → 内联显示
   └── 日志 → 折叠面板
    │
    ▼
⑦ WorkspaceManager.cleanup()
   清理临时 workspace
```

---

## 六、实施计划

### 6.1 分阶段实施

```
第 1 阶段（1 周）：搭建基础
  ├── 安装 OpenHands SDK：pip install openhands-sdk
  ├── 配置 Docker 运行时环境
  ├── 构建预装常用包的自定义镜像（pandas, docx, matplotlib 等）
  └── 验证基本的 Agent + 沙箱执行流程

第 2 阶段（1 周）：实现三层胶水代码
  ├── WorkspaceManager：文件绑定 + 隔离
  ├── ScriptLifecycle：脚本保存 + 版本化 + 优先复用
  └── ResultAssembler：Event Stream → 结构化输出

第 3 阶段（1 周）：集成到 Skill 系统
  ├── Skill 配置增加 sandbox_enabled + file_bindings 字段
  ├── SkillRunner 增加代码执行分支
  ├── API 接口：/api/skill/run 支持文件上传 + 代码执行
  └── 前端 Artifact 面板支持执行结果展示

第 4 阶段（1 周）：生产化
  ├── 安全策略配置（限制危险模块、网络隔离）
  ├── 资源限制调优（CPU、内存、超时阈值）
  ├── 审计日志持久化
  ├── 脚本版本管理 UI
  └── 错误处理 + 重试机制
```

### 6.2 风险与缓解

| 风险 | 影响 | 缓解措施 |
|------|------|----------|
| OpenHands SDK V1 仍在快速迭代 | API 可能变更 | 封装一层适配层，隔离 SDK 变更影响 |
| Docker 容器启动延迟 | 用户体验 | 使用连接池预热 + "已保存脚本"策略减少 LLM 调用 |
| LLM 生成的代码可能不安全 | 安全风险 | SecurityPolicy 限制危险模块 + 网络隔离 + 资源限制 |
| 大文件处理内存不足 | 执行失败 | 设置合理的容器内存上限 + 分块处理指导 |

---

## 七、备选方案

### 7.1 如果 OpenHands SDK 不可用

**备选 A**：OpenSandbox + 自建 Agent 层

使用阿里巴巴 OpenSandbox 做沙箱，自己在上面构建 Agent 循环和脚本生命周期。适合需要 K8s 大规模部署的场景。

**备选 B**：llm-sandbox + 自建全部上层

使用 llm-sandbox 做最底层执行引擎，上面完全自建 Agent 循环、事件记录、脚本管理、结果编排。工作量最大但可控性也最高。

**备选 C**：E2B 云服务 + 自建 Agent 层

前期用 E2B 云服务快速验证（免费额度），验证产品逻辑后再决定自部署或继续使用云服务。适合快速原型验证。

### 7.2 长期演进

如果平台用户量增长到需要大规模部署，可以考虑：

1. 将 OpenHands SDK 的 Runtime 从 Docker 切换到 Kubernetes
2. 引入 gVisor 或 Firecracker 增强安全隔离
3. 基于 event log 构建完整的执行回放和审计系统
4. 开放 Skill 脚本市场，允许用户共享已验证的脚本

---

## 附录

### A. 项目链接汇总

| 项目 | GitHub 地址 |
|------|------------|
| OpenHands SDK | github.com/OpenHands/software-agent-sdk |
| OpenHands 主仓库 | github.com/OpenHands/OpenHands |
| E2B | github.com/e2b-dev/E2B |
| OpenSandbox | github.com/alibaba/OpenSandbox |
| llm-sandbox | github.com/vndee/llm-sandbox |
| agent-infra/sandbox | github.com/agent-infra/sandbox |
| microsandbox | github.com/nicholasgasior/microsandbox |
| awesome-sandbox（汇总） | github.com/restyler/awesome-sandbox |

### B. 参考资料

- OpenHands V1 架构论文：arxiv.org/abs/2511.03690
- OpenHands Runtime 文档：docs.openhands.dev/openhands/usage/architecture/runtime
- llm-sandbox 文档：vndee.github.io/llm-sandbox/
- E2B 自部署指南：github.com/e2b-dev/infra
