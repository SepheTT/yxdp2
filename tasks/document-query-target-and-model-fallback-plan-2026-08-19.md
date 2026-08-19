# 文档问答对象一致性与模型知识补充：范围受控开发计划

日期：2026-08-19
分支：`codex/document-query-source-boundary`
基线：`origin/main@368e450f977ad9d1acb66b6fdb5347f71d29aace`

## 1. 唯一目标与完成条件

### 目标

在单文档和多文档问答中，文献答案必须同时满足：

1. 回答事实对应用户实际询问的目标对象；
2. 每条事实由实际选中的文献候选直接支持；
3. 文献证据不足时不把相关但不同的对象写成答案；
4. 用户可显式请求“模型通用知识补充”，但模型答案与文献答案分开生成、分开存储、分开显示，且不得伪造文献引用。

### 可测完成条件

- 在冻结的真实模型验收集里，“头孢他啶”问题不得混入“头孢他啶-阿维巴坦”的剂量；正确单药证据存在时能够通过受限救援检索进入答案。该指标是受版本固定的真实模型验收，不宣称字符串规则能证明所有领域的实体同一性。
- 同对象修饰词（如“注射用头孢他啶”“全新款 Model 3”）不会因简单字符串变长而被硬排除。
- 每条文献事实均能追溯到一个可见候选、候选内的原文摘录和该事实对应的目标对象；相关但不同对象的证据不能支撑该事实。
- 无同对象文献证据时返回 `none` 或 `partial`，并提供显式“使用模型通用知识补充”操作；不得自动调用模型知识。
- 模型补充答案显示“来自模型通用知识，未经当前文献验证”，`knowledge_citations=[]`、`raw_block_matches=[]`，持久化后刷新页面仍保持来源标签。
- 正常文献直接命中路径不增加额外 LLM 调用；只有首轮未形成同对象答案且存在受控焦点时，最多增加一次救援检索和一次答案判定。

## 2. 已确认的因果链

1. 正确的“头孢他啶单药”内容已进入索引，但原问题下排名低于“头孢他啶-阿维巴坦”。
2. 收窄为“头孢他啶 CRRT 剂量 推荐”后，正确内容进入前列，证明至少存在查询/排序污染，而不是纯粹缺失。
3. 收窄后模型仍追加复方制剂剂量，证明“候选有文献依据”不足以保证“候选回答了所问对象”。
4. 当前 `DocumentRagAnswerabilityResult` 只返回整段 `answer_text` 和一组 `selected_candidate_ids`；宿主只能确认候选存在，不能逐事实确认目标对象和原文支持。
5. `document_source_qa` 当前使用 `keep_retrieval_order` 跳过 CPU Rerank；直接路径的候选窗口仅 8 条。因此正确候选排在窗口之外时，单纯加强答案提示词无法修复召回。

## 3. 设计原则

- 不引入药品、汽车、环保领域词典作为正确性前提。
- 目标和证据对象由模型抽取为**原问题/原候选中的逐字片段**；宿主只接受可回查的片段，不接受模型自造实体 ID。
- “更长字符串”不是硬排除条件。模型负责抽取候选中的**最小完整对象名称**；Now 阶段只有该名称与问题目标规范化后严格相等的支持能够进入正式事实。修饰词留在 quote 中而不进入最小对象名称；无法抽成严格相等对象时保守转为 `uncertain`，不靠领域词典猜测。
- 正常路径保持一次检索、一次答案模型调用；救援仅在首轮没有形成同对象答案时触发一次。
- 文献答案与模型通用知识答案不得同句、同字段或同来源标签混合。
- 医疗剂量等高风险内容也允许用户主动请求模型补充，但必须持续显示“未经当前文献验证”，不能自动触发。

## 4. 后端契约

### 4.1 文献答案模型输出升级

在 `backend/app/services/document_dual_layer_rag_service.py` 中用结构化事实替代自由整段答案：

```text
question_targets[]
  - text                 # 必须是 question 的逐字片段

retrieval_focus_terms[]  # 必须是 question 的逐字片段；仅供受限救援查询

disposition_hint         # none | needs_clarification | conflict；只在无 resolved 时参考
clarifying_question      # 仅 disposition_hint=needs_clarification

resolved_claims[]
  - text
  - target_text          # 必须对应 question_targets
  - supports[]
      - candidate_id
      - exact_quote      # 必须是 candidate.text 的逐字片段
      - evidence_subject # exact_quote 中最小完整对象名称
      - target_relation  # same_target | related_other | uncertain

unresolved_claims[]
  - text
  - reason
```

宿主验证与规范化口径：

- `question_targets`、`retrieval_focus_terms` 必须是原问题的原始逐字子串；不接受仅规范化后相等的模型自造片段；
- `candidate_id` 必须属于本轮模型可见候选；
- `exact_quote` 必须逐字存在于该候选自身 `text`，不得来自 `parent_context`；
- `evidence_subject` 必须逐字存在于 `exact_quote`；
- `target_text` 必须引用有效 `question_targets`；
- 对象相等只比较 `target_text` 与 `evidence_subject`：Unicode NFKC、`casefold()`、连续空白折叠为一个 ASCII 空格、首尾去空白；不删除标点、连字符，不做词干化或别名扩展；
- `same_target` 必须满足上述规范化结果严格相等；模型标成 `same_target` 但不相等时 support 无效；
- 若 `exact_quote` 中目标紧邻 `- / +` 及其全角/长横线变体并连接到另一非空名称片段，即使模型返回严格相等的 `evidence_subject`，support 也降为 `related_other`。这是阻止“头孢他啶-阿维巴坦”式复合对象的零领域知识硬护栏；
- Now 阶段不让 `compatible_modifier` 支撑事实。诸如“注射用头孢他啶”“全新款 Model 3”“PM2.5 24 小时均值”的最小对象应分别抽成“头孢他啶”“Model 3”“PM2.5”，修饰上下文保留在 quote；抽取失败转 `uncertain`；
- 只有通过严格相等和复合连接符护栏的 `same_target` 支持可进入正式事实；`related_other` / `uncertain` 转入未解决项；
- `answer_text`、`selected_candidate_ids` 由宿主从通过验证的 claims 推导，模型不再拥有整段自由答案和全局候选选择权；
- 任一结构或回查失败按现有 `document_answer_generation_failed` / 证据校验失败语义 fail closed。

原始 quote/target/subject 的子串回查全部在模型实际看到的字符串上进行，所以 PDF 断行不会被宿主擅自改写；规范化只用于对象相等比较，不用于伪造可引用原文。

宿主输出推导规则：

- 按模型顺序处理 claims；以规范化 claim text 去重并保留第一条；
- 每条 claim 至少有一个通过验证的 `same_target` support 才进入 resolved；`selected_candidate_ids` 按 claim/support 首次出现顺序去重推导；
- `answer_text`：一条 resolved claim 直接输出；多条按 `1. ...` 编号；`answer_markdown` 继续由现有 `_format_dual_layer_answer` 投影；
- 有 resolved 且无 unresolved：`direct`；有 resolved 且有 unresolved：`partial`；无 resolved：默认 `none`；
- 只有无 resolved 且问题确实缺少必要对象时允许 `needs_clarification`；只有无 resolved 且同对象候选直接冲突时允许 `conflict`；
- `missing_information` 由去重后的 unresolved `text` 以 `；` 连接并受现有响应大小上限约束；`clarifying_question` 仅在 `needs_clarification` 保留；
- 模型返回的 `answerability` 只作为无 resolved 时的 disposition 建议，不得覆盖宿主推导。

对象语义仍包含一次模型抽取，不宣称为领域本体级确定性。硬约束负责阻止已知复合连接符错配和模型自造引用；跨领域语义正确性由版本固定的 non-mock 回归验收，不把 mock 单测冒充模型质量证明。

### 4.2 自适应目标救援检索

在 `run_dual_layer_rag` 中：

1. 首轮按原问题执行现有检索和结构化答案判定；
2. 若首轮已有 `direct`，或已有文献支持的 `partial` 且没有对象错配，不触发救援；
3. 若首轮一次调用成功但得到 `none`，或所有候选支持均为 `related_other/uncertain`，且模型返回了可回查的 `retrieval_focus_terms`：
   - 救援触发条件以本条为唯一判据；
   - 用去重后的原问题逐字焦点组成更短查询；
   - 查询规范化后必须与原问题不同，且必须包含至少一个完整 `question_target`；只有动作词或“剂量/推荐”等泛词时不救援；
   - 在同一个 `AuthorizationContext`、requested scope 和 candidate budget 下执行一次 lexical-only 救援，不计算第二次 embedding；
   - 救援检索使用独立的 1.2 秒 `deadline_monotonic` 上限；deadline exceeded 时保留首轮结果并记录 `target_rescue_skip_reason`；
   - 第二轮重新做一次结构化答案判定，但禁用结构化失败重试；
   - 不进行第三轮，不做无限查询改写。
4. 每轮候选宇宙独立：第二轮模型只看第二轮候选，support 只能引用该轮可见 ID；最终只投影获胜轮的 candidate records。
5. 结果择优：比较通过宿主验证的 `same_target` resolved claim 数；更多者胜，平手时 `direct > partial > none`，再平手始终保留首轮。救援不得把首轮 partial 覆盖为 none。
6. trace 增加：
   - `target_rescue_applied`；
   - `initial_query_hash` / `rescue_query_hash`；
   - 两轮候选 ID 与分阶段分数；
   - `object_relation_counts`；
   - `answerability_call_count`。

调用预算硬上限：

| 路径 | 首轮调用 | 首轮 schema 重试 | 救援调用 | 总上限 |
|---|---:|---:|---:|---:|
| 正常 direct/partial | 1 | 0 | 0 | 1 |
| 首轮结构/远端失败 | 1 | 最多 1 | 0（使用过 retry 后禁止救援） | 2 |
| 首轮成功但仅错对象/none | 1 | 0 | 最多 1（救援不 retry） | 2 |

`answerability_call_count` 统计所有真实尝试；`structured_retry_count` 与 `target_rescue_applied` 分开记录。任何路径总调用不得超过 2。

不修改全局 PostgreSQL/Qdrant 融合权重，不重新启用所有请求的 CPU Rerank，不改变其他 RAG 消费者。

现有 `default_agent_kb_decision_v2` 只保留兼容投影，当前 `run_dual_layer_rag` 不生产该契约。本次直接升级生产中的 legacy `DocumentRagAnswerabilityResult`，不得以 V2 测试 fixture 代替真实生产路径。

### 4.3 模型通用知识补充

新增请求字段：

```text
document_answer_mode = document_only | model_general
```

- 默认 `document_only`，保持现有行为；
- 仅 document/document_set ingress 接受 `model_general`；其他入口拒绝或忽略均不可，必须返回明确 422；
- 前端只在文献回答为 `none` 或 `partial` 时提供显式按钮；点击后将原问题作为一个新的用户回合提交，并带 `document_answer_mode=model_general`；
- 后端 `model_general` 分支不调用知识库检索，不读取候选，不附加文献引用；调用独立任务 `document_model_general_answer`；
- 结果仍作为独立助手消息持久化，但来源契约为：

```text
answer_status = model_general_answer
answer_origin = model_general_knowledge
evidence_tier = none
knowledge_citations = []
raw_block_matches = []
limitations = [model_general_knowledge, not_verified_by_document]
```

- `answer_markdown` 自带持久化标签“模型通用知识补充（未经当前文献验证）”，避免脱离当前 UI 后来源丢失；
- 前端卡片用独立中性/警示视觉，不显示“基于文献原文”，也不显示“查看依据”。
- artifact/audit 保存触发用户、原问题对应的 user message id、任务名、模型与 prompt hash；不得生成虚构 citation。

当前 `_handle_document_grounded_turn` 每轮只把当前 `user_message` 与本轮 candidates 传给 `build_document_grounded_answer`，不读取历史消息。因此同会话中的模型补充消息不会进入后续文献答案上下文；实现不得改变这一事实，并增加回归测试证明下一轮 answerability context 不含历史 `model_general_knowledge` 文本。无需新增一个实际不会被消费的历史过滤器。

### 4.4 模型路由

- 新增任务 prompt：`backend/app/llm/prompts/tasks/document_model_general_answer.md`；
- 新增结构化输出模型，只允许 `answer_text` 和简短 `uncertainty_note`；
- 新任务默认模型明确为当前允许的 `qwen3.6-27b`。不得把它加入 `default_task_model_map()` 后破坏存量库的精确计数 bootstrap；仿照 `ensure_document_rag_answer_task_route` 新增幂等的 `ensure_document_model_general_task_route`，保留管理员已有可用 chat route，在 registry=true 启动阶段补缺失 route，并经过 `_assert_registry_model_allowed` / `forbidden_models.py` 门禁；
- `LLM_MOCK_MODE` 为该任务提供固定保守 mock 输出，明确标记 mock，不生成具体医疗剂量；无 route 且 registry=true 时沿用当前非临床 source 的显式 fallback/错误语义并覆盖测试，不能静默选择禁用模型；
- `client.py` 将升级后的 `document_rag_answerability` token cap 设为 1800，并将 `document_model_general_answer` 独立 cap 设为 900；
- 不复用 `document_rag_answerability` prompt，因为它明确禁止模型知识；
- 不使用任何被项目禁用的模型或 provider。

## 5. 前端交互

涉及：

- `backend/app/schemas/chat.py`
- `backend/app/api/v1/chat.py`
- `frontend/src/lib/api.ts`
- `frontend/src/lib/document-grounded-chat.ts`
- `frontend/src/components/chat/DocumentGroundedAnswer.tsx`
- `frontend/src/components/chat/ChatView.tsx`

行为：

1. 文献 `none`：显示主文案和次级按钮“使用模型通用知识补充”；
2. 文献 `partial`：仅在 `missing_information` 非空时显示“用模型补充未覆盖部分”；模型补充仍作为整份独立来源答案显示，不拼入文献段落；
3. 点击按钮后新增用户回合，不覆盖原文献回答；按钮在提交期间禁用；
4. 模型回答卡固定显示：
   - 标题“模型通用知识补充”；
   - 标签“未经当前文献验证”；
   - 医疗安全提示沿用现有“不替代患者个体化临床判断”；
   - 不显示引用区域；
5. 直接文献回答不显示该按钮，避免把模型常识变成默认扩写入口。

请求闭环：`SendMessageRequest.document_answer_mode` 和 `SendChatMessageBody.document_answer_mode` 使用同一枚举；`ChatView.experimental_prepareRequestBody` 从显式点击的 request body 透传。后端在 ingress owner 判定后校验：仅 `document` / `document_set` 接受 `model_general`，其他 owner 明确返回 422。点击使用新的 `client_message_id`，提交中禁用，重复 ID 走现有幂等/冲突语义。

历史兼容：`answer_origin` 是新增可选字段；缺失时仅对既有 document-grounded 状态默认 `document_evidence`。`evidence_tier` 已有 `none`，`limitations` 已为可选数组。新增 `model_general_answer` 必须同步后端状态、`DocumentGroundedAnswer` 联合类型、`isDocumentGroundedAnswer` 守卫、artifact history 投影和卡片；任一层缺失都视为测试失败，不降级成普通无标签文本。

## 6. 测试与验收

### 6.1 后端单元测试

- 目标、焦点、摘录和证据对象必须逐字回查；伪造片段 fail closed；
- 一个 claim 绑定一个或多个候选，答案和候选 ID 由宿主推导；
- `related_other` 证据不能支撑正式 claim；
- 修饰词留在 quote、最小对象抽成严格相等 target 时能够回答；无法严格相等时保守 unresolved；
- 复合连接符护栏即使面对模型错误标注也会拒绝“目标-另一对象”证据；
- 首轮 direct 不触发救援，`answerability_call_count=1`；
- 首轮仅相关对象、救援找到同对象时触发且只触发一次；
- 救援无结果后停止，不进行第三轮；
- 模型补充不检索 KB、无引用、来源字段固定；
- 非文档会话传 `model_general` 返回明确错误；
- 持久化/历史回放保留 `answer_origin` 和来源标签。
- 下一轮文献问答的 answerability context 只含当前问题和候选，不含上一轮模型补充文本。

### 6.2 跨领域最小回归集

每个领域至少包含：正向错配、反向询问、同对象修饰词防误杀。

- 医学：头孢他啶 vs 头孢他啶-阿维巴坦；反向询问复方；注射用头孢他啶。
- 汽车：Model 3 vs Model 3 Performance；反向询问 Performance；全新款 Model 3。
- 环保：PM2.5 vs PM10/监测系统；反向询问监测系统；PM2.5 24 小时均值。

这些 fixture 分为两层：mock 单测故意喂入正确/错误 relation，证明宿主回查、复合连接符护栏、call budget 和结果择优；另用固定模型/温度的 9 条 non-mock 样本人工核验模型能否正确抽取最小对象和 relation。只有两层都通过才满足“不得混入”的当前版本验收，不把 mock 测试冒充模型语义质量。

### 6.3 前端测试

- `none` / `partial` 显示按钮，`direct` 不显示；
- 点击只提交一次，携带 `document_answer_mode=model_general`；
- 模型回答与文献回答为两条独立消息；
- 模型回答不渲染来源引用；
- 刷新后的历史消息仍显示模型来源标签；
- 现有文献回答、反馈和查看依据交互不回归。

### 6.4 构建与真实复现

- 运行文档问答相关后端单测；
- 运行前端 document-grounded-chat / DocumentGroundedAnswer 测试；
- `npm run build`；
- 在可用真实环境复现头孢他啶问题，记录首轮/救援候选、调用次数、耗时和最终引用；
- 用同一环境、同一问题集各连续运行至少 20 次，比较修改前后服务 trace 的 retrieval/answerability elapsed；直接命中请求必须保持 `answerability_call_count=1`，P50/P95 仅作为观测值报告而不以网络抖动做硬门禁；救援请求允许总调用 2 次，并在 trace 中可见。

## 7. 范围边界

### Now

- 逐事实目标—证据契约；
- 一次自适应目标救援；
- 用户显式触发、来源隔离的模型知识补充；
- 三领域小型回归；
- 调用次数与救援 trace。

实施顺序固定为：先落纯函数契约/规范化/宿主推导测试，再接单轮生产 answerability；随后接一次救援与调用预算；文献路径通过后才增加模型通用知识任务和 UI。任何阶段不得用后续 UI 或模型补充掩盖文献路径失败。

### Later

- 基于真实失败数据增加缩写/别名可插拔召回增强；
- 仅对高风险或不确定 claim 增加独立蕴含验证模型；
- 外部可信来源检索；
- 更复杂的多目标问题拆分。

### Not needed

- 医学、汽车、环保分别建设检索链路；
- 领域本体、知识图谱或实体数据库；
- 硬编码药品/车型/污染物名称；
- 全局启用额外 Rerank 或每次请求增加预处理 LLM；
- 自动把模型知识混入文献答案。

## 8. 回滚

- `document_answer_mode` 默认保持 `document_only`；移除前端按钮即可停止模型补充入口；
- 目标救援由 `DOCUMENT_RAG_TARGET_RESCUE_ENABLED` 控制，默认开启；关闭后保留逐事实对象—证据校验，只停用第二轮检索；
- 不迁移或重写既有文档索引，不修改已有聊天消息；
- 新字段均为向后兼容的可选输出，旧历史消息继续按现有类型守卫渲染。
