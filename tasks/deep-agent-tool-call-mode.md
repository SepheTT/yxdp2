# Deep Agent 执行模式升级：tool_call 支持

## 现状与问题

### 当前架构

deep_agent（`general_agent_runtime_service.py`）使用**代码块模式**执行技能：
- LLM 在回复中输出 ````python` 或 ````bash` 代码块
- 系统用正则 `_extract_code_block()` 提取代码
- 在 Docker/nsjail 沙箱中通过 `python3 -c` 或 `bash -c` 执行
- 将 stdout/stderr 作为 observation 返回给 LLM，进入下一轮

### 实际遇到的问题

**1. 单步 LLM 输出量过大，导致执行极慢**

以 `pptx-generator` 生成 15 页 PPT 为例：
- LLM 需要一口气生成 700+ 行 JS/Python 代码
- 单次 LLM 调用耗时 3-8 分钟（kimi-k2.5 / MiniMax-M2.5）
- deep_agent 需要 2-4 轮 LLM 调用 → 总耗时 5-15 分钟
- Chat 层 tool_timeout=600s，经常超时后自动重试，浪费时间

**2. 前端无进度反馈**

- `run_skill_sync()` 是同步阻塞调用
- 在整个执行期间（5-15 分钟），SSE 流无任何事件（已通过 keepalive 缓解断连问题，但用户仍无法看到进度）
- 用户体验：长时间空白等待 → 以为失败 → 点停止

**3. 代码块执行的可靠性问题**

- 长代码通过 `python3 -c` + `shlex.quote()` 执行，容易因引号嵌套导致语法错误（已改用临时文件缓解，但不彻底）
- LLM 有时输出的文本包含 ````python` 但不是真正的代码块（如在描述中引用代码），会被误提取执行
- LLM 有时不输出代码块而只输出文本描述，导致 agent 循环空转

**4. 与 MiniMax 官方 Skill 设计不匹配**

MiniMax 官方 skill（pptx-generator、minimax-docx、minimax-xlsx）在 SKILL.md 中描述的工作流是：
- Step 5: 用 `write_file` 写 `slides/slide-01.js`
- Step 6: 用 `write_file` 写 `slides/compile.js`
- Step 7: 用 `execute_command` 运行 `node compile.js`

这是标准的 **tool_call（function calling）模式**——LLM 通过结构化 tool_call 调用工具，每步只发一个小指令。但我们的系统强制让 LLM 把所有操作写成代码块，违背了 skill 的设计意图。

### 两种模式对比

| 维度 | 代码块模式（现有） | tool_call 模式 |
|------|------------------|---------------|
| LLM 单步输出 | 完整代码（几百行） | 一个 tool_call（几十行） |
| 单步耗时 | 3-5 分钟 | 10-20 秒 |
| 总步数 | 1-3 步 | 10-20 步 |
| 总耗时（15 页 PPT） | 5-15 分钟（常超时） | 3-5 分钟（每步不超时） |
| 前端进度 | 无 | 每步推送 |
| 失败恢复 | 从头重来 | 只重试失败的一步 |
| 对 LLM 要求 | 低（任何模型） | 中（需 function calling 稳定） |
| 代码正确性 | 依赖 LLM 一次写对 | 系统处理文件 IO，LLM 只管逻辑 |

## 可选方案

### 方案 1：按 Skill 静态配置

SKILL.md frontmatter 声明 `execution_style: tool_call | code_block`。

- 优点：简单明确，skill 作者控制
- 缺点：不够灵活，用户导入的旧 skill 无声明

### 方案 2：按 LLM 模型自动选择

Claude/GPT-4 → tool_call，kimi/MiniMax → code_block。

- 优点：用户无感
- 缺点：模型能力在变化，硬编码映射会过时

### 方案 3：混合模式（同一次执行内共存）

LLM 在一次执行中可以同时使用两种方式：
- 有 `tool_calls` 字段 → 走 tool_call 处理
- 有代码块 → 走代码块处理
- 纯文本 → 作为最终回复

示例流程：
```
LLM: "我先读取参考文件"
     + tool_call: read_file("/skill/references/design.md")
     → 系统返回文件内容

LLM: "根据参考，生成复杂处理逻辑"
     + ```python
       import pandas as pd
       # 复杂数据处理...
       ```
     → 系统在沙箱执行

LLM: "处理完成，写入文件"
     + tool_call: write_file("/output/result.xlsx", content)
     → 系统写文件
```

- 优点：最灵活，文件操作用 tool_call（快），复杂逻辑用代码块（可靠）
- 缺点：实现复杂度最高

### 方案 4：tool_call 优先 + 代码块降级

默认 tool_call，LLM 连续 2 次 tool_call 格式错误 → 自动切换到代码块模式。

- 优点：兼顾速度和可靠性
- 缺点：切换点判断可能不准

### 方案 5：方案 1 + 方案 3 组合（推荐）

```
Skill 声明 execution_style:
  - "tool_call"    → 注册 tools，LLM 走 function calling
  - "code_block"   → 不注册 tools，LLM 写代码块（现有逻辑）
  - "hybrid"       → 注册 tools + 允许代码块
  - 未声明         → 默认 "hybrid"（向后兼容）
```

- MiniMax 官方 skill（有 scripts/ 目录）→ 导入时自动设为 `tool_call`
- 用户自写 skill → `hybrid`（LLM 自由选择）
- 旧 skill 无声明 → `hybrid`（代码块仍可用）

## tool_call 模式需要注册的工具

| 工具名 | 功能 | 参数 |
|--------|------|------|
| `read_file` | 读取沙箱内文件 | `{path: string}` |
| `write_file` | 写入文件到沙箱 | `{path: string, content: string}` |
| `execute_command` | 执行 bash 命令 | `{command: string}` |
| `list_files` | 列出目录 | `{path: string}` |
| `think` | LLM 内部思考 | `{thought: string}` |

这些工具在沙箱内执行，安全性与现有代码块模式一致。

## 对前端的影响

tool_call 模式的每步都会产生 SSE 事件，前端可以实时展示进度：

```
[tool_call] read_file → /skill/references/design.md ✓
[tool_call] write_file → slides/slide-01.js ✓
[tool_call] write_file → slides/slide-02.js ✓
...
[tool_call] execute_command → node compile.js ✓
[完成] presentation.pptx (2.1MB)
```

## 实现涉及的关键文件

| 文件 | 改动 |
|------|------|
| `backend/app/services/general_agent_runtime_service.py` | 核心：执行循环支持 tool_call + code_block 双模式 |
| `backend/app/services/general_task_service.py` | LLM 调用时传入 tools 定义 |
| `backend/app/services/sandbox_backend_adapter.py` | 新增 `read_file()`、`write_file()` 等沙箱操作方法 |
| `backend/app/api/v1/chat.py` | run_skill 执行期间推送 tool_call 进度事件 |
| `backend/app/services/compatibility_scanner.py` | 导入时根据 skill 特征自动设置 execution_style |
| `frontend/src/app/(reviewer)/chat/[sessionId]/page.tsx` | 展示 tool_call 逐步进度 |

## 建议实现优先级

1. **Phase 1：** hybrid 模式 — 在现有执行循环中加 tool_call 处理能力（注册 tools + 解析 tool_calls），同时保留代码块回退
2. **Phase 2：** 导入时自动配置 — MiniMax 官方 skill 自动设为 tool_call 模式
3. **Phase 3：** 前端进度展示 — Chat 中展示每步 tool_call 的实时进度

Phase 1 约 200-300 行改动，集中在 `general_agent_runtime_service.py`。
