# Deep Agent 精细进度展示方案 v2（2026-03-28）

## Summary

当前 Deep Agent 的运行进度链路已经完整：

- runtime 通过 `progress_callback` 发事件
- `general_task_service` 将事件写入 `general_run_events`
- `chat.py` 通过 `run_progress` SSE 增量推给前端
- 前端 `RunStatusStrip / RunProgressList` 已经会展示 `label + detail`

因此本次改造的核心不是重写前端，而是为运行时事件补齐稳定、可信、可持久化的“用户可读进度文案”。

v2 相比上一版，冻结了 4 个关键决定：

1. 只允许持久化和下发经过裁剪与脱敏的 public payload
2. 统一在 `_progress_callback()` 收口处做文案归一化
3. display helper 必须 best-effort，失败不能影响任务执行
4. `code_block_v1` 首期只做保守摘要；Phase 3 只做 `new outputs` 检测，不做 `modified diff`

此外新增一个产品侧约束：

- 详细进度默认不对普通用户开放
- 管理员有一个显式开关：
  - 打开时显示详细进度
  - 关闭时只显示 skill 执行轮次
- 非管理员即使尝试请求详细模式，后端也必须强制降级为轮次模式

## Goals

- 让用户看到“当前在做什么”，不再只有“第 N 轮 / 第 N 步”
- 在 `tool_runtime_v1` 中显示精确动作目标：
  - 正在读取哪个文件或目录
  - 正在写入哪个文件
  - 正在执行哪个脚本或命令
- 在 `code_block_v1` 中提供可信摘要，但不伪装成精确文件级追踪
- 支持管理员按需切换：
  - `详细模式`：显示完整精细进度
  - `轮次模式`：只显示 skill 执行轮次与终态
- 保证刷新恢复一致：
  - 页面刷新后，已落库的事件仍能还原同样的精细文案
  - 前端不依赖内存态格式化才能看懂历史事件
- 保持现有 `general_run_events` 和 `run_progress` wire shape 不变

## Non-Goals

- 首期不做逐 token 或实时 stdout 尾行直播
- 首期不做 `code_block_v1` 的精确读文件追踪
- 首期不做系统调用级追踪，如 `strace`、eBPF、沙箱审计
- 首期不新增数据库表，也不重写 Chat / Skill Run 页的流式消费底层
- 首期不让前端依赖 `payload` 才能展示进度

## Current State

### 1. 前端已经会显示 `label + detail`

- `RunProgressList` 当前直接展示 `event.label`
- 若 `event.detail` 非空，也会一起展示

这意味着后端文案一旦补齐，当前 UI 可以立即收益。

### 2. `tool_runtime_v1` 天然具备精确度

`tool_runtime_v1` 的四个工具本身就知道目标参数：

- `read_file(path, offset, max_chars)`
- `write_file(path, append/overwrite)`
- `list_files(path, recursive)`
- `execute_command(command, cwd, timeout_seconds)`

所以这条协议可以做“精确进度”。

### 3. `code_block_v1` 先天精度有限

`code_block_v1` 当前只知道：

- 本轮在思考
- 本步执行了一段代码
- stdout/stderr 的摘要

因此这条协议只能做“可信摘要”，不能承诺“精确读写了哪些文件”。

### 4. 真实风险不只在 `detail`

当前 `payload` 会：

- 被写入 `general_run_events.payload_json`
- 被 `list_general_run_events()` 读出
- 被 `run_progress` 原样经 SSE 发到前端

因此 v2 明确要求：

- 不仅 `detail` 要脱敏
- `payload` 本身也必须先裁剪和脱敏

## Frozen Decisions

### 1. 持久化事件只允许 public payload

冻结决定：

- runtime 可以产生内部事件对象
- 但写入 `general_run_events` 和经 SSE 下发的事件，必须是 public event
- public event 只允许包含 allowlist 字段

不允许进入 public payload 的内容：

- `write_file` 的正文内容
- `read_file` 返回的文件正文
- 完整 `stdout/stderr`
- 完整命令行
- 未脱敏的 token、password、api_key、Authorization 等敏感值

### 2. 统一在 `_progress_callback()` 收口归一化

冻结决定：

- `deep_agent_tool_runtime_service.py` 和 `general_agent_runtime_service.py` 负责产出足够的原始语义字段
- `general_task_service.py` 中两处 `_progress_callback()` 负责：
  - 调用 display helper
  - 生成 public `label/detail/payload`
  - 写库

这样可以保证：

- Chat
- Skill Run
- 刷新恢复

三种展示都来自同一份归一化结果，不会分叉。

### 3. display helper 必须 best-effort

冻结决定：

- 格式化失败不能影响真正任务执行
- helper 必须 `try/except`
- 一旦失败，回退到原始 `label/detail`
- 同时写日志和指标

### 4. `code_block_v1` Phase 3 只做 `new outputs`

冻结决定：

- 在当前 sandbox 能力下，只做“本步新增了哪些输出文件”
- 不做“modified diff”
- 如果未来确实需要 modified 检测，必须先增加 sandbox 元数据能力，再开新 phase

### 5. 详细进度是管理员可切换视图，不是默认对所有用户开放

冻结决定：

- 默认展示模式是 `rounds`
- 只有管理员可以切到 `detailed`
- 非管理员的有效模式永远是 `rounds`
- 该限制必须由后端强制执行，不能只靠前端隐藏

模式定义：

- `rounds`
  - 只展示轮次级与终态级事件
- `detailed`
  - 展示完整精细事件

这意味着：

- 即使事件表里存了 sanitized detailed events
- 非管理员或管理员关闭开关时，API 与 SSE 仍只返回轮次级子集

## Public Event Contract

不修改现有表结构和 SSE 外层协议，继续使用：

- `event_type`
- `status`
- `label`
- `detail`
- `payload`

新增 public event 约定：

- `label`
  - 面向用户的短动作名
- `detail`
  - 面向用户的一行摘要
- `payload.display`
  - 结构化展示元信息
- `payload.stats`
  - 小型统计信息

建议结构：

```json
{
  "display": {
    "verb": "read|write|list|exec|plan|artifact|llm|code",
    "target": "/output/report.html",
    "mode": "append",
    "cwd": "/work",
    "command_preview": "python /skill/scripts/assemble_report.py",
    "offset": 0,
    "max_chars": 12000,
    "confidence": "exact|high|inferred"
  },
  "stats": {
    "chars_read": 8240,
    "chars_written": 18432,
    "entries_count": 8,
    "exit_code": 0,
    "new_outputs": ["/output/report.html"]
  }
}
```

allowlist 规则：

- `display.target` 允许路径
- `display.command_preview` 允许脱敏后的命令摘要
- `stats` 只允许小型数值和短列表
- 不允许任意透传原始 `args`

## Visibility Modes

为运行进度新增一个“展示粒度”概念：

- `rounds`
- `detailed`

有效模式计算规则：

- `admin + toggle_on` → `detailed`
- `admin + toggle_off` → `rounds`
- `non_admin` → 强制 `rounds`

### 1. `rounds` 模式可见事件

`rounds` 模式下只返回：

- `queued`
- `started`
- `llm_round_started` / `llm_wait`
- `completed`
- `failed`

可选：

- `final_answer`

不返回：

- `tool_call_started`
- `tool_call_finished`
- `tool_call_failed`
- `execute`
- `execute_done`
- `execute_failed`
- `artifact_collected`
- 其他文件/命令级细节事件

### 2. `detailed` 模式可见事件

`detailed` 模式返回完整的 sanitized detailed events。

### 3. 过滤原则

过滤必须在服务端完成：

- `GET /chat/sessions/{session_id}` 的 progress hydration
- Chat 流式 `run_progress`
- Skill Run 页的 hydration 与流式进度

前端可以额外做 UI 折叠，但不能作为权限边界。

## Display Limits

展示级限制：

- `label` 目标长度：24 个可见字符以内
- `detail` 目标长度：160 个字符以内
- `command_preview` 目标长度：160 个字符以内
- 单路径目标长度：160 个字符以内

存储级限制：

- `detail` 仍沿用现有数据库 1000 字符兜底截断
- `payload_json` 需要新增大小守卫
- public payload 目标上限：`<= 2 KB / event`
- 硬上限：`<= 4 KB / event`

超过上限时：

- 优先截断 `command_preview`
- 压缩 `new_outputs`
- 仍超限则退化为：

```json
{
  "display": {"verb": "exec", "confidence": "inferred"},
  "stats": {"trimmed": true}
}
```

## Security And Redaction Policy

### 1. 路径

- 保留 sandbox 内路径
- 超长时保留头尾并中间省略

### 2. 命令

- 只保留命令摘要，不保留完整原文
- 脱敏规则至少覆盖：
  - `token=...`
  - `api_key=...`
  - `password=...`
  - `Authorization: Bearer ...`

### 3. 文件内容

- `read_file` 只允许显示路径、offset、max_chars、chars_read
- `write_file` 只允许显示路径、append/overwrite、chars_written
- 禁止把正文塞进 `detail` 或 public payload

### 4. stdout/stderr

- `detail` 不展示 stdout/stderr 正文
- public payload 只允许：
  - `exit_code`
  - `stdout_offload_path`
  - 是否截断
- 如果需要错误原因，保留脱敏后的简短 error summary

## Runtime Responsibilities

### 1. `tool_runtime_v1` 只发 public-ready 原始语义

runtime 侧不再发完整原始 `tool_args`，而是发最小必要字段。

建议原始事件 payload：

| tool | allowed raw fields |
| --- | --- |
| `read_file` | `tool`, `path`, `offset`, `max_chars` |
| `write_file` | `tool`, `path`, `append`, `overwrite`, `chars_requested` |
| `list_files` | `tool`, `path`, `recursive`, `max_entries` |
| `execute_command` | `tool`, `cwd`, `command_preview`, `timeout_seconds` |

要求：

- `write_file` 事件禁止携带正文
- `execute_command` 事件禁止携带完整命令
- `tool_call_finished` 增加小型统计：
  - `chars_read`
  - `chars_written`
  - `entries_count`
  - `exit_code`
  - `stdout_offload_path`

### 2. `code_block_v1` 只发保守摘要所需字段

建议事件 payload：

- `llm_wait`
  - `iteration`
  - `exec_count`
- `execute`
  - `language`
  - `code_summary`
  - `summary_confidence`
- `execute_done`
  - `language`
  - `exit_code`
  - `new_outputs`
- `execute_failed`
  - `language`
  - `exit_code`
  - `error_summary`

要求：

- 不把完整代码块写入 payload
- 不把 stdout 正文写入 payload

## Display Formatting Rules

### 1. `tool_runtime_v1`

建议映射：

| event_type / tool | label | detail |
| --- | --- | --- |
| `llm_round_started` | `第 N 轮` | `正在决定下一步工具调用` |
| `tool_call_started + read_file` | `读取文件` | ``/skill/SKILL.md`` 或 ``/input/case.json（offset=12000, max=4000）`` |
| `tool_call_finished + read_file` | `读取完成` | ``/skill/SKILL.md（chars=8240）`` |
| `tool_call_started + write_file` | `写入文件` | ``/output/report.html（append）`` |
| `tool_call_finished + write_file` | `写入完成` | ``/output/report.html（append, 18 KB）`` |
| `tool_call_started + list_files` | `列出目录` | ``/input/（recursive）`` |
| `tool_call_finished + list_files` | `目录读取完成` | ``/input/（8 项）`` |
| `tool_call_started + execute_command` | `执行命令` | ``cd /work && python /skill/scripts/assemble_report.py`` |
| `tool_call_finished + execute_command` | `命令执行完成` | ``python /skill/scripts/assemble_report.py（exit=0）`` |
| `tool_call_failed` | `读取失败 / 写入失败 / 执行失败` | ``目标路径或命令：错误摘要`` |

### 2. `code_block_v1`

首期只做保守摘要：

- 若识别到高置信度脚本执行：
  - `detail = 执行 /skill/scripts/assemble_report.py`
- 若识别到高置信度输出目标：
  - `detail = 目标写入 /output/report.html`
- 若只识别到语言：
  - `detail = 执行 Python 代码`

不允许：

- 把推断结果写成“正在读取 X”
- 把推断结果标成 `exact`

### 3. `code_block_v1` 新增输出检测

Phase 3 只做：

- `/output` 和 `/work` 的前后路径集合对比
- 只产出 `new_outputs`

不做：

- `modified outputs`
- 文件内容级 diff

## Integration Point

新增共享 helper，建议：

- `backend/app/services/run_progress_display_service.py`

职责：

- 接收 runtime event
- 构建 public payload
- 生成最终 `label/detail`
- 执行脱敏与截断
- 做 payload 大小守卫

推荐调用方式：

```python
def _progress_callback(event):
    try:
        public_event = normalize_public_run_progress_event(event)
    except Exception:
        logger.exception("progress normalization failed")
        public_event = fallback_public_run_progress_event(event)
    append_general_run_event(... public_event ...)
```

必须修改的收口点：

- `general_task_service.py` 同步路径 `_progress_callback()`
- `general_task_service.py` worker 路径 `_progress_callback()`

此外需要新增一个服务端过滤层，建议能力：

- `filter_run_progress_events_for_viewer(events, *, role, detail_mode)`

职责：

- 计算 effective mode
- 非管理员一律强制 `rounds`
- `rounds` 模式下仅保留轮次级/终态级事件
- `detailed` 模式下保留完整 sanitized detailed events

## Frontend Strategy

### Phase 1

前端只做轻量增强：

- 继续直接渲染 `label + detail`
- `detail` 中路径和命令用等宽样式
- 过长 detail 截断，但展开可见

新增管理员开关：

- 仅管理员可见
- 默认关闭
- 关闭时使用 `rounds`
- 打开时使用 `detailed`

建议位置：

- Chat 页顶部 `RunStatusStrip` 附近
- Skill Run 页顶部状态条附近

建议持久化：

- 先用本地持久化，例如 `localStorage`
- key 类似：`runProgressDetailMode`
- 首期不要求写入全局系统设置

切换行为：

- 切换后重新请求 session hydration
- 重新建立后续流式请求
- 不要求对历史已接收数据做本地升/降级推导，直接以后端重发为准

### Phase 2

若需要 richer UI，再消费 `payload.display`：

- `confidence=inferred` 加“推断”样式
- `target` 显示为路径 chip
- `mode=append` 显示为“追加”

首期不依赖 Phase 2 才能获得收益。

说明：

- 非管理员永远不会看到这个开关
- 即使手工篡改前端请求为 `detailed`，后端也必须返回 `rounds`

## Rollout And Observability

### 1. Feature Flags

新增建议开关：

- `DEEP_AGENT_PROGRESS_ENRICHMENT_ENABLED`
- `DEEP_AGENT_PROGRESS_ENRICHMENT_CODE_BLOCK_ENABLED`
- `DEEP_AGENT_PROGRESS_ADMIN_DETAIL_TOGGLE_ENABLED`

默认策略：

- 先只开 `tool_runtime_v1`
- `code_block_v1` 摘要增强单独灰度
- 管理员详细模式开关默认关闭

### 2. Metrics

至少补以下指标：

- `progress_enrichment_events_total`
- `progress_enrichment_fallback_total`
- `progress_enrichment_errors_total`
- `progress_event_payload_bytes`
- `progress_event_trimmed_total`
- `deep_agent_run_success_rate`
- `deep_agent_run_duration_ms`

### 3. Rollout Gates

建议灰度成功标准：

- public payload 平均大小 `<= 2 KB / event`
- 超限裁剪率 `< 1%`
- formatter fallback rate `< 0.1%`
- deep agent 成功率回归不超过 `1` 个百分点
- deep agent `p95` 耗时回归不超过 `3%`

触发回滚条件：

- formatter error rate 持续升高
- payload 超限裁剪率异常
- run success rate 明显回落
- SSE 事件解析错误上升

## Implementation Plan

### Phase 0：事件契约与安全兜底

目标：

- 先解决 public payload 安全问题
- 再做 richer progress

实施内容：

- 新增 `run_progress_display_service.py`
- 定义 allowlist payload schema
- 在 helper 中实现：
  - payload 脱敏
  - payload 裁剪
  - `label/detail` 格式化
  - payload 大小守卫
- 在两处 `_progress_callback()` 接入 helper
- helper 异常时回退原始 `label/detail` + 空 public payload
- 增加服务端 progress 过滤层，先支持 `rounds` 与 `detailed` 两种模式
- 默认 effective mode 为 `rounds`

### Phase 1：`tool_runtime_v1` 精确进度

目标：

- 先让可精确的协议真正精确

实施内容：

- 调整 `deep_agent_tool_runtime_service.py`
- `tool_call_started` 不再透传完整 `args`
- `tool_call_finished/failed` 补充小型统计字段
- 统一输出足够的 public-ready 原始语义字段
- 由 helper 生成中文 `label/detail`
- Chat / Skill Run 前端增加管理员专属开关，并将 detail mode 带入 hydration / stream 请求

### Phase 2：`code_block_v1` 保守摘要

目标：

- 提升 `execute` 事件可读性
- 但不虚假承诺文件级精度

实施内容：

- 为 `general_agent_runtime_service.py` 增加代码摘要器
- 高置信度识别：
  - 脚本入口
  - 输出目标路径
- 低置信度时回退到语言级摘要
- 输出 `confidence=high|inferred`

### Phase 3：`new outputs` 检测

目标：

- 给 `code_block_v1` 增加更有价值的执行后反馈

实施内容：

- 在执行前后列举 `/output` 与必要时的 `/work`
- 只比较路径集合
- 写入 `stats.new_outputs`
- 在 `execute_done.detail` 中补：
  - `本步生成 report.html`
  - `本步生成 2 个输出文件`

前提：

- 不需要 sandbox 新接口
- 如果目录规模导致性能或漏报不可接受，则直接停止在 Phase 2

## File Touch List

核心文件预计包括：

- `backend/app/services/deep_agent_tool_runtime_service.py`
- `backend/app/services/general_agent_runtime_service.py`
- `backend/app/services/general_task_service.py`
- `backend/app/services/general_run_event_service.py`
- `backend/app/services/run_progress_display_service.py`
- `frontend/src/components/chat/RunProgress.tsx`
- `frontend/src/lib/run-progress.ts`
- `backend/tests/unit/test_deep_agent_runtime.py`
- `backend/tests/unit/test_general_engine.py`
- `frontend/src/lib/run-progress.test.ts`

必须显式覆盖的两个收口点：

- `general_task_service.py` 的同步 `_progress_callback()`
- `general_task_service.py` 的 worker `_progress_callback()`

观察项：

- `backend/app/llm/data_stream_format.py`
- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/app/skills/[skillId]/run/page.tsx`

说明：

- 首期不要求修改 SSE 外层结构
- 仅观察是否需要为后续 richer payload 渲染补额外辅助字段

## Test Plan

### 后端单测

`tool_runtime_v1`：

- `read_file` started/finished 事件生成正确 `label/detail`
- `write_file append=true` 正确显示追加模式
- `execute_command` 正确显示 `cwd + command_preview`
- `tool_call_failed` 同时保留目标和错误摘要
- `write_file` 事件不包含正文
- `read_file` 事件不包含正文

payload 安全：

- `args.content` 不会进入 public payload
- token/password/api_key/Authorization 被脱敏
- 超长命令被裁剪
- 超大 payload 被压缩到上限内

权限与模式：

- 非管理员请求 `detailed` 时，effective mode 仍为 `rounds`
- 管理员请求 `rounds` 时，详细事件不会下发
- 管理员请求 `detailed` 时，能拿到完整 sanitized detailed events
- `rounds` 模式下只返回轮次级与终态级事件

fallback：

- helper 抛错时，任务继续执行
- helper 抛错时，事件仍能以 fallback 形式落库

`code_block_v1` 摘要：

- 能从高置信度代码块中提取脚本入口
- 能从高置信度代码块中提取输出目标路径
- 低置信度时回退到保守摘要
- 不会把推断结果标成 `exact`

误报样例：

- 路径只出现在注释中
- 路径只出现在未执行分支中
- 动态路径拼接
- heredoc 中出现路径但未落盘

`new outputs`：

- 新文件出现时能被识别
- 无新文件时不会误报
- 大目录被截断时不会伪装成完整结果

### 前端单测

- `RunProgressList` 正确渲染 enriched `detail`
- `RunStatusStrip` 正确显示 latest enriched `detail`
- 过长 detail 截断但不破坏布局
- fallback 事件与 enriched 事件都能正常展示
- 管理员能看到 detail mode 开关，非管理员看不到
- 管理员关闭开关时只展示轮次事件
- 管理员打开开关时展示详细事件

### 集成验证

- Chat 页运行 `tool_runtime_v1`：
  - 顶部状态条显示“读取文件 / 写入文件 / 执行命令”
  - 工具卡片时间线显示对应路径
- Skill Run 页运行同一 skill：
  - 展示与 Chat 一致
- 刷新页面：
  - 已落库的 enriched progress 正常恢复
- `code_block_v1`：
  - 不再只有代码片段前 100 字符
  - 但不会伪装成精确文件追踪

## Acceptance Criteria

- `tool_runtime_v1` 用户可见事件不再出现仅有工具名而无目标信息的 started/finished 事件
- public payload 不包含正文类字段
- 历史刷新与实时流看到的文案一致
- formatter 失败不会影响任务执行
- `code_block_v1` 摘要增强不会把推断当作精确事实
- Phase 3 若启用，只报告 `new outputs`，不宣称 modified files
- 非管理员无法看到 detailed events
- 管理员关闭开关时只能看到轮次级进度
- 管理员打开开关时才能看到详细进度

## Risks

### 1. `code_block_v1` 启发式摘要误导用户

缓解：

- 限定为高置信度模式
- 强制 `confidence` 标记
- 低置信度统一降级

### 2. 事件增强导致 payload 体积膨胀

缓解：

- allowlist payload
- 大小守卫
- metrics 监控
- 超限自动退化

### 3. display helper 成为新故障点

缓解：

- best-effort
- feature flag
- fallback
- 灰度回滚

### 4. 只在前端做开关会造成详细事件泄露

缓解：

- 后端按角色和 detail mode 过滤
- 非管理员强制降级为 `rounds`
- hydration 与 SSE 两条链路都执行同样过滤

## Open Questions

- `/work` 是否也要参与 `new outputs` 检测，还是首期只看 `/output`
- `artifact_collected` 是否展示文件大小，还是只展示文件名
- `code_block_v1` 是否在 Phase 2 后就停止，不进入 Phase 3
- 管理员 detail mode 是否只做本地持久化，还是后续升级为用户偏好设置

## Recommendation

建议按以下顺序推进：

1. 先做 Phase 0，冻结 public payload 安全边界
2. 再做 `tool_runtime_v1` 精确进度
3. 灰度稳定后再做 `code_block_v1` 保守摘要
4. 若用户仍明显觉得信息不足，再评估是否开启 `new outputs` 检测

这样可以先把真正低风险、高收益的部分落地，同时避免在 `code_block_v1` 上承诺当前 runtime 并不具备的精度。

---

## 评审历史

> **本节仅供追踪，不作为实施依据。已采纳结论均已体现在正文中。**

<details>
<summary>Round 1：Claude Code 评审 v2（2026-03-28）</summary>

### 对比 v1 评审发现的修复情况

| v1 / Codex 发现 | v2 处理 | 验证 |
|----------------|---------|------|
| P0: raw payload 落库泄露 | ✅ Section "Frozen Decisions #1" + "Runtime Responsibilities" + allowlist 规则 | payload 安全已冻结为上线阻断项 |
| P1: display helper 无异常隔离 | ✅ Section "Frozen Decisions #3" + Integration Point 伪代码 | best-effort + try/except + fallback 已冻结 |
| P1: Phase 3 sandbox 能力假设 | ✅ Section "Frozen Decisions #4" + Phase 3 明确只做 new outputs | 不再承诺 modified detection |
| P1: 缺上线验收阈值 | ✅ Section "Rollout And Observability" + Acceptance Criteria | 指标和灰度门控已补齐 |
| P1: 双入口未点名 | ✅ File Touch List 显式列出两个收口点 | 覆盖 |
| P2: 评审混在正文 | ✅ v2 是干净正文 | 评审拆出 |
| P2: 误报测试不具体 | ✅ Test Plan 补了 4 类误报样例 | 注释/未执行分支/动态拼接/heredoc |

**v1 的所有 P0/P1/P2 在 v2 中全部得到处理。**

### 代码事实验证

| v2 声明 | 代码确认 | 结论 |
|---------|---------|------|
| `tool_call_started` 把完整 `tool_args` 写入 payload | `deep_agent_tool_runtime_service.py:896` — `payload={"tool": tool_name, "args": tool_args}` | ✅ 正确——这正是 P0 的根源 |
| `_progress_callback()` 有两处 | `general_task_service.py:733` 和 `:2173` | ✅ 正确 |
| `code_block_v1` 的 `_emit_progress` 无 try/except | `general_agent_runtime_service.py:337-355` — 直接调 `progress_callback`，无异常包裹 | ✅ 正确——`tool_runtime` 的 `emit` 有 try/except（line 645），但 `code_block` 的没有 |
| `detail` 存储截断 1000 字符 | `general_run_event_service.py:27` | ✅ 正确 |
| `payload_json` 是 TEXT 列 | `database_pg.py:390` | ✅ 正确——无大小限制，v2 提出的 4KB 硬上限需要在 helper 中实现 |

### 新增评价

**整体评价：v2 质量显著高于 v1。v1 的上线阻断项（P0 payload 安全）已完全修复。可以进入实施。**

**无新 P0。**

#### P1（1 条）

**1. `_emit_progress` 的异常隔离仍需在实施时确认**

v2 正确识别了"display helper 必须 best-effort"（Frozen Decisions #3），且 Integration Point 的伪代码在 `_progress_callback()` 层做了 try/except。但注意：

- 如果 display helper 在生成 `label/detail` 时抛异常，`_progress_callback()` 的 try/except 可以兜住
- 但如果 runtime 侧的 `_emit_progress()`（`general_agent_runtime_service.py:347`）在调用 `progress_callback()` 之前就因为构造 payload 而抛异常，这个 try/except 管不到

建议实施时确认：Phase 2 的 `code_block_v1` 代码摘要器如果放在 `_emit_progress()` 内部而非 `_progress_callback()` 内部，也需要包裹 try/except。或者统一约定"所有摘要逻辑都在 `_progress_callback()` 内的 helper 中执行，runtime 只发原始字段"。

#### P2（2 条）

**2. Phase 0 → Phase 1 的 runtime 侧改动耦合**

v2 将实施拆成 Phase 0（安全兜底）+ Phase 1（精确进度）。但 Phase 0 的 helper 需要 runtime 传入 public-ready 字段（如 `command_preview` 而非完整 `command`），这意味着 Phase 0 不能完全独立——它需要同时改 `deep_agent_tool_runtime_service.py` 的 emit 调用。

建议在 Phase 0 中明确：runtime 侧 emit 改动（去掉 `args` 完整透传、改为 allowlist 字段）属于 Phase 0 而非 Phase 1。

**3. `new_outputs` 列表的大小上限**

Phase 3 的 `stats.new_outputs` 是一个路径列表。如果某步生成了大量临时文件（如 100+ 个），这个列表可能导致 payload 超限。建议加一条：`new_outputs` 最多 20 项，超出时只记录计数。

### 确认正确的设计决策

| 决策 | 评价 |
|------|------|
| Phase 0 先解决安全再做 richer progress | ✅ 正确优先级——先堵泄露，再加功能 |
| allowlist payload 而非 denylist | ✅ 正确——denylist 会漏，allowlist 更安全 |
| 两个 feature flag 分别控制 tool_runtime 和 code_block | ✅ 合理——两种协议风险不同，独立灰度 |
| 灰度门控指标具体且可量化 | ✅ 优秀——成功率回归 1%、p95 耗时回归 3%、fallback rate 0.1% |
| `detail` 展示级 160 字符 + 存储级 1000 字符双层截断 | ✅ 合理——展示清晰，存储留余量 |
| payload 硬上限 4KB + 目标 2KB | ✅ 合理——足够容纳 display + stats，不会膨胀 |
| 误报样例覆盖注释/未执行分支/动态拼接/heredoc | ✅ 比 v1 显著改善 |

### 总结

v2 已经修复了 v1 的所有阻断问题。**可以进入实施。** 唯一需要实施时注意的是 P1（摘要逻辑的异常隔离位置），以及 P2 的 Phase 0/1 耦合和 new_outputs 大小上限。

</details>
