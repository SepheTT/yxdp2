# Deep Agent 精细进度展示方案（2026-03-28）

## Summary

当前 Deep Agent 运行中的进度展示已经打通了完整链路：

- runtime 通过 `progress_callback` 发事件
- `general_task_service` 将事件写入 `general_run_events`
- `chat.py` 通过 `run_progress` SSE 增量推给前端
- 前端 `RunStatusStrip / RunProgressList` 已经会展示 `label + detail`

真正的问题不是“前端不会显示更细”，而是“后端没有稳定地产出更细的用户可读进度文案”。

同时，当前 deep agent 实际存在两条能力完全不同的执行协议：

- `code_block_v1`
  - 运行时只知道“本轮在思考”“本步执行了一段代码”“stdout/stderr 是什么”
  - 不天然知道本步具体读了哪些文件、写了哪些文件
- `tool_runtime_v1`
  - 运行时天然知道 `read_file / write_file / list_files / execute_command` 的参数
  - 可以精确知道“正在读哪个路径”“正在写哪个文件”“正在执行什么命令”

因此本方案的核心原则是：

- `tool_runtime_v1` 做“精确进度”
- `code_block_v1` 做“可信摘要”
- 不把两条协议承诺成同等精度
- 首期尽量复用现有事件模型与前端组件，不新增一套并行协议

## Goals

- 让用户在运行中明确看到“当前在做什么”，而不只是“第 N 轮 / 第 N 步”
- 在 `tool_runtime_v1` 中显示精确动作目标：
  - 正在读取哪个文件或目录
  - 正在写入哪个文件
  - 正在执行哪个脚本或命令
- 在 `code_block_v1` 中提供更可信的步骤摘要，但不伪装成精确文件级追踪
- 保持刷新恢复一致性：
  - 页面刷新后仍能看到同样的精细进度
  - 不能依赖仅存在于内存中的前端格式化逻辑
- 继续复用现有 `general_run_events`、`run_progress` SSE、`RunProgressList` 组件

## Non-Goals

- 首期不做“逐 token”或“实时 stdout 尾行”直播
- 首期不做 `code_block_v1` 的精确读文件追踪
- 首期不展示文件内容预览，只展示路径、模式、偏移、命令摘要等元信息
- 首期不新增数据库表，也不重写 Chat / Skill Run 页的流式消费底层

## Current State

### 1. 事件链路已经完整

- `backend/app/services/general_task_service.py`
  - `_progress_callback()` 直接把 runtime 事件写入 `general_run_events`
- `backend/app/api/v1/chat.py`
  - 定时读取 `list_general_run_events()`，通过 `run_progress` SSE 发给前端
- `frontend/src/components/chat/RunProgress.tsx`
  - 已显示 `event.label`
  - 如 `event.detail` 非空，也会直接展示

这意味着：只要后端把 `detail` 填好，当前 UI 就能立刻受益。

### 2. `tool_runtime_v1` 已经持有更细的数据，但没转成显示文案

`backend/app/services/deep_agent_tool_runtime_service.py` 里：

- `tool_call_started` 已带 `payload={"tool": tool_name, "args": tool_args}`
- `tool_call_finished / failed` 已带基础 `payload`

但目前：

- `label` 多为 `read_file` / `write_file` / `execute_command`
- `detail` 大多数为空，失败时才塞错误文本
- 前端没有消费 `payload` 去自己格式化

所以用户只能看到“第 N 轮 / read_file / write_file(auto)”这类粗粒度结果。

### 3. `code_block_v1` 先天精度有限

`backend/app/services/general_agent_runtime_service.py` 里当前主要事件为：

- `llm_wait`
- `plan`
- `execute`
- `execute_done`
- `execute_failed`
- `final_answer`

其中 `execute.detail` 目前只是代码块前 100 字符，`execute_done.detail` 主要是 stdout 前 200 字符。它只能说明“这一段代码是什么”，不能天然说明“代码究竟读写了哪些文件”。

## Design Principles

### 1. 展示信息必须诚实

- 能确定时才显示“正在读取 `/input/a.pdf`”
- 不能确定时，不显示成“正在读取 X”，而是显示“执行 Python 代码，目标涉及 `/output/report.html`”
- 不用模糊推断冒充精准追踪

### 2. 后端产出可持久化的展示文案

原因：

- 刷新恢复依赖 `general_run_events`
- Chat 与 Skill Run 两页都复用同一份历史事件
- 前端如果完全依赖 `payload` 即时格式化，会导致“旧事件展示随前端版本变化而漂移”

因此首期采用：

- 后端负责产出用户可读的 `label + detail`
- 同时保留结构化 `payload`，为后续 richer UI 做准备

### 3. 两种协议按能力分层

- `tool_runtime_v1`
  - 精确动作展示
- `code_block_v1`
  - 可信摘要展示
- 可选后续增强：
  - 为 `code_block_v1` 增加“写文件 diff”能力，只提高写入侧精度

## Proposed Changes

### 1. 在现有事件模型上增加“展示契约”

不改 `general_run_events` 表结构，不改 SSE wire shape。

继续使用现有字段：

- `event_type`
- `status`
- `label`
- `detail`
- `payload`

新增约定：

- `label`
  - 面向用户的短动作名
  - 例如：`读取文件`、`写入文件`、`列出目录`、`执行命令`
- `detail`
  - 面向用户的单行摘要
  - 例如：``/input/case.json``、``/output/report.html（append）``、``cd /work && python /skill/scripts/assemble_report.py``
- `payload.display`
  - 为后续 richer UI 预留的结构化展示元信息
  - 首期不是前端必需，但后端统一写入

建议 `payload.display` 结构：

```json
{
  "verb": "read|write|list|exec|plan|artifact|llm",
  "target": "/output/report.html",
  "mode": "append",
  "cwd": "/work",
  "command_preview": "python /skill/scripts/assemble_report.py",
  "offset": 0,
  "max_chars": 12000,
  "confidence": "exact|high|inferred"
}
```

## 2. `tool_runtime_v1`：精确进度展示

### 2.1 `tool_call_started`

对 4 个工具统一把 `label/detail/payload.display` 填完整。

建议展示映射：

| tool | label | detail |
| --- | --- | --- |
| `read_file` | `读取文件` | ``/skill/SKILL.md`` 或 ``/input/case.json（offset=12000, max=4000）`` |
| `write_file` | `写入文件` | ``/output/report.html`` 或 ``/output/report.html（append）`` |
| `list_files` | `列出目录` | ``/skill/scripts/`` 或 ``/input/（recursive）`` |
| `execute_command` | `执行命令` | ``cd /work && python /skill/scripts/assemble_report.py`` |

要求：

- 成功前就显示目标路径或命令，而不是只显示工具名
- `execute_command` 要显示 `cwd + command preview`
- `read_file` 分段读取时展示 offset / max_chars，避免用户误以为一次读完整文件

### 2.2 `tool_call_finished`

成功事件不能只写 `done`，也需要保留“完成了什么”的信息。

建议：

- `read_file`
  - `label = 读取完成`
  - `detail = /skill/SKILL.md（12 KB slice）`
- `write_file`
  - `label = 写入完成`
  - `detail = /output/report.html（append, 18 KB）`
- `list_files`
  - `label = 目录读取完成`
  - `detail = /input/（8 项）`
- `execute_command`
  - `label = 命令执行完成`
  - `detail = python /skill/scripts/assemble_report.py（exit=0）`

要求：

- `finished` 事件里补充目标信息，避免顶部状态条在“最后一个事件是 done”时丢失上下文
- `payload` 中增加适量统计：
  - `chars_read`
  - `chars_written`
  - `entries_count`
  - `exit_code`
  - `stdout_offload_path`

### 2.3 `tool_call_failed`

失败时同时展示“做什么失败了”和“为什么失败”。

建议：

- `label = 读取失败 / 写入失败 / 执行失败`
- `detail = /output/report.html：file already exists and overwrite=false`

不能只显示错误原因，不显示动作目标。

### 2.4 `llm_round_started`

当前 `第 N 轮` 可以保留，但建议补 `detail`：

- `detail = 正在决定下一步工具调用`

这样用户能区分：

- 模型思考中
- 正在读文件
- 正在写文件
- 正在执行脚本

## 3. `code_block_v1`：可信摘要展示

### 3.1 首期不承诺“精确读写追踪”

首期明确不做：

- “精确显示读取了哪些文件”
- “精确显示写了哪些文件”

因为当前 runtime 只是执行一整段代码，没有逐系统调用观测。

### 3.2 首期改进目标

在不引入重监控的前提下，提升现有 `execute` 事件质量：

- 从“代码前 100 字符”改成“对用户有意义的动作摘要”
- 高置信度时展示目标路径
- 低置信度时明确标注为推断

建议策略：

#### A. 执行前代码摘要器

新增轻量 helper，对代码块做只读分析：

- 提取显式路径字面量：
  - `/input/...`
  - `/output/...`
  - `/work/...`
  - `/skill/...`
- 识别常见写入动作：
  - `open('/output/x', 'w')`
  - `Path('/output/x').write_text(...)`
  - shell 中 `> /output/x`
  - `cp ... /output/x`
- 识别常见执行动作：
  - `python /skill/scripts/...`
  - `bash /skill/scripts/...`
  - `node /skill/scripts/...`

输出策略：

- 若识别到高置信度写路径：
  - `label = 执行代码`
  - `detail = 目标写入 /output/report.html`
- 若识别到高置信度脚本执行：
  - `detail = 执行 /skill/scripts/assemble_report.py`
- 若只有模糊上下文：
  - `detail = 执行 Python 代码`

重要约束：

- 不把启发式结果写成“正在读取 X”，除非 runtime 真能确定
- 对推断型摘要，`payload.display.confidence = inferred`

#### B. 执行后产物提示

`execute_done` 后，如果本步导致 `/output` 下新增产物，可在 detail 中追加：

- `本步生成 report.html`
- `本步生成 2 个输出文件`

### 3.3 可选 Phase 2：文件写入 diff

如果需要进一步提高 `code_block_v1` 可信度，建议只做“写入侧精确检测”：

- 在每次 `session.execute_command()` 前后列举 `/work` 和 `/output`
- 对比 created / modified 文件
- 将新增或修改路径写回 `payload.display.outputs`

这样可以精确回答：

- 本步创建了哪些文件
- 本步更新了哪些文件

但仍不能精确回答：

- 本步读取了哪些文件

优点：

- 实现复杂度远低于 `strace`
- 风险和开销可控

限制：

- 对高频大目录 diff 要控制成本
- 只能覆盖写，不覆盖读

### 3.4 明确不建议的方案

不建议首期直接上系统调用级追踪，如：

- `strace`
- eBPF
- 沙箱级文件系统审计

原因：

- nsjail / docker 双后端兼容复杂
- 性能和稳定性风险高
- 为“进度更友好”付出过高复杂度

## 4. 前端展示策略

### 4.1 Phase 1：复用现有 UI

前端首期目标是“零或极少结构改动”。

因为当前：

- `RunProgressList` 已经显示 `label + detail`
- `RunStatusStrip` 已经显示 latest `label/detail`

所以后端文案增强后，前端即可直接受益。

Phase 1 只建议做两个轻量优化：

- 对 `detail` 里的路径和命令使用 `font-mono` 或等宽样式
- 对过长 detail 做截断，但 hover / 展开可见全量

### 4.2 Phase 2：消费 `payload.display`

后续如果需要更强的视觉表达，再让前端理解结构化 `payload.display`：

- `verb` 渲染成中文动作标签
- `target` 渲染成单独路径 chip
- `mode=append` 显示为“追加”
- `confidence=inferred` 显示“推断”样式

这样可以避免后续继续在 `detail` 里拼越来越复杂的字符串。

## 5. Redaction / Truncation Policy

为了避免把敏感信息原样展示到进度条，必须加统一摘要与脱敏策略。

### 5.1 路径

- 路径保留完整 sandbox 路径
- 单字段长度建议上限 160 字符
- 超长时保留头尾并中间省略

### 5.2 命令

- 命令摘要上限建议 120 到 160 字符
- 对明显敏感模式做脱敏：
  - `token=...`
  - `api_key=...`
  - `password=...`
  - `Authorization: Bearer ...`
- 避免把超长 here-doc 或大段 JSON 参数直接灌进 detail

### 5.3 内容

- `read_file` 不在 detail 中展示文件内容
- `write_file` 不在 detail 中展示写入正文
- `execute_command` 不在 detail 中展示 stdout 正文，只展示命令摘要和状态

## 6. Event Examples

### 当前

```text
第 2 轮
read_file
write_file
execute_command
```

### 改进后（`tool_runtime_v1`）

```text
第 2 轮 - 正在决定下一步工具调用
读取文件 - /skill/SKILL.md
读取完成 - /skill/SKILL.md（offset=0, chars=8240）
执行命令 - cd /work && python /skill/scripts/extract.py
命令执行完成 - python /skill/scripts/extract.py（exit=0）
写入文件 - /output/report.html（append）
写入完成 - /output/report.html（append, 18 KB）
```

### 改进后（`code_block_v1`）

```text
第 2 轮思考中 - 已执行 1 步代码，等待模型响应
执行第 2 步代码 - 执行 /skill/scripts/assemble_report.py
第 2 步执行完成 - 本步生成 /output/report.html
生成最终结果 - 已完成报告生成
```

## Implementation Plan

### Phase 1：后端精细文案落地

目标：

- 不改协议
- 不依赖前端新逻辑
- 优先让用户立刻看到更细进度

实施内容：

- 新增共享 helper，例如：
  - `backend/app/services/run_progress_display_service.py`
- 负责：
  - 根据 `event_type + payload + detail` 生成规范化 `label/detail`
  - 做路径/命令摘要与脱敏
  - 输出 `payload.display`
- 接入点：
  - `deep_agent_tool_runtime_service.py`
  - `general_agent_runtime_service.py`
  - 或统一接在 `general_task_service.py::_progress_callback()` 前

推荐做法：

- runtime 侧先补足 payload
- `_progress_callback()` 侧统一调用 display helper 归一化后再落库

这样：

- 同一事件的展示逻辑集中
- Chat / Skill Run / 刷新恢复展示完全一致

### Phase 2：`code_block_v1` 摘要增强

目标：

- 提高“执行代码”类事件的信息量
- 但不虚假承诺精确文件读写

实施内容：

- 为 `general_agent_runtime_service.py` 增加代码摘要器
- 高置信度识别：
  - 输出目标路径
  - 脚本执行入口
- `execute_done` 时增加轻量产物提示

### Phase 3：可选的写入 diff

前提：

- 如果 Phase 2 后仍觉得 `code_block_v1` 太粗

实施内容：

- 为 `session.execute_command()` 前后做 `/work`、`/output` 目录快照
- 对比 created / modified files
- 将结果写到 `payload.display.outputs`
- 展示为：
  - `本步生成 2 个文件`
  - `本步更新 /output/report.html`

## File Touch List

核心文件预计包括：

- `backend/app/services/deep_agent_tool_runtime_service.py`
- `backend/app/services/general_agent_runtime_service.py`
- `backend/app/services/general_task_service.py`
- `backend/app/services/general_run_event_service.py`
- `frontend/src/components/chat/RunProgress.tsx`
- `frontend/src/lib/run-progress.ts`
- `backend/tests/unit/test_deep_agent_runtime.py`
- `frontend/src/lib/run-progress.test.ts`

可新增：

- `backend/app/services/run_progress_display_service.py`

## Test Plan

### 后端单测

- `tool_runtime_v1`：
  - `read_file` started/finished 事件能生成正确 `label/detail`
  - `write_file append=true` 能显示追加模式
  - `execute_command` 会显示 `cwd + command preview`
  - `failed` 事件同时保留目标和错误
- `code_block_v1`：
  - 能从高置信度代码块中提取 `/output/...` 目标
  - 提取失败时回退到保守摘要
  - 不会把低置信度结果冒充 exact
- redaction：
  - 命令中的 token/password 被脱敏
  - 超长命令被截断

### 前端单测

- `RunProgressList` 在 `detail` 存在时正确展示
- `RunStatusStrip` 显示 latest enriched detail
- 过长 detail 被截断但不破坏布局

### 集成验证

- Chat 页运行 `tool_runtime_v1` skill：
  - 顶部状态条显示“读取文件 / 写入文件 / 执行命令”
  - 工具卡片时间线显示对应路径
- Skill Run 页运行同一 skill：
  - 与 Chat 展示一致
- 刷新页面：
  - 已落库的 enriched progress 仍能正确展示
- `code_block_v1` skill：
  - 不再只有代码片段前 100 字符
  - 但不会伪装成精确读文件追踪

## Risks

### 1. `code_block_v1` 启发式摘要误导用户

缓解：

- 仅对高置信度模式输出明确目标
- 低置信度时统一降级为保守文案
- `payload.display.confidence` 明确标记 `exact / high / inferred`

### 2. `execute_command` 命令摘要泄露敏感参数

缓解：

- 统一命令脱敏器
- 统一长度截断
- 禁止把 here-doc 和大 JSON 原样塞进 detail

### 3. `tool_runtime_v1` started/finished 文案不一致

缓解：

- 用共享 display helper 统一生成
- 不在各 runtime 文件里手工拼接不同格式

### 4. 前后端分工不清导致历史事件展示漂移

缓解：

- 首期以“后端生成最终展示文案”为主
- 前端 richer rendering 只作为增强层，不替代持久化文案

## Open Questions

- `code_block_v1` 是否要进入 Phase 3 的“写入 diff”，还是保持到 Phase 2 即可
- `RunProgressList` 是否需要额外区分“精确事件”和“推断事件”的视觉样式
- `artifact_collected` 是否要在时间线中显示文件大小与下载名，还是只显示文件名

## Recommendation

建议按以下顺序推进：

1. 先做 `tool_runtime_v1` 精确进度文案
2. 同步做共享 display helper 和脱敏策略
3. 再做 `code_block_v1` 的保守摘要增强
4. 观察用户反馈后，再决定是否投入“写入 diff”

这样可以用最小改动先把”用户明确知道系统在干什么”这个目标落地，同时避免在 `code_block_v1` 上承诺一个当前 runtime 并不具备的精度。

---

## 8. Payload 安全契约（已冻结）

> 经评审确认：这是 **上线阻断项**，必须在 Phase 1 实施前解决。

### 问题

当前 `tool_call_started` 把原始 `tool_args` 完整写入 `payload`（`deep_agent_tool_runtime_service.py:896`），其中 `write_file.args.content` 可能是几十 KB 的用户正文，`read_file` 结果可能含敏感文档内容，`execute_command` 可能含未脱敏的长命令。`_progress_callback()` 原样持久化到 `general_run_events`，`run_progress` SSE 又完整下发到前端。即使 UI 不展示，数据已经泄露到数据库和浏览器网络流。

### 强制契约

**仅持久化 sanitized payload。** 具体规则：

1. **Payload allowlist（已冻结）：** 只允许以下字段写入 `general_run_events.payload_json`：

   | 工具 | 允许的 payload 字段 |
   |------|-------------------|
   | `read_file` | `tool`, `path`, `offset`, `max_chars` |
   | `write_file` | `tool`, `path`, `mode` — **禁止 `content`** |
   | `list_files` | `tool`, `path`, `recursive` |
   | `execute_command` | `tool`, `cwd`, `command_preview`（截断 + 脱敏后） — **禁止原始 `command`** |
   | `llm_round` | `iteration`, `exec_count` |
   | `execute` (code_block) | `iteration`, `exec_count`, `language` |

2. **禁止写入的内容：** `args.content`、文件读取结果、完整 stdout/stderr、未脱敏命令、here-doc 正文

3. **实现位置：** 在 `_progress_callback()` 调用 display helper 之前，先对 `payload` 做 allowlist 过滤。不依赖 runtime 侧”记得不传”。

4. **`payload.display`** 由 display helper 从已过滤的 payload 生成，不引用原始 args。

### 截断层级

| 层级 | 位置 | 上限 |
|------|------|------|
| 展示级 | display helper | 路径 160 字符，命令 120-160 字符 |
| 存储级 | `append_general_run_event()` | `detail` 1000 字符 |
| payload 级 | allowlist 过滤 | 单字段 500 字符，总 payload 4 KB |

## 9. Display Helper 执行安全（已冻结）

### 异常隔离

**格式化失败不得影响任务执行。** 具体要求：

- display helper 必须包裹在 `try/except` 中，异常时 fallback 到原始 `label/detail`
- 当前 `code_block_v1` 的 `_emit_progress()`（`general_agent_runtime_service.py:337`）不像 `tool_runtime_v1` 的 `emit()`（`deep_agent_tool_runtime_service.py:645`）那样吞异常 — **两处都必须做异常隔离**

### Feature Flag

- 新增 `PROGRESS_DISPLAY_V2=true/false`（环境变量，默认 `false`）
- `false` 时完全跳过 display helper，保留旧行为
- 灰度期间按此开关逐步放量

### 回滚条件

- display helper 错误率 > 1% → 自动关闭 feature flag
- deep agent run 成功率回归 > 2% → 回滚
- 单事件格式化耗时 > 50ms → 视为异常

### 接入点（已冻结）

在 `_progress_callback()` 侧统一处理。**两个入口都必须改：**

- `general_task_service.py:733`（同步路径）
- `general_task_service.py:2173`（异步 worker 路径）

## 10. Phase 3 能力前提（已修正）

### 问题

原方案 Phase 3 描述”前后列举 /work、/output 并对比 created / modified”，但当前 `list_directory()` 接口（`sandbox_backend_adapter.py:99`）只返回 `path/type`，不返回 `mtime/size/hash`，且最多 200 项。无法可靠判断”哪个文件被修改了”。

### 修正

Phase 3 **只做 “new outputs” 检测，不做 modified detection**：

- 执行前记录 `/output` 目录已有文件集合
- 执行后对比，只报告**新增文件**
- 不尝试判断已有文件是否被修改（需要 mtime/hash，当前接口不支持）
- 如果后续需要 modified detection，先扩展 `list_directory_with_meta()` 接口

## 11. 上线验收阈值

### 必须满足

| 指标 | 阈值 | 来源 |
|------|------|------|
| `payload_json` 单行大小 | < 4 KB（p99） | DB 监控 |
| 单 run 事件数 | < 500 条（p99） | DB 监控 |
| display helper 格式化耗时 | < 10ms（p99） | 代码内计时 |
| display helper 错误率 | < 0.1% | 日志统计 |
| deep agent run 成功率 | 不低于基线 ± 2% | 对比灰度前 |
| deep agent run 平均耗时 | 不高于基线 + 5% | 对比灰度前 |

### 灰度策略

1. `PROGRESS_DISPLAY_V2=false`（默认）→ 先部署代码
2. 内部测试环境开启 → 跑 3 天观察指标
3. 生产环境开启 → 持续监控 1 周
4. 任一阈值超限 → 关闭 flag 回滚

## File Touch List（修订版）

核心文件：

- `backend/app/services/deep_agent_tool_runtime_service.py` — payload 补齐
- `backend/app/services/general_agent_runtime_service.py` — payload 补齐 + _emit_progress 异常隔离
- `backend/app/services/general_task_service.py` — **两处** `_progress_callback()` 接入 display helper（line 733 和 line 2173）
- `backend/app/services/general_run_event_service.py` — payload allowlist 过滤
- `frontend/src/components/chat/RunProgress.tsx` — 轻量样式优化
- `backend/tests/unit/test_deep_agent_runtime.py` — 新增精细进度断言

新增：

- `backend/app/services/run_progress_display_service.py` — display helper + 脱敏 + allowlist

观察（首期不改，后续可能需要）：

- `backend/app/services/data_stream_format.py` — SSE wire shape

---

## 评审历史记录

> **本节仅供追踪评审过程，不作为实施依据。所有已采纳决策均已回写正文。**

<details>
<summary>评审轮次摘要（点击展开）</summary>

### Round 1：Claude Code 初审（2026-03-28）

- 代码验证：Current State 描述 100% 与代码一致
- 确认正确：双协议分层、后端持久化文案、复用现有组件、不做 strace
- 发现 P1：display helper 接入点未冻结、write_file.content 泄露风险、双入口副本
- 发现 P2：detail 截断层级不一致、code_block_v1 误报测试缺失、File Touch List 不全
- **误判：** 原结论”可以直接进入实施”过于乐观，未识别 payload 安全问题

### Round 2：Codex 二次评审（2026-03-28）

- P0 发现：raw payload 落库与下发是上线阻断项 → 回写为 Section 8
- P1 发现：display helper 缺失败隔离和 feature flag → 回写为 Section 9
- P1 发现：Phase 3 sandbox list_directory 能力不足 → 回写为 Section 10 修正
- P1 发现：缺上线验收阈值 → 回写为 Section 11
- P2 发现：评审附录混在正文里 → 已拆为独立历史记录
- P2 发现：code_block_v1 误报测试不具体 → 已在 Test Plan 补充要求

</details>
