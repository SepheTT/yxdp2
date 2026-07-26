# Default Agent 多候选选择与空响应证据化修复短 Plan

> 状态：EXECUTED AND VERIFIED — Claude closure APPROVE 2026-07-26
> 基线：`main = origin/main = 432f163f7496278257e03ebb65bc248ae366fb8d`
> 分支：`codex/default-agent-choice-empty-envelope`
> 日期：2026-07-26

## 1. 冻结目标与代价

只关闭两个独立问题：

1. Default Agent 已交付多个当前仍可运行的能力时，任何隐式 dispatch 都必须先显示现有能力选择 CTA；用户点击或回复编号后才形成精确 `requested_skill_id`。
2. Child Deep Agent 的 HTTP 成功响应不能再被压成无证据的 `LLM returned empty response`；新增窄的 response envelope，按当前响应证据分类，并且只对明确可恢复分类执行一次恢复。

本轮明确接受的产品代价：

- discovery 返回至少两个重新校验后仍可运行的候选时，一律多一次用户点击；自动执行只在唯一可运行 child 候选且 `can_auto_select=true` 时保留。
- 候选包含 child-run 与 Entry Shell；选择界面保持原顺序，不推荐、不置顶。
- 本规则覆盖 2026-07-22/23 计划中“唯一 auto-fit 可直接执行、其他 flag=false 项不影响”的旧契约。

完成条件：

- 原 PPT 请求交付 6 个有效候选时，点击前零 child run、零 Entry Shell 跳转，页面显示 6 个原序候选。
- 用户选择后只执行或导航到该精确能力；普通下一条消息不会继承旧选择。
- 空结果运行 trace 能区分 `truncated`、`reasoning_only`（仅在真实字段已确认时）、`sanitized_away`、`true_empty`、`invalid`；LLM audit 关联真实 parent/child `run_id`。
- 每个 run 的新分类恢复总计最多一次；无当前响应证据时不重试，不修改全局 token、thinking 或模型策略。

## 2. 已证因果链与证据强度

- Parent Run `d16b315e-d63b-44c4-beb8-e7170f4c8924` 的 focused `list_skills` 返回 6 个 `can_launch=true` 的演示候选；parent trace 记录模型随后直接调用 `pptx-generator2`。
- 只有 `pptx-generator2` 为 `can_auto_select=true`；旧契约和 `run_skill_executor` 允许直接执行，宿主无法验证模型脑内的 `semantic-fit` 唯一性。
- 前端选择控件存在，但该轮没有产生 `selection` event/payload。
- Child Run `92d8020d-f9eb-4ad5-9832-0945eacf2da2` 的运行事件记录首轮 requested max tokens 为 1024；同时间窗口唯一匹配的 `llm_call_audit` 记录 HTTP 200、`completion_tokens=1024`，但因 `source_kind=unknown/run_id=NULL`，这是时间/model/request 顺序的人工关联，不宣称已有精确外键关联。
- `_call_llm_raw_messages` 只返回 sanitized 字符串，没有读取/保留 `finish_reason`、reasoning presence、raw/sanitized 长度和 requested max tokens；`general_agent_runtime_service` 未传 `source_context`，因此审计成为孤儿行。
- `LLM_REASONING_SPLIT=false` 仍执行内部工具标记清洗，所以历史响应具体属于哪一类仍不可判定。

## 3. Now A — 宿主拥有多候选门禁

Production owner：

- `backend/app/services/tool_runtime/orchestration_tools.py`
- `backend/app/services/deep_agent_tool_runtime_service.py`
- `backend/app/services/default_agent_chat_service.py`

### A1. 纯重校验函数

从现有 host recovery 抽出无副作用纯逻辑：

```text
revalidate_delivered_candidates(run_ctx, dispatch_ctx)
  -> (current_projection_by_id, ordered_candidates)
```

候选集合 `S`：

```text
本轮 delivered snapshot
∩ 当前仍 can_launch=true
∩ resolved_version_id 与 delivered 一致
```

纯函数只做一次 capability projection、重校验、保序；不读取
`decision_path_committed`，不 terminalize，不构造 payload。现有 recovery 与新的
pre-dispatch gate 各自拥有守卫、provenance 和终态。

Default Agent capability discovery 的有效上限固定为 20；超过 20 的 catalog 结果继续按
现有 truncated/discovery-incomplete 语义要求一次更聚焦查询，不生成静默截断 CTA。
`request_skill_selection.maxItems` 同步改为 20。

### A2. Pre-dispatch 二维分支

先区分结构化 target，再判断模型请求的 `skill_id` 是否属于 `S`，最后判断 `|S|`：

| target | discovery / 条件 | 行为 |
|---|---|---|
| `requested` | exact target 重新校验成功 | 用户本轮 hard target，精确执行或返回 Entry Shell |
| `requested` | target stale/不可运行 | 独立失败码，不替换为其他候选 |
| `default` | 本轮尚未 delivered discovery，模型请求 frozen default exact ID | 保留现有会话默认能力直执兼容路径；按当前 runtime policy 重新校验后执行或返回 Entry Shell |
| `default` | 本轮尚未 delivered discovery，模型请求非 default ID | 走 discovery guard，不允许猜测其他能力 |
| `default` 或无 target | 已 delivered discovery，requested `skill_id ∉ S` | `skill_candidate_stale/not_delivered`，不替换目标、不展示伪关联 CTA |
| `default` 或无 target | 已 delivered discovery，`skill_id ∈ S` 且 `|S| >= 2` | pre-dispatch host CTA，完整 `S`，零 child/零跳转 |
| `default` 或无 target | 已 delivered discovery，`|S| == 1` child + auto=true | 自动执行 |
| `default` 或无 target | 已 delivered discovery，`|S| == 1` child + auto=false | 单候选确认 CTA |
| `default` 或无 target | 已 delivered discovery，`|S| == 1` Entry Shell | 现有 Entry Shell CTA |
| `default` 或无 target | 已 delivered discovery，`|S| == 0` | 既有 stale/native 失败路径，不生成空 CTA |

`default` 是用户已设置的会话 preference，不升级为本轮 requested hard target：它只在本轮尚未
发生 discovery 且模型请求 frozen default exact ID 时保留既有直执；一旦本轮已交付候选，
default 与其他候选一起受多候选门禁约束。

### A3. CTA 发射与 provenance

新的 pre-dispatch 门禁必须同时：

- 返回 terminal payload；
- 通过独立 `capability_selection_required` progress event 发射 `selection`，不得依赖
  `display_run_skill` 当前不会透传的字段；
- 在 parent trace 写入完整 candidate IDs 和顺序。

新 provenance：

```text
decision_source = host_pre_dispatch_multiple_candidates
terminal_reason = host_pre_dispatch_selection_required
model_action = true
warning = capability_decision_host_pre_dispatch_selection
```

现有模型无结构化决定 recovery 保留：

```text
decision_source = host_recovery_after_capability_non_decision
terminal_reason = host_recovery_selection_required
model_action = false
```

两者只复用 A1，不复用守卫或 terminalization。`_project_terminal_child_result` 不得把新的
selection terminal reason 投影为 child success/failure。

显式 `request_skill_selection` 仍可提交 semantic-fit subset；trace 同时记录
`submitted_subset_size` 和 `full_candidate_size`。本轮不改变该 subset 的产品语义。

### A4. 会话行为与回滚

- 选择 CTA 属于当前 parent turn；用户不选择而发送普通新消息时，不携带
  `requested_skill_id`，重新走新一轮 discovery。
- Entry Shell 点击只导航；返回 Chat 后不继承 target。
- requested target 仍是一请求 hard binding，成功、失败、取消或 reload 后不泄漏。
- 本轮不新增 feature flag。尚未发布前直接撤销隔离分支改动；若后续发布后需回滚，回退
  本修复提交并用 canonical 脚本重启。CTA 触发比例先在验收/运行 trace 中记录；若实际
  接近所有执行请求，再作为独立产品问题重议 discovery，不在本轮增加推荐器。

## 4. Now B — 窄 envelope、trace 分类与一次恢复

Production owner：

- `backend/app/llm/registry_runtime.py`
- `backend/app/services/general_task_service.py`
- `backend/app/services/general_agent_runtime_service.py`

明确不修改：

- `call_llm_raw_messages(...) -> str` 的现有返回契约；
- `document_section_llm_classifier.py`；
- `ReplayLLMAdapter.call(...)->str` 和现有 replay 文件格式；
- Default Agent 自身的 `_call_llm_with_tools` 空响应路径。

### B1. 新窄接口

新增：

```text
call_llm_raw_messages_envelope(...) -> LLMRawMessageEnvelope
```

旧 `call_llm_raw_messages` 作为薄封装，继续返回
`envelope.sanitized_content`。只有 `general_agent_runtime_service` 切到新接口。
Live 模式通过 `ReplayLLMAdapter.call` 的 `live_callable` 闭包持有器捕获 provider metadata；
`live_callable` 仍返回字符串，不修改 adapter 的 `Callable[[], str] -> str` 签名或 replay
文件格式。

Envelope 不持久化/展示 raw content 或 raw reasoning，只在内存保留本轮正常输出所需的
sanitized content，并携带安全元数据：

- `finish_reason`
- `usage`
- `requested_max_tokens`
- `raw_content_present/raw_content_length`
- `sanitized_content_length`
- `reasoning_present/reasoning_length`
- `reasoning_field`（只记录经受控探针确认的键名）
- `tool_calls_present`
- `empty_class`

Mock/无 key/replay 命中时由最终文本合成 envelope：

```text
finish_reason = "stop"
raw_content_present = bool(text)
raw_content_length = len(text)
sanitized_content_length = len(text.strip())
reasoning_present = false
tool_calls_present = false
empty_class = null 或 true_empty
```

### B2. Provider 解析、审计和 trace 落点

实现前先用无敏感内容的受控真实调用，只记录
`choices[0].message` 的键集合、字段 presence/长度、finish reason、usage 和模型路由；
不打印或保存正文/reasoning。只有实际确认 reasoning 字段名后，才启用
`reasoning_only` 分类；未确认时为空响应不得猜该分类。

`registry_runtime` 在 provider response 返回前写入 LLM audit 的
`generation_params_json`：

- `finish_reason`
- `requested_max_tokens`
- raw content/reasoning/tool-call presence 与长度
- `reasoning_field`

这些字段不依赖 sanitize。registry 关闭或无 resolved target 时可能没有 LLM audit，
不得把 audit 行作为唯一正确性 owner。

`general_agent_runtime_service`：

- 复用现有 `llm_source_context` 四字段：
  `source_kind="general_run"`、`source_id=run_id`、`general_run_id=run_id`、`run_id=run_id`；
- 在发生空结果时始终写 `llm_empty_envelope` trace step，并在 progress callback 已接线时
  同步写同名 progress event；两者包含
  `empty_class`、两种长度、finish reason、usage、requested max tokens、recovery ordinal，
  不含原文；
- 生产验收以 `general_runs.trace_json` 为分类主证据，以
  `general_run_events(event_type='llm_empty_envelope')` 为 progress callback 已接线时的辅助
  证据；LLM audit 通过真实 `run_id` 关联 provider 元数据。

`invalid` 由新 envelope parser 捕获 choices/message/content 结构缺失；HTTP/provider 异常
仍走现有 exception/retry，不伪装成 empty。

分类优先级：

1. message/content schema 无法解析：`invalid`
2. sanitized content 非空：正常返回
3. `finish_reason=length`：`truncated`
4. raw content 为空且已确认的 reasoning field 非空：`reasoning_only`
5. raw content 非空但 sanitized content 为空：`sanitized_away`
6. 其余空正文：`true_empty`

### B3. 与现有恢复的优先级

- `execution_error_context is not None`：保持现有
  `_schedule_execution_error_recovery("empty_response")`，不叠加新分类恢复。
- `execution_error_context is None`：新分类恢复 owner。
- 新增 per-run `empty_envelope_recovery_attempts`，最大值 1。

恢复规则：

- `truncated` / `reasoning_only`：追加“只输出当前代码协议要求的最终 plan/code，不输出内部
  推理或工具控制标记”的恢复消息，并复用现有
  `_EXECUTION_RECOVERY_MAX_TOKENS = 4096` 下限；预算提升只能伴随当前 envelope 分类发生。
- `sanitized_away`：保持该调用正常配置化预算，只追加规范输出恢复消息。
- `true_empty` / `invalid`：零恢复，fail closed。
- 恢复后仍为空：不再重试，返回
  `llm_empty_after_recovery:<empty_class>`。

本轮不修改 provider thinking/reasoning 参数；恢复依据是当前 response envelope，不把历史
PPT 事件预认定为任一分类。

## 5. 验证

Backend owners：

- `backend/tests/unit/test_tool_runtime_orchestration_tools.py`
- `backend/tests/unit/test_default_agent_capability_decision_protocol.py`
- `backend/tests/unit/test_default_agent_capability_decision.py`
- `backend/tests/unit/test_deep_agent_runtime.py`
- `backend/tests/unit/test_default_agent_chat_service.py`
- `backend/tests/unit/test_qc_llm_replay.py`
- `backend/tests/unit/test_llm_registry_runtime.py`

Frontend owners：

- `frontend/src/components/chat/ChatView.capabilitySelection.test.ts`
- `frontend/src/components/chat/agentActivity.test.ts`

必测：

1. 6 个 delivered/current 候选 + 模型隐式 `run_skill` → 独立 event 带 6 项
   selection、parent trace 同序、零 child。
2. requested/default/无 target × `skill_id ∈ S`/不在 `S` × 0/1/多候选矩阵；显式覆盖
   default target 在无 discovery 时精确直执、delivered 多候选后进入门禁。
3. native side effect 已提交 decision path 后再尝试隐式 `run_skill`，pre-dispatch 门禁仍不能
   被 recovery 守卫旁路。
4. 单个 non-auto child 走确认 CTA；Entry Shell 零 child。
5. focused discovery 超过 20 返回 truncated/incomplete；连续两次 truncated 后以现有
   discovery failure 用户可见结果收尾、零 side effect；显式 selection 支持 6 与 20 项。
6. selection event → `buildSelection` → current selection → CTA 渲染；点击/编号只提交一次。
7. mock、无 key、replay 和 live envelope；旧字符串调用方兼容。
8. 五类 envelope fixtures；未确认 reasoning 字段时不会误分；新恢复 per-run 至多一次。
9. `execution_error_context` 旧恢复与新恢复互斥。
10. LLM audit 使用真实四字段 source context；registry-disabled 时 trace 分类仍成立且不要求
    audit 行。
11. provider audit 与 trace/event 均不含 raw content/reasoning。

真实验收：

- 在本地栈创建带 `validation-default-agent-choice-20260726` 标记的独立验证会话；记录
  session/parent/child IDs，不使用现有用户会话，不删除历史数据。
- 后端重启后确认 Default Agent bootstrap 已加载新 prompt。
- 发送等价 PPT 请求：页面显示候选；点击前 DB 无 child row、事件无
  `child_skill_started`。
- 点击一个 child 候选只产生一个 exact child；选择 Entry Shell 只导航。
- 浏览器 console/network 无新增错误，刷新后 CTA 仍可恢复。
- 受控无敏感 provider 调用只用于验证 envelope/audit 正常路径；若未出现空响应，不宣称
  复现历史空响应。分类恢复由确定性 provider fixture 覆盖。

## 5A. 真实验收补充 — 非空截断不得成功

真实验收 session `18f694fa-3254-4046-8e6c-84dda9c83722` 已证明：

- 多候选门禁通过：6 个候选、点击前 0 child、点击后只有 1 个精确
  `pptx-generator2` child。
- child `7643fc9a-1883-459f-b28d-2f36f337833f` 的 provider audit 明确为
  `finish_reason=length`、`completion_tokens=requested_max_tokens=1024`、
  `raw_content_length=417`，但非空的半截 `<<<PLAN>>>` 被误判为成功并展示给用户。

因此在现有 envelope/单次恢复范围内补充一个必要分支：

1. `LLMRawMessageEnvelope` 暴露只读 `truncated_by_budget`，只依据本轮
   `finish_reason=length`；不改变 `empty_class` 分类优先级。
2. Deep Agent 在把 assistant 内容加入 history 前拦截该信号，丢弃半截内容，和现有空响应
   共用每 run 最多一次的 classified recovery；恢复调用才获得 4096 下限。
3. 若已有 `execution_error_context`，旧 execution-error recovery 仍是唯一 owner；若恢复后
   再次截断则 fail closed，绝不把半截正文标记为 success。
4. 新增无正文的 `llm_truncated_envelope` trace/progress 证据；不修改全局 token、模型、
   thinking、数据库、前端或 PPT 专用路由。

本补充明确接受的代价：当且仅当 provider 明确返回 `finish_reason=length` 时，新证据分支
统一接管并以一次 classified recovery 取代旧 `incomplete_code_block_retry` 的多次文本形状
重试；第二次仍截断则诚实失败。`finish_reason!=length` 时旧 fence retry 契约保持不变。

补充验收：

- incident fixture：首轮非空 `finish_reason=length`、1024 → 第二轮 4096 → 完整结果；
  半截正文不进入 output/history。
- 两次截断、截断与空响应交叉顺序均最多一次 classified recovery，随后明确失败。
- 同一未闭合 code fence 在 `finish_reason=length` 时走一次证据恢复，在
  `finish_reason=stop` 时仍走旧 `incomplete_code_block_retry`。
- 普通短回答和一个非截断的长输出 Deep Agent run 均无 classified recovery、无新 warning
  且正常完成。
- 真实重新运行同一 PPT 请求：child 不得再以半截 `<<<PLAN>>>` 成功；若恢复成功，
  child audit 精确关联两次调用（1024、4096），否则诚实失败且不展示半截结果。

## 5B. 真实验收补充 — 首个空发现不得解锁原生执行

真实验收 session `d6f22b42-9260-4c52-8dde-9322163814f0` 已证明：

- 模型用 `PPT制作` 查询时，当前 catalog 把它作为一个整体子串而返回 0；同一请求此前用
  `PPT 制作` 查询则返回 6 个候选。
- 首个空结果被 `record_pending([])` 当作已完成 discovery，下一轮直接解锁原生
  `write_file/create_rich_artifact`；parent 生成并自动打开 PPT Artifact，child 数量为 0。

因此补充一个通用宿主不变量，不修改 catalog 分词或增加 PPT 关键词：

1. 第一次完整但为空的 discovery 记录为 `capability_discovery_empty` 与
   `record_discovery_failure()`，要求用现有额度中的第二个不同关键词重试；原生 side effect
   继续被 discovery guard 锁住。
2. 第二个不同关键词仍为空时，才 `record_pending([])` 并在下一轮允许原生执行；现有
   `max_list_skills_calls=2` 不变。
3. 重复同一关键词仍走 `list_skills_repeat_limit`，phase 保持 failed，零 side effect。
4. 非空、truncated、requested/default、§5A 与全局 capability library 搜索语义均不变。

本补充明确接受的代价：确实不存在匹配能力时多一次 discovery round；换取宿主不再把单个
模型关键词的 miss 当作“平台没有能力”的证据。

补充验收：

- 确定性 incident fixture：首个 `PPT制作` 返回 0 后原生写文件被阻止；第二个 `PPT`
  返回原序 6 个后，隐式 `run_skill` 进入 6 项 CTA，点击前 0 child。
- 两个不同关键词都为空后原生执行才解锁；重复同一关键词与首个空结果均保持零 side effect。
- 至少两次真实同请求验证均须在任何执行前显示 6 项 CTA；parent 无 PPT 文件、无 rich
  Artifact、`output_artifacts_json` 为空，点击前无 `child_skill_started`。

## 6. Later / Not needed / Stop

Later：

- 统计多候选 CTA 触发比例；若接近每次执行都要点击，再单独讨论 discovery 精度。
- 根据 envelope/audit 数据判断首轮规划预算是否应成为 Skill/模型配置。
- 是否继续允许模型 curate 显式 selection subset，另做产品讨论；本轮只记录规模。

Not needed：

- PPT 专用关键词路由、通用推荐平台、embedding ranking。
- 单独把 1024 改成 2048。
- 展示或回退使用 raw reasoning。
- 修改 provider thinking 参数、`qwen36_thinking_mode` 或全局模型配置。
- 新增数据库表/列、治理、版本历史、会话级选择记忆。
- 修改 Default Agent `_call_llm_with_tools` 的空响应语义。

Stop：

- 三次连续修改仍不能改善同一目标指标时，停止并重查因果链。
- 如果需要 provider 专用参数、全局模型策略、新数据库 schema 或新基础设施，先报告证据
  和成本，不在本 Plan 内实施。
- 两阶段分别通过聚焦测试与原始风险验收后即停止，不顺带修其他
  Chat/Artifact/Skill 问题。

## 7. 执行闭环证据（2026-07-26）

- Claude 对原 Plan、§5A、§5B 均给出 `APPROVE`；§5B 实现完成后再次只读 closure
  review，结论仍为 `APPROVE`。
- Codex 独立运行 321 个 owner tests 与随后 12 个 §5B/提示词回归测试，全部通过；
  `git diff --check` 通过。
- 真实会话 `460d381d-0351-43ea-91c4-199ffc1dd7ff`，parent
  `0405231f-c868-43e5-a75b-9906b8e6e659`：页面显示 6 个原序候选，点击前只有 parent
  一条 run，`output_artifacts_json=[]`，刷新后 CTA 仍为 6 项，浏览器 console 为空。
- 真实会话 `1b2933ad-acdb-4726-b3d1-2fc3a5faedbb`，首个 parent
  `8621a477-5898-418f-80b4-f746918f30f4`：再次显示相同 6 项，trace 为
  `list_skills("PPT 演示文稿") → host_pre_dispatch_multiple_candidates(6)`，点击前零
  child、零原生文件、零 Artifact。
- 点击第 1 项只创建 requested parent `7d96809f-6ed8-4ae4-89de-5c7b2528bbb5`
  与精确 child `5c878ab1-e15f-43f3-9b03-db445db3f311`。Child 首轮
  `finish_reason=length, 1024/1024`，唯一恢复轮为 `length, 4096/4096`；第二轮仍截断后
  以 `llm_truncated_after_recovery:length` 诚实失败，页面未显示半截 `<<<PLAN>>>`，
  parent/child 均无 Artifact。
- 确定性 incident runtime test 覆盖 `PPT制作 → 0` 后模型立刻尝试原生
  `write_file` 的真实事故形状：宿主返回 `capability_discovery_required`，零写入；
  第二个不同关键词 `PPT` 才可得到 6 项 CTA。
- 验收期间另有一次 PostgreSQL `general_run_events` FSM 读取的瞬时
  `Interrupted system call`，导致独立验证 parent
  `2730792b-ad2e-4c57-96ba-6a689e65fd36` 事务 aborted；数据库随后恢复，等价新任务通过。
  该基础设施事件未归因于本修复，也未扩大本 Plan 去改事务架构。
