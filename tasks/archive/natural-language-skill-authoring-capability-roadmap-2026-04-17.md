# 自然语言 Skill Authoring 能力储备 Roadmap（2026-04-17）

> 本文档**取代**两份前序：
> - `tasks/erhospital-219-skills-workbench-onboarding-2026-04-17.md` — 已删除（目标错）
> - `tasks/archive/clinical-pharmacy-method-pilot-2026-04-17-v2.md` — 已归档不执行（框架错）
> 
> §1 详细说明前序版本的错误，避免同类 drift。

---

## 0. 北极星与边界

### 0.1 北极星目标（唯一目标）

**医生通过自然语言描述 skill 需求 → 系统自动分解生成 skill 草稿 → 医生在草稿上做自然语言/可视化修订 → 系统自动装配 canonical 契约 → 发布。**

三条强约束：

1. 医生**绝不接触**技术概念（blueprint YAML、`applies_when` 结构化条件、`section_selectors`、`fact_selectors`、`reasoning_schema`、`runtime_adapter`、`execution_profile`、`method_compile_hash`、preset 文件等）
2. 技术 artifact 是 **LLM 的中间产物** + **系统自动填充的装配字段**，医生视角只有自然语言 + 可视化预览 + 自然语言修订
3. 本文档涉及的所有技术改造，唯一判据是"**是否让上述闭环更稳健、更能支撑更广的 skill 形态**"

### 0.2 本文档是什么 / 不是什么

| 是 | 不是 |
|---|---|
| 对 5 个能力维度（A-E）的**现状评估 + Gap 分析 + 建设项定义** | 实施 plan（无 phase / 无排期 / 无团队分配）|
| 为 Normalizer 引擎服务的**底层能力储备**清单 | Normalizer 本身的详细设计（D 维度只做 scope，不做工程详细设计）|
| 当具体 skill 需求进来时，查阅"下一步要补什么"的索引 | 待办清单（不承诺全部做完）|
| 决策记录 + 讨论过的 trade-off | 产品路线图（无业务节奏）|

### 0.3 Excel `副本二院智能体.xlsx` 的角色

**需求画像探针**，不是迁移清单。用于：

- 推断未来 skill 家族的任务形态（临床药学判断 ≫ chart QC）
- 推断 facts / section / DSL 能力要覆盖到什么粒度
- 识别当前架构原意（chart QC）与未来需求形态的结构性不匹配

**不是**：

- 待编译的 skill 批量清单（不承诺接入数量）
- pilot 病种的选择依据（pilot 不存在于本文档）

---

## 1. 与 v1 / v2 的错误（避免再犯）

### v1 `erhospital-219-skills-workbench-onboarding`（已删除）

**核心错误**：把 Excel 当成迁移清单，目标设成"219 skill 批量接入工作台"。

错在：

1. **Excel 不是迁移目标**——用户给 Excel 是让看未来 skill 类型，不是下达迁移订单
2. **假设 Step 1 = "10 行改 `_ensure_analysis_skills` 放开 `general_flexible`"**—— `profile_router.py:45-48` 显式拒绝 `general_flexible` 走 medical pipeline（`"General skills should be executed via POST /api/v1/general-tasks, not through the medical review pipeline"`），`launch_contract_service.py:67` 对非 case runner_scope 强推 chat。Gate 不是真拦截点
3. **重造编译器**——`backend/app/blueprint/compiler.py:377` 已有 `compile_blueprint(ir) -> CompileResult` 作为 Document-first deterministic 主干，`mappings.py:10-18` 有 drift guard，`test_blueprint_compiler.py` 覆盖完整。v1 拟建的 "task_prompt → DSL compiler" 是二号轮子
4. **SQL 字段名错**—— v1 写 `reasoning_schema` + `status='published'`，实际是 `reasoning_schema_json` + `is_published`（`database_pg.py:309-315`）
5. **指标错**——验收用 validator 通过率 / publish 数，违背 `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:66-72` 定义的 Thinking Consistency / Evidence Sufficiency / Expert Agreement

### v2 `clinical-pharmacy-method-pilot-v2`（已归档）

**核心错误**：修正 v1 技术细节后，**把目标换成"单病种深打样闭环 pilot"**——但这仍然不是用户的目标。

错在：

1. 用户目标是**能力储备建设**，不是 pilot 执行
2. v2 把 Normalizer 定位成"Phase 2 的一个模块"——实际上它是**核心引擎**，所有其他能力为它服务
3. v2 依然围绕"最终全量 219 推广"叙事，即使显式标注了 "不追求 219 全覆盖"
4. v2 把"样本/reviewer/rubric/源文档"列为 Phase 0 gating——这是 pilot 语境的产物，能力储备不需要

### 共同的 meta 错误

两版都在**自行定义业务目标**（迁移、pilot），而不是接受用户给的"能力储备"定位。本文档不再定义业务目标，仅盘点能力并描述"当业务来时需要补什么"。

---

## 2. 核心架构原则

### 2.1 Normalizer 是核心引擎

自然语言 → Blueprint IR 的 LLM 归一化层（下文 D 维度）是北极星闭环的**中枢**，不是"其中一个模块"。其他 4 个维度（A/B/C/E）都是 **Normalizer 的 service layer**：

- **A（Clinical Facts）**：告诉 Normalizer "医生提到'肾功能'时，可声明哪些字段，能派生出什么"
- **B（Section Preset）**：告诉 Normalizer "医生提到'长期医嘱'时，应映射到哪个 semantic_role"
- **C（Blueprint DSL）**：告诉 Normalizer "能生成什么形态的 skill，表达力边界在哪"
- **E（Evidence Policy）**：告诉 Normalizer "医生说'提醒但不阻断'时，应生成什么 policy 声明"

结论：**任何能力扩展都要通过"Normalizer 能否从自然语言可靠地映射到该扩展"的判据**。不可映射的扩展不做。

### 2.2 医生 invisible 边界

下列技术字段在医生视角**永远不暴露**：

- `runtime_adapter` / `execution_profile` / `domain_engine` / `skill_scope` / `runner_scope`
- `section_schema_preset` / `facts_contract_preset` / `section_selectors` / `fact_selectors`
- `reasoning_schema` / `blueprint_version` / `method_compile_hash`
- `unit_id` / `checkpoint_id` / `rule_ref` 
- `applies_when` 的结构化条件、`missing_evidence_action`、`completion_policy`
- `evidence_kind` 的 enum 值

医生看到的**只有**：

- 自然语言描述（原始输入 + 生成的 skill 预览说明）
- 可视化块：触发条件 / 判断要点 / 需要查的病历章节 / 输出样例 / 证据要求（翻译成临床语言）
- 试跑结果（按样例病历）
- 审阅/修订操作（自然语言表达式 + 可视化点击）

### 2.3 审计字段强制

按 `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:55-63` 和 `00_READ_FIRST_FOR_CODER_CLAUDE.md:11`，**每个 publish 的 skill 必须强制落以下字段**，缺一即拒发：

- `method_version` — 语义版本
- `method_source_doc_id` — 源文档 UUID（允许 `source=clinical_experience` 时字段为 null 且 skill meta 必须标 `source_type`；见 D.Gap3）
- `method_compile_hash` — reasoning_schema + mappings snapshot 的 SHA-256
- `runtime_adapter` / `domain_engine` 等 canonical 契约（见 D）

当前 publish 路径未强制；本文档后续 D 维度要把它固化进 `skill_service.publish_version`。

### 2.4 Preset / schema 版本化，feature flag 并存

每一处会破坏 chart QC 基线的改动（section preset 细化、facts schema 扩展、DSL 扩展、evidence policy 改动）都必须：

- 新增而非热改（`inpatient_cn_v2.json` 新建，不改 `inpatient_cn_base_v1.json`）
- 按 preset 版本显式指定：`skill_versions.section_schema_preset` 字段已有
- 有 feature flag 灰度机制
- `test_blueprint_compiler.py::TestMappingConsistency`（`mappings.py:10-18` 的 drift guard）持续守护

### 2.5 自然语言可映射性是一票否决

每条扩展都要过这一关：

> **LLM 能否可靠地从医生的话里生成这个声明？**

如果答案是"不能"或"需要医生主动学习新概念才能触发"，即使技术上有用也不做。例外：如果扩展**完全自动**（医生不感知、LLM 从上下文推断，如 chunk priority 自动按 clinical context 调整），可做。

---

## 3. 五个能力维度

每条维度结构：**现状（文件:行号）→ North star 下的定位 → Gap 清单（带优先级）→ 必做建设项 → 否决扩展 → 与其他维度的耦合**。

### A. Clinical Facts Schema & Derivation

#### A.1 现状

- `extract_patient_facts.py:725` 已经是 **分段 LLM 抽取**（`llm_extract_segment_facts`），不是 regex。`:23-28` 的 regex 只辅助抽诊断/用药名
- 实现走 `httpx.post` 直接调 `/chat/completions`（`:740-751`），**绕开** `llm_client.call_structured`，注释说"避免 system prompt 干扰"
- 输出是**自由字典**，无 schema 约束、无类型校验、无字段必存保证
- `chart_qc_inpatient_v1` facts_contract（`backend/app/chart_platform/presets/facts_contracts/chart_qc_inpatient_v1/manifest.json`）**不是临床事实契约**，是 chart QC 的**结构契约**（`scan_summary` / `section_batches` / `section_level_results` / `completeness_warnings`），语义是"QC 报告输出形状"
- `build_extension_facts.py:315` 读 `facts_contract` 字段，目前只服务 chart QC 结构型事实
- `mappings.py:37-54` 的 `FACT_NAME_MAP` 是 Chinese → fact path 的 drift guard，当前 5 项左右

#### A.2 North star 下的定位

Facts 层是 **Normalizer 的字段语义字典**。医生说"需要看肾功能" → Normalizer 查 facts schema 的 `semantic_aliases` → 映射到 `{scr, egfr, crcl}` + 知道 eGFR 可从 `{scr, age, sex, weight}` 派生。

没有 facts schema，Normalizer 只能生成"千篇一律的默认 fact_selectors"，skill 拿不到精确字段。

#### A.3 Gap 清单

| Gap | 优先级 | 说明 |
|---|---|---|
| 1. 抽取输出无 provenance 信号 | 🔴 P0 | LLM 无中生有填字段 vs 源文档确实没写 —— 同信号。对 evidence-constrained runtime 是硬漏洞 |
| 2. 无"临床事实契约"架构（当前 contract 只服务结构型事实） | 🔴 P0 | 从 0 建 `clinical_facts_schema`，与现有 `facts_contract` 分开，避免概念过载 |
| 3. 无派生字段机制 | 🟡 P1 | eGFR / CrCl / BSA / BMI / Child-Pugh 是临床药学普遍需要的"算出来的字段"，现在不存在 |
| 4. 绕开 `call_structured` 的历史债 | 🟢 P2 | 新的 clinical facts 抽取层不要复用旧路径；旧 `extract_patient_facts` 保留给 chart QC |
| 5. Contract ↔ skill 绑定策略模糊 | 🟢 P2 | 缺字段时 skill 该拒跑 / insufficient_info / 硬跑 —— 等 1-3 就绪后决策 |

#### A.4 必做建设项

1. **抽取输出语义升级（对应 Gap 1）**
   - 抽取结果从 `{field: value}` 改为 `{field: {value, reason, provenance}}`
   - `reason ∈ {ok, source_missing, parse_failed, multi_candidate, derived}`
   - `provenance ∈ {section_id + char_range | derived_from: [source_fields] + formula_id}`
   - 旧调用点的兼容：保留 `{field: value}` 读法作为 `.value` 的捷径
2. **`clinical_facts_schema` contract（对应 Gap 2）**
   - 新建 `backend/app/chart_platform/presets/clinical_facts/<version>/manifest.json`
   - 每字段声明 `{path, type, unit, semantic_aliases[], semantic_group, extractor_hints, derive_from?}`
   - `semantic_aliases` 是 Normalizer 映射的钥匙：`["肾功能", "肾小球滤过率", "GFR"]` → field `egfr`
   - `semantic_group`（肝功能 / 肾功能 / 凝血 / 营养 / 感染 / 生命体征 / 用药 / 过敏 / 合并症）支持医生说"基础化验"→ 一组字段
3. **Derive 机制 + 公式 registry（对应 Gap 3）**
   - 新建 `backend/app/services/clinical_formulas/`，每公式独立文件（`egfr_ckd_epi.py`、`crcl_cockcroft_gault.py`、`bsa_dubois.py`、`child_pugh.py`）
   - 每公式声明 `{formula_id, version, inputs: [field_paths], output: field_path, compute_fn, fallback_policy}`
   - 抽取完成后，**按 schema 的 `derive_from` 声明批量计算**并写回 `patient_facts`，provenance 标 `derived`
   - 公式版本加入 audit（`method_compile_hash` 计算时要纳入，避免不同公式版本产出相同结论）
4. **新抽取节点 `extract_clinical_facts`（对应 Gap 4）**
   - 独立于现有 `extract_patient_facts`，不改旧节点（chart QC 仍用旧的）
   - 走 `llm_client.call_structured` + 按 `clinical_facts_schema` 生成 Pydantic schema + 结构化抽取
   - workflow 在检测到 skill 声明 `clinical_facts_schema_preset` 时激活新节点

#### A.5 否决扩展

- ❌ 统一把 chart QC 的 `facts_contract` 和 `clinical_facts_schema` 合并（会让 Contract 概念过载，chart QC 的结构型事实和临床事实语义完全不同）
- ❌ 让派生逻辑进 LLM prompt（"让 LLM 帮我算 eGFR" —— 公式级计算必须确定性，不能 LLM 一次一个数）
- ❌ 扩展 `extract_patient_facts` 已有节点去适配临床字段（增加改动面，破坏 chart QC 回归基线）

#### A.6 与其他维度耦合

- **B（Section）**：抽取从 section 文本 mine 字段 —— section 细化直接提升抽取精度
- **C（DSL）**：`unit_type=derive_fact` 不独立实现；DSL 里 Normalizer 生成的 `fact_selectors` 能读到派生字段即可
- **E（Evidence）**：`evidence_kind=derived_fact` 的依据直接指向 `clinical_facts_schema` 的 field path + formula_id

---

### B. Section Preset 与 Taxonomy

#### B.1 现状

- 两份 preset 并存：`inpatient_cn_base_v1.json`（12 section，通用住院）+ `shandong_inpatient_cn_v1.json`（山东特调）
- `document_section_service.scan_document_sections` regex 为主，LLM classifier 已 opt-in（`DOCUMENT_SECTION_LLM_CLASSIFIER_ENABLED` env flag）
- `mappings.py:22-34` 的 `SECTION_NAME_MAP` 是 blueprint 编译时的 section_role 白名单，当前 9 条，比 preset 的 section 数少
- 当前 preset 粒度：**医嘱单**（不分长期/临时）、**检查检验报告**（不分影像/超声/心电/化验）是大类筐
- preset 驱动识别前提是章节独立；嵌入式内容识别能力有限

#### B.2 North star 下的定位

Section preset 是 **Normalizer 的"医生语言 → 章节定位"字典**。医生说"我要看长期医嘱" → Normalizer 查 preset 的 `semantic_role` + `display_name_zh` + `aliases` → 映射到 `long_term_orders`。

粒度不够 → 医生说的区分 Normalizer 落不下来。

#### B.3 Gap 清单

| Gap | 优先级 | 说明 |
|---|---|---|
| 1. 粒度粗 | 🔴 P0 | 医嘱单/检查检验报告两个大类筐必须拆（长期 vs 临时、影像/超声/心电/化验分开、体温单独立、手术/麻醉独立） |
| 2. Taxonomy 无继承/版本化 | 🟡 P1 | 现在靠 fork 整份 preset（山东），扩展痛苦。加 `extends: v1 + diff` 机制 |
| 3. 嵌入式内容识别 | — | 归 A 维度（从 section text mine 字段），B 只管边界 |
| 4. `SECTION_NAME_MAP` drift guard 覆盖不全 | 🟡 P1 | preset 有的 role 必须进 mappings，`TestMappingConsistency` 覆盖完整 |
| 5. 医院差异扩展策略 | 🟢 P3（当前不做）| 现仅 1 家医院（山东）fork；记作风险，>3 家再考虑 overlay 机制重构 |

#### B.4 必做建设项

1. **Preset inheritance 机制（对应 Gap 2，先做）**
   - 在 preset schema 加 `extends: <parent_schema_id>` + `sections_overlay: [...]` + `sections_delete: [...]`
   - `load_section_preset` 支持按 inheritance 链合并（parent 先加载，child 覆盖/删除/添加）
   - 新增 `test_preset_inheritance_resolution.py`
2. **建 `inpatient_cn_v2`（对应 Gap 1，基于 Gap 2 机制）**
   - `extends: inpatient_cn_base_v1`
   - Overlay：拆 `orders` → `{long_term_orders, prn_orders, stat_orders}`；拆 `diagnostic_report` → `{imaging_report, ultrasound_report, ecg_report, lab_report, pathology_report}`
   - 新增：`temperature_chart`、`surgery_record`、`anesthesia_record`
   - 每 section 带 `display_name_zh` + `semantic_aliases[]`（Normalizer 映射用）
   - feature flag：`SECTION_PRESET_V2_ENABLED`；`skill_versions.section_schema_preset = "inpatient_cn_v2"` 时启用
3. **`SECTION_NAME_MAP` 同步扩展（对应 Gap 4）**
   - `mappings.py:22-34` 扩到覆盖 v2 的所有 semantic_role
   - `TestMappingConsistency` 覆盖 v2 和 base_v1 两份 preset

#### B.5 否决扩展

- ❌ 热改 `inpatient_cn_base_v1`（会让 chart QC 缓存失效 + 回归基线漂）
- ❌ 按医院 fork 整份 preset（现 1 家还能扛，后续用 overlay 解决）
- ❌ 把嵌入式内容识别放 B 做（归 A，B 只管章节边界）

#### B.6 与其他维度耦合

- **A**：section 细化提升 clinical_facts 抽取从 section text mine 字段的精度
- **D（Normalizer）**：`semantic_aliases` 是 Normalizer 从医生话映射的基础
- **C**：`section_selectors` 的 `by: semantic_role` 能选到细化后的角色

---

### C. Blueprint DSL 表达力

#### C.1 现状

- 一条 `ClinicalLineIR`（`backend/app/blueprint/schema.py:8-24`）编译成**一个 reasoning_unit + 一个 checkpoint**（`compiler.py:332-374`）
- `applies_when` ops 4 个：`truthy / equals / not_equals / contains`（`compiler.py:179`）—— **全是字符串型**
- 单 unit 判决 4 档：`pass / needs_plan / issue / insufficient`（`compiler.py:301-313`）
- 无 loop_over / pairwise / derive_fact / 多步 scoring / unit 间数据依赖
- `judge` 是自由文本，LLM 内部黑盒
- `ClinicalLineIR` 字段：`name, judge, applies_when, pass_when, needs_plan_when, issue_when, ignore, sections_required/optional, facts_required/optional`

DSL 血脉是 chart QC 的"检查一项 → 二元判断 → 给证据"。

#### C.2 North star 下的定位

DSL 表达力 = **Normalizer 能生成的 skill 形态上限**。Normalizer 是唯一 DSL 生产者（医生不写 DSL），DSL 扩展的直接目的是让 Normalizer 能为更广的临床任务生成精确 skill。

#### C.3 Gap 清单

| Gap | 优先级 | 说明 |
|---|---|---|
| 1. 数值比较 op 缺失 | 🔴 P0 | `eGFR < 60`、`age ≥ 65`、`dose_per_day between 100 and 300` —— 无法结构化声明，只能塞 CONDITION_MAP |
| 2. 无迭代/配对 | 🔴 P0 | 药物清单、ADR 清单、STOPP 条目必须逐项判断；N 动态未知，不能预展开 |
| 3. 无派生层 | —— | 归 A 维度（派生在 facts 层做，DSL 只需能声明"读这个派生字段"）|
| 4. Unit 粒度 vs 判断粒度错位 | 🔴 P0 | chart QC "一检查项=一判断" vs 临床药学"一流程=N 关联判断"；硬拆丢语义、塞一起变黑盒 |
| 5. 输出 schema 固化 | 🔴 P0 | 建议性输出（剂量建议、替代药、监测计划）无位置，全塞 evidence 自由文本 |
| 6. 无跨 unit 数据依赖 | —— | 派生走 facts 层（A）；unit 之间只读 facts 不传数据 |
| 7. 多 finding per unit 的 unit-finding 粒度 | 🟡 P1 | iterate unit 下，一个 unit 产 N findings 的语义要定清 |

#### C.4 必做建设项

1. **`applies_when` ops 扩展（对应 Gap 1）**
   - 加 `>`, `<`, `>=`, `<=`, `between`, `in`, `not_in`（目前 4 个 → 11 个）
   - `_SUPPORTED_OPS`（`compiler.py:179`）+ `_VALUE_REQUIRED_OPS` 同步扩
   - `_compile_structured_precondition`（`compiler.py:201`）支持新 op
   - runtime 侧 `_check_precondition` 同步实现（`run_reasoning_units.py` 需查具体行）
   - 新增 20+ 单测
2. **`unit_type="iterate"`（对应 Gap 2 + Gap 4）**
   - `ClinicalLineIR` 加 `unit_type: str = "review"` + `iterate_over: str | None`（例 `"patient_facts.medications[*]"`）
   - Compiler 生成 `unit_type=iterate` 的 unit；runtime 按 `iterate_over` 展开，每项调一次 LLM，findings 聚合
   - 可选 `pairwise: bool`（搭配 iterate，N×N）—— 按需做，DDI skill 进来时
3. **`output_schema` per-unit（对应 Gap 5）**
   - `ClinicalLineIR` 加 `output_schema: dict | None`（Pydantic schema 声明，字段如 `recommendation / alternative_drug / monitoring_plan / severity_level`）
   - Compiler 把 `output_schema` 传入 unit；runtime 的 `_call_llm` 用 `instructor` 按 schema 约束输出
   - 现 unit 输出强制 4 档 `pass/issue/needs_plan/insufficient` 保留作为**元判决字段**，structured output 是补充
4. **iterate unit 的 finding 粒度语义（对应 Gap 7）**
   - 明确：一个 iterate unit = N findings（每迭代项一个），不是一个 finding 内嵌 N 项
   - `finding.unit_id = iterate unit id`，但 `finding.iteration_key = medication_name`（或其他 loop 变量）用于去重
   - `aggregate_findings` 节点要识别这种结构

#### C.5 否决扩展

- ❌ `if/else` 流程控制（走 turing-complete 边缘；用多 unit + applies_when 分支表达足够）
- ❌ Unit 间数据传递（派生走 A 的 facts 层；unit 只读 facts）
- ❌ 嵌套 unit（过度工程）
- ❌ `unit_type="scoring"` 单独实现（Naranjo/APACHE 类量表走 A 的派生字段：在 facts 层算总分，DSL 里是普通 unit 读 `patient_facts.naranjo_score`）
- ❌ `pairwise` 提前实现（按需；DDI 类 skill 进来时再做）

#### C.6 与其他维度耦合

- **A**：iterate 的 `iterate_over` 路径指向 clinical_facts 字段；output_schema 的字段命名参考 clinical_facts 的语义分组
- **D**：Normalizer 从医生 NL 生成 `iterate_over` / `output_schema` / 数值比较条件 —— 每条扩展都要配套 Normalizer prompt 范式

---

### D. NL → Skill 装配链路（Normalizer 核心）

#### D.1 现状

- 存在基础：blueprint compile API（`chart_studio.py:1441`）、compile_blueprint（`compiler.py:377`）、canonical contract 推断（`launch_contract_service._resolve_runner_scope:139-151`）
- **不存在**：医生 NL → BlueprintIR 的 LLM 层；意图解析；ambiguity 澄清；Recompile 循环；publish 契约完整校验（当前只校 execution_profile + applicable_review_type，审计字段缺席，见 `review_service.py:1196-1200`）
- `profile_router.py:45-48` 硬拒 `general_flexible` 走 medical pipeline —— canonical 契约是 `runtime_adapter=clinical_case + domain_engine=clinical`
- `launch_contract_service._has_document_units`（`:126-136`）已能按 `unit_type=summary/education` 自动推 `artifact_preview`，此项无需补

#### D.2 North star 下的定位

D 是**核心引擎本身**。A/B/C/E 都是给 D 用的服务层。

**完整链路**（医生视角是"一个按钮"，技术上是 9 步）：

```
医生 NL 描述
  → [意图解析] NL → {任务类型, 适用人群, 判断标准, 信息来源, 输出要求, 依据}
  → [源文档绑定] 上传 PDF 或 KB 选择或标 clinical_experience
  → [Normalizer] LLM 生成 BlueprintIR YAML（对齐源文档条款）
  → [Deterministic Compile] compile_blueprint() → reasoning_schema
  → [Preview 反向渲染] reasoning_schema → 医生可读预览（触发条件/判断逻辑/章节/输出）
  → 医生自然语言修订 / 可视化增删
  → [Recompile] 每次修订重跑 Normalizer + Compile
  → [试跑] fixture 病历跑一遍，医生确认输出
  → [Canonical 契约自动装配] 自动填 runtime_adapter/domain_engine/method_source_doc_id/method_compile_hash
  → [Publish 校验] 契约完整性 + schema 合法性 + mappings drift + 试跑记录
  → 发布
```

#### D.3 Gap 清单

| Gap | 优先级 | 说明 |
|---|---|---|
| 1. 意图解析层不存在 | 🔴 P0 | 医生 NL 拆 6 元组的 LLM 层 |
| 2. Normalizer 本身不存在 | 🔴 P0 | 核心引擎 |
| 3. 源文档绑定强度 | 🔴 P0 | 已决策：允许 `source_type ∈ {guideline_doc, hospital_protocol, clinical_experience}`；`clinical_experience` 无 source_doc 但 meta 必标类型 |
| 4. Canonical 契约自动装配 | 🔴 P0 | 迁移 skill 应规范为 `runtime_adapter=clinical_case + domain_engine=clinical`；publish 流程自动填写 |
| 5. Publish 契约完整性校验 | 🔴 P0 | 强制 `method_version + method_source_doc_id(or source_type) + method_compile_hash + runtime_adapter + domain_engine`，缺一拒发 |
| 6. Preview 反向渲染 | 🟡 P1 | reasoning_schema → 医生可读的自然语言说明 + 可视化块 |
| 7. Recompile 循环 | 🟡 P1 | 增量修订自动重跑 Normalizer + Compile + diff 预览 |
| 8. 试跑 gate | 🟡 P1 | Publish 前强制至少 1 份 fixture 通过 + 医生确认 |
| 9. Ambiguity 澄清交互 | 🟢 P2 | 已决策：MVP 不做；用"一次性生成 + 医生修订"替代 |

#### D.4 必做建设项

1. **意图解析 + Normalizer（Gap 1 + 2，合并实现）**
   - 新建 `backend/app/services/skill_normalizer/`
   - 子模块：`intent_parse.py`、`source_binder.py`、`ir_generator.py`（LLM 调用生成 BlueprintIR YAML）、`validator.py`（预校 mappings 白名单）、`submit.py`（调已有 `/chart-studio/blueprints/compile`）
   - LLM prompt 位置：`backend/app/llm/prompts/normalizer/*.md`
   - 约束：`ir_generator` 产出的 section_role / fact_path 必须在 mappings 白名单里（否则返回给医生看）
   - API：`POST /skill-normalize/preview`、`POST /skill-normalize/commit`
2. **源文档绑定（Gap 3）**
   - `skill_versions` 加字段：`source_type` (enum: guideline_doc / hospital_protocol / clinical_experience) + `source_doc_ids` (JSON array)
   - publish 校验：`source_type != clinical_experience` 时 `source_doc_ids` 非空且每个 doc_id 存在于 KB 或 uploads
   - `source_type = clinical_experience` 时允许无 doc，但 publish 时警告 + skill 卡片可视化标"经验性"
3. **Canonical 契约自动装配（Gap 4）**
   - `skill_normalizer/submit.py` 内强制设：
     - `execution_profile = medical_strict`（统一；不新建 `clinical_pharmacy_strict` 值，避免扩散）
     - `skill_scope = case`
     - `runtime_adapter = clinical_case`
     - `domain_engine = clinical`
   - 不修 `profile_router.py`（当前语义正确）
   - `launch_contract_service._resolve_runner_scope` 不改（已支持自动推断）
4. **Publish 契约完整性校验（Gap 5）**
   - 在 `skill_service.publish_version` 加 canonical 校验钩子：
     - 上列 canonical fields 全必填
     - `method_version` 非空
     - `method_source_doc_id` OR `source_type=clinical_experience`
     - `method_compile_hash` = SHA-256(reasoning_schema_json + mappings_snapshot)，自动计算
     - `reasoning_schema` 通过 `validate_reasoning_schema`
     - `TestMappingConsistency` 风格：所有 section_role / fact_path 都在当前 mappings 白名单
     - 每项违反拒发 + 清晰错误信息（回到 Normalizer 流程让 LLM 修）
5. **Preview 反向渲染（Gap 6）**
   - `backend/app/services/skill_normalizer/preview_renderer.py`
   - 输入 `reasoning_schema`，输出医生可读结构：`{触发条件: [...], 判断要点: [...], 依据的病历章节: [...], 输出格式: [...], 证据要求: [...]}`
   - 前端复用现有可视化组件（`chart-workbench-guided-skill-creation-design-v2-2026-04-17.md` 的 wizard 组件）
6. **Recompile 循环（Gap 7）**
   - API：`POST /skill-normalize/revise` 接受医生自然语言修订 + 当前 skill draft ID
   - 流程：取 draft → 合并修订到原 NL 输入 → 重跑 Normalizer → 计算 diff → 返回新预览 + 变更点高亮
7. **试跑 gate（Gap 8）**
   - 利用现有 `/skill-runs` 接口
   - Publish 前检查：draft 必须有至少 1 次 run status=completed 且医生标 approved
   - 数据：`skill_versions.last_dryrun_run_id` + `dryrun_approved_at` 字段

#### D.5 否决扩展

- ❌ Ambiguity 澄清主动交互（UX 成本高；MVP 用一次性 + 修订替代）
- ❌ Normalizer 用 agent loop / tool use（复杂度爆炸；用 structured output 两次 LLM 调用，单次即完成）
- ❌ 新建 `clinical_pharmacy_strict` execution_profile（信号冗余，复用 medical_strict 即可；区分靠 domain_engine=clinical 和 source_type）
- ❌ 让医生在 UI 直接编辑 BlueprintIR YAML（违反 north star）

#### D.6 与其他维度耦合

- **A**：`ir_generator` 要把医生说的"肾功能"映射到 clinical_facts 的 field paths —— 依赖 A 的 `semantic_aliases`
- **B**：`ir_generator` 映射"长期医嘱"到 section semantic_role —— 依赖 B 的 `display_name_zh + aliases`
- **C**：`ir_generator` 能生成的 skill 形态受限于 C 的 DSL 表达力
- **E**：`ir_generator` 从医生"提醒但不阻断"映射到 evidence policy —— 依赖 E 的 policy 档位扩展

---

### E. Evidence Binding Policy

#### E.1 现状

- 证据绑定两条轨道：
  - `bind_evidence.py` 节点（rule-based 轨）：有 `evidence_spans` 或 `evidence_links` 放行；都没有 → `_apply_insufficient_template` 降级（`:74`）；strict_mode + 无 KB + kb_scope 空 → block（`:102-107`）；有 KB 但只 1 份（2+ 可用时）→ 软降级到 insufficient（`:127-134`）
  - `run_reasoning_units.py:1730-1800`（platform 轨）：`missing_evidence_action` 二档，默认 `downgrade_to_insufficient`（`compiler.py:366`）
- **Platform findings 有 `_source_unit=True` 就跳过所有证据门禁**（`bind_evidence.py:55-56` + `run_reasoning_units.py:1755-1756`）—— chart QC 下合理，north star 下是漏洞（reviewer 看不到依据）
- Evidence 分类只有 `source_scope ∈ {case, kb}`（`bind_evidence.py:44`）
- `_chunk_priority`（`tools/bind_evidence.py:76`）用 retrieval_score + 用药别名匹配，**不分临床场景**

#### E.2 North star 下的定位

E 是 **Normalizer 生成的证据策略落地层**。医生 NL 的"提醒但不阻断"/"必须引用指南"/"基于经验"要能映射到 runtime 的不同行为。没有档位扩展和 kind 分类，Normalizer 只能生成一种默认 policy，所有 skill 证据策略千篇一律。

#### E.3 Gap 清单

| Gap | 优先级 | 说明 |
|---|---|---|
| 1. Evidence kind 分类缺失 | 🔴 P0 | 只有 case/kb 二档；临床需 `{case_chunk, kb_chunk, derived_fact, clinical_experience}` 四档 |
| 2. Platform findings 证据外显缺失 | 🔴 P0 | `_source_unit` bypass 让 reviewer 看不到依据；north star 下必须展示 |
| 3. Policy 档位过粗（block / downgrade 二档） | 🟡 P1 | 需扩到 `{block, downgrade_to_insufficient, soft_warn, keep_with_flag}` 四档 |
| 4. Severity-aware policy | 🟡 P1 | 当前 policy 是 unit 级全局；需 per_severity_policy 支持 |
| 5. Evidence source 精细约束 | 🟢 P2 | 指定某类指南 / 证据等级 / 发布日期 —— 有需求再做 |
| 6. Chunk priority 临床语境感知 | 🟢 P2 | 按 clinical_intent 自动调（不需医生声明）|
| 7. 证据覆盖面维度 | 🟢 P3 | DDI 类需覆盖"机制+后果+建议"三维度；待 DDI skill 进来再做 |

#### E.4 必做建设项

1. **Evidence kind 四档分类（对应 Gap 1）**
   - `finding.evidence[*]` 加一等字段 `kind ∈ {case_chunk, kb_chunk, derived_fact, clinical_experience}`
   - `case_chunk`: `ref = {chunk_id, section_id, char_range}` + `quote_text`
   - `kb_chunk`: `ref = {doc_id, chunk_id}` + `quote_text`
   - `derived_fact`: `ref = {fact_path, formula_id, source_fields: [field_paths]}` —— 依赖 A
   - `clinical_experience`: `ref = {skill_source_type}` —— 依赖 D
   - `is_valid_evidence_item`（`evidence_utils.py`）按 kind 各自校验
   - 向后兼容：旧 finding 无 kind 字段的视为 `case_chunk`（retrieval 结果）或 `kb_chunk`（按 source_scope 推）
2. **Platform findings 外显 evidence（对应 Gap 2）**
   - `run_reasoning_units._select_sections` 产出的 section 片段要作为 evidence 挂回 finding
   - 每 finding 带 `evidence = [{kind: "case_chunk", ref: {section_id, char_range}, quote_text: ...}]`
   - `bind_evidence.py:55-56` bypass 保留（不走降级逻辑），但 **evidence 字段必须非空**
   - reviewer 视角能看到"这条 finding 基于入院记录第 X 段"
3. **Policy 档位扩到 4 档（对应 Gap 3）**
   - `missing_evidence_action ∈ {block, downgrade_to_insufficient, soft_warn, keep_with_flag}`
   - `soft_warn`：保留原 finding_type，加 `evidence_quality=low` 标记，UI 可视化弱提示
   - `keep_with_flag`：保留 + 仅 audit 标记，不影响 UI 结论
   - `run_reasoning_units.py:1781-1798` + `bind_evidence.py` 两处 policy 执行同步扩
4. **Severity-aware policy（对应 Gap 4）**
   - `completion_policy` 加 `per_severity_policy: {high: ..., medium: ..., low: ...}`
   - 缺省用 unit 级 `missing_evidence_action`
   - Normalizer 能从医生 NL "严重情况必须有指南" 映射到 `per_severity_policy.high = block` + `per_severity_policy.medium = soft_warn`

#### E.5 否决扩展

- ❌ 独立 reviewer evidence 修订 UI（归 D 的总 UX 设计范畴）
- ❌ Evidence source 精细约束（Gap 5）提前实现 —— 有需求再做
- ❌ 证据覆盖面维度（Gap 7）提前实现 —— 有 DDI skill 再做

#### E.6 与其他维度耦合

- **A**：`derived_fact` kind 直接引用 clinical_facts 的 field path + formula_id
- **D**：`clinical_experience` kind 来自 D 的 `source_type` 决策；Normalizer 要能从 NL 映射到 policy 档位
- **C**：policy 声明的落脚点是 unit 的 `completion_policy` + per-unit `output_schema`

---

## 4. 能力依赖关系

```
                    D. Normalizer (核心引擎)
                   /    |    |    |    \
                  /     |    |    |     \
                 v      v    v    v      v
             A.Facts  B.Section  C.DSL  E.Evidence
                |       |        |        |
                +-------+--------+--------+
                         |
                  (所有 A/B/C/E 的扩展必须通过
                   "Normalizer 能否可靠从 NL 映射到
                   该扩展" 的判据)
```

**建议的建设顺序**（不是承诺排期）：

1. **基石（先于 D 做）**：
   - A.1 抽取输出 provenance 语义升级（其他一切要在的前提，否则 evidence kind=derived_fact 没底）
   - B.1 Preset inheritance 机制 + `inpatient_cn_v2`（Normalizer 字典的扩容基础）
   - C.1 `applies_when` 数值 op + `unit_type=iterate`（Normalizer 能表达临床任务的基础）

2. **D 的最小可用版**：
   - D.1 意图解析 + Normalizer（+ D.4 canonical 装配 + D.5 publish 校验）
   - 输出能让一条"阈值类"skill 从 NL 跑通到 publish

3. **证据策略铺底**：
   - A.2 clinical_facts_schema（semantic_aliases 支撑 Normalizer）
   - A.3 derive 机制 + 公式 registry
   - E.1 evidence kind 四档 + E.2 platform findings 外显

4. **产品打磨**：
   - D.6 Preview 反向渲染
   - D.7 Recompile 循环
   - D.8 试跑 gate
   - C.3 output_schema per-unit
   - E.3 policy 档位扩展 + E.4 severity-aware

5. **按需扩展**：
   - C `pairwise`（DDI skill 进来时）
   - E Gap 5/6/7（有具体诉求时）
   - B Gap 5（医院 overlay 机制，>3 家医院时）

---

## 5. 显式不做清单

- ❌ 批量接入 219 skill（Excel 是参考，不是清单）
- ❌ 单病种深打样 pilot（v2 框架错）
- ❌ workbench 加脚本执行能力（L0-L2 能力 DSL + facts 能覆盖；L3+ 属独立 Analytics 模块）
- ❌ 保留 `execution_profile=general_flexible` 作为 case skill 路径（canonical 契约统一走 medical_strict + clinical_case）
- ❌ 新建第二套 DSL compiler（复用 `blueprint/compiler.py`）
- ❌ 医生在 UI 编辑技术 artifact（blueprint YAML / reasoning_schema / selectors / policy 字段）
- ❌ `unit_type=scoring` 单独实现（走 A 的派生字段）
- ❌ Unit 间数据传递（派生走 facts 层）
- ❌ `if/else` 流程控制（用多 unit + applies_when 分支）
- ❌ Ambiguity 澄清主动交互（MVP 不做）
- ❌ Reviewer 独立 evidence 修订 UI（归 D 的总 UX）
- ❌ 新建 `clinical_pharmacy_strict` execution_profile

---

## 6. 已讨论并 settled 的决策（不要再 relitigate）

| 决策 | 理由 |
|---|---|
| Normalizer 是核心引擎不是辅助模块 | North star 的中枢；A/B/C/E 服务它 |
| A 另起 `clinical_facts_schema`，不扩现有 `facts_contract` | 现 contract 是 chart QC 结构契约，语义不同；扩展会让 Contract 概念过载 |
| A 的派生字段走 facts 层，不在 DSL 做 | DSL 保持陈述式；派生是确定性计算，不走 LLM |
| B 新建 `inpatient_cn_v2`，不热改 v1 | 避免 chart QC 缓存失效和基线漂 |
| B 嵌入式内容识别归 A（从 section text mine 字段）| B 只管边界 |
| B 医院差异扩展按当前 fork 模式走，>3 家再重构 | 现仅 1 家 overlay 的必要性不足 |
| C 数值比较 op + iterate + output_schema 必扩 | 临床阈值/逐项审查/建议性输出是临床药学的日常形态 |
| C 否决 `unit_type=scoring` / unit 间数据传递 / if-else / 嵌套 unit | 过度工程；现有语义可达 |
| C pairwise + E 高级特性按需做 | 无具体 skill 诉求前不预投 |
| D Normalizer 用 structured output 两次 LLM 调用，不走 agent loop | 复杂度控制 |
| D MVP 不做 ambiguity 主动澄清 | 一次生成 + 修订闭环替代 |
| D 源文档绑定允许 `source_type=clinical_experience` | 接地气；无源文档但必须标类型 |
| D canonical 契约统一 `medical_strict + clinical_case + clinical`，不新建 profile 值 | 信号冗余；靠 domain_engine 和 source_type 区分 |
| D 不修 `profile_router.py`（当前拒 general_flexible 是对的） | 问题不在 gate；canonical 装配让 skill 不是 general_flexible |
| E 保留 `_source_unit` bypass（不走降级）但强制 evidence 非空 | 既保留 platform 轨的 trust-LLM 模式，又让 reviewer 可见依据 |
| E 第四 kind 命名 `clinical_experience`（不叫 expert_rule/empirical）| 与 D 的 `source_type` 一致 |
| 所有扩展必须过"自然语言可映射性"判据 | 不可映射即无用 |
| Preset / schema / policy 每处破坏性改动都版本化 + feature flag | 守护 chart QC 基线 |

---

## 7. 本文档不回答的开放问题

- **`semantic_aliases` 和 `display_name_zh` 由谁维护、治理流程如何**（Normalizer 依赖它们精确；新字段/新 section 加入时要求 alias 覆盖到什么程度）
- **`method_compile_hash` 精确组成**（reasoning_schema_json 是必然；mappings snapshot 版本化；要不要把 clinical_facts_schema 版本和 formula registry 版本也纳入）
- **`clinical_formulas/` 的公式评审机制**（临床公式出错直接威胁病人安全；研发加公式谁审核，和药师审核 skill 是一套流程还是独立）
- **Recompile 时的 schema 向后兼容策略**（医生修订后重编译，老 draft 的 evidence 引用能否自动迁移，还是要求医生重新试跑）
- **feature flag 灰度的颗粒度**（`SECTION_PRESET_V2_ENABLED` 是环境级还是 skill_version 级；环境级影响面大，skill_version 级实现复杂）
- **医生修订能触达多深**（改触发条件是自然语言 re-normalize 即可；但改输出 schema 字段名会不会暴露技术细节——要在 preview 层设计边界）

---

## 8. 请 codex 重点审视

以下是本文档的**判断点**，可能有盲区，请挑战：

1. **§2.1 Normalizer 作为核心引擎**——其他维度都是 service layer 的定位对吗？有没有哪条能力应该独立于 Normalizer 演进？
2. **§3.A.4 抽取输出结构 `{value, reason, provenance}`**——会不会过度工程；旧调用点的 `.value` 捷径是否足够？
3. **§3.A.4 新 `extract_clinical_facts` 节点独立于旧 `extract_patient_facts`**——会不会造成 workflow 分叉过多？合并成单节点按 skill preset dispatch 是不是更干净？
4. **§3.C.4 `unit_type=iterate`**——iterate 语义和现有 `_source_unit` 的 finding 聚合逻辑会不会冲突？`aggregate_findings` 节点要多大改动？
5. **§3.D.4.3 canonical 契约自动装配**—— `skill_normalizer/submit.py` 强写 4 个字段，绕过医生感知；但这会不会让"后续有非 clinical 的 NL skill 来"时无法差异化？要不要加白名单/黑名单？
6. **§3.D.4.4 `method_compile_hash` 计算组成**——reasoning_schema_json + mappings_snapshot 两项够吗？要不要把 clinical_facts_schema / formula registry / section preset 版本都入参？入参越多，"同一个 skill 只改 preset 不改逻辑也算新版本"的判断对不对？
7. **§3.E.4.2 Platform findings 外显 evidence**——保留 `_source_unit` bypass 跳过降级同时强制 evidence 非空，会不会有"LLM 编造 section 引用"的风险？要不要校验引用的 section_id + char_range 真实存在？
8. **§4 依赖顺序**——"A.1 + B.1 + C.1 先于 D" 的基石排法对吗？有没有可能 D 的 MVP 比我想的简单，可以不等 A/B/C 全做完就启动？
9. **§5 否决清单第 4 条（canonical 契约统一走 case）**——以后如果有跨 case / general 的 skill（如"通用药学知识问答"，非病历驱动），会被这个统一打死。要不要预留 escape hatch？
10. **§7 开放问题**——遗漏了什么？尤其观测/监控层面（上线后追什么指标）在本文档里故意未写，对吗？

---

## 9. 参考文档

- `00_READ_FIRST_FOR_CODER_CLAUDE.md` — 最高优先级规范
- `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` — 架构总图（Method Studio / Runtime 双轨、审计字段、成功指标）
- `tasks/reasoning-unit-design-2026-04-06.md` — reasoning_unit DSL 基础
- `tasks/chart-workbench-guided-skill-creation-design-v2-2026-04-17.md` — Method Studio UI 组件 / wizard 设计参考
- `tasks/llm-section-classifier.md` — LLM section classifier 的 opt-in 机制

---

## 10. Review / Lessons（待回填）

Codex 评审后回填关键挑战 + 决策调整点。
