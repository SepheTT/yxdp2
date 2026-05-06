# Skill Builder Archetype 重新设计讨论

> 本文是讨论纪要 + plan 修改指南。
>
> 不替代 `tasks/low-code-clinical-skill-builder-v1-plan-2026-05-06.md`,而是**指导 codex 如何修改这份 plan**。
>
> 讨论双方:用户(产品方) + Claude(reviewer)。

## 0. 文档定位

本文记录从 "Low-Code Clinical Skill Builder v1 plan(原版)" 到 "Archetype + AI Draft + Domain Editor 模式" 的讨论演进过程,以及对原 plan 文件的具体修改建议。

读完本文后,codex 应该能:

1. 理解每个判断为什么改变(不是凭空换方案)
2. 在原 plan 文件上做精确修改(知道改哪几节、改成什么)
3. 知道哪些设计已经确定、哪些可以继续讨论

## 1. 讨论上下文

### 1.1 起点

V0 (`tasks/artifact-first-clinical-method-v0-execution-2026-05-05.md`) 已完成,4 个 hardcoded artifact blueprint 跑通 runtime 闭环。

### 1.2 codex 提出 v1 plan

`tasks/low-code-clinical-skill-builder-v1-plan-2026-05-06.md` 提出 "Low-Code Clinical Skill Builder",核心是:

- Node Registry(平台基础节点 + 医疗能力节点 + 组合模板节点)
- 两种 Builder 模式(模板模式 + 自由工作流模式)
- workflow_blueprint compiler

### 1.3 用户找 Claude review 这份 plan

第一轮 review 后讨论持续展开。本文记录的是讨论过程中**判断不断被挑战和修正**的过程。

## 2. 讨论的 5 个关键转折

### 2.1 转折 1:Claude 第一轮 review 质疑"时机错了"

**Claude 立场**:V0 没真实临床用户、没反馈,这时候做 Skill Builder 抽象框架是基础设施优先,在猜需求做架构。应该先把 1 个 artifact 做到临床可交付水平,拿试点反馈再抽象。

**评估**:这个判断**部分错**——Claude 当时没看到创作侧扩展性已经触墙。

### 2.2 转折 2:用户给讨论摘要,Claude 承认创作侧痛点是真的

用户提供 `tasks/low-code-clinical-skill-builder-discussion-summary-2026-05-06.md`,展示 codex 与用户的讨论脉络,关键发现:

- "主要药历"在原 skill 框架(基于审查项目/检查点)里**结构性不匹配**
- 4 个 hardcoded blueprint 是临时方案,每多一个 skill 都让研发写代码不可扩展

**Claude 修正**:V0 之后做更可扩展的创作层方向有价值,不是过度工程。**消费侧痛点(产物质量、HIS 对接)出现得晚,创作侧痛点已经先到了**。

### 2.3 转折 3:Claude 提出"模板参数化"作为更便宜的替代

**Claude 立场**:plan 里"脑卒中点评"和"山东药历"的例子说明 80% 的扩展性需求是"复用模板 + 参数化",不需要 Node Registry。

提议路径:

```
V1.0 (2-3 周): 模板 JSON 化 + 参数化
  - 不引入 Node 概念
  - 4 个 blueprint 提到 JSON registry,UI 可参数化
  - 让真实用户跑 2-4 周后再决定要不要 Node
```

### 2.4 转折 4:用户反例击中盲点 → chat → 固化模式

**用户反例**:

> "有个专家突然想做一个把这个患者病历做重点摘要的 skill,方便 PPT 引用或分享给其他医生,能覆盖吗?"

**Claude 承认**:纯模板参数化覆盖不了"自创新产物形态"。

**但提出更精细的拆解**:

- 这种"临时一次性"需求**不该做成 skill**(skill 是 reusable 概念),应该走 chat / 一次性 generation
- 真长期复用的需求才升级成 skill,且应该是**chat → 固化**而不是从空白工作流搭

**chat → 固化模式**的核心:

```
探索阶段(chat)
  专家不知道自己要什么 → 试 → 看结果 → 调 → 满意
  ↓
固化阶段(auto-extract)
  系统识别"稳定模式" → 提示固化 → 用户确认 → 生成 skill
```

完整场景模拟见本文 §4.2。

### 2.5 转折 5:用户给 pptx → Claude 看到"复杂场景的真实分布"

用户提供 `副本药学产品.pptx`,12 张 slide 涵盖了医院药学的真实 skill 场景:

| slide | skill | 核心能力 |
|---|---|---|
| 1 | 住院药历 | sections 结构化产物 |
| 2 | 用药综合评价管理 | **多模块闭环 + 实时预警** |
| 3 | 危重患儿方案评估 | **多行动并行 + 闭环** |
| 4 | PPI 应激溃疡预防 | **决策树 + 条件分支** |
| 5 | 治疗药物阶段总结 | **多轴线分析** |
| 6 | 患者用药教育 | sections + 简单分支 |
| 7 | 用药重整 | **diff 引擎** |
| 8 | 用药审核与干预 | **5 步审核 + 决策点** |
| 9 | PICU 24h 监护 | **时间状态机/循环** |
| 10-11 | 集采药品评价 | **AHP 三级指标 + 评分公式** |
| 12 | 病例科研思路 | 三阶段串行 + 发散 |

**Claude 的判断变化**:

- chat 固化只能覆盖 2-3 个简单场景(1, 5, 6 部分)
- 模板参数化只能覆盖少数已知形态扩展
- **大部分真实临床场景需要决策树 / 评分 / diff / 闭环 / 多轴线** —— 这些复杂场景是真实需求,不是想象需求
- Node Registry / 工作流编排不是过度工程,是终局形态

**Claude 第一次退步**:提出"先按场景做 4-6 个 hardcoded workflow,沉淀够了再抽 Registry",避免凭空设计 Registry。

### 2.6 转折 6 (关键):用户挑战 hardcode workflow 不可扩展

**用户挑战**:

> "难道这个,你不能帮我进行设计吗?然后让医生可以对你设计的结果进行编辑。因为这个不可能完全每个医院都一样,本身就是由 builder 自动创建,然后医生在这个基础上进行修改吧?"

**Claude 第二次修正**:用户说对了。

- PPI 决策树:每家医院的危险因素阈值、决策点不一样
- 集采评分:每家医院/每个项目的指标权重和评分细则不一样
- 用药 diff:专科不同规则不同
- PICU 流程:每家医院流程不一样

**研发 hardcode workflow 内容 = 永远改不完**。

**正确的拆分**:

```
研发提供:                AI 提供:              医生提供:
─────────────────────────────────────────────────────────
Workflow Archetype       从指南/SOP/描述      在领域专用编辑器
(类型骨架)        ←━━━  起草 draft     ━━━→  里编辑内容
+ Domain Editor UI                            + 发布 skill
+ Runtime Compiler
```

研发 hardcode 的是**类型骨架**(决策树 / 评分 / diff 这些**形式**),不是具体内容。

**这是讨论的最终结论。**

## 3. 关键判断变化总结

| 议题 | 讨论开始时立场 | 最终立场 |
|---|---|---|
| Skill Builder 时机 | "V0 之后该做产物质量,不是 Builder" | "创作侧痛点真实,Builder 该做" |
| Node Registry 必要性 | "模板参数化够,不需要 Node" | "复杂场景真实需要,但不应通用 Node Registry,而是 Archetype" |
| AI 自动生成 workflow | "NL → blueprint 是研究问题,推迟" | "对复杂 workflow 是产品核心,不是研究问题——医生编辑兜底" |
| 研发 vs 用户的边界 | "研发交付节点,用户编排" 或 "研发交付 hardcoded workflow" | "研发交付 archetype 半成品,AI 起草内容,医生编辑" |
| chat → 固化 | (新提出) | 作为简单产物的入口保留 |
| 落地顺序 | plan 原版:Node Registry → 模板模式 → 工作流 | 修订:模板参数化 → chat 固化 → 按 archetype 一个个攻克 |

## 4. 最终设计:Archetype + AI Draft + Domain Editor

### 4.1 三层架构

```
┌──────────────────────────────────────┐
│ Builder UI (三种入口共存)              │
│   ├─ 模板参数化 (复用已有产物)          │
│   ├─ chat → 固化 (简单自创产物)         │
│   └─ Archetype + AI Draft (复杂场景)   │
└─────────────────┬────────────────────┘
                  ↓
┌──────────────────────────────────────┐
│ Workflow Archetype 体系                │
│   - linear_artifact                   │
│   - decision_tree                     │
│   - weighted_scoring                  │
│   - diff_engine                       │
│   - multi_axis_analysis               │
│   - iterative_loop                    │
│ 每种含: schema + Domain Editor + AI 起草 prompt + Compiler │
└─────────────────┬────────────────────┘
                  ↓
┌──────────────────────────────────────┐
│ Existing Skill Runtime                │
│   skill_versions / review_run /       │
│   case_skill_run / review_artifact    │
└──────────────────────────────────────┘
```

### 4.2 Workflow Archetype 列表

研发只需要做 5-6 个 archetype,长期稳定。每个 archetype 含:

- **数据 schema**:存在 `authoring_bundle_json` 里
- **Domain Editor UI 组件**:每个 archetype 一种,不是通用画布
- **AI 起草 prompt**:从指南 PDF / 自然语言描述 / 已有模板抽取生成 draft
- **Runtime Compiler**:把医生编辑后的配置编译成 LangGraph 节点序列

| Archetype | 覆盖 pptx 场景 | Domain Editor | 核心数据 schema |
|---|---|---|---|
| `linear_artifact` | 1, 5, 6, 12 部分 | 表单(V0 已有) | sections + blocks |
| `decision_tree` | 4, 8 | 树形可视化 + 节点表单 | 决策点 + 分支 + 动作 |
| `weighted_scoring` | 10-11 | 三级表格 + 权重校验 | 指标层级 + 权重 + 评分细则 |
| `diff_engine` | 7 | 维度配置表 + 规则编辑 | 数据源 + diff 维度 + 规则 |
| `multi_axis_analysis` | 3, 5 | 多列布局 + 每列 sections | 轴线 + 每轴 sections |
| `iterative_loop` | 2, 9 | 时间线 + 每点动作表 | 触发条件 + 时间槽 + 每槽动作 |

### 4.3 AI Draft 三种来源

medieval 起草 draft 的输入有三种:

A. **指南 PDF / SOP 文档上传** → 系统抽取核心结构 → 输出 archetype JSON
B. **医生自然语言描述** → 系统起草初版
C. **已有 archetype 实例 + 修改需求** → 系统改造

输出的 draft 必须**强 schema 约束**(用 instructor + pydantic),保证 JSON 合法。

### 4.4 Domain Editor 关键设计原则

1. **不是通用节点画布**——每个 archetype 一个专业 UI(决策树编辑器、评分表编辑器、diff 配置表)
2. **医生看不到 JSON / Node ID / Edge / Schema**——所有界面用业务语言
3. **强校验内置**——评分权重之和必须 = 100、决策树必须有 end node、diff 维度必须 ≥1 等
4. **支持本院补充**——医生能加自定义因子(如本院补充危险因素),不能改 archetype 结构

### 4.5 Runtime Compiler 设计

每个 archetype 有自己的 hardcoded compiler,把医生编辑的配置编译为 LangGraph 节点序列。

例:`decision_tree` archetype 的 compiler 输出:

```
extract_patient_facts → evaluate_criteria → branch → action_node → monitoring
```

例:`weighted_scoring` archetype 的 compiler 输出:

```
collect_indicators (LLM) → score_calculator (确定性) → generate_summary (LLM)
```

**这意味着不需要通用 Node Registry**,每个 archetype 自带 compiler。

## 5. 三种创作入口共存

### 5.1 模板参数化模式

- **覆盖**:已知产物形态的扩展(脑卒中点评、山东药历、降糖药专项点评)
- **本质**:`linear_artifact` archetype 的简化入口
- **用户体验**:选模板 → 填名字 → 改 section / KB / 关注点 → 保存

### 5.2 chat → 固化模式

- **覆盖**:简单自创产物(病例摘要、教育卡、阶段总结)
- **本质**:`linear_artifact` archetype + AI Draft from 对话历史
- **用户体验**:在 chat 里反复试 → 满意后系统提示固化 → 4 子任务抽取 blueprint → 用户确认 → 生成 skill
- **完整流程见 §6 给 codex 的实施细节**

### 5.3 Archetype + AI Draft 模式

- **覆盖**:复杂临床流程(决策树、评分、diff、多轴线、闭环)
- **本质**:6 种 archetype 任选 + AI 起草 + Domain Editor 编辑
- **用户体验**:选 archetype → 上传指南 PDF / 描述需求 → AI 起草 → Domain Editor 编辑 → 保存

### 5.4 三种模式如何选(给医生的决策树)

```
我想做的 skill...

Q1: 是已有产物形态的扩展吗(药历换专科 / 点评换药物)?
    → 模板参数化模式

Q2: 是简单的产物输出(摘要 / 教育卡 / 阶段总结),
    我心里没完全想清楚结构?
    → chat 固化模式 (默认推荐 chat 入口)

Q3: 涉及决策树 / 评分公式 / 用药 diff / 多轴线 / 闭环监护?
    → Archetype + AI Draft 模式
    → 选对应 archetype + 上传指南 PDF
```

**重要**:不在第一屏暴露"选模式"的复杂度。

- Builder 主入口默认推"模板模式"
- chat 入口本身就是 chat 固化模式(无需用户选)
- Archetype 模式在"高级创作"或"从指南文档创建"入口暴露

## 6. 对 plan 文件的具体修改

以下章节按 `tasks/low-code-clinical-skill-builder-v1-plan-2026-05-06.md` 现有结构给出修改清单。

### 6.1 §0-§3 (背景 / 总体架构)

**保留**大部分内容,但作以下调整:

- §1.2 "我们是不是在做一个 Coze / Dify?"——保留对比表,加一句:**我们也不是节点积木式的低代码,而是 Archetype 半成品 + AI 起草 + 医生编辑**。
- §3.1 三层架构图——把"Node Registry + Workflow Blueprint Compiler"改为"**Archetype 体系(每种含 schema + Editor + Compiler + AI 起草 prompt)**"。
- §3.2 数据落地——保留(`authoring_bundle_json` 仍是落地点)。

### 6.2 §4 节点体系 → 改为 §4 Archetype 体系

**整章重写**,内容参考本文 §4.2 / §4.3 / §4.4 / §4.5。

删除:

- §4.1 "节点不是任意 prompt"——改为"Archetype 不是任意 workflow"
- §4.2 三级节点表(平台基础 / 医疗能力 / 组合模板)——**整个表删除**
- §4.3 自定义 LLM 节点——**整个删除**(不再需要节点概念)

新增:

- 6 种 archetype 列表(本文 §4.2 表格)
- AI Draft 三种来源(本文 §4.3)
- Domain Editor 设计原则(本文 §4.4)
- Runtime Compiler 设计(本文 §4.5)

### 6.3 §5 Builder 两种模式 → 改为 §5 三种创作入口

**重写**,内容参考本文 §5。

调整后的小节:

- §5.1 模板参数化模式(原"模板模式")——保留主体,明确它是 `linear_artifact` archetype 简化入口
- §5.2 chat → 固化模式(**新增**)——参考本文 §5.2 + 给 codex 的实施细节(本文 §7)
- §5.3 Archetype + AI Draft 模式(原"自由工作流模式"重写)——核心是 archetype + AI 起草 + Domain Editor,**不是 5 个最小节点的工作流**

删除:

- §5.2 自由工作流模式——彻底删除"5 个最小节点 case_input / asset_retrieval / llm_structured_section / artifact_compose / artifact_output"的设计
- §5.3 模板与工作流的关系——并入新的 §5.4

新增:

- §5.4 三种模式如何选——参考本文 §5.4 决策树

### 6.4 §6 Runtime 编译策略

**调整**,核心改动:

- §6.1 V1 不新建一套 runtime——保留(仍走 LangGraph)
- §6.2 workflow_blueprint 示例——**改为给三种 archetype 各一个示例**:
  - `decision_tree` (PPI 例子,本文 §[补充])
  - `weighted_scoring` (集采评价例子)
  - `diff_engine` (用药重整例子)
- §6.3 稳定性策略——保留,加一条:**AI Draft 不能直接发布,必须经医生 Domain Editor 确认**

### 6.5 §7 与旧 V1-V3 的重排 → 更新为 archetype 路线

旧路线和新 V1-V3 都被本次讨论再次重排,新路线:

```
V1.0 (3 周):  模板参数化 (linear_artifact archetype 完善)
V1.1 (5 周):  chat → 固化 (linear_artifact 的 AI Draft from 对话)
V1.2 (4-5 周): decision_tree archetype (最高临床 ROI)
V1.3 (3-4 周): weighted_scoring archetype
V1.4 (3-4 周): diff_engine archetype
V1.5+:       multi_axis_analysis, iterative_loop, 编辑/导出体验打磨
V2.0+:       artifact_template 表迁移 / 模板管理后台
```

**关键**:不再有"先做 Node Registry"这一步——Node Registry 这个概念**永远不做**,archetype + AI 起草 + 编辑器已覆盖所有真实场景。

### 6.6 §8 分批实施计划 → 整个重写

参考本文 §8。删除原 batch 1-5(基于 Node Registry),改为按 archetype 分阶段。

### 6.7 §9 前端形态 → 调整

- §9.1 不做拖拽画布——保留(现在更不需要了)
- §9.2 两个入口 → 改为**三个入口**(模板 / chat / 高级 archetype)
- §9.3 自定义 prompt 位置——**整个删除**(不再有自定义 LLM 节点的概念)
- 新增 §9.4:Domain Editor 形态——每个 archetype 的编辑器 UI 概要

### 6.8 §10 后端数据与 API → 调整

调整 API 表:

| Method | Path | 用途 | 备注 |
|---|---|---|---|
| GET | `/api/v1/skill-builder/archetypes` | 返回 archetype 列表 | **替代** `/skill-builder/nodes` |
| GET | `/api/v1/skill-builder/templates` | 返回 linear_artifact 子模板 | 保留 |
| POST | `/api/v1/skill-builder/draft-from-pdf` | 上传 PDF 起草 archetype draft | **新增** |
| POST | `/api/v1/skill-builder/draft-from-text` | 自然语言起草 archetype draft | **新增** |
| POST | `/api/v1/skill-builder/draft-from-chat` | 从 chat 历史固化为 linear_artifact | **新增** (chat 模式) |
| POST | `/api/v1/skill-builder/validate-archetype` | 校验 archetype 配置 | 替代 `validate-workflow` |
| POST | `/api/v1/skill-builder/create-skill` | 从 archetype 配置创建 skill | 调整 body schema |

删除:

- `/skill-builder/nodes` API
- workflow_blueprint 概念

### 6.9 §11 风险与取舍 → 更新

保留 §11.1 (避免医疗版 Coze) / §11.2 (模板模式太死) 的规避思路,但实质风险变化:

- §11.3 节点越做越多 → **改为**:archetype 越做越多 → 规避:每个 archetype 必须覆盖至少 2 个真实临床场景
- §11.4 自由工作流执行不稳定 → **改为**:AI Draft 起草不准 → 规避:医生 Domain Editor 强制人工确认 + 强 schema 校验

新增:

- §11.5 Domain Editor 工程量低估——每个 archetype 一个专业 UI 比通用画布工程量更大,需要逐个评估

### 6.10 §12 推荐优先级 → 重写

按 archetype 落地顺序排:

最高优先级:

1. linear_artifact archetype 完善(模板参数化)
2. chat → 固化 (AI Draft from chat)
3. decision_tree archetype (临床场景密度最高)
4. weighted_scoring archetype

中优先级:

- diff_engine archetype
- multi_axis_analysis archetype

暂缓:

- iterative_loop archetype
- artifact_template 表迁移
- 审查型 artifact 化

### 6.11 §13 用户疑问 → 更新

保留原回答主体,加一组新问答:

**问:模板没覆盖、chat 也不够,怎么办?**
答:进入 archetype 模式,选决策树/评分/diff 等类型,上传指南 PDF 让 AI 起草,然后在 Domain Editor 里编辑。

**问:AI 起草不准怎么办?**
答:Domain Editor 是强制步骤,医生必须确认每个决策点/评分项/diff 规则才能保存。AI 是起草助手,不是终局判断者。

**问:每家医院规则不一样,会不会要研发改代码?**
答:不会。规则差异都在 archetype 配置里(由医生在 Domain Editor 编辑),研发只维护 archetype 骨架。

## 7. chat → 固化模式实施细节(给 codex)

本节详细说明 chat → 固化模式的工程实现,因为 plan 原版没有这个概念。

### 7.1 整体路径

```
1. 医生在 chat 入口上传病历 PDF + 一句话需求
2. 系统识别为"产出型对话",走 generate_artifact 路径,
   输出结构化 sections (不是 markdown 字符串)
3. 前端渲染成 markdown 给医生看
4. 医生调整 → 系统更新"evolving_schema_state"(显式维护)
5. 医生满意后,系统按规则判定"模式稳定" → 提示固化
6. 后台 4 子任务抽取 blueprint:
   A. sections 结构(规则,无 LLM)
   B. 每 section 的 instruction(LLM 短任务,每 section 一次)
   C. 参数化字段识别(启发式 + LLM 短任务)
   D. skill 名字描述(LLM 短任务)
7. 拼出 archetype=linear_artifact 配置 → 给医生预览编辑
8. 确认 → 调 from-blueprint API → 创建 published skill
```

### 7.2 chat 状态管理

新增显式 state:

```python
class ChatArtifactState:
    evolving_schema: dict  # 当前 sections + block_type + 每 section 的 instruction
    iteration_count: int    # 累计成功生成轮数
    last_stable_at: int     # 上次 schema 稳定的轮数
    user_adjustments: list  # 历次用户反馈原文
```

每轮 generation 把 evolving_schema 显式注入 system prompt,**不依赖原生 chat memory**。

### 7.3 固化触发规则

不依赖 LLM:

- `iteration_count >= 2` 且
- 最近 2 轮 sections + block_type 完全一致(用 hash 比较)且
- 用户没在最近 2 轮做大幅调整(没新增 section / 没改 block_type)

满足后弹温和提示。

### 7.4 4 子任务抽取设计

每个子任务都是**短输入 + 强 schema + 简单产出**,适配 27B 量级模型:

#### 子任务 A:sections 结构(规则)

读最近 N 轮 evolving_schema 取交集。无 LLM。

#### 子任务 B:每 section 的 instruction

每 section 一次 LLM call:

```
input: 该 section 的 chat 反馈(过去 N 轮用户对它的所有调整原话)
       ~500 tokens
task: 总结成一条 ≤ 50 字的生成 instruction
output: "保留诊断、年龄、性别;不展开既往史"
```

短输入短输出,27B 完全够。

#### 子任务 C:参数化字段识别

启发式扫高频关键词("心衰"/"LVEF"/"BNP" 等专科术语) + LLM 判断哪些应参数化。

#### 子任务 D:skill 名字描述

LLM 短任务,输入对话主题摘要,输出 1-2 句话。

### 7.5 fallback 设计

- 子任务 B 抽出的 instruction < 5 字 / 过于泛泛 → 直接用用户调整反馈原话拼接
- 子任务 C 抽不出参数化字段 → 留空,医生可手动加
- 任何子任务失败 → 不阻断,医生在预览界面手动补充

### 7.6 27B 模型可行性

- **chat 内 artifact generation**:✅ 等同 V0 generator,已验证
- **保持 schema 一致性**:✅ 显式 state 注入,不靠模型记忆
- **抽 instruction**:✅ 短任务,instructor 兜底
- **整体 meta-summarize chat**:❌ 27B 不够 → 拆成 4 子任务避开

**前提**:绝对不要让 27B 一次性"读 10K 对话历史输出完整 blueprint",必须 chain-of-task 拆解。

## 8. 落地顺序总表

| Phase | 内容 | 周数 | 累计覆盖场景 |
|---|---|---|---|
| 1 | 模板参数化(linear_artifact 完善) | 3 | pptx 场景 1, 6 + 各种参数化扩展 |
| 2 | chat → 固化 | 5 | pptx 场景 5, 12 部分简单产物 |
| 3 | decision_tree archetype | 4-5 | pptx 场景 4, 8 |
| 4 | weighted_scoring archetype | 3-4 | pptx 场景 10-11 |
| 5 | diff_engine archetype | 3-4 | pptx 场景 7 |
| 6 | multi_axis_analysis archetype | 3-4 | pptx 场景 3, 5 |
| 7 | iterative_loop archetype | 4-5 | pptx 场景 2, 9 |

每 phase 独立可交付,跳过任何后续 phase 不影响前面已交付的价值。

总工期:约 25-30 周。但**前 2 phase (8 周)就能覆盖最高频的简单场景**,有真实用户反馈后再决定后续 archetype 的优先级。

## 9. 给 codex 的执行说明

### 9.1 修改 plan 文件的方式

建议:

- **不要原地大改**,因为讨论摘要文档(`tasks/low-code-clinical-skill-builder-discussion-summary-2026-05-06.md`)已经留下了 plan 原版的设计脉络
- **新建** `tasks/low-code-clinical-skill-builder-v1-plan-2026-05-06.md` 的 v2 版本(或者直接覆盖,本文已记录原版要点)
- v2 版本按本文 §6 的修改清单逐节调整

### 9.2 哪些是确定的(不要再讨论)

- 6 种 archetype 体系(linear_artifact / decision_tree / weighted_scoring / diff_engine / multi_axis_analysis / iterative_loop)
- 三种创作入口共存(模板 / chat / archetype + AI Draft)
- AI Draft from PDF/文本/chat 是必要能力,不是研究问题
- Domain Editor 不是通用画布,每 archetype 一种
- Node Registry 概念**永远不做**
- 落地按 phase 1-7 顺序

### 9.3 哪些可继续讨论

- 各 archetype 的 schema 细节(本文给了草稿,实施时按真实 pptx 场景细化)
- Domain Editor UI 具体形态(本文给了原则,实施时找前端 designer 细化)
- AI Draft prompt 具体写法
- chat → 固化的固化触发阈值(本文给了 N=2,实施时调整)
- 27B 模型在每个 archetype 的可行性(decision_tree / weighted_scoring 部分需要再评估)

### 9.4 风险提醒

1. **Domain Editor 工程量被低估的风险最高**——比通用节点画布还大,因为每 archetype 一种 UI
2. **AI Draft 准确率初期会低**——必须强制医生确认环节,不能默认相信
3. **archetype schema 一旦定稿很难改**——实施前每个 archetype 至少做 2 个真实场景的纸面推演
4. **27B 在 decision_tree 起草上可能勉强**——实施 phase 3 时如果发现质量不够,要么换更大模型(分场景),要么把"AI Draft"降级为"AI 辅助提示+医生填表"

### 9.5 与现有 V0 代码的关系

V0 已有的资产**全部保留**:

- `from-blueprint` API → linear_artifact archetype 的简化入口
- `generate_artifact_from_blueprint` 节点 → linear_artifact 的 compiler
- `review_artifact` 表 + PATCH/confirm/export → 所有 archetype 共用
- `output_object_types_json=["review_artifact"]` → 所有 archetype 共用

新增的代码:

- 5 个新 archetype 的 schema / Editor / Compiler / AI Draft prompt
- chat → 固化的状态管理 + 4 子任务抽取
- Builder UI 三入口

不需要推翻 V0 的任何东西。

## 10. 一句话总结

> 从"V0 → 继续加 hardcoded blueprint" 到 "Coze-like Skill Builder" 再到 "**Archetype + AI Draft + Domain Editor**" 这条演进路径,核心判断是:
>
> **研发交付 archetype 半成品(类型骨架),AI 起草具体内容,医生在领域专用编辑器编辑**——这同时回答了三件事:每家医院不一样(医生改)、医生不会编程(领域 UI 不是节点画布)、AI 不可靠(医生兜底)。
>
> Node Registry 这个概念可以**永远不做**。
