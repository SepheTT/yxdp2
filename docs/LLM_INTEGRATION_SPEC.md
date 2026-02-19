# LLM 集成与应用专项说明（LLM_INTEGRATION_SPEC）

更新时间：2026-02-19
适用项目：Pharmacy Review MVP（药学点评）

---

## 1. 文档目标

本文件专门说明本项目中 LLM 的集成方式、调用边界、工程约束与质量门禁，避免“只见架构不见模型落地”。

---

## 2. 总体策略

### 2.1 单模型优先（Phase 1）
- 主模型：**Qwen3 32B**
- 理由：在成本可控前提下，兼顾中文理解、工具调用能力与结构化输出能力。

### 2.2 非端到端黑盒
LLM 不直接“读完整病历+完整指南后给答案”，而是嵌入 LangGraph 节点中受控执行。

核心思想：
- 先抽取结构化事实（patient_facts）
- 再按 skill 规则判定
- 再绑定证据并生成报告

---

## 3. LLM 在流程中的职责分工

## 3.1 关键职责
1. **病历事实抽取**（长文档分段）
2. **Skill 编译**（药师自然语言 -> DSL 草案）
3. **证据候选重排/筛选**
4. **报告结构化生成**

## 3.2 非职责（不要让 LLM 单独决定）
1. 证据是否存在（必须依赖检索结果与坐标）
2. 审计写入（必须由后端服务落库）
3. 发布门禁（由系统规则控制）

---

## 4. Tool Calling 约束

## 4.1 必开节点
以下节点必须启用 tool calling：
- `extract_patient_facts`
- `load/validate skill`
- `retrieve_evidence`
- `bind_evidence`
- `audit_persist`

## 4.2 禁止裸输出场景
- 任何涉及 evidence 的结论，必须通过工具获取并绑定证据坐标。
- 任何运行状态更新，必须通过系统 API/服务写入，不由模型“口头声明成功”。

---

## 5. Prompt 分层设计

建议按三层组织 prompts：

1. **System Layer**（稳定规则）
   - 安全边界
   - 输出结构要求
   - 无证据不出结论

2. **Task Layer**（节点任务）
   - 当前节点目标
   - 输入字段说明
   - 允许调用的工具清单

3. **Context Layer**（动态上下文）
   - patient_facts
   - skill_version
   - 检索到的证据片段

推荐目录：
- `backend/app/llm/prompts/system/`
- `backend/app/llm/prompts/tasks/`
- `backend/app/llm/prompts/templates/`

---

## 6. 结构化输出规范

统一采用 Pydantic Schema 约束。

重点字段：
- `finding_type`: reasonable/unreasonable/to_verify/insufficient_info
- `risk_level`: high/medium/low
- `trigger_conditions[]`
- `reasoning_path`
- `recommendation`
- `evidence_refs[]`（必须可映射到 doc/version/page/para）

规则：
- 非 `insufficient_info` finding 若 `evidence_refs=[]` -> 标记 blocked

---

## 7. 运行参数建议（Qwen3 32B）

- `temperature`: 0.1（规则/审计场景）
- `top_p`: 0.9
- `max_tokens`: 2000（报告场景可到 3000）
- `timeout`: 30~60s（节点级）
- `retry`: 1~2 次（按节点类型）

检索相关：
- `retrieve_top_k`: 30
- `rerank_top_n`: 8
- `min_evidence_score`: 0.35（数据驱动再调）

---

## 8. 错误处理与降级

## 8.1 常见错误
- 工具调用超时
- 结构化输出不合法
- 证据召回不足
- 文档解析质量差

## 8.2 处理策略
1. 节点重试（有限次数）
2. 输出降级为 `insufficient_info`
3. 若出现“非 insufficient_info 且无证据” -> `status=blocked`
4. 始终执行 `audit_persist` 记录失败原因

---

## 9. 可观测性与评估

## 9.1 观测（Langfuse）
记录：
- prompt 版本
- 模型参数
- tool 调用链
- token/时延
- 节点失败原因

## 9.2 评估（Ragas + 自定义集）
建议持续跟踪：
- 证据命中率
- 错引率
- 幻觉率
- 结论一致性
- insufficient_info 合理性

---

## 10. 与现有文档关系

本文件是以下文档的 LLM 专项补充：
- `PHASE1_PHASE2_MASTER_PLAN.md`
- `LANGGRAPH_NODE_SPEC.md`
- `API_MAPPING_SPEC.md`
- `DB_DDL_DRAFT.sql`

若后续引入多模型策略（Phase 2+），请在本文件新增“模型路由策略”章节。

---

## 11. 交付给其他模型时的最小提示词

> 请按 `LLM_INTEGRATION_SPEC.md` 实现 Qwen3 32B 的受控调用链。禁止黑盒端到端结论生成。必须遵守：非 insufficient_info finding 无证据即 blocked；所有关键节点必须 tool-calling；所有运行必须审计落库。
