# Medical Method Creator UI/UX 计划

日期：2026-05-01

状态：v0.2.6 UI/UX 补充计划，供 Claude 评审

关联主计划：

- `tasks/medical-method-creator-implementation-roadmap-v0.2-2026-05-01.md`
- `tasks/medical-method-creator-roadmap-ledger.md`

## 1. 结论

当前主路线图已经解决了架构和 MVP 过载问题，但 UI/UX 仍不足以支撑医疗 Method Creator 的真实落地。

问题不是“界面不够漂亮”，而是：

```text
用户可能不知道从哪里新建临床方法；
用户可能把病历工作台当成普通创建入口；
旧 UI 文案仍在暗示 chart_qc-only；
弱模型、证据、预算、readiness 的限制没有被解释成可操作的下一步；
Dry-run 成功/失败没有形成清晰的发布断言视图；
页面视觉偏卡片堆叠和装饰性渐变，缺少专业工作台的稳定状态层级。
```

因此 Phase 1 不能只验收“后端能 publish”。还必须验收：

```text
用户从 /skill-studio 进入后，不需要理解 chart_qc、blueprint、runtime_bundle，也能知道：
1. 从哪里新建临床方法；
2. 当前方法属于什么类型；
3. 哪些能力已具备，哪些只是 draft-only；
4. 为什么不能发布；
5. 下一步该做什么。
```

## 2. 当前代码中的 UI/UX 问题

### 2.1 `/skill-studio` 首页入口仍会让用户迷路

当前代码：

- `frontend/src/app/(admin)/skill-studio/page.tsx`
- `STUDIO_SHORTCUTS` 同时列出 `病历工作台` 和 `NL 临床方法`。
- “开始新工作”里临床卡片标题仍是 `病历工作台`。
- 文案写着“创建和管理病例、病历、质控、用药点评等临床技能，统一进入病历工作台继续操作。”

问题：

- 用户会以为用药点评也应该从病历工作台新建。
- NL 临床方法只是快捷按钮，不像主创建路径。
- “创建”和“管理 / 精修”没有分开。

Phase 1 最小改法：

```text
临床卡片标题：创建 / 管理临床方法
主按钮：新建临床方法 → /skills/nl-author
次按钮：管理已有方法 → /skill-studio/chart
说明：用自然语言创建新方法；已生成方法进入工作台精修 facts、reasoning units、KB、dry-run。
```

不要求 Phase 1 完整重做首页四区，但不能继续让“病历工作台”承担普通用户主创建入口。

### 2.2 `/skills/nl-author` 页面骨架可复用，但术语要升级

当前页面骨架是：

```text
输入 NL
→ 绑定来源
→ Preview
→ Review 类型确认
→ Warnings
→ Dry-run 与发布
```

这个骨架正确，可以继续用。

问题：

- 页面标题仍是 `NL Clinical Method Authoring`。
- badge 里有 `PR2 主作者路径`，对真实用户没有意义。
- 页面仍使用 `review type` 作为核心术语。
- `ReviewTypeSelector` 仍说“病例质控路径”和“6 类病例质控场景”。

Phase 1 最小改法：

```text
页面标题：临床方法创建
副标题：用自然语言生成可 dry-run、可证据审计的临床方法草稿。
Review 类型确认 → 方法类型与领域变体
review type → 方法类型
candidate review types → 候选领域变体
publishable → 可进入试跑 / 可发布准备
```

### 2.3 Warnings 文案仍是 chart_qc-only

当前 `WarningsPanel` 中：

```text
NL 编辑器目前只支持 chart_qc_case_review；
其他 review 类型缺少病历章节 / facts 预设...
```

Phase 1 一旦开放 `medication_analysis_case_review`，这段会直接误导用户。

Phase 1 最小改法：

把 warning 改成 readiness 语义：

```text
method_type_not_publishable:
  当前方法类型还没有生产发布路径，可以生成 draft 和 preview，但不能 publish。

domain_variant_not_optimized:
  当前领域变体已按通用用药点评运行，尚未接入专病优化包。请重点查看证据覆盖和缺信息提示。

facts_contract_missing:
  当前方法缺少事实契约，无法稳定抽取病历事实。

weak_model_risk:
  当前方法对弱模型负担较高，建议减少 reasoning units、缩短任务描述或收窄判断点。
```

Phase 1 必须同时处理两个来源：

1. 后端不再对 `medication_analysis_case_review` emit `applicable_review_type_not_supported_by_nl_authoring`。
2. 前端即使收到旧 code，也不能显示 `chart_qc_case_review` 字面量或“请改回 chart_qc_case_review”。

Warnings 字段关系：

- `method_readiness.warnings` 是 Phase 1 UI 的主渲染来源。
- `preview.warnings` 只作为兼容 fallback。
- 后端对 `method_readiness.warnings` 的 4 个 readiness code 不再重复写入 `preview.warnings`。
- 如果同一 warning code 同时出现在两处，前端只渲染 `method_readiness.warnings` 中的版本。
- Phase 1 新 readiness code 只允许这 4 个：
  - `method_type_not_publishable`
  - `domain_variant_not_optimized`
  - `facts_contract_missing`
  - `weak_model_risk`

### 2.3.1 需要显式清理的硬编码字符串

当前代码里至少有三处会和 Phase 1 冲突：

1. `frontend/src/app/(admin)/skills/nl-author/page.tsx`

   旧文案：

   ```text
   当前 review 类型暂不支持 NL dryrun，请改回 chart_qc_case_review 后重新生成 preview
   ```

   Phase 1 改为基于 `preview.method_readiness.support_status`：

   ```text
   v2_mvp_supported:
     不显示 disabled reason

   draft_only:
     当前方法类型仍处于草稿模式，可以生成预览，但暂不支持试跑。

   planned:
     当前方法类型已列入计划，但 Phase 1 尚未开放试跑和发布。

   candidate:
     当前方法类型需要先确认方法类型或补充配置，暂不能试跑。
   ```

2. `frontend/src/app/(admin)/skills/nl-author/components/ReviewTypeSelector.tsx`

   旧文案：

   ```text
   发布白名单只包含 6 类病例质控场景。
   ```

   Phase 1 改为：

   ```text
   系统会把自然语言意图映射为方法类型和领域变体。只有 support_status 为可发布的类型才能进入 dry-run 和 publish。
   ```

3. `frontend/src/app/(admin)/skills/nl-author/components/WarningsPanel.tsx`

   旧文案：

   ```text
   NL 编辑器目前只支持 chart_qc_case_review...
   ```

   Phase 1 改为：

   ```text
   当前方法类型还没有接入可发布路径，可以继续生成 draft 和 preview，但暂不能 dry-run / publish。
   ```

### 2.4 Preview 只展示医生摘要，不展示 readiness

当前 `PreviewPanel` 展示：

- 触发条件
- 判断要点
- 需要关注的病历章节
- 输出样式
- 证据要求
- degraded markers

这些有价值，但 Phase 1 还需要一个 Method Readiness 摘要。

新增 `MethodReadinessSummary`：

```text
方法类型：用药点评
领域变体：脑卒中用药点评 / 通用用药点评 / 待确认
支持状态：可发布 / draft-only / planned / candidate
事实契约：generic_clinical_facts_contract_v1
能力链路：patient facts / clinical facts / KB retrieval / reasoning units / evidence binding / report
证据策略：非 insufficient_info finding 必须有病例证据
弱模型：通过 / warning / blocked
LLM 预算估算：预处理 N 次，推理 N 次，报告 N 次
下一步：去 dry-run / 需要补来源 / 需要确认方法类型 / 需要收窄描述
```

这块不暴露 `runtime_bundle_json`、`BlueprintDraft`、`compiled_dsl_json`，但要把平台约束翻译成用户可操作语言。

### 2.5 Dry-run 需要从 run status 升级为 assertion view

当前 `DryRunPanel` 展示：

- run status
- findings count
- run purpose
- findings preview
- approve 按钮

Phase 1 需要展示 `method_run_assertion`：

```text
试跑结论：
  succeeded / failed

发布断言：
  findings 总数
  非 insufficient_info findings
  缺病例证据 findings
  缺知识库证据 findings
  fallback-only 是否出现
  LLM logical calls
  LLM attempts
  budget exceeded

下一步：
  可以 approve
  需要补证据来源
  需要修订 reasoning unit
  需要减少方法复杂度
  需要重新 dry-run
```

按钮规则：

- `Approve` 只能在 assertion succeeded 时启用。
- publish block reason 必须显示第一优先级阻断原因。
- 不能只显示“试跑未成功，无法 approve”，要说明具体是缺证据、blocked、budget、fallback-only 还是 run failed。

### 2.6 病历工作台是维护台，不是普通新建入口

当前 `/skill-studio/chart` 顶部有“新建技能”按钮。

Phase 1 不强制删除，但需要降级和解释：

```text
标题：病历工作台
副标题：维护、精修、调试已生成的临床方法。

主按钮：返回新建临床方法
次按钮：高级新建 / 手工建临床技能
```

如果保留“新建技能”，必须提示：

```text
适合高级用户手工创建病例型或事件触发型技能；普通临床方法建议从“新建临床方法”开始。
```

## 3. UI/UX 设计原则

### 3.1 专业工作台，不做营销页

医疗 Method Creator 是高风险专业工具，不是落地页。

原则：

- 不做大 hero。
- 不用夸张渐变、大圆角装饰和营销式卡片堆叠。
- 第一屏必须显示当前工作状态、主动作和下一步。
- 页面要安静、密集但清楚，适合反复使用。

### 3.2 状态优先，而不是字段优先

用户最关心：

```text
现在能不能继续？
为什么不能？
下一步做什么？
```

所以每个阶段都应有状态条：

```text
Draft: not_started / ready / blocked
Method type: confirmed / needs_confirmation / unsupported
Evidence: sufficient / missing / not_checked
Weak model: pass / warning / blocked
Dry-run: not_run / running / passed / failed
Publish: blocked / ready / published
```

### 3.3 术语分层

面向普通作者：

- 临床方法
- 方法类型
- 领域变体
- 事实需求
- 证据要求
- 试跑
- 发布检查

面向高级调试：

- facts contract
- reasoning units
- runtime bundle
- method_run_assertion
- llm_call_audit
- capability alias

默认 UI 使用普通作者术语；高级字段折叠到 debug / advanced 面板。

Readiness Summary 默认显示 label，不直接显示技术 ID：

```text
事实需求：通用临床事实 v1
高级详情：generic_clinical_facts_contract_v1
```

同理：

```text
方法类型：用药点评
高级详情：medication_analysis_case_review

领域变体：脑卒中用药点评
高级详情：stroke_medication_review
```

### 3.4 低误操作

必须避免：

- review type 改了但用户不知道要重新 preview。
- dry-run 结果过期但仍可 approve。
- 来源文档变了但 preview / dry-run 仍显示旧状态。
- draft-only 类型看起来像可发布。
- 弱模型 warning 被用户误认为无关紧要。

规则：

```text
任何影响 draft 的改动 → 下游 preview/dry-run/approval/publish 状态失效。
任何影响来源的改动 → preview 和 dry-run 必须重新生成。
任何影响方法类型的改动 → readiness 重新计算。
任何 publish 阻断 → 显示第一阻断原因 + 下一步动作。
```

Phase 1 invalidation matrix：

| 用户动作 | Preview | Dry-run | Approval | Publish |
|---|---|---|---|---|
| 修改 NL 描述 | stale | stale | invalid | blocked until preview |
| 修改来源类型 | stale | stale | invalid | blocked until preview |
| 增删来源文档 | stale | stale | invalid | blocked until preview |
| 修改方法类型 | stale | stale | invalid | blocked until preview |
| 修改领域变体 | stale | stale | invalid | blocked until preview |
| 切换 fixture | unchanged | stale | invalid | blocked until dry-run |
| 修改版本号 / 发布备注 | unchanged | unchanged | unchanged | recompute publish form only |

前端不能只 reset `publishOutcome`。凡是影响来源、描述、方法类型和领域变体的动作，都必须让 preview 或 dry-run 明确显示 stale。

### 3.5 防迷路

导航必须形成固定心智：

```text
新建临床方法 → NL 临床方法 / Clinical Method Creator
精修已有方法 → 病历工作台
编排多个技能 → 流程编辑器
导入已有内容 → Package Studio
```

所有入口文案必须和这个心智一致。

### 3.6 弱模型时代的解释性

弱模型限制不能只作为后端 validator 报错。

UI 必须解释：

```text
为什么这个方法对弱模型风险高？
是 reasoning unit 太多？
checkpoint 太多？
单次 prompt 太长？
需要模型自主选工具？
需要反复全文阅读？
```

并给出动作：

```text
减少审查单元
缩短任务描述
拆成两个方法
先用通用用药点评，后续补专病优化
补充 KB 或病例来源
```

### 3.7 美观性标准

Phase 1 不追求大 redesign，但必须满足：

- 首页入口清楚，不像一堆平级按钮。
- 临床创建页减少装饰性渐变，强调状态、证据和下一步。
- 卡片圆角控制在系统已有风格内，不继续扩大装饰性 `rounded-[28px]`。
- 状态颜色一致：
  - success: 可继续 / 通过
  - warning: 需要确认 / 可继续但有风险
  - danger: 阻断 / 不可发布
  - info: 系统自动推断 / 运行中
- 按钮文案短而明确：
  - 生成预览
  - 重新生成
  - 开始试跑
  - 批准试跑
  - 发布
  - 返回修订
- 移动视口下按钮不挤压，badge 不堆成不可读长串。

Phase 1 明确删除或替换：

```text
rounded-[28px] → rounded-xl 或系统标准 Card radius
装饰性 cyan gradient hero → muted / card background + 状态条
PR2 主作者路径 badge → 删除
长英文标题 NL Clinical Method Authoring → 临床方法创建
```

状态主显示策略：

```text
删除或弱化当前 Draft / Dry-run / Publish 三格装饰 hero。
主状态放到 Method Readiness Summary。
页面顶部只保留简短标题、当前 draft 状态和主动作。
```

## 4. Phase 1 UI Track

### UI-1：Skill Studio 临床入口纠偏

目标：

让用户明确：

```text
新建临床方法走 NL Creator。
已有方法精修走病历工作台。
```

文件范围：

- `frontend/src/app/(admin)/skill-studio/page.tsx`

验收：

- 临床区主动作是“新建临床方法”。
- 次动作是“管理已有方法”。
- `STUDIO_SHORTCUTS` 不再让 `病历工作台` 和 `NL 临床方法` 以同等创建入口出现。
- 文案不再写“用药点评统一进入病历工作台创建”。

`STUDIO_SHORTCUTS` 处理方式：

```text
NL 临床方法 → 新建临床方法
病历工作台 → 管理临床方法
```

两者可以同时保留，但 label 必须体现主次关系，不能继续像两个平级创建入口。

### UI-2：NL Authoring 术语升级

文件范围：

- `frontend/src/app/(admin)/skills/nl-author/page.tsx`
- `frontend/src/app/(admin)/skills/nl-author/components/ReviewTypeSelector.tsx`
- `frontend/src/app/(admin)/skills/nl-author/components/WarningsPanel.tsx`

验收：

- 标题使用“临床方法创建”。
- 不出现 `PR2 主作者路径`。
- `Review 类型确认` 改为 `方法类型与领域变体`。
- 不出现“6 类病例质控白名单”。
- 不出现“只支持 chart_qc_case_review”。
- `dryrunDisabledReason` 不出现“请改回 chart_qc_case_review”。
- Selector 主显示 method type，domain variant 作为子项或 sub-label。
- `legacy_review_type` 不直接展示给普通作者，只能进入 advanced/debug。
- `nl-author` 页面主 state key 改为 `method_type + domain_variant`，不再以 `applicable_review_type` 作为主 key。
- Select 不再平铺所有 medication 亚型为同级 publishable 类型；至少按下面结构展示：

```text
病历质控 existing_supported
用药点评 v2_mvp_supported
  脑卒中用药点评 domain_variant
  CAP 用药点评 domain_variant
  PPI 用药点评 domain_variant
  抗菌药用药点评 domain_variant
```

### UI-3：Readiness Summary

文件范围：

- `PreviewPanel` 或新增 `MethodReadinessSummary`。

验收：

- Preview 后能看到：
  - 方法类型
  - 领域变体
  - 支持状态
  - facts contract
  - capability chain
  - evidence policy
  - weak model status
  - LLM budget estimate
  - next action

`capability_chain` 默认展示不超过 6 个用户可读环节，例如病例预处理、事实抽取、知识检索、证据绑定、临床推理、报告生成。底层 `required_capabilities` 原始 ID 只进入 advanced/debug，不直接堆到普通作者界面。

Phase 1 可以先用 preview response 中已有字段 + 后端新增 readiness 字段，不强行一次性接完整 registry UI。

### UI-4：Dry-run Assertion View

文件范围：

- `DryRunPanel`

验收：

- 展示 `method_run_assertion`。
- 展示 evidence coverage。
- 展示 LLM call audit summary。
- approve 按钮受 assertion 控制。
- publish blocked 时显示下一步动作。

### UI-5：病历工作台定位调整

文件范围：

- `frontend/src/app/(admin)/skill-studio/chart/page.tsx`
- `frontend/src/components/chart-skill/ChartSkillWorkbenchV2.tsx`

验收：

- 页面副标题改成“维护、精修、调试已生成的临床方法”。
- 新建按钮降级为“高级新建”或增加说明。
- 页面提供返回“新建临床方法”的明显入口。
- 工作台内保留高级编辑能力，但默认不暗示普通作者要从这里开始。
- 新建 dialog 标题不能继续只是“新建病历类技能”。Phase 1 改为：

```text
高级新建 chart_qc / 事件触发技能
```

- Dialog body 顶部必须提示：

```text
普通用药点评或新的临床方法建议从“新建临床方法”开始；这里适合高级用户手工创建病历质控或事件触发技能。
```

- `clinical_case` 默认 preset 为 `chart_qc_inpatient_v1` 的事实必须在 UI 中解释为 chart_qc 高级模板，不让用户误以为这里能创建 medication analysis V2。

### UI-6：视觉和响应式验收

验收方式：

- 桌面视口：1440 x 900
- 窄桌面：1024 x 768
- 移动视口：390 x 844

检查项：

- 主路径按钮首屏可见。
- 文案不溢出按钮。
- badge 不挤压成不可读。
- warning / blocked / ready 状态颜色一致。
- preview / dry-run / publish 阻断原因首屏或一屏内可见。
- 无明显文本重叠。
- 不再出现 `rounded-[28px]`。
- NL 创建页主视觉不再使用装饰性 cyan gradient hero。
- Method Readiness Summary 是主状态区域；顶部 hero 不再和 readiness 重复抢注意力。

Phase 1 实现后应使用 Playwright 或浏览器截图做基本视觉检查。

PR 填写约定：

- 三个视口字段可以填写 `pass`、`fail` 或截图/录屏链接。
- 如果填写 `pass`，PR 描述中必须说明检查过的页面和关键状态。
- 第一波 Phase 1 PR 必须作为样板完整填写 UI/UX 字段，避免模板退化为空表。

## 5. UI 与后端契约

Phase 1 后端 response 应尽量提供 UI 需要的状态，而不是让前端猜。

建议新增或扩展 preview response：

```yaml
method_readiness:
  method_type: medication_analysis_case_review
  method_type_label: 用药点评
  domain_variant: stroke_medication_review | null
  domain_variant_label: 脑卒中用药点评 | null
  legacy_review_type: stroke_medication_review | null
  support_status: existing_supported | v2_mvp_supported | draft_only | planned | planned_hybrid | candidate
  publish_gate: existing_gate | after_dryrun | never
  publish_allowed_now: boolean
  publish_blocked_reason: string | null
  facts_contract_id: generic_clinical_facts_contract_v1
  facts_contract_label: 通用临床事实 v1
  capability_chain:
    - group_id: facts_extraction
      group_label: 病例事实抽取
      capability_ids:
        - extract_patient_facts
      status: ready
    - group_id: evidence_retrieval
      group_label: 证据检索
      capability_ids:
        - pre_retrieve_kb
        - retrieve_evidence
      status: ready
  evidence_policy_summary: 非缺信息结论必须有病例证据
  weak_model:
    status: pass | warning | blocked
    reasons:
      - string
    suggested_actions:
      - string
  llm_budget_estimate:
    preprocessing_calls: integer | null
    reasoning_calls: integer | null
    reporting_calls: integer | null
  next_action:
    code: run_dryrun | confirm_type | bind_source | revise_description | blocked
    label: string
  warnings:
    - code: method_type_not_publishable | domain_variant_not_optimized | facts_contract_missing | weak_model_risk
      severity: info | warning | blocking
      message: string
```

字段迁移规则：

```text
method_type 是 V2 canonical 字段，普通作者 UI 主显示它。
domain_variant 是 method_type 下的领域变体，普通作者 UI 显示为子项或 sub-label。
legacy_review_type 是 DB / legacy API 兼容字段，默认隐藏，只在 advanced/debug 显示。
applicable_review_type 是旧 preview response alias；Phase 1 前端不再把它作为主显示字段或主 state key。
capability_chain 由后端按 group_id / group_label 聚合后返回，前端默认展示 group_label 与 status，不把 10 个以上底层能力逐条展示给普通作者。capability_ids 可保留给 advanced/debug 和排障。
```

`support_status` 统一 6 值：

```text
existing_supported
v2_mvp_supported
draft_only
planned
planned_hybrid
candidate
```

发布门禁字段：

```text
publish_gate 是类型级门禁：existing_gate / after_dryrun / never。
publish_allowed_now 是当前时刻是否可发布：Preview 阶段通常为 false，dry-run assertion 通过后才可能为 true。
publish_blocked_reason 给 UI 展示原因，例如 awaiting_dryrun、assertion_failed、type_not_publishable。
```

Dry-run response 应提供：

```yaml
method_run_assertion:
  status: succeeded | failed
  final_outcome: normal | insufficient_info | blocked
  finding_count: integer
  evidence_link_count: integer
  findings_without_patient_evidence_count: integer
  findings_without_required_knowledge_evidence_count: integer
  fallback_only: boolean
  llm_call_count_actual: integer | null
  llm_attempt_count_actual: integer | null
  budget_exceeded: boolean
  blocking_reasons:
    - string
  next_action:
    code: approve | revise | bind_evidence | reduce_complexity | rerun
    label: string
```

## 6. 非目标

Phase 1 UI 不做：

- 完整 Method Type Registry 管理后台。
- 完整 Capability Catalog 管理后台。
- 全量 Package Studio redesign。
- 删除病历工作台。
- 大规模重写 ChartSkillWorkbenchV2。
- 多角色权限矩阵。

Phase 1 也不做：

- commit hook / CI 强制截图。
- 完整设计系统重构。
- 大规模替换所有 `rounded-2xl`。

但 Phase 1 必须实际创建 `.github/pull_request_template.md` 或等价 PR 模板文件，不能只停留在 requirement 文档。

## 7. Claude 评审问题

请 Claude 重点评审：

1. UI-1 到 UI-6 是否足以支撑 Phase 1 medication analysis MVP。
2. 是否还有会让用户误以为“所有类型都已可发布”的文案。
3. 是否还有 chart_qc-only 旧文案会和 medication analysis 冲突。
4. Readiness Summary 是否足以解释弱模型、证据和预算限制。
5. Dry-run Assertion View 是否足以防止误 approve / 误 publish。
6. 病历工作台“高级维护台”的定位是否清楚。
7. Phase 1 UI 范围是否过大，是否需要再切成最小 PR。

## 8. 最终结论

Medical Method Creator 的 Phase 1 成功标准不是：

```text
后端能创建并发布一个 medication_analysis skill。
```

而是：

```text
用户能从 Skill Studio 清楚进入临床方法创建；
能看懂方法类型、领域变体、readiness 和阻断原因；
能通过 dry-run assertion 安全决定是否 approve；
不会被旧 chart_qc-only 文案误导；
弱模型限制能被解释成可操作的下一步。
```

这部分必须和后端 Phase 1 并行规划，不能留到“实现完再美化”。
