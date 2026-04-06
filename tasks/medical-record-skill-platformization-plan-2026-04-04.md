# 病历类 Skill（技能）平台化与混合执行架构改造方案（2026-04-04）

## 1. Summary（摘要）

本方案的目标，不是重写某一条旧 `skill（技能）`，而是把“病历类 `skill（技能）` 的公共底座”平台化，同时保留旧版长病历处理能力，并让新旧两种模式在统一产品面上可见、可配、可运行、可对比。

本方案解决四个核心问题：

1. 以后不同医院、科室、专家可以继续创建各自独立的病历类 `skill（技能）`
2. 这些独立 `skill（技能）` 不再重复实现病历读取、长文切分、事实抽取、结果组装等基础设施
3. 旧版 `bingli-zhikong-new（病历质控 new）` 以及其它 legacy（旧版）病历 `skill（技能）` 继续可运行，不被新架构破坏
4. 任何新增后端能力必须同步落到前端创建页、编辑页、运行页、结果页，不再出现“后台有、前台没有”的半成品能力

方案采用：

- 独立 `skill（技能）`，不做一个 `skill（技能）` 多 `profile（配置档）`
- 共享病历底座引擎，不共享固定底座结果
- `section_schema（文书切分方案）` 与 `facts_contract（事实契约）` 解耦，但通过 `semantic_roles（语义角色）` 联动
- `rule_assets（规则资产）` 继续一等资源化
- `report_template（报告模板）` 版本化
- 创建时采用“规则骨架 + `LLM（大模型）` 建议 + 结构化合并 + 强校验 + 人工定稿”的混合生成机制

---

## 2. Goals（目标）

### 2.1 业务目标

1. 建立病历类 `skill（技能）` 的统一公共底座，覆盖：
   - 病历读取
   - OCR（光学字符识别）文本处理
   - chunk（切块）
   - section（文书分段）
   - `patient_facts（患者事实）`
   - `clinical_typing（临床归纳）`
   - `missing_critical_info（关键信息缺口）`
   - `derived_views（派生视图）`
   - evidence retrieval（证据检索）
   - report assembly（报告组装）
2. 支持不同医院、科室、专家创建独立病历类 `skill（技能）`
3. 让病历质控、用药点评、病历分析、药历生成等病历类场景共用底座，但保留各自临床策略差异
4. 将旧版长病历 `section（文书分段）` 与 checklist（检查表）能力平台化，而不是废弃
5. 让医生或非技术业务作者可以通过“点选少量配置项 + 自然语言描述业务目标与专业特色”的方式，生成一条可运行的病历类 `skill（技能）` 草稿，而不是被迫直接编辑底层技术结构

### 2.2 工程目标

1. 明确 `section_schema（文书切分方案）`、`facts_contract（事实契约）`、`rule_binding（规则绑定）`、`report_template（报告模板）` 的真源与版本快照
2. 建立前后端完整可用链路：
   - 创建页
   - 编辑工作台
   - 运行页
   - 结果页
   - 必要的管理页
3. 保证旧版病历类 `skill（技能）` 向后兼容
4. 为首批平台版病历类 `skill（技能）` 提供迁移与对照验证路径
5. 建立双层产品形态：
   - `Doctor Mode（医生模式）`
   - `Authoring Mode（创作模式）`
   让默认使用路径面向临床用户，而不是只面向技术作者

---

## 3. Non-Goals（非目标）

本期明确不做：

1. 不做一个 `skill（技能）` 下挂多 `profile（配置档）` 的复杂分支模型
2. 不强制把所有旧版 deep-agent（深度代理）/ bundle（资源包）型病历 `skill（技能）` 立即迁移到新架构
3. 不在本期做“医院级 preset（预设模板）”后台可视化维护平台
4. 不在本期做所有专科的 facts extension（事实扩展包）全覆盖，只做第一批标准扩展
5. 不在本期发明第三种 `runner（运行器）` 类型；仍只保留 `case（病例型）` 与 `general（通用型）`
6. 不把自然语言说明直接当运行真源；最终真源必须是结构化版本快照

---

## 4. Locked Decisions（已锁定决策）

以下决策在本方案内视为已定稿，不再反复摇摆：

1. 不同医院、科室、专家之间，采用独立 `skill（技能）`
2. 不做一个 `skill（技能）` 多 `profile（配置档）`
3. 共享底座引擎，但不共享固定底座结论
4. `section_schema（文书切分方案）` 在创建/编辑时生成草稿，发布时冻结为版本快照，运行时不动态生成
5. 不为所有方向预建 1000 个 preset（预设模板）；采用少量 base preset（基础预设） + overlay（叠加模板） + local override（本地覆盖）
6. `semantic_roles（语义角色）` 作为 `section_schema（文书切分方案）` 与 `facts_contract（事实契约）` 之间的中间层
7. `skill_config（技能配置）` 只放声明与绑定，不承载大块复杂定义
8. 病历类新增能力必须同步有前端入口和展示链路，不接受纯后端能力挂账
9. 旧版 `bingli-zhikong-new（病历质控 new）` 必须继续可运行
10. 病历类 `skill（技能）` 的默认创建入口必须优先服务 `Doctor Mode（医生模式）`；`section_schema（文书切分方案）`、`facts_contract（事实契约）`、`report_template（报告模板）` 这类底层结构默认不直接暴露给医生

---

## 5. Current-State Diagnosis（现状诊断）

### 5.1 已有平台能力

当前代码已具备这些可复用能力：

- `workflow（工作流）` 已具备：
  - `parse_pdf（解析 PDF）`
  - `chunk_and_index（切块与索引）`
  - `extract_patient_facts（抽取患者事实）`
  - `extract_clinical_facts_v1（抽取临床事实）`
  - `derive_skill_views（生成技能派生视图）`
  - `run_skill_reasoning（运行技能推理）`
  - `retrieve_evidence（检索证据）`
- 代码位置：
  - `backend/app/graph/workflow.py`
  - `backend/app/graph/nodes/load_skill_version.py`
  - `backend/app/graph/nodes/extract_patient_facts.py`
  - `backend/app/graph/nodes/extract_clinical_facts_v1.py`
  - `backend/app/graph/nodes/derive_skill_views.py`
  - `backend/app/graph/nodes/run_skill_reasoning.py`

### 5.2 已有旧版病历质控能力

旧版 `bingli-zhikong-new（病历质控 new）` 已具备高价值能力：

- 长病历 section（文书分段）识别
- 按文书类型挂 checklist（检查表）
- batch（批次）化审核
- 结果完整性校验
- 报告组装

主要文件：

- `storage/skill-templates/bingli-zhikong-new/SKILL.md`
- `storage/skill-templates/bingli-zhikong-new/scripts/scan_structure.py`
- `storage/skill-templates/bingli-zhikong-new/scripts/assemble_report.py`
- `storage/skill-templates/bingli-zhikong-new/scripts/checklists/*.json`

已确认：

1. 质控标准主要在 checklist JSON（检查表 JSON）中
2. `scan_structure.py（文书切分脚本）` 主要负责文书识别、切段、batch（批次）组织
3. `assemble_report.py（报告组装脚本）` 主要负责结果合并、完整性校验、报告拼装
4. `SKILL.md（技能说明）` 主要约束执行流程与判断规则

### 5.3 当前不足

1. 旧版长病历处理能力仍锁在 bundle（资源包）里，不能被其它病历类 `skill（技能）` 直接复用
2. 新平台已有 `patient_facts（患者事实）` 等能力，但缺少可定制的病历类 authoring（创作）框架
3. 前端当前只能配置一部分 `skill_config（技能配置）`，病历类底座设计没有完整可视化入口
4. 运行页和结果页对病历底座、文书切分、事实构建、规则绑定等信息展示不完整

---

## 6. Target Architecture（目标架构）

### 6.1 产品对象模型

未来病历类 `skill（技能）` 采用：

`独立 skill（独立技能） = 公共病历底座引擎 + 本技能底座策略 + 临床规则 + 报告模板 + 验证样例`

其中：

- 公共病历底座引擎由平台维护
- 本技能底座策略由每条 `skill（技能）` 独立定义和版本化
- 临床规则与知识可各自绑定

### 6.2 四层分层模型

#### Layer 1（第一层）：Case Substrate Engine（病例底座引擎）

平台统一维护：

- parse（解析）
- chunk（切块）
- section engine（文书切分引擎）
- facts extraction engine（事实抽取引擎）
- derived view engine（派生视图引擎）
- evidence retrieval（证据检索）
- report assembly framework（报告组装框架）

#### Layer 2（第二层）：Skill Substrate Strategy（技能底座策略）

每条病历类 `skill（技能）` 独立定义：

- `section_schema（文书切分方案）`
- `semantic_roles（语义角色）`
- `facts_contract（事实契约）`
- `derived_views（派生视图）`
- `rule_binding（规则绑定）`
- `report_template（报告模板）`

#### Layer 3（第三层）：Clinical Logic（临床逻辑）

每条 `skill（技能）` 独立维护：

- `rule_assets（规则资产）`
- `reference_kb（参考知识库）`
- 本院规则说明
- 本科室策略
- 专家偏好
- 判定策略

#### Layer 4（第四层）：Experience Layer（交互体验层）

前端完整覆盖：

- 创建工作台
- 编辑工作台
- 运行页
- 结果页
- 预设与资产管理入口

### 6.3 Runtime Lane（运行通道）定稿

本方案明确锁定两条运行通道：

#### `legacy_chart_skill（旧版病历技能）`

典型特征：

- `runtime_mode=deep_agent（深度代理运行模式）`
- `execution_protocol=tool_runtime_v1（工具运行协议）`
- 依赖 bundle（资源包）内脚本与 checklist（检查表）
- 典型代表：`bingli-zhikong-new（病历质控 new）`

运行路径：

- 继续走现有 deep-agent（深度代理）/ sandbox（沙箱）执行路径
- 不进入 `workflow.py（工作流）` 的 LangGraph（图工作流）主链路

#### `platform_chart_skill（平台版病历技能）`

本期定稿：

- `skill_scope=case（病例型）`
- `execution_profile=medical_strict（医疗严格执行画像）`
- `runtime_mode=default（默认运行模式）`

说明：

1. 本期平台版病历技能不采用 `runtime_mode=deep_agent（深度代理运行模式）`
2. 本期平台版病历技能进入现有 `case workflow（病例工作流）` 主链路
3. 因此前后兼容切分点在 `skill_run_router_service.py（技能运行路由服务）` 进入运行器之前，而不是在 `workflow.py（工作流）` 内部再做 legacy（旧版）/ platform（平台版）条件分流

后续如果未来引入“平台版病历技能也允许 deep-agent（深度代理）运行模式”的需求，才需要在同一运行通道内再做更细分流；该能力不属于本期范围。

---

## 7. Core Runtime Objects（核心运行对象）

### 7.1 `section_schema（文书切分方案）`

作用：

- 定义识别哪些文书
- 如何匹配标题
- 如何切段
- 哪些文书必需
- 哪些文书多实例
- 每类文书承担哪些 `semantic_roles（语义角色）`

不是简单的“标题列表”，而是完整文书结构策略。

#### 建议结构

```json
{
  "schema_id": "chart_qc_inpatient_v1",
  "extends": ["inpatient_cn_base_v1", "chart_qc_overlay_v1"],
  "sections": [
    {
      "section_type": "入院记录",
      "required": true,
      "multi_instance": false,
      "matchers": {
        "keywords": ["入院记录", "住院记录", "入院病历"],
        "regex": [],
        "exclude_patterns": []
      },
      "semantic_roles": ["history_source", "diagnosis_source"],
      "focus_weight": 0.9
    }
  ],
  "split_policy": {
    "dedupe_window_chars": 50,
    "min_section_chars": 100,
    "merge_short_into_previous": true
  }
}
```

### 7.2 `semantic_roles（语义角色）`

`semantic_roles（语义角色）` 不绑定具体医院文书名，只表达下游语义作用。

#### `semantic_roles（语义角色）` v1

- `history_source（病史来源）`
- `timeline_source（时间线来源）`
- `diagnosis_source（诊断来源）`
- `medication_source（用药来源）`
- `lab_source（检验来源）`
- `imaging_source（影像来源）`
- `pathology_source（病理来源）`
- `endoscopy_source（内镜来源）`
- `procedure_source（操作来源）`
- `discharge_source（出院来源）`
- `consent_source（同意书来源）`
- `form_source（表单来源）`

### 7.3 `facts_contract（事实契约）`

作用：

- 声明这条 `skill（技能）` 需要哪些标准事实能力
- 声明启用哪些 facts extension（事实扩展包）
- 声明哪些字段是必需的
- 声明缺失时是 warning（警告）还是 blocker（阻断）

#### 设计原则

1. 固定主干
2. 扩展可选
3. 私有补充受限
4. 不允许每条 `skill（技能）` 重写公共事实结构

#### 固定主干

- `patient_facts（患者事实）`
- `clinical_facts（临床事实）`

补充说明：

1. `patient_facts（患者事实）` 与 `clinical_facts（临床事实）` 在本方案中继续沿用现有全文提取逻辑，是 `section-agnostic（与文书分段无关）` 的公共核心事实
2. 换言之，`section_schema（文书切分方案）` 不直接改变这两类核心事实的提取边界
3. `section-aware（感知文书分段）` 的能力只在：
   - `document_structure_facts（文书结构事实）`
   - `extension_facts（扩展事实）`
   - checklist（检查表）/ section（文书）级执行
   层提供
4. 如果某条技能希望“只关注特定文书中的诊断或用药”，该需求应通过 `extension_facts（扩展事实）` 或 `section（文书）` 级规则来实现，而不是改写 `patient_facts（患者事实）` 主干

#### 标准扩展包 v1

- `document_structure_facts（文书结构事实）`
- `medication_context_facts（用药上下文事实）`
- `neurology_facts（神经领域事实）`
- `gastro_facts（消化领域事实）`
- `infection_facts（感染领域事实）`
- `discharge_facts（出院领域事实）`

#### 私有扩展约束

仅允许在：

- `skill_facts（技能私有事实）`

命名空间下补充，避免污染平台公共主干。

#### 建议结构

```json
{
  "base_schema": "case_core_v1",
  "enabled_extensions": [
    "medication_context_facts_v1",
    "gastro_facts_v1",
    "discharge_facts_v1"
  ],
  "required_fields": [
    "patient_facts.medications",
    "patient_facts.lab_results",
    "clinical_facts.clinical_typing"
  ],
  "soft_required_fields": [
    "extension_facts.gastro_facts.endoscopy_summary"
  ],
  "skill_extensions_enabled": true
}
```

### 7.4 `rule_binding（规则绑定）`

作用：

- 定义这条 `skill（技能）` 默认绑定哪些 `rule_collections（规则集）`
- 是否允许运行时选择规则
- 规则选择策略是 merge（合并）还是 replace（替换）

注意：

- `rule_assets（规则资产）` 继续是独立一等资源
- `skill（技能）` 只存引用关系和选择策略，不存规则正文

### 7.5 `report_template（报告模板）`

作用：

- 定义 findings（结论）如何组织
- 定义报告章节结构
- 定义面向药师 / 医生 / 质控员的输出风格

它必须版本化，不能依赖一个共享活模板。

---

## 8. Source of Truth（真源）与存储设计

### 8.1 总原则

不把所有复杂对象都塞进 `skill_config（技能配置）`。

- `skill_config（技能配置）` 负责声明和绑定
- 大对象采用独立 JSON column（独立 JSON 列）作为版本快照
- 运行时只认 `skill_version（技能版本）` 快照

### 8.2 `skill_versions（技能版本表）` 新增字段

建议新增：

- `section_schema_json`
- `facts_contract_json`
- `report_template_json`
- `authoring_meta_json`

说明：

- `section_schema_json（文书切分方案快照）`：这条版本实际生效的 section（文书）方案
- `facts_contract_json（事实契约快照）`：这条版本实际生效的事实契约
- `report_template_json（报告模板快照）`：这条版本实际生效的报告模板
- `authoring_meta_json（创作元信息）`：记录来源信息，例如：
  - 来自哪个 preset（预设）
  - 哪些内容由 generator（生成器）生成
  - 哪些内容由人工 override（覆盖）

### 8.3 `skill_config_json（技能配置）` 保留职责

继续存放“小而关键的声明”：

- `required_case_views`
- `required_assets`
- `run_contract`
- `derived_views`
- `rule_binding`
- `ui_manifest`

不再让它承担：

- 完整 `section_schema（文书切分方案）`
- 完整 `facts_contract（事实契约）`
- 完整 `report_template（报告模板）`

### 8.4 平台预设注册表

V1（第一期）不新建数据库表维护预设，优先采用 repo（仓库）内版本化 JSON 资源：

- `backend/app/chart_platform/presets/sections/*.json`
- `backend/app/chart_platform/presets/facts/*.json`
- `backend/app/chart_platform/presets/reports/*.json`
- `backend/app/chart_platform/presets/roles/semantic_roles_v1.json`

好处：

1. 可 review（评审）
2. 可版本化
3. 可随代码发布
4. 先降低平台配置系统复杂度

### 8.5 文书切分缓存

新增建议表：

- `case_document_sections`

建议字段：

- `case_id`
- `case_version`
- `section_schema_hash`
- `sections_json`
- `summary_json`
- `status`
- `source_run_id`
- `created_at`
- `updated_at`

缓存键采用：

`case_id + case_version + section_schema_hash`

原因：

- 不同 `skill（技能）` 的 `section_schema（文书切分方案）` 可能不同
- 不能假设所有病历类 `skill（技能）` 共享同一份 section（文书分段）结果

#### Invalidation（失效）策略

本期定稿采用“无主动回收、靠版本与哈希自然失效”的简单策略：

1. 病例文件变化、病例上下文变化导致 `case_version（病例版本）` 递增时，天然命中新缓存键
2. `section_schema_hash（文书切分方案哈希）` 不对草稿做哈希，而是对“展开 `extends（继承链）` 后的最终生效 schema（方案快照）”做哈希
3. 因此：
   - 若 preset（预设）内容变化，但某条技能未重新发布新版本，则旧版本继续命中旧哈希，结果保持稳定
   - 若技能基于新 preset（预设）重新发布，则展开后的 schema（方案快照）变化，哈希也变化，自然产生新缓存
4. 本期不做同步删除旧缓存；旧缓存按后台清理任务或 TTL（存活时间）回收即可

#### 写入时机与状态机

为避免“半失败运行把坏的 section（文书）结果缓存住”，`case_document_sections（文书切分缓存表）` 需带：

- `status（状态）`
  - `pending（处理中）`
  - `ready（可复用）`
  - `failed（失败）`

规则：

1. `build_document_sections（构建文书分段）` 初次写入时记录为 `pending（处理中）`
2. 只有当 section（文书）构建本身完成、且结构校验通过时，才提升为 `ready（可复用）`
3. 缓存命中只允许复用 `ready（可复用）` 记录
4. 若 section（文书）构建阶段异常，则标记为 `failed（失败）`
5. 如果后续 reasoning（推理）阶段失败，但 section（文书）构建已通过，允许这次 section（文书）缓存继续保留为 `ready（可复用）`

#### Invalidation（失效）策略

本期定稿采用“无主动回收、靠版本与哈希自然失效”的简单策略：

1. 病例文件变化、病例上下文变化导致 `case_version（病例版本）` 递增时，天然命中新缓存键
2. `section_schema_hash（文书切分方案哈希）` 不对草稿做哈希，而是对“展开 `extends（继承链）` 后的最终生效 schema（方案快照）”做哈希
3. 因此：
   - 若 preset（预设）内容变化，但某条技能未重新发布新版本，则旧版本继续命中旧哈希，结果保持稳定
   - 若技能基于新 preset（预设）重新发布，则展开后的 schema（方案快照）变化，哈希也变化，自然产生新缓存
4. 本期不做同步删除旧缓存；旧缓存按后台清理任务或 TTL（存活时间）回收即可

### 8.6 事实缓存

本期采用“双层事实”：

#### 公共稳定层

继续使用：

- `case_structured_facts（病例结构化事实表）`

存：

- `patient_facts（患者事实）`
- `clinical_facts（临床事实）`

这是共享 `case_core（病例核心底座）`。

#### 技能扩展层

`extension_facts（扩展事实）` 与 skill-specific（技能特定）派生结果，先按 run-local（单次运行本地）处理，不在本期落成独立长期公共真源。

原因：

- 先避免把技能差异过早固化成全平台共享事实
- 同时保留后续缓存扩展空间

### 8.7 运行上下文快照

建议给 `review_runs（运行表）` 增加：

- `execution_context_json`

用于结果页和运行页展示轻量运行上下文摘要，例如：

- 命中的 section（文书）统计
- 启用的 facts extension（事实扩展包）
- 命中的 `rule_collections（规则集）`
- 是否走 legacy（旧版）兼容路径
- `derived_views（派生视图）` 摘要

---

## 9. Draft Generation（草稿生成）机制

### 9.1 总体策略

采用四段式生成链路：

1. `Intent Normalization（意图归一）`
2. `Rule-based Skeleton Assembly（规则骨架拼装）`
3. `LLM-guided Recommendation（大模型建议补全）`
4. `Structured Merge + Validation（结构化合并与校验）`

### 9.2 `Intent Normalization（意图归一）`

输入：

- 自然语言目标描述
- 任务类型
- 专科方向
- 目标用户
- 已选择资产

输出：

一个中间意图对象，例如：

```json
{
  "task_family": "medication_review",
  "clinical_focus": ["ppi", "gastroprotection"],
  "target_users": ["pharmacist"],
  "case_scope": "inpatient",
  "local_policy_present": true,
  "expected_output_style": "actionable_review"
}
```

### 9.3 `Rule-based Skeleton Assembly（规则骨架拼装）`

由规则系统稳定生成：

- 默认 `section_schema（文书切分方案）`
- 默认 `semantic_roles（语义角色）`
- 默认 `facts_contract（事实契约）`
- 默认 `derived_views（派生视图）`
- 默认 `run_contract（运行契约）`
- 默认 `report_profile（报告输出方案）`

### 9.4 `LLM-guided Recommendation（大模型建议补全）`

只用于补建议，不直接产出运行真源：

- 推荐重点文书
- 推荐 facts extensions（事实扩展包）
- 推荐规则方向
- 推荐报告风格
- 推荐本地策略注意点

### 9.5 `Structured Merge + Validation（结构化合并与校验）`

把规则骨架与 `LLM（大模型）` 建议合并后，做强校验，例如：

1. 启用了 `gastro_facts（消化领域事实）` 却没有 `endoscopy_source（内镜来源）` 或足够的 `history_source（病史来源）`
2. 绑定了用药规则却没有 `medication_source（用药来源）`
3. 报告模板需要输出建议动作，但规则层没有对应建议槽位
4. 病历质控模式下缺少关键文书覆盖

### 9.6 人工定稿原则

人工确认不是简单“是/否”。

需要同时支持：

1. 结构化配置
2. 自然语言本地策略说明
3. 系统生成草稿后的人工编辑和确认

最终运行真源只认结构化版本快照，不直接使用自然语言原文。

---

## 10. Frontend Design（前端设计）

## 10.1 双层产品模式

本方案明确要求病历类 `skill（技能）` 的前端不是单一技术创作页，而是双层产品形态：

### `Doctor Mode（医生模式）`

默认面向：

- 医生
- 药师
- 质控员
- 病案管理人员
- 非技术实施人员

目标：

1. 让用户不需要理解：
   - `section_schema（文书切分方案）`
   - `semantic_roles（语义角色）`
   - `facts_contract（事实契约）`
   - `report_template（报告模板）`
2. 只通过以下信息完成草稿生成：
   - 任务类型
   - 专科 / 专题方向
   - 自然语言业务目标
   - 本院 / 本科室 / 本专家特色
   - 规则 / 资料 / 示例病例上传
   - 少量高层开关与输出偏好
3. 让用户得到一条“可运行草稿”，而不是一堆底层技术对象

默认应展示的概念：

- 这条技能是做什么的
- 审核 / 分析哪些内容
- 重点看哪些文书
- 依赖哪些资料与规则
- 会输出什么样的报告
- 当前还有哪些信息没补齐

默认不应展示的概念：

- 原始 `JSON（结构文本）`
- 文书 matcher（匹配器）细节
- 字段路径级的 `required_fields（必需字段）`
- 底层哈希、缓存与版本快照技术细节

### `Authoring Mode（创作模式）`

面向：

- 技术实施人员
- 平台作者
- 高级运营
- 需要做深度调优的专家作者

目标：

1. 提供底层结构化精修能力
2. 在医生模式生成草稿后，允许进一步修正：
   - `section_schema（文书切分方案）`
   - `facts_contract（事实契约）`
   - `rule_binding（规则绑定）`
   - `report_template（报告模板）`
3. 保持与 `Doctor Mode（医生模式）` 同一条草稿 / 版本链路，而不是两套割裂数据

### 两种模式的关系

1. `Doctor Mode（医生模式）` 是默认入口
2. `Authoring Mode（创作模式）` 是高级入口
3. `Doctor Mode（医生模式）` 产生的草稿，必须可以无损切换到 `Authoring Mode（创作模式）`
4. `Authoring Mode（创作模式）` 修改后的结构化结果，也必须能回流到 `Doctor Mode（医生模式）` 的摘要视图与发布校验中
5. 最终发布真源只有一套：版本快照；不存在“医生模式一套配置、创作模式另一套配置”

### 模式切换交互定稿

本方案不采用一个全局的 `Doctor / Authoring（医生 / 创作）` 大切换开关去整体切页。

定稿方案：

1. 默认整页以 `Doctor Mode（医生模式）` 渲染
2. 每个分区各自提供：
   - `显示详细配置（Show detailed config，显示详细配置）`
   - `隐藏详细配置（Hide detailed config，隐藏详细配置）`
   的独立展开入口
3. 医生可以只在某一个分区临时展开高级细节，而不需要切换整页模式
4. 技术作者可通过“全部展开高级配置”的快捷入口进入高强度精修状态
5. 右侧摘要与发布校验始终是统一的，不因分区展开状态分裂

这样可以保证：

- 医生大部分时间停留在业务语言层
- 高级作者只在需要的分区进入底层结构
- 两种模式不是两套页面，而是同一工作台上的两层深度

## 10.2 硬要求

本方案要求：

1. 任何新增病历类能力，必须同步有前端入口
2. 不接受仅后端实现、前端不可见不可用的交付
3. 创建页、编辑页、运行页、结果页必须形成完整闭环

### 10.3 入口设计

修改：

- `frontend/src/app/(admin)/skill-studio/page.tsx`

新增一张卡片：

- `病历类 Skill 工作台`

建议新增路由：

- `frontend/src/app/(admin)/skill-studio/chart/page.tsx`
- `frontend/src/app/(admin)/skill-studio/chart/[skillId]/page.tsx`

说明：

- 通用 `prompt（提示词）` 编辑器继续保留
- 病历类 `skill（技能）` 使用独立工作台，避免把复杂病历能力挤进普通技能编辑器
- 现有 `frontend/src/components/skill-editor/SkillEditorPage.tsx` 需增加：
  - 若当前 `skill_scope=case` 且命中病历类能力，则显示“打开病历工作台”的入口

### 10.4 创建工作台 `Chart Skill Workbench（病历技能工作台）`

这是一个单页完整编辑工作台，不是纯 `wizard（向导）`，也不是纯大表单。

推荐形态：

- 顶部：草稿生成入口
- 左侧：锚点目录
- 中间：6-8 个主分区
- 右侧：全局摘要、校验与发布阻断

工作台内部再分为两层视图：

1. `Doctor Mode（医生模式）`
   - 默认展开
   - 以业务语言组织
   - 以摘要和高层配置为主
2. `Authoring Mode（创作模式）`
   - 明确标记为高级模式
   - 展示底层结构化对象
   - 支持精细编辑

要求：

1. 医生模式下，用户必须能完成从“目标表达”到“生成可运行草稿”的主路径
2. 创作模式下，用户才需要面对底层结构与精修控件
3. 两种模式共享同一份草稿状态与发布校验
4. `Milestone A（里程碑 A）` 阶段的医生模式是“业务语言 + 手动高层配置”的中间态
5. `Milestone B（里程碑 B）` 阶段的医生模式才是“少量点选 + 自然语言说明 -> 自动生成可运行草稿”的目标态

#### 分区 1：`Intent（意图）`

内容：

- 任务类型
- 专科方向
- 面向角色
- 技能目标自然语言描述
- 本地策略说明

交互：

- 自然语言输入框
- 若干结构化辅助选择项

`Doctor Mode（医生模式）` 下，这一分区必须成为第一视觉焦点；用户可以先不接触任何底层结构。

#### 分区 2：`Input Assets（输入资产）`

内容：

- `rule_assets（规则资产）`
- `reference_kb（参考知识库）`
- 示例病例
- 现有模板文件
- 本地上传资料

#### 分区 3：`Draft Generator（草稿生成器）`

交互：

- “生成病历技能草稿”
- “重新生成建议”

生成后展示摘要卡：

- 已识别的任务家族
- 建议重点文书
- 建议事实扩展
- 建议规则方向
- 建议报告风格

`Doctor Mode（医生模式）` 下，系统生成的是“医生可读摘要”，而不是直接展示底层 `JSON（结构文本）`。

#### 分区 4：`Case Reading（病例读取）`

对应：

- `section_schema（文书切分方案）`
- `semantic_roles（语义角色）`

展示：

- 会识别哪些文书
- 哪些文书必需
- 是否多实例
- 每类文书承担哪些角色

交互：

- 文书卡片列表
- 高级模式下才显示 matcher（匹配器）细节

要求：

- 医生模式只显示“重点看哪些文书、哪些必需、当前是否缺失”
- 创作模式才允许编辑 matcher（匹配器）与细粒度分段策略
- `CaseReadingPanel（病例读取面板）` 的第一优先级交付物必须是医生模式下的文书卡片视图，而不是先交一个结构化编辑器再补医生视图

#### 分区 5：`Fact Building（事实构建）`

对应：

- `facts_contract（事实契约）`
- `facts extensions（事实扩展包）`
- `derived_views（派生视图）`

展示：

- 基础事实主干
- 已启用扩展包
- 必需字段
- 软必需字段
- 派生视图列表

要求：

- 医生模式只显示“系统会自动抽哪些关键信息”
- 创作模式才暴露 `facts_contract（事实契约）` 的字段级结构

#### 分区 6：`Clinical Logic（临床逻辑）`

对应：

- `rule_binding（规则绑定）`
- `reference_kb（参考知识）`
- 本院规则
- 本科室策略
- 专家偏好

布局建议：

- 左栏：结构化规则与知识绑定
- 右栏：自然语言本地策略说明

要求：

- 医生模式允许通过自然语言补充“本院 / 本科室 / 本专家逻辑”
- 创作模式允许把这些说明落成结构化 `rule_binding（规则绑定）` 与策略对象

#### 分区 7：`Reasoning Policy（判定策略）`

对应：

- 信息不足时判定倾向
- 风险升级规则
- 缺失证据处理方式
- 是否强制引用原文
- 输出优先级排序

#### 分区 8：`Report Design（报告设计）`

对应：

- `report_template（报告模板）`
- 输出组织方式
- 报告目标读者

交互：

- 结构化模板配置
- 实时报告预览

要求：

- 医生模式以“报告长什么样”预览为主
- 创作模式才暴露结构化模板块级编辑

#### 分区 9：`Validation（验证）`

对应：

- 示例病例
- 快速试跑
- 对照预期
- 发布前校验

要求：

- 医生模式必须能用业务语言告诉用户“为什么现在还不能发布”
- 不能把发布阻断仅表述成底层字段缺失

### 10.5 右侧全局摘要与校验栏

持续显示：

- 当前技能目标摘要
- 已启用文书范围
- 已启用 facts extensions（事实扩展包）
- 已绑定规则与知识
- 当前报告风格
- 待确认项
- 配置冲突
- 发布阻断项

要求补充：

1. 医生模式下摘要必须使用业务语言
2. 创作模式下可附带结构化对象来源与技术细节

### 10.6 来源标识

每个自动生成项都必须显示来源：

- `preset（预设）`
- `generator（生成器）`
- `manual override（人工覆盖）`

用户必须能知道：

- 什么是系统默认
- 什么是系统建议
- 什么是自己改过的

### 10.7 运行页设计

修改：

- `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx`

新增病历类运行信息区：

1. `Substrate Summary（底座摘要）`
   - 当前是否启用 section（文书分段）
   - 当前 facts contract（事实契约）
   - 当前 `derived_views（派生视图）`
2. `Document Coverage（文书覆盖）`
   - 需要哪些文书
   - 缺失哪些文书
3. `Facts Summary（事实摘要）`
   - 本次运行需要哪些核心事实
4. `Resolved Assets（已解析资产）`
   - 已启用规则集
   - 已启用知识库
5. `Compatibility Mode（兼容模式）`
   - 若是 legacy（旧版）病历技能，明确提示当前走旧版执行路径

### 10.8 结果页设计

修改：

- `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`

新增或增强展示：

1. `Facts Snapshot（事实快照）`
   - `patient_facts（患者事实）` 摘要
   - `clinical_facts（临床事实）` 摘要
2. `Document Sections（文书分段）`
   - 识别出的 section（文书）
   - 缺失文书
   - 弱文书
3. `Derived Views（派生视图）`
   - 本次运行生成的派生视图摘要
4. `Applied Rules（已应用规则）`
   - 实际命中的 `rule_collections（规则集）`
5. `Report Preview（报告预览）`
   - 结构化 findings（结论）
   - 最终报告预览

### 10.9 管理页设计

V1（第一期）至少要有：

- 预设清单只读页
- 规则资产管理继续复用现有 `rule_assets（规则资产）` 管理页面
- 病历类 `skill（技能）` 工作台内可浏览预设来源，不必本期做全量 preset（预设）编辑器

---

## 11. Backend Design（后端设计）

### 11.1 新增目录建议

建议新增：

- `backend/app/chart_platform/presets/sections/`
- `backend/app/chart_platform/presets/facts/`
- `backend/app/chart_platform/presets/reports/`
- `backend/app/chart_platform/presets/roles/`
- `backend/app/services/chart_skill_schema_service.py`
- `backend/app/services/chart_skill_draft_service.py`
- `backend/app/services/document_section_service.py`

### 11.2 `schemas（模式）` 与 `service（服务）` 改造

修改：

- `backend/app/schemas/skills.py`
- `backend/app/services/skill_service.py`
- `backend/app/services/skill_config_service.py`

#### `CreateSkillVersionRequest（创建技能版本请求）` 增加

- `section_schema: dict[str, Any] = Field(default_factory=dict)`
- `facts_contract: dict[str, Any] = Field(default_factory=dict)`
- `report_template: dict[str, Any] = Field(default_factory=dict)`
- `authoring_meta: dict[str, Any] = Field(default_factory=dict)`

#### `skill_service（技能服务）` 负责

1. 保存上述新字段到 `skill_versions（技能版本表）`
2. 对新字段做最小结构校验
3. 与现有 `skill_config（技能配置）` 保存并行，不互相覆盖
4. 对缺失的新字段执行 `carry-forward（缺字段继承）`：
   - 如果创建新版本请求中未显式提供 `section_schema（文书切分方案）`
   - 未显式提供 `facts_contract（事实契约）`
   - 未显式提供 `report_template（报告模板）`
   - 未显式提供 `authoring_meta（创作元信息）`
   - 则从最新可见版本中继承对应字段值，而不是写入 `NULL（空值）`

`carry-forward（缺字段继承）` 语义要求：

1. “字段缺失”表示继承
2. “字段显式传空对象”表示调用方有意清空或重置，按显式值保存
3. 该逻辑必须在 `create_skill_version（创建技能版本）` 服务层实现，不能依赖前端补齐

#### `load_skill_version.py（加载技能版本节点）` 同步扩展

`Phase 1（阶段一）` 必须同步修改：

- `backend/app/graph/nodes/load_skill_version.py`

要求：

1. `SELECT（查询）` 语句扩展到读取：
   - `section_schema_json`
   - `facts_contract_json`
   - `report_template_json`
   - `authoring_meta_json`
2. 读取结果写入 `GraphState（图状态）`
3. 建议聚合到统一的：
   - `skill_meta_bundle（技能元信息包）`
   或等价状态对象中
4. `Phase 2（阶段二）` 与 `Phase 3（阶段三）` 不得再额外补做此查询扩展

原因：

- `build_document_sections（构建文书分段）`
- `build_extension_facts（构建扩展事实）`
- `report_assembly_service（报告组装服务）`

都依赖这些新列在运行早期即可被加载进状态。

### 11.3 `skill_studio（技能工作台）` API（接口）`

建议扩展：

- `backend/app/api/v1/skill_studio.py`

新增接口：

1. `GET /skill-studio/chart/presets`
   - 返回可用 base preset（基础预设）与 overlay（叠加模板）
2. `POST /skill-studio/chart/draft`
   - 输入自然语言意图 + 结构化选择
   - 输出结构化草稿
3. `GET /skill-studio/chart/{skill_id}/authoring`
   - 读取病历类 `skill（技能）` 的完整工作台数据
4. `PUT /skill-studio/chart/{skill_id}/authoring`
   - 保存病历类工作台草稿
5. `POST /skill-studio/chart/{skill_id}/validate`
   - 对当前草稿做结构校验

### 11.4 `section engine（文书切分引擎）` 平台化

把旧版 `scan_structure.py（文书切分脚本）` 的逻辑拆成：

- 平台公共引擎
- 可版本化的 `section_schema（文书切分方案）`

建议新增节点：

- `backend/app/graph/nodes/build_document_sections.py`

建议新增服务：

- `backend/app/services/document_section_service.py`

职责：

1. 读取当前 `skill_version（技能版本）` 的 `section_schema_json`
2. 解析 PDF / OCR 文本并构建 section（文书分段）
3. 写入 `case_document_sections（文书切分缓存表）`
4. 为后续 facts extraction（事实抽取）和 checklist（检查表）执行提供标准 section（文书）协议

### 11.5 `facts pipeline（事实管线）` 改造

现有：

- `extract_patient_facts（抽取患者事实）`
- `extract_clinical_facts_v1（抽取临床事实）`

继续保留为公共稳定核心。

补充定稿：

1. `extract_patient_facts（抽取患者事实）` 与 `extract_clinical_facts_v1（抽取临床事实）` 继续基于全文文本运行，不读取 `section_schema（文书切分方案）`
2. `section_schema（文书切分方案）` 对核心事实主干不生效，只对后续 `extension_facts（扩展事实）` 与 section（文书）级执行生效
3. 这样可以保持当前 `case_core（病例核心底座）` 的稳定性，避免 section（文书）策略一变就导致公共主干事实漂移

新增能力：

1. `facts_contract（事实契约）` 解释器
2. 按 `semantic_roles（语义角色）` 驱动的扩展 facts（扩展事实）提取
3. 对 `extension_facts（扩展事实）` 采用 run-local（单次运行本地）策略

建议新增节点：

- `backend/app/graph/nodes/build_extension_facts.py`

执行顺序建议：

1. `extract_patient_facts（抽取患者事实）`
2. `extract_clinical_facts_v1（抽取临床事实）`
3. `build_document_sections（构建文书分段）`
4. `build_extension_facts（构建扩展事实）`
5. `derive_skill_views（生成技能派生视图）`

#### `build_extension_facts.py（构建扩展事实节点）` 输入/输出契约

输入：

- `section_schema_json（文书切分方案快照）`
- `document_sections（文书分段结果）`
- `facts_contract_json（事实契约快照）`
- `patient_facts（患者事实）`
- `clinical_facts（临床事实）`

输出：

- `extension_facts_json（扩展事实结果）`
- `extension_facts_summary_json（扩展事实摘要）`
- `extension_facts_status（扩展事实状态）`

#### 运行时消费规则

每个标准扩展包字段都应声明：

- `preferred_roles（优先语义角色）`
- `fallback_roles（回退语义角色）`
- `extractor_mode（抽取模式）`

示例：

```json
{
  "extension_name": "gastro_facts_v1",
  "fields": {
    "endoscopy_summary": {
      "preferred_roles": ["endoscopy_source"],
      "fallback_roles": ["history_source"],
      "extractor_mode": "summarize_sections"
    }
  }
}
```

#### 节点伪代码

```text
for each enabled extension:
  for each field in extension:
    1. 找到声明了 preferred_roles（优先语义角色）的 sections（文书）
    2. 如果无命中，再看 fallback_roles（回退语义角色）
    3. 对命中的 section（文书）做去重并取并集，不因一个 section（文书）有多个 role（角色）而重复抽取
    4. 按 extractor_mode（抽取模式）调用对应提取器：
       - summarize_sections（文书摘要）
       - extract_structured_items（结构项抽取）
       - detect_signals（信号检测）
    5. 生成该 field（字段）结果
  聚合为 extension_facts（扩展事实）
```

关键约束：

1. 一个 section（文书）即使带多个 `semantic_roles（语义角色）`，也只保留一份原文片段，不重复抽取
2. role（角色）只是选择输入片段的过滤器，不是重复执行器
3. 真正的临床提取逻辑由扩展包对应的 extractor（提取器）决定

### 11.6 `report assembly（报告组装）` 平台化

旧版 `assemble_report.py（报告组装脚本）` 中可复用的能力，应抽为平台框架：

1. findings completeness（结论完整性）校验
2. section（文书）结果聚合
3. 报告章节组装
4. 报告 artifact（产物）输出

建议新增服务：

- `backend/app/services/report_template_service.py`
- `backend/app/services/report_assembly_service.py`

#### 与 `generate_report（生成报告节点）` 的关系

本期定稿：

1. 不删除现有 `generate_report（生成报告节点）`
2. 现有 `generate_report（生成报告节点）` 在平台版病历技能路径中，改为薄封装 orchestrator（编排器）
3. 其职责变为：
   - 读取 `report_template_json（报告模板快照）`
   - 调用 `report_assembly_service（报告组装服务）`
   - 产出统一 `report（报告）` 与 artifact（产物）
4. legacy（旧版）bundle（资源包）技能继续保留旧版 `assemble_report.py（报告组装脚本）` 路径

也就是说：

- `platform_chart_skill（平台版病历技能）`
  - `generate_report（生成报告节点）` -> `report_assembly_service（报告组装服务）`
- `legacy_chart_skill（旧版病历技能）`
  - 继续在 sandbox（沙箱）内执行 `assemble_report.py（报告组装脚本）`

### 11.7 运行明细接口扩展

修改：

- `backend/app/api/v1/skill_runs.py`
- `backend/app/api/v1/reviews.py`
- `backend/app/services/skill_run_router_service.py`

新增返回内容：

- `section_schema_summary`
- `facts_contract_summary`
- `execution_context_json`
- `document_sections_summary`
- `facts_summary`
- `resolved_rule_collections`
- `report_artifact_summary`

### 11.8 legacy（旧版）兼容分流

新增明确兼容分流：

- `legacy_chart_skill`（旧版病历技能）
- `platform_chart_skill`（平台版病历技能）

判定定稿：

- `legacy_chart_skill（旧版病历技能）`
  - `runtime_mode=deep_agent（深度代理运行模式）`
  - 继续走 deep-agent（深度代理）/ sandbox（沙箱）执行路径
- `platform_chart_skill（平台版病历技能）`
  - `skill_scope=case（病例型）`
  - `execution_profile=medical_strict（医疗严格执行画像）`
  - `runtime_mode=default（默认运行模式）`
  - 走 `skill_run_router_service.py（技能运行路由服务）` -> case runner（病例运行器） -> `workflow.py（工作流）`

实现边界：

1. 本期不在 `workflow.py（工作流）` 内增加 legacy（旧版）/ platform（平台版）条件分支
2. 分流点在运行路由层，而不是 LangGraph（图工作流）内部
3. 旧版 bundle（资源包）技能不被强行拉入病例工作流

注意：

- 不能要求旧版 `skill（技能）` 补齐新字段后才能运行
- 新字段缺失时不能自动写回破坏性默认值

---

## 12. Default Preset Catalog（默认预设目录）v1

### 12.1 base presets（基础预设）

首批只维护少量基础预设：

- `inpatient_cn_base_v1`
- `chart_qc_base_v1`
- `medication_review_base_v1`
- `discharge_focus_base_v1`
- `endoscopy_focus_base_v1`

### 12.2 overlays（叠加模板）

首批建议：

- `chart_qc_overlay_v1`
- `medication_review_overlay_v1`
- `neurology_overlay_v1`
- `gastro_overlay_v1`
- `infection_overlay_v1`
- `discharge_overlay_v1`

### 12.3 生成公式

最终草稿：

`final_draft = base preset（基础预设） + task overlay（任务叠加模板） + specialty overlay（专科叠加模板） + local override（本地覆盖）`

不预建 1000 套完整 preset（预设），避免组合爆炸。

---

## 13. Compatibility（兼容策略）

### 13.1 总原则

旧版病历类 `skill（技能）` 必须继续可运行。

### 13.2 兼容要求

1. 现有已发布病历类 `skill（技能）` 继续可运行
2. 旧版 deep-agent（深度代理）/ bundle（资源包）型病历 `skill（技能）` 不强制迁移
3. 新平台病历能力作为增量接入
4. 前端对旧 `skill（技能）` 要有兼容展示，而不是强制要求新配置对象全部存在
5. 首批迁移只针对新建 `V2（第二代）` 技能，不对旧技能原地替换

### 13.3 `bingli-zhikong-new（病历质控 new）` 处理原则

1. 保留现有 skill id（技能标识）
2. 保留旧 bundle（资源包）执行方式
3. 不直接替换，不直接删除旧脚本
4. 新建一条平台版病历质控 `V2（第二代）`
5. 先做并行对照评测，再决定是否继续迁移规则资产

---

## 14. Implementation Phases（实施阶段）

## Phase 1（阶段一）：真源与版本快照定型

### 目标

把病历类 `skill（技能）` 关键对象真正落成版本真源。

### 后端

- 扩展 `backend/app/schemas/skills.py`
- 扩展 `backend/app/services/skill_service.py`
- 给 `skill_versions（技能版本表）` 增加：
  - `section_schema_json`
  - `facts_contract_json`
  - `report_template_json`
  - `authoring_meta_json`
- 增加结构校验服务：
  - `chart_skill_schema_service.py`

### 前端

- 扩展 `frontend/src/lib/api.ts`
- 让现有编辑器至少能读取并保留新字段摘要，不发生保存覆盖

### 验收

1. 新字段可保存、可 reload（重载）
2. 未开放界面时也不会覆盖掉这些字段
3. 旧版 `skill（技能）` 不受影响
4. 旧编辑器在未感知新字段的情况下创建新版本时，`section_schema（文书切分方案）`、`facts_contract（事实契约）`、`report_template（报告模板）`、`authoring_meta（创作元信息）` 必须正确 `carry-forward（缺字段继承）`

---

## Phase 2（阶段二）：平台化 `section engine（文书切分引擎）`

### 目标

把旧版 `scan_structure.py（文书切分脚本）` 的通用能力抽成公共引擎。

### 后端

- 新增 `document_section_service.py`
- 新增 `build_document_sections.py`
- 新增 `case_document_sections（文书切分缓存表）`
- 抽出旧 `SECTION_DEFS（文书定义）` 逻辑，转成 schema-driven（方案驱动）

### 前端

- 在现有 `SkillEditorPage.tsx（技能编辑页）` 中提供一个临时的 `section_schema（文书切分方案）` JSON（结构文本）编辑/预览区
- 运行页展示 section（文书）覆盖情况
- 结果页展示 section（文书）识别结果摘要

说明：

1. `Phase 2（阶段二）` 不依赖 `Chart Skill Workbench（病历技能工作台）`
2. 完整可视化的 `CaseReadingPanel（病例读取面板）` 在 `Phase 4a（阶段四A）` 落地
3. `Phase 2（阶段二）` 的前端目标是先保证：
   - `section_schema（文书切分方案）` 有真实编辑入口
   - 新后端能力不是“后台有、前台没有”

### 验收

1. 同一病例、同一 `section_schema（文书切分方案）` 可命中缓存
2. 不同 `section_schema（文书切分方案）` 可得到不同分段结果
3. 旧版 `bingli-zhikong-new（病历质控 new）` 仍按旧路径可运行
4. 即使 `Chart Skill Workbench（病历技能工作台）` 尚未完成，现有编辑器里也能完成 `section_schema（文书切分方案）` 的最小编辑与保存

---

## Phase 3（阶段三）：平台化 `facts pipeline（事实管线）`

### 目标

把 `patient_facts（患者事实）` + `clinical_facts（临床事实）` + 扩展 facts（扩展事实）真正纳入病历类 authoring（创作）框架。

### 后端

- 定义 `facts_contract（事实契约）` 校验器
- 新增 `build_extension_facts.py`
- 引入 `semantic_roles（语义角色）` 与 extension facts（扩展事实）关系
- 保留 `case_structured_facts（病例结构化事实表）` 作为 `case_core（病例核心底座）`

### 前端

- 工作台可配置：
  - facts extensions（事实扩展包）
  - required fields（必需字段）
  - derived views（派生视图）
- 运行页展示 facts（事实）需求
- 结果页展示 facts（事实）摘要

### 验收

1. `PPI（质子泵抑制剂）` 和神经内科用药风险两个方向可启用不同扩展包
2. 主干 facts（事实）结构不漂移
3. 缺失必需字段时可正确 warning（警告）或 blocker（阻断）

---

## Phase 4（阶段四）：病历类创建工作台与完整编辑体验

### 目标

做一套完整前端 authoring（创作）工作台，而不是半套入口。

补充产品目标：

1. 完整交付后，医生应当能通过 `Doctor Mode（医生模式）` 创建可运行草稿
2. 高级实施人员应当能通过 `Authoring Mode（创作模式）` 完成结构化精修
3. 不允许最终只交付“技术上可配、医生无法理解”的半产品

### Phase 4a（阶段四A）：最小工作台闭环

目标：

先打通“创建 -> 编辑 -> 校验 -> 发布”的最小闭环，不一次吞下全部高级能力。

前端：

- `frontend/src/app/(admin)/skill-studio/chart/page.tsx`
- `frontend/src/app/(admin)/skill-studio/chart/[skillId]/page.tsx`
- `frontend/src/components/chart-skill/ChartSkillWorkbench.tsx`
- `frontend/src/components/chart-skill/IntentPanel.tsx`
- `frontend/src/components/chart-skill/CaseReadingPanel.tsx`
- `frontend/src/components/chart-skill/ValidationPanel.tsx`
- `frontend/src/components/chart-skill/DraftPipelineSidebar.tsx`

后端：

- `GET /skill-studio/chart/presets`
- `GET /skill-studio/chart/{skill_id}/authoring`
- `PUT /skill-studio/chart/{skill_id}/authoring`
- `POST /skill-studio/chart/{skill_id}/validate`

本阶段不要求：

- `LLM（大模型）` 草稿生成
- 完整报告模板设计器
- 完整判定策略编辑器
- 复杂资产绑定器
- 完整 facts（事实）扩展编辑器

MVP（最小可用产品）边界：

1. 工作台壳层可进入
2. `Doctor Mode（医生模式）` 壳层可进入
3. `Intent（意图）` 可编辑，并支持自然语言描述业务目标
4. `CaseReading（病例读取）` 可从临时 JSON（结构文本）编辑过渡到结构化卡片编辑
5. `Validation（验证）` 可执行结构校验，并以业务语言提示发布阻断
6. 可完成发布

阶段定位补充：

1. 4a（阶段四A）交付的是“医生可理解、但仍需手动完成高层配置”的中间态
2. 4a（阶段四A）不承诺“医生输入一句自然语言即可自动得到完整草稿”
3. 4a（阶段四A） 的目标是先替代纯技术 `JSON（结构文本）` 面板，而不是一步到达最终自助创建体验

不要求在 4a（阶段四A） 内做到“全工作台功能完成”。

### Phase 4b（阶段四B）：事实与临床逻辑工作台

目标：

补齐病历类 `skill（技能）` 真正需要的结构化能力编辑。

前端新增：

- `frontend/src/components/chart-skill/InputAssetsPanel.tsx`
- `frontend/src/components/chart-skill/FactBuildingPanel.tsx`
- `frontend/src/components/chart-skill/ClinicalLogicPanel.tsx`
- `frontend/src/components/chart-skill/ReasoningPolicyPanel.tsx`

后端补齐：

- authoring（创作数据）接口中的：
  - `facts_contract（事实契约）`
  - `rule_binding（规则绑定）`
  - `local_policy_notes（本地策略说明）`

### Phase 4c（阶段四C）：草稿生成与报告设计

目标：

补齐自动生成建议与高级报告设计。

前端新增：

- `frontend/src/components/chart-skill/ReportDesignPanel.tsx`

后端新增：

- `POST /skill-studio/chart/draft`

说明：

1. `LLM（大模型）` 草稿生成放在 4c（阶段四C），避免它阻塞最小工作台闭环
2. 报告模板设计器也放在 4c（阶段四C），避免 Phase 4（阶段四）成为不可控超大单点
3. 4c（阶段四C）完成后，医生模式应达到“点选少量高层配置 + 自然语言说明 -> 生成可运行草稿”的完整体验

### Phase 4（阶段四）整体验收

1. 4a（阶段四A）完成后，病历类 `skill（技能）` 已可创建、编辑 section（文书）、校验并发布
2. 4b（阶段四B）完成后，可配置 facts（事实）与临床逻辑
3. 4c（阶段四C）完成后，具备完整“草稿生成 + 报告设计”体验
4. 4c（阶段四C）完成后，医生无需理解 `section_schema（文书切分方案）`、`facts_contract（事实契约）` 等底层概念，也能完成一条病历类 `skill（技能）` 草稿创建
5. 任一子阶段完成后，都不依赖后端隐形默认值才能工作

---

## Phase 5（阶段五）：运行页与结果页完整可视化

### 目标

把病历类 `skill（技能）` 的底座能力、规则和运行上下文完整暴露给用户。

### 前端

修改：

- `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx`
- `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`

### 后端

- 扩展 `getSkillRunConfigV2（读取技能运行配置）`
- 扩展 `get_skill_run_detail（读取技能运行详情）`
- 扩展 `getReviewDetail（读取评审详情）`

### 验收

1. 运行页能看到 section（文书）、facts（事实）、rules（规则）、views（视图）摘要
2. 结果页能看到 findings（结论）、evidence（证据）、facts（事实）摘要、section（文书）结果、报告预览
3. 旧版 `skill（技能）` 在运行页和结果页有兼容说明，不会因为缺新字段而报错

---

## Phase 6（阶段六）：首批示范构建与并行验证

### 目标

只落地 3 条代表性示范线，不做一次性全量迁移。

### 首批示范技能

1. `病历质控（平台版 V2）`
2. `神经内科用药风险评估（平台版 V1）`
3. `PPI（质子泵抑制剂）用药分析（平台版 V1）`

### 保留

- `bingli-zhikong-new（病历质控 new）` 原样保留

### 验收

1. 同一批示例病例上，旧版与新版可并行比较
2. 新版不会明显弱于旧版在其主攻场景中的核心能力
3. 首批示范技能可通过前端完整创建、编辑、运行、查看结果

---

## 15. Release Milestones（发布里程碑）

### 15.1 `Milestone A（里程碑 A）`：最小可发布单元

组成：

- `Phase 1（阶段一）`
- `Phase 2（阶段二）`
- `Phase 4a（阶段四A）`

为什么这样切：

1. `Phase 1（阶段一）` 先把真源、快照、`carry-forward（缺字段继承）` 和 `load_skill_version（加载技能版本）` 打稳
2. `Phase 2（阶段二）` 把最昂贵的旧版长病历 `section engine（文书切分引擎）` 抽成平台能力
3. `Phase 4a（阶段四A）` 给这个新能力一个最小但真实可用的前端入口

发布后应具备的独立价值：

1. 新平台病历类 `skill（技能）` 已可以声明并保存 `section_schema（文书切分方案）`
2. case workflow（病例工作流）中已能跑通新的 `section engine（文书切分引擎）`
3. 用户已经有前端路径去创建、编辑、校验并发布最小病历类 `skill（技能）`
4. 即便项目在此后被打断，也不会出现“后端有能力、前端完全不可用”的半成品状态

### 15.2 `Milestone B（里程碑 B）`：完整平台版病历技能能力

组成：

- `Phase 3（阶段三）`
- `Phase 4b（阶段四B）`
- `Phase 4c（阶段四C）`
- `Phase 5（阶段五）`
- `Phase 6（阶段六）`

发布后应具备的价值：

1. 病历类 `skill（技能）` 具备可配置的 facts（事实）层与临床逻辑层
2. 病历类工作台具备完整 authoring（创作）体验
3. 运行页与结果页能完整暴露 section（文书）、facts（事实）、rules（规则）、views（视图） 与 report（报告）
4. 首批示范技能完成并行验证

### 15.3 V1（第一版）范围控制

为避免范围膨胀，`Milestone A（里程碑 A）` 与 `Milestone B（里程碑 B）` 的优先级应明确为：

1. 先确保 `Milestone A（里程碑 A）` 真正可发布
2. 再进入 `Milestone B（里程碑 B）`

具体收敛要求：

1. `LLM（大模型）` 草稿生成不是 `Milestone A（里程碑 A）` 阻断项
2. 六类 `facts extension pack（事实扩展包）` 不要求在 `Milestone A（里程碑 A）` 全量落地
3. `Milestone B（里程碑 B）` 中，事实扩展包以首批示范技能真实需要为准，不把扩展包清单机械当作一次性全做范围

---

## 16. File-Level Implementation Map（文件级实施地图）

### 15.1 后端重点文件

- `backend/app/schemas/skills.py`
- `backend/app/services/skill_service.py`
- `backend/app/services/skill_config_service.py`
- `backend/app/api/v1/skill_studio.py`
- `backend/app/api/v1/skill_runs.py`
- `backend/app/api/v1/reviews.py`
- `backend/app/services/skill_run_router_service.py`
- `backend/app/services/case_runner_resource_service.py`
- `backend/app/graph/workflow.py`
- `backend/app/graph/nodes/load_skill_version.py`
- `backend/app/graph/nodes/extract_patient_facts.py`
- `backend/app/graph/nodes/extract_clinical_facts_v1.py`
- `backend/app/graph/nodes/derive_skill_views.py`
- `backend/app/graph/nodes/run_skill_reasoning.py`

### 15.2 新增后端文件建议

- `backend/app/services/chart_skill_schema_service.py`
- `backend/app/services/chart_skill_draft_service.py`
- `backend/app/services/document_section_service.py`
- `backend/app/services/report_template_service.py`
- `backend/app/services/report_assembly_service.py`
- `backend/app/graph/nodes/build_document_sections.py`
- `backend/app/graph/nodes/build_extension_facts.py`
- `backend/app/chart_platform/presets/sections/*.json`
- `backend/app/chart_platform/presets/facts/*.json`
- `backend/app/chart_platform/presets/reports/*.json`

### 15.3 前端重点文件

- `frontend/src/app/(admin)/skill-studio/page.tsx`
- `frontend/src/app/(admin)/skill-studio/prompt/page.tsx`
- `frontend/src/app/(admin)/skill-studio/prompt/[skillId]/page.tsx`
- `frontend/src/components/skill-editor/SkillEditorPage.tsx`
- `frontend/src/components/skill-run/UnifiedSkillRunPage.tsx`
- `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx`
- `frontend/src/lib/api.ts`

### 15.4 新增前端文件建议

- `frontend/src/app/(admin)/skill-studio/chart/page.tsx`
- `frontend/src/app/(admin)/skill-studio/chart/[skillId]/page.tsx`
- `frontend/src/components/chart-skill/ChartSkillWorkbench.tsx`
- `frontend/src/components/chart-skill/IntentPanel.tsx`
- `frontend/src/components/chart-skill/InputAssetsPanel.tsx`
- `frontend/src/components/chart-skill/CaseReadingPanel.tsx`
- `frontend/src/components/chart-skill/FactsContractPanel.tsx`
- `frontend/src/components/chart-skill/FactBuildingPanel.tsx`
- `frontend/src/components/chart-skill/ClinicalLogicPanel.tsx`
- `frontend/src/components/chart-skill/ReasoningPolicyPanel.tsx`
- `frontend/src/components/chart-skill/ReportDesignPanel.tsx`
- `frontend/src/components/chart-skill/ValidationPanel.tsx`
- `frontend/src/components/chart-skill/DraftPipelineSidebar.tsx`

---

## 17. Validation Plan（验证方案）

### 16.1 后端自动化测试

1. `section_schema（文书切分方案）` 校验器测试
2. preset（预设） + overlay（叠加模板） 合并测试
3. `facts_contract（事实契约）` 校验器测试
4. `semantic_roles（语义角色）` 到 facts（事实）提取映射测试
5. `chart draft generator（病历草稿生成器）` 结构输出测试
6. legacy（旧版）病历 `skill（技能）` 兼容测试

### 16.2 前端自动化测试

1. 工作台草稿生成流程测试
2. 各分区来源标识渲染测试
3. 右侧摘要与校验阻断测试
4. 运行页病历底座摘要渲染测试
5. 结果页 facts（事实）/ sections（文书）/ views（视图） 渲染测试

### 16.3 E2E（端到端）测试

1. 新建病历类 `skill（技能）`
2. 生成草稿
3. 调整 section（文书）与 facts（事实）
4. 发布
5. 运行
6. 查看结果

### 16.4 legacy（旧版）回归

至少覆盖：

- 旧版 `bingli-zhikong-new（病历质控 new）` 仍可运行
- 旧版技能编辑页仍可打开
- 旧版运行页仍可进入
- 旧版结果页仍可读取

### 16.5 首批对照评测

至少做：

- `bingli-zhikong-new（病历质控 new）` vs `病历质控 V2（病历质控平台版）`
- 神经内科用药风险 `V1（第一代）`
- `PPI（质子泵抑制剂）` 分析 `V1（第一代）`

---

## 18. Migration Plan（迁移计划）

### 17.1 原则

1. 不原地替换旧技能
2. 新建 `V2（第二代）`
3. 并行运行
4. 对照验证
5. 达标后再决定是否迁移规则或废弃旧版

### 17.2 病历质控迁移策略

#### 保留旧版

- `bingli-zhikong-new（病历质控 new）` 保留现状

#### 新建平台版

- `病历质控（平台版 V2）`

#### 分步迁移

1. 先迁移 `section_schema（文书切分方案）`
2. 再迁移 checklist（检查表）到 `rule_assets（规则资产）`
3. 最后再迁移报告模板

注意：

- 不要求第一版平台化病历质控立即完全替代旧版
- 允许一段时间内旧版更强，新版作为平台化路径

### 17.3 首批示范技能说明

以下两条不是“从旧版迁移”，而是“基于新平台底座从零构建的首批示范技能”：

1. `神经内科用药风险评估（平台版 V1）`
2. `PPI（质子泵抑制剂）用药分析（平台版 V1）`

因此 Phase 6（阶段六）中：

- `病历质控（平台版 V2）` 属于迁移型示范
- 神经内科用药风险与 `PPI（质子泵抑制剂）` 分析属于新建型示范

---

## 19. Risks（风险）

### 高风险点

1. `section_schema（文书切分方案）` 抽象过度，导致对旧版长病历切分能力削弱
2. `facts_contract（事实契约）` 设计过宽，导致平台公共主干失控
3. 工作台前端一次做满时，如果没有右侧校验与来源标识，用户会被复杂度淹没
4. 如果运行页和结果页不一起改，仍会出现“后端有能力，前端看不见”
5. 如果 legacy（旧版）分流不严谨，旧版病历技能可能被新字段误拦截

### 应对策略

1. 旧版 `bingli-zhikong-new（病历质控 new）` 作为长期回归基线
2. 先做 `section engine（文书切分引擎）` 平台化，再做规则迁移
3. 以前端完整工作台为 release gate（发布门槛）
4. 任何新增后端对象都要求有前端可视入口或结果展示
5. 新版平台技能和旧版 bundle（资源包）技能双轨并存

---

## 20. Release Gates（发布门槛）

以下条件全部满足，才允许发布首个病历类平台化版本：

1. 旧版病历技能可运行
2. 病历类创建工作台可完整创建并发布新技能
3. 运行页能显示病历底座处理链摘要
4. 结果页能显示 facts（事实）/ sections（文书）/ rules（规则）/ report（报告） 摘要
5. 首批 3 条示范技能至少 2 条达到可内部试用标准
6. `bingli-zhikong-new（病历质控 new）` 与平台版病历质控完成对照验证

---

## 21. Claude Review Focus（Claude 评审重点）

如果把这份方案交给 Claude（克劳德）评审，重点应检查：

1. `section_schema（文书切分方案）`、`facts_contract（事实契约）`、`report_template（报告模板）` 是否有清晰真源与版本快照
2. 前端创建页、编辑页、运行页、结果页是否都被完整覆盖，而不是只补后端
3. legacy（旧版）病历技能的兼容策略是否足够严谨
4. `section_schema（文书切分方案）` 与 `facts_contract（事实契约）` 是否通过 `semantic_roles（语义角色）` 正确解耦
5. preset（预设）+ overlay（叠加模板） 策略是否比“1000 个完整 preset（预设）”更合理
6. 工作台交互是否真的能支撑“完整做满”，而不是把复杂度简单转嫁给用户
7. 首批迁移策略是否稳妥，是否避免了直接替换旧版 `bingli-zhikong-new（病历质控 new）`
