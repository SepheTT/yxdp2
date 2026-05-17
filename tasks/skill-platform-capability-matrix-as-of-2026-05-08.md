# Skill 平台代码事实版能力矩阵（as of 2026-05-08）

> STATUS: frozen-as-authored-baseline for `tasks/skill-platform-unified-entry-resource-readiness-plan-2026-05-11.md` Phase -1.  
> frozen_at_date: 2026-05-12  
> content_sha256: `d5d228fccdab045134685ac7f8a9ef56830d8e297b2d1730d09cc9ee7d8b5228`  
> frozen_content_sha256_before_header: `d5d228fccdab045134685ac7f8a9ef56830d8e297b2d1730d09cc9ee7d8b5228`  
> verify: `sed '3,9d' tasks/skill-platform-capability-matrix-as-of-2026-05-08.md | shasum -a 256` should output `d5d228fccdab045134685ac7f8a9ef56830d8e297b2d1730d09cc9ee7d8b5228`.  
> frozen_policy: no content edits after this header; corrections and deltas must go to PR42b' delta audit.

> **用途**：v0 / v1 / reviewer 评审三轮反复争议的代码事实在此钉死，作为 v2 的 ground truth。
> **数据来源**：4 个并行 Explore agent 扫描 `backend/app/` 与 `frontend/src/`，每条事实带 file:line。
> **codex 二次核对**：2026-05-08 已应用。结果：8/11 节完全成立，3 节部分成立（§1 / §15 / §16），含 1 处关键新发现（§15 薄弱事实：table_ids 不是硬隔离）。被修正处用 **[codex 修正]** 标记。
> **不在范围**：未来设计、修订建议、改造方案。本文档只描述代码现状。
> **配套文档**：
> - `tasks/skill-platform-capability-ppi-creator-ui-plan-v0-2026-05-08.md`（原 plan）
> - `tasks/skill-platform-capability-ppi-creator-ui-plan-v1-2026-05-08.md`（v1 修订）
> - 第三方 reviewer 评审记录（在 chat 历史里）

## 阅读顺序

- §1-§4：枚举字段全集（method_type / review_type / runtime_adapter / execution_profile）
- §5-§8：能力 / 模板资产（capability_catalog / preset / demo_skills / authoring_bundle_json）
- §9-§12：LangGraph 运行链路（节点 / 分支 / reasoning_mode / capability_type 角色）
- §13-§17：API 契约 + 路由 + 表格输入 + publish gate + input_contract
- §18：数据不一致与已知问题
- §19：基于事实的"v2 plan 必须先回答的问题"

---

## §1 method_type 全集 **[codex 修正]**

`backend/app/services/skill_normalizer/registry.py` 的 `_REGISTRY_ENTRIES` 共 **12 个** MethodTypeRegistryEntry：
- **8 个 canonical**（`review_type == method_type`）—— 见下表
- **4 个 domain_variant**（`parent = medication_analysis_case_review`）：`stroke_medication_review` / `pneumonia_medication_review` / `ppi_medication_review` / `antibiotic_medication_review`（registry.py:120-197）

8 个 canonical 全部 `authoring_hint_allowed=True`，全部进入 `canonical_method_types()` 返回值。

| # | method_type | review_type | label | phase | hint | 行号 |
|---|---|---|---|---|---|---|
| 1 | chart_qc_case_review | chart_qc_case_review | 病历质控 | Phase 1 | ✓ | registry.py:84-100 |
| 2 | medication_analysis_case_review | medication_analysis_case_review | 用药点评 | Phase 1 | ✓ | registry.py:101-119 |
| 3 | followup_plan | followup_plan | 随访计划 | Phase 5 | ✓ | registry.py:198-215 |
| 4 | personalized_medication_plan | personalized_medication_plan | 个体化用药方案 | - | ✓ | registry.py:216-228 |
| 5 | insurance_audit | insurance_audit | 医保审核 | - | ✓ | registry.py:229-241 |
| 6 | insurance_appeal | insurance_appeal | 医保申诉 | Phase 6 | ✓ | registry.py:242-260 |
| 7 | clinical_pathway_review | clinical_pathway_review | 临床路径审查 | - | ✓ | registry.py:261-273 |
| 8 | custom_clinical_method | custom_clinical_method | 自定义临床方法 | - | ✓ | registry.py:274-287 |

**关键事实**：
- v0 / v1 都只关注了 chart_qc / medication_analysis 两类——**实际 registry 共 12 entry（8 canonical + 4 domain_variant）**。
- followup_plan / insurance_appeal / insurance_audit / clinical_pathway_review / custom_clinical_method 在 registry **存在**但缺 demo skill 和 review_service whitelist（详见 §2、§7）。
- frontend 未找到独立 i18n JSON；中文 label 集中在 `registry.py` 的 `MethodTypeRegistryEntry.method_type_label` 字段。
- **[codex 修正]** 之前 agent 误标 personalized_medication_plan 的 `authoring_hint_allowed=False`，实际为 `True`（registry.py:216-228）。

---

## §2 review_type 全集

`review_service.py:1157-1166` 的 `_assert_review_types()` whitelist：

```python
valid: set[str] = {
    "stroke_medication_review",         # domain_variant of medication_analysis_case_review
    "pneumonia_medication_review",      # domain_variant
    "ppi_medication_review",            # domain_variant
    "antibiotic_medication_review",     # domain_variant
    "medication_analysis_case_review",  # canonical
    "pharma_education_case_review",     # ⚠️ 不在 registry（数据不一致）
    "chart_qc_case_review",             # canonical
}
```

| review_type | parent method_type | 性质 | 在 registry | publish_gate |
|---|---|---|---|---|
| chart_qc_case_review | chart_qc_case_review | canonical | ✓ | existing_gate |
| medication_analysis_case_review | medication_analysis_case_review | canonical | ✓ | after_dryrun |
| stroke_medication_review | medication_analysis_case_review | domain_variant | ✓ (registry.py:120-140) | after_dryrun |
| pneumonia_medication_review | medication_analysis_case_review | domain_variant | ✓ (141-159) | after_dryrun |
| ppi_medication_review | medication_analysis_case_review | domain_variant | ✓ (160-178) | after_dryrun |
| antibiotic_medication_review | medication_analysis_case_review | domain_variant | ✓ (179-197) | after_dryrun |
| pharma_education_case_review | ❌ 不存在 | **数据不一致** | ✗ | - |

**关键事实**：
- ⚠️ **数据不一致 #1**：`pharma_education_case_review` 在白名单但 registry 找不到。
- ⚠️ **白名单缺漏**：followup_plan、insurance_appeal、insurance_audit、clinical_pathway_review、custom_clinical_method 等 5 个 canonical method_type **不在白名单**——意味着 review_service 拒绝它们作为 review_type。
- 新增 review_type 的全链路改动：`_assert_review_types()` whitelist + `skills.applicable_review_type` 字段 + 至少一个 `is_published=1` 的 skill_version + 可能的 catalog 注册。

---

## §3 runtime_adapter 全集

`backend/app/schemas/skills.py:32-42` 的 Literal：

```python
RuntimeAdapter = Literal[
    "prompt",          # 通用 prompt 类（默认）
    "tool_runtime",    # 工具链
    "deep_agent",      # 深度 agent
    "workflow",        # workflow 类
    "clinical_case",   # 临床方法（chart_qc / medication_review）
    "clinical_event",  # 事件型临床
    "consult",         # 未使用
    "research",        # 未使用
    "compliance",      # 未使用
]
```

数据库 `skill_versions.runtime_adapter` 是 `String` 类型，**无枚举约束**（`database_pg.py:352`）。
应用层校验：`skill_service.py:55-65` 的 `ALLOWED_RUNTIME_ADAPTERS` 集合。

`skill_service.py:139-154` 的 `_normalize_runtime_adapter()` 默认值规则：
1. 显式传值优先
2. `runtime_mode="workflow"` → "workflow"
3. `runtime_mode="deep_agent"` → "deep_agent"
4. `execution_profile="medical_strict"` → "clinical_case"
5. 否则 → "prompt"

**关键事实**：
- 当前实际使用的只有 5 个值（clinical_case / clinical_event / prompt / workflow / deep_agent），4 个保留未用（tool_runtime / consult / research / compliance）。
- v1 提议的"新增 `runtime_adapter=clinical_table_batch`"是**追加 enum 值**，不是动既有体系。

---

## §4 execution_profile 全集

`backend/app/schemas/skills.py:8`：

```python
ExecutionProfile = Literal["medical_strict", "general_flexible"]
```

| 值 | 默认 runtime_adapter | engine | 验证规则 | 默认 runner_scope |
|---|---|---|---|---|
| medical_strict | clinical_case | "medical" | ≥3 rules（domain ≥5-8） | case |
| general_flexible | prompt | "general" | 允许空规则（如标 general_skill） | general |

`profile_router.py:12-26`：medical_strict → "medical" 引擎；`profile_router.py:45-48`：general_flexible → "general"。
`skill_run_router_service.py:147-148`：execution_profile=="medical_strict" 默认强制 case scope。

---

## §5 capability_catalog 全部 entry

`capability_catalog.py:65-256` 的 `_CATALOG` 元组（约 23 条 `_entry()`）：

| capability_id | uses_llm | applicable_method_types | 角色 |
|---|---|---|---|
| parse_pdf | ✗ | 全 4 case_review 类 | PDF 解析 |
| chunk_documents | ✗ | 全 4 类 | 分块 |
| build_document_sections | ✗ | 全 4 类 | 章节切分 |
| extract_patient_facts | **✓** | 全 4 类 | 患者事实 |
| extract_clinical_facts_v1 | ✗ | 全 4 类 | 事实正规化 |
| extract_chart_sections | ✗ | chart_qc only | QC 专用 |
| populate_chart_assets | ✗ | chart_qc only | QC 上下文 |
| load_skill_version | ✗ | 全 4 类 | skill 加载 |
| build_extension_facts | ✗ | 全 4 类 | 扩展事实 |
| derive_skill_views | ✗ | 全 4 类 | 视图生成 |
| pre_retrieve_kb | ✗ | 全 4 类 | KB 范围 |
| run_reasoning_units | **✓** | 全 4 类 | 平台 LLM |
| retrieve_evidence | ✗ | 全 4 类 | 证据检索 |
| bind_evidence | ✗ | 全 4 类 | 证据绑定（**publish gate 用**） |
| catalog_evaluate | ✗ | 全 4 类 | 结果归类 |
| generate_report | ✗ | 全 4 类 | 报告生成（**publish gate 用**） |
| build_report_inputs | ✗ | chart_qc only | QC 报告输入 |
| compile_chart_qc_report | ✗ | chart_qc only | QC 报告编译 |
| project_compiler_shadow | ✗ | chart_qc only | QC 投影 |
| persist_finding | ✗ | 全 4 类 | 持久化（**publish gate 用**） |
| persist_artifact | ✗ | insurance_appeal only | 申诉文档 |
| audit_persist | ✗ | 全 4 类 | 审计 |
| finalize_run | ✗ | 全 4 类 | 收尾 |

`_CASE_REVIEW_METHOD_TYPES`（capability_catalog.py:48）= 默认集，含 4 类 case review。

**关键事实**：
- catalog 是**硬编码 Python tuple**，不是数据驱动。
- 每条 capability 是 **graph step 级别**（不是 product 级别）。
- 当前条目**全部围绕 case review pipeline 组织**，没有 prompt_tool / table_batch / workflow_automation 类。
- 扩展非 case review product 需要硬编码新 capability 条目 + 可能的 `pipeline_contracts.py` 注册。

---

## §6 preset 注册表实物清单

### §6.1 facts_contract_preset（共 4 个）

| preset_id | 物理位置 | required_facts/groups | checklist_files |
|---|---|---|---|
| chart_qc_inpatient_v1 | `chart_platform/presets/facts_contracts/chart_qc_inpatient_v1/manifest.json:1-105` | 5 项 | 8 |
| chart_qc_inpatient_v2 | `.../chart_qc_inpatient_v2/manifest.json:1-26` | 5 fact_groups | 0 |
| generic_clinical_facts_contract_v1 | `.../generic_clinical_facts_contract_v1/manifest.json:1-55` | 6 项 | 0 |
| shandong_chart_qc_v1 | `.../shandong_chart_qc_v1/manifest.json:1-228` | 5 项 | 27 |

加载器：`skill_authoring_service.py:52-88` 的 `load_facts_contract_preset(preset_id)`。读 manifest.json，再加载 checklist_files。

### §6.2 section_schema_preset（2 个）

| schema_id | 物理位置 |
|---|---|
| inpatient_cn_base_v1 | `chart_platform/presets/sections/inpatient_cn_base_v1.json` |
| shandong_inpatient_cn_v1 | `chart_platform/presets/sections/shandong_inpatient_cn_v1.json` |

加载器：`document_section_service.py:15-21` 的 `load_section_preset(preset_id)`。

### §6.3 report_template_preset（5 个）

| template_id | 物理位置 |
|---|---|
| chart_qc_inpatient_v1 | `chart_platform/presets/report_templates/chart_qc_inpatient_v1.json` |
| medication_analysis_case_review_v1 | `.../medication_analysis_case_review_v1.json` |
| shandong_chart_qc_v1 | `.../shandong_chart_qc_v1.json` |
| followup_plan_v1 | `.../followup_plan_v1.json` |
| insurance_appeal_v1 | `.../insurance_appeal_v1.json` |

加载器：`skill_authoring_service.py:91-92`，单 JSON 直接 load。

**关键事实**：
- v1 §5.3 写"位置：`backend/app/chart_platform/facts_contracts/ppi_prescription_facts_v1.py`" **错**。
- 正确：`backend/app/chart_platform/presets/facts_contracts/<preset_id>/manifest.json` + 配套 checklist files。
- 新增 preset **不需要 DDL 或 Python 代码**，只需创建目录 + manifest.json。
- followup_plan / insurance_appeal 已有 report_template，但缺 demo skill——半成品状态。

---

## §7 demo_skills/ 3 JSON 字段拆解

3 份 JSON 都按 chart_qc_case_review 组织（applicable_review_type=chart_qc_case_review，capability_type=chart_qc，skill_scope=case，execution_profile=medical_strict）。

### chart_qc_platform_v2.json（L1-105）
- 产品定义：applicable_review_type, capability_type, *_preset 引用
- 模板资产：clinical_intent / logic_notes
- 规则：4 条（platform_chart_qc_structure / allergy / diagnosis / signature）
- UI 元数据：display_name, badges, empty_state_hint
- 运行契约：needs_case=true, supports_case_upload=true, needs_kb_selector=true

### ppi_analysis_v1.json（L1-114）
- enabled_extensions: gastro_facts_v1
- 规则：4 条（ppi_indication_check / duration_review / drug_interaction / step_down_plan）
- needs_rule_selector=false

### neurology_med_risk_v1.json（L1-112）
- enabled_extensions: neurology_facts_v1
- 规则：4 条（dual_antiplatelet / statin_intensification / swallow_safety / stress_ulcer）

**关键事实（颠覆 v1 §2.3 假设）**：
- demo_skills **不是模板拷贝源**——是 `bootstrap.py:611-615` 启动时直接写入 `skills` + `skill_versions` 表的真实可运行 skill（标 `release_note: "platform_demo"`）。
- bootstrap 引入：`PLATFORM_DEMO_SKILL_FILES` → `bootstrap.py:1239-1244` 调 `_ensure_platform_demo_skill()`。
- 如果想做"用户描述需求 → Creator 拷模板"功能，**必须新建机制**——demo_skills 不直接支持复制。

---

## §8 authoring_bundle_json 字段

`skill_versions.authoring_bundle_json` 列：

- DDL：`database_pg.py:354` `Column("authoring_bundle_json", Text)`，可为 NULL
- 写入方：`api/v1/skills.py` 的 `_create_decision_tree_skill_version()` / `_create_weighted_scoring_skill_version()` 通过 `dumps_json(authoring_bundle)` 写入
- 读取方：`api/v1/skills.py` 的 `_authoring_bundle_from_row()` + `_archetype_from_authoring_row()`；`graph/nodes/load_skill_version.py` 也读

承载内容（实测两类 archetype）：
- decision_tree：archetype + criteria[] + actions[]
- weighted_scoring：archetype + value_sources + indicators + rules + normalization

**关键事实**：
- demo_skills bootstrap 不写此字段——只在 skill-builder 编辑后才填充。
- 适合作为 v2 SkillCreationPlan 的存储位（v0 §5.3 / v1 §7.2 沿用方向正确）。

---

## §9 LangGraph 完整节点列表

`backend/app/graph/workflow.py` 的 `_build_graph()` 共 27 个节点：

```
START
  ↓
ingest_case
  ↓ [_check_ingest_blocked]
  ├── blocked → blocked_ingest → finalize → END
  └── continue ↓
parse_pdf
  ↓
chunk_and_index
  ↓
extract_patient_facts
  ↓
extract_clinical_facts_v1
  ↓ [_check_structured_facts_blocked]
  ├── blocked → blocked_structured_facts → finalize → END
  └── continue ↓
load_skill_version
  ↓ [_check_skills_blocked]
  ├── blocked → blocked_skills → finalize → END
  ├── compiler_mismatch → blocked_compiler_mismatch → finalize → END
  └── continue ↓
build_document_sections
  ↓
populate_chart_assets
  ↓
build_extension_facts
  ↓
derive_skill_views
  ↓ [_select_skill_path]
  ├── artifact → generate_artifact_from_blueprint → finalize → END
  ├── platform_then_rules → run_reasoning_units → run_skill_reasoning ↓
  └── rules_only → run_skill_reasoning ↓
retrieve_evidence
  ↓ [_check_kb_blocked]
  ├── blocked → blocked_kb → finalize → END
  └── continue ↓
bind_evidence
  ↓
assess_findings_with_llm
  ↓
postprocess_findings
  ↓
evaluate_catalog_shadow
  ↓
aggregate_findings
  ↓
generate_report
  ↓
build_report_inputs
  ↓
compile_chart_qc_report
  ↓
project_compiler_shadow
  ↓
finalize → END
```

节点函数位置：`backend/app/graph/nodes/*.py`。

---

## §10 5 个分支决策点详解

| # | 决策函数 | 行号 | 依据字段 | 分支结果 | 早期终止 |
|---|---|---|---|---|---|
| 1 | _check_ingest_blocked | workflow.py:71-74 | flags.blocked | blocked / continue | ✓ |
| 2 | _check_structured_facts_blocked | workflow.py:92-95 | flags.blocked | blocked / continue | ✓ |
| 3 | _check_skills_blocked | workflow.py:84-89 | flags.blocked + facts_contract_id vs CHART_QC_V2_CONTRACT_ID | blocked / compiler_mismatch / continue | ✓ |
| 4 | **_select_skill_path** | workflow.py:98-121 | reasoning_mode + output_object_types + selected_skill_ids | artifact / platform_then_rules / rules_only | ✗ |
| 5 | _check_kb_blocked | workflow.py:166-169 | flags.blocked | blocked / continue | ✓ |

**关键事实（v1 严重误读处）**：
- `_select_skill_path` 在 `derive_skill_views` 之后调用，**在 parse_pdf 之后很多步**。
- 三个分支结果都是"如何运行规则推理"，**不影响入口解析**。
- 新增 `reasoning_mode = batch_table` 仅能影响"用什么 reasoning 节点"，**不能让 parse_pdf 变成 parse_table**。

---

## §11 reasoning_mode 完整生命周期

**位置**：嵌套在 `state["skill_meta_bundle"][review_type]["reasoning_mode"]`，不是 GraphState 顶层字段。

**当前可能值**：

| 值 | 含义 | _select_skill_path 结果 |
|---|---|---|
| artifact_only | 仅生成工件 | "artifact" |
| platform_prompt | 平台 LLM units | "platform_then_rules" |
| rule_based | 默认规则 LLM | "rules_only" |

**写入点**（唯一）：`load_skill_version.py:881-926`
- archetype 工件 → artifact_only（L882）
- 有 reasoning_schema → platform_prompt（L894）
- 工件输出（review_artifact） → artifact_only（L913）
- actionable rules > 0 → rule_based（L919）
- 否则 override → rule_based（L926）

**读取点**：
- `workflow.py: _select_skill_path:114-119`
- `run_skill_reasoning.py:499`：过滤 reasoning_mode != "platform_prompt" 的 review_type
- `run_reasoning_units.py`：反向过滤

**新增 batch_table 影响（如果走这条路）**：
1. `load_skill_version.py:880-926` 添加新 elif 分支
2. `workflow.py: _select_skill_path` 添加 batch_table 返回值
3. `workflow.py: _build_graph` 添加 conditional_edges 分支 + 可能新节点
4. `run_skill_reasoning.py:496-502` 更新过滤
5. `run_reasoning_units.py` 类似过滤

**重要约束**：reasoning_mode 在 `derive_skill_views` 之后才生效，**晚于 parse_pdf**——不能用它做 parse 路由。

---

## §12 runtime_adapter / capability_type 在 workflow 中的角色

### §12.1 runtime_adapter
- workflow.py 中 **0 次** 直接引用 runtime_adapter
- 是 **metadata 字段**，不参与 graph 分支决策
- 实际路由在 `skill_run_router_service.py`（**graph 之前**）

### §12.2 capability_type
- `qc_runtime/capability.py:6-11` 的 `is_chart_qc_skill()` 函数
- 调用点 ~8 次：load_skill_version、generate_artifact_from_blueprint、_persist_findings 等
- 仅作为 metadata / 下游上下文标记，**不参与 add_conditional_edges 决策**

### §12.3 CHART_QC_COMPILER_RUNTIME_MODES
- workflow.py:55 定义 `{"new_shadow", "new_primary"}`
- 仅用于 `_compiler_facts_contract_mismatch()`：检查 `chart_qc_compiler` setting 是否支持 v2 facts contract

**关键事实**：v1 误以为 runtime_adapter 影响 graph 分支——实际它只在 graph **之前** 的 router 阶段消费。

---

## §13 skill_runs / reviews API 契约

### §13.1 skill_runs.py 主要端点（13+）

| 端点 | 方法 | 行号 | 作用 | scope |
|---|---|---|---|---|
| /skill-runs | POST | 120 | 创建（同步/流式） | 自动路由 |
| /skill-runs | GET | 161 | 列表（review_type 过滤） | 两者 |
| /skill-runs/{run_id} | GET | 193 | 详情 | 两者 |
| /skill-runs/{run_id}/events | GET | 213 | 事件流 | 两者 |
| /skill-runs/{run_id}/cancel | POST | 235 | 取消 | case only |
| /skill-runs/{run_id}/approve | POST | 640 | 批准 | case |
| /skill-runs/{run_id}/retry | POST | 660 | 重跑 | case |
| /skill-runs/{run_id}/visibility | PATCH | 708 | 可见性 | case |
| /skill-runs/{run_id}/export | GET | 618 | 导出 markdown | case |
| /skill-runs/{run_id}/case-detail | GET | 432 | case 结构化详情 | case |
| /skill-runs/{run_id}/case-skill-runs | GET | 452 | 技能运行列表 | case |
| /skill-runs/{run_id}/case-processing/* | GET | 255+ | case 视图 | case |

### §13.2 SkillRunCreateRequest 完整 schema

```python
class SkillRunCreateRequest(BaseModel):
    skill_id: str
    skill_ids: list[str] = []
    case_id: Optional[str] = None
    input_files: list[str] = []                  # case 专用文件 ID
    general_input: dict[str, Any] = {}           # general 通用输入
    input_text: Optional[str] = None
    kb_scope: SkillRunKbScope                   # collection_ids, doc_ids
    rule_scope: SkillRunRuleScope               # collection_ids, rule_ids
    data_source_scope: SkillRunDataSourceScope  # ⭐ table_ids（重要）
    runtime_options: SkillRunRuntimeOptions
```

### §13.3 reviews.py 已 deprecate

`POST /reviews`（L112-130）和 `GET /reviews/{run_id}/progress`（L139-150）已 410 Gone，迁移到 `/skill-runs`。

---

## §14 skill_run_router 完整路由表

`skill_run_router_service.py:_resolve_runner_scope()` 4 层优先级决策：

```
层 1：runtime_adapter（最高优先级）
  CLINICAL_EVENT_RUNTIME_ADAPTER  → "general"     L139
  CLINICAL_CASE_RUNTIME_ADAPTER   → "case"        L141-142
  prompt / workflow / deep_agent  → "general"     L143-144

层 2：domain_engine
  "clinical"      → "case"
  "general"       → "general"

层 3：execution_profile
  general_flexible → "general"   L145-146
  medical_strict   → "case"      L147-148

层 4：skill_scope（默认 fallback）
```

| scope | 走哪 | worker | 表 |
|---|---|---|---|
| case | LangGraph workflow（27 节点） | case-runner | review_runs |
| general | 轻量 ThreadPoolExecutor | general-task-executor（4 workers） | general_runs |

特殊 gate：`_assert_chart_qc_case_scope()` (L157)——chart_qc skill 必须 case scope，否则 422。

**关键事实**：
- `clinical_event` runtime_adapter → general scope（不是 case）。
- general scope **现在就支持 data_source_scope.table_ids**，跑 SQL 表查询。

---

## §15 表格/Excel 输入：data_source 已存在（**v1 最大盲点**）

### §15.1 全链路代码点

| 层 | 位置 | 作用 |
|---|---|---|
| 解析 | `services/data_table_service.py` | CSV / 多 sheet XLSX → PG 动态表 |
| API | `library.py: list_skill_data_tables_api()` | GET /api/v1/skills/{skill_id}/data-tables |
| 路由 | `SkillRunDataSourceScope.table_ids` | POST /skill-runs 时传 table_ids |
| 加载 | `load_skill_version.py + run_skill_reasoning.py` | state["resolved_data_sources_bundle"] |
| 资源 | `case_runner_resource_service.py:_resolve_data_sources()` | 匹配 table_ids |

### §15.2 skill_data_tables 表结构

```sql
CREATE TABLE skill_data_tables (
    table_id UUID PRIMARY KEY,
    skill_id VARCHAR,
    source_file_id VARCHAR,           -- 上传的 XLSX/CSV 文件 ID
    pg_table_name VARCHAR,            -- 动态表名
    original_name VARCHAR,
    sheet_name VARCHAR NULL,          -- ⭐ 多 sheet 已支持
    column_names JSON,
    row_count INT,
    enabled BOOLEAN,
    owner_user_id VARCHAR,
    created_at TIMESTAMP,
    updated_at TIMESTAMP
);
```

### §15.3 skill_config.run_contract.needs_data_source

demo_skills/*.json 里已存在该字段，标记技能是否需要数据源。chart_qc 类设 false，PPI 表格批量类应设 true。

**关键事实（重大发现）**：
- v1 §5.2 提议新建 `backend/app/parsing/table_parser/` 写 structured_table_adapter——**多余**。
- `services/data_table_service.py` 已实现"CSV / 多 sheet XLSX → PG 动态表"（`import_excel_as_table()` 遍历 `workbook.worksheets` 写 `skill_data_tables`，见 `data_table_service.py:186-242` + `database_pg.py:1588-1605`）。
- 表格批量点评的"原料解析"层**已经存在**，v1 没有意识到。
- 真正缺的是：**合并单元格还原 / 中文列名 alias / 患者级分组**这些**业务复杂性增强**，不是从 0 写 parser。

**⚠️ 薄弱事实 [codex 修正]**：general 路径的 `table_ids` **不是硬隔离**——`SkillRunDataSourceScope.table_ids` 只过滤"工具描述里的表"，实际 SQL 执行 `query_data_table(conn, skill_id, sql)` **没传 selected ids**，按 `skill_id + enabled=true` 给 skill 名下所有表授权（`general_task_service.py:2234-2239,2266-2268` + `data_table_service.py:313-319`）。

**v2 不能依赖 `table_ids` 作为隔离边界**。如走方向 B（general scope，§19.1），必须先修这个软隔离，否则用户选 5 张表跑 PPI 点评，SQL 实际可扫描 skill 下所有 enabled 表。

---

## §16 publish gate / catalog signoff

`backend/app/services/skill_normalizer/publish_gate.py:382+` 的 `validate_skill_publish()`。

chart_qc 专用：`_validate_chart_qc_compatibility()` (L281+)
- 校验 catalog YAML 的 `production_status == "published"` AND `clinical_signoff in {"signed", "approved"}`
- legacy bypass：`legacy_chart_qc_publish_allowlist.yaml` (L311+)

catalog 元信息：`chart_qc_catalog_library.py:56+` 的 `load_catalog_metadata()`

**关键字段**：

| 字段 | 来源 | 含义 |
|---|---|---|
| catalog_id | YAML | catalog 标识 |
| catalog_version | YAML | 版本 |
| production_status | YAML | "published" / null |
| clinical_signoff | YAML | "signed" / "approved" / null |
| catalog_hash | `compute_catalog_hash()` (L36) | 哈希 |

**clinical_table_batch_review 复用评估（⚠️ 推断，非代码事实 [codex 修正]）**：
- 推断 ✓ catalog hash 计算可复用
- 推断 ✓ 元信息加载可复用
- 推断 ✓ 签署校验框架可复用
- 推断 ✗ `_validate_chart_qc_v2_consistency_gate()` (L206) 是 chart_qc 专用——需新建 `_validate_clinical_table_consistency_gate()`

**注**：代码库无 `clinical_table` 命中。复用边界**必须在 v2 设计阶段实际验证**，不能直接当事实使用。

---

## §17 input_contract / output_contract 现状

**搜索结果：均不是 skill-level 字段**。

| 概念 | 现状 | 位置 |
|---|---|---|
| input_contract | 不存在（skill-level） | - |
| 替代：input_schema_json | 存在 | skill_versions 列 |
| output_contract | 仅 graph node 粒度 | `load_skill_version.py:399`（artifact 流） |
| 替代：facts_contract_json | 存在 | skill_versions 列 |
| 替代：reasoning_schema_json | 存在 | skill_versions 列 |

**关键事实**：
- 当前没有声明"输入文件类型"的标准 schema 位置。
- v1 §7.2 SkillPlan 含 `input_kind: ["xlsx", "csv"]`——没有现成存储位。
- 新增 input_contract 至少需要：DDL 加列 + Pydantic 模型 + 写入/读取方。
- 折中方案：用 `authoring_bundle_json`（§8）暂存，避免 V0 加 DB 列。

---

## §18 数据不一致与已知问题

| 等级 | 问题 | 位置 | 影响 |
|---|---|---|---|
| 🔴 | pharma_education_case_review 在 review_service 白名单但不在 registry | review_service.py:1165 vs registry.py | review 通过白名单但后续 method_type 查找失败 |
| 🟡 | 5 个 canonical method_type 不在 review_service 白名单 | review_service.py:1157-1166 | followup_plan / insurance_appeal 等 review 拒绝创建 |
| 🟡 | runtime_adapter 数据库无枚举约束 | database_pg.py:352 | 应用层 ALLOWED_RUNTIME_ADAPTERS 不强制 |
| 🟡 | demo_skills 仅 chart_qc_case_review 三份 | demo_skills/*.json | medication_analysis / followup_plan / insurance_appeal 等无 demo |
| 🟢 | pre_retrieve_kb 节点存在但未挂入 workflow | nodes/pre_retrieve_kb.py vs workflow.py | 代码可见但实际 graph 没有这步 |
| 🟢 | general scope 不支持 cancel | skill_runs.py L1130 | 返回 409 |

---

## §19 给 v2 plan 的事实总结

基于 §1-§18，v2 必须先回答以下事实驱动问题：

### 19.1 表格批量点评的"运行链路"（**v1 最大误判**）

**事实**：
- §14：`runtime_adapter=clinical_event` 直接路由到 general scope
- §15：general scope 已支持 `SkillRunDataSourceScope.table_ids`
- §15：`services/data_table_service.py` 已实现 CSV / 多 sheet XLSX → PG 动态表

**这意味着**：表格批量点评**可能根本不需要新 reasoning_mode 或新 graph 路径**。两种可行方向：

**方向 A**：新增 `runtime_adapter = clinical_table_batch`（10 个 enum 第 10 个）
- 在 `_resolve_runner_scope()` 中分配 case scope（保留 medical_strict 证据约束 + LangGraph 27 节点）
- 复用 `data_source_scope.table_ids` 输入
- 在 `parse_pdf` 节点内或新增 `ingest_table` 节点按 `runtime_adapter` 字段分支
- **优点**：保留 evidence binding / 5 blocked 节点保护 / publish gate 框架
- **代价**：需要把 parse_pdf 改成支持表格输入或新加节点

**方向 B**：用 `runtime_adapter = clinical_event` + general scope
- 完全走 general 路径（轻量 ThreadPoolExecutor）
- 现成 data_source_scope.table_ids 输入
- **优点**：现有路径，工程量最小
- **代价**：失去 LangGraph blocked 保护、evidence binding、publish gate；general scope 不支持 cancel；**⚠️ table_ids 不是硬隔离 [codex 修正]**（见 §15 薄弱事实）——SQL 实际按 skill_id 授权所有 enabled 表，必须先修软隔离再走方向 B

**v2 必须做这个决策**（v1 没做）。

### 19.2 facts contract 的真实落点

`backend/app/chart_platform/presets/facts_contracts/<preset_id>/manifest.json` + checklist files。新增 ppi_prescription_facts_v1 不需要 DDL 或 Python。v1 §5.3 路径（`.py`）错。

### 19.3 publish gate 复用范围

chart_qc 专用 `_validate_chart_qc_compatibility()` 不能直接复用，但 catalog hash + signoff 框架可复用。需新建 `_validate_clinical_table_consistency_gate()`。

### 19.4 review_type 全链路触面

新增 `clinical_table_batch_review` 至少改：
- `_assert_review_types()` whitelist
- `applicable_review_type` 索引
- 至少一个 `is_published=1` 的 skill_version
- `_resolve_runner_scope()` 路由（如走 case 而非 general）
- 可能的 catalog 注册

### 19.5 数据不一致先修

`pharma_education_case_review` 悬空——v2 在 Phase A memo 中处置（删 whitelist 项 或 补 registry 项）。

### 19.6 demo_skills 不是模板拷贝源

bootstrap 直接写入 DB。如果想"用户描述需求 → Creator 拷模板"，**需要新建模板拷贝机制**，不能直接用 demo_skills。这反驳 v1 §2.3 的核心假设。

### 19.7 input_contract 需要新建 schema 或暂存 authoring_bundle_json

SkillPlan 的 input_kind 必须新建存储位。短期可塞 `authoring_bundle_json`，长期可能要加 `skills.input_contract_json` 列。

### 19.8 5 个 method_type 待补完整链路

followup_plan / insurance_audit / clinical_pathway_review / custom_clinical_method / personalized_medication_plan 在 registry 中但缺 review_service whitelist + demo skill。v2 的 product registry 设计要明确"半成品"状态如何 surfacing 给用户。

### 19.9 capability_catalog 扩展成本

catalog 是 23 条硬编码 tuple，每条 applicable_method_types 也硬编码。扩展到 prompt_tool / table_batch 需要：
- 新增常量 `_PROMPT_TOOL` / `_TABLE_BATCH`
- 在 `_CATALOG` tuple 追加 entries
- 更新 `recommended_capability_chain_for_method()` 条件分支
- 可能在 `pipeline_contracts.py` 注册新 runtime_step contract

### 19.10 "data_source" 是平台已有概念

v1 / reviewer 都没意识到 `skill_data_tables` 表 + `SkillRunDataSourceScope.table_ids` + `needs_data_source` flag 已经构成完整 data_source 子系统。v2 应基于此扩展，而非另起 parsing/table_parser/。
