# Artifact-First Clinical Method 快速落地方案

> **本文档为 v1+ 完整蓝图，不是 v0 实际执行依据。**
>
> v0 实际执行请见：[`artifact-first-clinical-method-v0-execution-2026-05-05.md`](./artifact-first-clinical-method-v0-execution-2026-05-05.md)
>
> 本文档中以下条目已**推迟到 v1+，v0 不做**：
>
> - NL → blueprint 自动生成（v0 全部 hardcode blueprint）
> - 浏览器内 in-place 结构化编辑器（v0 仅 raw JSON 编辑 + Markdown 离线编辑）
> - 审查型 skill artifact 化（v0 不动现有 `generate_report` 路径）
> - `artifact_template` 表集成（v0 不碰这张表）
> - generator 自动重试 / evidence 强校验 / 列约束校验
> - PDF / Word 高保真导出（v0 仅 Markdown）
> - 患者用药教育单 / 集采评价 / 科研思路（已从 v0 主线剔除）
>
> 本文档其余内容保留作为 v1+ 路线图，新决策请同步更新两份文档。

## 1. 总体目标

把“创作中心 → 新建临床方法”升级为 artifact-first 的临床方法创作中心。

最终目标：

```text
用户描述临床方法目标
→ 系统生成 / 套用 artifact-first method package
→ 用户上传病历 PDF
→ 系统生成结构化 artifact
→ 医生人工审核、修改、确认
→ 可导出 / 可发布
```

但本计划把“快速”拆成两个时间尺度：

- **V0：2 周内可演示骨架**。只做 1 个产物：住院药历。先不用自由 NL 生成 blueprint，先用 hardcoded blueprint 跑通生成、落库、展示、导出。
- **V1：完整 artifact-first 创作中心**。再做 template-first NL authoring、多模板、医生编辑器、审查型兼容。

本阶段不做复杂 RBAC、clinical reviewer gate、自动临床正确性审核、严格 automated publish gate。开发环境中默认 admin 可以创建、运行、确认、导出。医生人工审核是主要质量控制机制。

## 2. 核心原则

### 2.1 所有 skill 最终都应 artifact-first

最终用户看到的不是散落的 findings，而是一份或多份 artifact。

```text
审查型 skill
→ 审查报告 artifact
→ findings 是报告中的问题明细 block

药历型 skill
→ 住院药历 artifact
→ medication timeline / therapy assessment / discharge guidance 是内部 block

评分型 skill
→ 综合评价 artifact
→ score items / weighted formula / conclusion 是内部 block
```

finding、score、plan、education item 都是 artifact 内部结构化 block，不是最终产品形态。

### 2.2 Artifact 不等于一个万能 sections/blocks prompt

不同产物的生成方法不同：

- 住院药历：抽取 + 回顾叙事。
- 用药重整：两份药单 diff。
- 患者教育单：面向患者的翻译、简化、行动化表达。
- 监护计划：前瞻性风险与指标计划。
- 集采评价：权重与评分。
- 科研思路：病例解构与发散生成。

因此 artifact blueprint 必须预留 `generation_strategy`：

```json
{
  "artifact_kind": "inpatient_medication_record",
  "generation_strategy": "narrative_from_facts"
}
```

第一版允许只实现：

- `narrative_from_facts`

后续再扩展：

- `review_report_from_findings`
- `diff_two_medication_lists`
- `translate_for_patient`
- `forward_plan_from_risks`
- `score_with_weights`
- `research_idea_generation`

### 2.3 V1 必须 template-first，不做 free-form NL-first

自由 NL → 任意 blueprint 是研究问题，不作为 V0 / V1 的第一步。

第一版采用 template-first：

```text
用户选择产物类型
→ 系统套用当前 template / hardcoded blueprint
→ NL 只允许微调标题、章节说明、生成要求
→ 后续再开放更自由的 blueprint 编辑
```

同一句“生成住院药历”不应每次生成不同 section schema。结构稳定比“看起来智能”更重要。

### 2.4 医生人工审核优先，但要保留追溯元数据

不做自动临床正确性判断，但 artifact 必须保留：

- 生成时间
- skill version / blueprint version
- 模型信息（能取则取）
- 原始病例 / run 引用
- 医生确认时间与确认人

第一版这些元数据写入 `content_json._meta`，不新增复杂审计表。

## 3. 产物类型与分期

### 3.1 V0 只做一个产物

V0 只做：

- 住院药历

原因：

- 它最不像传统审查型 skill，能验证 artifact-first 是否真的解决旧框架解决不了的问题。
- 它又和现有药学点评场景足够近，可复用病例解析、药物事实、检验事实。

### 3.2 V1 再做两个对照产物

V1 增加：

- 用药点评审查报告
- 患者治疗方案综合评估报告

原因：

- 用药点评审查报告验证 artifact-first 能兼容旧 finding 模式。
- 治疗方案综合评估验证“回顾 + 前瞻建议”类报告。

### 3.3 V2 再扩展 PPTX 模板库

V2 再逐步扩展：

- 用药重整报告
- 患者用药教育单
- 个性化监护计划
- 临床药师用药审核与干预报告
- PPI / SUP 用药点评报告

后置：

- 集采药品综合评价报告
- 科研思路生成报告

后置原因：

- 集采评价需要 scorecard / 权重 / 公式引擎。
- 科研思路生成不是典型临床药学产物，方法学语义不同。

## 4. 数据模型与存储策略

### 4.1 V0 不新增表

V0 优先复用：

- `skill_versions.authoring_bundle_json`
- `skill_versions.output_object_types_json`
- `review_artifact`

V0 不强制接入 `artifact_template`。模板先 hardcode 在代码或配置模块中，跑通后再迁入 `artifact_template`。

### 4.2 Skill version 存储

`skill_versions.authoring_bundle_json` 存：

```json
{
  "artifact_blueprint": {},
  "workflow_blueprint": {},
  "input_asset_roles": [],
  "renderer_hint": {},
  "minimum_structure_checks": []
}
```

产物型 skill：

```json
{
  "output_object_types": ["review_artifact"]
}
```

审查型兼容 skill：

```json
{
  "output_object_types": ["review_artifact", "finding"]
}
```

### 4.3 Review artifact 字段映射

写入 `review_artifact` 时必须填：

- `artifact_kind`：来自 `artifact_blueprint.artifact_kind`。
- `review_run_id`：当前 run id。
- `case_skill_run_id`：当前 skill run id，第一版 artifact 展示按它查询。
- `template_id`：V0 允许 `NULL`；V1 接入 `artifact_template` 后再填。
- `title`：来自 artifact instance，缺省取 blueprint title。
- `content_json`：完整 artifact instance。
- `status`：兼容现有 `draft` 默认值。

状态集：

- `draft`
- `generated`
- `edited`
- `confirmed`

UI 第一版把 `draft` 和 `generated` 都视为“AI 已生成，待医生确认”。

### 4.4 Blueprint 与 instance 分离

必须区分：

```text
artifact_blueprint
  skill version 上的模板 / 方法定义

artifact_instance
  某次运行针对某个病例生成的产物

edited_artifact_instance
  医生修改后的产物实例
```

医生编辑 artifact instance 不反向修改 blueprint。

### 4.5 编辑策略

V0 不做浏览器编辑器。

V0 只支持：

- 只读 artifact 预览
- Markdown 导出
- HTML 导出

V0.5 再验证医生更想在线编辑还是 Word 编辑。

若 V1 做在线编辑，第一版策略为：

- 直接覆盖 `review_artifact.content_json`。
- `status` 变为 `edited`。
- `content_json._meta` 记录生成 / 编辑 / 确认时间与操作者。
- 不新增 `edited_content_json`。

### 4.6 输入资产角色

第一版不改输入资产表结构。

`input_asset_roles` 写入 `skill_versions.authoring_bundle_json.input_asset_roles`：

```json
[
  {
    "asset_id": "asset-123",
    "role": "clinical_guideline",
    "label": "院内用药规范"
  }
]
```

角色枚举：

- `clinical_guideline`：指南 / 共识 / 规范
- `hospital_policy`：院内制度
- `sample_output_style`：样式参考 / 示例报告
- `doctor_workflow`：医生流程图
- `drug_reference`：药品说明书 / 药品目录
- `scoring_framework`：评分指标体系
- `case_example`：病例样例

第一版角色只影响 prompt 与检索语义，不做权限控制。

## 5. Artifact Blueprint V0

V0 只实现住院药历 hardcoded blueprint。

```json
{
  "artifact_kind": "inpatient_medication_record",
  "generation_strategy": "narrative_from_facts",
  "title": "住院药历",
  "primary": true,
  "sections": [
    {
      "section_id": "patient_summary",
      "title": "患者基本信息",
      "block_type": "structured_fields",
      "required": true
    },
    {
      "section_id": "admission_and_diagnosis",
      "title": "入院情况与诊断",
      "block_type": "narrative",
      "required": true
    },
    {
      "section_id": "medication_timeline",
      "title": "用药时间轴",
      "block_type": "table",
      "required": true,
      "columns": [
        "drug_name",
        "dose",
        "route",
        "frequency",
        "start_time",
        "end_time",
        "purpose",
        "source"
      ]
    },
    {
      "section_id": "therapy_assessment",
      "title": "药物治疗评价",
      "block_type": "narrative",
      "required": true
    },
    {
      "section_id": "monitoring_and_discharge",
      "title": "监护与出院建议",
      "block_type": "recommendation_list",
      "required": false
    }
  ],
  "evidence_policy": "best_effort"
}
```

V0 只支持 4 类 block：

- `narrative`
- `structured_fields`
- `table`
- `recommendation_list`

## 6. 运行时流程

### 6.1 V0 runtime

```text
parse_pdf
→ extract_patient_facts
→ load hardcoded inpatient_medication_record blueprint
→ generate_artifact_from_blueprint
→ persist_review_artifact
→ finalize
```

V0 不接自由 NL → blueprint，不接 artifact_template，不接浏览器编辑器。

### 6.2 通用 generator

新增：

```text
generate_artifact_from_blueprint(
  patient_facts,
  clinical_decision_facts,
  parsed_text / parsed_pages,
  input_assets,
  artifact_blueprint
) -> artifact_instance_json
```

V0 generator 使用 LLM 生成结构化 JSON。

V0 最小校验：

- JSON 合法。
- required sections 存在。
- `content_json._meta` 存在。

V0 不做复杂 table column 校验、不做自动重试、不做 `_missing` 占位自动补全。

### 6.3 最小 grounding check

药品名、剂量、频次、给药途径这类结构化字段，如果生成值在 `patient_facts`、`clinical_decision_facts`、`parsed_text` 中完全找不到，应写入 `content_json._meta.grounding_warnings`。

V0 不阻塞生成，只给医生审核时提示。

### 6.4 V1 审查型兼容流

V1 再增加：

```text
parse_pdf
→ extract_patient_facts
→ run_reasoning_units
→ bind_evidence
→ generate_report
→ generate_review_report_artifact
→ persist_finding
→ persist_review_artifact
→ finalize
```

`generate_review_report_artifact` 是新增节点，从 `state.findings`、`state.report`、证据摘要拼装审查报告 artifact，不替换现有 `generate_report`。

## 7. 前端 UI

### 7.1 V0 创作入口

改造落点：

`frontend/src/app/(admin)/skill-studio/ai-create/page.tsx`

V0 第一屏只开放：

- 住院药历

选择后：

- 显示“已应用住院药历模板”。
- 仍允许用户填写目标描述。
- 暂不让 LLM 自由生成 blueprint。
- 后端保存 skill 时写入 hardcoded inpatient medication record blueprint。

### 7.2 V0 运行结果页

改造落点：

`/skill-runs/{runId}`

V0 按 `case_skill_run_id` 查询 `review_artifact`，并展示只读 artifact。

展示优先级：

1. artifact title
2. sections
3. table blocks
4. recommendation list
5. `_meta.grounding_warnings`

旧 `/reviews/[runId]` 暂不改。

### 7.3 V0 导出

V0 必须支持：

- Markdown 导出
- HTML 导出

Word / PDF 后置。

原因：

- 医生可能更愿意在 Word 中修改。
- V0 先用导出工作流验证产物是否可用，再决定是否开发浏览器在线编辑器。

## 8. 开发批次

### V0：单产物骨架演示

目标：2 周内证明 artifact-first 能跑通。

范围：

- 1 个产物：住院药历。
- 1 个 hardcoded blueprint。
- 1 个 generator prompt。
- 1 条 runtime 生成链路。
- 1 个 `review_artifact` 落库。
- `/skill-runs/{runId}` 只读 artifact 展示。
- Markdown / HTML 导出。

不做：

- 自由 NL → blueprint。
- 多模板。
- 在线编辑器。
- artifact_template。
- 审查型兼容。
- Word / PDF 高保真导出。

验收：

- admin 能创建住院药历 skill。
- 上传 1 份病例 PDF 后生成住院药历 artifact。
- 产物在 `/skill-runs/{runId}` 可读展示。
- 可导出 Markdown / HTML。
- artifact 中有 `_meta` 与 grounding warnings。

### V0.5：医生反馈闭环

目标：验证医生到底需要在线编辑还是导出到 Word 改。

范围：

- 找 2-3 位目标医生 / 药师看 V0 demo。
- 记录他们是否愿意在浏览器内编辑。
- 收集一轮人工修改后的样例。
- 统计大致修改比例：轻改 / 中改 / 基本重写。

验收：

- 得到医生反馈结论。
- 决定 V1 是否优先做浏览器编辑器。

### V1：Template-first NL authoring

目标：把 hardcoded blueprint 升级为 template-first。

范围：

- 接入 `artifact_template`。
- 住院药历 template 入库。
- `target_artifact_kind` 路由。
- NL authoring 只做模板选择 + 少量字段微调。
- 不开放 free-form blueprint 生成。

验收：

- 同一个产物类型每次生成稳定 section schema。
- 用户自然语言能影响标题、生成要求、重点关注点，但不能破坏模板结构。

### V1.5：编辑器或导出增强

根据 V0.5 反馈二选一：

如果医生更愿意在线编辑：

- 做浏览器 artifact editor。
- 支持段落、表格、建议列表编辑。
- `status` 支持 `edited` / `confirmed`。

如果医生更愿意 Word：

- 优先做 DOCX 导出。
- 保留浏览器只读预览。

### V2：多模板与审查型兼容

范围：

- 用药点评审查报告 artifact。
- 治疗方案综合评估报告 artifact。
- 患者用药教育单 artifact。
- 新增 `generate_review_report_artifact`。
- 现有审查型 skill 同时输出 findings + review artifact。

### V3：PPTX 剩余模板与复杂策略

范围：

- 用药重整：`diff_two_medication_lists`。
- 个性化监护计划：`forward_plan_from_risks`。
- PPI / SUP 点评报告。
- 临床药师干预报告。
- 集采评价 scorecard。
- 科研思路报告。

## 9. 测试计划

### 9.1 V0 创建

- 创建住院药历 skill。
- skill version `authoring_bundle_json.artifact_blueprint.artifact_kind = inpatient_medication_record`。
- skill version `output_object_types_json = ["review_artifact"]`。

### 9.2 V0 运行

- 上传病例 PDF。
- 生成 `review_artifact`。
- `artifact_kind = inpatient_medication_record`。
- `case_skill_run_id` 非空。
- `content_json.sections` 包含 required sections。
- `content_json._meta` 包含生成元数据。

### 9.3 V0 展示与导出

- `/skill-runs/{runId}` 能展示 artifact。
- 表格 block 能渲染。
- recommendation list 能渲染。
- Markdown 导出可打开。
- HTML 导出可打开。

### 9.4 Grounding warning

- 当生成的药品名 / 剂量在原始文本中找不到时，`content_json._meta.grounding_warnings` 有提示。
- warning 不阻塞 artifact 展示。

## 10. 明确不做

V0 不做：

- 复杂 RBAC。
- clinical reviewer gate。
- 自动临床正确性审核。
- 严格 automated publish gate。
- 自由 NL → blueprint。
- 多产物模板库。
- 浏览器在线编辑器。
- artifact_template 入库。
- AHP 公式引擎。
- 科研方法学评分引擎。
- Word / PDF 高保真导出。
- 每个 artifact block 强制 evidence。

## 11. 默认假设

- 开发环境中 admin 拥有创建、运行、确认、导出权限。
- 医生人工审核是主要质量控制机制。
- V0 的目标是让医生看到可讨论的真实产物，不是一次性做完完整平台。
- V0 用 hardcoded blueprint 是刻意选择，不是倒退。
- V1 采用 template-first，不采用 free-form NL-first。
- V2 以后再统一审查型 skill 的 artifact 输出。

## 12. 成功标准

V0 成功标准：

1. 用户可以创建住院药历 skill。
2. 系统可以根据病例 PDF 生成住院药历 artifact。
3. artifact 能落入 `review_artifact`。
4. `/skill-runs/{runId}` 能展示 artifact。
5. artifact 可导出 Markdown / HTML。
6. 医生能基于产物给出真实反馈。

V1 成功标准：

1. template-first NL authoring 能稳定生成 blueprint。
2. 相同产物类型的 section schema 稳定。
3. 医生反馈证明 artifact 比原 findings-only 输出更接近工作流。

V2 成功标准：

1. 审查型 skill 也输出审查报告 artifact。
2. findings 成为 artifact 内部 block。
3. 至少 3 类 PPTX 产物模板可运行。
