# Pharmacy Review MVP — HANDOFF（给其他模型/开发者的交接单）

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
