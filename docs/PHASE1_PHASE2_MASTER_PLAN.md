# 药学点评项目完整方案（Phase 1 + Phase 2）

更新时间：2026-02-19
适用范围：后续讨论“药学点评项目”时默认以此为主方案参考。

---

## 1. 项目目标

构建一个面向执业药师的病历点评系统（MVP），支持以下四类点评能力：

1. 脑卒中患者用药点评
2. 肺炎患者用药点评
3. PPI 用药点评
4. 抗菌药用药点评

输入为非结构化病历（PDF，可能几十到数百页），输出为结构化点评报告，并要求每条结论都有段落级证据引用。

---

## 2. MVP 边界与原则

### 2.1 MVP 暂不覆盖
- 登录 / 鉴权
- 通知 / 消息系统
- 复杂运营后台能力

### 2.2 已确定原则
- 系统定位为“辅助建议”
- 允许输出“无法判断（信息不足）”
- 必须支持风险分级
- 必须支持证据可追溯与结果可审计

---

## 3. 产品形态

### 3.1 用户端 Web
- 上传病历
- 点击点评按钮（4类）
- 查看点评报告（结论、风险、建议、证据）

### 3.2 管理端 Web（Skill Studio）
- 药师使用自然语言（配合模板）编写点评 skill
- 上传并维护指南/文献知识库
- 试跑、校验、发布、版本管理、回滚

---

## 4. Phase 1（主干落地方案）

## 4.1 技术选型

### 后端与编排
- FastAPI + LangGraph
- 选择理由：Python开发效率高；LangGraph适合多阶段、可追溯、可重试工作流。

### 模型
- 单模型：Qwen3 32B
- 选择理由：成本与能力平衡；可支撑工具调用与结构化任务执行。

### 文档处理
- Docling + PaddleOCR + OCRmyPDF
- 选择理由：
  - Docling：版面/结构提取能力强
  - PaddleOCR：中文扫描病历识别更稳
  - OCRmyPDF：补充文本层，便于后续检索

### 检索层
- PostgreSQL FTS（BM25）+ Qdrant（向量）+ Rerank
- 选择理由：医学场景需要关键词精确匹配 + 语义召回双通道。

### 输出约束
- Pydantic + Instructor
- 选择理由：强制结构化输出，减少模型漂移，确保报告字段一致。

### 可观测与评估
- Langfuse + Ragas
- 选择理由：可追踪、可评估、可定位错误来源（抽取/检索/推理）。

### 前端
- Next.js + Ant Design
- 选择理由：管理端开发效率高，用户端复用方便。

---

## 4.2 核心运行流程（LangGraph）

1. 病历上传
2. 文档解析/OCR
3. 分层切块（页/段/语义片段 + 坐标ID）
4. 双索引构建（BM25 + 向量）
5. 病历事实抽取（patient_facts）
6. 加载已发布 skill_version
7. 规则执行（触发条件匹配）
8. 指南/文献检索与重排
9. 证据锚点绑定（doc/version/page/para）
10. 报告生成（含风险分级与“无法判断”分支）
11. 审计落库（可复现）

---

## 4.3 Tool Calling（Qwen3 32B）

### 必须开启工具调用的节点
1. 事实抽取（长文档分段读取与检索）
2. Skill 编译与校验
3. 证据检索
4. 证据绑定
5. 审计写入

### 内部最低工具接口（系统自定义）
- `search_chunks(query, filters)`：混合检索
- `get_chunk(chunk_id)`：获取段落全文与坐标
- `validate_skill_dsl(dsl)`：DSL 合法性校验
- `run_rule(rule, patient_facts)`：规则执行
- `bind_evidence(finding_id, chunk_ids)`：结论绑定证据
- `write_audit(run_payload)`：审计入库

说明：以上为项目内部 API 能力接口，不是第三方固定函数名。

---

## 4.4 Skill 机制（药师可维护）

- 输入：药师自然语言 + 模板
- 系统：自动编译为结构化 DSL 草案
- 门禁：发布前必须通过 schema 校验 + 沙箱试跑
- 发布策略：draft -> published -> rollback

设计原则：
**自由写作 + 自动编译 + 强制校验 + 发布门禁**

---

## 4.5 报告输出要求（强约束）

每条结论至少包含：
- 结论类型（合理/不合理/待核实/无法判断）
- 风险等级
- 触发条件
- 推理链路
- 证据锚点（文档名、版本、页码、段落ID、原文摘录）

硬规则：
**没有证据锚点的结论，不允许进入最终报告。**

---

## 4.6 审计与可复现

每次运行必须记录：
- `skill_version`
- `kb_snapshot_id`
- `model_name / model_version`
- `prompt_hash`
- `retrieval_trace`
- `final_report_hash`

---

## 5. Phase 2（增强规划）

## 5.1 Phase 2A：接入 QMD（检索增强）

定位：检索增强引擎 / 对照引擎

接入方式：
- 与 Phase 1 的 PG+Qdrant 并行 A/B
- 按 skill 或任务类型切流对比

目标：
- 提升段落级证据命中率
- 控制错引率
- 保持可接受时延

---

## 5.2 Phase 2B：接入 OpenViking（上下文治理增强）

定位：上下文/技能资产组织层（非主执行引擎）

接入方式：
- 治理 skills、资源、上下文目录
- 与 LangGraph 主流程协同，不替代主流程

目标：
- 提升多技能、多文献场景下的组织能力
- 降低后续病种扩展复杂度

---

## 5.3 Phase 2 验收标准（建议）

1. 证据命中率较 Phase 1 提升（建议目标 +8%~15%）
2. 错引率不升高（最好下降）
3. P95 延迟可控
4. 管理复杂度不过度上升

---

## 6. 为什么这套方案能应对“百页病历 + 大量指南”

核心不是“换一个RAG工具”，而是采用分层工程化路径：

1. 先事实抽取，再规则点评
2. 双索引检索 + 重排
3. 结论与证据强绑定
4. 全链路版本与审计

这样可以把问题拆解为可验证模块，避免黑盒问答式失控。

---

## 7. 后续讨论约定

后续提到“药学点评项目”时，默认以以下文档为沟通基线：

- `projects/pharmacy-review-mvp/BASELINE.md`
- `projects/pharmacy-review-mvp/PHASE1_PHASE2_MASTER_PLAN.md`（本文）

新增决策建议追加 ADR 文档并标注日期。


## 口径锁定（2026-02-19）
1. `run.status`：`queued|running|success|failed|blocked`。
2. `report.final_outcome`：`normal|insufficient_info`。
3. `review_types`：`stroke_medication_review`、`pneumonia_medication_review`、`ppi_medication_review`、`antibiotic_medication_review`。
4. 无证据策略：非 `insufficient_info` 结论无证据则 `blocked`；`insufficient_info` 可无证据。
