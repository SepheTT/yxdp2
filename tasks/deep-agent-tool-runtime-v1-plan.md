# 导入 Bundle Skill 的脚本优先执行协议（`tool_runtime_v1`）

## Summary

目标不是改造现有 `deep_agent` 的代码块链路，而是为“导入的、带 `scripts/` / 资源目录的 bundle skill”新增一条**独立、隔离、可回滚**的执行协议，使模型优先编排已有脚本与文件，而不是现场重写大段 Python/JS。该方案同时满足 4 个目标：

- 复用导入 skill 的现成脚本与资源能力
- 单步更短、总体更快
- 协议更稳定、失败更可恢复
- 前端可实时看到每一步进度

核心设计：

- 保留现有 `runtime_mode=deep_agent`，但在其内部新增 `execution_protocol`
- 现有 deep agent 保持 `code_block_v1`，逻辑不改
- 新导入 bundle skill 可选择 `tool_runtime_v1`
- `tool_runtime_v1` 只允许结构化调用固定的 sandbox 工具，不允许代码块执行
- Chat 通过运行时事件实时展示步骤进度；事件同时持久化，保证刷新/恢复能力
- 在进入 Phase 1 之前，先做当前模型的 function calling 稳定性验证；验证不过则不进入实现阶段

## Key Changes

### 1. 运行时分层与隔离

新增版本级执行协议字段：

- `execution_protocol: "code_block_v1" | "tool_runtime_v1"`
- 默认值：`code_block_v1`
- 仅当 `runtime_mode == "deep_agent"` 时生效
- `tool_runtime_v1` 首期只支持 bundle skill（要求有 `bundle_root_path`）

运行时 dispatch 规则：

- `runtime_mode != "deep_agent"`：保持现有 default runtime，不变
- `runtime_mode == "deep_agent" && execution_protocol == "code_block_v1"`：继续走现有 `general_agent_runtime_service.py` 的 `run_deep_agent()`，不改其循环和提示词语义
- `runtime_mode == "deep_agent" && execution_protocol == "tool_runtime_v1"`：走新增的独立 runner（建议新模块 `deep_agent_tool_runtime_service.py`）

明确约束：

- **不**在现有 `run_deep_agent()` 的 while loop 里混入 tool_call 分支
- **不**做“同一条 assistant 消息同时执行 tool_calls 和代码块”的 message-level hybrid
- 回滚方式是切回 `execution_protocol=code_block_v1` 或关闭 feature flag / allowlist，而不是改旧链路逻辑

### 2. 新协议 `tool_runtime_v1`

协议定位：

- 模型负责“编排”
- 现成脚本负责“计算/生成”
- 模型优先读 `SKILL.md`、`references/`、`scripts/`，然后通过工具完成文件准备、命令执行、结果检查

首版只注册 4 个工具：

- `read_file(path)`
- `write_file(path, content, overwrite=true)`
- `list_files(path, recursive=false, max_entries=200)`
- `execute_command(command, cwd="/work", timeout_seconds=30)`

路径与权限规则：

- 可读路径：`/skill`、`/input`、`/work`、`/output`
- 可写路径：`/work`、`/output`
- 禁止写 `/skill`、`/input`
- 路径必须标准化并校验，禁止 `..`、符号逃逸、跨根目录访问
- `write_file` 的 `content` 首期设置大小上限，建议默认 `256 KB`；超过上限直接返回结构化错误，不允许把大文件正文塞进 tool arguments
- `execute_command` 在 sandbox 内执行，`cwd` 仅允许 `/work`、`/work` 子目录、`/skill/scripts` 及其子目录
- 命令允许引用 `/skill/scripts/...`
- 当 `cwd` 位于 `/skill/scripts` 时，仍不得向 `/skill` 写入；所有中间文件和产物必须落在 `/work` 或 `/output`
- 首期不支持直接执行 `scripts/` 目录之外的任意 `.py` 作为入口，避免模型猜错 helper/library 文件

协议语义：

- `tool_runtime_v1` 中**不允许代码块执行**
- 如果模型输出代码块，运行时不执行，返回结构化错误给模型自修正，提示“该协议只支持 tool calls”
- 模型如需临时胶水逻辑，使用 `write_file("/work/...") + execute_command(...)` 完成，不引入第二套执行协议

system prompt 约束必须明确写入：

- 明确声明当前协议只允许 function/tool calling，不允许 fenced code block
- 明确列出仅有的 4 个工具及各自允许路径
- 明确要求优先复用 `/skill/scripts`、`references/`、`assets/`，禁止重写已有脚本逻辑
- 明确要求大内容不要通过 `write_file` 直接传参生成，优先用脚本或模板文件完成
- 明确要求只有在所有必要工具步骤完成后，才能输出最终自然语言答复
- 当收到 tool error 时，应优先修正参数、路径或执行顺序，而不是切换成代码块

### 3. Bundle Skill 的“脚本优先”契约

行为原则：

- 优先调用 `/skill/scripts` 下已有脚本
- 优先复用 `references/`、`assets/`、模板文件
- 缺输入时只写少量中间文件到 `/work`
- 不鼓励让模型重写已有脚本逻辑

导入约定：

- bundle skill 的可执行入口首期只认 `scripts/` 目录
- `compatibility_scanner` 新增 `suggested_execution_protocol`
- 同时输出 `script_manifest` / `entrypoint_hints` 到 `compatibility_report_json`，供提示词注入与导入展示使用
- GitHub/import 流程将 `suggested_execution_protocol` 持久化到版本记录；管理员可 override

这让“有脚本的导入 skill”获得稳定默认行为：

- 有现成脚本：模型编排脚本
- 无现成脚本：仍走旧 `code_block_v1`，不强切新协议

### 4. 工具调用循环与错误恢复

新 runner 的 LLM 循环复用现有 `general_task_service.py` 中 `_call_llm_with_tools()` 的能力或抽出共享 helper，但新 runner 自己维护独立循环，不修改旧 deep agent 语义。

循环规则：

- assistant 返回 `tool_calls`：逐个执行并回写 `tool` 消息
- assistant 返回纯文本且无 `tool_calls`：视为最终答复
- tool 参数 JSON 解析失败：返回工具错误消息，允许模型自修正
- 未知工具 / 非法路径 / 写保护冲突 / timeout：返回结构化错误，允许模型在下一轮调整
- 连续 N 轮（建议 2）协议错误仍未修复：直接 fail，避免空转
- `max_rounds` 与 `agent_policy.max_steps` 对齐；建议 `tool_runtime_v1` 上限更高但单步更短
- `execute_command` 返回 `exit_code/stdout/stderr/truncated`，stdout 长时采用现有 offload 思路，把完整输出写到 `/work/...` 并回传预览与路径

工具 trace 结构要保留：

- tool 名称
- 参数摘要
- 执行耗时
- exit_code
- stdout/stderr 预览
- truncation / offload 信息
- 产物发现信息（如 `/output/*.pptx`）

### 5. 进度事件与前端同步

新增运行时事件模型 `RunProgressEvent`，最少包含：

- `run_id`
- `seq`
- `event_type`
- `status`
- `label`
- `detail`
- `payload_json`
- `created_at`

建议新增持久化表 `general_run_events`：

- 支持 SSE 中途断连后的恢复
- 支持刷新页面后的步骤回放
- 避免把内部步骤污染到 `chat_messages`

事件类型首版：

- `queued`
- `llm_round_started`
- `tool_call_started`
- `tool_call_finished`
- `tool_call_failed`
- `artifact_collected`
- `completed`
- `failed`

Chat 集成方式：

- `run_skill_sync()` 增加可选 `progress_callback`
- `tool_runtime_v1` runner 每次工具执行前后触发 callback，并写入 `general_run_events`
- `chat.py` 在 `run_skill` 执行线程中订阅这些事件，向前端发新的 SSE 事件类型 `run_progress`
- 前端聊天页在 pending 的 `run_skill` 卡片内渲染步骤流；运行结束后可折叠显示历史步骤
- `tool_call/tool_result` 仍表示 chat 层外部工具，不把 deep agent 内部步骤硬塞成 chat message

API / 响应变化：

- `GeneralTaskDetailResponse` 增加 `execution_protocol`
- 新增 `GET /api/v1/general-tasks/{run_id}/events`
- Chat SSE 增加 `run_progress` 事件类型，payload 至少包含 `toolCallId`、`runId`、`event`

### 6. 数据模型与接口变化

数据库：

- `skill_versions.execution_protocol VARCHAR DEFAULT 'code_block_v1'`
- `general_runs.execution_protocol VARCHAR DEFAULT 'code_block_v1'`
- 新增 `general_run_events` 表（`run_id + seq` 唯一）
- `compatibility_report_json` 扩展字段：
  - `suggested_execution_protocol`
  - `script_manifest`
  - `entrypoint_hints`

Schema / 类型：

- `ExecutionProtocol = Literal["code_block_v1", "tool_runtime_v1"]`
- `CreateSkillVersionRequest.execution_protocol?: ExecutionProtocol`
- `GeneralTaskDetailResponse.execution_protocol: str`
- 供内部使用的 `RunProgressEvent` dataclass / pydantic schema
- 新增 `ToolRuntimeToolResult` 结构化返回类型（至少用于 `execute_command`）

实现触点补充：

- `skill_service`：
  - 手工创建 version 时保存 `execution_protocol`
  - `skill_md` 导入创建 general version 时保存 `execution_protocol`
  - deep_agent 校验 / preflight 逻辑识别新协议
- `github_import_service`：
  - 导入 bundle skill 时写入 `execution_protocol`
  - refresh / re-import 时继承或覆盖 `execution_protocol`
- `skill_eval_service`：
  - 复制 version、创建派生 version 时保留 `execution_protocol`
- `skill_test`：
  - 测试 deep_agent skill 时允许显式选择 `execution_protocol`
  - skill_version 直测路径要能读取版本上的 `execution_protocol`
- `general_task_service`：
  - `create_general_task`、`run_skill_sync`、`_run_task`、`get_general_task` 全链路读写 `execution_protocol`
- `general_tasks` API / schema：
  - 返回值中暴露 `execution_protocol`

校验规则：

- `execution_protocol == "tool_runtime_v1"` 必须满足：
  - `runtime_mode == "deep_agent"`
  - `bundle_root_path` 非空
  - `runtime_status == "ready"`
- `execution_protocol == "tool_runtime_v1"` 时，preflight 不再要求 `allow_code_execution=True` 才能运行任意代码块，但仍要求 sandbox image / timeout / runtime 基础能力有效
- 手工创建 deep_agent skill 默认仍为 `code_block_v1`
- 导入 bundle skill 可自动设为 `tool_runtime_v1`，但允许管理员显式改回旧协议

### 7. 安全、稳定性与回滚

安全约束：

- 所有路径统一标准化校验
- 不允许写 `/skill` 与 `/input`
- `execute_command` 继续跑在现有 sandbox 中，沿用 `network_enabled`、timeout、memory/cpu 限制
- 工具调用日志只记录摘要，避免把大文件内容全部写入 trace
- stdout/stderr 有预览上限，超长内容 offload 到 `/work`

稳定性策略：

- 协议错误 fail-fast，不 silently fallback 到代码块
- tool loop 的 message history 压缩逻辑沿用 default runtime 思路，避免长会话膨胀
- 只要版本没切 `execution_protocol`，旧 deep agent 完全不受影响
- `tool_runtime_v1` 首期只面向 allowlist skill / listing 灰度启用

回滚策略：

- 全局 flag：`DEEP_AGENT_TOOL_RUNTIME_ENABLED`
- 灰度 allowlist：按 `skill_id` / `listing_id`
- 回滚优先级：
  1. 关 allowlist
  2. 关全局 flag
  3. 将特定版本切回 `code_block_v1`
- 不依赖修改旧 `run_deep_agent()` 来回滚

## Implementation Changes

### Phase 0: function calling 可行性验证

- 选定当前计划使用的实际模型集合，至少覆盖你当前 deep_agent 可能使用的主模型
- 做最小实测，不只看 API 是否返回 `tool_calls`，还要验证多轮稳定性：
  - 单工具调用稳定返回
  - 连续 5 到 10 步工具调用不丢参数
  - JSON arguments 不被截断或污染
  - 流式场景下 `tool_calls` 组装完整
  - 纯文本最终答复与工具调用轮次切换正常
- 用 2 到 3 个接近真实 bundle skill 的样例任务验证：
  - 读取 references 后执行脚本
  - 写 `/work` 输入文件后执行 `python` 或 `node` 脚本
  - 脚本失败后模型根据错误重试
- 若当前主模型在这些场景下稳定性不足，则 Phase 1 暂停，备选方案是：
  - 缩小新协议适用模型范围
  - 增加模型白名单
  - 或延后新协议实现

### Phase 1: 新协议最小闭环

- 新增 `execution_protocol` 字段与 dispatch
- 新增独立 runner `tool_runtime_v1`
- 实现 4 个 sandbox 工具
- 完成 `tool_runtime_v1` 的专用 system prompt，并把“禁止代码块”“脚本优先”“大内容不走 write_file”写成硬约束
- 保持旧 `run_deep_agent()` 不变
- `general_runs` 写入 `execution_protocol`
- 打通 `skill_service`、`github_import_service`、`skill_test` 的 `execution_protocol` 读写
- 跑通一个最小 bundle skill（例如 `scripts/hello.py` / `scripts/compile.js`）的端到端执行

### Phase 2: 进度事件与 Chat 实时展示

- 新增 `general_run_events`
- runner 发事件 + DB 落盘
- Chat `run_skill` 线程桥接 `run_progress` SSE
- 第一版只桥接 `run_skill` 的实时执行，不把 deep agent 内部步骤写入 `chat_messages`
- 前端 pending `run_skill` 卡片显示步骤列表、状态、耗时和失败信息
- 运行完成后卡片保留摘要；artifact 行为保持现有逻辑

### Phase 3: 导入自动判定与运营可控

- `compatibility_scanner` 产出 `suggested_execution_protocol`
- `github_import_service` / listing refresh 持久化协议
- 管理端 / 版本详情展示协议信息
- allowlist + flag 灰度
- 为常见导入 skill（PPT/Docx/Xlsx）做样板回归集

## Test Plan

### 协议与隔离回归

- 旧 `deep_agent + code_block_v1` 路径行为不变，现有 skill 回归通过
- `execution_protocol` 未设置时默认旧协议
- `runtime_mode=default` 完全不受影响
- `tool_runtime_v1` 关闭 flag / 不在 allowlist 时不会误切旧 skill
- `skill_eval_service` 复制版本后 `execution_protocol` 不丢失
- `skill_test` 读取 skill_version 直测时不会误回退到 `code_block_v1`

### 工具与安全

- `read_file` 读取 `/skill`、`/input`、`/work` 成功
- `write_file` 仅能写 `/work`、`/output`
- `write_file` 内容超过上限时返回结构化错误，且不会写入半截文件
- 路径逃逸（`../`、绝对非法路径）被拒绝
- `execute_command` timeout / exit non-zero / stdout 超长 / stderr 超长都返回结构化结果
- `execute_command` 的 `cwd=/skill/scripts` 与其子目录可用，但 `cwd=/skill` 根目录和其他只读目录不可用
- helper `.py` 不会因“任意 py 都可执行”而被错误当作入口

### 模型与提示词

- 当前目标模型在 Phase 0 的 function calling 稳定性验证全部通过
- 模型输出代码块时，runner 不执行代码块，而是返回协议错误并观察模型是否改用 tool calls
- system prompt 能稳定约束模型优先调用脚本，而不是现场生成大段 Python/JS

### 端到端行为

- bundle skill 含 `scripts/compile.js`：模型写输入文件 -> 执行脚本 -> 生成 artifact
- bundle skill 含 `references/`：模型先读参考再执行脚本
- 多步任务中某一步失败：模型收到 tool error 后能修正并继续
- 连续协议错误超过阈值：run 失败且错误清晰，不空转
- 产物写入 `/output` 后被正常收集并下载

### 进度与前端

- `run_progress` 事件顺序与 `seq` 一致
- 运行中前端能实时看到 `tool_call_started/finished`
- SSE 中断后可通过 `GET /general-tasks/{run_id}/events` 恢复步骤
- run 完成后卡片展示最终结果，步骤列表折叠保留
- 旧 chat 工具流不受影响

## Assumptions And Defaults

- 首期只解决“导入 bundle skill 的脚本优先执行”，不改 hand-written deep_agent 的主协议
- `tool_runtime_v1` 首期只支持 deep_agent bundle skill，不扩展到 native_json/default runtime
- 首期不支持 message-level hybrid；单次 run 只走一种协议
- 首期脚本入口只认 `scripts/` 目录；不自动执行 bundle 根目录任意 `.py`
- 若 bundle 无脚本或不适合新协议，默认仍保留 `code_block_v1`
- 进度展示以 Chat 运行页为第一消费者；`general_run_events` 作为通用底座，后续再给其他页面复用
- 当前仓库没有现成的 `general_run_events` / `run_progress` 通道，因此 Phase 2 需要新增完整存储与 SSE 契约，不假设已有基础设施可直接复用
