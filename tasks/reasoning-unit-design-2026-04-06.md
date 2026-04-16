# Reasoning Unit 设计文档（2026-04-06）

## 1. 核心概念

skill 不再是"一坨 prompt + 一堆扁平检查项"，而是由多个 `reasoning_unit` 组成。
每个 unit 是一个自包含的审查任务，独立声明输入、证据、检查点、任务指令和输出。

```
skill = reasoning_units[] + aggregation_policy
```

## 2. reasoning_unit schema（v0）

```json
{
  "schema_version": "reasoning_schema_v0",
  "reasoning_units": [
    {
      "unit_id": "string",
      "unit_name": "string",
      "unit_type": "review | summary | education",
      
      "section_selectors": [
        {"by": "semantic_role | section_type", "values": ["..."], "required": true/false}
      ],
      
      "fact_selectors": [
        {"path": "patient_facts.medications", "required": true, "alias": "medications"}
      ],
      
      "evidence_plan": {
        "intents": ["..."],
        "query_templates": ["..."],
        "max_chunks": 8,
        "citation_policy": "require_for_fail"
      },
      
      "checkpoints": [
        {"id": "AT-01", "check": "...", "severity": "严重不合理", "source": "inline", "rule_ref": ""}
      ],
      
      "system_template": "系统角色描述",
      "task_template": "本单元任务说明",
      "policy_notes": "本单元补充规则（本院/本科特殊规则）",
      
      "output_schema": {
        "schema_version": "v0",
        "type": "checklist_review | summary_document | education_content",
        "per_item": ["result", "evidence", "detail", "severity"],
        "citation_policy": "require_for_fail"
      },
      
      "completion_policy": {
        "all_checkpoints_required": true,
        "allow_insufficient_info": true,
        "missing_evidence_action": "block | downgrade_to_insufficient"
      }
    }
  ],
  
  "aggregation_policy": {
    "merge_strategy": "concatenate_by_unit",
    "report_template_ref": "...",
    "severity_order": ["严重不合理", "不合理", "需关注"],
    "include_unit_metadata": true
  }
}
```

## 3. 存储

- 新增 `skill_versions.reasoning_schema_json` 列
- 不动 `facts_contract_json`（新老双轨）
- `authoring_meta_json` 中不再存 `output_mode`，改由 reasoning_schema 驱动

## 4. 与现有结构的关系

- `section_schema` = 全局切分层（整份病历怎么切）
- `reasoning_unit.section_selectors` = 消费层（unit 用哪几块）
- `facts_contract` = 旧模式兼容，新 skill 用 `reasoning_schema`
- `compiled_dsl` = 规则卡路径，不受影响

## 5. 路由逻辑

```
load_skill_version 之后判断：
  有 reasoning_schema_json → run_reasoning_units（新路径）
  有 compiled_dsl 规则卡 → run_skill_reasoning（旧路径）
  都没有 → blocked
```

## 6. 执行流程

```
对每个 reasoning_unit：
  1. 按 section_selectors 从已拆分病历中取相关文书段
  2. 按 fact_selectors 从已提取事实中取相关数据
  3. 按 evidence_plan 从知识库做 RAG 检索
  4. 组装 prompt = system_template + task_template + policy_notes + 数据 + 检查点 + 文献
  5. 调 LLM
  6. 按 output_schema 收结果
  7. 按 completion_policy 校验完成度

汇总所有 unit 结果 → 按 aggregation_policy 生成最终报告
```

## 7. UI 信息架构

### 页面骨架
- 顶栏：返回、技能名、草稿状态、保存、发布
- 左侧主区 3 段：技能概要、审查单元区、全局设置
- 右侧摘要：统计、校验、发布阻断、快速跳转
- unit 目录条：列出所有 unit，点击跳转

### 技能概要（新建展开，已有折叠）
- 临床意图、技能说明
- 已绑定知识库文献
- 草稿生成器（生成 unit 列表，按 unit 勾选采纳）

### 审查单元卡片
- 卡头：名称、类型、检查点数、文书数、证据意图数、状态
- 卡头操作：重命名、复制、删除、拖拽排序
- 展开后 5 个 tab：
  1. 任务：系统默认模板（只读）+ 任务说明（可编辑）+ 补充规则（可编辑）
  2. 数据：文书依赖（业务标签 checkbox）+ 事实依赖（业务标签）
  3. 检查点：checkpoint 列表 + 归属校验 + 从草稿导入 / 手动新增
  4. 证据：检索意图（基础）+ query_template / max_chunks（高级）
  5. 完成：完成策略开关

### 全局设置（默认折叠）
- 病例读取配置（section_schema）
- 事实构建（扩展包开关）
- 报告汇总策略 + 只读预览

### 右侧摘要
- 统计：unit 数、检查点数、文献数、事实包数
- 4 类校验：无数据依赖 unit、无证据 review unit、空检查点 unit、未消费的全局资源
- 发布阻断优先展示

## 8. 发布阻断规则

1. 至少 1 个 unit
2. review unit 不能空任务说明
3. review unit 至少 1 个 checkpoint
4. checkpoint 必须且只能归属 1 个 unit
5. review unit 至少 1 个文书依赖或事实依赖
6. review unit 至少 1 个证据意图
7. 缺 section_schema 阻断
8. aggregation_policy 缺失可 warning

## 9. 实施顺序

1. 前端页面骨架（新组件树 + mock 数据）
2. 后端 reasoning_schema_json 读写和校验
3. 草稿生成器改造（生成 unit 列表）
4. 运行时 run_reasoning_units
5. 清理旧组件

## 10. 组件清单

### 保留并下沉到全局设置
- CaseReadingPanel
- FactBuildingPanel
- InputAssetsPanel（移到技能概要）

### 新增组件
- SkillOverviewPanel
- ReasoningUnitList
- ReasoningUnitCard
- ReasoningTaskTab
- ReasoningDataTab
- ReasoningCheckpointTab
- ReasoningEvidenceTab
- ReasoningCompletionTab
- AggregationPolicyPanel
- UnitNavigator（目录条）
