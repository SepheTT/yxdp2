# 药学点评系统（yxdp2）项目现状报告

> 生成日期：2026-02-28
> 分析范围：全量代码 + 文档 + 测试 + 基础设施

---

## 1. 项目概述

**药学点评系统（Pharmacy Review MVP）** 是一个证据约束的药物审查系统。核心流程：上传患者病历 PDF → LangGraph 工作流自动提取事实、匹配临床规则、检索知识库证据、LLM 推理 → 生成可审计的药学点评报告。

**核心不变量**：每条非 `insufficient` 结论必须有可验证证据。无证据场景优先降级为 `insufficient`，在严格门控条件下可触发 `status=blocked`。禁止黑盒结论。

**解决的问题**：
- 药师手工点评效率低、覆盖不全
- 传统规则引擎缺乏灵活性和自然语言推理能力
- 点评结论缺乏可追溯的证据链

---

## 2. 需求与目标

### 2.1 产品需求（从代码和文档推断）

| 需求 | 状态 | 来源 |
|------|------|------|
| 上传病历 PDF，自动生成药学点评报告 | ✅ 已实现 | 核心流程 |
| 支持 4 种点评类型（脑卒中/肺炎/PPI/抗菌药） | ⚠️ 部分 | 4 类类型均存在，当前仅脑卒中有有效规则集（其余发布版本 rules 为空） |
| 每条结论必须引用病历证据 + 知识库证据 | ⚠️ 部分 | 已实现证据约束，但门控是分层策略（并非所有 finding 强制双源） |
| 管理员可创建/编辑/发布临床审查规则（Skill） | ✅ 已实现 | Skill Studio |
| 管理员可上传和管理知识库文献 | ✅ 已实现 | KB 管理 |
| 支持 Markdown 导入临床指南并自动提取规则 | ✅ 已实现 | skill_service |
| 实时进度展示（SSE） | ✅ 已实现 | progress.py + 前端 Steps |
| 批量点评（最多 20 个文件） | ✅ 已实现 | batch API |
| 沙箱测试（不写正式 DB） | ✅ 已实现 | sandbox |
| 审计追踪（模型版本、Skill 版本、检索 trace） | ✅ 已实现 | audit_runs 表 |
| 报告导出（Markdown/JSON） | ✅ 已实现 | export API |

### 2.2 项目目标（从架构文档推断）

| 目标 | 状态 |
|------|------|
| Phase 1：FastAPI + LangGraph + PostgreSQL + Qdrant MVP | ✅ 完成 |
| Phase 2A：QMD 检索增强（更精准的药物特异性检索） | 🔲 未开始 |
| Phase 2B：OpenViking 资产治理（多租户、权限） | 🔲 未开始 |
| Method Distillation 架构（三层认知模型） | ⚠️ 规划完整但 9 个核心组件均未落地 |

---

## 3. 技术架构

### 3.1 技术栈

| 层 | 技术 | 版本 |
|---|------|------|
| **后端** | FastAPI + LangGraph + SQLAlchemy Core | Python ≥3.9 |
| **前端** | Next.js (App Router) + TypeScript + React + Ant Design 5 | Next 14.2, React 18 |
| **数据库** | PostgreSQL 16 (psycopg) | 13 张表 |
| **向量库** | Qdrant | v1.11 |
| **缓存/队列** | Redis 7 (arq worker) | |
| **LLM** | OpenAI-compatible API (当前模型：qwen3.5-27b) | |
| **嵌入** | qwen3-embedding (1024 维) | |
| **重排序** | BAAI/bge-reranker-v2-m3 (BGE cross-encoder) | |
| **PDF 解析** | pypdf / pymupdf / docling / PaddleOCR (多引擎) | |

### 3.2 架构模式

```
┌─────────────────────────────────────────────────────────────┐
│                     前端 (Next.js 14)                        │
│  (reviewer) 点评列表/创建/详情    (admin) Skill/KB/沙箱/审计  │
└────────────────────────┬────────────────────────────────────┘
                         │ REST API + SSE
┌────────────────────────▼────────────────────────────────────┐
│                    FastAPI (backend/app/)                     │
│  ┌─────────┐  ┌──────────┐  ┌──────────┐  ┌─────────────┐  │
│  │ api/v1/ │→│ services/ │→│  graph/   │→│    llm/      │  │
│  │ (路由)   │  │ (业务层)  │  │(LangGraph)│  │(LLM + 嵌入) │  │
│  └─────────┘  └──────────┘  └──────────┘  └─────────────┘  │
│                                  ↓                           │
│                          ┌──────────────┐                    │
│                          │  retrieval/  │                    │
│                          │(混合检索+重排)│                    │
│                          └──────────────┘                    │
└──────┬──────────┬──────────┬──────────────────────────────────┘
       │          │          │
  PostgreSQL   Qdrant     Redis
  (10 tables)  (vectors)  (job queue)
```

### 3.3 LangGraph 工作流拓扑（当前主图）

```
[START]
  └→ ingest_case
       ├→ [blocked] → finalize → [END]
       └→ parse_pdf
            └→ chunk_and_index
                 └→ extract_patient_facts
                      └→ load_skill_version
                           ├→ [blocked] → finalize → [END]
                           └→ run_skill_reasoning
                                └→ retrieve_evidence
                                     ├→ [blocked] → finalize → [END]
                                     └→ bind_evidence
                                          └→ assess_findings
                                               └→ postprocess_findings
                                                    └→ aggregate_findings
                                                         └→ generate_report
                                                              └→ finalize → [END]
```

### 3.4 检索架构

```
查询 → ┌─ PG FTS (lexical, 权重 0.55)
       ├─ Qdrant (semantic, 权重 0.35)
       └─ RRF fusion (权重 0.10)
       → BGE Reranker (可选, hybrid/bge/llm 三策略)
       → Top-K 结果绑定到 finding
```

---

## 4. 功能清单

### 4.1 已实现功能

#### 核心工作流
| 模块 | 完成度 | 说明 |
|------|--------|------|
| PDF 解析（多引擎） | 95% | pypdf/pymupdf/docling/PaddleOCR，MinerU 解析器已编码但默认关闭 |
| 文本分块（语义 + 段落） | 100% | semantic_chunker + chunker 双路径 |
| 患者事实提取 | 100% | 支持分段 map-reduce 提取，含临床分型 |
| Skill 加载与规则规范化 | 95% | placeholder 拦截、框架规则过滤、药物目标校验 |
| LLM 规则推理 | 100% | 按药物组并行推理，coverage recovery 机制 |
| 混合检索（BM25+向量） | 100% | PG FTS + Qdrant + RRF 融合 |
| BGE 重排序 | 95% | 3 策略路由（bge/llm/hybrid），heuristic fallback |
| 证据绑定 | 100% | 跨域标记、source_scope 分类 |
| LLM 评估 | 100% | 逐条 finding 精细化判定 |
| 后处理（finding_type 归一化） | 100% | 标签-文案一致性检查、否定语义检测、强风险关键词守卫 |
| 聚合（4 桶分类 + 门控 + 去重） | 100% | 分层证据门控、链式降级、开关分离、跨桶冲突解决 |
| 报告生成 | 100% | LLM 生成总结 + 结构化报告 |
| 审计持久化 | 100% | 模型版本、Skill 版本、检索 trace、prompt hash |

#### 管理功能
| 模块 | 完成度 | 说明 |
|------|--------|------|
| Skill CRUD | 100% | 创建、编辑、版本管理 |
| Skill 编译（LLM） | 100% | DSL 编译 + 验证 |
| Skill 发布/回滚 | 100% | 沙箱通过才能发布 |
| Markdown 导入 Skill | 95% | 段落分类、规则提取、source_anchor 保护 |
| KB 文档上传/解析/索引 | 100% | 异步队列 + 同步 fallback |
| KB ↔ Skill 绑定 | 100% | specific/global 两种范围 |
| KB 就绪检查 | 100% | 三层检查（绑定→文档→索引） |
| 沙箱测试 | 100% | 完整运行但不写正式 DB |
| 审计日志查询 | 100% | 按状态/Skill/日期过滤 |

#### 前端页面
| 页面 | 完成度 | 说明 |
|------|--------|------|
| 工作台（Dashboard） | 100% | 快捷入口卡片 |
| 新建点评 | 100% | 多步表单 + SSE 实时进度 + localStorage 草稿 |
| 点评列表 | 100% | 分页 + 多维过滤 + 导出 |
| 点评详情 | 100% | 医生报告 + 结构化发现 + 证据展示 |
| 批量点评 | 100% | 最多 20 文件拖拽上传 |
| Skill 管理 | 100% | 列表 + 从零创建 + Markdown 导入 |
| Skill 编辑 | 100% | 版本历史 + JSON 编辑器 + 编译/验证/发布/回滚 |
| 知识库管理 | 100% | 上传 + 绑定 + 重解析/重索引 |
| 沙箱测试 | 100% | 选择 Skill + 上传测试文件 + 查看结果 |
| 发布中心 | 100% | 版本历史 + 发布/回滚 |
| 运行审计 | 100% | 审计表 + 多维过滤 |

### 4.2 已编码但未接入主流程

| 模块 | 文件 | 说明 |
|------|------|------|
| 策略复审节点 | `strategy_review.py` | 跨 finding 二轮审视（矛盾检测、累积风险），已编码但未连入主图 |
| 规则门控节点 | `gate_rules.py` | 按触发条件预过滤规则，已编码但未连入主图 |
| KB 预检索节点 | `pre_retrieve_kb.py` | 批量预检索 KB，已编码但未连入主图 |
| 引文验证 | `citation_verify.py` | 模糊匹配验证引文真实性，已编码但无业务调用 |
| 结构化推理 | `structured_reasoning.py` | 构造结构化推理链，已编码但未接入 |
| 规则引擎节点 | `run_rule_engine.py` | 基于 DSL 的规则引擎备用节点 |
| 医疗 NER | `medical_ner.py` | 医疗命名实体识别，功能就绪 |

### 4.3 未实现 / 计划中

| 功能 | 来源 | 优先级 |
|------|------|--------|
| Method Distillation 9 个核心组件 | METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md | 高（架构愿景） |
| 药物特异性 KB 检索门槛 | run-f1abe5da 审计 | P0 |
| Heuristic rerank fallback 高风险禁止 | run-f1abe5da 审计 | P0 |
| Run 级可观测性统计（rerank 分布、recovery 计数） | run-f1abe5da 审计 | P1 |
| Phase 2A：QMD 检索增强 | PHASE1_PHASE2_MASTER_PLAN | 未排期 |
| Phase 2B：OpenViking 资产治理（多租户） | PHASE1_PHASE2_MASTER_PLAN | 未排期 |
| `strategy_review` 接入主图（二轮审视） | 代码已存在 | P2 |
| `citation_verify` 接入 guardrails | 代码已存在 | P2 |
| 时间字段迁移到 TIMESTAMPTZ | lessons.md F-11 | P3 |
| review_service.py 拆分 | lessons.md F-13 | P3 |
| REST 风格统一 | lessons.md F-15 | P3 |

---

## 5. 代码结构

### 5.1 目录组织

```
yxdp2/
├── backend/
│   ├── app/
│   │   ├── api/v1/          # 6 个路由模块（files, reviews, skills, kb, sandbox, audits）
│   │   ├── core/            # config, database, database_pg, storage
│   │   ├── graph/           # LangGraph 工作流
│   │   │   ├── nodes/       # 20+ 个节点实现文件
│   │   │   ├── workflow.py  # ReviewWorkflow + 图拓扑
│   │   │   ├── state.py     # GraphState (34 个字段)
│   │   │   ├── routers.py   # 条件路由
│   │   │   ├── progress.py  # SSE 进度推送
│   │   │   ├── domain_profile.py  # 领域过滤
│   │   │   └── evidence_utils.py  # 证据验证工具
│   │   ├── llm/             # LLM 集成
│   │   │   ├── client.py    # LLMClient (HTTP + 重试 + mock)
│   │   │   ├── integration.py  # 7 个任务入口
│   │   │   ├── structured_output.py  # 8 个 Pydantic Schema
│   │   │   ├── guardrails.py   # 5 项输出检查
│   │   │   ├── embedding.py    # 向量化
│   │   │   ├── prompts/        # 11 个 prompt 文件（3 层组织）
│   │   │   └── citation_verify.py, prompt_loader.py
│   │   ├── retrieval/       # 7 个检索模块（BM25, PG FTS, Qdrant, Reranker, RRF）
│   │   ├── services/        # 7 个业务服务
│   │   ├── skills_runtime/  # compiler, rule_engine, validator
│   │   ├── parsing/         # 4 个 PDF 解析器
│   │   ├── schemas/         # 8 个 Pydantic 请求/响应 schema
│   │   ├── constants/       # 药物常量
│   │   ├── nlp/             # 医疗 NER
│   │   ├── tools/           # 7 个 LangGraph 工具
│   │   ├── main.py          # FastAPI 入口
│   │   └── worker.py        # arq worker
│   └── tests/unit/          # 16 个测试文件，204 个测试
├── frontend/
│   ├── src/
│   │   ├── app/             # 11 个页面 + 布局
│   │   ├── components/      # Sidebar, Toast, QueryProvider
│   │   ├── hooks/           # React Query hooks
│   │   └── lib/             # API client (api.ts)
│   └── package.json
├── docs/                    # 15+ 架构/规范文档
├── tasks/                   # 20 个任务/评审/修复文档
├── infra/                   # docker-compose + PG/Qdrant/Redis 配置
└── CLAUDE.md, 00_READ_FIRST_FOR_CODER_CLAUDE.md, METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md
```

### 5.2 核心模块依赖关系

```
api/v1/ → services/ → graph/workflow.py → graph/nodes/*
                                              ↓
                                         llm/client.py ← llm/integration.py
                                              ↓
                                         retrieval/pg_qdrant_stack.py
                                              ↓
                                    ┌── pg_fts.py (lexical)
                                    ├── vector_qdrant.py (semantic)
                                    └── reranker.py (BGE)
```

### 5.3 代码规模

| 区域 | 文件数 | 行数（估计） | 说明 |
|------|--------|-------------|------|
| 后端核心 | ~60 | ~15,000 | graph/nodes 占比最大 |
| 后端测试 | 16 | ~3,500 | 204 个测试 |
| 前端页面 | 11 | ~5,000 | Ant Design 重度使用 |
| 文档 | 30+ | ~8,000 | 架构文档 + 任务文档 |

### 5.4 热点文件（行数最多、变更最频繁）

| 文件 | 行数 | 说明 |
|------|------|------|
| `review_service.py` | 1668 | 职责混杂（P3 待拆分） |
| `assess_findings_with_llm.py` | 987 | LLM 评估核心 |
| `run_skill_reasoning.py` | 871 | 推理 + recovery |
| `retrieve_evidence.py` | 826 | 检索 + 3 策略 rerank |
| `aggregate_findings.py` | 640 | 门控 + 去重 + 聚合 |
| `skill_service.py` | 943 | Skill 完整生命周期 |
| `api.ts` (前端) | 744 | 全量 API 客户端 |

---

## 6. 技术债务与问题

### 6.1 高优先级（影响产出质量）

| 问题 | 来源 | 影响 |
|------|------|------|
| KB 绑定过宽（63 篇文献） | run-f1abe5da 审计 | 检索噪声大，证据不相关 |
| Heuristic rerank fallback 下不应给高风险结论 | run-f1abe5da 审计 | 证据质量低时仍给出高风险定性 |
| Coverage recovery 注入策略型规则产出 | run-f1abe5da 审计 | 补充的 finding 无证据被降级 |
| `requires_medication=false` 规则占比高 | run-f1abe5da 审计 | 策略性规则被当作可执行判定 |
| 历史 `evidence_links` 缺少 `is_cross_domain` | 新增列未回填 | 历史 run 的 cross-domain 证据被视为有效 |

### 6.2 中优先级（代码质量）

| 问题 | 位置 | 说明 |
|------|------|------|
| 5 个节点已编码但未接入主图 | workflow.py | strategy_review, gate_rules, pre_retrieve_kb, run_rule_engine, structured_reasoning |
| citation_verify.py 无业务调用 | llm/ | 引文验证已实现但未启用 |
| 多处 `# noqa: BLE001` 宽泛异常捕获 | 各节点 | 10 处，掩盖可能的错误类型 |
| review_service.py 1668 行 | services/ | 需拆分为 review_service + report_service + helpers |
| 时间字段为 String 非 TIMESTAMPTZ | database_pg.py | 13 张表均使用 ISO 字符串 |

### 6.3 低优先级（工程卫生）

| 问题 | 说明 |
|------|------|
| `models/` 和 `repositories/` 空目录 | 留作扩展但未使用 |
| 前端无测试 | 零测试覆盖 |
| Langfuse 集成已配置但默认关闭 | 可观测性不足 |
| METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md 根目录和 docs/ 重复 | 两份相同文件 |

---

## 7. 测试现状

### 7.1 测试覆盖

| 测试文件 | 测试数 | 覆盖范围 |
|---------|--------|---------|
| test_evidence_validity.py | 60 | 证据有效性、链式降级、开关分离、dedupe、citation 一致性 |
| test_p0_p1_regressions.py | 21 | P0/P1 回归（高风险门控、跨域过滤、整体风险夹紧） |
| test_skill_import_pipeline.py | 21 | Skill Markdown 导入（提取、验证、覆盖授权） |
| test_remediation_p0.py | 19 | P0 修复回归 |
| test_pr2_domain_filter.py | 18 | 跨域过滤（DomainProfile） |
| test_phase_d_evidence_consistency.py | 16 | 证据一致性 |
| test_pr1_label_gate.py | 11 | 标签-文案一致性门控 |
| test_phase_b_guardrails_and_contextual.py | 9 | Guardrails |
| test_review_type_coverage.py | 7 | review_type 覆盖 |
| test_llm_client_url.py | 6 | LLM client URL 配置 |
| test_blocked_kb_workflow.py | 4 | KB blocked 工作流 |
| test_llm_integration.py | 3 | LLM 集成 |
| test_review_api_debug_override.py | 3 | Debug override |
| test_phase1_workflow.py | 3 | Phase 1 主流程 |
| test_phase_b_rerank_router.py | 2 | Rerank 路由 |
| test_review_service_blocked_output.py | 1 | Blocked 输出 |
| **总计** | **204** | |

### 7.2 测试覆盖盲区

| 未覆盖区域 | 风险 |
|------------|------|
| 前端（零测试） | 高 — UI 回归无保障 |
| `citation_verify.py` | 中 — 已编码未启用 |
| PDF 解析器（docling/paddle） | 中 — 依赖外部库 |
| KB 索引流程（end-to-end） | 中 — 仅有单元测试 |
| `review_service.py` 大部分逻辑 | 中 — 1668 行仅 1 个测试 |
| `to_verify → insufficient` 端到端映射 | 低 — 已有单元覆盖但无集成测试 |

---

## 8. 文档现状

### 8.1 文档覆盖

| 类别 | 数量 | 质量 |
|------|------|------|
| 架构设计文档 | 5 | ⭐⭐⭐⭐ — 详尽（BASELINE, MASTER_PLAN, METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME, CANONICAL, NODE_SPEC） |
| API/UI 规范 | 5 | ⭐⭐⭐⭐ — 完整（API_MAPPING, UI_PAGE_MAP, UI_FIELDS, UI_ROLES, FindingSpec） |
| 开发指南 | 3 | ⭐⭐⭐⭐ — 实用（CLAUDE.md, 00_READ_FIRST, HANDOFF） |
| 评审/修复文档 | 12 | ⭐⭐⭐ — 记录详细但散落在多个文件中 |
| 基础设施文档 | 3 | ⭐⭐⭐ — 基本够用（docker-compose, PG/Qdrant README） |
| 代码内注释 | — | ⭐⭐⭐ — 关键函数有 docstring，但 TODO/FIXME 极少 |

### 8.2 文档问题

| 问题 | 说明 |
|------|------|
| METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md 重复 | 根目录和 docs/ 各一份 |
| 评审文档散落 | tasks/ 下 12 个评审/修复文档，缺乏索引 |
| 架构文档与代码偏差 | METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME 的 9 个规划项未落地；CANONICAL 与实际图拓扑基本一致 |
| 无 API 文档自动生成 | FastAPI 自带 /docs，但无独立 API 文档 |

---

## 9. 数据库概览

13 张表，核心实体关系：

```
files ──────→ review_case_files ←── review_cases
              kb_documents                ↓
                  ↓                  review_runs ──→ audit_runs
              kb_chunks                   ↓             ↑
                  ↓                  findings ──→ evidence_links
           skill_kb_bindings
                  ↑
              skills ──→ skill_versions
                              ↓
                         sandbox_runs
```

---

## 10. 基础设施

### Docker Compose（6 服务）

| 服务 | 镜像 | 端口 | 数据持久化 |
|------|------|------|-----------|
| postgres | postgres:16-alpine | 5432 | ./infra/postgres |
| redis | redis:7-alpine | 6379 | ./infra/redis |
| qdrant | qdrant/qdrant:v1.11.0 | 6333 | ./infra/qdrant |
| backend | 自建 Dockerfile | 8000 | 共享 storage 卷 |
| worker | 自建 Dockerfile.worker | — | 共享 storage 卷 |
| frontend | 自建 Dockerfile | 3000 | — |

### LLM 配置

| 参数 | 当前值 |
|------|--------|
| 模型 | qwen3.5-27b |
| 嵌入 | qwen3-embedding (1024 维) |
| 重排序 | BAAI/bge-reranker-v2-m3 |
| 温度 | 0.1 |
| 最大 token | 2000（按任务有独立上限） |
| 超时 | 90s |
| thinking | 关闭 |

---

## 11. 总结与建议

### 当前状态

项目已完成 **Phase 1 MVP** 的全部核心功能，前后端完整，工作流可运行。最近一周处于密集的质量收敛阶段（Claude + Codex 交叉评审驱动，~20 次提交），集中修复了证据门控、类型归一化、去重、跨域过滤等核心正确性问题。

### 最紧迫的下一步

1. **配置层止血**（Phase A）：收缩 brain1 绑定文献从 63 篇到 10-20 篇，`COVERAGE_RECOVERY_MODE=off`
2. **检索质量门槛**（Phase B）：药物特异性 KB 门槛 + heuristic fallback 高风险禁止
3. **规则可执行性收敛**（Phase C）：策略型规则默认 `emits_finding=false`，recovery 仅注入可执行规则

### 中期建议

4. 接入 `strategy_review` 节点（二轮审视，代码已就绪）
5. 接入 `citation_verify`（引文真实性验证，代码已就绪）
6. 启用 Langfuse 可观测性
7. 拆分 `review_service.py`（1668 行 → 3 个模块）
8. 前端测试覆盖
