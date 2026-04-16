# Skill 自动装载示例

## 1. 目标

本文给出 3 个典型 Skill 的自动装载示例，用来说明在 `V1 + V1.5` 方案中：

- Skill 如何声明自己需要哪些资源
- 平台如何按声明自动装载病例底座、规则卡、知识库和数据表
- 不同类型 Skill 的运行时上下文有什么差异

本文不是新的架构方案，而是对以下实现规格的补充说明：

- `case-platform-data-and-api-spec.md`
- `case-platform-workflow-and-runner-spec.md`
- `case-platform-kb-and-rule-asset-spec.md`

## 2. 自动装载总原则

### 2.1 平台负责什么

平台负责：

- 读取 `skill_scope`
- 读取 `skill_config_json`
- 校验 `run_contract`
- 自动装载所需资源
- 把资源整理成统一运行上下文

Skill 不负责：

- 自己去找病例 facts
- 自己去挑规则集
- 自己去拼 KB 检索范围
- 自己去发现可用数据表

### 2.2 自动装载不等于一刀切

不是所有 Skill 都自动获得：

- `patient_facts`
- `rule_assets`
- `reference_kb`
- `data_source`
- `derived_views`

而是：

- 谁声明需要，平台就给谁装载
- 谁没声明，就不装载

## 3. 示例一：病历质控 Skill

### 3.1 目标

- 检查缺项
- 检查明显冲突
- 检查规范性问题
- 输出规则来源和规范依据

### 3.2 Skill 配置示例

```json
{
  "skill_scope": "case",
  "capability_type": "chart_qc",
  "required_case_views": [
    "patient_facts",
    "clinical_typing",
    "missing_critical_info"
  ],
  "required_assets": [
    "rule_assets",
    "reference_kb"
  ],
  "run_contract": {
    "needs_case": true,
    "supports_case_upload": true,
    "needs_rule_selector": true,
    "needs_kb_selector": true,
    "needs_data_source": false
  },
  "derived_views": {
    "enabled": true,
    "optional_views": ["clinical_phase_draft"],
    "persistence": "run_local"
  },
  "evidence_policy": {
    "priority": ["rule_asset", "case_chunk", "reference_kb"]
  }
}
```

### 3.3 平台自动装载内容

- `case_id`
- `patient_facts`
- `clinical_typing`
- `missing_critical_info`
- 当前选择的 `rule_assets`
- 当前选择的 `reference_kb`
- 可选 `clinical_phase_draft`

### 3.4 运行时上下文示意

```json
{
  "case_basic": {
    "case_id": "case_xxx"
  },
  "patient_facts": {},
  "clinical_facts": {
    "clinical_typing": {},
    "missing_critical_info": []
  },
  "resolved_rule_assets": [],
  "reference_scope": {
    "collection_ids": ["kb_qc_rules"]
  },
  "derived_views": {
    "clinical_phase_draft": {}
  }
}
```

### 3.5 适合输出的内容

- 缺项
- 冲突
- 规范性问题
- 规则来源
- 规范依据
- 需人工复核项

### 3.6 特点

- 更偏规则驱动
- `rule_assets` 的优先级高于 `reference_kb`
- `V1.5` 草案视图主要用于改善解释，不作为硬判定真源

## 4. 示例二：全量用药分析 Skill

### 4.1 目标

- 输出当前用药总览
- 识别高风险用药问题
- 结合诊断、检验和已知风险做分析
- 在 `V1.5` 中给出草案级过程归纳

### 4.2 Skill 配置示例

```json
{
  "skill_scope": "case",
  "capability_type": "medication_analysis",
  "required_case_views": [
    "patient_facts",
    "clinical_typing",
    "missing_critical_info"
  ],
  "required_assets": [
    "reference_kb"
  ],
  "run_contract": {
    "needs_case": true,
    "supports_case_upload": true,
    "needs_rule_selector": false,
    "needs_kb_selector": true,
    "needs_data_source": false
  },
  "derived_views": {
    "enabled": true,
    "optional_views": [
      "medication_timeline_draft",
      "risk_event_draft",
      "clinical_phase_draft"
    ],
    "persistence": "run_local"
  },
  "evidence_policy": {
    "priority": ["case_chunk", "reference_kb", "rule_asset"]
  }
}
```

### 4.3 平台自动装载内容

- `case_id`
- `patient_facts`
- `clinical_typing`
- `missing_critical_info`
- 当前选择的 `reference_kb`
- 可选：
  - `medication_timeline_draft`
  - `risk_event_draft`
  - `clinical_phase_draft`

### 4.4 运行时上下文示意

```json
{
  "case_basic": {
    "case_id": "case_xxx"
  },
  "patient_facts": {},
  "clinical_facts": {
    "clinical_typing": {},
    "missing_critical_info": []
  },
  "reference_scope": {
    "collection_ids": ["kb_drug_guidelines"]
  },
  "derived_views": {
    "medication_timeline_draft": {},
    "risk_event_draft": {},
    "clinical_phase_draft": {}
  }
}
```

### 4.5 适合输出的内容

- 当前用药总览
- 关键用药问题
- 与诊断、检验、风险的关联分析
- 缺失判断信息
- 如启用 `V1.5`，附带“AI 归纳时间线”

### 4.6 特点

- 更偏病例事实与参考知识驱动
- `reference_kb` 比 `rule_assets` 更重要
- `V1.5` 的价值主要体现在“过程草案增强”

## 5. 示例三：通讯录查询 Skill

### 5.1 目标

- 查询医院通讯录
- 查询科室电话
- 查询某医生/部门/岗位联系人

### 5.2 Skill 配置示例

```json
{
  "skill_scope": "general",
  "capability_type": "directory_query",
  "required_case_views": [],
  "required_assets": [
    "data_source"
  ],
  "run_contract": {
    "needs_case": false,
    "needs_data_source": true,
    "needs_kb_selector": false,
    "needs_rule_selector": false
  },
  "derived_views": {
    "enabled": false,
    "optional_views": []
  },
  "evidence_policy": {
    "priority": ["data_source"]
  },
  "ui_manifest": {
    "display_name": "通讯录查询",
    "short_description": "查询医院通讯录、科室电话和联系人信息",
    "badges": ["数据查询", "需要数据表"],
    "empty_state_hint": "请选择通讯录数据表后再运行"
  }
}
```

### 5.3 平台自动装载内容

- 当前 Skill 可访问的 `skill_data_tables`
- 表字段信息
- 用户查询问题

不会装载：

- `case_id`
- `patient_facts`
- `clinical_typing`
- `rule_assets`
- `derived_views`

### 5.4 运行时上下文示意

```json
{
  "general_input": {
    "query": "帮我查神经内科护士站电话"
  },
  "resolved_data_sources": [
    {
      "table_id": "table_xxx",
      "table_name": "hospital_directory"
    }
  ]
}
```

### 5.5 适合输出的内容

- 联系人列表
- 科室过滤结果
- 单条详情
- 电话、分机、院区、岗位信息

### 5.6 特点

- 完全不依赖病例底座
- 证明平台仍然保持通用 Skill 能力
- 是 `general + data_source` 的标准范式

## 6. 三类 Skill 对比

| Skill | skill_scope | 自动装载重点 | 可选 V1.5 增强 | 核心价值 |
| --- | --- | --- | --- | --- |
| 病历质控 | `case` | facts + rule_assets + reference_kb | `clinical_phase_draft` | 规则驱动质控 |
| 全量用药分析 | `case` | facts + reference_kb | `medication_timeline_draft` / `risk_event_draft` / `clinical_phase_draft` | 病例分析与知识依据 |
| 通讯录查询 | `general` | data_source | 无 | 通用结构化查询 |

## 7. 设计结论

- `case` Skill 不等于全都一样
  - 不同病例 Skill 的自动装载策略应该由 `skill_config_json` 决定
- `general` Skill 继续保留独立价值
  - 平台不会因为病例底座建设而失去通用能力
- `V1.5` 过程增强是“按 Skill 启用”的
  - 不是所有 Skill 都自动生成草案视图
- 规则卡与知识库的作用不同
  - `rule_assets` 更偏判断依据
  - `reference_kb` 更偏解释与参考依据
