# 统一资料库方案评审

> **评审对象**：`tasks/unified-file-library-plan-2026-03-06.md`
> **评审日期**：2026-03-07
> **评审方法**：3 个并行 code-reviewer agent 对照代码库实际实现审查

## 评审结论

方案架构方向正确，核心设计（统一资产层、租户隔离、统一 ingest pipeline）已部分落地。但方案文档**严重滞后于代码进展**，多处将已完成的功能描述为待实现，会误导工作量估算和实施优先级。同时存在真实的代码缺口需要补齐。

共 **7 高风险 + 10 中风险**。

---

## 高风险（P1）

### P1-1：方案错误描述 MCP `search_kb` 为"最大泄露点"，实际已修复

**§13 Phase 2** 写道："MCP `search_kb` 是当前最大泄露点：允许客户端传入任意 doc_ids 或空列表（搜全部），必须改为服务端解析授权 doc_ids"。

**实际代码**：`backend/app/mcp/tools.py:366-399` 已通过 `resolve_readable_doc_ids()` 做了完整的服务端授权隔离。客户端传入的 `doc_ids` 会与 readable 集合取交集，空列表时只返回 readable 范围内的文档。

**风险**：把已修复的问题当成 Phase 2 高优任务，误导执行计划。

**建议**：标注为"已完成"，从 Phase 2 待办中移除。

---

### P1-2：Chat `search_knowledge_base` 租户隔离已实现，方案未注意到

**§9 §13 Phase 2** 要求"Chat `search_knowledge_base` 统一切到租户隔离后的可读文档解析器"。

**实际代码**：`backend/app/llm/chat_tools.py:104-166` 已通过 `_get_readable_kb_doc_ids()` → `resolve_readable_doc_ids()` 实现了完整的租户隔离。

**风险**：Phase 2 按方案字面重做此逻辑会产生重复工作或回归风险。

**建议**：标注为"已完成"。

---

### P1-3：PG FTS `require_searchable` 默认为 False，归档文件 chunks 仍参与召回

**§13 Phase 2** 要求"PG FTS 查询必须把 `lifecycle_status=active` 和租户过滤下推到 SQL"。

**实际代码**：`backend/app/retrieval/pg_fts.py:242-245` 的 `lifecycle_status` 过滤仅在 `require_searchable=True` 时生效。但 `pg_qdrant_stack.py:136-149` 的 `search_kb_hybrid` 默认 `require_searchable=False`，且 `chat_tools.py` 调用时未显式传 `True`。

虽然上游 `resolve_readable_doc_ids` 已过滤了 doc_ids，但这是间接防护。`require_searchable` 默认 False 意味着如果有任何绕过 resolver 的调用路径，归档 chunks 会泄露。

**建议**：将 `search_kb_hybrid` 的 `require_searchable` 默认值改为 `True`，或在 `execute_search_kb` 调用时显式传入。

---

### P1-4：Qdrant payload 完全缺失租户/生命周期字段

**§5.4 §14** 要求 Qdrant payload 包含 `visibility_scope`、`owner_user_id`、`lifecycle_status`、`is_searchable` 并建 payload index。

**实际代码**：`backend/app/retrieval/vector_qdrant.py:160-170` 的 payload 只有 `chunk_id`、`doc_title`、`doc_version`、`page_no`、`paragraph_id`、`source_scope`、`run_id`、`doc_id`、`text`。无任何租户字段。`search_semantic_remote` 的 filter 也只有 `source_scope` 和 `doc_id`。

**影响**：
- 方案 §14 承诺"恢复文件时不需要重建索引，只需恢复生命周期状态"——当前无法兑现
- `sync_external_kb_index`（`kb_service.py:499-516`）的 batch 同步也不携带这些字段
- 当前靠 `doc_ids` 白名单间接过滤，大量 doc_ids 时效率下降

**建议**：Phase 2 强制任务。`_upsert_qdrant_points` 和 `sync_external_kb_index` 都需补齐 payload 字段 + payload index。

---

### P1-5：`graph_status` 实际值 `"disabled"` 不在方案定义的状态枚举内

**§5.3** 定义 `graph_status` 为 `pending | skipped | running | success | failed`。

**实际代码**：`backend/app/services/kb_service.py:224` 在 `feature_linearrag=false` 时写入 `graph_status="disabled"`——第六个状态值。

**影响**：前端按五值枚举渲染会出现 undefined 分支；迁移脚本未处理此值。

**建议**：统一为 `"skipped"`（feature flag 关闭 = 跳过图构建），或在方案枚举中补充 `disabled`。

---

### P1-6：`create_pending_kb_document` 与 `enqueue_library_ingest` 之间存在 `index_status` 状态竞态

**§8 步骤 4** 定义初始状态为 `index_status=queued`。

**实际流程**：
1. `upload_service.py:130` → 写入 `index_status='pending'`
2. `library.py:92-96` → 循环中逐个调 `enqueue_library_ingest`
3. `ingest_service.py:41-43` → UPDATE `pending → queued` 后 commit

中间存在 `pending` 状态窗口，前端轮询会拿到不一致的状态。

**建议**：`create_pending_kb_document` 直接写 `index_status='queued'`，或把 create + enqueue 合入同一事务。

---

### P1-7：`_fetch_upload_rows` 用 `uploaded_by` 做所有权校验且无 `lifecycle_status` 过滤

**实际代码**：`backend/app/api/v1/chat.py:122` 使用 `AND f.uploaded_by = %s`（legacy 字段），无 `lifecycle_status` 过滤。而 `_fetch_referenced_rows`（同文件 128-149 行）已用 `owner_user_id` + `lifecycle_status`。

**影响**：被软删除的文件在上传路径仍可被注入 prompt。

**建议**：`_fetch_upload_rows` 补充 `AND f.lifecycle_status = 'active'`，评估统一使用 `owner_user_id`。

---

## 中风险（P2）

### P2-1：§11.2/§11.3 对 NER 现状描述已过时，字典+router 已实现

方案描述"实际上更接近 rules-only"，但 `backend/app/retrieval/linearrag/medical_ner.py:1-4` 注释明确 `Priority: dictionary -> regex -> spaCy`。`drug_names.txt`、`disease_names.txt`、`drug_aliases.txt` 词典已存在。`drug_normalizer.py` 已实现 DRUG canonicalization。`query_router.py` 已实现关系意图词路由。

**建议**：§11.2-§11.4 标注已完成状态，Phase 5 仅需补充 SYMPTOM/LAB/PROCEDURE 词典和 jieba 分词。

---

### P2-2：§11.4 优化 E "建评测集" 已完成（110 条 NER gold + 30 条 router gold）

`backend/tests/fixtures/linearrag_eval/ner_gold.jsonl` 已存在。`backend/scripts/eval_linearrag_ner.py:69-70` 定义 `_EXPECTED_SAMPLE_COUNT = 110`、`_EXPECTED_ROUTER_SAMPLE_COUNT = 30`。测试套件已验证 DRUG recall >= 80%、DISEASE recall >= 70%。

**建议**：标注为"已实现"，Phase 5 聚焦补充标注和回归评测。

---

### P2-3：§12 路由条件的 `graph_status=success` 门控在代码中未实现

`query_router.py` 的 `should_use_linearrag()` 只接收 `query` 和 `query_entities`，不接收 `graph_status`。router 返回 True 时可能在空图上执行无效查询。

**建议**：Phase 5 明确哪层负责 `graph_status` 检查。

---

### P2-4：§14 迁移遗漏 `success_approx` 状态

`backend/app/parsing/docling_parser.py:412` 对 Office 文件回退路径产生 `parse_status='success_approx'`。迁移规则未覆盖此值。

**建议**：补充 `success_approx → parse_status=success, parse_sources_json=['approx']`。

---

### P2-5：§15 性能验收指标无自动化测量基础设施

"fast path 3 秒内"、"PDF ingest 30 秒内"、"检索延迟 500ms 内" 三个数值指标当前无自动化测试断言。

**建议**：补充测量方式说明，或降为"目标量级"参考值。

---

### P2-6：`reprocess` 不清理旧 trigraph 数据，Phase 5 图升级有重复累积风险

`library_file_service.py:363-368` 的 `reprocess_file()` 仅重置 `graph_status`，不清理 `trigraph_entities/trigraph_edges` 中已有数据。

**建议**：Phase 5 前确保 `trigraph_builder.build_trigraph_for_document()` 在重建前清理旧数据（幂等）。

---

### P2-7：5 层检索优先级当前只实现了 2 层

§9 的 5 层优先级（显式引用 → 新上传 → Skill 绑定 → 个人库 → 系统库），当前 `chat_tools.py` 只实现了显式引用 + 全部可读文档两层。第 3 层 Skill 绑定未实现（`tool_context` 无 `skill_id`）。

**建议**：方案中明确标注当前完成度和各层的目标 Phase。

---

### P2-8：`files` 表缺少 `display_name`、`mime_type`、`file_ext`、`last_used_at`、`archived_at`、`deleted_at`

方案 §5.1 列出但 `database_pg.py:39-56` 未落地。`library_file_service.py:220-237` 的 `patch_library_file` 已引用 `display_name`，运行时会报 SQL 错误。`soft_delete_file` 返回 `deleted_at` 但表中无此列。

**建议**：优先补齐 `display_name` 和 `deleted_at`（已有代码引用），其余评估是否本期需要。

---

### P2-9：`library_folders` 缺少 `path_key` 字段

方案 §5.2 定义但 `database_pg.py:433-446` 未落地。缺少此字段后面包屑导航需要 N+1 递归查询。

**建议**：评估本期是否需要，不需要则在方案中标注延后。

---

### P2-10：§6.3 `referenced_file_ids` 描述为"建议新增"，实际已存在

`backend/app/schemas/chat.py:19-24` 已定义 `referenced_file_ids`。`chat.py:344-345` 已在消费。RRF 权重方案写 0.40/0.50/0.10，实际代码 `pg_qdrant_stack.py:55-58` 为 0.55/0.35/0.10。

前端资料库入口仅在 `(admin)` 路由组，但方案 §7.1 要求"所有用户都能看到"。

**建议**：方案同步代码现状，更正数值，明确前端路由规划。

---

## 评审总结表

| # | 风险 | 问题 | 建议动作 |
|---|------|------|----------|
| P1-1 | 高 | MCP search_kb 隔离已修复，方案误描为"最大泄露点" | 标注已完成 |
| P1-2 | 高 | Chat search_knowledge_base 租户隔离已实现 | 标注已完成 |
| P1-3 | 高 | PG FTS require_searchable 默认 False，归档 chunks 可泄露 | 改默认值为 True |
| P1-4 | 高 | Qdrant payload 完全缺失租户/生命周期字段 | Phase 2 强制补齐 |
| P1-5 | 高 | graph_status='disabled' 不在方案枚举内 | 统一为 skipped 或补充枚举 |
| P1-6 | 高 | index_status pending→queued 竞态窗口 | 直接写 queued 或合并事务 |
| P1-7 | 高 | _fetch_upload_rows 无 lifecycle_status 过滤 | 补充过滤条件 |
| P2-1 | 中 | NER 现状描述过时，字典+router 已实现 | 标注已完成状态 |
| P2-2 | 中 | NER 评测集已存在（110+30 条） | 标注已实现 |
| P2-3 | 中 | graph_status 门控未在 router 代码实现 | Phase 5 明确职责层 |
| P2-4 | 中 | 迁移遗漏 success_approx 状态 | 补充迁移规则 |
| P2-5 | 中 | 性能验收指标无自动化测量 | 补充测量方式 |
| P2-6 | 中 | reprocess 不清理旧 trigraph，图升级有重复风险 | 确保幂等语义 |
| P2-7 | 中 | 5 层检索优先级只实现了 2 层 | 标注完成度和目标 Phase |
| P2-8 | 中 | files 表缺 5 个方案定义字段 | 优先补 display_name + deleted_at |
| P2-9 | 中 | library_folders 缺 path_key | 评估是否本期需要 |
| P2-10 | 中 | referenced_file_ids 等多处描述与代码不符 | 同步方案文档 |
