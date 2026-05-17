# Skill 平台 product_type 收束与表格批量点评试点（v2）

> STATUS: superseded by `tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md` v15 for entry/resource/readiness governance.  
> Keep as historical context only; do not execute new PRs from this v2 plan.

> 日期：2026-05-08
> 版本：v2（基于 v1 + 第三方 reviewer 评审 + codex 二次核对的代码事实矩阵 综合修订）
> 前置阅读：
> - `tasks/skill-platform-capability-matrix-as-of-2026-05-08.md`（**ground truth**，v2 所有事实引用此处）
> - `tasks/skill-platform-capability-ppi-creator-ui-plan-v0-2026-05-08.md`（原 plan）
> - `tasks/skill-platform-capability-ppi-creator-ui-plan-v1-2026-05-08.md`（v1 修订）
> 范围：Skill 平台用户面收束 + 新 product_type 增量 + Creator 编译器化 + 表格批量点评 driving case
> **不在范围**：病历审核 vertical 内部架构（见 chart-qc-v2 系列）

## §0 修订历史

### v0 → v1（自审）
- 删 `skill_platform_registry/` 新服务目录（与现有 capability_catalog 重叠）
- 删"病历审核架构重做"（chart-qc-v2 已实现 80%+）
- 把 product_type 收为 method_type i18n 别名
- 加金标集 + 真实 Excel + 量化阈值 + 禁手控样本条款
- 7 Phase → 5 Phase

### v1 → v2（基于 reviewer + codex 事实核对）
- **P0-1 修正**：product_type **不能仅作 method_type 别名**，恢复为轻量 Product Capability Registry（§4）
- **P0-2 修正**：表格批量点评**不走 reasoning_mode = batch_table**，方向 A：新 `runtime_adapter=clinical_table_batch` + `route_input_kind` 入口节点（§5）
- **P0-3 修正**：列出新 review_type 全链路触面（review_service whitelist + skill_run_router 路由 + skill_runs schema + frontend 类型 + 报告页路由）
- **P0-4 修正**：demo_skills **不是模板拷贝源**（事实矩阵 §7：bootstrap 直接写 DB），Creator 模板拷贝需新建机制（§7）
- **P1-1 修正**：PPI 失败双根因（缺 product contract + 缺 table runtime），不只是误选 method_type
- **P1-2 修正**：facts preset 路径改为 `presets/facts_contracts/<id>/manifest.json`（事实矩阵 §6.1）
- **P1-3 修正**：SkillCreationPlan 增加结构化决策协议（confidence / unsupported_segments / confirmation_questions / risk_level）
- **P1-4 修正**：UI 任务型首页**前置为 Phase B 主菜**，i18n / 入口去重为后续步骤
- **P1-5 修正**：Product Capability Registry 与 capability_catalog 职责分层（product 级 vs graph step 级）
- **P1-6 折中**：V0 范围聚焦"本院当前表格族 + 可配置列映射 + 明确失败提示"，**仍是真实医院 Excel，不是手控样本**
- **P2-1**：估时拆到子项（§10）
- **P2-2**：replaced_by 存储模型（§9）
- **P2-3**：evidence 类型分层（kb_evidence / table_cell_evidence / reasoning_evidence）
- **P2-4**：上传 / 导出权限 + 审计日志 + 隐私脱敏 + 失败文件清理
- **P2-5**：DDI 规则版本化（rule_id / version / source / severity）
- **P2-6**：5 维度分别验收阈值
- **codex 修正**：method_type registry 实际 12 entry（8 canonical + 4 domain_variant）；`table_ids` 软隔离不影响方向 A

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
- 不让用户创建出"看似可用但跑不通"的 skill（方向 A 通过 LangGraph blocked 节点保证）
- **严禁手控样本**——验收必须用真实数据 + 量化阈值 + 非工程师标注金标集

## §2 概念体系：与 v1 的关键差异

### 2.1 现有事实层（事实矩阵 §1-§8）

后端已有 4 层概念，**v2 不增删任一层**：

| 层 | 概念 | 物理形态 | 当前规模 |
|---|---|---|---|
| 用户面 | （未引入 product_type） | - | 0 |
| 业务方法 | method_type | `registry.py:_REGISTRY_ENTRIES` | 12 entry（8 canonical + 4 domain_variant） |
| 运行能力 | runtime_adapter | `skills.py:32-42 Literal` | 9 enum 值（5 在用） |
| graph step | capability_catalog | `capability_catalog.py:_CATALOG` 23 条 | 围绕 case review pipeline |
| 资产 | demo_skills + presets | `chart_platform/{demo_skills/, presets/}` | 3 demo + 4 facts preset + 2 section + 5 report |

### 2.2 v2 新增 1 层：Product Capability Registry（§4 详细）

不是替代上述任一层，是**用户面 SSOT**：把"用户能创建什么、对应内部哪些字段、状态如何、缺什么"封装成一份可读注册表。

```
用户面 (新)             ProductCapabilityRegistry: clinical_table_batch_review
                                    ↓
业务方法 (旧)            method_type: clinical_table_batch_review
                                    ↓
运行能力 (旧)            runtime_adapter: clinical_table_batch
                                    ↓
graph step (旧)         capability_catalog: ingest_table, parse_table, extract_table_facts ...
                                    ↓
资产 (旧)                demo_skills/ppi_table_batch_v1.json + presets/.../ppi_prescription_facts_v1/manifest.json
```

### 2.3 v0 / v1 错误概念明列废止

| 错误 | 来源 | 废止理由 |
|---|---|---|
| product_type 是中文别名 | v1 §2.2 | 失去能力声明的力量（reviewer P0-1） |
| demo_skills 是模板拷贝源 | v1 §2.3 | 事实矩阵 §7：bootstrap 直接写 DB；不支持复制 |
| 新建 `skill_platform_registry/` | v0 §3 | 与 method_type registry / capability_catalog 重叠 |
| 新增 `reasoning_mode = batch_table` | v1 §5.1 | 事实矩阵 §10-§11：reasoning_mode 阶段太晚 |
| facts preset 写 .py | v1 §5.3 | 事实矩阵 §6.1：实际是 manifest.json |

## §3 与 chart-qc-v2 的边界（沿用 v1，更精确）

### 3.1 chart-qc-v2 = 病历审核 product_type 实现路径

`chart_qc_case_review` 在 ProductCapabilityRegistry 中标 `support_status: supported`，实现路径见 chart-qc-v2 7 层架构（`tasks/chart-qc-v2-foundation-redesign-2026-04-22.md`）。

### 3.2 v2 修改范围（白名单）

```
backend/app/services/skill_normalizer/registry.py             # method_type 注册（仅追加）
backend/app/services/skill_normalizer/product_registry.py     # 新建 ProductCapabilityRegistry
backend/app/services/review_service.py                        # whitelist 追加
backend/app/services/skill_run_router_service.py              # 新 runtime_adapter 路由
backend/app/chart_platform/demo_skills/                       # 新 demo JSON
backend/app/chart_platform/presets/facts_contracts/           # 新 preset 目录
backend/app/chart_platform/presets/report_templates/          # 新 report template
backend/app/graph/                                            # 新 route_input_kind / parse_table / extract_table_facts 节点
backend/app/skills_runtime/prescription_review_engine/        # 新模块（PPI 五维 + DDI）
backend/app/api/v1/skills_creator.py                          # 新 LLM Creator endpoint
backend/app/schemas/skills.py                                 # RuntimeAdapter Literal 加 clinical_table_batch
frontend/src/app/(admin)/skill-studio/                        # UI 收束三步
frontend/src/lib/i18n/                                        # 字段中文化
```

### 3.3 v2 不动范围（黑名单）

- `chart_platform/` 除 `demo_skills/` 与 `presets/` 之外的任何文件
- `qc_runtime/` / `qc_verifier/` / `qc_rules/` / `chart_studio/`
- `chart_qc_inpatient_v1` / `chart_qc_inpatient_v2` 等 preset 既有定义
- workflow.py 既有 chart_qc 分支逻辑（仅追加新分支，不改既有）
- ER-34 / pathology subtype / qc_finding canonical 等代码

### 3.4 P1-A3 非依赖

v2 不依赖 chart-qc-v2 P1-A3 完成。表格批量点评的 evidence anchor 是 `source_row_idx + sheet_name + cell_coord`，与 chart_document_id 无关。

## §4 Product Capability Registry（新增章节）

### 4.1 形态

物理形态：Python dataclass tuple（沿用 capability_catalog 的工程惯例），**不写 DDL**（避免 V0 加表）。

位置：`backend/app/services/skill_normalizer/product_registry.py`

```python
@dataclass(frozen=True)
class ProductCapabilityEntry:
    product_id: str                           # 唯一标识
    product_label_zh: str                     # 用户面中文（"病历审核 / 表格批量点评 / ..."）
    product_label_en: str
    short_description: str                    # 一句话场景
    
    # 内部字段映射（关联现有体系）
    method_type: str                          # registry.py 的 method_type
    runtime_adapter: str                      # RuntimeAdapter Literal
    default_runner_scope: Literal["case", "general"]
    default_execution_profile: Literal["medical_strict", "general_flexible"]
    
    # 资产
    demo_skill_template_id: Optional[str]     # demo_skills/<id>.json（仅作为 Creator 拷贝源标记）
    facts_contract_preset: Optional[str]
    section_schema_preset: Optional[str]
    report_template_preset: Optional[str]
    
    # 输入契约
    accepted_file_types: tuple[str, ...]      # ("xlsx", "csv") / ("pdf",) / ()
    needs_data_source: bool
    needs_kb: bool
    needs_rules: bool
    
    # 状态
    support_status: Literal["supported", "pilot", "planned", "missing"]
    verification_status: Literal["verified_real_data", "handcrafted_only", "unverified"]
    enabled_feature_flag: Optional[str]
    
    # UI 路由
    canonical_creation_url: str               # 推荐创建入口（一般是 /skill-studio/ai-create?product=...）
    canonical_maintenance_url_template: str   # 维护入口（{skill_id} 占位）
    
    # 缺口声明（fail-closed 用）
    missing_capabilities: tuple[str, ...]     # 当前缺哪些 graph step / preset / 数据源
```

### 4.2 V1 注册表（v2 范围内）

| product_id | label_zh | method_type | runtime_adapter | scope | profile | status | flag |
|---|---|---|---|---|---|---|---|
| chart_qc_case_review | 病历审核 | chart_qc_case_review | clinical_case | case | medical_strict | supported | - |
| medication_analysis_case_review | 用药点评 | medication_analysis_case_review | clinical_case | case | medical_strict | supported | - |
| **clinical_table_batch_review** | **表格批量点评** | clinical_table_batch_review | clinical_table_batch | case | medical_strict | **pilot** | FEATURE_CLINICAL_TABLE_BATCH |
| insurance_appeal | 医保申诉 | insurance_appeal | clinical_case | case | medical_strict | pilot | - |
| followup_plan | 随访计划 | followup_plan | clinical_case | case | medical_strict | planned | - |
| insurance_audit | 医保审核 | insurance_audit | clinical_case | case | medical_strict | planned | - |
| clinical_pathway_review | 临床路径审查 | clinical_pathway_review | clinical_case | case | medical_strict | planned | - |
| custom_clinical_method | 自定义临床方法 | custom_clinical_method | clinical_case | case | medical_strict | planned | - |
| personalized_medication_plan | 个体化用药方案 | personalized_medication_plan | clinical_case | case | medical_strict | planned | - |

**v2 范围外**（Phase G+ 后续 plan）：prompt_tool / workflow_automation / clinical_artifact_generator / external_agent_tool

### 4.3 与 capability_catalog 的职责分层

| 维度 | capability_catalog | product_registry |
|---|---|---|
| 粒度 | graph step | 用户面产品 |
| 数量 | 23 条 step | 9 条 product（v2 时） |
| 例 | parse_pdf, extract_patient_facts, run_reasoning_units | 病历审核、表格批量点评、医保申诉 |
| 用途 | publish gate / pipeline 校验 | UI 卡片 / Creator 推荐 / 缺口提示 |
| 修改时机 | 加新 graph step（如 parse_table）时 | 加新 product 时 |

新增表格批量点评同时影响两层：
- product_registry：加 `clinical_table_batch_review` entry
- capability_catalog：加 `ingest_table` / `parse_table` / `extract_table_facts` 三个新 step

### 4.4 消费方

- UI 首页：`GET /api/v1/skill-platform/products` → 渲染卡片
- AI Create：Creator 调 `resolve_skill_intent()` 推荐 product_id
- publish gate：`validate_skill_publish()` 查 `product_registry[product_id].missing_capabilities`
- Skill 列表：每个 skill 通过 method_type → product_id 反查 label_zh / canonical_maintenance_url

### 4.5 fail-closed 规则

- `missing_capabilities` 非空 → 不允许 published runnable skill
- `support_status: planned` → UI 显示但不可创建
- `support_status: missing` → UI 隐藏（除非 admin 模式）
- feature_flag 关闭 → blocked

## §5 表格批量点评能力（PPI driving case，方向 A）

### 5.1 LangGraph 入口分支：route_input_kind 节点（事实矩阵 §10 修正）

事实约束：
- 现 graph 入口固定 `ingest_case → parse_pdf → chunk_and_index → extract_patient_facts → extract_clinical_facts_v1`（事实矩阵 §10）
- `_select_skill_path` 在 `derive_skill_views` 之后，**晚于 parse_pdf**
- 不能用 reasoning_mode 控制 parse 分支

方向 A 设计：在 `ingest_case` 之后、`parse_pdf` 之前，新增 **`route_input_kind` conditional edge**，按 `runtime_adapter` 分支：

```
ingest_case
  ↓ [_check_ingest_blocked]
  └─ continue ↓
[route_input_kind]
  ├── runtime_adapter == "clinical_case" / "clinical_event" → parse_pdf → chunk_and_index → extract_patient_facts → extract_clinical_facts_v1 ↓
  └── runtime_adapter == "clinical_table_batch" → parse_table → extract_table_facts → synth_clinical_facts_for_table ↓
                                                                                                                      ↓
load_skill_version
  ↓ [_check_skills_blocked]
  ...（沿用现有节点 build_document_sections / pre_retrieve / run_skill_reasoning / retrieve_evidence / bind_evidence / aggregate / generate_report / finalize）
```

`synth_clinical_facts_for_table` 节点：把表格抽取的 patient facts 转成下游节点期望的 `clinical_decision_facts` 形态，避免改 build_document_sections 等下游节点。

`build_document_sections` / `populate_chart_assets` / `extract_chart_sections` 等仅 chart_qc 用的节点对 `clinical_table_batch` runtime_adapter 跳过（在节点内部检查 capability_type 提前 return state，不影响 graph 结构）。

### 5.2 触面清单（事实矩阵 §13-§14 + reviewer P0-3）

新增 `runtime_adapter=clinical_table_batch` 至少改：

| 文件 | 改动 |
|---|---|
| `schemas/skills.py:32-42` | RuntimeAdapter Literal 追加 "clinical_table_batch" |
| `services/skill_service.py:55-65` | ALLOWED_RUNTIME_ADAPTERS 集合追加 |
| `services/skill_run_router_service.py:_resolve_runner_scope()` | clinical_table_batch → "case" 路由（保留 medical_strict 证据约束） |
| `services/review_service.py:_assert_review_types()` | whitelist 追加 "clinical_table_batch_review" |
| `graph/workflow.py:_build_graph()` | 新增 route_input_kind conditional edge + 新节点 |
| `graph/nodes/parse_table.py` | 新建 |
| `graph/nodes/extract_table_facts.py` | 新建 |
| `graph/nodes/synth_clinical_facts_for_table.py` | 新建 |
| `chart_platform/presets/facts_contracts/ppi_prescription_facts_v1/manifest.json` | 新建 |
| `chart_platform/presets/report_templates/ppi_table_batch_v1.json` | 新建 |
| `chart_platform/demo_skills/ppi_table_batch_v1.json` | 新建 |
| `services/bootstrap.py:611-615` | PLATFORM_DEMO_SKILL_FILES 追加 |
| `services/skill_normalizer/capability_catalog.py:_CATALOG` | 追加 ingest_table / parse_table / extract_table_facts entries |
| `services/skill_normalizer/registry.py:_REGISTRY_ENTRIES` | 追加 clinical_table_batch_review canonical entry |
| `services/skill_normalizer/product_registry.py` | 新建 + 录入 9 product |
| `frontend/src/lib/api.ts` | 新 endpoint 类型 |
| `frontend/src/app/(reviewer)/...` | 报告页支持 table_batch 视图 |

### 5.3 parse_table 节点

复用 `services/data_table_service.py:import_excel_as_table()`（事实矩阵 §15.1）解析 xlsx/csv 到 `skill_data_tables` 表。

V0 增强（在 parse_table 节点内或上游处理）：
- 合并单元格还原（向下 / 向右填充原值，保留 `unmerged_from_coord`）
- 中文列名 alias 映射（用户在创建 skill 时配置 column_mapping）
- 一行表头 + 跨行表头检测
- 空行过滤
- 多 sheet 选择策略（用户在创建时配置 sheet_strategy: first / by_signature / user_select）

### 5.4 extract_table_facts 节点

按 `patient_id / visit_id / prescription_id / hospitalization_id` 多键 fallback 分组。

输出形态符合 `ppi_prescription_facts_v1` preset。

每个 fact 必带 `source_row_idx + source_sheet_name + source_cell_coord`（用于 evidence anchor）。

### 5.5 ppi_prescription_facts_v1 preset（事实矩阵 §6.1 修正路径）

物理位置：`backend/app/chart_platform/presets/facts_contracts/ppi_prescription_facts_v1/manifest.json`

manifest.json 关键字段：

```json
{
  "preset_id": "ppi_prescription_facts_v1",
  "preset_name": "PPI 处方批量点评事实契约 V1",
  "preset_kind": "facts_contract",
  "applicable_runtime_adapter": "clinical_table_batch",
  "applicable_method_type": "clinical_table_batch_review",
  "required_facts": [
    "patient_id",
    "prescription_id",
    "medications.raw_name",
    "medications.normalized_name",
    "medications.dose_or_frequency_or_route_at_least_one"
  ],
  "optional_facts": [
    "patient_name", "age", "sex",
    "diagnoses",
    "medications.drug_class",
    "medications.duration", "medications.start_time", "medications.end_time",
    "special_population_flags"
  ],
  "derived_facts": [
    "ppi_medications", "pcab_medications", "co_medications",
    "prescription_original_text",
    "source_rows"
  ],
  "checklist_files": [],
  "evidence_anchor_keys": ["source_row_idx", "source_sheet_name", "source_cell_coord"]
}
```

### 5.6 prescription_review_engine V0

位置：`backend/app/skills_runtime/prescription_review_engine/`

PPI 五维（沿用 v1 §5.4 + reviewer P2-6 5 维度独立验收）：

| 维度 | deterministic | LLM | 金标集独立验收 |
|---|---|---|---|
| 适应证评估 | - | ✓（结合 diagnoses 上下文） | ✓ |
| 药物选择 | - | ✓（特殊人群 + 合并用药） | ✓ |
| 重复用药 | ✓（药物分类 + 处方组聚合） | - | ✓ |
| 用法用量 | ✓（数值范围比对） | - | ✓ |
| DDI | ✓（药物对查表） | ✓（解释生成） | ✓ |

### 5.7 DDI 数据 governance（reviewer P2-5）

V0 DDI yaml：`prescription_review_engine/data/ddi_core.yaml`

每条 DDI rule schema：

```yaml
rule_id: ddi_omeprazole_clopidogrel
version: 1
source: "中华医学会临床药学指南 2024"
source_doc_url: "..."
last_reviewed_at: 2026-05-08
last_reviewed_by: "platform_admin"
severity: high
drug_pair:
  - name_aliases: ["奥美拉唑", "艾司奥美拉唑", "Omeprazole", "Esomeprazole"]
    drug_class: "PPI"
  - name_aliases: ["氯吡格雷", "Clopidogrel"]
    drug_class: "antiplatelet"
mechanism: "PPI 抑制 CYP2C19，降低氯吡格雷活性代谢物生成"
clinical_action: "改用泮托拉唑或 H2RA"
kb_evidence_required: true
applicable_special_populations: []
```

V0 5 条规则（v0 §3.3 沿用）：
- omeprazole_clopidogrel
- ppi_warfarin
- ppi_digoxin
- ppi_acid_dependent_targeted_drugs
- ppi_critical_antiviral_antifungal

V0 不做：
- 三方 DDI 数据库接入（DrugBank / Lexicomp 授权问题）
- 跨多药 DDI 链
- 自动从 KB 抽取新 DDI

V0 不做项 → 单独 task 评估 DDI 数据源选型与授权（不在 v2 范围）。

### 5.8 V0 范围聚焦（reviewer P1-6 折中）

V0 必须做（不可降级）：
- xlsx + csv 双格式
- 单 sheet 与多 sheet（用户选 sheet 或自动按 header 检测）
- 一行表头与跨行表头
- **合并单元格还原**（向下 / 向右填充）
- 中文列名 alias 映射（用户配置 column_mapping）
- 空行过滤
- 患者多键分组 fallback
- 三元组 evidence anchor

V0 受控范围（**仍是真实医院 Excel，不是手控样本**）：
- **聚焦本院当前表格族**（首版只承诺识别用户医院的 PPI 处方明细表格式）
- 列映射可由用户在创建 skill 时配置（`column_mapping` 字段进 demo skill JSON 的 skill_config）
- 解析失败时给明确反馈（哪行 / 哪列 / 缺什么 / 怎么修）

V0 不做：
- 跨医院表格自动识别
- OCR 扫描表格还原（依赖 docling/MinerU）
- 跨工作簿引用
- 复杂公式求值

### 5.9 evidence 类型分层（reviewer P2-3）

每条 finding 必带 `evidence_kinds`：

| evidence_kind | 形态 | guardrail 要求 |
|---|---|---|
| kb_evidence | KB 段落引用（chunk_id + offset + text） | 至少 1 条非 insufficient_info finding |
| table_cell_evidence | 表格行 / 单元格（row_idx + sheet + col + raw_value） | 至少 1 条（替代旧 case_evidence） |
| reasoning_evidence | LLM 推理链（chain_of_thought） | 不能单独成立 |

guardrails 修订（不在 chart_qc 域，独立路径）：
- 非 insufficient_info finding 必须有 ≥1 条 kb_evidence + ≥1 条 table_cell_evidence
- 仅有 reasoning_evidence → status = blocked

### 5.10 隐私与审计（reviewer P2-4）

| 维度 | 要求 |
|---|---|
| 上传权限 | reviewer / admin 角色，audit log 记录 actor |
| 导出权限 | reviewer / admin，audit log 记录 actor + 导出文件哈希 |
| 数据保留 | xlsx 原文件默认 30 天后自动清理（可配置） |
| 审计日志 | upload / parse / run / export / replace 全留痕 |
| 患者脱敏 | UI 展示时 patient_id / patient_name 脱敏（保留首末字符） |
| 失败文件清理 | parse_table 失败的 xlsx 24h 自动清理（避免 storage 堆积） |

落点：`backend/app/services/audit_log_service.py`（如已存在则扩展，未确认是否存在——v2 Phase D.10 验证）

### 5.11 ppi_table_batch_v1 demo skill JSON

位置：`backend/app/chart_platform/demo_skills/ppi_table_batch_v1.json`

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
    "table_batch_options": {
      "sheet_strategy": "user_select",
      "column_mapping": {
        "patient_id": ["患者ID", "病人编号", "住院号"],
        "prescription_id": ["处方号", "医嘱编号"],
        "medications.raw_name": ["药品名称", "药名"],
        "medications.dose": ["剂量", "单次剂量"],
        "medications.frequency": ["频次", "频率"],
        "medications.route": ["给药途径", "用药途径"],
        "diagnoses": ["诊断", "出院诊断"]
      },
      "merged_cell_handling": "fill_down_then_right",
      "header_row_count": 1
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

注：bootstrap 写 DB 后，`column_mapping` 的默认值随 skill 一起，用户在 Studio 编辑时可改。

### 5.12 输出报告

每患者/处方：原始表格行 + 结构化 facts + 五维结果 + 不合理原因 + 改进建议 + 指南/KB 证据 + 信息不足项

总览：总处方数 + 5 维分别计数 + 高风险 DDI 列表 + 需人工复核列表

evidence anchor：每条非 information_insufficient finding 必须有 `source_row_idx + sheet_name + cell_coord`，UI 跳回原表格单元格。

## §6 UI 收束三步走（任务型首页前置 / reviewer P1-4）

按风险从高到低 + 收益依赖关系：

### 6.1 任务型首页（最先做，Phase B.1，1 周）

**为什么先做**：定下"病历审核 / 表格批量点评 / 通用提示词 / ..." 一级入口，i18n 和入口去重才有 anchor。

实现：
- `/skill-studio/page.tsx` 改造为读 `GET /api/v1/skill-platform/products` 渲染卡片
- 每张卡片：product_label_zh / short_description / accepted_file_types / 状态 badge / 创建按钮
- 状态 badge 来自 product_registry.support_status：
  - supported → 绿色"可用"
  - pilot → 黄色"试点"
  - planned → 灰色"未开放"
  - missing → 隐藏（admin 可见）
- planned 卡片可点击但提示"即将开放"，不进入实际创建流程
- 移动端 1 列堆叠 + hover/detail drawer

### 6.2 字段 i18n 清理（Phase B.2，1-2 天）

**何时做**：B.1 后做。因为 B.1 已经把"病历审核 / 表格批量点评"作为产品名定下来，B.2 把 method_type / capability_type / runtime_adapter 等英文 enum 翻为这些产品名。

排查清单：
- `general-tasks` MetricCard 中 "execution_profile 为 general_flexible" 文本
- `/skills/[skillId]/workspace` Badge 显示 `runtime_adapter` 原值
- `/skill-studio/chart` 筛选条件显示 `capability_type` 原值
- grep 全部 `frontend/src/app/` 找 `method_type / capability_type / runtime_adapter / execution_profile` 硬编码

落地：
- 新建 `frontend/src/lib/i18n/skill_concepts.ts`：集中定义所有 enum → 中文 label 映射，**source 来自 product_registry API**
- 用户面文本一律走该 module，不允许直接 print 字段值
- 技术详情走"调试视图"折叠面板，仅工程师角色可见

### 6.3 维护入口去重（Phase B.3，约 1 周）

每个 product 的 canonical_maintenance_url_template 在 product_registry 声明：

| product_id | canonical URL template |
|---|---|
| chart_qc_case_review | `/skills/{skill_id}/workspace` |
| clinical_table_batch_review | `/skills/{skill_id}/workspace` |
| medication_analysis_case_review | `/skills/{skill_id}/workspace` |
| insurance_appeal | `/skills/{skill_id}/workspace` |

非 canonical URL → 301 redirect 到 canonical（保留 deep link 可达）。前端所有"编辑/维护"按钮 link 到 `lookup_canonical_url(skill.method_type, skill.id)`。

`/skills/[skillId]/edit` 路由器（前端核对：已存在按 skill_category 智能转发）保留作为底层实现，但用户面不再暴露。

## §7 Skill Creator 编译器化

### 7.1 SkillCreationPlan 结构化决策协议（reviewer P1-3）

```python
@dataclass
class SkillCreationPlan:
    # 用户意图层
    intent: dict
        user_description: str
        input_assets: list[InputAsset]      # 上传的文件 + role + 推断 mime
        preferred_domain: Optional[str]
    
    # LLM 推荐层
    recommendation: dict
        product_id: str                     # 推荐 product
        demo_skill_template: str            # 推荐 demo skill
        method_type: str
        runtime_adapter: str
        facts_contract_preset: Optional[str]
        report_template_preset: Optional[str]
        required_tools: list[str]           # capability_catalog step ids
        kb_policy: dict                     # required / suggested kbs
        confidence: float                   # 0.0-1.0
        recommendation_reasons: list[str]
    
    # 不支持声明
    unsupported_segments: list[dict]
        # 用户描述中不能落地的部分（如"OCR 扫描表格"）
        user_intent: str
        reason: str
        support_status: Literal["planned", "missing", "out_of_scope"]
        suggested_alternative: Optional[str]
    
    # 用户确认问题
    confirmation_questions: list[dict]
        # 创建前需要用户回答的问题（如列映射、sheet 策略）
        question: str
        answer_type: Literal["yes_no", "single_choice", "multi_choice", "text"]
        choices: Optional[list]
        impact: str                         # 对 plan 的影响
        required: bool                      # 必答 vs 可选
    
    # 风险评估
    risk_level: Literal["low", "medium", "high"]
    risk_reasons: list[str]
    
    # 缺能力声明（fail-closed）
    missing_capabilities: list[str]
    fallback_plan: Optional[str]            # 缺能力时的降级路径
    
    # 元信息
    plan_schema_version: int = 1
    plan_id: str                            # uuid
    created_at: timestamp
    created_by: str
```

存储位：`skill_versions.authoring_bundle_json`（事实矩阵 §8）短期暂存。长期 v2 范围外可考虑 DDL 加 `skills.skill_creation_plan_json` 列。

### 7.2 流程

```
用户输入
  ↓
inspect_capabilities         # 查 product_registry + capability_catalog 状态
  ↓
resolve_skill_intent         # LLM 调用，输出 SkillCreationPlan
  ↓
validate_skill_plan          # fail-closed 校验 + 检查 plan 字段完整
  ↓
[展示推荐 + unsupported_segments + confirmation_questions + risk_level]
  ↓
用户回答 confirmation_questions / 改选 product
  ↓
create_skill_from_plan       # 拷 demo_skill 模板 → 替换业务字段 → 注册新 skill
```

### 7.3 demo_skill 模板拷贝机制（事实矩阵 §7 修正）

**事实约束**：demo_skills 是 bootstrap 写 DB 的真实 skill，不支持直接复制。

新建机制：
- `services/demo_skill_template_service.py`：从 demo_skills/<id>.json 文件读模板（不读 DB）
- `create_skill_from_plan()` 调用此 service → 拷模板 dict → 替换业务字段（skill_name / clinical_intent / kb_bindings 等）→ 调现有 `create_skill()` API

注：原 demo_skills/ 在 DB 的 platform_demo skill 不动，UI 只是隐藏（demo_skill: true 不出现在用户列表）。

### 7.4 fail-closed 规则

- `missing_capabilities` 非空 → 不允许 published runnable skill
- `confirmation_questions` 含 required=true 且未答 → blocked
- `risk_level == "high"` → 必须 admin 审核（不允许普通用户直接发布）
- LLM 推荐的 product_id 不在 product_registry → blocked + audit log
- feature_flag 关闭对应 product → blocked

### 7.5 复用现有 AI Create 入口

代码现状（前端核对）：`/skill-studio/ai-create/page.tsx` 已是 LLM 驱动创建工具，支持 4 种创建方式（蓝图 / 对话草稿 / 决策树 / 加权评分模板）。

v2 不重写 AI Create 页面，而是：
- AI Create 后端工具新增 `inspect_capabilities` / `resolve_skill_intent` / `validate_skill_plan` / `create_skill_from_plan`
- 流程在用户输入后多一步"推荐 product_id"
- 现有四种创建模板**作为 product_registry 的备选 entry**（不再独立于 product 体系）

### 7.6 验收（5 个真实需求描述）

1. "批量点评 PPI 处方，输入 Excel" → 推荐 `clinical_table_batch_review` + `ppi_table_batch_v1` 模板，confidence ≥ 0.85，confirmation 问 sheet/column_mapping
2. "做病历审核，找抗凝用药问题" → 推荐 `chart_qc_case_review`（如该 method_type 已 land）
3. "写一个总结助手" → 标 `unsupported_segments: prompt_tool 在 v2 范围外`，建议改写成 chart_qc 类
4. "把出院小结自动生成" → 推荐 `clinical_artifact_generator`，标 `support_status: planned`
5. "调用外部 OA 系统填表" → 推荐 `external_agent_tool`，标 `support_status: missing`

每条都看推荐 + 缺口提示是否准确（不要求每条都创建成功；missing 的应明确拒绝）。

## §8 验收策略（严禁手控样本 + 5 维独立）

### 8.1 PPI 表格批量点评 P0 验收

**金标集**（用户产品负责人自标 5-10 例 / 维，**不需要医生**）：

| 维度 | 金标量 | 标注内容 | 通过阈值（首版） |
|---|---|---|---|
| 适应证评估 | 5-10 例 | 合理 / 不合理 + 触发理由 + 证据要点 | ≥70% 准确率 |
| 药物选择 | 5-10 例 | 同上 | ≥70% |
| 重复用药 | 5-10 例 | 同上 | **≥85%**（deterministic 主导，应高） |
| 用法用量 | 5-10 例 | 同上 | **≥85%** |
| DDI | 5-10 例 | 命中规则 / 应漏未漏 | **≥85%** |

金标集存储：`tasks/golden-cases/ppi-table-batch-v1.json`（版本化，可回归）

**真实医院 Excel**（必须，至少 1 份，用户提供）：
- 文件位置：`storage/uploads/<file_id>.xlsx`
- 必须包含：合并单元格 / 多 sheet / 跨页表头 中**至少 2 项**
- 验收维度：
  - 行级结构化成功率 ≥ 80%
  - required 字段命中率 ≥ 80%
  - information_insufficient 滥用率 ≤ 30%

**首版阈值定后再调，但首轮跑之前必须先承诺方向**。

### 8.2 禁条款（强化 v1）

下列做法在 v2 任何 phase 视为伪通过，不接受：
- 工程师自造的简化 Excel（少于真实表 1/10 复杂度）跑通即报"完成"
- 跳过合并单元格 / 多 sheet 处理，仅在 single-sheet flat-table 上报"通过"
- 仅在 mock LLM 模式下跑，不验证真实 LLM 响应
- 金标集由写代码的人自己标注（必须由产品负责人或临床方标）
- 验收报告无量化数据
- **方向 A 的 v2 验收必须用真实医院 Excel + 5 维金标集——不接受"先用 csv 简化样本通过 V0 再上 xlsx" 这种分阶段降级**

### 8.3 v2 其他 phase 验收

- §6 UI：i18n grep 无英文外露 + 维护入口去重 redirect 自动化测试 + 任务型首页通过新建一个真实 skill 走完整流程
- §7 Creator：5 个真实描述（§7.6）跑 resolve_intent，全部推荐合理 + 缺口提示准确 + confidence 字段稳定
- §4 Product Capability Registry：所有 9 product 注册完整，UI / Creator / publish gate 三个消费点都从 registry 读

## §9 资产分类与处置（reviewer P2-2 含 replaced_by 存储）

### 9.1 分类规则

| 类别 | 条件 | 处置 | 当前已知实例 |
|---|---|---|---|
| A 保留 | runtime / 输入 / 输出 / 发布 一致 | 补 product_registry 录入 + i18n + canonical URL | chart_qc demo_skills 系列 |
| B 升级 | 业务合理但缺 preset / metadata | 原 skill 升级补字段 | medication_analysis / insurance_appeal 域待补 demo |
| C 重建 | 业务有价值但 product_id / runtime_adapter / facts_contract 选错 | 新建 canonical skill，旧标 replaced | **PPI 0508**（误选 chart_qc_case_review，重建为 clinical_table_batch_review） |
| D 归档 | demo / 空壳 / 不可运行 / 无业务价值 | 默认列表隐藏，保留审计 | 待审计 |

### 9.2 replaced_by 存储模型

DDL（expand-only，新增列）：

```sql
ALTER TABLE skills ADD COLUMN replaced_by_skill_id UUID NULL;
ALTER TABLE skills ADD COLUMN replaced_at TIMESTAMP NULL;
ALTER TABLE skills ADD COLUMN replacement_reason TEXT NULL;
CREATE INDEX idx_skills_replaced_by ON skills(replaced_by_skill_id) WHERE replaced_by_skill_id IS NOT NULL;
```

### 9.3 UI 行为

- 列表默认隐藏 `replaced_at IS NOT NULL` 的 skill（admin 模式可见）
- skill detail 页若被替换：显眼 banner "已被 ${new_skill_name} 替换" + 跳转链接
- 旧 skill_run 历史保留可查（不迁移）
- search / filter 不命中 replaced skill（默认）

### 9.4 PPI 0508 重建流程

1. 提取业务意图（用户原描述 + KB 绑定 + 已写过的规则文本）
2. 走 §7 Creator 重建为 `clinical_table_batch_review` skill（基于 `ppi_table_batch_v1` 模板）
3. 旧 PPI 0508 skill：
   ```sql
   UPDATE skills 
   SET replaced_by_skill_id = '<new_skill_id>',
       replaced_at = NOW(),
       replacement_reason = 'method_type 误选 chart_qc_case_review，重建为表格批量点评'
   WHERE skill_id = '<ppi_0508_id>';
   ```
4. 旧 skill_run 历史保留

## §10 Phase 排序（reviewer P2-1 拆细）

### Phase A：concept consolidation memo（1-2 天）

输出 1 页 memo 钉死：
- product_type = 用户面 + 能力声明（§4 Product Capability Registry）
- 不新建 skill_platform_registry/ 服务目录
- 不修改 chart_platform/ 除 demo_skills/ / presets/
- 与 chart-qc-v2 的边界声明（§3 拷贝）
- 方向 A 选定，不再考虑 B
- 处理 `pharma_education_case_review` 数据不一致（事实矩阵 §18）：删 whitelist 项 或 补 registry 项

### Phase B：UI 信息架构 & 入口（约 2.5 周）
- B.1 任务型首页（1 周，先做）
- B.2 字段 i18n（1-2 天）
- B.3 维护入口去重（1 周）

### Phase C：Product Capability Registry（约 1 周）
- C.1 schema 设计 + Python dataclass + bootstrap 注册函数（2 天）
- C.2 9 个 product entry 录入 + capability_catalog 同步追加表格 step 占位（2 天）
- C.3 `GET /api/v1/skill-platform/products` API + 前端 i18n 改用 registry（3 天）

### Phase D：表格批量点评（方向 A，约 5-6 周）
- D.1 RuntimeAdapter Literal + ALLOWED_RUNTIME_ADAPTERS 追加 clinical_table_batch（1 天）
- D.2 review_service whitelist + skill_run_router 路由（1 天）
- D.3 LangGraph route_input_kind 节点 + workflow 改造（3-4 天）
- D.4 parse_table 节点（含合并单元格还原 + 列映射）（1.5 周）
- D.5 extract_table_facts + synth_clinical_facts_for_table 节点（4-5 天）
- D.6 ppi_prescription_facts_v1 preset（manifest.json）（2 天）
- D.7 prescription_review_engine V0（五维 + DDI yaml + 版本化）（1 周）
- D.8 ppi_table_batch_v1 demo skill JSON + bootstrap 注册（1 天）
- D.9 报告模板 + evidence anchor + evidence kind 分层（4-5 天）
- D.10 隐私 / 审计 / 失败文件清理（3 天）
- D.11 真实 Excel + 5 维金标集 验收 + 修复迭代（5 天，可能延长）

### Phase E：Skill Creator 编译器化（约 3 周）
- E.1 SkillCreationPlan schema（2 天）
- E.2 resolve_skill_intent LLM 工具（4 天）
- E.3 validate_skill_plan fail-closed（3 天）
- E.4 demo_skill_template_service + create_skill_from_plan（4 天）
- E.5 AI Create 前端接入（5 天）
- E.6 5 个真实需求验收（2 天）

### Phase F：PPI 0508 资产审计与重建（约 1 周）
- F.1 提取业务意图（半天）
- F.2 走 E 创建为表格批量点评 skill（半天）
- F.3 真实 Excel + 5 维金标集 跑通（2 天）
- F.4 标 replaced_by + 列表隐藏（半天）
- F.5 全流程回归（1 天）

### Phase G（v2 范围外）

P1/P2 product_type 补全：prompt_tool / workflow_automation / external_agent_tool / clinical_artifact_generator —— 框架完成后单独立 task。

### 总估时

约 13-15 周（v1 8-9 周；v2 因为补全 reviewer 反馈、加 Product Registry 章节、5 维独立验收、隐私审计等增加）

### 并行可能

- B 和 C 可并行（B 前端 + C 后端 + i18n 在 C.3）
- B 完成 + C 完成后 D 启动
- D 必须完成后 E 启动（E 需要 D 的模板）
- E 必须完成后 F 启动（F 走 E 的创建流程）

## §11 Rollout & feature flags

```
FEATURE_PRODUCT_CAPABILITY_REGISTRY  # §4 Product Capability Registry
FEATURE_SKILL_STUDIO_TASK_HOME       # §6.1 任务型首页
FEATURE_PRODUCT_TYPE_I18N            # §6.2 字段中文化
FEATURE_SKILL_CANONICAL_MAINTENANCE  # §6.3 维护入口去重
FEATURE_CLINICAL_TABLE_BATCH         # §5 方向 A
FEATURE_SKILL_CREATOR_COMPILER       # §7 Creator 编译器化
```

回滚原则：
- 所有新入口 / 新 reasoning 节点 behind flag
- 旧路由保留 redirect，不删
- 不自动迁移旧 skill（C 类需用户主动重建）
- chart_platform/ 既有 3 demo + chart_qc 域代码不动
- 真实失败时关 flag 即回到 v1 行为

## §12 默认假设

- 方向 A 选定（事实矩阵 §19.1），不再考虑 B
- v2 不删除任何旧入口，只做 redirect 收敛
- v2 不自动修改任何旧 skill
- PPI 0508 走 §9 C 类流程，重建不修补
- 表格批量点评必须遵守证据约束 + 量化阈值，禁止简化（§8）
- structured_table_adapter = 复用 services/data_table_service.py（事实矩阵 §15）+ 新加合并单元格还原与列映射，**不新建 parsing/table_parser/**
- DDI 数据源 V0 用本地 yaml；扩展走独立 task
- 医学类 method_type 默认 evidence required，不做静默 fallback
- chart-qc-v2 持续推进与 v2 互不阻塞
- v2 不重命名 chart_platform/ 目录（避免大量 import 路径调整）
- table_ids 软隔离不在 v2 范围（方向 A 不依赖此）
- input_contract 不加 DDL 列，借用 authoring_bundle_json 暂存（事实矩阵 §17）

## §13 评审重点（给后续 reviewer）

请重点审查：

- §4 Product Capability Registry 的 dataclass schema 是否完整（是否漏字段）
- §4 与 capability_catalog 的职责分层是否会导致同步两套注册表的工程负担
- §5.1 route_input_kind 节点 vs parse_pdf 内分支，哪条路径更不破坏现有 chart_qc graph
- §5.2 触面清单是否漏写（特别是 frontend 类型 / 报告页路由）
- §5.3 V0 合并单元格还原算法是否会因医院表式样千差万别变成无底洞
- §5.7 DDI 5 条对 P0 验收够不够（金标集会不会大量出现 5 条之外的 DDI）
- §5.10 隐私 / 审计需要的现成基础设施是否存在（audit_log_service 是否真的存在）
- §6.1 任务型首页前置是否会和 chart-qc-v2 已下线的 chart studio 撞车
- §7.1 SkillCreationPlan 的 plan_schema_version 演进策略
- §7.3 demo_skill_template_service 与现有 bootstrap 的 demo_skill 加载是否会重叠
- §8.1 5 维度独立阈值（70/85/80/30）是否合理
- §9.2 replaced_by DDL expand-only 是否影响现有 skill 查询性能
- §10 Phase 估时是否低估"等真实 Excel 提供"
- §12 input_contract 暂存 authoring_bundle_json 是否会和 archetype 的 decision_tree / weighted_scoring 字段冲突
