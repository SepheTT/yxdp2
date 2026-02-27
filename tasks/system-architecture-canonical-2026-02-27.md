# 药学点评系统架构事实基线（Canonical）

> 版本：v1.1
> 更新日期：2026-02-27
> 用途：后续评审与改造的唯一事实基线（Single Source of Truth）
> 替代文档：`tasks/system-architecture-analysis-2026-02-27.md`
> 配套评审记录：`tasks/system-architecture-review-notes-2026-02-27.md`

---

## 0. 结论先行（当前真实状态）

1. 主流程是 **16 节点 LangGraph**，包含 3 个阻断节点：`blocked_ingest`、`blocked_skills`、`blocked_kb`。
2. `GraphState` 当前是 **34 个字段**（`backend/app/graph/state.py`）。
3. 数据库是 **13 张业务主表 + 1 张检索表 retrieval_chunks（动态建表）**。
4. 主流程证据重排当前是 **hybrid 策略**（BGE reranker 优先 + LLM fallback），`RERANKER_ENABLED` 默认开启。
5. `guardrails.py` **已接入主流程**（`assess_findings_with_llm` 条件调用，`GUARDRAILS_ENABLED` 默认开启）；`citation_verify.py` 仍为 **已实现但未接主流程**。
6. `contextual_enrichment.py` **已下线删除**（commit `f64d43e`），配置字段已清理。
7. `extract_segment_facts` 调用数不是常量 1，而是 **N（按分段数）**。

---

## 1. 范围与口径

### 1.1 范围

- 本文仅描述“代码当前已实现并可验证”的架构事实。
- 允许记录“规划与实现差异”，但必须可被代码检索或仓内文档锚点验证。

### 1.2 口径

- `active`：已接入主流程并实际生效。
- `implemented_not_wired`：有代码实现，但未接入主流程。
- `broken_stale`：代码存在但当前不可运行或明显失效。
- `removed`：已下线删除，代码和配置已清理。

---

## 2. 运行时架构（事实）

### 2.1 主流程拓扑（16 节点，条件分支）

```text
ingest_case ─┬─ [blocked]  → blocked_ingest ──────────────────────────────────────┐
             └─ [continue] → parse_pdf → chunk_and_index → extract_patient_facts  │
                              → load_skill_version ─┬─ [blocked]  → blocked_skills ┤
                                                    └─ [continue] → run_skill_reasoning
                                                                     → retrieve_evidence ─┬─ [blocked]  → blocked_kb ┤
                                                                                          └─ [continue] → bind_evidence
                                                                                                           → assess_findings
                                                                                                           → postprocess_findings
                                                                                                           → aggregate_findings
                                                                                                           → generate_report
                                                                                                           → finalize ◄─────────┘
```

> 注：`finalize` 是同一节点，多入口汇聚（blocked_ingest / blocked_skills / blocked_kb / generate_report 四条路径均终止于此）。

代码锚点：`backend/app/graph/workflow.py` 中 `add_node(...)` + 3 处 `add_conditional_edges(...)`。

### 2.2 支持的点评类型（4）

- `stroke_medication_review`
- `pneumonia_medication_review`
- `ppi_medication_review`
- `antibiotic_medication_review`

### 2.3 LLM 调用拓扑（正确口径）

- `extract_segment_facts = N(segments)`
- `skill_reasoning = 分组数`（规则按 `MAX_RULES_PER_LLM_CALL=8` 拆分）
- `rerank_evidence = findings 数`（逐 finding）
- `assess_medication_finding = 有证据 findings 数`（逐 finding）
- `generate_report = 1`

注意：业务调用数不等于 HTTP 请求数；HTTP 请求数还需乘以重试系数 `LLM_RETRY_ATTEMPTS + 1`。

---

## 3. LLM 与检索栈（事实）

### 3.1 LLM

- 统一入口：`LLMClient.call_structured(...)`（`backend/app/llm/client.py`）。
- 模型配置：`LLM_MODEL_NAME`。
- 可选参数：`LLM_REASONING_SPLIT=true` 时附加 `extra_body.reasoning_split=true`。
- 重试策略：仅 `5xx`/连接错误/超时重试；`4xx` 直接失败。
- 开发测试开关：`LLM_MOCK_MODE=true`（用于 mock 响应路径）。

### 3.2 检索与重排

- 检索：`case + kb` 双路（FTS + 向量）融合（`retrieve_evidence.py`）。
- 主流程重排：hybrid 策略（`EVIDENCE_RERANK_STRATEGY=hybrid`），BGE cross-encoder 优先 + LLM fallback。
- BGE 模型（`BAAI/bge-reranker-v2-m3`），`RERANKER_ENABLED` 默认开启，含失败哨兵（首次加载失败后短路）。
- 3-strategy 路由：`_resolve_rerank_params` + `_select_hits_with_rerank`（`retrieve_evidence.py`）。

---

## 4. 数据模型（事实）

### 4.1 业务主表（13）

- `files`
- `skills`
- `skill_versions`
- `kb_documents`
- `kb_chunks`
- `skill_kb_bindings`
- `review_cases`
- `review_case_files`
- `review_runs`
- `findings`
- `evidence_links`
- `audit_runs`
- `sandbox_runs`

### 4.2 检索表（1）

- `retrieval_chunks`（在 `backend/app/retrieval/pg_fts.py` 中按 schema 动态创建）
- 关键字段：`chunk_id`, `run_id`, `source_scope`, `chunk_tsv`（`tsvector`）

---

## 5. 能力状态矩阵（含代码锚点）

| 能力 | 状态 | 代码锚点 | 说明 |
|---|---|---|---|
| 主点评工作流（16 节点） | `active` | `backend/app/graph/workflow.py:add_node(...)` | 主图已编排并执行 |
| LLM 结构化推理（skill_reasoning） | `active` | `backend/app/graph/workflow.py` + `backend/app/graph/nodes/run_skill_reasoning.py` | 已接入主链路 |
| Hybrid 证据 rerank（BGE 优先 + LLM fallback） | `active` | `backend/app/graph/nodes/retrieve_evidence.py:_resolve_rerank_params/_select_hits_with_rerank` | `RERANKER_ENABLED` 默认开启 |
| DomainProfile 跨域过滤 | `active` | `backend/app/graph/nodes/retrieve_evidence.py:_apply_domain_filter` | 对跨病种 KB 命中降权/过滤 |
| Coverage recovery | `active` | `backend/app/graph/nodes/run_skill_reasoning.py:_apply_coverage_recovery` | LLM 覆盖不足时补齐 |
| 本地安全守卫（assess） | `active` | `backend/app/graph/nodes/assess_findings_with_llm.py:_assess_locally/_merge_assessment` | 本地规则与 LLM 结果融合 |
| 4-bucket 聚合 + 跨桶冲突解决 | `active` | `backend/app/graph/nodes/aggregate_findings.py:aggregate_findings/_resolve_cross_bucket_conflicts` | `issue/needs_plan/insufficient/ok` |
| SSE 进度流（Memory/Redis） | `active` | `backend/app/graph/progress.py:get_backend/subscribe` + `workflow.py:make_node_wrapper` | 运行中事件流可用 |
| debug_override 三层授权 | `active` | `backend/app/api/v1/reviews.py:_authorize_debug_override` + `backend/app/services/review_service.py:_sanitize_debug_override_runtime` + `backend/app/graph/nodes/load_skill_version.py` | API/Service/Node 三层防护 |
| BGE reranker（独立模块） | `active` | `backend/app/retrieval/reranker.py` → `retrieve_evidence.py` hybrid 路由调用 | 含失败哨兵 |
| structured_reasoning 独立节点模块 | `implemented_not_wired` | `backend/app/graph/nodes/structured_reasoning.py` | 模块存在，但未作为 workflow 节点接入 |
| strategy_review 节点 | `implemented_not_wired` | `backend/app/graph/nodes/strategy_review.py` | 节点存在，未接主图 |
| gate_rules 节点 | `implemented_not_wired` | `backend/app/graph/nodes/gate_rules.py` | 节点存在，未接主图 |
| pre_retrieve_kb 节点 | `implemented_not_wired` | `backend/app/graph/nodes/pre_retrieve_kb.py` | 节点存在，未接主图 |
| Guardrails（LLM 输入/输出防护） | `active` | `backend/app/llm/guardrails.py` → `assess_findings_with_llm.py` 条件调用 | `GUARDRAILS_ENABLED` 默认开启 |
| 引用验证（citation_verify） | `implemented_not_wired` | `backend/app/llm/citation_verify.py` | 有实现；`backend/app` 无调用方 |
| Contextual Enrichment | `removed` | — | 已下线删除（commit `f64d43e`），配置字段已清理 |

备注：`assess_findings_with_llm.py` 内部存在 `_compose_structured_reasoning(...)` 在用；此处 `implemented_not_wired` 仅指独立模块 `structured_reasoning.py` 未作为节点接入主图。

---

## 6. 关键风险评审

### 6.1 P0

1. 文档漂移风险：事实文档与代码状态不一致会直接误导改造优先级。
2. 性能与成本风险：hybrid rerank 下 BGE 不可用时 fallback 到 LLM，随 finding 数线性放大；已加失败哨兵限制重复加载。

### 6.2 P1

1. 语义一致性风险：`finding_type` 历史枚举到新枚举的映射分散在多个节点。
2. 死代码腐蚀风险：未接入节点/模块持续存在，增加维护噪音。

### 6.3 P2

1. 可观测性口径不足：业务调用数与 HTTP 请求数（含重试）仍易混淆。

### 6.4 规划 vs 实现差异（事实）

1. `thinking_engine` — 规划于 `docs/METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`，代码中未实现。
2. `evidence_validator` — 规划于 `docs/METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`，代码中未实现。
3. Method API（`/methods/*`）— 规划于 `docs/API_MAPPING_SPEC.md` §7，代码中无对应路由。
4. 已编码但未接主图的节点至少有 3 个：`strategy_review`、`gate_rules`、`pre_retrieve_kb`。
5. `finding_type` 发生过历史枚举迁移：`reasonable/unreasonable/to_verify/insufficient_info` 与 `ok/issue/needs_plan/insufficient` 共存，需统一口径。

---

## 7. 建议与执行计划

### Phase A（立即，文档治理）

1. 旧文档只保留为历史记录，不再作为事实引用。
2. 后续讨论统一引用本文件；评审讨论统一写入 review-notes。
3. 文档更新前必须执行 §8 事实校验清单。

### Phase B（短期，架构风险收敛）

1. ✅ rerank 路由已改为”BGE reranker 优先 + LLM fallback”（`RERANKER_ENABLED` 默认开启，含失败哨兵）。
2. ✅ Guardrails 已接入主链路（`GUARDRAILS_ENABLED` 默认开启）。
3. ✅ `contextual_enrichment.py` 已下线删除，配置字段已清理。

### Phase C（中期，语义与可观测性）

1. 统一 finding_type 映射定义，收敛为单一来源。
2. 增加 run 级观测字段：
   - `llm_business_calls_by_task`
   - `llm_http_requests_total`
   - `llm_retries_total`
   - `latency_p50/p90_by_task`

### Phase D（持续，防再漂移）

1. 将“节点数、字段数、表数、主链路 rerank 方式”做成 CI 校验脚本。
2. PR 模板加入“架构事实影响”检查项。

---

## 8. 事实校验清单（每次更新本文件前必跑）

1. `GraphState` 字段数是否仍为 34。
2. `workflow.py` `add_node` 数是否仍为 16。
3. 主流程 rerank 是否仍为 hybrid 策略（BGE 优先 + LLM fallback），`RERANKER_ENABLED` 是否默认开启。
4. `guardrails.py` 是否仍由 `assess_findings_with_llm` 条件调用，`GUARDRAILS_ENABLED` 是否默认开启。
5. `citation_verify.py` 是否已被主流程实际调用。
6. `contextual_enrichment.py` 是否已下线且 `rg contextual_enrichment backend/app/` 无业务引用。
7. 业务主表是否仍为 13 张，检索表是否仍由 `pg_fts.py` 管理。

---

## 9. 文档治理规则

1. Canonical 仅记录“可验证事实”，不写评分、主观结论、争论过程。
2. 评审建议与讨论过程必须写入 `tasks/system-architecture-review-notes-2026-02-27.md`。
3. 附录或评论不得覆盖正文事实；若冲突，以“代码核验 + 正文修订”为准。
4. 更新流程固定为：代码核验 → 更新 canonical → 在 review-notes 记录变更理由。
5. 如代码发生变化，先改 canonical，再进入方案讨论。
