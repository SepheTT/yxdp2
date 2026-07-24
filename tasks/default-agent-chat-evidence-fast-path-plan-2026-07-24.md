# Default Agent KB 事实回答：协议可靠性与低延迟闭环实施计划（修订版）

**状态：** 已授权实施；2026-07-25 closure remediation 已落码，并通过完整回归、PG 集成及 10 次真实 hit 性能门禁，待最终 closure review

**目标：** 关闭 Default Agent 使用当前可读正式 KB/文档上下文回答事实问题时的三类根因：answerability schema fallback 被误判为 miss、最终 Agent 扩写无据主张、重复完整检索造成高延迟。

**范围：** 仅 Default Agent 的 `search_skill_kb` 双层文档 RAG 路径及其宿主终止、证据渲染和 Run trace。

**保留：** PostgreSQL + Qdrant、现有权限范围、普通 KB/蒸馏知识/文献原文三类来源、旧会话兼容路径。

## 1. 本轮修订结论

首版及上一修订版均不应直接推进。本版累计接受前两轮评审发现，并作以下收缩：

| 评审问题 | 本版处理 |
|---|---|
| fast path 复用会 schema fallback 的 answerability | 增加 Step 0；`schema_invalid`、`model_error`、`contract_invalid` 与真实 `none` 严格分离，未通过真实 LLM 门禁前不得启用快路径。 |
| token 只证明来源，不证明 claim 被支持 | answerability 成为证据 claim 的唯一生产者；claim 必须是候选原文中的可验证摘录；宿主校验后才生成 token、引用和正文。 |
| 最终 Agent 仍可扩写 | `direct` 和终态 `partial` 由宿主直接渲染并终止本轮，不再调用最终 Agent LLM。 |
| UI、Artifact、标题字段扩大范围 | 全部移出本期；不改 Composer、不改 Chat/Artifact 投影、不新增 `citation_display_title`。 |
| P95 ≤ 6s 无依据 | 删除；采用固定场景、连续暖态运行、逐阶段上限和 Run ID receipt。 |
| 未重排 top-3 不可跨层比较 | 改为三来源桶的确定性轮转装配，fast 最多检查 12 条；不比较不同来源桶的原始 score。 |
| partial/retry 语义不清 | 冻结升级表；一个工具调用内最多执行一次确定性 extractive deep，不允许 Agent 发起第二次工具检索。 |
| “所有外部事实问题”范围过宽 | 收窄为“需要由当前可读正式 KB/文档上下文支持的事实问题”；实时事实和公开 Web 不在本期。 |
| Feature Flag、测试和 owner 不完整 | 冻结 flag 名称、默认值、读写 owner、核心断言、测试文件和直接命令。 |
| 平台规则落入隐藏 Skill 文本 | 本期不修改 `_DEFAULT_AGENT_SKILL_MD` 或其他 Skill 内容；协议由 host/tool runtime 强制执行。 |
| flag OFF 与 v2 共用 prompt/model route | v1 task/prompt/schema 和当前 registry fallback 行为保持原样；v2 使用独立 task、prompt、schema，并由 `llm_registry_service.py` 幂等 provision 一条 v2-only `qwen3.6-27b` route。全局仅允许 `deepseek-v4-flash`、`qwen3.6-27b` 是用户单独批准、与 v2 flag 无关的模型策略；flag OFF 保证的是 legacy 协议不变，不恢复 allowlist 外模型。 |
| claim 校验文本与 token quote 不同源 | 冻结 `claim → supporting candidate → exact validated quote → token`；每个 citation 必须独立通过同源校验。 |
| `terminal=true` 没有 runner 退出语义 | 新增 v2 terminal envelope 和 normal dispatch 后的专用退出分支，并显式旁路 legacy RAG finalizer/citation audit。 |
| conflict 能力表述超出检查范围 | conflict 只对实际传入本次 answerability 的候选集合负责；trace 必须记录 candidate IDs 和 omitted 数量。 |

## 2. 已核实的真实基线

会话 `7ab68dfc-9614-4881-983d-021d97e20062`，Run
`443e2610-fa17-4097-94e4-a66527d8c21d`：

| 阶段 | 耗时/结果 |
|---|---|
| Run 总耗时 | 126,369ms |
| `search_skill_kb` #1 | 46,870ms，answerability schema fallback，最终表现为空结果 |
| `search_skill_kb` #2 | 35,284ms，answerability schema fallback，最终表现为空结果 |
| `search_skill_kb` #3 | 30,393ms，命中 PPI 文献第 7 页 |
| 三次 answerability LLM | 9,633 / 10,514 / 5,589ms |
| 四次 Agent LLM | 合计 13,515ms |
| Qdrant 单次请求 | 约 0.04–0.19s |

日志中的前两次模型结果返回了 `overall_summary` / `overall_risk_level`，不符合
`DocumentRagAnswerabilityResult`。`backend/app/llm/client.py` 随后生成本地 schema
fallback；`assess_answerability()` 又把非 `remote/mock` 结果折叠为默认 `none`。

因此真实慢点不是“十万文献向量召回太慢”，而是：

```text
schema 错误被伪装成 miss
→ Agent 改写查询
→ 再次 embedding + hybrid retrieval + BGE + answerability
→ 直到第三次才命中
→ 最终 Agent 再生成并扩写答案
```

本次范围为 `all_readable_formal_kb`，实际包含 49 篇可读正式文档，并排除了聊天上传和临时测试资料。该权限和来源范围必须保持不变。

命中 chunk 支持“奥美拉唑静滴可使用 100mL 5% 葡萄糖或 0.9% 氯化钠”等内容，但不包含原回答中的“配伍禁忌定义”和“pH 3.2–5.5”解释。现有 token/citation 审计无法阻止这类无据扩写。

本轮 closure-only 只读 registry 快照：

```text
MODEL_REGISTRY_ENABLED=true
llm_task_routing count=10
document_rag_answerability route=absent
document_rag_answerability_v2 route=absent
default chat model=deepseek-v4-flash
disallowed legacy model target=enabled
最近 10 条 document_rag_answerability audit model=deepseek-v4-flash
```

这证明代码中的旧模型映射不是当前生产 resolved route，也不能作为 v2 route 已闭环的证据。

## 3. 本期不变量

### I1. 失败类型不可伪装成无证据

`schema_invalid`、`model_error`、`contract_invalid` 都是执行失败，不是 `none`，不得触发“换一个检索词再试”的 Agent 行为，也不得计入检索 miss 指标。

### I2. 证据 claim 只有一个生产者

flag ON 时，`document_rag_answerability_v2` 是 evidence-backed claim 的唯一语义生产者。最终 Agent 不得新增、改写、合并或润色 `resolved_claims`。flag OFF 保持 legacy 行为。

### I3. 本期采用提取式 claim

在不增加第二个 LLM judge 的前提下，`resolved_claims[].text` 必须是每个 supporting candidate 正文中的原文摘录：

- Unicode NFC 规范化；
- 只折叠连续空白和换行；
- 不做同义词、模糊标题或语义相似匹配；
- 规范化后的 claim 必须是规范化候选正文的连续子串；
- 多来源互补事实必须拆成多条 claim，不允许模型拼成一个候选中不存在的新句子。

这不能证明模型对整篇文献的理解绝对正确，但能确定性阻止“合法 token 绑定到候选中根本不存在的 pH 数值”以及最终 Agent 的新事实扩写。

### I4. token 在 claim 校验之后生成

宿主先校验 decision status、candidate ID、exact quote 和提取式 claim，再根据 exact quote 生成 evidence token 和引用。仅有合法 token 不能使非法 claim 通过。

### I5. 命中后宿主直接终止

v2 的 `direct`、终态 `partial`、`none`、`needs_clarification`、`conflict` 和错误均由宿主确定性投影，并在同一工具回合终止 Default Agent。不得再发起最终 Agent LLM。

### I6. 标题只使用现有来源字段

引用直接显示检索候选已有的原始 `doc_title`，并附页码。模型不生成标题，本期不新增数据库字段或前端引用系统。

### I7. 平台协议不写入 Skill 内容

claim 校验、状态升级、重试上限、终止和渲染全部由
`document_dual_layer_rag_service.py`、`search_skill_kb_tool.py` 和
`deep_agent_tool_runtime_service.py` 承担。本期不修改
`default_agent_chat_service.py` 内的 `_DEFAULT_AGENT_SKILL_MD`。

### I8. legacy 与 v2 完整隔离

flag OFF 必须继续使用并且不得修改：

```text
task_name: document_rag_answerability
prompt: backend/app/llm/prompts/tasks/document_rag_answerability.md
schema: DocumentRagAnswerabilityResult
registry task route: 当前不存在，不新增
effective registry behavior: 缺少 task route 时回退当前 default chat model
```

flag ON 单独使用：

```text
task_name: document_rag_answerability_v2
prompt: backend/app/llm/prompts/tasks/document_rag_answerability_v2.md
schema: DefaultAgentKbDecisionV2
local model route key: document_rag_answerability_v2 → qwen3.6-27b
registry task route: document_rag_answerability_v2 → qwen3.6-27b
```

当前 `MODEL_REGISTRY_ENABLED=true`，`llm_task_routing` 有 10 条既有 route，但没有
legacy 或 v2 answerability route；当前 default chat model 是
`deepseek-v4-flash`，最近 legacy answerability 审计也实际使用该模型。因此：

- flag OFF 不新增 legacy route，继续保持当前 registry fallback 行为；
- flag ON 时，v2 **有意独立路由到** `qwen3.6-27b`；普通任务和 default chat 继续使用 `deepseek-v4-flash`；
- `backend/app/llm/model_router.py` 的 v2 映射只覆盖 registry 未主导时的本地默认，不能代替数据库 route；
- `backend/app/llm/client.py` 的 task token 预算仍需显式登记 v2；
- registry-enabled 的生产 route owner 是 `backend/app/services/llm_registry_service.py`，不是 `_DEFAULT_TASK_MODELS`。

回滚测试必须捕获实际 `task_name`、`prompt_hash`、output model 类型、
registry-resolved `model_id/model_name`，不能只断言执行了不同函数或检查代码映射。

### I9. claim、exact quote 与 token 必须同源

v2 answerability 看到的候选正文上限仍为 1600 字符，但它返回的每个 supporting
candidate 必须同时返回 `exact_quote`。宿主针对每一个 support 独立验证：

```text
claim
→ supporting candidate ID
→ candidate 1600 字符 canonical text 中的 exact quote
→ EvidenceTokenLedger.mint(quote_text=exact_quote)
→ citation
```

v2 不得再通过 `mint_search_result()` 从工具展示用的 800 字符 `content` 生成 token。
800 字符 `content` 可以继续作为 Agent/trace 预览，但不是 v2 token 的 canonical
quote 来源。

同一 claim 绑定两个 citation 时，两个 citation 都必须独立包含并支持该 claim。
在本期提取式约束下，规范化后的 `claim.text` 必须与每个 support 的
`exact_quote` 相等。两个来源若措辞不同，应拆成两条 resolved claim；不得把只由
A 支持的 claim 同时挂到 B。任一 support 不通过即整份 decision
`contract_invalid`，不得静默保留错误 citation。

## 4. 冻结的数据契约

新增内部契约 `DefaultAgentKbDecisionV2`：

```json
{
  "contract_version": "default_agent_kb_decision_v2",
  "decision_status": "ok | schema_invalid | model_error | contract_invalid",
  "answerability": "direct | partial | none | needs_clarification | conflict | null",
  "resolved_claims": [
    {
      "text": "候选证据中的原文摘录",
      "supports": [
        {
          "candidate_id": "rag_source_...",
          "exact_quote": "与 claim.text 规范化后相等的候选原文"
        }
      ]
    }
  ],
  "unresolved_claims": [
    {
      "text": "用户明确询问但未被证据覆盖的子问题",
      "reason": "not_found | needs_clarification | conflict"
    }
  ],
  "clarifying_question": "",
  "audit": {
    "task": "document_rag_answerability_v2",
    "model_name": "",
    "model_id": null,
    "prompt_hash": "",
    "llm_mode": "remote | mock | remote_fallback | error",
    "validation_status": "valid | schema_invalid | model_error | contract_invalid",
    "validation_error_kind": "",
    "candidate_ids_valid": false,
    "extractive_claims_valid": false,
    "fallback_used": false,
    "duration_ms": 0
  }
}
```

约束：

1. `decision_status != ok` 时，`answerability=null`，claims 必须为空。
2. `direct`：至少一个 resolved，unresolved 必须为空。
3. `partial`：resolved 和 unresolved 均至少一个。
4. `none` / `needs_clarification`：resolved 必须为空。
5. `conflict`：不得输出单一结论；冲突摘录只作为证据展示，不得合成为 resolved 结论。
6. 每个 support 的 candidate ID 必须存在于本次实际传给 answerability 的候选中。
7. 每个 support 的 `exact_quote` 必须在对应 candidate 的 1600 字符 canonical text 中通过连续子串校验。
8. 每个 support 的 `exact_quote` 与所属 `claim.text` 规范化后必须相等；不是“任意一个 candidate 支持即可”。
9. token 必须由已验证 support 的 `exact_quote` 直接 mint，且 token 的 `quote_hash` 必须等于该 exact quote 的 hash。
10. `meta.validation_error`、`schema_fallback` tool marker 或不允许的 `llm_mode` 一律使 `decision_status != ok`；不得使用 fallback 生成的默认 `none`。

旧 `DocumentRagAnswerabilityResult`、`document_rag_answerability` task 及其现有 prompt
只供 flag OFF 的 legacy 路径使用，实施 v2 时三者均不得修改。

## 5. 候选装配与升级状态表

### 5.1 fast 候选装配

三个 adapter 仍各自执行现有 hybrid retrieval：

1. `approved_knowledge`：蒸馏后的已审核知识；
2. `ordinary_kb`：普通正式 KB；
3. `document_source`：蒸馏资料关联的文献原文。

每个 adapter 最多保留 12 条，保持其自身 `retrieval_score` 顺序。跨层不直接比较 score。

fast pool 使用确定性轮转：

```text
approved rank1 → ordinary rank1 → document_source rank1
→ approved rank2 → ordinary rank2 → document_source rank2
→ ...
```

- 先按 `(source_chunk_id || chunk_id, doc_id || run_id)` 去重；
- 某桶为空时跳过；
- 最多装配 12 条；
- 未进入 fast pool、但仍在三个 adapter 原始集合中的条数记录为 `omitted_candidate_count`；
- 同一输入和索引快照必须得到同一 candidate ID 顺序。

deep path 不加载 BGE。宿主从三个 adapter 已返回但 fast 未检查的候选中，按“是否存在与未解决问题单元相关的可提取原文”确定性选择最多 12 条，再执行一次 answerability。

### 5.2 精确升级表

| fast 结果 | 是否 deep | 终态行为 |
|---|---|---|
| `schema_invalid` / `model_error` / `contract_invalid` | 否 | 终止并显示“本轮证据判定失败”，不得记为 miss，不得用模型常识补答。 |
| `direct` | 否 | 宿主渲染 resolved claims + 原始标题/页码，立即终止。 |
| `needs_clarification` | 否 | 宿主只输出结构化追问，立即终止。 |
| `partial`，且 `omitted_candidate_count=0` | 否 | 宿主渲染 resolved，并逐条标记 unresolved；立即终止。 |
| `partial`，且存在 omitted candidate | 是，最多一次 | deep 只判断 unresolved claims；已解决 claim 不再检索或改写。 |
| `none`，且 `omitted_candidate_count=0` | 否 | 明确“当前可读正式 KB/文档上下文未找到直接证据”，立即终止。 |
| `none`，且存在 omitted candidate | 是，最多一次 | deep 后无论结果如何都终止。 |
| `conflict` | 是，最多一次 | deep 后仍冲突则展示冲突摘录和来源，不输出单一结论。 |

deep 使用首次 hybrid retrieval 已得到的完整候选集合，不重新调用 embedding、PG 或 Qdrant。deep 完成后不得再返回 Agent 生成新检索词。

### 5.3 conflict 的能力边界

`conflict` 只表示在**本次实际传给 answerability 的候选集合**中发现冲突：

- fast 时是 `fast_candidate_ids`，最多 12 条；
- deep 时是 extractive selector 从原始集合中选出的 `deep_candidate_ids`，最多 12 条；
- 未传入 answerability 的 omitted candidates 没有被做语义冲突判断；
- fast `direct` 即使存在 omitted candidates 仍可按低延迟目标结束，但不得声称“已排除全库冲突”或“所有资料结论一致”。

每次 decision trace 必须记录：

```json
{
  "conflict_scope": "fast_checked_candidates | deep_checked_candidates",
  "checked_candidate_ids": ["..."],
  "checked_candidate_count": 0,
  "omitted_candidate_count": 0,
  "corpus_conflict_exhaustive": false
}
```

`corpus_conflict_exhaustive` 本期固定为 `false`。它是能力边界说明，不触发全库扫描或强制所有 direct 进入 deep。

一个 Default Agent run 在 v2 路径中最多调用一次 `search_skill_kb`；该工具内部最多包含：

```text
一次 hybrid retrieval
+ 一次 fast answerability
+ 可选的一次确定性 extractive deep selection
+ 可选的一次 deep answerability
```

## 6. 唯一读写 owner 与持久化

| 数据/行为 | 唯一 owner | 持久化/读取规则 |
|---|---|---|
| v1/v2 task、prompt、schema 选择 | `backend/app/services/document_dual_layer_rag_service.py` | flag OFF 只请求 v1 task/prompt/schema；flag ON 只请求 v2 task/prompt/schema。 |
| v2 registry route provisioning | `backend/app/services/llm_registry_service.py`，由 `backend/app/main.py` startup 在 flag ON + registry true 时调用 | 只确保 `document_rag_answerability_v2 → qwen3.6-27b`；允许从不符合当前 allowlist 的旧 v2 target 或 DeepSeek v2 target 精确迁移这一条，不批量重写、不新增 legacy route、不修改其余 route/default model。 |
| v2 registry-disabled 本地映射 | `backend/app/llm/model_router.py` | 仅当 registry 不主导时使用 `document_rag_answerability_v2 → qwen3.6-27b`；不能作为生产 route 验收证据。 |
| answerability schema、错误分类、提取式 claim 校验 | `backend/app/services/document_dual_layer_rag_service.py` | 返回 `DefaultAgentKbDecisionV2`；不得在其他层重新解释 schema fallback。 |
| fast 候选装配、extractive deep 和状态升级 | `backend/app/services/document_dual_layer_rag_service.py` | 返回同一 contract 中的 retrieval path、候选计数和 timings。 |
| exact quote 校验、evidence token 生成、一次工具调用上限 | `backend/app/services/tool_runtime/search_skill_kb_tool.py` | 每个 support 独立校验；直接用 exact quote 调用 ledger `mint()`；800 字符展示 content 不参与 token。 |
| 最终正文、引用、terminal envelope 与 runner 退出 | `backend/app/services/deep_agent_tool_runtime_service.py` | normal dispatch 后专用 v2 分支投影 output/status/error，退出内层工具循环和外层 round，并旁路 legacy finalizer。 |
| claim–citation 权威记录 | `general_runs.agent_trace_json` | 新增单个 `default_agent_kb_grounding_v2_finalize` trace step；包含最终 claims、candidate IDs、token IDs、原始标题、页码和状态。 |
| 页面可见答案 | `general_runs.output` | 继续使用现有字段；不新增 DB 列。 |
| 进度摘要 | `general_run_events.payload_json` | 只写 decision status、path、候选计数和 timings；不是 claim–citation 权威副本。 |
| 持久化写入 | `backend/app/services/general_task_service.py` 现有成功/失败写入 | 不新增写入入口。 |
| trace 回读 | `backend/app/api/v1/chat.py` 现有 `agent_trace_json` rehydrate | 本期不新增前端展示，只保证 receipt 能读到。 |

### 6.1 v2 terminal envelope

`search_skill_kb` 的 v2 终态必须返回独立 envelope，不复用 child Skill 的
capability-decision terminal：

```json
{
  "terminal": true,
  "terminal_reason": "default_agent_kb_v2",
  "status": "success | failed",
  "output": "宿主已渲染的最终文本",
  "error": "",
  "decision_status": "ok | schema_invalid | model_error | contract_invalid",
  "answerability": "direct | partial | none | needs_clarification | conflict | null",
  "trace_step": {
    "step": "default_agent_kb_grounding_v2_finalize"
  }
}
```

投影规则：

| 终态 | `status` | `error` | `output` |
|---|---|---|---|
| `direct` / `partial` / `none` | `success` | 空 | 宿主确定性渲染的 claim、未覆盖说明和引用。 |
| `needs_clarification` | `success` | 空 | 仅结构化追问。 |
| `conflict` | `success` | 空 | 实际检查集合中的冲突摘录、来源和能力边界，不输出单一结论。 |
| schema/model/contract error | `failed` | 稳定错误码 `default_agent_kb_v2_<kind>` | “本轮证据判定失败”，不得补模型常识。 |

### 6.2 runner 的实际退出点

当前 runner 只会对 capability-decision child terminal 进行投影；仅记录任意
`terminal=true` 不会退出。v2 必须增加独立控制变量
`default_agent_kb_v2_terminal_projection`，并冻结以下控制流：

```text
normal runtime_tool_set.dispatch(search_skill_kb)
→ 记录 tool result、duration 和 tool_call_finished event
→ 若 terminal_reason == default_agent_kb_v2：
     校验并投影 output/status/error/trace_step
     设置 default_agent_kb_v2_terminal_handled = true
     break 当前 tool_calls 循环
→ 紧接 tool_calls 循环后检查 handled：
     break 外层 round_idx 循环
→ 不再进入下一次 Agent LLM
→ 最终 result 使用已投影的 output/status/error
```

它不得修改 `CapabilityDecisionState`，也不得复用
`_project_terminal_child_result()`。

### 6.3 legacy 后处理旁路

外层 round 退出后必须按 flag 和 handled 状态分支：

```text
if default_agent_kb_v2_terminal_handled:
    append v2 finalize trace only
    skip _default_agent_direct_rag_output
    skip audit_kb_citations
else:
    execute current legacy Default Agent RAG finalizer and citation audit unchanged
```

只有 `terminal_reason=default_agent_kb_v2` 能旁路 legacy 后处理；普通 Skill、
child Skill、flag OFF、旧会话和其他 Default Agent 输出均保持现状。

结构化 trace 示例：

```json
{
  "step": "default_agent_kb_grounding_v2_finalize",
  "contract_version": "default_agent_kb_decision_v2",
  "decision_status": "ok",
  "answerability": "direct",
  "retrieval_path": "fast",
  "resolved_claims": [
    {
      "text": "原文摘录",
      "citations": [
        {
          "candidate_id": "rag_source_...",
          "exact_quote": "原文摘录",
          "evidence_token_id": "evtk_...",
          "quote_hash": "...",
          "doc_title": "PPI相关指南-知识库上传/质子泵抑制剂优化应用专家共识.pdf",
          "page_no": 7,
          "source_chunk_id": "..."
        }
      ]
    }
  ],
  "unresolved_claims": [],
  "conflict_scope": "fast_checked_candidates",
  "checked_candidate_ids": ["rag_source_..."],
  "omitted_candidate_count": 0,
  "corpus_conflict_exhaustive": false,
  "timings_ms": {
    "hybrid_retrieval_total": 0,
    "fast_answerability": 0,
    "rerank": 0,
    "deep_answerability": 0,
    "host_validation_and_render": 0,
    "tool_total": 0
  }
}
```

耗时口径：

- `hybrid_retrieval_total`：进入三个 adapter 至候选装配完成，包含 embedding API、PG FTS、Qdrant、merge、去重和序列化等待；
- `fast_answerability` / `deep_answerability`：完整 `call_structured` 墙钟时间，包含 provider 等待、其内部重试、解析和 schema fallback；
- `rerank`：v2 固定为 `0`；当前 deep 不加载 BGE；
- `host_validation_and_render`：candidate/token 校验、trace 组装与正文渲染；
- `tool_total`：从工具 executor 进入至 terminal payload 返回；
- Run 总耗时继续使用 `general_runs.duration_ms`，不与检索耗时混称。

## 7. 实施步骤与门禁

### Step 0：先关闭 schema fallback 误分类

**Owner：** `document_dual_layer_rag_service.py` +
`llm_registry_service.py`；startup 调用点为 `backend/app/main.py`

**断言：** schema/model/contract 错误永远不能变成 `none`。

1. 保持 legacy `ANSWERABILITY_TASK = "document_rag_answerability"`、旧 schema 和旧 prompt 完全不动。
2. 新增 `ANSWERABILITY_V2_TASK = "document_rag_answerability_v2"`、`DefaultAgentKbDecisionV2` 和独立文件 `backend/app/llm/prompts/tasks/document_rag_answerability_v2.md`。
3. 在 `backend/app/llm/model_router.py` 和 `backend/app/llm/client.py` 的 task token budget 中显式登记 v2 task；该映射仅负责 registry-disabled fallback。
4. 在 `llm_registry_service.py` 新增幂等 helper `ensure_default_agent_kb_v2_task_route()`；它只处理 `document_rag_answerability_v2 → qwen3.6-27b`。
5. `backend/app/main.py` 在 `FEATURE_DEFAULT_AGENT_KB_GROUNDING_V2=true` 且 effective registry mode 为 `true` 时，于现有 registry bootstrap 后调用该 helper；flag OFF 不调用。
6. flag OFF 调用 legacy wrapper；flag ON 调用 v2 wrapper。两个 wrapper 分别固定 task name和 output model；真实 resolved model 必须来自对应 registry/fallback 结果。
7. v2 schema 移除自由 `answer_text`，改为 resolved/unresolved claims + per-support exact quote。
8. 记录 `call_structured` 完整耗时和 meta。
9. `meta.validation_error`、`remote_fallback`、未知 candidate ID、非法状态组合、非提取式 claim 分别映射为明确错误。
10. v2 错误直接返回 terminal error；不进入 deep，不允许 Agent 重试。

**门禁：**

- 单测能复现真实 `overall_summary/overall_risk_level` 输入并断言 `schema_invalid != none`；
- ON/OFF 单测直接捕获并断言实际 task name、output model 类、registry-resolved model ID/name 和 prompt hash；OFF 的 prompt hash 必须等于修改前 legacy fixture；
- v2 prompt/schema 错配不能影响 v1，v1 prompt/schema 错配不能被 v2 wrapper 接受；
- registry fixture 从“10 条既有 route、无 legacy/v2 answerability route、default=deepseek-v4-flash、Qwen 已 enabled”开始：首次 ensure 后只能新增 1 条 v2 route，第二次 ensure 必须零写入且不 bump config version；
- ensure 前后的 10 条既有 route、default model 和 legacy route absence 必须完全一致；
- 不符合当前 allowlist 的旧 v2 target 或 DeepSeek v2 target 只允许精确迁移到 Qwen；其他既有 manual route、缺少可用 Qwen 模型时必须 fail closed，不覆盖、不调用 bulk seed；
- 真实 LLM 固定 hit/partial/miss 场景各连续 5 次，15 个 Run 均满足：无 schema fallback、candidate ID 合法、claim 提取校验通过；
- 任一 Run 出现 fallback，停止后续 Step 1–3，先修 prompt/model 路由或 provider structured-output 行为。

### Step 1：冻结 claim 并由宿主确定性终止

**Owner：** `search_skill_kb_tool.py` + `deep_agent_tool_runtime_service.py`

**断言：** 命中后不存在最终 Agent 扩写轮次。

1. 对 resolved claim 的每个 support 分别校验 candidate ID、1600 字符 canonical text 和 exact quote。
2. 只有逐 support 校验通过后才能用该 exact quote 直接调用 `EvidenceTokenLedger.mint()`；不得调用基于 800 字符 result preview 的 `mint_search_result()`。
3. 宿主按原 claim 文本渲染，不进行改写；每个 citation 只来自对应的 validated support，标题取 candidate 原始 `doc_title`。
4. unresolved 只显示“本轮正式 KB/文档上下文未覆盖/需要澄清/存在冲突”，不调用模型补常识。
5. 所有 v2 终态返回第 6.1 节 envelope；runner 在 normal dispatch 后执行第 6.2 节专用退出分支。
6. v2 terminal handled 后旁路 `_default_agent_direct_rag_output()` 和 `audit_kb_citations()`；flag OFF/legacy 继续执行二者。

**门禁：**

- “合法 token + 候选中不存在的 pH 3.2–5.5 claim”必须 `contract_invalid`；
- claim 位于 candidate 第 801–1600 字符时，token 的 canonical quote 仍必须等于 validated exact quote，而不是被 800 字符预览截断；
- 同一 claim 选择 A、B 两个 candidate 而只有 A 含 exact quote 时，整份 decision 必须 `contract_invalid`，B 不得成为 citation；
- `direct`、`partial`、`none`、`needs_clarification`、`conflict` 和 error 的 trace 中都不存在后续 Agent LLM round；
- 最终持久化 output/status/error 必须等于 v2 terminal envelope 投影；
- v2 runner 测试 patch `_default_agent_direct_rag_output` 和 `audit_kb_citations` 并断言均未调用；
- 展示标题与 candidate `doc_title` 字节值一致；
- 当前 PPI fixture 只发布 chunk 中真实存在的摘录，定义和 pH 解释不得借该引用出现。

### Step 2：在可靠协议上增加 fast/deep

**Owner：** `document_dual_layer_rag_service.py`

**断言：** deep 只复用同一轮已召回候选做确定性 extractive selection，不加载 BGE。

1. 将当前函数拆为：三个 adapter 原始召回、fast pool 装配、可选 extractive deep。
2. 实现固定三桶轮转，不使用全局未重排 top-3。
3. fast answerability 检查最多 12 条。
4. 根据第 5.2 节状态表决定 deep；deep 复用原始候选集合。
5. 一个 v2 run 最多一个工具调用、零次 BGE、两次 answerability。
6. 状态和次数由 host 强制，不依赖 Agent prompt 自觉。

**门禁：**

- fixture 将冲突来源放在旧“前三条”之外、fast pool 之内，必须进入 conflict/deep；
- fast/deep trace 必须列出实际 `checked_candidate_ids`、`omitted_candidate_count` 和固定为 false 的 `corpus_conflict_exhaustive`；
- omitted candidate 中即使放置冲突 fixture，系统也只能断言“未检查”，不得生成“全库无冲突”结论；
- fast `direct` 的 `rerank=0`；
- `partial` deep 只接收 unresolved claims，resolved claim ID/文本保持不变；
- deep 完成后 Agent 无法再次调用 `search_skill_kb`；
- flag OFF 时运行结果与当前 legacy 路径一致。

### Step 3：补齐 trace、真实 receipt 和性能门禁

**Owner：** `search_skill_kb_tool.py` + `deep_agent_tool_runtime_service.py` +
`scripts/default_agent_kb_grounding_smoke.py`

**断言：** 每个“快、慢、失败”的结论都能由 Run ID 和分段 trace 解释。

1. 写入第 6 节统一字段；不再混用 `rerank_ms` 和 `timings_ms.rerank`。
2. 扩展现有 smoke script，保留旧 v1 场景，新增 v2 hit/partial/miss 和 `--repeat`。
3. receipt 断言实际 task/prompt hash/output model、`llm_call_audit` 中 registry-resolved model ID/name/config version、schema status、逐 support exact quote/token hash、terminal envelope、legacy bypass、LLM round 数、tool 数、BGE 次数、conflict scope 和分段耗时。
4. 不用 HTTP 200、模型可见文本或单张截图代替 trace。

## 8. Feature Flag 与回滚

新增唯一 flag：

```text
FEATURE_DEFAULT_AGENT_KB_GROUNDING_V2=false
```

- 配置 owner：`backend/app/core/config.py`；
- 默认：`false`；
- 作用域：仅 `_is_default_agent_chat_substrate=true` 且使用 dual-layer `search_skill_kb`；
- OFF：只加载 `document_rag_answerability` task + legacy prompt + `DocumentRagAnswerabilityResult`；不新增 legacy registry route，继续回退当前 registry default model，并走现有 citation audit/最终化逻辑；
- ON：只加载 `document_rag_answerability_v2` task + v2 prompt + `DefaultAgentKbDecisionV2`，并要求 registry route 已解析到 `qwen3.6-27b` 后才启用 v2 terminal/fast/deep；
- 不影响普通 Skill、Review/LangGraph、Web、上传文件解析和 LineaRAG flag。

回滚测试必须证明同一 fixture 在 ON/OFF 下捕获到不同的 task name、prompt
hash、output model 和 model route，且 OFF 没有读取任何 v2 terminal/claim 字段，
也没有加载 v2 prompt 文件。

### 8.1 v2-only registry provisioning

禁止调用 `seed_task_routing_from_code()` 或任何 bulk route sync。本期 helper 采用：

```text
ensure_default_agent_kb_v2_task_route(conn)
1. 精确读取 task_name=document_rag_answerability_v2 的现有 route
2. 精确解析 enabled 且支持 chat 的 qwen3.6-27b model_id
3. route 不存在：
     调用现有 upsert_task_route() 新增这一条 v2 route
4. route 已指向目标 model_id/capability：
     changed=false，零 UPDATE、零 config version bump
5. route 已存在且指向本次实施前的 allowlist 外旧 target 或 DeepSeek v2 target：
     只迁移这一条到 qwen3.6-27b
6. route 已存在但指向其他模型：
     fail closed: default_agent_kb_v2_route_conflict
7. 目标模型不存在/disabled/provider disabled/不支持 chat：
     fail closed: default_agent_kb_v2_model_unavailable
```

helper 不查询后重写其他 task，不新增
`document_rag_answerability` legacy route，不改变 `is_default_chat`，不调用
`promote_default_model*()`，也不把 v2 route 标为 bootstrap route。首次新增使用现有
`upsert_task_route()`，description 固定为
`Default Agent KB answerability v2`；此后幂等调用不得产生写入。

当前真实初始状态作为集成 fixture：

```text
MODEL_REGISTRY_ENABLED=true
route_count=10
legacy answerability route=absent
v2 answerability route=absent
default chat model=deepseek-v4-flash
qwen3.6-27b=enabled
```

provision 后只能变为 `route_count=11`，新增项只能是：

```text
document_rag_answerability_v2 | chat | <qwen3.6-27b model id> | is_bootstrap=false
```

原 10 条 route 的逐行快照、legacy route absence、default chat model ID 和其他模型状态必须保持不变。

删除条件：v2 默认 ON 后，通过第 9 节全部固定场景和回归命令，并确认没有仍依赖 legacy 自由文本结果的新 Run；删除 flag/legacy 路径需单独形成明确 diff，不在本计划中自动扩大。

## 9. 测试与性能验收

### 9.1 owner → assertion → test

| Owner | 核心断言 | 测试文件 |
|---|---|---|
| `document_dual_layer_rag_service.py` | schema fallback != miss；v1/v2 task/schema 隔离；状态组合合法；提取式 claim；三桶装配；升级表 | `backend/tests/unit/test_document_grounded_dual_layer_rag.py` |
| `model_router.py` / `client.py` | registry-disabled 时 v2 有独立本地映射/token budget；ON/OFF 实际 task、prompt hash、output model 可区分 | `backend/tests/unit/test_llm_model_switch_settings.py` + 新增 v2 测试 |
| `llm_registry_service.py` / `main.py` | 10→11 只新增 v2 `qwen3.6-27b` route；第二次零写入；legacy/其他 route/default model 不变；冲突或缺模型 fail closed | `backend/tests/unit/test_llm_model_switch_settings.py` + `backend/tests/integration/test_llm_model_switch_registry_pg.py` |
| `search_skill_kb_tool.py` | 每个 support 独立校验；801–1600 字符 exact quote 可 mint；不支持 claim 的 candidate 不能成为 citation；一个 v2 run 一次工具调用 | `backend/tests/unit/test_search_skill_kb_tool_builder.py` |
| `deep_agent_tool_runtime_service.py` | 六类 v2 terminal 均从 normal dispatch 退出；无最终 LLM；output/status/error 精确投影；legacy finalizer/audit 未调用 | `backend/tests/unit/test_deep_agent_runtime.py` + 新增 `backend/tests/unit/test_default_agent_kb_grounding_v2.py` |
| `config.py` | flag 默认 OFF；OFF 只加载完整 v1 四件套，ON 只加载完整 v2 四件套 | `backend/tests/unit/test_default_agent_kb_grounding_v2.py` |
| scope service | 49 篇范围和排除语义不变 | `backend/tests/unit/test_tool_runtime_default_agent_kb_scope.py` |
| smoke script | receipt 绑定真实 Run ID；核对 exact quote/hash、terminal、legacy bypass 和 conflict scope | `backend/tests/unit/test_default_agent_kb_grounding_smoke.py` |

直接命令：

```bash
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache \
  backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_grounded_dual_layer_rag \
  backend.tests.unit.test_llm_model_switch_settings \
  backend.tests.unit.test_search_skill_kb_tool_builder \
  backend.tests.unit.test_default_agent_kb_grounding_v2 \
  backend.tests.unit.test_default_agent_kb_retrieval_ablation \
  backend.tests.unit.test_deep_agent_runtime \
  backend.tests.unit.test_llm_client_determinism \
  backend.tests.unit.test_retrieval_gates \
  backend.tests.unit.test_tool_runtime_default_agent_kb_scope \
  backend.tests.unit.test_default_agent_kb_grounding_smoke -v

LLM_MODEL_SWITCH_PG_INTEGRATION=1 \
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache \
  backend/.venv/bin/python -m unittest \
  backend.tests.integration.test_llm_model_switch_registry_pg -v

DEFAULT_AGENT_KB_RETRIEVAL_PG_INTEGRATION=1 \
PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache \
  backend/.venv/bin/python -m unittest \
  backend.tests.integration.test_default_agent_kb_retrieval_deadline_pg -v

git diff --check
```

PG 集成门禁：

- `backend.tests.integration.test_llm_model_switch_registry_pg` 必须实际执行测试，测试数不得为 `0`，且结果必须为 `skipped=0`；
- `backend.tests.integration.test_default_agent_kb_retrieval_deadline_pg` 必须实际执行测试，测试数不得为 `0`，且结果必须为 `skipped=0`；它还必须证明取消后同一连接可以继续执行 `SELECT 1`；
- `OK (skipped=2)`、模块级 skip 或未设置 `LLM_MODEL_SWITCH_PG_INTEGRATION=1` 均视为门禁失败，不能作为 `10 → 11`、二次 provisioning 零写入、default/legacy route 不变的验收证据。

本期没有前端变更，因此不把 `npm run build` 伪装成核心门禁。若实现 diff 意外包含前端文件，应先视为范围漂移，而不是补跑 build 后放行。

### 9.2 真实 LLM 固定场景

只做与当前缺陷直接相关的三个固定场景，不扩成通用检索准确率评测：

1. `hit`：当前奥美拉唑 + 5% 葡萄糖问题；
2. `partial`：同一问题同时询问溶媒事实和知识库未覆盖的定义/pH 解释；
3. `miss`：稳定的不存在 marker。

Step 0 每个场景连续 5 次；完整验收每个场景先做 1 次不计时预热，再连续 10 次暖态运行。每次必须保存 session ID、run ID、registry-resolved model ID/name、config version、索引范围摘要和 v2 trace；v2 receipt 中模型必须为 `qwen3.6-27b`，不能只匹配 `_DEFAULT_TASK_MODELS`。

计划实现后使用扩展后的命令：

```bash
PYTHONPATH=backend backend/.venv/bin/python \
  scripts/default_agent_kb_grounding_smoke.py \
  --execute \
  --scenario kb_hit_ppi_compatibility_v2 \
  --repeat 10 \
  --require-passed \
  --output tasks/default-agent-kb-grounding-v2-evidence/hit.json
```

`partial` 和 `miss` 使用各自 scenario ID 执行同一命令。该命令在实现脚本扩展前不存在 `--repeat` 和新 scenario，不能在代码完成前冒充可运行验收。

### 9.3 当前环境的首期性能门禁

不使用 3 条 smoke 计算 P95，也不宣称十万文献端到端毫秒级。

对 10 次暖态 `hit`：

| 阶段 | 每次上限 | 额外断言 |
|---|---:|---|
| `hybrid_retrieval_total` | 3,000ms | 一次召回；记录三个 adapter 明细。 |
| `fast_answerability` | 15,000ms | 无 schema fallback。 |
| `rerank` | 0ms | direct 不加载/调用 BGE。 |
| `host_validation_and_render` | 100ms | 无最终 Agent LLM。 |
| `tool_total` | 20,000ms | 一个 `search_skill_kb`。 |
| `general_runs.duration_ms` | 30,000ms | 包含首轮 Agent 选择工具，但不含最终 Agent。 |

对 `partial` / `miss`：

- fast 已检查全部候选时不得 deep；
- 确需 deep 时最多一次 extractive selection 和一次 deep answerability，`rerank=0`；
- 整个 Run 不得出现第二次 `search_skill_kb`；
- deep Run 只报告真实分段耗时，不以 direct 的 30 秒上限判定；
- 与 126,369ms 历史 Run 的比较必须标明 corpus snapshot、模型/provider 和暖态条件，不跨环境比较。

若 direct hit 无法满足上限，先依据 trace 判断是 retrieval、provider answerability 还是宿主未终止；不得通过少返回证据或把错误改成 `none` 获得假通过。

## 10. 明确移出本期

- Chat composer 的“简洁/标准/带依据”三档；
- Chat inline / Artifact 投影启发式重构；
- `citation_display_title` 数据库字段及传播链；
- 新前端引用卡、展开证据 UI；
- Web 搜索策略；
- 普通 Skill 和药学 Review evidence runtime；
- 通用回答风格治理、领域关键词路由或场景 DSL；
- 十万篇语料 benchmark、检索准确率 holdout、公式/阈值冻结。

回答长短和 Artifact 展示确有独立产品问题，但它们不能缩短本次 126 秒，也不能关闭 claim 蕴含缺口，应另立任务，避免阻塞当前根因修复。

## 11. 完成定义

下一轮 closure review 复核 2026-07-25 提出的四项 P1：硬检索 deadline、
semantic degradation 后不得重复昂贵检索、逐问题单元/引用相关性的宿主校验，
以及 v2 flag 与全局模型 allowlist 的独立策略边界。已关闭的
claim–quote–token 同源与 terminal/legacy bypass 不重新打开，除非后续实际改动
其契约。

只有同时满足以下条件，才可把本计划改为“可实施”：

1. closure review 确认 registry true + 10 条既有 route 的初始状态下，只幂等新增 v2 `qwen3.6-27b` route；
2. closure review 确认 legacy route absence、原 10 条 route 和 default DeepSeek 均不改变，且 receipt 验证 registry-resolved model；
3. Finding ②、③的已关闭契约文本和 owner 未被本轮修订改变；
4. conflict 结论只覆盖实际 checked candidate IDs，omitted 数量和非全量边界在 trace 中可见；
5. 实现时 Step 0 门禁先通过，才允许继续 fast/deep；
6. 六类 v2 终态后都没有最终 Agent LLM；
7. 合法 token 无法为候选 exact quote 中不存在的 claim 背书；
8. raw `doc_title`、页码、chunk、exact quote/hash、token 和 claim 可从同一 Run trace 还原；
9. fast/deep/partial/conflict/error 都有明确单测；
10. 固定真实场景 receipt 和性能数据绑定实际 Run ID；
11. 权限范围、flag OFF、旧会话、普通 Skill、Review runtime 无回归；
12. 实现 diff 不包含第 10 节内容。

本计划已获实施授权，但不构成发布批准；发布仍需独立 closure review。

## 12. 2026-07-24 历史失败基线

本节只记录 2026-07-24 首次实施后的失败基线，已被第 13 节修复和新 receipt
取代，不得作为当前结果或发布批准。

- 本地允许模型收口为 `deepseek-v4-flash` 与 `qwen3.6-27b`；
  allowlist 外模型均为 disabled，且没有 route 指向它们。
- 计划聚焦单测：285/285 通过；LLM client 附加测试：9/9 通过；
  PostgreSQL registry 集成：7/7 通过，`skipped=0`；`py_compile` 与
  `git diff --check` 通过。
- 普通 10 条 task route/default chat 仍为 `deepseek-v4-flash`；v2-only
  route 为 `qwen3.6-27b`；legacy answerability route 仍不存在。
- DeepSeek v2 协议探针返回 provider 400：
  `Thinking mode does not support this tool_choice`。未放宽 schema；
  改由允许的 Qwen 承担 v2，并仅在该结构化调用中同时发送
  `chat_template_kwargs.enable_thinking=false` 与顶层
  `enable_thinking=false`。
- 当时 hit 10 次为 10/10。全部为 `direct`、fast、一次
  `search_skill_kb`、`rerank=0`；hybrid retrieval 为
  `1,360–2,144ms`，tool total 为 `4,908–7,127ms`，端到端为
  `8,066–13,109ms`。
- 当时 partial 10 次仅 9/10；失败轮为合法 `none`，其 36 条实际候选中
  没有能直接回答 5% 葡萄糖的目标原文，因此这是召回稳定性失败，不是
  schema/provider 错误。当时 deep path 的 BGE rerank 为明显长尾，单轮最高
  约 24.7 秒；2026-07-25 remediation 已删除 v2 BGE 调用。
- partial 已暴露的 fast/deep 同原文重复合并已做确定性去重。
- 由于 partial 门禁已经阻止启用，本轮没有继续消耗真实调用重跑 miss
  10 次来制造“部分全绿”；feature 保持 OFF。

截至 2026-07-24，owner、协议隔离、claim–quote–token 同源、terminal/legacy
bypass、三桶检索、分段计时和 direct fast path 已经落地；当时仍未关闭多子问题
召回稳定性与 deep reranker 长尾。后续处理见第 13 节；不得通过放宽门禁、接受
不相关引用或把合法 `none` 强改为 `partial` 关闭该项。

## 13. 2026-07-25 closure remediation

本节取代前文仍以 BGE deep、软 deadline 或旧模型 target 描述当前实现的历史文本。

1. **检索硬 deadline**
   - 原始问题与可选 supplemental 共用一个绝对预算；
   - embedding 接收剩余 HTTP timeout；
   - Qdrant 每次请求 timeout 与退避均被绝对 deadline 截断，超时后不继续重试；
   - PG adapter 在 savepoint 内设置 `statement_timeout`，并由 deadline timer 调用连接取消；取消后回滚该 savepoint并 fail closed；
   - v2 用户查询不再执行 document-source 索引创建/修复；repair 只属于 backend startup 或显式 admin repair。
2. **semantic degradation**
   - 主检索 embedding degradation 后不启动 supplemental 或 deep；
   - supplemental 只执行 PG 词法检索，不再生成第二个 embedding，也不访问 Qdrant；
   - supplemental 与主检索共用剩余绝对 deadline；其 deadline 状态 OR 合并到顶层 retrieval meta；
   - trace 明确披露 `supplemental_lexical_only` 与 `skipped_supplemental_lexical`，不把有意的词法补充误报为 semantic degradation。
3. **问题单元与引用相关性**
   - 宿主确定性生成稳定 `q1..qN`；
   - schema 要求每个 ID 恰好进入 resolved 或 unresolved，缺失、重复、未知 ID 均 `contract_invalid`；
   - 每个 resolved unit 只接受一个 supporting candidate 和一个 exact quote；
   - quote 除了必须是 candidate 的 1600 字符 canonical 原文子串，还必须来自该 unit 的 extractive spans，并通过宿主的实体/关系 anchor 门禁；
   - 单独的“5%葡萄糖”表格单元若不含问题所需的“奥美拉唑”关系，不得生成 claim/token。
4. **模型策略边界**
   - v2 flag 只隔离 legacy/v2 的 task、prompt、schema、terminal 与 v2-only route provisioning；
   - 全局模型 allowlist 仅为 `deepseek-v4-flash` 与 `qwen3.6-27b`，是用户单独批准的安全策略，不随 v2 flag 回滚；
   - flag OFF 不新增 legacy route，也不加载 v2 协议，但不会恢复 allowlist 外模型。
5. **新增门禁**
   - Qdrant deadline 后重试次数为零；
   - PG deadline 触发 cancel、savepoint 退出并返回 timeout fallback；
   - 真实 PG `pg_sleep(1)` 必须在 500ms 内取消，且取消后同一连接仍可用；
   - 主 semantic degradation 时内部 retrieval 调用次数必须为一；
   - supplemental 词法模式必须断言 embedding 未调用、Qdrant adapter 未调用；
   - 多问题漏报 unit、表格局部单元冒充完整关系均 fail closed；
   - flag 默认值测试不得读取工作区 `.env`，PG 集成必须 `skipped=0`。
6. **真实 smoke receipt**
   - host-only v2 run 必须把 Evidence Token ledger 的 public trace 持久化到 `trace.evidence_tokens`；
   - smoke 同时核对 citation 的 token ID、quote hash、原始标题、页码、source chunk 与 ledger token；标题、页码和 source chunk 在 citation/ledger 两侧均必须分别非空，不能用“两边同时缺失但相等”通过；
   - direct hit 的 LLM audit 序列必须恰好为 `general_task`、`document_rag_answerability_v2`；
   - v2 hit 的逐轮性能阈值始终执行；少于 10 个 receipt 明确失败为 sample count 不足，不再显示 `performance_gate.enforced=false`。
7. **本轮实测**
   - 聚焦计划回归：349/349 通过；
   - registry PG 集成：7/7 通过，`skipped=0`；
   - retrieval deadline PG 集成：1/1 通过，`pg_sleep(1)` 被取消后连接仍可执行 `SELECT 1`；
   - 10 次暖态真实 hit 全部通过，证据写入 `tasks/default-agent-kb-grounding-v2-evidence/hit-final.json`；
   - 10/10 均为 `direct`、`decision_status=ok`、恰好 2 次 LLM、rerank `0`、Evidence Token/quote/source/title/page 全链校验通过；
   - retrieval 为 `1202–1350ms`，tool 为 `3928–4480ms`，general run 为 `5930–6698ms`；10/10 均未 semantic degrade、未超 deadline；
   - supplemental 10/10 均为 `supplemental_lexical_only`，其 embedding 耗时固定为 `0ms`；
   - 10 次 partial 全部通过：每轮只以 `q2` 解析配伍原文，`q1` 的定义和 `q3` 的 pH 依据均明确 unresolved；retrieval `981–1071ms`，证据写入 `tasks/default-agent-kb-grounding-v2-evidence/partial-final.json`；
   - 10 次 miss 全部通过：每轮均为 `none`、1 个 unresolved unit、0 citation、0 Evidence Token；retrieval `785–1092ms`，证据写入 `tasks/default-agent-kb-grounding-v2-evidence/miss-final.json`。
