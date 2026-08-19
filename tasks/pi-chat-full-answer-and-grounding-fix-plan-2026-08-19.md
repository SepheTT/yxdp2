# Pi Chat 完整正文与可信来源投影修复计划

状态：开发完成；真实浏览器/DB 验收与独立 closure-only 复审均通过（OPEN P0/P1=0）
目标工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-pi-agent-runtime-phase6-plan`
冻结基线：`81cc957837231e152d0889ddc539bdb3ebd04b48`（`origin/main`）

## 1. 唯一目标与完成条件

修复 Pi Default Agent 成功终态在通用 Chat 中丢失完整 Markdown 正文、且实际采用知识库依据时无法投影可信来源的问题，同时保持 Python qualified Completion、来源身份、ACL 和单文档问答语义不变。

完成条件：

1. 被报告的历史会话 `42c77a09-59b4-4e5e-907f-03bd99aff0f6` 在前端完整显示已持久化的 570 字 Markdown，包括标题、表格、9 项列表、总结和追问；没有 220 字省略号，也没有重复正文。
2. 新建 Pi Chat 运行在成功检索并实际引用正式知识库内容时，生成非空 host source receipts，最终 `knowledge_grounding.status=used` 且来源可由当前用户打开到正确文档和页码。
3. 缺失或冲突的 canonical identity、未 qualified、失败、取消、artifact/panel、单文档 grounded answer 等路径保持现有 fail-closed 或专用投影行为。
4. 聚焦测试、相关回归、浏览器验收全部通过；独立 closure-only 复审无开放 P0/P1。

## 2. 已确认因果链

### 2.1 正文只在前端投影阶段丢失

- Python finalization receipt、`chat_messages`、会话 API 和 SSE 都保存或发送同一份完整正文。
- Pi 新安全终态 tool result 只包含 `run_id/status/final_message_ref/finalization_receipt_id/completion_receipt_id/error_code`，其中 Chat 投影的成功状态是 `status=success`；它不再复制 `output/answer_surface`。不要与领域工具 Receipt 的 `status=succeeded` 混用。
- `frontend/src/lib/assistantTurnView.ts` 只把旧式 `output + answer_surface=chat_inline` 识别为完整正文；新终态因此没有 `TurnBody`。
- 相邻完整 assistant text 随后经过 `summarizeText`，结构化 Markdown 被剥离并截断到 `SUMMARY_MAX_CHARS=220`，原 text block 又被 consumed。

### 2.2 来源在 host receipt mint 之前丢失

- 正式文档检索 gateway 在 host-frozen `source_identity.doc_id` 和 `exact_evidence_scope` 中保存可信文档及生命周期身份。
- `document_dual_layer_rag_service._normalize_hit()` 当前只从候选顶层读取 `doc_id`；该检索形态顶层没有 `doc_id`，规范化结果因而为 null。
- Default Agent receipt minter 正确地只接受真实顶层 `doc_id`，拒绝以 `file_id` 代替，因此第一处会返回不可 mint。
- 即便只提升 `doc_id`，当前 minter 还会把 `exact_evidence_scope` 与 legacy `parse_run_id/projection_id` 同时传给 `HostReceiptRegistry`；registry 明确以 `host_receipt_mixed_evidence_scope` 拒绝。两个断点共同导致本次成功检索没有 source receipt，finalizer 只能投影 `knowledge_grounding.status=unavailable`。

## 3. 冻结契约

### 3.1 Pi compact terminal 正文契约

只有同时满足下列条件，前端才可把相邻 canonical assistant text 作为唯一主正文：

- 工具为 `default_agent`，tool invocation 已处于成功 result 状态；
- safe result 包含非空 `run_id`、`final_message_ref`、`finalization_receipt_id`、`completion_receipt_id`，且 `status=success`、`error_code=null`；
- 没有生产者选择的 panel、artifact、document-grounded envelope 或旧式 inline output；
- 同一消息的原始 block 顺序中，该 compact terminal tool block 后、下一个 tool/artifact block 前恰好存在一个非空 text block；该 text 是唯一候选。零个或多个候选、text 位于 tool 之前、或多个 compact terminal tool 产生歧义时全部 fail closed。

该判断只负责显示后端已经 qualified 后投影到 Chat 的 canonical text，不自行判断医疗或业务完成。失败、blocked、cancelled、字段缺失或终态不完整时不得借相邻 text 绕过现有 fail-closed 行为。

输出要求：创建一个 Markdown `TurnBody`，正文逐字保留；不生成摘要；不重复渲染 text；工具执行详情继续作为辅助信息存在。

### 3.2 canonical source identity 契约

- `doc_id` 只能来自 host-frozen `source_identity.doc_id` 或与其严格一致的顶层 `doc_id`。
- `exact_evidence_scope` 仍是生命周期/版本身份；不得只凭标题、页码、`file_id` 或模型输出构造来源。
- 若顶层与 nested `doc_id` 同时存在但不一致，候选不可引用，继续 fail closed；不得静默选择其中一个。
- `exact_evidence_scope.doc_id` 必须与 canonical `doc_id` 相等，typed tier 所需字段必须完整；否则不可引用。
- 有合法 `exact_evidence_scope` 时，receipt minter 只传 typed scope，legacy `parse_run_id/projection_id` 必须传空；只有不存在 exact scope 的旧候选才允许传完整 legacy pair。两类身份在 registry 边界互斥。
- receipt minter 的严格输入和后续 ACL reopen 规则不放松。
- 规范化层只把已由检索 gateway 冻结的 canonical identity 提升到 host-side receipt 所需字段，不向模型暴露内部身份。

## 4. 实施步骤

### A. 先补失败测试

1. 在 `frontend/src/lib/assistantTurnView.test.ts` 增加生产真实 compact safe result（`status=success`）形态：长 Markdown（标题、表格、9 项列表）加相邻 text。当前代码应复现 `bodies=0` 和摘要截断；修复后断言一个完整 Markdown body、无 summary、无重复、执行详情保留。
2. 增加 block 关联矩阵：`[tool,text]` 成功；`[tool,text,text]`、`[toolA,textA,toolB,textB]`、`[text,tool]`、失败/缺字段/有 artifact 或 panel 全部不得把不确定 text 提升为 compact canonical body。
3. 在 `backend/tests/unit/test_chat.py` 为 `core_to_ui_messages` 增加真实三行 history 输入（`tool_call → assistant text → tool_result`），固定刷新后的 UI parts 恰为 `[default_agent result tool part, canonical text part]`；前端 fixture 复用这个精确输出形态。
4. 扩展 `backend/tests/unit/test_agent_runtime_phase6_chat_adapter.py`：对生产顺序 `tool_call → full text delta → compact tool_result → finish` 断言精确 chunk 顺序、完整正文逐字相等、失败终态 text delta 为零。
5. 在 `frontend/src/lib/assistantTurnView.test.ts` 用同一正文和 safe result 驱动 live 三阶段 parts（pending tool；tool+text；result tool+text），断言终态恰有一个完整 Markdown body；再用 history adapter 冻结的 `[result tool,text]` 重建并断言 `bodies/summary/consumed ids` 与 live 终态等价。
6. 扩展 `frontend/src/components/chat/ChatView.pi-runtime.dom.test.tsx`，不得手工构造终态 parts：mock `fetch` 返回后端测试锁定的真实 data-stream bytes（tool call → 完整 text delta → compact tool result → finish），由当前安装的 `@ai-sdk/react` `useChat`/AI SDK reducer 实际消费；断言最终 DOM 只有一份逐字完整 Markdown 正文、无 summary/省略号/重复。随后以 history adapter 冻结的 refresh payload 重新渲染并比较正文、`bodies/summary/consumedBlockIds` 等价。该测试固定当前 SDK 版本的真实 reducer 边界，依赖升级导致顺序漂移时必须失败。
7. 在 `backend/tests/unit/test_document_grounded_dual_layer_rag.py` 或最贴近 `_normalize_hit` 的现有测试中加入 gateway 真实形态：`source_identity.doc_id` 存在而顶层缺失，规范化后 canonical `doc_id` 可供 host receipt 使用；加入 top/nested/exact-scope 三方冲突拒绝用例。
8. 增加不可替代的一体化契约测试：真实 gateway candidate shape → `_normalize_hit` → `_build_default_agent_kb_receipt_minter` → `HostReceiptRegistry`。canonical、approved-derived、seed typed scopes 分别验证 exact-scope-only mint；无 exact scope 的 legacy candidate 验证完整 parse/projection pair；冲突、字段不全、仅 `file_id` 均不 mint。

### B. 修复前端主正文投影

在 `frontend/src/lib/assistantTurnView.ts`：

1. 增加窄范围 compact terminal predicate，不把它并入旧式 producer `answer_surface` 推断；严格使用生产状态 `success`。
2. 按同一原始 message block 的顺序关联唯一 `[compact tool, text]`，用该 text 构建唯一 Markdown `TurnBody`；保持 tool result 为安全元数据，不把正文复制回结果。
3. 调整 summary/consumed block 判定，使正文不被摘要化且只渲染一次。
4. 保持 artifact、panel、document-grounded answer、失败/取消和普通无工具 assistant message 的现有分支。

### C. 修复后端 canonical identity 传递

在 `backend/app/services/document_dual_layer_rag_service.py` 的 host-side normalization：

1. 从 `source_identity.doc_id` 恢复 canonical `doc_id`；若已有顶层值则要求顶层、nested 与 `exact_evidence_scope.doc_id` 三者一致。
2. 保留 `exact_evidence_scope`、parse/projection identity、chunk locator、evidence hash 和 authoritative title，不以 `file_id` 回退。
3. 身份冲突时让该候选保持不可 mint，不能伪造可展示来源。

在 `backend/app/services/deep_agent_tool_runtime_service.py`：

- 不放松 `_build_default_agent_kb_receipt_minter` 的身份校验；当 exact scope 合法时只向 registry 传该 scope，并显式清空 legacy pair；只有 exact scope 不存在时才传完整 `parse_run_id/projection_id`。
- Default Agent 和 generic minter 若共享同一错误模式，应以一个最小 helper 固化互斥参数，避免只修其中一条生产路径；不重构 registry。

### D. 验证

1. 前端聚焦与真实 reducer 边界：`cd frontend && npm exec -- tsx src/lib/assistantTurnView.test.ts && npm exec -- tsx src/components/chat/ChatView.pi-runtime.dom.test.tsx`。
2. 前端相关回归：`cd frontend && npm run test:artifacts && npm run test:chat-pi-runtime && npm run test:document-grounded-chat`。
3. 前端编译门禁：`cd frontend && npm run build`（仓库没有独立 lint/typecheck script，Next build 执行 TypeScript/build 检查）。
4. 后端聚焦：`PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest backend.tests.unit.test_document_grounded_dual_layer_rag backend.tests.unit.test_default_agent_kb_receipt_minter backend.tests.unit.test_chat backend.tests.unit.test_chat_visible_citation_audit backend.tests.unit.test_knowledge_source_projection_service backend.tests.unit.test_agent_runtime_phase6_chat_adapter backend.tests.unit.test_chat_message_knowledge_source_service -v`。
5. Python 静态门禁：对本次修改的 `.py` 文件运行 `PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m py_compile <files>`；再运行 `git diff --check`。
6. 用 `scripts/dev/doctor-local-stack.sh` 只读确认基线；测试通过后才使用 canonical dev stack 脚本按需重启应用服务，不删除或重置 PostgreSQL、Redis、Qdrant、Colima 或业务数据。

## 5. 浏览器与持久化验收

### 历史会话——只验正文修复

打开 `http://127.0.0.1:3000/chat/42c77a09-59b4-4e5e-907f-03bd99aff0f6`：

- 完整正文与 API/DB 中既有文本逐字一致；
- Markdown 标题、表格和 9 项列表正常；
- 无摘要省略号、无第二份重复正文；
- 刷新前后相同；执行详情仍可用。

历史 finalization 不回写，因此不以该旧会话是否出现来源卡片判定后端修复。

### 新会话——验来源闭环

固定当前 owner `default` 可读的正式文档：

- `doc_id=0c0b82f1-4a0d-4aec-a5e9-19f2d9a2def9`
- 标题：`质子泵抑制剂优化应用专家共识.pdf`
- canonical parse/projection：`prun_d3de7919648633a7ce5a57fb73d25a50` / `drp_e8a9abb593d8b2560517f96858de6e5e`
- 固定问题：`请根据知识库中的《质子泵抑制剂优化应用专家共识》说明奥美拉唑口服制剂适应症，并标注文档标题和页码。`
- 预期命中页：第 2 页。执行前只读确认该文档仍 `is_searchable=true`、`availability_state in (ready, ready_with_warnings)` 且 lifecycle identity 未漂移；若漂移则先更新计划中的 fixture，不静默换文档。

用浏览器当前 owner 通过 `POST /api/v1/chat/sessions` 创建普通 `runtime_kind=pi_v1` session，再通过 `POST /api/v1/chat/sessions/{session_id}/messages` 发送固定问题；保存创建、发送和随后 `GET /api/v1/chat/sessions/{session_id}` 的请求/响应摘要，并记录 `session_id/runtime_run_id/message_id/tool receipt IDs/finalization_receipt_id/completion_receipt_id`：

- 至少一次成功 `search_skill_kb`，对应 host source receipts 非空；
- finalization artifact 的 `knowledge_grounding.status=used`、`sources` 非空；
- 页面显示通用“参考来源”，当前用户能打开正确文档/页码预览；
- DB、会话 API、页面三者来源身份一致；
- 刷新后保持一致。
- 在点击刷新前后分别采集可见主回答 `textContent`，要求逐字相等且 DOM 中各只有一个主正文 owner；不得只凭截图主观判断。

精确检查：

- `domain_tool_receipts.result_json._host_finalizer.source_receipts` 非空；
- `assistant_finalization_receipts.artifact_projection_json.knowledge_grounding` 为 `used`；
- 会话 API 的 owner assistant message 携带同一 grounding；
- `GET /api/v1/chat/sessions/{session_id}/messages/{message_id}/knowledge-sources/{source_ref}/meta` 对当前 owner 返回正确 `doc_id/title/page`。

ACL/API 状态冻结为：owner meta `200`；非 session owner `403`；session owner 但文档 ACL 已撤回 `403`；未知、歧义或不可解析 source `404`。对应生产门禁由 `backend.tests.unit.test_chat_message_knowledge_source_service` 覆盖。

DB 取证必须以本轮捕获 ID 精确查询，不使用 `ORDER BY ... LIMIT 1` 之类“最新记录”抽样。把以下占位符替换为捕获值后，以 `PGOPTIONS='--default_transaction_read_only=on'` 执行：

```sql
SELECT i.run_id, r.receipt_id, r.tool_name, r.status,
       r.result_json #> '{_host_finalizer,source_receipts}' AS source_receipts
FROM domain_tool_invocations i
JOIN domain_tool_receipts r ON r.invocation_id = i.invocation_id
WHERE i.run_id = '<runtime_run_id>' AND r.tool_name = 'search_skill_kb'
ORDER BY r.created_at;

SELECT receipt_id, run_id, final_text_hash,
       artifact_projection_json -> 'knowledge_grounding' AS knowledge_grounding
FROM assistant_finalization_receipts
WHERE receipt_id = '<finalization_receipt_id>' AND run_id = '<runtime_run_id>';

SELECT message_id, session_id, runtime_ref_id,
       artifact_json::jsonb -> 'knowledge_grounding' AS knowledge_grounding
FROM chat_messages
WHERE message_id = '<message_id>' AND session_id = '<session_id>';
```

模型若成功检索但最终没有采用或没有通过 citation audit，该样本标记为无效并最多重跑两次，不据此判定代码成功；若三次均无有效样本，停止并重新检查 Prompt/输出与 audit 事实，不扩展本次代码范围。

再执行一个无可验证身份或未采用来源的反例，必须保持 `unavailable/not_used`，不得显示伪来源。

ACL 负例不依赖切换浏览器登录：在 Chat source resolver/API 测试中，用非 session owner authorization context 验证 `403`，用 session owner 但撤权后的文档 scope 验证 `403`，用未知/歧义 source 验证 `404`；不得只验证按钮存在。

### 单文档对照

`71412e3e-7f1c-42f4-b389-0e95c482a122` 继续走 `DocumentGroundedAnswerCard`，保留“仅当前文档”、审核状态和“查看依据”等专用语义，不被通用 Pi 主正文逻辑接管。

## 6. 回滚、观测与风险

- 代码回滚单位：前端投影修改与后端 identity normalization 分属两个独立提交候选，任何一侧失败可单独回退；本任务本身不授权提交、推送或合并。
- Git 事实：`HEAD == origin/main == 81cc9578…`；当前分支 upstream 仍指向历史 feature remote，因此显示 ahead 1。本任务不授权改变 upstream 或 push。
- 不做数据迁移、不回写历史 receipt、不改变 Completion 或医疗/业务真相所有权。
- 关键风险一：compact predicate 过宽导致失败文本泄漏。用字段完整性、成功状态及失败反例锁死。
- 关键风险二：nested identity 被盲信或冲突被覆盖。只接受 gateway host-frozen identity，冲突 fail closed。
- 关键风险三：历史会话和新运行验收混淆。历史只验证前端正文；来源必须新运行验证。
- 关键风险四：exact scope 与 legacy pair 同时传入。以互斥 helper 和真实 gateway→minter 契约测试锁死。
- closure 证据最小表：commit、历史截图、新 session/run/message IDs、tool/finalization/completion receipt IDs、source_ref/doc_id/page、meta endpoint 状态、DB/API/browser 一致性及运行过的 exact commands。
- 若连续三次修改仍未改善原始指标，停止补丁迭代，重新检查实际运行工作树、消息块形态和 source candidate 载荷。

## 7. Now / Later / Not needed

### Now

- compact terminal 完整 Markdown 正文。
- canonical source identity 到严格 receipt mint 的闭环。
- 聚焦回归、浏览器与持久化验收、独立 closure-only 复审。

### Later

- 通用 Chat 与单文档卡片的视觉语言进一步收敛；需另行产品设计确认。

### Not needed

- 增大 `SUMMARY_MAX_CHARS`。
- 让通用 Pi 冒充 `DocumentGroundedAnswer`。
- 放松 ACL、receipt identity、citation audit 或 Completion 门禁。
- 修改模型、路由、Prompt、Agent 循环或单文档检索架构。
- 回写或重算历史 Agent run。

## 8. 实施中追加取证与最小修订

开发复审和真实运行补充暴露了三项同一终态链上的必要修订，均已纳入本目标：

1. typed exact-scope Receipt 的 durable restore 必须先验 HMAC seal，并同时支持 legacy/typed 冻结 shape；否则真实检索成功后 finalizer 会在恢复 Receipt 时失败。
2. Pi critical hook/finalizer 异常必须持久化唯一 failed terminal、释放 lane owner 并删除 op/pending registers；否则 Chat 会永久停在 running。失败终态不持久化原始模型候选文本。
3. 多轮检索会让同一 passage 以不同 request-local source ref 重复出现。Finalizer registry 仅将“除 source_ref/seal 外完全相同”的 sealed Receipt 作为 alias；同 ref 或同 locator 的内容冲突继续拒绝。用户明确引用标题和页码、且多个 passage 全部属于同一 document、同一 exact lifecycle scope、同一页时，Host 投影一个无 excerpt 的 page-level Receipt；不同文档/版本/页仍保持歧义拒绝。

真实验收样本：session `30caefee-8900-4959-bb78-74a3bcc1c0c7`、run `agent_run_4b93be1a2eb331e8fad6372e7ca0b30d0706cb47b7995ab0`。三次 `search_skill_kb` 共恢复 20 个 sealed source refs；最终 Python Completion qualified，`knowledge_grounding.status=used`，source `src20-ee5400937b20` 精确指向 canonical 文档 `0c0b82f1-4a0d-4aec-a5e9-19f2d9a2def9` 第 2 页。浏览器刷新前后正文逐字一致，正文与来源各只有一个 owner，来源预览成功打开第 2 页。

最终 closure-only 复审另锁定并关闭两个异常边界：

- Harness 已完成但 persisted finalization/Completion verification 失败时，失败 terminal、`lane.leaf` 推进及 run/tool/completion fact 删除在同一个 Session 事务中提交；首次原子提交故障后可从 durable failed lane 重试，且不重复调用业务 finalizer。
- compact terminal 只有在最终 `resultUnits=0` 时才提升相邻 Markdown；inline artifact、panel、live preview 及 hidden pinned producer 共存时只显示产物结果，不显示或摘要泄漏相邻文本。

最终独立结论：`APPROVE`；OPEN P0/P1：0。
