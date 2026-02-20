# 药学点评项目基线（Pharmacy Review MVP Baseline）

更新时间：2026-02-19
状态：已确认可作为后续讨论基础

## 1. 项目目标
构建一个面向执业药师的病历点评系统（MVP），支持：

- 疾病维度点评：
  - 脑卒中患者用药点评
  - 肺炎患者用药点评
- 药物维度点评：
  - PPI 用药点评
  - 抗菌药用药点评

输入为非结构化病历（PDF，可能几十到数百页）。
输出为结构化点评报告，并要求每条结论具备段落级证据引用。

## 2. MVP 边界
- 暂不实现登录、鉴权、通知等外围模块
- 系统定位为“辅助建议”
- 允许输出“无法判断（信息不足）”
- 需要风险分级、可追溯、可审计

## 3. 产品形态
### 3.1 用户端 Web
- 上传病历
- 选择点评按钮（脑卒中/肺炎/PPI/抗菌药）
- 获取点评报告（结论、风险分级、建议、证据）

### 3.2 管理端 Web（Skill Studio）
- 药师编写点评 skills（自然语言 + 模板）
- 上传并绑定指南/文献知识库
- 自动编译规则、沙箱试跑、发布、版本管理/回滚

## 4. 核心技术路线（Phase 1）
### 4.1 后端与编排
- FastAPI + LangGraph

### 4.2 模型
- 单模型：Qwen3 32B（当前约束）

### 4.3 文档处理
- Docling + PaddleOCR + OCRmyPDF
- 原则：按页质量路由，低质量页自动走 OCR 增强

### 4.4 检索层
- PostgreSQL FTS（BM25）+ Qdrant（向量）+ Rerank

### 4.5 输出约束
- Pydantic + Instructor（结构化输出）

### 4.6 观测评估
- Langfuse + Ragas

### 4.7 前端
- Next.js + Ant Design（用户端与管理端可复用）

## 5. 关键工程原则（解决长病历 + 大量指南）
1. 分层切块（页/段/语义片段 + 坐标ID）
2. 双索引（BM25 + 向量）+ rerank
3. 每条结论绑定证据锚点（doc/version/page/para）
4. 全链路版本记录（skill_version, kb_snapshot, model, trace）
5. 先抽事实再点评（避免模型直接“读完全文拍结论”）

## 6. Tool Calling（Qwen3 32B）
### 必须开启的节点
1. 事实抽取（长文档分段读取/检索）
2. Skill 编译与校验
3. 证据检索
4. 证据绑定
5. 审计写入

### 内部最低工具接口（系统自定义）
- search_chunks(query, filters)
- get_chunk(chunk_id)
- validate_skill_dsl(dsl)
- run_rule(rule, patient_facts)
- bind_evidence(finding_id, chunk_ids)
- write_audit(run_payload)

说明：以上是项目内部 API/服务能力接口，不是第三方固定函数名。

## 7. Skill 设计共识
- 药师可用自己的语言（配合模板）描述点评逻辑
- 系统自动将文本编译为结构化 DSL 草案
- 发布前必须通过：schema 校验 + 沙箱试跑
- 原则：自由写作 + 自动编译 + 强制校验 + 发布门禁

## 8. 报告输出最低要求
每条点评结果必须包含：
- 结论类型（合理/不合理/待核实/无法判断）
- 风险等级
- 触发条件
- 推理链路
- 证据锚点（文档名、版本、页码、段落ID、原文摘录）

规则：无证据锚点，不得进入最终报告。

## 9. Phase 2 规划（增强）
### Phase 2A：接入 QMD
- 定位：检索增强引擎/对照引擎
- 与 Phase 1 检索并行 A/B，对比命中率、错引率、延迟

### Phase 2B：接入 OpenViking
- 定位：上下文与技能资产组织层
- 用于 skills/context/知识目录治理增强

说明：OpenViking、QMD 在当前基线中为“二阶段增强”，不是 Phase 1 主干必选件。

## 10. 沟通约定
后续提到“药学点评项目”时，默认以本文件为基础；
新增决策请追加到本文件（或建立 ADR 记录）并标注日期。


## 口径锁定（2026-02-19）
- `run.status` 统一为：`queued | running | success | failed | blocked`。
- `insufficient_info` 不作为 run.status；作为业务结果字段：`report.final_outcome = insufficient_info`。
- `review_types` 统一枚举：
  - `stroke_medication_review`
  - `pneumonia_medication_review`
  - `ppi_medication_review`
  - `antibiotic_medication_review`
- 无证据规则：
  - 非 `insufficient_info` 的 finding 若无证据 => `blocked=true`，并将 `run.status=blocked`。
  - `insufficient_info` finding 可无证据。


## 11. Document-first 原则（2026-02-20）
- 管理端规则建设以“文档上传驱动”为主，不要求药师/医生在网页中逐条手工搭建规则。
- 支持上传 `PDF / DOCX / Markdown` 作为点评逻辑来源。
- 系统自动完成：文档解析、policy facts 抽取、规则 DSL 编译、校验与试跑。
- 人工职责聚焦：结果校核、发布审批、版本回滚。

## 12. 点评执行新口径（LLM-first + Evidence-first）
- 点评流程：`LLM阅读病历 -> 识别潜在用药问题 -> 检索知识库依据 -> 绑定证据 -> 生成报告`。
- 报告必须展示：问题点、触发条件、推理链路、证据段落、建议动作。
## 13. 项目抽象升级：Skill Studio → Method Studio

**注意：** 本项目正在从简单的“Skill”配置升级为更严谨的“Expert Method Distillation”体系。
- **旧概念 (Skill Studio):** 用户配置提示词/规则。
- **新概念 (Method Studio):** 用户上传专家共识文档，系统“蒸馏”出决策逻辑（Method），并以版本化 Bundle 形式发布。
- **运行时:** 执行时绑定特定的 Method Version，确保“Evidence-constrained”推理。

## 14. skill.md-first 原则 (2026-02-20)
- **医生/药师首选上传**：优先支持直接编写或上传 `skill.md`（标准 Markdown 格式）作为点评逻辑源文件。
- **兼容导入**：支持上传 PDF/DOCX，但系统必须先将其解析并转换为 `skill.md` 结构，再进行后续处理。
- **运行时标准**：所有来源（MD/PDF/DOCX）最终都归一化为 `skill.md`，执行引擎只加载编译后的 skill/method bundle，不直接读取原始二进制文档。

## 15. Phase 2 知识库处理策略补充 (2026-02-20)

为确保系统演进的稳定性和可回滚性，针对 Phase 2 的知识库（Knowledge Base）升级策略明确如下：

1.  **Phase 1 知识库（Source of Truth）:**
    -   继续作为系统的**主数据源**和**审计主链**。
    -   所有的原始文档、切片（chunks）、元数据（metadata）以及最终的审计记录，必须保留在 Phase 1 定义的基础设施中（PostgreSQL + Qdrant）。
    -   任何写入操作（上传、发布、修订）必须优先在 Phase 1 主库完成。

2.  **Phase 2A (QMD) - 检索增强镜像层:**
    -   **定位:** 仅作为**检索增强（Retrieval Augmentation）**的“镜像层”或“二级索引”。
    -   **机制:** 异步同步 Phase 1 的 chunk 和 metadata，构建更高效的索引结构。**不替换、不篡改**主库数据。
    -   **查询:** 运行时可采用 A/B 测试或并行召回（Parallel Recall）策略。
    -   **回写:** 最终选用的证据 ID（Evidence ID）和审计日志（Audit Log）必须统一回写到 Phase 1 主库，确保数据一致性。

3.  **Phase 2B (OpenViking) - 资产治理层:**
    -   **定位:** 专注于 Skills、Method 和 Context 的**资产治理**与**目录组织**。
    -   **边界:** **不强制吞并**原始知识数据。它作为上层管理视图，引用 Phase 1 主库中的底层数据。
    -   **价值:** 解决多来源、多版本知识的组织混乱问题，而非替代底层存储。

4.  **演进原则:**
    -   **最小风险:** 仅在“明确决定替换主检索底座”或“出现无法解决的性能/治理瓶颈”时，才考虑将主库迁移至 Phase 2 组件。
    -   **可回滚:** 任何 Phase 2 的组件故障或下线，不应影响 Phase 1 主流程的兜底运行。
    -   **不断审计链:** 无论检索经过多少层优化，最终报告中的证据链接必须能追溯到原始上传的文档。

---
**版本声明：** 本文件已与 `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` 对齐；如冲突以新文档为准（截至2026-02-20）。
