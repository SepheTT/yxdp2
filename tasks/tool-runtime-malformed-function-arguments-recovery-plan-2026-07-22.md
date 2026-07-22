# Tool Runtime 畸形 `function.arguments` 恢复与协议边界修复计划

> 状态：已实施并完成确定性回归、真实模型和浏览器验收
> 日期：2026-07-22
> 基线：`main @ 0d87f6f529748a08348a9ad6dceefcf8b4eb277b`
> 实施分支：`codex/tool-call-protocol-recovery`
> 目标故障：`/chat/a3908d4e-e051-4063-b1bc-d77bad905431`

## 1. 结论先行

当前问题不是前端路由、服务未启动、沙箱不可用，也不是下游工具执行失败。直接故障是：模型返回了无法解析为 JSON 的 tool call `function.arguments`，运行时却先把这条畸形 assistant tool-call 写入下一轮消息历史；下一次请求把非法历史发给上游 OpenAI-compatible API，最终被上游以 HTTP 400 拒绝。

解决方案不是单独提高 `max_tokens`、重试同一请求或尝试修补 JSON，而是在 LLM 响应与工具执行之间建立严格的协议边界：先原子校验整批 tool calls，校验通过后才能写入历史和执行工具；校验失败则从最后一个有效历史点进行有限次数、可观测的模型自纠，且绝不把畸形 tool call 回传给上游。

硬结论：

- 根因链路已经证实；当前 `main` 尚未修复。
- “长 PPT 内容导致输出截断”是高概率触发因素，但现有审计数据不足以证明它就是本次唯一触发机制。
- Deep Agent 与通用工具循环存在同一协议缺陷，必须一起修复，否则只是转移故障入口。
- 正确性门槛是“非法 tool-call 历史永不重放”；产品门槛是“原始 PPT 请求最终能生成并下载有效产物”。两者必须分别验收。

## 2. 已证实问题与证据

### 2.1 现场事实

- 目标路由能够正常返回和渲染，前后端、数据库及运行进程健康。
- 两次失败的通用 Agent run：
  - `6fffd866-ccc3-4940-a079-9049c03254a5`
  - `b80d9e98-f42e-49fd-8176-7820f9eb9bf0`
- 对应失败审计：
  - `llma_2617fec0a84e47c390d2f1ca77fd84df`
  - `llma_2f4a4fbc332345c2a6f1c621f8a00e5b`
- 上游明确返回：`The "function.arguments" parameter of the code model must be in JSON format.`
- 两次失败均表现为：一轮耗时约 58 秒的流式 LLM HTTP 200 响应结束后，没有任何工具事件，立即进入下一轮 LLM 请求并收到 HTTP 400。
- 失败 run 没有 `sandbox_session_id`，证明错误发生在沙箱创建和工具派发之前。

### 2.2 代码链路

Deep Agent：

1. `backend/app/services/deep_agent_tool_runtime_service.py` 在每个 run 内用 system + user 初始化消息，因此畸形 tool call 是本次 run 新生成的，不是继承旧聊天工具历史。
2. `_call_llm_with_tools` 在 `backend/app/services/general_task_service.py` 中拼接流式 tool-call argument 片段，但没有在返回前验证最终 JSON，也没有保留最终 `finish_reason`。
3. Deep Agent 循环先把 assistant `tool_calls` 追加到 `messages`，之后才执行 `json.loads(arguments)`。
4. 解析失败时，它追加一条 `role=tool` 错误并继续下一轮；原来的畸形 assistant tool-call 仍留在历史中，触发上游 400。

通用 `_execute_default`：

1. 同样先追加 assistant `tool_calls`，再解析 arguments。
2. 解析失败后同样追加 tool error 并继续，保留非法历史。
3. 现有 `test_execute_default_turns_bad_tool_json_into_tool_error` 只验证产生了 tool error；mock 的第二次 LLM 调用会接受非法历史，因此测试反而掩盖了真实 provider 的 400 行为。

### 2.3 本地确定性复现

在不访问外网的最小复现中，Deep Agent 和 `_execute_default` 的第二次 LLM 请求都包含上一轮不可解析的 assistant tool call。mock 可以假装“恢复”，但真实 provider 会在模型执行前拒绝请求。这说明问题不依赖模型偶发性，运行时状态机本身即可确定性复现。

## 3. 已知与未知边界

### 已知

- 上游 400 的直接原因是下一轮请求包含非法 `function.arguments`。
- 当前运行时未在消息入栈前验证 tool-call batch。
- Deep Agent 与通用工具循环都有该缺陷。
- 当前 prompt 已要求大文件使用首个 `write_file` 加后续 `append=true`，dispatcher 也有 256 KiB 单次写入上限；仅重复相同提示不能建立协议安全性。

### 尚未证实

- 成功的上一轮流式响应是否以 `finish_reason=length` 结束。
- 具体是 token 截断、模型转义错误，还是 provider 的流式片段语义差异造成畸形 JSON。
- 单纯提高 token 上限是否能让原请求偶然成功。

因此，实施不得把“`max_tokens=4000` 导致截断”写成已证实根因，也不得把提高 token 上限当作主修复。

## 4. 修复目标与不变量

### 4.1 目标

1. 任何非法或不完整的 tool-call batch 都不能进入消息历史、工具派发或沙箱执行。
2. 运行时可以让模型从最后一个有效历史点有限自纠，而不是把非法历史发给 provider。
3. Deep Agent 与通用工具循环遵循相同的校验和失败语义。
4. 审计能够区分 HTTP 传输成功、tool-call 协议失败、恢复成功和恢复耗尽。
5. 原有合法的单工具、多工具、流式响应和代码块协议行为不回归。

### 4.2 必须保持的不变量

- 整批 tool calls 原子接受或原子拒绝；同批中一个调用非法时，不执行其他“看似合法”的兄弟调用。
- 非法轮次不消耗工具执行预算，不启动沙箱，不产生部分副作用。
- 不启发式修补任何非空畸形 JSON。为保持现有零参数工具兼容性，唯一允许的确定性规范化是把缺失、`null` 或空字符串 arguments 规范为 `{}`；规范化后的 `"{}"` 才能进入 assistant 历史。空白字符串及其他非空畸形内容仍按协议错误处理。
- 只有完整校验通过的 assistant tool call 才能进入历史。
- 取消、超时与现有总轮次/工具预算语义保持有效。

## 5. 设计方案

### 5.1 在共享 LLM 响应边界完成流式组装与协议校验

改造 `backend/app/services/general_task_service.py::_call_llm_with_tools`，使其在向调用方返回之前完成以下工作：

1. 汇总 `content`、assembled tool calls、最后一个非空 `finish_reason`、是否收到 SSE `[DONE]`、以及 provider 返回的 usage（如有）。
2. 对整批 tool calls 校验：
   - `id` 非空且批内唯一；
   - `type` 可规范化为 `function`；
   - function name 非空；
   - 缺失、`null` 或空字符串 `arguments` 先确定性规范为 JSON object `{}`，并把可回放的 canonical arguments 写成 `"{}"`；这是对现有 `arguments or "{}"` 兼容语义的显式化，不得扩展为一般 JSON 修复；
   - 除上述空值兼容外，`arguments` 必须是字符串；
   - `arguments` 必须能被 `json.loads` 解析；
   - 解析值必须是 JSON object/dict，拒绝数组、字符串、数字和 `null`。
3. 如果已有 tool-call 片段且 `finish_reason == "length"`，即使当前字符串恰好可解析，也按不完整 tool-call 响应处理。
4. 任一调用失败时拒绝整批，返回结构化 `tool_call_protocol_error`，不得把原始 tool calls 作为可执行结果返回。

建议新增内部类型，例如：

```text
ToolCallProtocolError
  code
  message_sanitized
  finish_reason
  tool_index
  tool_name_if_safe
  arguments_length
  retryable
```

不要在该对象中保留原始 arguments。若现有调用签名不适合，可新增共享 parser/validator helper，由 `_call_llm_with_tools` 和测试直接调用；但协议判断必须只存在一个权威实现。

### 5.2 两个执行循环采用相同的有限恢复状态机

同时改造：

- `backend/app/services/deep_agent_tool_runtime_service.py` 的 Deep Agent 循环；
- `backend/app/services/general_task_service.py::_execute_default` 通用工具循环。

收到 `tool_call_protocol_error` 时：

1. 不追加非法 assistant message。
2. 不追加 `role=tool` message，因为没有一个已被接受、可合法引用的 tool call。
3. 沿用当前已存在的 code-block nudge 消息形态：如果该非法响应同时带有非空文本 `content`，只追加一条不含 `tool_calls` 的 `role=assistant` 文本消息；随后追加一条由服务端生成、无原始参数的 `role=user` 纠正提示，再调用模型。若没有文本 content，则只追加 `role=user` 纠正提示：

```text
上一轮工具调用参数不完整或不是有效 JSON。请重新发出一个较小、完整、合法的工具调用。
如果正在写入大文件，请只发送较小内容块：第一次使用 write_file，后续使用 append=true；每轮只写一个内容块。
不要重复上一轮的损坏参数。
```

4. 对非 `write_file` 场景使用通用提示；只有安全识别到 tool name 为 `write_file` 时加入分块建议。
5. 非法轮次只消耗“连续协议恢复次数”和 LLM 轮次，不消耗工具执行次数。
6. 一旦获得合法 tool-call batch 或合法 final response，重置连续协议错误计数。

重试语义固定为：连续首次协议错误后最多允许 2 次额外恢复请求；连续第 3 次协议错误本地终止为 typed failure。这与现有 `_MAX_PROTOCOL_ERRORS = 2` 配合 `>` 判断的行为一致，必须用注释和测试钉死语义。

代码块协议违规与畸形 tool-call 可以共用连续协议错误预算，但只有完整合法响应才能重置计数。Deep Agent 当前在 `deep_agent_tool_runtime_service.py:3289` 于 batch 校验前清零 `protocol_errors`，实施时必须把重置移到整批校验通过之后；当前 `:3347` 在 arguments 解析前增加 `tool_calls_executed`，也必须移动到整批校验通过且准备派发之后。若实现复杂度或旧行为兼容性要求拆分计数器，必须在 review 中明确理由和最终语义。

### 5.3 失败必须在本地终止，不能退化为下一轮上游 400

恢复耗尽时返回稳定错误码，例如：

```text
tool_call_protocol_exhausted
```

用户可见文案应说明“模型连续返回无效工具参数，本次执行已安全停止，可重试或缩小单次生成内容”，而不是显示 provider 的泛化 HTTP 400。

失败传播固定为抛出携带 `partial_trace`、typed code 和 `error_stage="execution"` 的运行时异常：Deep Agent 继续走 `DeepAgentError` 终止通道；通用 `_execute_default` 抛出共享/专用 protocol-exhausted 异常，由 `run_skill_sync` 和异步 `_run_task` 现有外层异常处理统一把 `general_runs` 写为 `failed` 并追加 terminal event。该异常不得继承 `_RecordedRunError`，因为后者表示“失败已持久化”，会绕过现有同步通道的通用 failed 落库分支。不得从 `_execute_default` 返回缺少 `status="failed"` 的普通结果，否则上层会把它写成 success。

终止时不得有：

- 非法 assistant tool call 写入请求历史；
- 未配对的 role=tool message；
- 已执行的同批兄弟工具；
- 新建但无用途的 sandbox session；
- 仍处于 running 的 task/run。

### 5.4 补全审计和运行可观测性

当前流式 HTTP 200 在完整解析前就可能被记录为成功，且没有保留 `finish_reason`。调整顺序：先消费并解析流，再记录该次 LLM attempt 的最终语义结果。

建议事件：

- `tool_call_protocol_error`
- `tool_call_protocol_retry`
- `tool_call_protocol_recovered`
- `tool_call_protocol_exhausted`

审计要求：

- 合法响应：保留 status code、usage（provider 提供时）、`finish_reason`、是否收到 `[DONE]`。
- HTTP 200 但协议非法：仍记录 HTTP 200，同时记录 typed error code、sanitized message、`finish_reason`、tool index/name（安全时）和 arguments length。
- 恢复成功的 run 在 trace/warnings 中可见，但不把它错误标记为最终失败。
- 禁止持久化原始畸形 arguments，避免大字段、敏感内容和不可控转义进入审计。
- 优先复用现有 `llm_call_audit`、run trace、warnings 和 `general_run_events` 字段，不新增数据库表或迁移。

如果当前 audit helper 无法表达“HTTP 200 + 协议错误”，应扩展现有 metadata/error 字段的写入方式，而不是把它伪装成 HTTP 请求异常。

### 5.5 长内容只做针对性减压，不作为协议修复替代品

已有 prompt 已提示大输出采用 `write_file` + `append=true`。本次只补充两点：

1. 恢复提示明确要求更小内容块和每轮一次写入。
2. 如真实 Qwen 回归仍频繁产生超长 arguments，再依据新审计数据调整 prompt 中的建议块大小或 schema 描述。

本次默认不调整 dispatcher 的 256 KiB 上限。模型输出可能在到达 dispatcher 前已截断，盲目降低或提高该限制都不解决协议边界问题。

## 6. 实施步骤

### Phase 1：共享协议解析与类型

1. 为流式响应补充 `finish_reason`、`[DONE]`、usage 采集。
2. 新增共享的 tool-call batch validator 和 typed protocol error。
3. 将完整批次校验放在结果返回/入栈/派发之前。
4. 为现有合法 provider 流式片段建立兼容测试。

完成条件：调用方不可能拿到“可执行但 arguments 非法”的 tool-call batch。

### Phase 2：Deep Agent 与通用循环恢复

1. Deep Agent 接入协议错误分支和有限恢复。
2. `_execute_default` 接入同一分支和语义。
3. 删除“坏 JSON 转成 role=tool error 后继续”的旧路径。
4. 明确协议错误计数的重置、耗尽、取消和预算语义；把 Deep Agent 当前 `:3289` 的计数清零和 `:3347` 的工具预算扣减移到整批校验通过之后。
5. 纠正提示明确使用 `role=user`；仅在原响应有非空文本时保留一条不含 `tool_calls` 的 assistant content。
6. `_execute_default` 恢复耗尽时抛 typed 异常，让现有同步/异步外层异常通道落 `failed` 终态，不返回会被误判为 success 的普通 dict；该异常不得继承表示“失败已持久化”的 `_RecordedRunError`。

完成条件：第二轮请求只包含最后有效历史和安全纠正提示，不包含畸形 assistant/tool message。

### Phase 3：审计、事件和终态

1. 调整流式 attempt 的审计写入顺序。
2. 写入协议错误/重试/恢复/耗尽事件和 warning。
3. 保证 terminal failure 会同步关闭 run/task 状态。
4. 确认审计不包含原始 arguments。

完成条件：仅凭 run/audit/event 就能区分传输错误、协议错误、恢复成功和恢复耗尽。

### Phase 4：回归与真实验收

先完成确定性测试，再运行真实模型。真实模型结果不可替代协议单测，因为畸形输出具有偶发性。

## 7. 测试计划

### 7.1 共享流式 parser/validator

必须覆盖：

1. 合法、跨多个 SSE delta 分片的 arguments。
2. 截断字符串、缺括号、非法转义。
3. 有 tool-call 片段且 `finish_reason=length`。
4. arguments 解析为 list/scalar/null 时拒绝。
5. 零参数工具 `task_list` 的 raw `arguments: ""`、raw `arguments: null` 与 arguments 字段缺失都规范化为 canonical `"{}"`，可以执行并以合法 JSON 回放；空白字符串仍拒绝。raw `null` 与字符串内容 `"null"` 必须分开测试：前者规范化，后者解析为非 object 后拒绝。
6. 缺失/重复 call id、缺失 function name。
7. 多调用 batch 中一个非法时整批拒绝，其他调用不执行。
8. 无 tool call 的合法文本 final response。
9. 当前 Qwen/Kimi-like 流式格式继续通过，并覆盖 call id 只在首个 delta 出现、后续分片省略 id 的真实组装模式。
10. provider 没有 usage 或 `finish_reason` 时兼容并保留“未知”，不误判正常文本响应。

### 7.2 Deep Agent

必须覆盖：

1. 第一次 arguments 非法，恢复后合法执行，再返回 final answer，run 成功。
2. 第二次 LLM 请求不含非法 assistant tool call，也不含未配对 tool message。
3. 非法多调用 batch 不执行任何工具、不创建 sandbox、不消耗工具预算。
4. 恢复事件、warning 和 trace 正确。
5. 连续协议错误超过预算后返回 `tool_call_protocol_exhausted`，不发生上游 400。
6. 恢复后计数正确重置。
7. 取消、超时、代码块协议限制和已有合法多工具路径不回归。

### 7.3 通用 `_execute_default`

替换或加强 `test_execute_default_turns_bad_tool_json_into_tool_error`：

- 不再只断言生成 role=tool error；
- 必须断言坏 assistant tool call 没有进入下一轮 payload；
- 覆盖一次恢复成功、恢复耗尽、整批原子拒绝和预算不消耗；
- 确认最终失败是本地 typed failure，不是 provider HTTP 400。
- 断言 typed failure 经同步和异步上层写为 `failed` terminal state，而不是被 `_finalize_default_result` 路径误记为 success。

### 7.4 审计与隐私

必须覆盖：

1. HTTP 200 + 协议非法能被记录为协议失败。
2. `finish_reason`、usage、SSE 完成状态在可用时被记录。
3. arguments length 可记录，原始 arguments 不落库、不进事件、不进用户错误。
4. 恢复成功与耗尽分别有正确事件序列。

### 7.5 建议测试命令

实现时根据最终测试文件名收敛命令，至少运行：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_general_engine -v

PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_deep_agent_runtime -v
```

若共享 parser 使用新测试文件，将该文件加入同一轮 targeted test。最后再运行受影响模块的邻近测试，而不是一开始用全量测试掩盖失败定位。

## 8. 真实运行验收

实现、targeted tests 通过后，使用 canonical scripts 重启和检查本地栈；不得手工拼接服务启动命令：

```bash
scripts/dev/doctor-local-stack.sh
scripts/dev/stop-local-stack.sh
scripts/dev/start-local-stack.sh
scripts/dev/status-local-stack.sh
```

验收矩阵：

| 门槛 | 场景 | 必须结果 |
|---|---|---|
| Correctness | 确定性 malformed SSE fixture | 不重放非法历史；无工具副作用；可恢复或 typed fail |
| Correctness | 连续 malformed fixture | 本地 `tool_call_protocol_exhausted`；无上游 400 |
| Compatibility | 合法单工具/多工具 run | 行为与产物不回归 |
| Observability | malformed 后恢复 | audit/event/trace 能还原错误与恢复，不含原始参数 |
| Product | 使用 `qwen3.6-27b` 在新 session 重跑原始 PPT 请求 | run 成功，生成有效 `.pptx` artifact，可下载打开 |
| Browser | 精确 `/chat/[sessionId]` 页面 | 无永久 spinner、无新增 console error，最终状态与 artifact 可见 |

真实模型验收还需核对：

- 没有新的 `function.arguments must be in JSON format` 400 审计；
- 若模型再次生成畸形参数，能看到协议错误和恢复事件；
- 所有关联 task/run 都进入 terminal state；
- artifact 下载内容不是空文件，并能被对应格式解析/打开。

### 8.1 实际验收结果（2026-07-22）

- 最终会话：`/chat/218aef52-2605-4c27-a8fe-221a0b8ed83b`
- 最终 run：`fa414c8f-ff48-433d-8c57-d544cd9a05c8`，`success / deep_agent`
- 原始请求和模型保持不变：`qwen3.6-27b`，请求原文为“帮我写一个介绍济南的ppt，页数不要太多，采用绿色和蓝色的主色调，突出济南高新去建设”。
- 第 3、4 轮分别产生 10932、10650 字符的畸形 `write_file` arguments；两次均被本地原子拒绝，HTTP 审计仍为 200，`http_400_count=0`，未执行非法调用。
- 第 5 轮恢复为合法 3225 字符首块，后续使用小块 append；脚本首次执行失败后通过合法工具调用修正并成功执行。
- task 最终进入 `completed`，`create_rich_artifact` 成功；产物 `济南高新区介绍.pptx` 为 42512 字节。
- 产物通过 `unzip -t`，可被 `python-pptx` 打开，实际为 8 页；SHA-256 为 `248b3967b4e833b1e4ab26d8740f68763caa63dfa3813ffdf6684d61a6c067e9`。
- 下载 API 返回 `200`、正确 PPTX MIME、attachment 文件名和 `Content-Length: 42512`；浏览器页面可见文件按钮，DOM 无永久 spinner，console 无 error/warn。
- 实际验收还暴露并关闭了一个窄假成功缺口：协议恢复后若 run-local task 仍为 pending/in_progress，合法 final text 不再直接结束 run；最多两次要求继续完成，仍不完成则失败，避免 `success + 0 artifact`。

如果正确性门槛通过但原始 PPT 请求仍失败，应根据新增 `finish_reason`、usage 和 arguments length 证据决定是否继续调整输出预算或分块提示，不能回退非法历史保护。

## 9. 非目标

- 不做前端页面重设计。
- 不更换默认模型或新增模型路由策略。
- 不用提高 `max_tokens` 作为唯一修复。
- 不实现通用“容错 JSON 修复器”。
- 只允许对缺失、`null` 或空字符串 arguments 做 `{}` 的窄规范化；不修复任何非空畸形 JSON。
- 不新增数据库表、版本体系或治理平台。
- 不修改 Evidence Contract、ECL、Skill/Method 资产或临床证据链。
- 没有新证据前，不增加 Qwen 专属分支。
- 不重写整个 tool runtime 架构。
- 不降低现有合法 tool schema 校验强度。
- `backend/app/llm/chat_stream.py` 与 `backend/app/api/v1/chat.py`、`skill_studio.py` 当前把坏 JSON 降级为 `{"_raw": ...}` 后再写回合法 JSON；它不会触发本次“非法 JSON 历史导致 400”的同一路径，但存在静默参数篡改风险，是已知同族缺口，明确不在本计划范围内。

## 10. 风险与控制

| 风险 | 控制 |
|---|---|
| 严格校验误伤零参数工具或 provider 合法变体 | 保留空/缺失 arguments → canonical `{}` 的窄兼容；加入 `task_list` fixture；覆盖首片才携带 call id 的真实流式模式；其余情况仍只接受 JSON object |
| 多工具批次发生部分副作用 | 校验整批后再统一入栈/派发 |
| 恢复提示导致循环或放大 token 消耗 | 固定最多 2 次恢复请求，计数只在合法响应后重置 |
| 审计记录泄露大段生成内容 | 只记 code、长度、finish reason 和安全 tool name，不记原始 arguments |
| 审计重构影响普通文本流 | 为无 tool-call 文本响应和无 usage provider 增加回归测试 |
| 修复协议安全但 PPT 仍过长 | 把协议正确性与产品成功分门验收，再用新证据调整分块策略 |

## 11. 发布与回滚

默认不加 feature flag。将非法 JSON tool call 写入历史在任何 provider 下都不是合法行为，开关只会保留已知错误路径。回滚方式是回退该修复提交。

若兼容测试证明某 provider 对 `finish_reason` 有非标准语义，可以仅对 `finish_reason=length` 的附加判定做窄兼容；JSON 可解析且为 object、整批原子校验、非法历史不入栈这三项不得受开关控制。

发布前必须核对：

- diff 只包含计划批准的 runtime、测试和必要审计改动；
- `git status` 没有混入用户的无关文件；
- targeted tests、真实 run、浏览器验收都有证据；
- 当前分支相对 `origin/main` 的 ahead/behind 已确认。

## 12. Claude Review 请求

请 Claude 基于当前 `main @ 0d87f6f5` 和上述证据严格审查，不要默认本计划正确。重点回答：

1. “整批原子拒绝，任何工具都不执行”是否是正确的副作用边界？
2. 从最后有效历史追加安全 user correction，是否优于伪造 sanitized assistant/tool pair？若不同意，请证明替代方案不会再次形成非法或不配对历史。
3. “首次错误后最多 2 次恢复请求”的预算是否合理、语义是否清楚？
4. 把 stream 完整解析放在成功审计之前，是否会破坏现有 token/延迟审计或异常处理？
5. Deep Agent 与 `_execute_default` 是否已经覆盖全部同类入口？是否还有第三个工具循环会重放非法历史？
6. 是否存在 provider 合法返回 arguments 非 JSON object 的真实兼容要求？如果有，请给出代码或协议证据。
7. 测试是否足以证明“mock 可恢复、真实 provider 400”的现有测试盲点已经关闭？
8. 本计划是否不必要地扩大范围，或遗漏了会让修复无法上线的 P0/P1 问题？

请按以下固定结构输出：

```text
Findings
- P0/P1/P2，附文件与精确代码位置、触发条件、影响、建议

Root Cause Verdict
- COMPLETE / INCOMPLETE

Solution Correctness Verdict
- COMPLETE / INCOMPLETE

Scope Verdict
- COMPLETE / INCOMPLETE

Test and Acceptance Verdict
- COMPLETE / INCOMPLETE

Final Decision
- 通过 / 有条件通过 / 不通过
```

任何“有条件通过”必须列出实施前必须修改的计划条目；不要把可选优化混入阻断项。
