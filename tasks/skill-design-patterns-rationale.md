# 五种 Skill 设计模式的实现路径与原理

> 创建时间：2026-03-18
> 关联文档：`tasks/skill-design-patterns-plan.md`（改造计划）

---

## 核心原理

五种模式解决同一个根本问题——**缩小 LLM 的自由度**。LLM 自由度越大，出错空间越大。每种模式从不同维度收窄自由度：

| 维度 | 模式 | 收窄了什么 |
|------|------|-----------|
| 输入 | Inversion | LLM 不能在模糊前提上猜测，必须先问清楚 |
| 知识 | Tool Wrapper | LLM 不能凭记忆回答，必须从 KB 按需检索 |
| 流程 | Pipeline | LLM 不能自己决定做什么，必须按 Skill 作者定义的步骤走 |
| 判断标准 | Reviewer | LLM 不能凭感觉审查，必须逐条对照 checklist |
| 输出格式 | Generator | LLM 不能自由发挥格式，必须按模板逐字段填充 |

全部收窄后，LLM 剩下的就是"在正确的约束下做推理"——这恰恰是它最擅长的事。

---

## Pattern 1: Tool Wrapper — 让 Skill 知道去哪找答案

```
之前：Skill prompt 塞了一堆知识 → 上下文膨胀 → LLM 注意力分散 → 回答不精准

之后：
  SKILL.md 声明：references: ["抗菌药使用指南", "药品说明书"]
      ↓
  运行时 prompt 注入："当需要判断用药合理性时，调用 search_knowledge_base 查询绑定文档"
      ↓
  LLM 遇到具体问题 → 主动检索 → 拿到精确段落 → 基于原文回答
      ↓
  效果：prompt 短且干净，知识按需加载，回答有据可查
```

**为什么准**：prompt 里只放"怎么做"，不放"知识本身"。知识在 KB 里，用时再取，避免了长 prompt 下 LLM 的注意力衰减。

---

## Pattern 2: Generator — 让输出格式可控可预期

```
之前：通用 Skill 输出靠 LLM 自由发挥 → 每次格式不同 → 用户体验不一致

之后：
  SKILL.md 声明：output-template: "report-template.md"
      ↓
  运行时自动注入："严格按以下模板输出，每个字段必须填写：
    ## 概述 / ## 数据分析 / ## 结论 / ## 建议"
      ↓
  LLM 被模板约束 → 逐字段填充 → 不遗漏、不多余
      ↓
  效果：同一个 Skill 跑 100 次，输出结构 100% 一致
```

**为什么准**：LLM 最容易犯的错是"漏掉该说的、多说不该说的"。模板把输出空间从无限收窄到有限，每个字段都是强制检查点。

---

## Pattern 3: Reviewer — 让检查有据可依、不凭感觉

```
之前：医学链路已有（rule_templates），通用 Skill 靠 LLM 自己想检查什么

之后：
  SKILL.md 声明：pattern: reviewer + 绑定 checklist 文档
      ↓
  运行时加载 checklist → 注入 prompt："逐条对照以下规则检查，每条必须给出 pass/fail + 原因"
      ↓
  LLM 不再自由发挥 → 按清单逐项打分 → 按严重性分组输出
      ↓
  效果：不同 LLM、不同时间跑，检查覆盖率一致
```

**为什么准**：把"你觉得哪里有问题"变成"这 20 条规则你逐条检查"。LLM 从开放式判断变成受约束的逐项核验，漏检率大幅下降。

---

## Pattern 4: Inversion — 让 Skill 不瞎猜、先搞清楚需求

```
之前：用户说"帮我分析一下" → LLM 猜用户要什么 → 猜错 → 结果无用

之后：
  Chat prompt 注入 Inversion 指导：
    "需求不明确时，先问清楚再执行"
      ↓
  用户："帮我分析一下"
  LLM："请问：1. 分析哪个文件？2. 关注什么指标？3. 输出什么格式？"
  用户："分析 sales.xlsx，看趋势，出图表"
      ↓
  LLM 拿到完整需求 → 调 run_skill → 精准命中
      ↓
  效果：一次到位，不需要用户反复纠正
```

**为什么准**：LLM 最大的错误来源不是推理能力不行，而是在错误的前提上做正确的推理。Inversion 确保前提正确，后面的推理自然准。

---

## Pattern 5: Pipeline — 让复杂任务不跳步、不走偏

```
之前：Deep Agent 循环里 LLM 自己决定做什么 → 可能跳步/重复/走偏

之后：
  SKILL.md 声明：
    ## Step 1 — 读取数据（检查点：确认文件可读）
    ## Step 2 — 清洗数据（检查点：确认无空值）
    ## Step 3 — 统计分析（检查点：确认结果合理）
    ## Step 4 — 生成报告
      ↓
  运行时将 Pipeline 定义注入 Deep Agent instructions
      ↓
  LLM 按步骤执行，每步有明确的成功标准
  Step 2 失败 → 不跳到 Step 3，先修复
      ↓
  效果：10 步的复杂任务，执行路径可预测、可审计
```

**为什么准**：LLM 单次推理能力强，但多步规划能力弱。Pipeline 把规划权从 LLM 收回到 Skill 作者手里，LLM 只负责执行每一步，不负责决定做什么。

---

## 决策树

```
用户输入
  │
  ├─ 模糊？──→ Pattern 4 (Inversion)：先问清楚
  │                │
  │                ▼ 需求明确
  │
  ├─ 需要外部知识？──→ Pattern 1 (Tool Wrapper)：按需从 KB 加载
  │
  ├─ 多步骤？──→ Pattern 5 (Pipeline)：按 Skill 作者定义的步骤走
  │                │
  │                ├─ 某步是审查？──→ Pattern 3 (Reviewer)：逐条 checklist 核验
  │                │
  │                └─ 某步是生成？──→ Pattern 2 (Generator)：按模板填充输出
  │
  ▼
精准输出
```

---

## 模式组合

| 组合 | 场景 |
|------|------|
| Pipeline + Reviewer | 文档生成流水线末尾加质量审查步骤 |
| Inversion + Generator | 先采访收集变量，再按模板生成报告 |
| Tool Wrapper + Pipeline | 每个 Pipeline Step 按需加载不同参考文档 |
| Inversion + Pipeline + Reviewer | 完整的需求采集 → 分步执行 → 质量审查 |
