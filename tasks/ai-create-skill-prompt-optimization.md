# AI 创建 Skill 的 System Prompt 优化

## Context

当前 system prompt 在需求收集上做得好，但在"怎么写出高效 skill prompt"上有明显短板。结合小灵通34 优化经验（3 轮 → 1 轮，14 秒 → 6 秒），需要改进 AI 生成 prompt 的质量指导。

## Scope

本轮只改 prompt 文本和 authoring 指南，不改后端运行时逻辑、不新增 pattern 枚举、不改数据库。

## 明确的非目标

- 不新增 runtime pattern（Data Query 不作为第 6 种模式，而是 Tool Wrapper 的数据查询专用写法指南）
- 不在创建后回填实际表名到 prompt（运行时工具描述已注入，避免双真相）
- 不改 read_uploaded_file 的运行模式判定规则（当前 default vs deep_agent 的分界线保持不动）
- 不做 Studio 内的导入 handoff 功能（"建议导入"仅为文案提示）
- 不改 pattern 的代码链路（enum / parser / runtime hint / tests）
- 不扩展 confirm_requirements 门禁（数据关系、查询策略等结构化校验为后续增强）
- 不改 preview_skill 返回结构（展示 runtime_mode、策略摘要为后续增强）
- 不改 eval_skill 观测链路（返回 tool_trace、轮次、耗时为后续增强）

## 改动清单

### 改动 1：重写数据查询 skill 的 prompt 写作规则

**文件：** `backend/app/api/v1/skill_studio.py`，第 194-209 行

当前问题：
- "不要在 prompt 里硬编码数据表名" + "让模型自行判断最优查询策略" → 运行时 LLM 多轮试探，慢

改为（决策规则 + 例外条件）：
- 运行时工具描述会包含实际表名和列信息，prompt 不需要硬编码表名
- prompt 中写清楚表间关联关系（仅限用户已确认或从列名/样例可可靠判断的；不确定时显式说明未知，采用保守策略）
- **查询策略指导**：
  - 优先单次查询完成同一实体图内的关联问题（如"查某处室的电话、地址、业务"用 JOIN 一次完成）
  - 不满足时允许多次调用 query_data_table，但 prompt 中需说明何时需要多次查（如聚合统计、分页、互不相关的问题）
  - 禁止"根据问题自行判断查哪些表"这种模糊指令——要给 LLM 关联关系图
- 结果格式预定义（Markdown 表格或列表）
- 空结果处理："如果结果为空，告知用户未找到"
- 常见 WHERE 模式：模糊匹配 LIKE、过滤已删除记录

### 改动 2：Tool Wrapper 模式手册增加数据查询子章节

**文件：** `backend/app/llm/prompts/meta/skill_pattern_spec.md`

不新增第 6 种 pattern，而是在现有 Tool Wrapper 章节下增加"数据查询"子写法。

同时在手册的信号表中补充识别入口：
```
| 需要查询绑定的结构化数据表（data_source） | Tool Wrapper |
```

子写法内容：
```markdown
#### Tool Wrapper — 数据查询写法
当 Tool Wrapper 的数据来源是 data_source（CSV/Excel 导入的结构化表），prompt 应遵循：
- 角色定位 + "必须使用 query_data_table 工具回答"硬约束
- 表间关联关系说明（仅写入用户已确认或从列名/样例可可靠判断的关系）
- 查询策略：优先单次 JOIN 完成关联查询；聚合/统计/无关问题可分步
- 结果格式模板 + 空结果处理
- **不确定性处理**：关系不清晰、删除标记列不存在、列语义模糊时，不要把猜测写成硬规则。应显式标注"该关系待确认"，并采用保守查询策略（如不加 JOIN、不加过滤条件）
- 关键句式："你的数据来自绑定的数据表，回答时必须先查表，禁止凭知识回答。"
```

patterns 参数仍然传 `["tool-wrapper"]`，不新增枚举值。

### 改动 3：补充 tool_runtime_v1 认知（纯文案）

**文件：** `_STUDIO_SYSTEM_PROMPT` 第 149-165 行

在 deep_agent 模式说明之后增加一段文案提示：

```
**文件生成类需求的建议**：
如果用户需要"生成 PPT/Word/Excel 文件"、"批量处理文档"，这类需求通常已有成熟的导入 skill 可用，执行效率远优于从零创建。
建议告诉用户："这类文件生成需求推荐到技能市场或管理页面查看是否有可导入的专业技能，效果更好。"
（不点名具体 skill，因为不同部署环境的可用 listing 不同）
**默认分支**：给出建议后暂停创建流程，等待用户明确回复。只有用户明确说"我要从零创建"时才继续按 deep_agent + code_block_v1 模式走。不要一边建议导入一边自动继续创建。
```

不做 Studio 内 handoff，仅为文案建议。

### 改动 4：补充运行效率原则

**文件：** `_STUDIO_SYSTEM_PROMPT` 第 260-279 行（Prompt 编写哲学）

不是新增独立章节，而是**改写现有 Prompt 编写哲学**，消除信号冲突：

当前原则"解释 why，不堆 MUST"、"声明式优于命令式"、"让它自行选择最合适方案"偏向自由度。对于 data_source / tool-heavy 场景，这些原则会导致模糊指令和多轮试探。

改写为：
```
### 解释 why，而不是堆 MUST
LLM 有很强的理解力。解释原因比强制规则更有效、更灵活。

### 声明式优于命令式
告诉内层 LLM "有什么" 和 "要什么"，不要告诉它 "怎么做"。
**例外：对 data_source 查询和 tool-heavy 场景，具体查询策略和工具使用指令优先于抽象自由度。**

### 运行效率
每轮 LLM 调用约 3-5 秒。减少轮次是提升用户体验的关键：
- 数据查询：给 LLM 关联关系 + 查询策略 > "自行判断"
- 工具使用指令：具体明确 > 模糊泛化
- 结果格式：预定义 > 让 LLM 自选
- 目标：大多数 default 模式 skill 应在 1-2 轮工具调用内完成
```

### 改动 5：deep_agent prompt 指导补充双协议说明

**文件：** `_STUDIO_SYSTEM_PROMPT` 第 315-366 行

在现有 code_block_v1 指导之后补充：

```
### 补充说明：AI 创建与 tool_runtime_v1
deep_agent 有两种执行协议：
- code_block_v1（默认）：内层 LLM 编写 Python/Bash 代码在沙箱执行
- tool_runtime_v1：内层 LLM 通过结构化工具调用编排脚本，需要 bundle（scripts/）

AI 创建的 skill 无法生成 bundle，因此默认使用 code_block_v1。
tool_runtime_v1 仅供通过 GitHub 导入的 bundle skill 使用。
```

## 关键文件

| 文件 | 改动 |
|------|------|
| `backend/app/api/v1/skill_studio.py` 第 78-366 行 | `_STUDIO_SYSTEM_PROMPT` 更新（改动 1/3/4/5） |
| `backend/app/llm/prompts/meta/skill_pattern_spec.md` | Tool Wrapper 增加数据查询子写法（改动 2） |

## 验证

验证方式为手工验证 + 后端日志观察（eval_skill 当前不返回 tool_trace/轮次/耗时，观测链路增强为后续任务）。

### 数据查询场景
1. AI 创建一个多表数据查询 skill → prompt 包含关联关系 + 查询策略指导
2. prompt 不包含"自行判断查哪些表"的模糊指令
3. 运行 skill，观测口径：`general_runs.agent_trace_json` 中 `tool=query_data_table` 的条目数 → 简单关联查询只调 1 次

### 文件生成场景
4. 用户说"帮我做一个生成 PPT 的工具" → AI 建议去技能市场查看（不点名具体 skill）
5. 用户坚持自创 → AI 按 deep_agent + code_block_v1 正常创建

### 回归矩阵
6. reference-only skill（纯知识库检索）→ 创建流程不受影响
7. reviewer 模式 skill → 创建流程不受影响
8. generator 模式 skill → 创建流程不受影响
9. pipeline 模式 skill → 创建流程不受影响
10. deep_agent skill → 创建流程不受影响（只增加了文案说明）
11. 无文件的纯文本 skill → 创建流程不受影响
12. 多文件混合角色（reference + data_source + sample）→ 创建流程不受影响

### 回滚策略
如果新 prompt 导致创建质量下降，直接 revert `_STUDIO_SYSTEM_PROMPT` 和 `skill_pattern_spec.md` 的文本改动，无代码依赖。
