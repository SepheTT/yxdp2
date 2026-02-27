# 药学点评系统 — 业务流程 · 技术架构 · 规划 vs 实现 全景分析

> 生成日期：2026-02-27 | 基于代码 commit `069ab03` + 未提交改动
>
> ⚠️ 本文档已被 `tasks/system-architecture-canonical-2026-02-27.md` 取代。后续评审与开发请以新文档为准。

---

## 一、业务流程与数据流

### 1.1 端到端流程总览

```
用户浏览器
  │ 上传 PDF
  ▼
POST /files → files 表 → file_ids
  │
  ▼
POST /reviews → CreateReviewRequest
  ├─ 校验 (review_types ∈ 4种, file_ids 存在, skill_ids 已发布, KB 已绑定)
  ├─ 写入 review_cases + review_case_files + review_runs (status=queued)
  ├─ push SSE "queued" 事件
  └─ 启动后台线程 → _run_in_thread
       │
       ▼
    GraphState 初始化 → ReviewWorkflow.run(state)
       │
  ┌────┴────┐
  │ingest   │ 校验 files + review_types → blocked?
  └────┬────┘
       │
  ┌────┴────┐
  │parse_pdf│ files → parsed_text + parsed_pages (pymupdf/MinerU)
  └────┬────┘
       │
  ┌────┴──────────┐
  │chunk_and_index│ parsed_pages → chunks [{chunk_id, text, page_no}]
  └────┬──────────┘   索引到 PG FTS + Qdrant
       │
  ┌────┴────────────────┐
  │extract_patient_facts│ LLM Map-Reduce + 正则 → patient_facts
  └────┬────────────────┘   (诊断/用药/检验/病程/临床信号)
       │
  ┌────┴─────────────┐
  │load_skill_version│ DB → skill_dsl_bundle + domain_profile_bundle
  └────┬─────────────┘   (含 normalize_rules 标准化) → blocked?
       │
  ┌────┴──────────────┐
  │run_skill_reasoning│ skill_dsl + patient_facts → findings[]
  └────┬──────────────┘   LLM 按规则组并行推理 (MAX_RULES_PER_CALL=8)
       │                  失败 fallback → rule_engine.run_rules()
       │                  coverage recovery 补齐
       │
  ┌────┴────────────┐
  │retrieve_evidence│ 对每个 finding 并行混合检索
  └────┬────────────┘   case BM25+向量 + kb BM25+向量 → RRF → LLM rerank
       │                → _evidence_candidates (最多8条)
       │                → blocked? (KB 未就绪时)
       │
  ┌────┴────────────┐
  │bind_evidence    │ _evidence_candidates → evidence[]
  └────┬────────────┘   无证据 → 降级 insufficient / blocked
       │                无 KB → finding.blocked=True
       │
  ┌────┴──────────────────┐
  │assess_findings_with_llm│ LLM 逐条评估 + 本地安全守卫 merge
  └────┬──────────────────┘   → 更新 finding_type/risk_level/reasoning_path
       │
  ┌────┴───────────────┐
  │postprocess_findings│ label 归一化 + 模板检测降级 + 结构验证 + DROP
  └────┬───────────────┘
       │
  ┌────┴──────────────┐
  │aggregate_findings │ dedupe_key 去重 → 4-bucket 分桶
  └────┬──────────────┘   高风险门控 + 跨桶冲突解决 + 硬上限
       │
  ┌────┴──────────────┐
  │generate_report    │ LLM 摘要 + 风险钳位 (max of llm_risk, max_finding_risk)
  └────┬──────────────┘
       │
  ┌────┴──────┐
  │ finalize  │ → findings 表 + evidence_links 表
  └────┬──────┘   → audit_runs 表
       │          → review_runs 表 (status=success/failed/blocked)
       ▼
    push_complete SSE → 前端跳转 /reviews/{runId}
```

### 1.2 支持的 4 种点评类型

| 枚举值 | 含义 |
|--------|------|
| `stroke_medication_review` | 脑卒中用药点评 |
| `pneumonia_medication_review` | 肺炎用药点评 |
| `ppi_medication_review` | PPI 用药点评 |
| `antibiotic_medication_review` | 抗菌药用药点评 |

### 1.3 核心数据结构

**GraphState**（52 个可选字段，TypedDict）：

| 分组 | 关键字段 |
|------|---------|
| 身份 | `run_id`, `case_id`, `review_types`, `runtime_options`, `patient_context` |
| 文档 | `parsed_text`, `parsed_pages`, `chunks` |
| 临床事实 | `patient_facts` (含 document_profile, clinical_flags), `clinical_decision_facts` |
| Skill/规则 | `skill_dsl_bundle`, `skill_meta_bundle`, `domain_profile_bundle`, `gated_rules` |
| 推理结果 | `findings[]` (finding_type, risk_level, evidence_queries, trigger_conditions) |
| 聚合 | `report_sections` {issue, needs_plan, insufficient, ok}, `aggregated_findings` |
| 报告 | `report` {final_outcome, overall_summary, overall_risk_level} |
| 流程控制 | `status`, `final_outcome`, `flags` {blocked, insufficient_info}, `errors`, `warnings` |
| 审计 | `retrieval_trace`, `llm_events`, `aggregator_version` |

**单个 Finding 结构**:
```
finding_id, review_type, finding_type (issue/needs_plan/ok/insufficient),
risk_level (high/medium/low), rule_id, checkpoint, reasoning_path,
recommendation, evidence_queries[], confidence_score,
trigger_conditions {rule_id, title, dedupe_key, target_medications[], evidence_spans[]}
evidence[] → {evidence_id, doc_title, doc_version, page_no, quote_text, retrieval_score, source_scope}
```

### 1.4 条件路由与阻断机制

| 检查点 | 条件 | 结果 |
|--------|------|------|
| ingest_case | 无文件/不支持的 review_type | → blocked_ingest → finalize |
| load_skill_version | 无已发布 Skill / 0条可执行规则 | → blocked_skills → finalize |
| retrieve_evidence | KB 就绪预检失败 (严格模式) | → blocked_kb → finalize |
| bind_evidence | finding 无 KB 证据 (严格模式) | → `finding.blocked=True` |
| aggregate_findings | issue/high 无双源证据 | → 降级为 needs_plan/medium |
| generate_report | `flags.blocked=True` | → `overall_risk_level="high"` |

### 1.5 LLM 调用拓扑（单次点评）

| 节点 | 调用数 | 说明 |
|------|--------|------|
| extract_segment_facts | 1 | Map-Reduce (文本拆段) |
| skill_reasoning | ~6 | 按规则组拆分 (MAX_RULES_PER_CALL=8) |
| rerank_evidence | ~18 | 按 finding 逐条 |
| assess_medication_finding | ~18 | 按 finding 逐条 |
| generate_report | 1 | |
| **合计** | **~44** | 每次可能内部重试 (默认最多 LLM_RETRY_ATTEMPTS+1=3 次) |

---

## 二、技术模块与架构

### 2.1 系统分层

```
┌─────────────────────────────────────────────────────────────┐
│                    Frontend (Next.js 14.2)                   │
│  (reviewer) reviews/new, reviews/[runId]                     │
│  (admin) skills, kb, sandbox, releases, audits               │
└───────────────────────┬─────────────────────────────────────┘
                        │ REST + SSE
┌───────────────────────┴─────────────────────────────────────┐
│                    API Layer (FastAPI)                        │
│  api/v1/ reviews.py, skills.py, kb.py, files.py, sandbox.py │
│  schemas/ reviews.py, skills.py, common.py                   │
└───────────────────────┬─────────────────────────────────────┘
                        │
┌───────────────────────┴─────────────────────────────────────┐
│                 Service Layer                                │
│  review_service.py (编排) ← skill_service.py, kb_service.py │
└───────────────────────┬─────────────────────────────────────┘
                        │
┌───────────────────────┴─────────────────────────────────────┐
│              LangGraph Workflow Engine                        │
│  workflow.py → 14 个节点 (graph/nodes/)                      │
│  state.py (GraphState), routers.py, domain_profile.py        │
│  id_utils.py (finding_id 合约)                               │
└──────┬──────────────┬────────────────┬──────────────────────┘
       │              │                │
┌──────┴──────┐ ┌─────┴──────┐ ┌──────┴──────────┐
│ LLM Layer   │ │ Retrieval  │ │ Skills Runtime  │
│ client.py   │ │ Stack      │ │ compiler.py     │
│ integration │ │ pg_fts.py  │ │ rule_engine.py  │
│ prompts/    │ │ qdrant.py  │ │ validator.py    │
│ guardrails  │ │ reranker   │ │                 │
│ embedding   │ │ hybrid.py  │ │                 │
└──────┬──────┘ └─────┬──────┘ └─────────────────┘
       │              │
┌──────┴──────────────┴───────────────────────────────────────┐
│                Infrastructure Layer                          │
│  PostgreSQL 16 (psycopg v3 + SQLAlchemy Core)               │
│  Qdrant v1.11 (向量检索)                                     │
│  Redis 7 + arq (异步任务队列)                                │
│  本地文件存储 (StorageBackend 抽象)                           │
└─────────────────────────────────────────────────────────────┘
```

### 2.2 LLM 集成层

**核心**: `LLMClient.call_structured(task_name, context, output_model)` — 唯一对外接口

**三层降级**: 远程 LLM → remote_fallback (mock) → schema_fallback (model_construct)

**特性**:
- 重试: 指数退避 (默认 2 次, backoff=1.2s, 上限 4s)，仅 5xx + 超时
- 超时: 全局 `LLM_TIMEOUT_SECONDS=90s`，连接超时 10s
- 每任务 max_tokens: extract=1200, reasoning=2500, report=1200, rerank=600
- `LLM_REASONING_SPLIT`: 附 `extra_body.reasoning_split`, 正则移除 `<think>` 块
- 连接池: httpx `max_connections=8, max_keepalive=4`
- Prompt 三层体系: `system/base.md` → `tasks/{task}.md` → `templates/json_output.md`

**7 个结构化输出 Schema** (Pydantic v2):
`ExtractPatientFactsResult`, `ExtractSegmentFactsResult`, `EvidenceRerankResult`,
`ReportGenerationResult`, `FindingAssessmentResult`, `SkillCompileResult`, `SkillReasoningResult`

**4 层 Guardrails**: scope_guard → dangerous_language → confidence_guard → format_guard

### 2.3 检索栈

```
Query → BM25 (PG FTS, tsvector + GIN) ──┐
     → Qdrant 向量 (cosine, HNSW)  ────┤→ RRF Merge → [BGE Reranker] → Top-K
                                         │   (0.55 lexical + 0.35 semantic + 0.10 rrf)
```

- **BM25**: 拉丁词 + CJK 单字 + CJK bigrams，ts_rank_cd
- **向量**: qwen3-embedding (1024 维)，降级到 SHA256 伪向量
- **Reranker**: `BAAI/bge-reranker-v2-m3`，FP16，`RERANKER_ENABLED=false` 默认关闭
- **KB 索引**: PG FTS + Qdrant 双写
- **语义分块**: embedding cosine 相似度断句 (threshold=0.5)
- **上下文增强**: Anthropic "Contextual Retrieval" 技术，LLM 生成 1-2 句前缀

### 2.4 技能/方法体系

**Markdown 导入管线**:
```
Markdown → _extract_markdown_title → _detect_review_type → _extract_rules_from_markdown
→ compile_version (LLM) → _protect_import_semantics → validate_compiled_skill
→ _create_auto_sandbox_run → publish_version
```

**规则引擎** (`rule_engine.py`, 726 行): 硬编码药物评估，双轨执行 (Skill DSL 规则 + 药物逐条评估 fallback)

**Validator**: decision_rule_count 下限 (stroke≥8, pneumonia≥5, global≥3), placeholder 比例 >30% → error, merge_coverage <0.70 → error

### 2.5 数据持久化

**12 张表** (SQLAlchemy Core):

| 表 | 用途 |
|----|------|
| `files` | 上传文件元数据 |
| `skills` + `skill_versions` | 技能主表 + 版本 (存 compiled_dsl_json) |
| `kb_documents` + `kb_chunks` | 知识库文档 + 分块 |
| `skill_kb_bindings` | Skill-KB 多对多绑定 |
| `review_cases` + `review_case_files` | 病例 + 病例-文件关联 |
| `review_runs` | 运行记录 (status, findings_json, risk_level, duration_ms) |
| `findings` + `evidence_links` | 结论 + 证据引用 |
| `audit_runs` | 审计记录 (model, trace, hash) |
| `sandbox_runs` | 沙箱测试 |

### 2.6 前端

**路由**:
- `(reviewer)/`: reviews/new (创建), reviews (列表), reviews/[runId] (详情+报告), reviews/batch
- `(admin)/`: skills, kb, sandbox, releases, audits

**SSE 进度**: `MemoryProgressBackend` (单进程) / `RedisProgressBackend` (跨进程, pub/sub + list + hash, TTL 600s)

---

## 三、规划 vs 实现差异分析

### 3.1 架构级偏差（严重）

#### ❌ Method Distillation 完全未落地

这是 `00_READ_FIRST_FOR_CODER_CLAUDE.md` 标记为最高优先级的架构升级，但：

| 规划项 | 状态 |
|--------|------|
| `load_method_bundle` 节点 | 未实现，仍用 `load_skill_version` |
| `thinking_engine` 节点 (不查库纯推理) | 未实现，无对应代码 |
| `evidence_validator` 节点 (逐断言验证) | 未实现，验证分散在 retrieve+bind |
| 审计字段 `method_version` | 未实现 |
| 审计字段 `method_source_doc_id` | 未实现 |
| 审计字段 `method_compile_hash` | 未实现 |
| Method API (`/methods/*`) | 未实现 |
| Method Studio 前端页面 | 未实现 |
| "双轨执行" (Thinking + Evidence 分离) | 未实现 |

**影响**: 系统仍在 Skill 模式运行，Method Distillation 的"三层认知模型"（Thinking/Execution/Evidence Layer）完全停留在文档阶段。

#### ❌ 已编码但未接入的图节点

| 节点 | 文件存在 | workflow.py 接入 | CLAUDE.md 流程图 |
|------|---------|-----------------|-----------------|
| `strategy_review` | ✅ | ❌ | ✅ (含循环回 run_skill_reasoning) |
| `gate_rules` | ✅ | ❌ | ✅ |
| `pre_retrieve_kb` | ✅ | ❌ | ✅ |
| `structured_reasoning` | ✅ | ❌ | ❌ |

**影响**: `CLAUDE.md` 描述的流程图与实际运行图不一致。strategy_review 的多轮精炼循环、gate_rules 的规则预筛选、pre_retrieve_kb 的 KB 预检索均未生效。

#### ❌ Finding type 静默迁移

| 文档规划 | 实际实现 | 映射 |
|---------|---------|------|
| `reasonable` | `ok` | ✅ generate_report.py 有映射 |
| `unreasonable` | `issue` | ✅ |
| `to_verify` | `needs_plan` | ✅ |
| `insufficient_info` | `insufficient` | ✅ |

文档 (`LLM_INTEGRATION_SPEC.md`) 仍使用旧命名，`CLAUDE.md` 也未更新。代码中两套命名共存（LLM schema 允许两套值，postprocess 做归一化）。

### 3.2 模块级偏差（中等）

| 项目 | 规划 | 实际 | 类型 |
|------|------|------|------|
| `audit_persist` 是独立节点 | NODE_SPEC 定义 | 嵌入 finalize 闭包 | 不一致 |
| GraphState 深度嵌套 | NODE_SPEC 定义 `input.case_id`, `artifacts.rule_hits` | 扁平 TypedDict (`case_id`, `findings`) | 不一致 |
| `tenant_id` 多租户 | NODE_SPEC 有 | 无 | 规划有未实现 |
| `trace_id` 请求追踪 | NODE_SPEC 有 | 无 | 规划有未实现 |
| per-node `control` (retry/timeout) | NODE_SPEC 有 | 无 | 规划有未实现 |
| Reranker 使用方式 | BGE cross-encoder | LLM rerank (`llm_rerank_evidence`) | 不一致 |
| 检索参数 | top_k=5~30, min_score=0.35~0.72 | top_k=40, 无 min_score | 不一致 |
| Alembic 迁移 | 配置存在 | 实际用 `init_pg_tables()` 直接建表 | 不一致 |
| `repositories/` 仓储层 | 目录存在 | 空目录，DB 操作在 service 层 | 规划有未实现 |
| `models/` ORM 层 | 目录存在 | 空目录，用 SQLAlchemy Core | 规划有未实现 |
| `core/security.py` | PROJECT_STRUCTURE | 不存在 | 规划有未实现 |
| `core/logging.py` | PROJECT_STRUCTURE | 用标准 logging | 规划有未实现 |
| `skills_runtime/dsl_models.py` | PROJECT_STRUCTURE | 不存在 | 规划有未实现 |
| 前端 Ant Design | 规划 | 自定义 CSS (globals.css 26KB) | 不一致 |
| Rule-doc API (`/rule-docs/*`) | API_MAPPING_SPEC | 不存在 | 规划有未实现 |
| Langfuse 可观测性 | config.py 有配置 | 无实际集成调用 | 规划有未实现 |
| Ragas 评估 | PHASE1_PHASE2_MASTER_PLAN | 无代码 | 规划有未实现 |
| PII 脱敏 | NODE_SPEC | 无代码 | 规划有未实现 |
| integration + e2e 测试 | PROJECT_STRUCTURE | 目录不存在 | 规划有未实现 |

### 3.3 实现超出规划的增强（正面）

| 实现 | 文件 | 说明 |
|------|------|------|
| DomainProfile 跨域过滤 | `domain_profile.py` | 按 review_type 定义领域边界，跨域 KB 命中降权 |
| 4-bucket 聚合 + 跨桶冲突解决 | `aggregate_findings.py` | issue/needs_plan/insufficient/ok 分桶，同药物跨桶去重 |
| 高风险双源门控 | `aggregate_findings.py` | issue/high 必须 case+kb 双源证据 |
| SSE 进度流 + Redis pub/sub | `progress.py` | 实时 12 节点进度推送 |
| 批量点评 | `reviews.py` POST /batch | 最多 20 个并发 |
| LLM → rule_engine 双轨策略 | `run_skill_reasoning.py` | LLM 失败自动 fallback 到硬编码引擎 |
| Coverage recovery | `run_skill_reasoning.py` | LLM 产出不足时 rule_engine 补齐 |
| 药物别名归一化 | `retrieve_evidence.py`, `bind_evidence.py` | MEDICATION_ALIASES 21 组映射 |
| 并行 per-finding 检索 | `retrieve_evidence.py` | ThreadPoolExecutor 并行检索 |
| debug_override 3 层授权 | API/service/node 各层校验 | token + actor + authorized 三级防护 |
| 本地安全守卫 (assess) | `assess_findings_with_llm.py` | 过敏/出血/禁忌等硬编码检查，与 LLM 结果 merge |
| migration_gate CLI | `migration_gate.py` | 发布前自动化质量门禁 |
| 上下文增强 (Contextual Retrieval) | `contextual_enrichment.py` | Anthropic 技术，LLM 生成 chunk 前缀 |
| 语义分块 | `semantic_chunker.py` | embedding 相似度断句 |
| 引用验证 | `citation_verify.py` | 检查 LLM 引用是否在源文档中 |
| MinerU PDF 解析 | `parse_pdf_mineru.py` | 可选的高级 PDF 解析器 |

### 3.4 前端页面对比

| 页面 | 规划 | 实现 |
|------|------|------|
| 用户 Dashboard | ✅ | ❌ |
| 新建点评 | ✅ | ✅ |
| 点评列表 | ✅ | ✅ |
| 点评详情 | ✅ | ✅ |
| 报告中心 | ✅ | ❌ |
| 待复核 | ✅ | ❌ |
| 管理 Dashboard | ✅ | ❌ |
| Skill 列表+编辑 | ✅ | ✅ |
| KB 管理 | ✅ | ✅ |
| 沙箱 | ✅ | ✅ |
| 发布中心 | ✅ | ✅ |
| 审计 | ✅ | ✅ |
| 系统设置 | ✅ | ❌ |
| 批量点评 | ❌ | ✅ (超出规划) |
| Document-first 页面 (M1/M2/M3) | ✅ | ❌ |
| Method Studio 页面 | ✅ | ❌ |

---

## 四、核心设计模式

1. **证据约束不变量**: 非 insufficient 结论无证据 → blocked，在 bind_evidence 和 aggregate_findings 强制
2. **三层降级**: 每个外部依赖 (LLM/Embedding/Qdrant/Reranker) 都有降级路径
3. **双写索引**: KB 同时写入 PG FTS + Qdrant，检索时双路 + RRF 融合
4. **闭包注入 conn**: 需要 DB 的节点通过闭包获取连接，避免全局状态
5. **TypedDict 状态传递**: LangGraph 节点共享 GraphState，无序列化
6. **进度回调**: 每个节点 wrapped with ProgressCallback → SSE
7. **Markdown 导入全链路**: 解析 → 提取 → 编译 → 语义保护 → 验证 → 沙箱 → 发布

---

## 五、一句话总评

系统的**核心点评管线**（从 PDF 到报告的 14 节点工作流）已完整可用，且有多项超出规划的工程增强（双轨推理、跨域过滤、双源门控等）。但**Method Distillation 架构**作为最高优先级升级方向完全未落地，3 个已编码节点未接入图，文档体系与代码实现存在显著漂移（finding type 重命名、GraphState 扁平化、检索参数差异等），需要一次系统性的文档对齐。

---

## 六、Codex 严格复评（补充与更新）

> 复评日期：2026-02-27（基于当前工作区代码）

### 6.1 严格问题清单（按严重度）

#### P0（会导致架构判断失真 / 直接误导实施）

1. **Guardrails 被描述为“已生效”，但当前主流程并未调用。**
   - 文档位置：第 211 行 `4 层 Guardrails`。
   - 实际代码：`app/llm/guardrails.py` 仅定义函数；全仓库无业务调用点（仅模块内示例字符串命中）。
   - 风险：团队会误以为已有 LLM 输出安全网，实际线上并无该防线。

2. **检索架构图把 BGE Reranker 画成主链路，但当前主链路实际是 LLM rerank。**
   - 文档位置：第 217 行（`RRF Merge → [BGE Reranker] → Top-K`）。
   - 实际代码：
     - 主流程 `retrieve_evidence` 调用 `llm_rerank_evidence`（`app/graph/nodes/retrieve_evidence.py:576`）。
     - `llm_rerank_evidence` 走 `LLMClient.call_structured`，使用 `LLM_MODEL_NAME`（`app/llm/client.py:179`）。
     - BGE cross-encoder 仅在 `pre_retrieve_kb.py` 中调用（`app/graph/nodes/pre_retrieve_kb.py:122`），且该节点未接入主 workflow（`app/graph/workflow.py:138-153`/`177-188`）。
   - 风险：性能评估、容量规划、成本估算全部偏差。

3. **“上下文增强（Contextual Retrieval）”被列为能力项，但当前是未接入且代码不可用状态。**
   - 文档位置：第 226 行、第 351 行。
   - 实际代码：
     - 模块未被任何主流程调用。
     - `contextual_enrichment.py` 内部引用 `from app.llm.client import call_llm`，但当前 `app/llm/client.py` 中不存在 `call_llm` 函数（见 `app/retrieval/contextual_enrichment.py:99,129`）。
   - 风险：一旦接入将直接运行时失败；文档把“原型/废弃代码”误写成“可用能力”。

4. **finding_type 语义映射存在关键不一致，文档未指出。**
   - 实际代码冲突：
     - `postprocess`：`to_verify -> insufficient`（`app/graph/nodes/finding_postprocess.py:72`）。
     - `generate_report`：`to_verify -> needs_plan`（`app/graph/nodes/generate_report.py:23`）。
   - 风险：同一 finding 在不同节点被解释为不同业务语义，影响报告统计、前端展示和质量评估。

#### P1（事实误差/口径不准，影响沟通与决策）

5. **GraphState 字段数错误。**
   - 文档位置：第 99 行写为“52 个可选字段”。
   - 实际代码：`GraphState` 当前为 34 个字段（`app/graph/state.py`）。

6. **工作流节点数口径错误。**
   - 文档位置：第 170 行写“14 个节点”。
   - 实际代码：`workflow.py` 当前 `add_node` 为 16 个（含 `blocked_ingest`、`blocked_skills`、`blocked_kb`）。

7. **数据表数量描述不准。**
   - 文档位置：第 243 行写“12 张表”。
   - 实际代码：
     - `database_pg.py` 中 SQLAlchemy Core 定义 13 张业务表（含 `sandbox_runs`）。
     - 另有检索表 `retrieval_chunks` 在 `pg_fts.py` 动态建表。

8. **LLM 调用拓扑表把 `extract_segment_facts` 固定写成 1 次，口径不稳。**
   - 文档位置：第 137 行。
   - 实际代码：按 `segments` 数量并行调用，理论是 `N` 次（`app/graph/nodes/extract_patient_facts.py:538-575`）。
   - 建议写法：`extract_segment_facts = 文本分段数 N`；`44` 应标注为“某次样本实测”。

### 6.2 复评后的“当前真实架构快照”（修正版）

1. **主链路 rerank 现状**：`retrieve_evidence` 中对每条 finding 调 LLM 做 rerank；不是 BGE reranker 主导。
2. **专用 reranker 现状**：BGE 模块存在，但仅在未接入节点 `pre_retrieve_kb` 使用，且默认 `RERANKER_ENABLED=false`。
3. **Guardrails 现状**：有 guardrails 模块，但未接到生产推理链路。
4. **Contextual Enrichment 现状**：未接入主流程，且引用了不存在的 `call_llm`，当前不可用。
5. **LLM 次数口径**：应区分“业务调用次数”与“HTTP 实际请求次数（含重试）”。

### 6.3 对原分析的补充建议（建议直接纳入文档正文）

1. 在“技术架构图”新增一行：`主流程 rerank = LLM，BGE reranker = 未接入实验路径`。
2. 在“LLM 调用拓扑”新增口径注释：
   - `业务调用数` 与 `底层 HTTP 请求数` 分开统计。
   - `extract_segment_facts` 为 `N(segments)` 而非常量。
3. 在“风险清单”新增一节“代码腐蚀风险”：
   - 未接入节点长期漂移（`strategy_review/gate_rules/pre_retrieve_kb`）。
   - 未调用模块被误当作已上线能力（guardrails/contextual_enrichment）。
4. 在“术语对齐”新增强约束：
   - 全链路统一 finding_type 语义映射表（禁止多处定义不一致）。
5. 在“数据库章节”改为：
   - `13 张业务主表 + 1 张检索表(retrieval_chunks)`，并注明后一张由检索栈初始化。

### 6.4 建议的下一步执行清单（文档与代码分离）

#### 文档侧（先做）
1. 修正节点数、字段数、表数、rerank 主路径描述。
2. 将“已实现能力”与“存在代码但未接入能力”分栏，避免误导。
3. 为 LLM 调用量添加“样本上下文”（案例、规则数、finding 数、重试参数）。

#### 代码侧（并行推进）
1. 把 rerank 改为“BGE/专用 reranker 优先，LLM rerank 兜底”。
2. 明确接入或删除 guardrails（至少接到 `assess_findings_with_llm` 后处理）。
3. 修复或下线 `contextual_enrichment.py`（当前 `call_llm` 不存在）。
4. 统一 finding_type 映射源，消除 `to_verify` 在不同节点的语义冲突。

---

## 七、文档修订执行方案（写给 Claude 的可执行版本）

### 7.1 目标
将本文件从“发现问题 + 追加纠偏”改为“单一事实源（Single Source of Truth）”，消除正文与复评结论并存冲突。

### 7.2 修订原则
1. 禁止“前文旧口径 + 后文新口径”同时存在；发现冲突必须以前文回填修正为准。
2. 所有关键数字必须来自代码可验证口径，不使用估计值覆盖事实值。
3. 能力声明必须带状态：`active`、`implemented_not_wired`、`broken_stale`。
4. 总评只能引用已修正后的正文事实，不允许再引用旧数字。

### 7.3 必改项（逐条替换）
1. `GraphState（52 个可选字段）` 改为 `GraphState（34 个可选字段）`。
2. `workflow.py → 14 个节点` 改为 `workflow.py → 16 个节点（含 3 个 blocked 节点）`。
3. `12 张表` 改为 `13 张业务主表 + retrieval_chunks（检索表）`。
4. `extract_segment_facts = 1` 改为 `extract_segment_facts = N（按文本分段数）`，并在后面标注“44 为某次样本实测”。
5. 检索图中的 `RRF Merge → [BGE Reranker] → Top-K` 改为主链路真实口径：`RRF Merge → LLM rerank（当前）`，并标注 BGE 为“未接入主 workflow 的实验路径”。
6. `4 层 Guardrails` 从“已生效能力”改为“模块存在但未接入主流程（当前 inactive）”。
7. `上下文增强` 从“实现增强”改为“未接入且当前实现不可用（broken_stale）”。
8. finding_type 章节必须加入冲突说明：`to_verify` 在 `postprocess` 与 `generate_report` 映射不一致，属待修复问题。
9. 第五部分“一句话总评”中的 `14 节点工作流` 必须同步改为新口径，避免自相矛盾。

### 7.4 结构性改造（建议按顺序执行）
1. 在文档最前面新增“事实基线块”，集中放置：节点数、字段数、表数、主链路 rerank 方式、Guardrails 状态、Contextual Enrichment 状态。
2. 用“能力状态表”重写第 2 章和第 3.3 章：每项能力都标注 `active/implemented_not_wired/broken_stale`。
3. 把第 6 章中的关键纠偏结论回填到第 1-5 章后，再保留第 6 章作为“审计记录”，避免重复陈述。
4. 第 1.5 调用拓扑改成“两层口径”：
   - 业务调用数（按 task）
   - HTTP 请求数（含重试）

### 7.5 验收清单（改完自检）
1. 全文搜索 `52 个可选字段`、`14 个节点`、`12 张表`，应全部清零或改为新口径。
2. 全文不得同时出现“BGE 是主链路”和“LLM 是主链路”两种表述。
3. 全文不得同时出现“Guardrails 已生效”和“Guardrails 未接入”两种表述。
4. 全文不得同时出现“Contextual Enrichment 已实现可用”和“不可用”两种表述。
5. 总评段数字与前文事实基线逐项一致。

### 7.6 代码改造建议（与文档并行，不互相阻塞）
1. 先做 rerank 路由切换：专用 reranker 优先，LLM rerank 兜底。
2. 接入或下线 guardrails，避免”死模块”继续误导文档。
3. 修复 `contextual_enrichment.py` 的 `call_llm` 断链问题，或明确废弃。
4. 收敛 finding_type 映射来源，消除 `to_verify` 语义分裂。

---

## 八、Claude 对 Codex §6 + §7 的逐条代码验证与最终修正计划

> 审核日期：2026-02-27 | 审核方：Claude（基于 `grep`/`read` 逐行代码验证）

### 8.1 Codex §6 复评验证结论

| 编号 | Codex 判定 | Claude 代码验证结果 | 最终判定 |
|------|-----------|-------------------|---------|
| P0-1 Guardrails 未接入 | P0 | ✅ 属实。`grep` 确认 `apply_output_guardrails` 仅出现在 `guardrails.py` 模块自身（docstring 示例），全仓库无业务调用点。 | **P0 — 确认** |
| P0-2 检索图 rerank 画错 | P0 | ✅ 属实。`retrieve_evidence.py` L576 调用 `llm_rerank_evidence`（走 LLM），BGE 仅在未接入的 `pre_retrieve_kb` 使用。 | **P0 — 确认** |
| P0-3 Contextual Enrichment 不可用 | P0 | ✅ 属实。`contextual_enrichment.py` L99/L129 引用 `from app.llm.client import call_llm`，但 `client.py` 中无此函数（仅有 `LLMClient.call_structured`）。模块完全不可用。 | **P0 — 确认** |
| P0-4 to_verify 映射冲突 | P0 | ⚠️ 部分属实。`postprocess` (L72: `to_verify→insufficient`) 在 `generate_report` (L23: `to_verify→needs_plan`) **之前**串行执行。到 generate_report 时理论上已无 `to_verify`，generate_report 的映射是防御性兜底。**不会导致运行时语义冲突**，但映射定义不一致是代码卫生问题。 | **降为 P1** |
| P1-5 GraphState 字段数 | 52→34 | ⚠️ **Codex 也数错**。`state.py` L15-L51 逐行计数为 **37 个字段**（不是 Codex 说的 34，也不是 Claude 原文的 52）。 | 改为 **37** |
| P1-6 节点数 | 14→16 | ✅ 属实。`workflow.py` 中 `add_node` 共 16 次（含 `blocked_ingest/blocked_skills/blocked_kb` 3 个辅助节点）。 | **16（含 3 blocked_*）** |
| P1-7 表数 | 12→13+1 | ✅ 属实。`database_pg.py` 中 `Table(` 出现 13 次 + `pg_fts.py` 的 `retrieval_chunks` = **14 张**。 | **13 业务表 + retrieval_chunks** |
| P1-8 extract_segment_facts 次数 | 1→N | ✅ 属实。`extract_patient_facts.py` L538-563 按 `segments` 数量 ThreadPoolExecutor 并行调用。 | **N（文本分段数）** |

### 8.2 Codex §7 修订方案审核

| §7 建议 | Claude 评审 |
|---------|-----------|
| §7.2 修订原则（单一事实源、能力带状态） | ✅ 采纳 |
| §7.3-1 字段数 52→34 | ⚠️ 改为 **37**（Codex 和 Claude 都数错了） |
| §7.3-2~9 其余必改项 | ✅ 全部采纳 |
| §7.4 结构性改造（事实基线块、能力状态表） | ✅ 采纳，简化执行：在现有章节原位修正，不拆新章节 |
| §7.5 验收清单 | ✅ 采纳 |
| §7.6 代码改造建议 | ✅ 与已有 `tasks/llm-optimize-plan-2026-02-27.md` 方向一致，不重复规划 |

### 8.3 最终修正清单（对本文件 §1-§5 正文的一次性修正）

#### 数字修正
1. `GraphState（52 个可选字段）` → `GraphState（37 个可选字段）`
2. `workflow.py → 14 个节点` → `workflow.py → 16 个节点（含 blocked_ingest/blocked_skills/blocked_kb 3 个辅助节点）`
3. `12 张表` → `13 张业务主表 + 1 张检索表 (retrieval_chunks，由 pg_fts.py 动态建表)`
4. LLM 调用拓扑表 `extract_segment_facts | 1` → `extract_segment_facts | N（按文本分段数并行）`
5. 合计 44 加注脚：`（某次脑卒中病历实测样本，实际取决于文本长度、规则数、finding 数）`
6. 总评中的 `14 节点工作流` → `16 节点工作流`

#### 能力状态修正
7. 检索架构图: `RRF Merge → [BGE Reranker] → Top-K` → `RRF Merge → LLM Rerank (llm_rerank_evidence) → Top-K`，加注 `BGE reranker 已编码但仅在未接入节点 pre_retrieve_kb 使用`
8. Guardrails: 加注 `⚠️ 已编码但未接入生产推理链路 (implemented_not_wired)`
9. 上下文增强: 从 §3.3 正面增强表**移除**，加注 `⚠️ 引用了不存在的 call_llm，当前不可用 (broken_stale)`

#### 新增内容
10. **§3.5 代码腐蚀风险**: 未接入节点 (strategy_review/gate_rules/pre_retrieve_kb/structured_reasoning) + 未调用模块 (guardrails/contextual_enrichment) + to_verify 映射不一致（代码卫生问题，非运行时 bug）
11. §1.5 加注口径说明：业务调用数 vs HTTP 请求数（含重试）

#### 保留不动
- Codex §6 + §7 作为审计记录附录保留
- §1-§5 整体结构不变，仅在原位嵌入修正

### 8.4 验收标准（修改后全文搜索）
- `52 个可选字段` → 0 处
- `14 个节点`（作为”实际运行”描述时） → 0 处
- `12 张表` → 0 处
- `[BGE Reranker]` 作为主链路描述 → 0 处
- 不得同时存在”Guardrails 已生效”和”Guardrails 未接入”
- 不得同时存在”Contextual Enrichment 已实现可用”和”不可用”
