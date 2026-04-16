# Case 智能平台知识库与规则资产详细规格

## 1. 目标

本文定义：

- 哪些材料进入 `Reference KB`
- 哪些材料进入 `Rule Asset`
- 哪些材料进入 `data_source`
- 它们如何服务 `V1 + V1.5` 的病例 Skill 与通用 Skill

本期关键决策：

- `Reference KB` 继续承载文献、指南、规范、制度等参考知识
- `Rule Asset` 只做结构化规则卡，不做独立 DSL 引擎
- `data_source` 继续承载通讯录、表格、目录等结构化查询数据

## 2. 资产分类规则

### 2.1 `Reference KB`

适用材料：

- 医学文献
- 临床指南
- 卫健委规范
- 医院制度
- 科室规范
- 说明书
- 医疗质量管理制度 Word/PDF/Markdown

用途：

- 语义检索
- 条款引用
- 解释结论
- 支撑 Skill reasoning

不直接作为程序化规则：

- 内容长
- 解释性强
- 条款有语义弹性

### 2.2 `Rule Asset`

适用材料：

- Excel 规则表
- CSV 规则清单
- 人工整理后的明确条款
- 从规范中人工挑选发布的条目

用途：

- 为 Skill 提供结构化判断依据
- 输出缺项、冲突、禁止项、需复核项等规则卡
- 回链来源文件、sheet、行号或条款片段

本期边界：

- 规则卡由 Skill/LLM 消费
- 不单独引入规则执行语言

### 2.3 `data_source`

适用材料：

- 通讯录
- 值班表
- 目录表
- 名单表
- 药品对照表
- 部门表

用途：

- 通用查询
- 结构化过滤
- SQL / 表格型 Skill 使用

## 3. 文件导入分类

### 3.1 统一文件角色

- `reference_kb`
- `rule_candidate`
- `data_source`
- `case_upload`
- `sample`

### 3.2 自动分流原则

- `.csv` / `.xlsx`
  - 若用户明确标为规则表，则走 `rule_candidate`
  - 否则默认走 `data_source`

- `.pdf` / `.docx` / `.md`
  - 默认走 `reference_kb`
  - 如需规则化，只能走人工发布链路

## 4. Reference KB 规格

### 4.1 文档对象

继续复用现有 `kb_documents`。

建议统一以下概念字段：

- `doc_kind`
  - `guideline | regulation | hospital_policy | paper | drug_label | article`
- `kb_collection_id`
- `domain_tags_json`
- `source_authority`

### 4.2 索引策略

- 全部进入 chunks 与向量检索
- 长文档保留章节信息和标题层级
- 条款型文档尽量保留段落编号

### 4.3 在病例应用中的作用

- 用药分析
  - 适应证、禁忌证、剂量、疗程、特殊人群依据
- 疾病分析
  - 诊断分型、路径推荐、并发症管理
- 病程分析
  - 作为说明性依据，不承担平台级阶段真值
- 病历质控
  - 规范条款、文书要求、制度依据

## 5. Rule Asset 规格

### 5.1 一期范围

本期只支持以下路径：

1. Excel/CSV 规则表导入候选
2. 候选行人工映射为规则字段
3. 发布为 `Rule Asset`
4. 运行时作为规则卡包供 Skill 消费

不做：

- Word/PDF 规则全自动抽取
- 独立规则 DSL 引擎
- 复杂脚本型规则执行器

### 5.2 规则对象结构

每条规则至少包含：

- `rule_code`
- `rule_name`
- `capability_type`
- `severity`
- `scope`
  - `case | general`
- `rule_card_json`
- `source_trace`

推荐 `rule_card_json` 结构：

```json
{
  "applies_to": {
    "capability_types": ["chart_qc"],
    "clinical_domains": ["stroke"],
    "case_kinds": ["discharge_record"]
  },
  "required_views": ["patient_facts", "clinical_typing"],
  "trigger_hints": ["contains_discharge_document"],
  "judgment_instruction": "检查出院相关文书中是否包含主诉；无法确认时应输出需人工复核。",
  "output_template": {
    "finding_type": "issue",
    "title": "出院记录疑似缺少主诉",
    "risk_level": "medium"
  },
  "explanation_template": "若出院记录缺少主诉，属于文书完整性问题。"
}
```

设计原则：

- `required_views` 只引用平台稳定视图
- 若规则需要更强过程理解，可由具体 Skill 结合 `V1.5` 草案视图辅助判断
- `rule_card_json` 是结构化提示，不是可执行代码

### 5.3 来源追溯

每条规则必须可回链到来源：

- 原文件
- sheet 名
- 行号
- 原始单元格内容或段落号

这是上线门槛，不可省略。

## 6. Rule Asset 导入与发布流程

### 6.1 Excel / CSV 导入

流程：

1. 上传文件
2. 角色标记为 `rule_candidate`
3. 使用现有导表能力导入表结构
4. 用户或管理员映射字段
5. 生成规则候选行
6. 审核后发布为 `rule_assets`

### 6.2 最低列映射要求

一期最低支持以下列语义：

- 规则编码
- 规则名称
- 适用场景
- 判定要求
- 风险等级
- 说明

若缺失标准列，允许手工映射。

### 6.3 发布约束

候选规则发布时必须：

- 绑定 `collection_id`
- 绑定 `capability_type`
- 生成 `rule_card_json`
- 保存 `rule_asset_sources`

## 7. Word/PDF 规范处理策略

### 7.1 一期策略

- 全部进入 `Reference KB`
- 不直接资产化为规则
- 允许后台人工选段发布规则卡

### 7.2 人工发布最小流程

1. 从 KB 文档中选择段落
2. 指定适用范围
3. 填写规则卡字段
4. 发布规则
5. 自动回链段落号和来源文档

## 8. 运行时协作模型

### 8.1 Case Skill

`case` Skill 的典型协作顺序：

1. 读取 `patient_facts`
2. 读取 `clinical_facts_v1`
3. 装载 `Rule Asset` 规则卡
4. 装载 `Reference KB` 证据范围
5. 如 Skill 开启 `V1.5`，再生成 run-local 草案视图
6. 生成结论并回链证据

规则：

- 规则卡负责“告诉 Skill 应该检查什么”
- Reference KB 负责“告诉 Skill 为什么这么判断”
- `V1.5` 草案视图负责“帮助特定 Skill 做更强的过程归纳”

### 8.2 General Skill

典型场景：

- 通讯录查询
  - 主要使用 `data_source`
- 制度问答
  - 主要使用 `Reference KB`
- 通用规范核查
  - 可消费 `Rule Asset` 规则卡，但不依赖病例底座

## 9. 前端与管理要求

### 9.1 资产入口

建议提供 4 类入口：

- 导入知识文档
- 导入规则表
- 导入数据表
- 上传病例文件

### 9.2 管理页

至少需要：

- KB 文档列表
- 规则集列表
- 规则候选审核页
- 数据表列表

## 10. 验收标准

- 文献、指南、规范可进入 `Reference KB` 并被 Skill 检索引用
- Excel/CSV 规则表可导入候选并发布为规则卡
- `Rule Asset` 可回链原始来源
- `case` Skill 可同时使用：
  - 稳定病例视图
  - 规则卡
  - Reference KB
- `general` Skill 保持：
  - `data_source` 查询能力
  - Reference KB 问答能力
