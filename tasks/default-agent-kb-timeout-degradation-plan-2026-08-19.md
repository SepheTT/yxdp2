# Default Agent 知识库超时降级与剂量安全闭环计划

日期：2026-08-19
状态：IMPLEMENTED — Claude Opus closure-only code review APPROVE
目标分支：`main`（不含提交、推送、部署授权）

## 1. 单一目标与完成条件

目标：当 Default Agent 的语义检索或 embedding 超时时，系统保留已经取得的词法证据，准确区分“完整零命中 / 降级有结果 / 检索失败”，并阻止剂量类查询在没有知识库证据时输出具体剂量。

完成条件：

1. provider/语义阶段超过截止时间且已有合法词法候选时，gateway 返回候选，receipt/trace 明确标记 `degraded` 与超时阶段，不再改写为空 bundle。
2. 截止时间耗尽且没有候选时，`search_skill_kb` 返回稳定失败语义，而不是 `ok=true,total=0`。
3. 真正完成检索但零命中仍保持独立的 empty 语义。
4. 管理端诊断的 query embedding 未成功时，明确进入 lexical-only，不再以 `semantic_enabled=true` 消耗 1.9 秒 provider 启动门槛。
5. Default Agent 对剂量类检索在“失败或完整零命中且本轮没有任何成功证据”时，最终输出确定性的不足/重试提示，不保留模型生成的具体剂量。
6. 针对性单测通过；通过 Default Agent 的 dual-layer 工具入口（不是仅通过管理端 preview）使用本问题查询词做一次本地真实检索，能返回指南证据，或至少在超时时返回可解释状态且不输出无证据剂量。

## 2. 已证事实与边界

已证事实：

- 《儿童流感诊疗及预防指南》原文包含玛巴洛沙韦儿童适用年龄与体重剂量；活动投影有 360 个检索切片，PG/Qdrant 数量一致。
- 管理端精确查询 `玛巴洛沙韦 儿童 用法用量` 复现：总预算 3.5 秒，进入 provider 前仅剩 917ms，`deadline_stage=provider_retrieval`、`candidate_count=0`。
- diagnostics 先做 embedding 并共享同一 3.5 秒 deadline；无可用 query vector 时仍传 `semantic_enabled=True`。
- 上述 diagnostics 的 917ms 复现只证明管理端 preview 的前置 embedding 路径。Default Agent 实际调用链是 `deep_agent_tool_runtime_service` → `search_skill_kb_tool` dual-layer 分支 → `document_dual_layer_rag_service` → gateway；它不做相同的 gateway 外前置 embedding，而是在 gateway/provider 内部进入 hybrid 或 LinearRAG。
- gateway 对 provider stage 做退出后 deadline 检查；捕获 deadline 后统一构造零候选 bundle。
- hybrid provider 内部先 lexical 后 semantic，并具备在 deadline 后保留普通 lexical 行的行为，但 gateway 外层仍可能将返回结果整体替换为空。
- 当前本地配置 `FEATURE_LINEARRAG=true`。LinearRAG 多个 deadline 分支会主动返回空 hits；因此只改 gateway 外层不足以闭合 Default Agent 路径，provider 必须先保存合法 lexical baseline，并在后续 graph/semantic 超时时返回它。
- tool runtime 只把带 `error` 的 payload 当失败；deadline bundle 因无 `error` 被记录为 `ok=true` 和 `empty`。
- 原聊天两次显示成功零结果、约 4～5 秒，但未取得该请求的完整内部 retrieval trace。因此“原聊天必然命中同一 deadline 分支”只作为高置信推断，不作为本次验收已经证明的事实。

本次不改变：

- 文档解析、投影生成、PG/Qdrant 数据结构和索引重建。
- 全站 RAG 架构、LinearRAG 算法、reranker、模型供应商或 embedding 模型。
- 全部临床风险分类；Now 仅处理明确的剂量/用法用量查询。
- case-review、MCP 和 generic skill-run 的超时语义。degraded evidence 仅对 `authorization_context.kind in {user_chat, admin_diagnostic}` 启用；其他调用方继续保持既有 fail-closed 行为。
- 数据库 schema、对外发布、生产重启、提交或推送。

## 3. 冻结状态契约

在现有 `document_retrieval_gateway/v3` 和 `document_retrieval_receipt/v1` 内增加向后兼容字段，不删除既有字段。`retrieval_status` **同时写入 receipt 与 trace**；Default Agent 以 receipt 为权威来源，trace 仅用于诊断：

| 状态 | 条件 | candidates | `retrieval_status` | tool 语义 |
|---|---|---:|---|---|
| complete-empty | provider 完整结束且无结果 | 0 | `complete` | `ok=true,total=0` |
| complete-results | provider 完整结束且有结果 | >0 | `complete` | `ok=true,total>0` |
| degraded-results | deadline/语义失败但已有合法候选 | >0 | `degraded` | `ok=true,total>0`，携带 limitation |
| failed-timeout | deadline 且无合法候选 | 0 | `failed` | `ok=false,error_code=retrieval_deadline_exceeded` |

共同字段：

- `trace.deadline_exceeded`、`trace.deadline_stage` 保留原义。
- `receipt.complete` 保持现有“非结构完整性声明”的兼容语义（当前均为 `false`）；新增 `retrieval_status` 专门表达本次检索是否完整、降级或失败。
- limitation 使用既有 `retrieval_deadline_exceeded`；degraded 额外提供 `semantic_timeout_degraded`，使消费者无需从候选数猜状态。
- tool failed payload 必须同时包含稳定的 `error_code=retrieval_deadline_exceeded` 和安全的 `error` 文本；dispatch/audit 改为优先读取 `ok/error_code`，不再只依赖 `"error" in payload`。
- 历史 receipt/audit 没有 `retrieval_status` 时保持原解释，不对历史 empty 追溯触发新的剂量阻断。

## 4. 实施步骤（Now）

### 4.1 Provider 建立 lexical baseline，gateway 组装降级结果

文件：

- `backend/app/retrieval/pg_qdrant_stack.py`
- `backend/app/services/document_retrieval_gateway.py`

- LinearRAG 在 graph/semantic 工作前先完成一次 `semantic_enabled=False` 的、同一冻结 scope 下的 lexical baseline；router/graph/activation/enrichment 随后超时时返回 baseline 与 `deadline_exceeded` meta，而不是返回空 hits。
- hybrid 路径保留其已经完成的 lexical 列表；semantic 或后续 enrichment 因 deadline 中断时，在 `user_chat/admin_diagnostic` 场景返回 lexical 列表与显式 degraded meta。不得吞掉非 deadline 异常。
- gateway 将 provider timeout 处理从“无条件 `_deadline_bundle`”改为：仅对 `user_chat/admin_diagnostic`，若 provider 已返回 hits，则先通过 `_validated_candidates` 和冻结 scope 校验，再生成 degraded bundle；否则生成 failed deadline bundle。其他 authorization kind 继续原 fail-closed 行为。
- gateway provider stage 的退出后 deadline 检查触发时，若局部 `hits/source_hits/clause_anchor_hits` 已经完成赋值，按上一条处理；未完成赋值或未通过校验时不得推测/重跑。
- provider stage 超时后的 parent hydration 不再是返回候选的前置条件；若没有预算进行 parent hydration，返回 child evidence，parent context 为空并记录 limitation。
- exact-clause、scope ACL 在产生任何合法候选前超时仍 fail closed。
- 不放宽 candidate/context 上限，不放宽权限和精确版本约束。

实现约束：不能只删除 `in_stage()` 的退出检查；不能用跨线程 side-channel 暴露未完成候选；必须由 provider 正常返回 baseline，再由 gateway 完成 scope 校验和 partial/degraded receipt 组装。

### 4.2 Diagnostics 正确选择 lexical-only

文件：`backend/app/services/document_retrieval_diagnostics_service.py`

- 仅当 query vector 真实可用时传 `semantic_enabled=True`。
- embedding 为 timeout/error/placeholder/dimension mismatch 时传 `semantic_enabled=False`，保留原 `query_embedding_status`，使 gateway 使用 0.1 秒 lexical-only 启动门槛。
- deadline 仍是一个绝对截止时间，不新增第二次 embedding 或无限补偿预算。
- 本节只修管理端 preview 的独立缺陷，不作为 Default Agent 修复或验收的替代品。

### 4.3 Tool 与活动投影传播真实状态

文件：

- `backend/app/services/tool_runtime/search_skill_kb_tool.py`
- `backend/app/services/document_dual_layer_rag_service.py`
- `backend/app/services/agent_runtime_chat_activity_service.py`

动作：

- dual-layer meta 从 gateway receipt 透传 `retrieval_status/deadline_exceeded/deadline_stage/limitations`；tool payload 再显式投影顶层 `retrieval_status`，不要求模型或UI解析嵌套 trace。
- 将 failed-timeout bundle 映射为 `ok=false,error_code=retrieval_deadline_exceeded,error=<安全固定文案>`；audit 记录 `status=error` 与 `error_code`。
- degraded-results 保持 `ok=true` 并记录 `status=success`、结果与 limitation；不得丢失 evidence token/receipt minting。
- activity 根据 tool result 的 `ok/retrieval_status/error_code` 投影 success/degraded/failed，而不是只看 host receipt 是否持久化成功。
- `display_document_rag_search` 与 Pi activity 两个实际显示投影都读取同一 tool 状态：degraded 显示“语义检索超时，已使用词法结果”；failed 显示“知识库检索超时”，不能显示“0 条结果”。

### 4.4 剂量类无证据确定性阻断

文件：

- `backend/app/services/tool_runtime/kb_citation_audit.py` 或一个同层小型 policy helper
- `backend/app/services/deep_agent_tool_runtime_service.py`
- `backend/app/services/agent_default_finalizer_service.py`（若最终持久化路径需要同一规则）
- `backend/app/contracts/agent-runtime/v1/default-agent-assets/system-prompt.md`

规则：

- 仅对本轮 `search_skill_kb` 查询中含明确剂量意图（例如 `剂量`、`用量`、`用法用量`、`mg/kg`、`dose`、`dosage`），且本轮没有任何成功返回的知识库证据时触发。
- timeout/error 输出固定的“检索失败，暂不能提供可核验的具体用药剂量，请稍后重新提问或人工查阅指南”；不暗示同一轮还能再次调用工具。
- complete-empty 输出固定的“知识库未找到可核验剂量，暂不能提供具体剂量建议”。
- 丢弃模型候选文本中的具体剂量内容，而不是仅追加警告；最终持久化层必须重复执行或验证该策略，避免运行时与异步 finalizer 分叉。
- 剂量意图和安全文案放在单一 policy helper；运行时和异步 finalizer 调用同一函数，不复制关键词表。
- Default Agent 当前每轮只允许一次 dual-layer 检索。本轮不改变该上限、不退还失败名额；唯一检索成功返回可引用证据时不触发阻断，继续由现有 citation/evidence audit 约束答案。
- 更新 prompt 使模型行为与确定性 host policy 一致，但 prompt 不是唯一安全门禁。

## 5. 测试与验收

### 单元测试

1. `test_document_retrieval_gateway.py`
   - provider 返回 lexical hits 后在 stage 退出时越过 deadline：保留候选，状态 degraded。
   - provider 前即超时且无候选：failed、零候选。
   - parent hydration 超时：保留已验证 child candidates，parent 为空并 degraded。
   - scope/anchor 超时且无候选继续 fail closed。
   - 相同 provider timeout 对 `review_run/mcp_user/skill_run` 仍保持 fail closed，避免共享 gateway 改变 case-review/MCP 语义。
2. `test_document_retrieval_consumers.py`、`test_document_retrieval_boundary.py`、`test_document_retrieval_v3_adapters.py`
   - 新 receipt/trace 字段向后兼容；非 user-chat 消费者语义不变。
3. `test_document_retrieval_diagnostics_service.py`
   - embedding timeout/error/维度错误均传 `semantic_enabled=False`。
   - remote_ok 且维度正确仍传 `semantic_enabled=True`。
4. `test_search_skill_kb_tool_builder.py`
   - failed-timeout 映射为 `ok=false` 和稳定 error code。
   - degraded hit 仍能 mint receipt/evidence token，并保留 limitation。
   - complete-empty 仍是 `ok=true,total=0`。
5. `test_agent_runtime_chat_activity_service.py`
   - failed/degraded/empty 三种显示状态与摘要互不混淆。
6. `test_deep_agent_runtime.py` 与 finalizer 对应测试
   - 剂量查询 + timeout/empty + 无成功 evidence：最终文本固定为不足提示，不含模型生成剂量。
   - 单次成功拿到 evidence：不触发阻断。
   - 非剂量查询保持现有行为，控制回归面。
7. LinearRAG/hybrid provider 测试
   - lexical baseline 已取得后 graph/activation/semantic deadline：返回 baseline + deadline meta。
   - 非 deadline provider 异常不被误报为 degraded。

### 针对性执行

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest \
  backend.tests.unit.test_document_retrieval_gateway \
  backend.tests.unit.test_document_retrieval_consumers \
  backend.tests.unit.test_document_retrieval_boundary \
  backend.tests.unit.test_document_retrieval_v3_adapters \
  backend.tests.unit.test_document_retrieval_diagnostics_service \
  backend.tests.unit.test_search_skill_kb_tool_builder \
  backend.tests.unit.test_agent_runtime_chat_activity_service \
  backend.tests.unit.test_deep_agent_runtime -v
```

若全量 `test_deep_agent_runtime` 成本过高，先运行新增测试的精确类/方法，再运行相关文件；最终运行上述全部八个测试模块。

### 真实复现

- 先运行只读 `scripts/dev/doctor-local-stack.sh`；仅在当前完整栈已经健康时复用，不因本计划擅自启动或重启服务。
- 通过 Default Agent Chat/dual-layer tool 入口用 `玛巴洛沙韦 儿童 用法用量` 查询；管理端 preview 只作为 §4.2 的补充验收。
- 验收优先级：有证据的 complete/degraded 结果 > 明确 failed；绝不接受 timeout 被显示成完整零命中，也不接受无证据具体剂量。
- 原生产 run 因缺少完整 trace，不将“历史请求根因已被直接证明”写入完成声明；只声明修复了可复现且能解释该事故的故障模式。

## 6. 回滚、兼容与观测

- 无数据库迁移；回滚为撤销本轮代码与 prompt 变更。
- 新字段均为增量字段；旧消费者仍可读取 candidates/limitations/receipt。
- 历史 audit/receipt 缺少新字段时按旧契约展示，不回写、不重解释、不触发新安全阻断。
- trace 不记录文档正文、API key 或患者信息，仅记录阶段、状态、耗时和候选计数。
- 测试必须确认 degraded candidates 仍经过现有 scope、版本和 evidence receipt 校验。

## 7. Later / Not needed

Later：

- 基于生产分阶段 P50/P95 决定是否调整 3.5 秒预算。
- 让 `DEFAULT_AGENT_KB_RETRIEVAL_DEADLINE_SECONDS` 真正接入 gateway；在本轮若改动不会扩大兼容面可一并完成，否则单独变更。
- 复用 embedding HTTP client、连接预热、embedding 缓存。
- 将证据不足阻断从“剂量”扩展到禁忌证、相互作用、妊娠/儿童等更广泛高风险分类，需单独产品契约。

Not needed：

- 重建该指南索引、替换 embedding 模型、引入新服务、修改数据库 schema、重构整个 RAG。

## 8. 停止条件

- Claude Opus 计划评审达到“可开发/APPROVE”，且无阻塞 P0/P1 后开始编码。
- 编码后 Claude Opus closure review 无阻塞 P0/P1、针对性测试通过、真实复现满足安全状态后停止。
- 若连续三次修订未改变同一阻塞结论，停止并向用户报告真实授权或架构决策阻塞，不无限循环。

## 9. 实施闭环记录

- 定向后端回归：338 tests，全部通过。
- 前端活动状态测试：5 tests，全部通过；Next.js production build 通过。
- 扩展相关后端回归：352 tests 中 351 通过；唯一失败为本轮未修改的 `test_document_retrieval_boundary` 既有 owner allowlist 漂移，不属于本目标回归。
- 真实本地 dual-layer 工具入口返回 5 条有页码的知识库证据；本机未安装目标《儿童流感诊疗及预防指南》，因此没有把目标文档命中宣称为已验证。
- Claude Opus 首轮代码评审提出的 P1 与 P2-a/P2-b/P2-c 均已修复；closure-only 复审结论为 `APPROVE`，无本轮直接引入的 P0/P1。
- 未提交、未推送、未部署、未重启服务。
