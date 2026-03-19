# Skill 设计模式增强计划

> 状态：**初步规划**
> 创建时间：2026-03-18
> 来源：Google ADK 5 Agent Skill Design Patterns 分析 + 现有架构评估

---

## 背景

参考文章提出 SKILL.md 的 5 种内容设计模式：Tool Wrapper、Generator、Reviewer、Inversion、Pipeline。当前系统的医学链路天然覆盖了 Reviewer + Pipeline，但通用 Skill 侧几乎没有 pattern 引导。

---

## 五种模式 vs 现状对比

### Pattern 1: Tool Wrapper（按需加载上下文）

**核心**：Skill 不把知识塞进 prompt，需要时从 `references/` 目录动态加载。

**现状**：✅ 已有能力，缺显式引导
- `_build_system_prompt()` 支持从 `skill_md_path` 加载 SKILL.md
- `_build_file_role_context()` 注入绑定 KB 文档
- Chat 工具 `search_knowledge_base` 支持按需检索

**差距**：SKILL.md 没有 `references/` 目录概念，skill 作者无法声明"按需加载外部参考"。

**改进方向**：
- SKILL.md frontmatter 增加 `references` 字段，指向绑定 KB 文档
- 运行时 prompt 显式告知 LLM："当需要 X 时，调用 search_knowledge_base 查询绑定文档"
- 让 skill 作者可以写 "Step 1: Load 绑定的用药指南" 而非把指南全文塞进 prompt

---

### Pattern 2: Generator（模板驱动结构化输出）

**核心**：用 `assets/template.md` + `references/style-guide.md` 分离模板和规范，LLM 按模板逐字段填充。

**现状**：⚠️ 医学链路有（五要素输出），通用 Skill 缺失
- 医学输出由 `skill_reasoning.md` 强制约束五要素
- 通用 Skill 输出格式完全靠 LLM 自由发挥

**改进方向**：
- SKILL.md frontmatter 新增 `output-format` 和 `output-template` 字段
- Skill Studio 编辑器提供"输出模板"编辑区（类似现有 SchemaEditor）
- 运行时自动注入："请严格按照以下模板格式输出：{template}"
- 对生成报告、分析文档类 Skill 尤其有价值

---

### Pattern 3: Reviewer（检查清单 + 严重性分级）

**核心**：把"检查什么"抽成外部 checklist，skill 指令只定义"怎么检查"。

**现状**：✅ 医学链路完美匹配
- `rule_templates` = `references/review-checklist.md`
- `risk_level: high/medium/low` = `severity-levels: error/warning/info`
- `findings` 按 `finding_type` 分组 = 按严重性分组

**差距**：通用 Skill 没有此模式。非医学的审查类 Skill 缺少结构化 checklist 机制。

**改进方向**：
- 对非医学 Reviewer 类 Skill，复用 `rule_templates` 机制
- SKILL.md frontmatter 增加 `metadata.pattern: reviewer`
- 运行时根据 pattern 自动注入 checklist 加载和分级输出指令

---

### Pattern 4: Inversion（先采访再行动）

**核心**：LLM 不立即执行，先结构化提问收集需求，全部收集完再输出。

**现状**：❌ 完全没有。Chat 和 Skill 都是"给输入 → 直接输出"模式。

**改进方向**：

**a) Chat 编排层**

在 chat system prompt（`chat.py` _SYSTEM_PROMPT）追加：

```
当用户请求模糊或缺少关键信息时，先询问必要信息再执行，不要猜测。
具体场景：
- 用户没指定文件 → 问"请上传文件或指定要分析的数据"
- 用户没指定技能 → 用 list_review_skills 展示可用技能让用户选择
- 用户需求复杂 → 先确认理解是否正确，再开始执行
```

**b) Deep Agent Planning 阶段**

与 `deep-agent-enhancement-plan.md` Phase 2 的 `<<<PLAN>>>` 结合——Planning 阶段不只是 LLM 自己想计划，也可以向用户提问（远期，需要 human-in-the-loop）。

**c) Skill 级别**

SKILL.md 支持 `metadata.pattern: inversion` + 定义 Phase 式问答流程：

```yaml
---
metadata:
  pattern: inversion
  interaction: multi-turn
---
## Phase 1 — 需求确认
- Q1: "要分析的数据文件是什么？"
- Q2: "分析目标是什么？（趋势/对比/异常检测）"
## Phase 2 — 执行
...
```

---

### Pattern 5: Pipeline（严格多步 + 检查点）

**核心**：显式定义 Step 1 → Step 2 → ... → Step N，每步有前置检查，不可跳步。

**现状**：⚠️ 医学链路有（LangGraph DAG），通用 Skill 没有
- 医学审查 LangGraph 工作流完美覆盖（带条件路由和 blocked 检查点）
- 通用 Skill 是单次 LLM 调用或简单 Deep Agent 循环，无显式步骤和检查点

**改进方向**：
- SKILL.md 支持 `metadata.pattern: pipeline` + `steps: N`
- 运行时解析 body 中的 `## Step 1`, `## Step 2` 结构
- Deep Agent Planning 可从 SKILL.md 预加载 Pipeline 定义，而非让 LLM 自己规划
- 让 Skill 作者精确控制执行流程

---

## 实施计划

### 短期：Prompt 层面融入（0 额外工作量，随现有改造一起做）

| 改动 | 在哪改 | 对应 Pattern | 关联计划 |
|------|--------|-------------|---------|
| Chat system prompt 加 Inversion 指导 | `chat.py` _SYSTEM_PROMPT | Pattern 4 | deep-agent-enhancement Phase 1 |
| Deep Agent instructions 加 Pipeline 感知 | `general_agent_runtime_service.py` | Pattern 5 | deep-agent-enhancement Phase 2 |
| 通用 Skill system prompt 加模板输出指引 | `general_task_service.py` _build_system_prompt | Pattern 2 | 独立小改 |

以上均为改几行 prompt 文字，不需要改代码逻辑。

### 中期：SKILL.md 格式增强（1-2 天）

| 改动 | 影响文件 |
|------|---------|
| frontmatter 新增 `metadata.pattern` 字段 | `skillmd_parser.py` |
| 支持值：tool-wrapper / generator / reviewer / inversion / pipeline | |
| frontmatter 新增 `output-format` / `output-template` | `skillmd_parser.py` + `general_task_service.py` |
| 运行时根据 pattern 自动注入对应行为指令 | `general_task_service.py` _build_system_prompt |
| Skill Studio 编辑器增加 pattern 选择器 | 前端 prompt editor 页面 |

### 远期：结构化资源 + 检查点

| 改动 | 工作量 | 依赖 |
|------|--------|------|
| Bundle 结构支持 `references/` 和 `assets/` 子目录 | 2-3 天 | GitHub 导入增强 |
| Pipeline 模式 Step 间检查点（human-in-the-loop） | 3-5 天 | Chat 状态持久化 |
| Generator 输出模板验证（输出是否覆盖模板所有字段） | 1-2 天 | output-template 字段 |
| Inversion 多轮采访持久化 | 2-3 天 | Chat 状态持久化 |

---

## 模式组合

文章强调模式可以组合，对你系统的适用场景：

| 组合 | 场景 |
|------|------|
| Pipeline + Reviewer | 文档生成流水线末尾加质量审查步骤 |
| Inversion + Generator | 先采访收集变量，再按模板生成报告 |
| Tool Wrapper + Pipeline | 每个 Pipeline Step 按需加载不同参考文档 |
| Inversion + Pipeline + Reviewer | 完整的需求采集 → 分步执行 → 质量审查 |

---

## 关键约束

1. **向后兼容**：新增 frontmatter 字段均为可选，现有 SKILL.md 不受影响
2. **不改医学链路**：医学 Skill 已有 Reviewer + Pipeline 能力，不做重复改造
3. **短期靠 prompt**：最高性价比是 prompt 层面融入，不用改代码逻辑
4. **pattern 字段仅影响通用 Skill**：`medical_strict` 走原有编译验证链路
