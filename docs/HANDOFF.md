# Pharmacy Review MVP — HANDOFF（给其他模型/开发者的交接单）

> ⚠️ 开发前请先读：`00_READ_FIRST_FOR_CODER_CLAUDE.md`（最高优先级）

更新时间：2026-02-19
状态：可作为后续开发的统一入口

---

## 0. 一句话目标
构建一个面向执业药师的病历点评系统：
- 输入：非结构化长病历 PDF（几十到数百页）
- 输出：结构化点评报告（每条结论必须绑定段落级证据）
- 范围：脑卒中、肺炎、PPI、抗菌药四类点评

---

## 1. 必须遵守的核心约束

1. 系统定位为**辅助建议**，允许输出 `insufficient_info`（信息不足）。
2. 任何结论若无证据锚点（doc/version/page/para），不得进入最终报告。
3. 必须记录并可回放：
   - `skill_version`
   - `kb_snapshot_id`
   - `model_name/model_version`
   - `prompt_hash`
   - `retrieval_trace`
4. 不要把任务当普通问答做；必须走“先事实抽取，再规则判定，再证据绑定”的分层流程。

先别扩需求
先死磕 Phase 1 最小闭环（上传→点评→证据→审计），跑通比加功能重要。
先做小样本验收集
建一个 20~30 份病历 + 对应指南的基准集，后续所有优化都用它回归，不然会越改越飘。
把“无证据不出结论”写成硬门禁
不只是文档里说，代码里也要强制拦截（blocked）。这是项目可信度底线。

---

## 2. 技术主线（Phase 1）

- Backend: **FastAPI**
- Orchestration: **LangGraph**
- Model: **Qwen3 32B**（当前单模型）
- Parsing: **Docling + PaddleOCR + OCRmyPDF**
- Retrieval: **PostgreSQL FTS(BM25) + Qdrant(Vector) + rerank**
- Structured output: **Pydantic + Instructor**
- Observability/Eval: **Langfuse + Ragas**
- Frontend: **Next.js + Ant Design**

---

## 3. Tool-calling 必开节点（Qwen3 32B）

必须开启工具调用的节点：
1. `extract_patient_facts`
2. `load/validate skill`
3. `retrieve_evidence`
4. `bind_evidence`
5. `audit_persist`

---

## 4. LangGraph 标准节点（Phase 1）

1. `ingest_case`
2. `parse_pdf`
3. `chunk_and_index`
4. `extract_patient_facts`
5. `load_skill_version`
6. `run_rule_engine`
7. `retrieve_evidence`
8. `bind_evidence`
9. `generate_report`
10. `audit_persist`
11. `finalize_run`

分支重点：
- `failure` -> audit -> finalize(failed)
- `insufficient_info` -> 允许 success（带缺失说明）
- `blocked`（无证据结论）-> finalize(blocked)

---

## 5. 内部工具接口（系统自定义）

- `search_chunks(query, filters)`
- `get_chunk(chunk_id)`
- `validate_skill_dsl(dsl)`
- `run_rule(rule, patient_facts)`
- `bind_evidence(finding_id, chunk_ids)`
- `write_audit(run_payload)`

---

## 6. 文档索引（按阅读顺序）

1. `BASELINE.md`（项目基线）
2. `PHASE1_PHASE2_MASTER_PLAN.md`（总方案主文档）
3. `LANGGRAPH_NODE_SPEC.md`（节点规范）
4. `LANGGRAPH_APPENDIX_TYPEDDICT_AND_ROUTER.md`（可映射代码附录）
5. `API_MAPPING_SPEC.md`（接口映射）
6. `DB_DDL_DRAFT.sql`（数据库草案）
7. `UI_ROLES_AND_PORTALS.md` + `UI_PAGE_MAP.md` + `UI_PAGE_FIELDS_SPEC.md`（UI规范）
8. `PROJECT_STRUCTURE_MVP_MIN.md`（MVP目录）

---

## 7. 目录建议
优先遵循：`PROJECT_STRUCTURE_MVP_MIN.md`

---

## 8. Phase 2 已规划（非当前阻塞）

- Phase 2A：接入 **QMD** 做检索增强/AB对照
- Phase 2B：接入 **OpenViking** 做 skills/context 资产治理增强

---

## 9. 启动开发的最小目标（MVP闭环）

实现以下端到端：

上传病历 -> 运行点评 -> 输出带证据报告 -> 审计落库

对应最小页面：
- 用户端：新建点评、任务列表、结果详情
- 管理端：Skill编辑、知识库管理、沙箱试跑、发布中心

---

## 10. 交接提示（可直接复制给模型）

> 请以 `PHASE1_PHASE2_MASTER_PLAN.md` 为总纲，严格遵守“无证据不出结论”的硬约束。先实现 Phase 1 最小闭环，代码结构按 `PROJECT_STRUCTURE_MVP_MIN.md`。流程编排按 `LANGGRAPH_NODE_SPEC.md` 和附录中的 State/Router 伪代码。API 与 UI 字段对齐 `API_MAPPING_SPEC.md` 与 `UI_PAGE_FIELDS_SPEC.md`。数据库从 `DB_DDL_DRAFT.sql` 起步，必要时做向后兼容迁移。


## 11. Document-first 模式（新增，优先执行）
- 管理端默认路径：上传规则文档（PDF/DOCX/MD）→ 自动抽取 policy facts → 自动编译 DSL → 人工校核发布。
- 手工规则编辑仅为高级修订兜底，不作为一线工作流。

### 开发注意事项
1. 规则文档解析链路必须可审计（doc_id, source_version, paragraph anchors）。
2. 解析结果必须提供“冲突项/缺失项”供人工快速校核。
3. 点评执行继续坚持：LLM 读病历找问题 + 知识库检索证据 + 证据绑定输出。
4. 非 `insufficient_info` 结论无证据必须 blocked，不可降级放行。

## 12. 当前推荐口径 (2026-02-20)

**最新架构：Method Distillation + Evidence-constrained Runtime**

请优先参考 `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`。
- **思维层 (Thinking):** 基于蒸馏出的 Method 逻辑进行推理，不直接依赖检索。
- **证据层 (Evidence):** 针对推理出的 Plan 进行严格证据验证。
- **Method Studio:** 替代原 Skill Studio，强调从文档中蒸馏逻辑。

## 13. Phase 2 知识库处理策略补充 (2026-02-20)

**核心原则：Phase 1 主库必须是唯一可信源（Source of Truth）。**

1.  **Phase 1 知识库（Source of Truth）:**
    -   继续作为**主数据源**和**审计主链**。所有写入操作（上传、发布、修订）优先在 Phase 1 主库完成。

2.  **Phase 2A (QMD) - 检索增强镜像层:**
    -   **定位:** 仅作为**检索增强（Retrieval Augmentation）**的“镜像层”或“二级索引”。
    -   **机制:** 异步同步 Phase 1 的 chunk 和 metadata，**不替换、不篡改**主库数据。
    -   **回写:** 最终选用的证据 ID 和审计日志必须统一回写到 Phase 1 主库。

3.  **Phase 2B (OpenViking) - 资产治理层:**
    -   **定位:** 专注于 Skills、Method 和 Context 的**资产治理**与**目录组织**。
    -   **边界:** **不强制吞并**原始知识数据，作为上层管理视图引用主库数据。

4.  **演进原则:**
    -   **最小风险:** 仅在“明确决定替换主检索底座”时，才考虑迁移。
    -   **可回滚:** Phase 2 组件故障不应影响 Phase 1 主流程兜底。
    -   **不断审计链:** 必须保证证据链接可追溯至原始文档。

---
**版本声明：** 本文件已与 `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` 对齐；如冲突以新文档为准（截至2026-02-20）。

