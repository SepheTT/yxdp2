# Default Agent 知识库检索与 Pi 即时状态开发计划

日期：2026-08-19
状态：开发完成；Claude Opus code closure review `APPROVE`
当前分支：`main`

## 1. 唯一目标与完成条件

### 目标

修复同一条 Default Agent Chat 用户链路中的两个已证实缺陷：

1. 知识库确有儿童流感剂量证据时，完整药品实体被字符级通用词淹没，且语义 embedding 抖动后检索降级，正确表格块未进入模型可见结果。
2. `pi_v1` 会话提交消息后仍先显示旧的“正在思考”，直到 assistant tool block 出现才显示右侧 Agent 执行状态。

### 可验证完成条件

- 对“玛巴洛沙韦儿童用法用量?”的确定性检索回归中，包含完整药品实体和剂量表信号的正确候选进入模型可见 Top 12；无关网络安全/CRRT/PPI 文本不能仅靠通用字符命中压过它。
- 语义 embedding 首次超时后，最多重试一次；重试必须受同一个绝对总 deadline 约束，不得把总等待时间翻倍。
- 语义失败而词法证据充分时返回 `degraded` 且允许基于该证据回答；词法仅返回不相关片段时不得视为剂量证据充分。
- `pi_v1` 提交后、assistant 消息尚未创建时，右侧立即显示“已提交，正在开始”的同一 Agent Rail；不得同时显示旧占位，不得误绑定上一轮进度。
- 非 Pi 会话行为保持不变。
- 针对性后端与前端测试通过；不要求本轮提交、推送、重启或部署。

## 2. 已证实因果链与当前代码事实

### 检索

- `backend/app/retrieval/pg_fts.py::_build_tsquery` 将查询分析结果组合成前缀 OR；中文分析器主要产生单字和相邻双字。
- `backend/app/retrieval/pg_qdrant_stack.py::search_kb_hybrid` 当前先执行词法，再执行语义；融合权重实际为词法 `0.55`、语义 `0.35`、RRF `0.10`。
- `backend/app/services/document_retrieval_gateway.py` 将检索硬限制在 3.5 秒；配置项 `DEFAULT_AGENT_KB_RETRIEVAL_DEADLINE_SECONDS` 已定义但未成为该网关的实际默认值。
- Qdrant HTTP 已有受 deadline 约束的请求重试；远程 query embedding 没有同等语义的有界重试。两层不得混淆。
- `backend/app/services/document_dual_layer_rag_service.py::retrieve_dual_layer_candidates` 在 `retrieval_status=degraded` 时跳过昂贵 reranker，直接保留网关顺序。
- 现场证据显示正确页 8 表格块存在且可检索，但词法原始分数低于无关通用词块；远程 embedding 延迟存在显著抖动。
- `backend/app/services/tool_runtime/kb_evidence_policy.py` 当前只要剂量检索事件 `status=success` 且结果非空，就保留模型剂量回答，没有校验结果内容是否同时支持药品实体和剂量主张。
- 2026-08-19 对中间机当前数据的只读诊断确认：该用户有 12 份可读正式知识库，原始词法池取 180 条时，页 8 的玛巴洛沙韦剂量行位于第 47/49/50/55 位。正确块仍在深候选池内，当前缺陷是未进入模型可见 Top 12，不是 SQL `LIMIT 180` 已将其删除。因此本轮使用现有 `candidate_postprocessor`，不下推 SQL 打分；若实现前回归发现正确块已不在候选池，立即停止并重新评估 SQL 下推。

### Pi Chat UI

- `frontend/src/components/chat/ChatView.tsx` 在 submitted/streaming 且最后一条是 user 时渲染旧占位。
- `MessageBubble` 只有在 assistant 消息包含 `default_agent` tool block 后才挂载 `PiChatExecutionRail`。
- `PiChatExecutionRail` 已支持 `activity=undefined` 的“已提交，正在开始”骨架态。
- 后端首先发送 `default_agent` tool-call；toolCallId 可由本轮 `client_message_id` 确定为 `default-agent:{client_message_id}`。

## 3. 范围

### Now

1. 独立于 LinearRAG/trigraph 词典语义、无需重建索引的查询侧完整实体/短语优先排序。
2. 保持网关全局默认 3.5 秒；仅由 Default Agent dual-layer 调用显式传入 8 秒绝对 deadline，并将网关全局天花板安全提高到 8 秒以允许该局部请求。
3. 在 Default Agent 调用边界预计算 authoritative query embedding，增加最多一次、剩余预算充足时才发生的重试；保留 Qdrant 现有重试。
4. degraded 路径执行廉价、确定性的实体/意图重排，不强行运行可能突破 deadline 的 cross-encoder。
5. 收紧剂量证据充分性门禁。
6. Pi 提交阶段的 provisional execution rail 及状态对账。
7. 分阶段耗时与重试结果只进入现有 retrieval trace，不改变 receipt/hash，不新建监控服务。

### Later

- 只有部署后检索 P95 仍超过 8 秒，才重启并行化工作；在独立连接/纯远程语义任务边界明确后，再将词法 SQL 与语义检索全面并行。本轮不共享 psycopg 连接跨线程，不以“复制 Dify”为由冒险并发。
- 若真实回归证明现有 parent context 仍不能覆盖拆开的表格同行/相邻行，再增加 table sibling expansion。
- 基于部署后的 P95/P99 再调整 8 秒默认值。

### Not needed

- 不改全局融合权重来掩盖实体缺失。
- 不增加基础设施、队列或新的检索服务。
- 不重建全部知识库索引。
- 不照搬 Dify 的 300 秒 Future timeout。
- 不让 degraded 自动等同失败，也不让“结果非空”自动等同证据充分。
- 不改非 Pi Chat 的等待界面。

## 4. 设计与实现任务

### 4.1 查询优先项与确定性候选重排

涉及：

- `backend/app/retrieval/pg_qdrant_stack.py`
- `backend/app/services/document_retrieval_gateway.py` 的 candidate postprocessor 接线
- 新增独立纯函数模块 `backend/app/retrieval/query_priority_terms.py`
- 只读现有 `backend/app/retrieval/linearrag/resources` 资源，不修改其加载器、导出行为或持久化语义

实现：

1. 新增独立纯函数提取查询优先项，输出有界、去重的：
   - 启动时只读药品名称/别名资源，派生“资源 canonical/药名 -> 剥离剂型后的 base name”查询索引；例如资源只有“玛巴洛沙韦片”时，查询中的裸名“玛巴洛沙韦”仍能被最长匹配；
   - 已匹配实体的查询表面词、base name 和规范词；
   - Jieba 多字意图词，例如“儿童”“剂量”“体重”“预防”；
   - 不把单字和普通停用词列为优先项。
2. 不修改 `linearrag.medical_ner`、`drug_normalizer`、资源文件和 `trigraph_entities`；查询优先模块不得参与建图或回填。这是避免索引重建的硬不变量，并用回归测试证明现有公开函数结果不变。
3. 保留现有字符/bigram FTS 作为宽召回，不改变写入端 analyzer，不触发重建索引。
4. 通过 `search_kb_hybrid(candidate_postprocessor=...)` 在 180 条深候选池截断为网关候选前执行确定性排序；在 dual-layer cross-encoder 返回后，再以同一实体优先键做稳定排序，确保 complete 与 degraded 最终 Top 12 的契约一致。候选增加可审计字段，如实体完整命中数、意图完整命中数；采用词典序排序：
   - 查询存在已识别实体时，完整实体命中的候选优先；
   - 同级按意图完整命中数排序；
   - complete 同级按 reranker 分、degraded 同级按现有融合分排序；最后用稳定 chunk id 打破并列。
5. degraded 仍不强制运行 cross-encoder；实体优先不是新的相关性模型，只确保完整实体不被通用字符结果压过。
6. 优先项最多 16 个，每个最多 64 字符；每个候选只扫描标题、`text/search_text` 的前 2,000 字符，避免超长查询或文档放大 CPU 成本。

边界：实体优先只能重排已授权、已召回候选，不能扩大文档权限范围，也不能把 parent context 当作证据。

### 4.2 总 deadline、query embedding 重试与观测

涉及：

- `backend/app/core/config.py`
- `backend/app/services/document_retrieval_gateway.py`
- 新增 Default Agent 专用的有界 query-embedding helper，并通过 `document_dual_layer_rag_service` 向网关传递 authoritative vector/status
- `backend/.env.example`

实现：

1. 网关无显式 deadline 的调用继续使用 3.5 秒默认值；新增或拆分 8 秒全局硬天花板。Default Agent dual-layer 工具在调用 `retrieve_dual_layer_candidates` 时显式传入 `started + DEFAULT_AGENT_KB_RETRIEVAL_DEADLINE_SECONDS`，其他网关消费者行为不变。
2. 运维配置不可解析时记录非敏感告警并回落安全默认值；调用方传入 NaN/负无穷仍按网关现有 fail-closed 语义处理。
3. 在 Default Agent dual-layer 工具边界新增共享 query-embedding helper：三个 KB/document_source/distilled 路由复用一次预计算结果并作为 `query_vector/query_embedding_status` 向下传递，避免各路重复 embedding。
4. 第一次调用的单次 timeout 使用已有 `DEFAULT_AGENT_KB_QUERY_EMBEDDING_TIMEOUT_SECONDS`（默认 2.5 秒）；只有状态为 timeout、尚未取消且剩余总预算足够完成最小重试并保留 provider 查询预算时，执行一次重试。
5. 第二次 timeout 上限为 `min(2.5 秒, 剩余总预算减去 provider 保留预算)`；不得对认证错误、4xx、无效向量和普通配置错误重试。
6. Qdrant 请求沿用现有 deadline 钳制和重试，不叠加新的外层次数。
7. 当 authoritative embedding 状态为 timeout/error 且存在词法候选时，即使未耗尽总 deadline，也必须返回 `degraded` 并带 `semantic_timeout_degraded` 或对应 limitation；没有安全候选时保持 `failed`。不得把 lexical-only 静默标成 complete。
8. 新增观测只进入 trace，不进入 receipt，不改变 `receipt_hash`：embedding attempts、各次状态和耗时、词法/semantic/Qdrant/总耗时；不得记录查询正文、密钥或患者敏感信息。

### 4.3 剂量证据充分性门禁

涉及：

- `backend/app/services/tool_runtime/kb_evidence_policy.py`
- `backend/app/services/tool_runtime/search_skill_kb_tool.py::_record_kb_search_audit`
- `backend/app/services/agent_default_finalizer_service.py` 的历史事件兼容路径
- `backend/tests/unit/test_kb_evidence_policy.py`

实现：

1. `_record_kb_search_audit` 在仍持有完整工具 payload 时调用纯函数判断内容充分性；它只持久化 `dosage_evidence_sufficient: true/false` 和有界原因码，不把正文或 parent context 写入审计事件。
2. 判定条件：事件 success 且结果非空；模型可见 `content` 或 `parent_context.text` 包含查询中识别出的完整药品实体（无药品实体时不虚构该条件）；同一结果包含 `mg`、`mg/kg`、剂量、用量或体重档位等剂量信号。剂量意图正则与检索优先模块共享一份只读常量或由同一 helper 导出，避免两套词表漂移。
3. `degraded` 可以通过内容充分性判断，不能仅因 degraded 被拒绝。
4. complete-empty 仍返回“未找到证据”，failed/error 仍返回“检索失败”。
5. 无 `retrieval_status`，或已有 `retrieval_status` 但缺少 `dosage_evidence_sufficient` 的历史/过渡期事件保持旧语义、fail-open，不重解释既有运行。
6. 该门禁只阻断剂量数字结论，不扩大到所有医学问答。

### 4.4 Pi provisional execution rail

涉及：

- `frontend/src/components/chat/ChatView.tsx`
- `frontend/src/components/chat/PiChatExecutionRail.tsx`，仅在确有必要时调整接口
- 新增或扩展 Pi Chat DOM 测试

实现：

1. `runtime_kind=pi_v1` 且本轮 submitted/streaming、最后一条仍是 user 时，立即渲染 provisional `PiChatExecutionRail(activity=undefined)`。
2. 把“首轮 `pending.submissionId` 和普通轮 `last user message.id` 与请求 `client_message_id` 完全一致”写成显式不变量并加断言；provisional rail 以 `default-agent:{currentUserMessage.id}` 为稳定身份。
3. provisional 使用与 Pi assistant bubble 相同的两栏栅格位置。assistant tool block 出现后，provisional 分支与真实 MessageBubble 分支互斥；允许一次 React remount，但视觉位置和骨架连续，不承诺跨不同父节点原地复用组件实例，且任一时刻最多一个 Rail。
4. 仅从当前轮次选择 progress；旧轮 progress、刷新后的历史终态不能被 provisional rail 采用。
5. ready/success/degraded/failed/cancelled、请求错误、409 `client_message_id_conflict` 和用户 stop 都必须终止 provisional 状态；错误态由现有错误提示承接，不永久显示骨架。
6. 非 Pi 会话继续渲染旧“正在思考/正在生成回复”。

## 5. 测试与验收

### 后端单元测试

1. 查询优先项：
   - 独立查询优先模块可从资源派生并识别裸药品名“玛巴洛沙韦”，但现有 LinearRAG NER/normalizer 的输出保持不变；
   - 单字、停用词、超长输入被限制；
   - 奥司他韦、英文/品牌别名不退化。
2. 排序：以当前现场基线“正确块位于深候选第 47/49/50/55 位”为等价夹具，验证 candidate postprocessor 后进入网关候选、cross-encoder 后 complete/degraded 均进入模型可见 Top 12；无实体查询仍按原融合顺序稳定排序。
3. deadline：无显式调用仍是 3.5 秒；Default Agent 显式 8 秒可生效；调用方更短 deadline 不被放宽；其他 13 类网关消费者不受影响；PostgreSQL `statement_timeout` 继续受剩余预算钳制。既有测试中的 3500ms 默认断言应保持不变。
4. embedding：首次成功不重试；timeout 且预算足够只重试一次；预算不足不重试；非 timeout 不重试；两次合计不越过绝对 deadline。
5. 证据门禁：
   - degraded + 正确实体剂量表允许回答；
   - degraded/complete + 无关非空结果写入 `dosage_evidence_sufficient=false` 并阻断剂量数字；
   - failed、complete-empty、旧事件缺少新布尔字段和非剂量问题保持契约；审计事件不持久化正文。

### 前端 DOM 测试

1. Pi submitted 且无 assistant 消息：立即显示一个 Agent Rail，不显示“正在思考”。
2. tool-call/progress 到达：允许组件 remount，但任一时刻仍只有一个 Rail、位置不跳变，并展示当前轮活动。
3. 上一轮仍有 progress：新 provisional rail 不采用旧进度。
4. error、409、stop、ready：骨架消失。
5. 非 Pi submitted：继续显示旧占位。
6. 历史 Pi assistant 消息：现有右侧执行记录不回归。

### 运行命令

仅运行相关测试及其直接回归集，避免无关大型依赖重装：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_retrieval_gateway \
  backend.tests.unit.test_document_grounded_dual_layer_rag \
  backend.tests.unit.test_kb_evidence_policy -v

cd frontend && npm run test:chat-pi-runtime
```

不执行 `npm install`；使用现有 node_modules 和项目脚本。

### 原问题验收

开发完成后的本轮验收只在本机进行，不触碰中间机：

- 使用已存在的儿童流感指南索引和原问题执行只读检索诊断，记录正确页 8 剂量块的最终名次、retrieval status、embedding attempts 与总耗时。
- 浏览器验证 Pi 提交瞬间出现 provisional rail。若发送真实聊天会产生业务运行记录，先向用户单独取得运行授权；未获授权时以 DOM 测试为本轮证明。

## 6. 失败处理、兼容与回滚

- 所有新排序只作用于授权候选池；异常时回落原融合顺序并留下非敏感 trace 标记。
- embedding 重试帮助函数异常时按原语义降级为 lexical-only，不让检索线程悬挂。
- deadline 配置不可解析时使用安全默认值；显式更短 deadline 永不被覆盖。
- provisional rail 不改变后端协议和持久化结构；关闭新渲染分支即可回退 UI。
- 不包含数据库迁移和索引重建，因此代码回滚不要求数据回滚。

## 7. 风险与停止条件

### 主要风险

- 医学实体词典对裸通用名覆盖不全：只在独立查询模块从资源派生 base name，用回归样例证明，不硬编码单个病例，不改变 LinearRAG/trigraph。
- 词典序实体优先可能压过否定或比较语境：只作为召回候选排序，不直接生成结论；保留意图词和证据门禁。
- 重试扩大尾延迟：绝对 deadline、一次上限和剩余预算门槛共同约束。
- provisional rail 与 assistant rail 重复：以当前轮稳定 toolCallId 和互斥渲染条件约束。

### 停止条件

- 若连续三次调整仍不能让原正确剂量块进入模型可见 Top 12，停止调权，重新检查索引内容、表格块边界和授权范围。
- 若安全并行要求跨线程共享同一 psycopg 连接，本轮不实现并行，保留为 Later。
- 若实现需要重建索引、改变数据库结构或扩大全局模型/部署策略，停止并请求用户批准。
- Claude Opus 计划评审达到 `READY` 后才进入生产代码修改；代码审查达到 `APPROVE` 且针对性测试通过后结束开发。

## 8. 交付边界

本轮结束时交付：计划、代码差异、测试结果、Claude 评审结论和仍属 Later 的项目。提交、推送、PR、合并、本机重启及中间机部署均需另行授权。

## 9. 开发完成记录

- Codex 已完成实体优先重排、Default Agent 8 秒绝对总 deadline、timeout-only 单次重试、语义失败分型降级、剂量证据充分性门禁，以及 Pi provisional rail 即时/互斥渲染。
- Claude Opus 首轮代码评审结论为 `CHANGES REQUIRED`；命名问题修复后，closure-only 评审结论为 `APPROVE`，无剩余 P0/P1。
- 后端聚焦回归 116 项通过；`npm run test:chat-pi-runtime` 通过；TypeScript `tsc --noEmit` 通过；`git diff --check` 通过。
- 本机运行栈健康，但本机数据库不存在《儿童流感诊疗及预防指南》，所以没有伪造真实页 8 本地名次；该部分以中间机先前只读诊断和本机深候选确定性测试为证据。未创建真实聊天运行，未修改中间机。
