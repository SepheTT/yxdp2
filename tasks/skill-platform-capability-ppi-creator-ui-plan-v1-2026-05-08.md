# Skill 平台 product_type 收束与表格批量点评试点（v1）

> STATUS: superseded by `tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md` v15 for entry/resource/readiness governance.  
> Keep as historical context only; do not execute new PRs from this v1 plan.

> 日期：2026-05-08
> 版本：v1（基于 v0 评审修订；v0 原稿见 `skill-platform-capability-ppi-creator-ui-plan-v0-2026-05-08.md`）
> 范围：Skill 平台用户面收束 + 新 product_type 增量 + Creator 编译器化 + 表格批量点评能力试点
> **不在范围**：病历审核 vertical 的内部架构 / 实现（见 `chart-qc-v2-*` 系列）

## §0 修订背景

v0 的核心问题不是方向错，是**忽略了已有产出**。代码核对发现 chart-qc-v2 已经在过去 3 周（2026-04-22 → 2026-05-08）落地了 v0 想做的 80%+：

| v0 想做 | chart-qc-v2 已做 | 证据 |
|---|---|---|
| Phase 2 publish gate | catalog signoff / catalog governance / catalog hash | git log: `require chart qc catalog signoff before publish` |
| Phase 3.4 canonical 重建 | demo_skills/ 模板（chart_qc_platform_v2 / ppi_analysis_v1 / neurology_med_risk_v1） | `backend/app/chart_platform/demo_skills/` |
| Phase 4 Creator 编译器化 | new primary compiler + nl catalog selection | git log: `enable chart qc new primary compiler` / `wire chart qc nl catalog selection` |
| Phase 6 统一 workspace | chart studio deprecation 已下线 | git log: `retire chart qc chart studio creation` |
| facts contract preset | `chart_qc_inpatient_v1` / `chart_qc_inpatient_v2` 已是 preset | demo skill JSON 引用 |

v0 的另一个核心误判：**现有"PPI 0508 skill"输出空壳的根因不是平台能力不足，是 codex 创建时误选了 `chart_qc_case_review`（住院病历单例分析）作为 method_type**——所以 v0 把"PPI 是缺能力"作为驱动论据是错的。真实问题是：**用户在创建时根本没有"表格批量点评"这个 product_type 可选**。

v1 据此修订：

- 删 v0 的 `product_type` 第三层概念，改为 `method_type` 中文别名（不动后端体系）
- 删 v0 的 `skill_platform_registry/` 新服务目录，复用现有 `chart_platform/demo_skills/`
- 删 v0 的"病历审核架构"内容，承认 chart-qc-v2 是该 vertical 的实现路径
- 把 PPI 重新定位为"误选 method_type 的 C 类资产，重做为表格批量点评 driving case"
- 把 v0 第 3.1 节"V0 不做合并单元格"改为"V0 必须直面真实医院 Excel"，回应"严禁手控样本"
- 把 v0 七个 Phase 缩为 v1 五个 Phase

## §1 北极星目标（不变）

```
用户描述需求
  -> Skill Creator 识别 product_type
  -> 自动选模板、tools、KB 绑定、输出格式
  -> 用户确认或微调
  -> 生成可试跑、可发布的 skill 框架
  -> 缺能力时明确阻断或提示
```

**关键约束**：
- 不暴露技术词汇（runtime_adapter / execution_profile / capability_type）给用户
- 不让用户面对一堆相似入口
- 不让用户创建出"看似可用但跑不通"的 skill

## §2 概念体系：不新建，复用现有

### 2.1 现有事实源（v0 没引用）

代码核对显示后端已有完整体系：
- `method_type` 注册表：`backend/app/services/skill_normalizer/registry.py:canonical_method_types()`
- `capability_catalog`：`backend/app/services/skill_normalizer/capability_catalog.py:24-317`
- `*_preset` 注册：`facts_contract_preset` / `section_schema_preset` / `report_template_preset`
- 产品模板库：`backend/app/chart_platform/demo_skills/`（3 个 JSON）
- `authoring_bundle_json` 字段：`skill_versions` 表

v1 不增加任何新概念注册表。新增 product_type 的落地路径：

```
新加 product_type
  -> 在 method_type 注册表新增 entry
  -> 在 i18n 文件新增中文标签
  -> 在 demo_skills/ 新增 1 个模板 JSON
  -> 在现有 *_preset 注册表新增对应 preset
  -> Creator 自动识别新 method_type（无需改 Creator 核心代码）
```

### 2.2 product_type 仅作 i18n 别名

| 层 | 字段 | 形态 |
|---|---|---|
| 后端 | `method_type` | 英文 enum，原值不动 |
| API 返回 | `method_type` + `method_type_label` | 后端附中文 label |
| 前端 i18n | `methodTypeLabels[method_type]` | 翻译为产品中文 |
| 用户 UI 看到 | "病历审核 / 表格批量点评 / 通用提示词工具" | 中文产品名 |

i18n 落点：`frontend/src/lib/i18n/skill_concepts.ts`（新建，§6.1 细化）

### 2.3 demo_skills 作为产品事实源

每个 product_type 至少 1 个 `chart_platform/demo_skills/<name>.json` 模板，包含：

```
applicable_review_type / capability_type / skill_scope
*_preset 引用
compiled_dsl（规则草稿）
skill_config（required_assets / run_contract / ui_manifest 等）
authoring_meta.demo_skill: true   // 不出现在用户列表
```

Creator 创建 skill 流程：拷贝模板 → 替换业务字段（业务规则、KB 绑定、报告模板）→ 注册新 skill。

> **命名问题**：`chart_platform/` 这个目录名在新增多 product_type 后语义不准。v1 暂不重命名（避免大量 import 路径调整）。Phase E 完成后单独开 task 评估改名为 `skill_platform/`。

## §3 与 chart-qc-v2 的边界

### 3.1 chart-qc-v2 是病历审核 product_type 的实现路径

`chart_qc_case_review` method_type → 落地为 chart-qc-v2 7 层架构（L0 采集 / L1 资产化解析 / L2 chart_repository / L3 QC engines / L4 verifier / L5 report compiler / L6 UI）。详见 `tasks/chart-qc-v2-foundation-redesign-2026-04-22.md`。

### 3.2 v1 修改范围（白名单）

v1 涉及代码改动**仅在以下范围**：

```
backend/app/services/skill_normalizer/        # 注册新 method_type entry（仅追加）
backend/app/chart_platform/demo_skills/       # 新增 demo skill JSON（不改既有 3 个）
backend/app/chart_platform/facts_contracts/   # 新增 ppi_prescription_facts_v1（按既有约定）
backend/app/graph/                            # 新增 reasoning_mode = batch_table 分支
backend/app/parsing/table_parser/              # 新建（structured_table_adapter）
backend/app/skills_runtime/prescription_review_engine/  # 新建
backend/app/api/v1/skills_creator.py          # 新增 LLM Creator endpoint
frontend/src/app/(admin)/skill-studio/        # UI 收束三步
frontend/src/lib/i18n/                        # 字段中文化
```

### 3.3 v1 不动范围（黑名单）

- `chart_platform/` 除 `demo_skills/` 与 `facts_contracts/` 之外的任何文件
- `qc_runtime/` / `qc_verifier/` / `qc_rules/` / `chart_studio/`
- `chart_qc_inpatient_v1` / `chart_qc_inpatient_v2` 等 preset 既有定义
- `workflow.py` 的 chart_qc 分支逻辑
- 任何 ER-34 / pathology subtype / qc_finding canonical 相关代码

### 3.4 与 chart-qc-v2 P1-A3 的非依赖关系

v1 不依赖 chart-qc-v2 P1-A3 的完成（subtype classifier / chart asset populator / canonical persistence / DDL expand-only）。

若 P1-A3 完成后引入 `chart_document_id` / `source_file_id` 等 join key，v1 §5（表格批量点评）**不必照抄**——表格批量点评的 evidence anchor 是 `source_row_idx + source_cell_coord + source_sheet_name`，与 chart_document 域无关。

## §4 product_type 清单

### 4.1 现有（v1 不动 method_type，仅补 i18n + canonical maintenance URL）

| product_type 中文 | method_type | demo skill | 当前实施 |
|---|---|---|---|
| 病历审核（通用） | chart_qc_case_review | chart_qc_platform_v2.json | chart-qc-v2 vertical |
| PPI 用药分析（病历型） | chart_qc_case_review | ppi_analysis_v1.json | 单份病历分析（≠ 表格批量） |
| 神经科用药风险 | chart_qc_case_review | neurology_med_risk_v1.json | chart_qc 子 vertical |
| 用药分析 | medication_analysis_case_review | (待补 demo) | capability_catalog 已注册，缺 demo |
| 医保申诉 | insurance_appeal | (待补 demo) | capability_catalog 已注册，缺 demo |

### 4.2 v1 新增

| product_type 中文 | method_type（新） | demo skill（新） | 优先级 | 状态 |
|---|---|---|---|---|
| **表格批量点评** | clinical_table_batch_review | ppi_table_batch_v1.json | P0 | 本 plan §5 |
| 通用提示词工具 | prompt_tool | generic_prompt_v1.json | P1 | Phase F（v1 范围外） |
| 流程自动化 | workflow_automation | generic_workflow_v1.json | P2 | Phase F |
| 文书/报告生成 | clinical_artifact_generator | TBD | P2 | Phase F |
| 外部工具/深度 agent | external_agent_tool | external_agent_v1.json | P2 | Phase F |

P0 = v1 必交付。P1/P2 = 框架完成后渐次补齐。

每个新 method_type 必须同时落地：
1. `canonical_method_types()` 注册项
2. `capability_catalog` 条目
3. i18n 中文 label
4. `demo_skills/` 模板 JSON
5. `frontend/.../skill_concepts.ts` 描述

## §5 表格批量点评能力（PPI driving case，P0）

### 5.1 reasoning_mode = batch_table（不新增 runtime adapter）

LangGraph 现状（`backend/app/graph/workflow.py:98-121`）按 `reasoning_mode` 分支，不是按 `runtime_adapter`。新增 `reasoning_mode = batch_table`，复用绝大多数节点：

```
ingest_case → parse_table → chunk_and_index → extract_table_facts
→ load_skill_version → gate_rules → pre_retrieve_kb
→ run_skill_reasoning → aggregate_findings → strategy_review
→ apply_guardrails → generate_report → finalize
```

**新增/替换**：
- `parse_table`：替换 `parse_pdf`，路由到 structured_table_adapter
- `extract_table_facts`：替换 `extract_patient_facts`，按行/患者粒度抽取

**复用**：
- `chunk_and_index`：表格按行切分，chunk key = `patient_id::prescription_id`
- `pre_retrieve_kb` / `run_skill_reasoning` / `apply_guardrays` / `generate_report` / `finalize` 完全复用
- evidence binding：`source_cell_coord + source_row_idx + source_sheet_name` 三元组作为 evidence anchor

### 5.2 structured_table_adapter（新模块）

位置：`backend/app/parsing/table_parser/`

V0 必交付能力（**禁止以下任一项简化为"V1 再做"**）：
- xlsx + csv 双格式
- 单 sheet 与多 sheet（创建时让用户选 sheet 或自动按 header signature 识别）
- 一行表头 与 跨行表头
- **合并单元格还原**（向下/向右填充原值，保留 `unmerged_from_coord`）
- 中文列名 alias 映射表（药品名 / 通用名 / 商品名 / 剂量 / 频次 / 给药途径 / 诊断 / 患者 ID / 性别 / 年龄 / 疗程等）
- 空行过滤
- 患者/处方分组：按 `患者ID / 就诊号 / 处方号 / 住院号` 多键 fallback 分组
- 缺分组字段时按行生成处方单元 + 标 `warning_reason: missing_group_key`
- 每个 fact 保留 `source_row_idx` / `source_sheet_name` / `source_cell_coord` 三元组

> **重要**：v0 第 3.1 节"V0 不做复杂合并单元格自动还原 / 多层表头深度推理"被废止——医院真实 PPI 表正是这两类形态的常态，不做就是验收伪通过（见 §8 禁条款）。

V0 不做（这些可以更后期）：
- OCR 扫描表格还原（依赖 docling/MinerU 表格 OCR）
- 跨工作簿引用
- 自定义公式求值

### 5.3 ppi_prescription_facts_v1 preset

位置：`backend/app/chart_platform/facts_contracts/ppi_prescription_facts_v1.py`

字段（required / optional 严格区分）：

**required**：
- `patient_id`（来源任一：patient_id / visit_id / hospitalization_id）
- `prescription_id`
- `medications[].raw_name`
- `medications[].normalized_name`（去括号 / 去剂型 / 通用名映射）
- `medications[].dose` 或 `medications[].frequency` 或 `medications[].route` 三者至少一项

**optional**：
- `patient_name` / `age` / `sex`
- `diagnoses[]`（结构化 ICD 或自由文本）
- `medications[].drug_class`（PPI / P-CAB / 抗凝 / 抗血小板等）
- `medications[].duration` / `start_time` / `end_time`
- `special_population_flags`（孕妇 / 哺乳期 / 老年 / 肝肾功能不全）

**derived**：
- `ppi_medications[]` / `pcab_medications[]` / `co_medications[]`（自动归类）
- `prescription_original_text`（拼回原文用于 evidence quote）
- `source_rows[]`（含 row_idx + cell_coords）

required 缺失 → 进入 `information_insufficient`，**不得 default 合理化**。

### 5.4 prescription_review_engine V0

位置：`backend/app/skills_runtime/prescription_review_engine/`

**PPI 五维**：

1. **适应证评估**：结合 `diagnoses[]` 判断 PPI 指征。无明确指征 → `unreasonable` 或 `needs_human_review`
2. **药物选择**：结合 `diagnoses` / `special_population_flags` / `co_medications` 判断品种合适性
3. **重复用药**：处方内 ≥2 PPI 或 PPI + P-CAB → `unreasonable`（除非上下文显示交替使用）
4. **用法用量**：route / dose / frequency 必填校验 + 范围校验。缺字段 → `information_insufficient`；超范围 → `unreasonable`
5. **DDI**：核心 5 条 + 可扩展 DDI 数据来源

**执行策略**：

```
deterministic 层（先跑）：
  - 重复用药（药物分类匹配）
  - 用法用量（数值范围比对）
  - DDI（药物对查表）

LLM 层（后跑）：
  - 适应证（结合 diagnoses 上下文）
  - 药物选择（结合特殊人群 / 合并用药）
  - 解释和建议生成
```

**DDI 数据 governance**（v0 0 字提及，v1 必须明确）：
- V0 的 5 条核心 DDI 用 yaml 硬编码：`prescription_review_engine/data/ddi_core.yaml`，每条带 `drug_pair / mechanism / severity / kb_evidence_required`
- V0 不接外部 DDI 数据库（DrugBank / Lexicomp 有授权问题）
- 文档明确"扩展 DDI 不在 V0 范围，需独立 task 评估数据源选型与授权"

V0 DDI 5 条（v0 §3.3 沿用）：
- 奥美拉唑/艾司奥美拉唑 + 氯吡格雷
- PPI + 华法林
- PPI + 地高辛
- PPI + 依赖胃酸吸收的抗肿瘤靶向药
- PPI + 重点抗病毒药/抗真菌药

### 5.5 ppi_table_batch_v1.json demo skill

位置：`backend/app/chart_platform/demo_skills/ppi_table_batch_v1.json`

字段（参照 `ppi_analysis_v1.json` 结构）：

```json
{
  "skill_code": "platform-ppi-table-batch-v1",
  "skill_name": "PPI 处方批量点评（表格版 V1）",
  "skill_category": "table_batch",
  "applicable_review_type": "clinical_table_batch_review",
  "skill_scope": "table_batch",
  "capability_type": "clinical_table_batch",
  "execution_profile": "medical_strict",
  "facts_contract_preset": "ppi_prescription_facts_v1",
  "report_template_preset": "ppi_table_batch_v1",
  "section_schema_preset": null,
  "compiled_dsl": { "...": "五维规则草稿" },
  "skill_config": {
    "run_contract": {
      "needs_case": false,
      "supports_case_upload": false,
      "needs_data_source": true,
      "needs_kb_selector": true,
      "needs_rule_selector": false
    },
    "ui_manifest": {
      "display_name": "PPI 处方批量点评",
      "short_description": "上传医院 PPI 处方明细 Excel/CSV，批量五维点评",
      "badges": ["表格批量", "处方点评", "需要知识库"],
      "empty_state_hint": "请上传医院 PPI 处方明细表（xlsx/csv）"
    }
  },
  "authoring_meta": {
    "preset_bundle_id": "ppi_table_batch_v1",
    "demo_skill": true
  }
}
```

### 5.6 输出报告

**每患者/每处方**：原始表格行 + 结构化 facts + 五维结果 + 不合理原因 + 改进建议 + 指南/KB 证据 + 信息不足项

**总览**：总处方数 / 合理 / 不合理 / 信息不足 计数 + 主要问题分布 + 高风险 DDI 列表 + 需人工复核列表

**evidence anchor 强约束**：每条非 `information_insufficient` 的 finding 必须有 `source_row_idx + source_cell_coord + source_sheet_name`（用于 UI 跳回原表格单元格）。无 evidence → status = blocked（沿用项目核心不变量）。

## §6 UI 收束三步走

按风险从低到高、收益从立即到延迟排序。

### 6.1 字段 i18n 清理（先做，1-2 天）

**排查清单**（前端核对发现的硬编码英文外露）：
- `general-tasks` MetricCard 中 "execution_profile 为 general_flexible" 文本
- `/skills/[skillId]/workspace` Badge 显示 `runtime_adapter` 原值
- `/skill-studio/chart` 筛选条件显示 `capability_type` 原值
- 其他通过 grep 在 `frontend/src/app/` 找到的硬编码

**落地**：
- 新建 `frontend/src/lib/i18n/skill_concepts.ts`：集中定义 method_type / capability_type / runtime_adapter / execution_profile 的中文 label
- 用户面文本一律走该 module（不允许直接 print 字段值）
- 技术详情查看走"调试视图 / 折叠面板"，仅工程师角色可见

**验收**：grep `method_type|capability_type|runtime_adapter|execution_profile` in `frontend/src/app/` 不得有用户面硬编码（允许出现在 console.log / data-attribute / debug view）。

### 6.2 维护入口去重（约 1 周）

**现状**（前端核对）：单个 skill 可能命中多个维护 URL：
- `/skills/[skillId]/edit` → 智能路由器，按 skill_category 转发
- `/skill-studio/prompt/[skillId]`
- `/skill-studio/chart/[skillId]`
- `/skill-studio/flow/[skillId]`
- `/skills/[skillId]/workspace`

**新规则**：
- 每个 method_type 在注册表里声明 `canonical_maintenance_url_template`
- 其他 URL → 301 redirect 到 canonical（保留 deep link 可达）
- 前端所有"编辑/维护"按钮一律 link 到 canonical
- 现有 `/skills/[skillId]/edit` 路由器保留作为实现，但用户面不再暴露

**method_type → canonical_maintenance_url 映射（首版）**：

| method_type | canonical URL |
|---|---|
| chart_qc_case_review | `/skills/[skillId]/workspace` |
| clinical_table_batch_review | `/skills/[skillId]/workspace` |
| prompt_tool | `/skill-studio/prompt/[skillId]` |
| workflow_automation | `/skill-studio/flow/[skillId]` |
| medication_analysis_case_review | `/skills/[skillId]/workspace` |
| insurance_appeal | `/skills/[skillId]/workspace` |

**验收**：所有非 canonical URL 自动 redirect；UI 中没有重复入口；点击任意"编辑"路径最终落到 canonical。

### 6.3 首页任务导向化（最后做，半周）

`/skill-studio/page.tsx` 改造：
- 卡片按 method_type 注册表自动渲染（不再硬编码 4 入口）
- 每张卡片：中文产品名 / 适合场景 / 输入要求 / KB 状态 / 是否支持批量 / 是否可发布 / 当前能力状态
- 状态来自 `capability_catalog`（已存在的 readiness 字段）
- 不支持的 method_type 默认折叠在"更多"区，可见但不主推
- 移动端按 1 列堆叠，hover/detail drawer 显示完整 metadata

**UI 不在主路径展示**：runtime_adapter / execution_profile / capability_type 原值。技术详情走"调试视图"。

**验收**：新用户能从首页直接判断"创建表格批量点评 PPI 应该点哪张卡片"；状态 badge 准确反映 capability_catalog 状态。

## §7 Skill Creator 编译器化

### 7.1 流程（LLM 推荐 + 用户确认）

```
用户输入：
  - 文字描述（"我想批量点评 PPI 处方"）
  - 上传附件（Excel / PDF / 文档）
  - 偏好（KB 选择、领域）

Creator 流程：
  1. inspect_capabilities    : 查 method_type 注册表 + capability_catalog 状态
  2. resolve_skill_intent     : LLM 调用，输出 SkillPlan
  3. validate_skill_plan      : fail-closed 校验
  4. 展示推荐路径 + 缺能力 + 替代选项
  5. 用户确认或改选
  6. create_skill_from_plan  : 拷贝 demo_skills 模板 → 替换业务字段 → 注册新 skill
```

### 7.2 SkillPlan 结构

```json
{
  "method_type": "clinical_table_batch_review",
  "demo_skill_template": "ppi_table_batch_v1",
  "input_kind": ["xlsx", "csv"],
  "facts_contract_preset": "ppi_prescription_facts_v1",
  "required_tools": ["structured_table_adapter", "prescription_review_engine", "kb_retrieval"],
  "kb_policy": {"required": true, "default_kbs": []},
  "report_template_preset": "ppi_table_batch_v1",
  "publish_gate": {"requires_evidence": true},
  "missing_capabilities": [],
  "support_status": "supported|pilot|missing"
}
```

SkillPlan 持久化：复用 `skill_versions.authoring_bundle_json`（v0 §5.3 建议沿用），不新增列。

### 7.3 fail-closed 规则

- `missing_capabilities` 非空 → 不允许创建 published runnable skill
- 允许 draft / preview，但 UI 必须显示 `缺能力` badge
- 医学类 method_type（含 chart_qc / table_batch / medication_analysis）默认 evidence required
- feature flag 关闭对应 method_type → blocked
- LLM 推荐的 method_type 不在注册表 → blocked + log（不允许 LLM 凭空生成 method_type）

### 7.4 复用现有 AI Create 入口

代码现状：`frontend/src/app/(admin)/skill-studio/ai-create/page.tsx` 已是 LLM 驱动的创建工具，支持蓝图 / 对话草稿 / 决策树 / 加权评分模板四种创建方式。

v1 不重写 AI Create 页面，而是：
- AI Create 后端工具新增 `resolve_skill_intent` / `validate_skill_plan` / `create_skill_from_plan`
- 流程在用户输入后多一步"推荐 method_type"
- 现有四种创建模板继续支持，但新建议绕道走 method_type 推荐流程

**验收（5 个真实需求描述）**：
1. "批量点评 PPI 处方，输入 Excel" → 推荐 `clinical_table_batch_review` + `ppi_table_batch_v1` 模板
2. "做病历审核，找抗凝用药问题" → 推荐 `chart_qc_case_review`
3. "写一个总结助手" → 推荐 `prompt_tool`
4. "把出院小结自动生成" → 推荐 `clinical_artifact_generator` 或标 `pilot/missing`
5. "调用外部 OA 系统填表" → 推荐 `external_agent_tool` 或标 `pilot/missing`

每条都看推荐是否合理 + 缺能力提示是否准确。

## §8 验收策略（严禁手控样本）

### 8.1 PPI 表格批量点评 P0 验收

**金标集**（用户自标 5-10 例）：
- 你（产品负责人）从真实医院处方表中选 10 行处方
- 心算每行的 5 维结论 + 写出标准答案（合理 / 不合理 + 触发规则 + 证据要点）
- 跑 V0 后比对：5 维各对几个、错在哪一维
- **关键**：标注者不是写代码的工程师；金标版本号化保留（`tasks/golden-cases/ppi-table-batch-v1.json`），可回归
- 不需要等医生

**真实医院 Excel**（必须，至少 1 份）：
- 文件位置：`storage/uploads/<file_id>.xlsx`（用户上传的真实表）
- 必须包含：合并单元格 / 多 sheet / 跨页表头 中**至少 2 项**
- 跑 V0 后看：
  - 行级结构化成功率（成功识别为 facts 的行数 / 总行数）
  - 字段完整率（每行 required 字段命中率）
  - 卡 issue 的行（手动检查共性）

**量化阈值**（首轮跑出来后细化，但首轮跑之前必须先承诺方向）：
- 金标 5 维总准确率 ≥ 70%（粗版起点）
- 真实 Excel 行级结构化成功率 ≥ 80%
- `information_insufficient` 滥用率 ≤ 30%（不超过 30% 应该能跑出结论的处方被默认标信息不足）

阈值在 P0 第一轮跑出来后调整。**首轮跑之前不接受不带数据的"凭感觉定阈值"。**

### 8.2 禁条款

下列做法在 v1 任何 phase 都被视为**伪通过，不接受**：
- 工程师自造的简化 Excel（少于真实表 1/10 复杂度）跑通即报"完成"
- 跳过合并单元格 / 多 sheet 处理，仅在 single-sheet flat-table 上报"通过"
- 仅在 mock LLM 模式下跑，不验证真实 LLM 响应
- 金标集由写代码的人自己标注（必须由产品负责人或临床方标）
- 验收报告仅口头"看起来 OK"，无量化数据

### 8.3 v1 其他 phase 的验收

- §6 UI 收束：i18n 通过 grep 检查无英文字段外露 + 维护入口去重通过自动化 redirect 测试 + 首页改造通过新建一个真实 skill 走完整流程
- §7 Creator 编译器化：5 个真实需求描述（§7.4 列）跑 resolve_intent，全部推荐合理且缺能力提示准确

## §9 资产分类与处置

| 类别 | 条件 | 处置 | 当前已知实例 |
|---|---|---|---|
| A 保留 | runtime / 输入 / 输出 / 发布 一致 | 补 method_type 注册 + i18n + canonical URL | chart_qc 系列 demo_skills（chart_qc_platform_v2 / ppi_analysis_v1 / neurology_med_risk_v1） |
| B 升级 | 业务合理但缺 preset / metadata | 原 skill 升级补字段 | medication_analysis 域、insurance_appeal 域待补 demo |
| C 重建 | 业务有价值但 method_type 选错 | 新建 canonical skill，旧标 replaced | **PPI 0508**（误选 chart_qc_case_review，重做为 clinical_table_batch_review） |
| D 归档 | demo / 空壳 / 不可运行 | 默认列表隐藏，保留审计 | 待审计 |

**C 类处置流程（PPI 0508 为例）**：
1. 提取业务意图（用户原描述）/ KB 绑定 / 已写过的规则文本
2. 走 §7 Creator 重建为 `clinical_table_batch_review` skill（基于 `ppi_table_batch_v1` 模板）
3. 旧 skill 标 `replaced_by: <new_skill_id>`，从默认列表隐藏
4. 旧运行记录保留（不迁移）

## §10 Phase 排序

v0 七个 Phase 缩为 v1 五个：

### Phase A：concept consolidation memo（1 天）

输出 1 页 memo 钉死：
- product_type = method_type i18n 别名（不新建第三层）
- 不新建 `skill_platform_registry/`
- 不修改 `chart_platform/` 除 `demo_skills/` / `facts_contracts/`
- 与 chart-qc-v2 的边界声明（§3 拷贝）

### Phase B：UI 收束三步（约 2 周）

按 §6 顺序：
- B.1 字段 i18n（1-2 天）
- B.2 维护入口去重（1 周）
- B.3 首页任务导向（半周）

每步独立可上线，behind feature flag。

### Phase C：表格批量点评 P0 能力（约 3-4 周）

按 §5：
- C.1 reasoning_mode = batch_table 节点 + 路由（3 天）
- C.2 structured_table_adapter（1.5 周，含合并单元格 / 多 sheet）
- C.3 ppi_prescription_facts_v1 preset（2 天）
- C.4 prescription_review_engine V0（1 周）
- C.5 ppi_table_batch_v1.json demo（1 天）
- C.6 报告模板 + evidence anchor（3 天）
- C.7 真实 Excel + 金标集 验收 + 修复迭代（2-5 天）

### Phase D：Creator 编译器化（约 2 周）

按 §7：
- D.1 method_type 注册表中文 i18n（1 天）
- D.2 resolve_skill_intent 后端工具（3 天）
- D.3 validate_skill_plan fail-closed 校验（2 天）
- D.4 create_skill_from_plan 模板拷贝逻辑（3 天）
- D.5 AI Create 前端接入 method_type 推荐流程（4 天）
- D.6 5 个真实描述跑通验收（2 天）

### Phase E：PPI 0508 资产审计与重建（约 1 周）

按 §9：
- E.1 提取 PPI 0508 业务意图 / KB 绑定（半天）
- E.2 走 §7 Creator 重建为表格批量点评 skill（半天）
- E.3 跑通真实 Excel + 金标集（2 天）
- E.4 旧 skill 标 replaced_by + 列表隐藏（半天）

**总估时**：约 8-9 周（不含等待真实数据采集）

**并行可能**：
- B 和 C 可并行（前端 / 后端独立）
- D 必须 C 完成后启动（D 要拷 C 落地的模板）
- E 必须 D 完成后启动（E 走 D 创建流程）

### Phase F（保留命名，不在 v1 范围）

P1/P2 product_type 补全（prompt_tool / workflow_automation / external_agent_tool / clinical_artifact_generator）—— 框架完成后单独立 task。

## §11 Rollout & feature flags

```
FEATURE_PRODUCT_TYPE_I18N            # §6.1 字段中文化（默认 false）
FEATURE_SKILL_CANONICAL_MAINTENANCE  # §6.2 维护入口去重（默认 false）
FEATURE_SKILL_STUDIO_TASK_HOME       # §6.3 首页任务导向（默认 false）
FEATURE_CLINICAL_TABLE_BATCH         # §5 表格批量点评 reasoning_mode（默认 false）
FEATURE_SKILL_CREATOR_COMPILER       # §7 Creator 编译器化（默认 false）
```

**回滚原则**：
- 所有新入口 / 新 reasoning_mode behind flag
- 旧路由保留 redirect，不删
- 不自动迁移旧 skill（C 类需用户主动重建）
- `chart_platform/` 已有 3 个 demo + chart_qc 域代码不动
- 真实失败时关 flag 即回到 v0 行为

## §12 默认假设

- v1 不删除任何旧入口，只做 redirect 收敛
- v1 不自动修改任何旧 skill
- PPI 0508 走 §9 C 类流程，重建不修补
- 表格批量点评必须遵守证据约束 + 量化阈值，禁止简化（§8）
- structured_table_adapter 是平台能力（在 `backend/app/parsing/table_parser/`）；PPI 只声明 method_type / facts contract / 规则包 / KB / 报告模板
- DDI 数据源 V0 用本地 yaml；扩展走独立 task
- 医学类 method_type 默认 evidence required，不做静默 fallback
- chart-qc-v2 持续推进与 v1 互不阻塞
- v1 不重命名 `chart_platform/` 目录（避免大量 import 路径调整）

## §13 评审重点（给后续 reviewer）

请重点审查：

- §3 边界声明是否真的能保证 v1 不撞 chart-qc-v2（特别是 `workflow.py` 节点替换会不会影响现有 chart_qc graph）
- §5.1 `reasoning_mode = batch_table` 与现有 `platform_prompt / rule_based / artifact_only` 的对照是否完整（是否有节点假设了某种 reasoning_mode）
- §5.2 structured_table_adapter 的合并单元格还原算法是否会因医院表式样千差万别而变成无底洞——是否需要把"合并单元格"再细分为"向下填充 / 向右填充 / 跨表头" 三类，分别给阈值
- §5.4 DDI 5 条是否足以支撑 P0 验收，金标集会不会大量出现 5 条之外的 DDI 而被误判
- §7.2 SkillPlan 是否会因为 method_type 演进而需要 schema 版本化（`skill_plan_schema_version` 字段）
- §8 量化阈值（70% / 80% / 30%）是否过严或过松
- §9 PPI 0508 重建时旧 skill 的 KB 绑定如何安全迁移（KB 文档共享 vs 复制）
- Phase 估时是否把"等真实数据"低估了
