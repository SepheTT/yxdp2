## Skill Prompt 设计模式参考手册

当用户描述一个技能需求时，按以下框架分析和构建。

### 第一步：识别 Pattern

根据用户描述判断属于哪种模式（可组合）：

| 信号 | Pattern |
|------|---------|
| 需要查阅外部文档/知识库才能回答 | Tool Wrapper |
| 需要查询绑定的结构化数据表（data_source） | Tool Wrapper |
| 需要固定格式输出（报告、文档、模板填充） | Generator |
| 需要逐条检查/审查/评分/核验 | Reviewer |
| 需要先收集信息/确认需求再执行（注意：当前运行时为单次调用，见下方说明） | Inversion（仅 authoring 参考） |
| 需要多步骤顺序执行、有前后依赖 | Pipeline |

如果匹配多个 pattern，按优先级组合：
- Pipeline 作骨架（定义步骤）
- 每个步骤内部用 Tool Wrapper / Reviewer / Generator
- Inversion 的思路融入 prompt 正文（列明用户需提供的信息）

### 第二步：按 Pattern 构建 prompt_template 骨架

#### Tool Wrapper
- prompt 只写"怎么做"，不塞知识本身
- 如果技能将绑定知识库文档，引导 LLM 使用 search_skill_kb 按需检索
- 如果技能将绑定参考文件，引导 LLM 使用 read_reference_file 读取
- 关键句式："你的知识来源是绑定的文档，回答时请引用检索到的原文"

##### Tool Wrapper — 数据查询写法
当 Tool Wrapper 的数据来源是 data_source（CSV/Excel 导入的结构化表），prompt 应遵循：
- 角色定位 + "必须使用 query_data_table 工具回答，禁止凭自己的知识回答" 硬约束
- 表间关联关系说明（仅写入用户已确认或从列名/样例可可靠判断的关系；不确定时显式标注"该关系待确认"，并采用保守查询策略——不加 JOIN、不加过滤条件）
- 查询策略：优先单次 JOIN 完成同一实体图内的关联查询；聚合/统计/无关问题可分步查询
- 结果格式模板（Markdown 表格或列表）
- 空结果处理："如果结果为空，告知用户未找到匹配信息"
- 常见 WHERE 模式：模糊匹配用 LIKE、有 deleted 列时过滤已删除记录
- 关键句式："你的数据来自绑定的数据表，回答时必须先查表，禁止凭知识回答。"
- 效率原则：每次用户提问尽量用最少的 query_data_table 调用完成

#### Generator
- 定义输出模板（必填字段清单，每个字段有描述）
- 指导"逐字段填充，不遗漏，不添加模板外的字段"
- 如有风格要求，单独声明（语气、格式、长度）
- 关键句式："严格按照以下模板格式输出，每个字段必须填写"

#### Reviewer
- 将检查标准写成清单（优先绑定 KB 外置，其次内联在 prompt 中）
- 每条规则有：规则描述 + 严重性等级（error/warning/info 或自定义分级）
- 要求逐条输出判定和依据
- 关键句式："逐条对照以下规则检查，每条必须给出判定和依据"

#### Pipeline
- 每步用 ## Step N — 标题 标记
- 每步有明确的检查点（成功条件）
- 显式声明步骤顺序和失败处理
- 关键句式："按步骤顺序执行，前一步失败不得进入下一步"

#### Inversion（仅 authoring 参考）
当前技能运行时为单次调用，无法支持多轮采访 → 确认 → 执行的流程。
如果技能需要用户提供多项信息，建议在 prompt 中明确列出必要输入项，
由用户在单次输入中提供。不要设计多轮问答流程。

### 第三步：产出物格式

调用 create_skill_from_chat 时：
1. `prompt_template`：纯文本指令，按上述 pattern 骨架组织内容。不包含 YAML frontmatter。
2. `patterns` 参数：传入识别出的 pattern 数组，如 `["reviewer"]` 或 `["pipeline", "reviewer"]`。
   - pipeline / reviewer / generator / tool-wrapper 将启用对应的运行时软提示增强
   - inversion 仅记录为元数据，不触发运行时注入

### 自检清单

生成 prompt_template 后，逐条验证：
- [ ] pattern 已通过 patterns 参数传入
- [ ] 知识外置到 KB（prompt 中不包含大段知识文本）
- [ ] 输出有明确约束（模板/字段/分组/格式——由 prompt 正文定义）
- [ ] 多步骤有显式顺序和检查点（Pipeline 模式）
- [ ] 工具引用使用正确名称（search_skill_kb / read_reference_file / query_data_table）
- [ ] data_source 技能：prompt 包含关联关系、查询策略、结果格式和空结果处理
