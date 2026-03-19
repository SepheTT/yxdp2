# Skill Prompt 元规范（Meta-Prompt）方案

> 状态：**讨论稿**
> 创建时间：2026-03-19
> 关联文档：`tasks/skill-design-patterns-plan.md`、`tasks/skill-design-patterns-rationale.md`、`tasks/reviewer-pattern-checklist-impl.md`

---

## 核心想法

不是"5 个 pattern 的文档"，而是一份**元规范（meta-prompt）**——告诉 LLM "当你要生成一个 Skill 的 prompt 时，按这个框架来思考和组织"。

目标：让系统在各个 Skill 创建和运行环节中，自动按最佳 pattern 引导 prompt 结构，而非完全靠用户自由发挥。

---

## 嵌入系统的 4 个位置

### 位置 1：Skill Studio "AI 对话创建"（最直接）

Skill Studio 有"AI 对话创建"模式——用对话让 LLM 帮用户生成 Skill。这个场景最适合注入元规范。

```
用户："我想做一个代码审查的技能"
    ↓
LLM（被元规范指导）：
  "这听起来是 Reviewer 模式。我来帮你构建：
   1. 首先确认——你要审查什么语言的代码？
   2. 你有现成的审查规范文档吗？（可以上传绑定为 KB）
   3. 严重性要分几级？（建议 error/warning/info 三级）"
    ↓
用户回答后，LLM 按 pattern 框架生成结构化 SKILL.md
```

LLM 不是随便写一个 prompt，而是按 pattern 框架引导用户、生成规范的 Skill prompt。

**注入方式**：AI 对话创建的 system prompt 中加入元规范全文。

### 位置 2：Skill 编译阶段（`compile_skill.md`）

当前编译 prompt 极其简略——"将药师输入编译成 DSL 草案"。注入 pattern 感知后，编译器能：

- 识别输入的 markdown 属于哪种 pattern
- 按对应 pattern 最佳实践优化规则结构
- Reviewer 类输入 → 自动提取 checklist 条目
- Pipeline 类输入 → 自动识别 Step 结构和检查点

**注入方式**：扩充 `backend/app/llm/prompts/tasks/compile_skill.md`。

### 位置 3：Skill Studio Prompt 编辑器（辅助提示）

用户手动写 prompt 时，编辑器侧边栏展示智能提示：

- "检测到你的 prompt 包含检查清单 → 建议采用 Reviewer 模式结构"
- "检测到你的 prompt 有多个 Step → 建议采用 Pipeline 模式，加入检查点"
- "你的 prompt 塞了大段知识 → 建议改为 Tool Wrapper 模式，知识外置到 KB"

**注入方式**：前端 UX 增强，不需要后端改动。

### 位置 4：通用 Skill 运行时 system prompt 注入

运行 Skill 时根据 `metadata.pattern` 自动追加行为指令，确保 LLM 按 pattern 执行。

**注入方式**：`general_task_service.py` `_build_system_prompt()`，已在 `reviewer-pattern-checklist-impl.md` 中规划。

---

## 元规范内容（可直接注入 LLM）

```
你是一个 Skill Prompt 架构师。当用户描述一个技能需求时，按以下框架思考和生成。

## 第一步：识别 Pattern

根据用户描述判断属于哪种模式（可组合）：

| 信号 | Pattern |
|------|---------|
| 需要查阅外部文档/知识库 | Tool Wrapper |
| 需要固定格式输出（报告、文档、模板） | Generator |
| 需要逐条检查/审查/评分 | Reviewer |
| 需要先收集信息/确认需求再执行 | Inversion |
| 需要多步骤顺序执行、有前后依赖 | Pipeline |

如果用户描述匹配多个 pattern，按优先级组合：
- Inversion 放最前（先问清楚）
- Pipeline 作骨架（定义步骤）
- 每个步骤内部用 Tool Wrapper / Reviewer / Generator

## 第二步：按 Pattern 构建 Prompt 骨架

### Tool Wrapper
- prompt 只写"怎么做"，不塞知识本身
- 声明 references（绑定 KB 文档），指导 LLM 按需检索
- 关键句式："当需要 X 时，调用 search_knowledge_base 查询绑定文档"
- 知识更新时只需换 KB 文档，Skill prompt 不用改

### Generator
- 定义 output-template（必填字段清单，每个字段有描述）
- prompt 指导"逐字段填充，不遗漏，不添加模板外的字段"
- 如有风格要求，声明 style-guide（语气、格式、长度）
- 关键句式："严格按照以下模板格式输出，每个字段必须填写"

### Reviewer
- 将检查标准抽为 checklist（优先外置到 KB，其次内联）
- 每条规则有：规则描述 + 严重性等级（error/warning/info）
- 要求逐条输出 pass/fail + 原因 + 修复建议
- 按严重性分组输出，末尾给总分
- 关键句式："逐条对照以下规则检查，每条必须给出判定和依据"

### Inversion
- 定义 Phase 式问答（先问什么、后问什么）
- 每个 Phase 列出具体问题（Q1, Q2, Q3...）
- 显式声明"所有问题回答完才开始执行"（门控指令）
- 关键句式："DO NOT start executing until all phases are complete"

### Pipeline
- 每步用 ## Step N — 标题 标记
- 每步有明确的检查点（什么条件算成功）
- 显式声明"不可跳步，前一步失败则停在当前步骤"
- 步骤之间可声明依赖（Step 3 需要 Step 1 和 Step 2 的输出）
- 关键句式："Execute each step in order. Do NOT skip steps or proceed if a step fails."

## 第三步：生成 SKILL.md

### Frontmatter
---
name: <技能名称>
description: <一句话描述用途和触发场景>
pharma-profile: general_flexible
metadata:
  pattern: <tool-wrapper|generator|reviewer|inversion|pipeline>
  output-format: <text|markdown|json|html>  （Generator 模式必填）
---

### Body 结构
- 开头：角色定义（一句话，如"你是一个 X 专家"）
- 中间：按 pattern 骨架组织执行流程
- 检查：prompt 是否只包含"怎么做"而非"知识本身"
- 检查：每个判断/输出步骤是否有明确约束（不留自由发挥空间）

## 自检清单

生成 SKILL.md 后，逐条验证：
□ 角色定义清晰（一句话说明"你是什么"）
□ pattern 已在 frontmatter 声明
□ 知识没有塞进 prompt（应在 KB 中按需加载）
□ 输出格式有明确约束（模板/字段/分组）
□ 多步骤有显式的顺序和检查点
□ 有门控指令（"不要跳步"/"不要在信息不全时执行"）
□ 没有冗余指令（同一个意思不重复说）
```

---

## 与 Eval Loop 的配合

已有的 Eval 评测迭代（`skill_eval_service.py`）可以验证元规范的效果：

```
1. 用元规范指导 LLM 生成 Skill prompt
2. 用 Eval Loop 跑测试用例（with-skill vs bare-llm baseline）
3. 对比：按 pattern 生成的 prompt 是否比自由编写的得分更高
4. LLM 改进器基于 Eval 结果优化 prompt（改进器本身也受元规范约束）
```

形成闭环：**元规范指导生成 → Eval 验证效果 → 改进器优化 → 更好的 prompt**。

---

## 实施路径

| 阶段 | 做什么 | 改哪里 | 工作量 |
|------|--------|--------|--------|
| **立即可做** | 把元规范作为 prompt 文件存入系统 | `backend/app/llm/prompts/` 新增文件 | 0.5 天 |
| **短期** | 注入 AI 对话创建的 system prompt | Skill Studio 对话创建接口 | 0.5 天 |
| **短期** | 注入 compile_skill 编译 prompt | `llm/prompts/tasks/compile_skill.md` | 0.5 天 |
| **中期** | 运行时根据 pattern 注入行为指令 | `general_task_service.py` | 1 天 |
| **中期** | 编辑器侧边栏智能提示 | 前端 Skill Studio | 1-2 天 |

---

## 关键约束

1. **不影响医学 Skill**：医学链路已有自己的编译和验证体系，元规范只作用于通用 Skill
2. **向后兼容**：无 pattern 字段的 Skill 不受影响
3. **元规范是 prompt 不是代码**：核心产物是一份可注入 LLM 的指令文本，代码改动极小
4. **可迭代**：元规范本身可以通过 Eval Loop 持续优化
