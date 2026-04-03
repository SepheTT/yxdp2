# Deep Agent 精细进度展示方案评审（2026-03-28）

评审对象：

- `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/deep-agent-precise-progress-plan-2026-03-28.md`

评审口径：

- 按 `review-development-plan` rubric 做首轮正式评审
- 同时参考现有代码链路核对方案可行性

## 1. 总体判断

风险较高，不建议按当前版本直接推进。

这份方案的方向是对的，尤其是正确区分了 `tool_runtime_v1` 的“精确进度”和 `code_block_v1` 的“可信摘要”。但它仍缺一个上线阻断项：只强调了 `detail` 的展示脱敏，没有把“落库并经 SSE 下发的 `payload` 必须先裁剪/脱敏”写成硬约束。除此之外，Phase 3 对现有 sandbox 能力有乐观假设，display helper 进入执行主路径后的失败隔离、灰度和回滚也没有补齐。

## 2. 严重问题（P0）

### P0-1 `payload` 的安全边界没有冻结

问题：

- 方案在“Redaction / Truncation Policy”里主要约束的是 `detail`
- 但当前真实链路里，`payload` 会被持久化到 `general_run_events.payload_json`，随后又被 `run_progress` 原样下发到前端
- `tool_runtime_v1` 的 `tool_call_started` 当前就会把原始 `tool_args` 放进 `payload`

代码依据：

- `deep_agent_tool_runtime_service.py:896`：`payload={"tool": tool_name, "args": tool_args}`
- `general_task_service.py:733-742` 与 `general_task_service.py:2173-2182`：`_progress_callback()` 原样写入 `payload`
- `general_run_event_service.py:20-29`：`payload` 进入事件表
- `chat.py:1798-1806` + `data_stream_format.py:65-75`：events 原样进入 `run_progress`

原因：

- 方案把“展示文案安全”和“事件体安全”混成了一件事
- 但真实风险不在 UI 是否渲染，而在数据库和 SSE 是否已经携带了原始敏感数据

影响：

- `write_file.content` 这类大文本正文可能进入数据库与浏览器网络流
- 长命令、敏感参数、潜在用户数据即使不显示在 UI，也已经泄露
- 如果按方案进一步“runtime 侧补足 payload”，风险会继续扩大

建议：

- 把“只允许持久化 sanitized payload”写成强制契约
- 不允许把以下内容写入 `general_run_events`：
  - `write_file.args.content`
  - `read_file` 读取出的正文
  - 完整 `stdout/stderr`
  - 未脱敏的完整命令
- 采用 allowlist 形式生成 `payload.display` 或等价公共字段，只保留：
  - `tool`
  - `target/path`
  - `mode`
  - `cwd`
  - `command_preview`
  - `offset/max_chars`
  - `confidence`

## 3. 重要问题（P1）

### P1-1 display helper 接入执行主路径，但没有失败隔离和回滚设计

问题：

- 方案推荐在 `_progress_callback()` 收口处做统一格式化
- 但没有把“格式化失败不得影响任务执行”写成硬要求
- 也没有定义 feature flag、灰度和回滚路径

代码依据：

- `general_agent_runtime_service.py:337-347` 的 `_emit_progress()` 直接调用 `progress_callback`
- `deep_agent_tool_runtime_service.py:645-659` 的 `emit()` 才有 `try/except`

原因：

- 目前 `code_block_v1` 与 `tool_runtime_v1` 的事件发射容错行为不一致
- 如果把复杂的 display helper 放到回调链路里，helper 自己的 bug 会变成任务执行故障

影响：

- 纯展示层改动可能打断 deep agent 真正执行
- 一旦灰度中出现格式化异常，回滚面会扩大到整个运行链路

建议：

- 明确规定：display helper 必须 best-effort，失败时回退原始 `label/detail`
- 为格式化增强加 feature flag
- 设计灰度期回滚条件：
  - formatter error rate
  - run success rate regression
  - event write failure regression

### P1-2 Phase 3 的 modified diff 依赖当前不存在的 sandbox 元数据能力

问题：

- 方案把 Phase 3 写成“前后列举 `/work`、`/output` 并对比 created / modified”
- 但现有 sandbox `list_directory()` 只返回 `path/type`
- 没有 `mtime/size/hash`，也有 `max_entries` 限制

代码依据：

- `sandbox_backend_adapter.py:99`：接口签名仅返回 `list[dict]`
- `sandbox_backend_adapter.py:623-644`：实现里只写入 `path/type`

原因：

- 文档默认“前后 ls 一下就能知道 modified”，这个前提当前并不成立

影响：

- 现在最多能粗略检测“新文件出现了”
- 不能可靠识别“已有文件被修改”
- 目录项较多时还会漏报

建议：

- 收紧 Phase 3 范围，二选一：
  - 只做 `new outputs` 检测
  - 先补 `list_directory_with_meta/stat` 能力，再谈 modified diff

### P1-3 缺少上线成功标准和灰度期观测阈值

问题：

- 测试计划覆盖了单测和集成验证
- 但没有定义“达到什么标准才能上线”

缺失点：

- 单事件 payload 大小上限
- 单 run 总事件数量上限
- display helper 平均/尾延迟上限
- formatter error rate 阈值
- deep agent 成功率与耗时回归阈值

影响：

- 第二轮评审仍会卡在“实现了，但是否能安全灰度”
- 灰度期间没有明确回滚触发条件

建议：

- 增加“上线验收标准”小节
- 至少定义：
  - payload bytes 上限
  - per-run events 上限
  - formatter error rate 上限
  - run success rate regression 不可超过的阈值
  - run duration regression 不可超过的阈值

## 4. 一般问题与优化项（P2）

### P2-1 正式方案和 Claude 评审附录混在同一文档

问题：

- 当前方案文件尾部直接附带了一大段 Claude 评审

影响：

- 后续难以区分“规范性要求”和“评审意见”
- 下一轮修订时很容易把评论误当成冻结设计

建议：

- 将评审内容拆到独立 review 文档
- 方案正文只保留已采纳后的规范性结论

### P2-2 `code_block_v1` 误报测试样例不够具体

问题：

- 方案承认 `code_block_v1` 只能做启发式摘要
- 但测试计划没有把高风险误报样例写成显式用例

建议补充的误报样例：

- 路径只出现在注释中
- 路径出现在未执行分支中
- 动态拼接路径，如 `f"/output/{name}.html"`
- shell heredoc 中包含 `/output/...` 但实际未落盘

### P2-3 `_progress_callback()` 双入口没有在实施清单中显式点名

问题：

- `general_task_service.py` 中存在两份 `_progress_callback()`
- 方案虽提到了收口，但 File Touch List 没明确点出双入口

影响：

- 执行时只改一处就会出现同步/异步路径分叉

建议：

- 在 File Touch List 和实施步骤中显式写明：
  - `general_task_service.py` 同步路径 `_progress_callback`
  - `general_task_service.py` worker 路径 `_progress_callback`

## 5. 缺失内容

- `payload` 的 allowlist 字段清单
- `payload` 的脱敏与裁剪规则
- display helper 的异常隔离机制
- display helper 的 feature flag / 灰度 / 回滚方案
- 上线验收标准与观测阈值
- Phase 3 所需 sandbox 元数据能力的前置验证
- 文档治理规则：方案正文与评审附录是否允许共存

## 6. 最容易导致反复返工的 5 个点

- 先做 richer `payload` 和更精细文案，但不先解决 raw `payload` 落库与下发问题
- 把格式化逻辑挂进 `_progress_callback()`，却不做 fallback，导致展示问题放大成执行故障
- 按当前 `list_directory()` 能力直接做 modified diff，中途才发现接口不够
- 让 `code_block_v1` 的启发式摘要范围逐步膨胀，最后既不精确也不可信
- 持续把方案与评审写在同一文档里，后续每轮收口成本越来越高

## 7. 建议的修订顺序

1. 先补 P0：冻结“sanitized payload only”契约，并把它写进设计、测试和 rollout 标准
2. 再补执行安全：display helper 的异常隔离、feature flag、灰度与回滚
3. 收紧 Phase 3：改成“new outputs only”或先补 sandbox 元数据能力
4. 补上线验收标准与观测阈值
5. 最后拆文档，保留一份干净的实施版计划，再进入第二轮评审
