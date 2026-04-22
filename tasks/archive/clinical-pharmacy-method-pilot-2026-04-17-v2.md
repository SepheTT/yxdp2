# 临床药学 Method 单病种闭环 Pilot（v2，2026-04-17）

> **取代** `tasks/erhospital-219-skills-workbench-onboarding-2026-04-17.md`（v1）。v1 的主要错误在 §A。

## 0. 结论先行

v1 把目标设成"219 个 skill 批量接入工作台"，方向错了。本版按 `00_READ_FIRST_FOR_CODER_CLAUDE.md` 和 `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md` 的最高优先级要求重写：

1. **目标不是吞吐，是闭环**：先用单病种/单类药学场景打通 Document-first → Method Distillation → Deterministic Compile → Evidence-constrained Runtime → Expert Agreement 的完整闭环，再谈扩批
2. **Excel 仅作为 intake 探针**：`副本二院智能体.xlsx` 里 219 行不是"待编译的 skill 清单"，而是"未来会来什么 skill 家族"的需求画像，用来指导 pilot 选谁、facts/section/DSL gap study 覆盖到哪，**canonical 编译输入永远是上传的指南/制度 PDF**
3. **沿用现有 blueprint compiler**：`backend/app/blueprint/compiler.py` + `mappings.py` + `chart_studio.py:1441` 已经是 Document-first 主干，本计划不另建一套；LLM 只做"来源文档/Excel row → BlueprintIR YAML"的归一化层
4. **canonical 运行时契约先定**：迁移后药学 skill 必须统一为 `runtime_adapter=clinical_case + domain_engine=clinical + execution_profile=medical_strict`，不保留 `general_flexible`
5. **成功指标不是 publish 数，是**：思考一致性、证据充分性、专家一致性、严重误报率、无证据 blocked 比例
6. **Phase 0 的材料**（脱敏病历、reviewer、rubric、源文档）是 gating item，不是开放问题

整体周期预期 **8-12 周打通 pilot**，之后每个 skill family **2-3 周扩展**，而不是 4-6 周走完全量。

---

## A. v1 错在哪（避免同类错误再犯）

| v1 假设 | 实际情况 | 证据 |
|---|---|---|
| 放开 `_ensure_analysis_skills` 就能让 general_flexible 进工作台 | `profile_router.py:45-48` 显式抛 `"General skills should be executed via POST /api/v1/general-tasks, not through the medical review pipeline"`；`launch_contract_service.py:67` 对非 case runner_scope 强推 chat。gate 只是表层，router + launch contract 才是真拦截点 | `backend/app/graph/profile_router.py:29`、`backend/app/services/launch_contract_service.py:66-68` |
| 需要新建 LLM-to-DSL compiler（Analyzer #1 + #2 + Validator + Dry-run） | 已有 `compile_blueprint(ir) -> CompileResult` 是 deterministic 主干；`mappings.py` 已有 SECTION/FACT 白名单 drift guard；`test_blueprint_compiler.py` 整套测试成熟 | `backend/app/blueprint/compiler.py:377`、`backend/app/blueprint/mappings.py:10-18`、`backend/app/api/v1/chart_studio.py:1441-1466` |
| 目标是"批量迁移 219 个 skill 进工作台" | 最高优先级规范要求 Document-first + 单病种深打样 + method_source_doc_id 审计绑定。Excel 缺来源文档绑定，直接编译会产出伪 Method | `00_READ_FIRST_FOR_CODER_CLAUDE.md:7-12`、`METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:38-63` |
| 迁移后 skill 保留 `execution_profile=general_flexible` | canonical case 契约是 `runtime_adapter=clinical_case` 或 `domain_engine=clinical` → runner_scope=case；general_flexible 永远走 chat | `backend/app/services/launch_contract_service.py:139-151` |
| facts_contract 是开放问题 | 编译器的 `fact_selectors` / `preconditions` 直接依赖 facts schema；不先做 gap study 会在 UI/batch 做完才暴雷 | `backend/app/blueprint/compiler.py:122-189`、`backend/app/blueprint/mappings.py:37-54` |
| 验收看 validator pass rate / publish 成功率 | 规范要求 Thinking Consistency / Evidence Sufficiency / Expert Agreement | `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:66-72` |
| 数据源、reviewer、rubric 是开放问题 | 这些是 Phase 0 gating item，没备齐就没法做 Phase 2/3 的验收 | 业务常识 |
| SQL 查 `reasoning_schema` + `status='published'` | 真实字段是 `reasoning_schema_json` + `is_published` | `backend/app/core/database_pg.py:309-315` |
| Step 3 编译器 4-6 周全量收口 | contract/facts/evaluation 未冻结时不可能；按 "contract 对齐 → pilot → batch" 三阶段估时 | 工程常识 |
| Dry-run 用 1 份 mock state 足够 | 仅能发现格式问题，跨科室、缺段、脏 OCR、章节歧义全漏；需 3 类 canonical + 1 类 adversarial fixture | 经验 |
| Step 4 用关键词计数证"不需要脚本" | 分类不稳定；应按"纯算术/临床公式/跨病例统计/文件导出/外部依赖"分层 | 可复用性 |

---

## B. 目标与非目标

### B.1 目标（只列这些）

1. 在单病种 pilot 范围内，建立 **Document → BlueprintIR → compile → Runtime → Evidence-bound Findings → Expert Review** 的完整闭环，所有 findings 可追溯到 `method_source_doc_id` + `method_compile_hash` + `evidence_citations`
2. 让 pilot skill 达到硬门槛：思考一致性 ≥ 90%、证据充分性 ≥ 80%、专家一致性 Cohen's kappa ≥ 0.7、严重误报率 ≤ 10%、无证据 blocked 比例在 [0%, 40%] 之间
3. 建立可复制到下一 skill family 的**方法学 + 基建**：facts_contract 扩展机制、section taxonomy versioning、blueprint normalizer、rubric-based review 流程

### B.2 非目标（显式拒绝）

- ❌ 全量 219 skill 批量接入（扩展是后续阶段，Phase 3 通过后按 family 逐步启动）
- ❌ workbench 加脚本执行能力（论证见 §G）
- ❌ 保留 `execution_profile=general_flexible` 的混合路由（canonical 契约统一走 case）
- ❌ 新建第二套 DSL compiler（沿用现有 `blueprint/compiler.py`）
- ❌ Excel row 直接进编译器（必须先绑定源文档）
- ❌ pilot 通过前做单 skill UI / batch 模式
- ❌ 跨病例统计 / 队列分析 / 信号挖掘（独立 Analytics 模块，另立 task）
- ❌ 多病种并行推进（单病种打样完才扩）

---

## C. Canonical 迁移后 Skill 契约

所有从临床药学场景迁移的 skill，publish 时必须满足以下 canonical fields，否则拒绝发布：

```yaml
# skills 表（backend/app/core/database_pg.py:247-298）
skill_scope: case
execution_profile: medical_strict   # 不用 general_flexible
domain_engine: clinical
default_launch_contract_json:
  mode: job
  result_surface: review_detail | artifact_preview  # 按 unit_type 决定
  supports_inline_edit: false
  history_mode: runs

# skill_versions 表（database_pg.py:303-346）
runtime_adapter: clinical_case      # 触发 launch_contract_service._resolve_runner_scope → "case"
runtime_mode: (空)                   # 不是 chat / deep_agent_workspace
reasoning_schema_json: <由 blueprint compiler 产出>
section_schema_preset: inpatient_cn_v2 或 clinical_pharmacy_v1  # 见 §F
facts_contract_preset: clinical_pharmacy_facts_v1  # 见 §F
method_source_doc_id: <UUID — 必填，指向上传的指南/制度 PDF>
method_compile_hash: <SHA-256 of reasoning_schema_json + mappings snapshot>
method_version: <semver>
```

publish 钩子必须校验以上全部字段；任一缺失或与路由契约冲突（例如 domain_engine=clinical 但 runtime_adapter=deep_agent），拒发版本。

`validate_launch_contract` + `_resolve_runner_scope`（`launch_contract_service.py:139-151`）已经实现了上述路由判定，不需要改；**只需要让 publish 流程强制 canonical 契约**，以及修任何把这批 skill 默认推成 general 的遗留路径。

---

## D. 阶段划分与 gating

### Phase 0 — 材料就绪（1 周，不可跳过）

没有 Phase 0 的材料，Phase 2/3 的验收无法成立。这些是 gating item，不是开放问题。

| 项 | 负责 | 交付物 | 验收 |
|---|---|---|---|
| pilot 病种选择 | 用户 + 研发主导讨论 | 1 个病种+适用 skill 范围，3 个候选见 §D.Phase1 | 一句话声明 + 理由 |
| 源文档清单 | 药学专家 | 3-5 份权威指南/院内制度 PDF（已脱敏、可上传）| 文件 + 版本 + 条款级可引用 |
| 脱敏病历样本 | 医院信息科 + 合规 | 5-10 份真实病历 PDF，脱敏责任人签字 | 文件 + 脱敏记录 + 样本多样性说明（覆盖至少 3 类科室 / 2 种复杂度）|
| 评审药师名单 | 用户确认 | 2-3 位药师（至少 1 位主任药师），独立评审避免共识污染 | 姓名 + 专业方向 + 可承诺时长 |
| 评审 rubric | 研发 + 药师共同起草 | Markdown rubric：5 个指标、每个 1-5 分评分细则、举例 | 2 位药师盲评 3 份 fixture 的 kappa ≥ 0.6 |

**Phase 0 不通过 → 停。** 不要先做工程，后面找不到数据/人就会整体打回。

### Phase 1 — Pilot 域选择 + Triple Gap Study（1-2 周）

#### D.1.1 Pilot 候选

| 候选 | Excel 内 skill 数 | 优势 | 风险 |
|---|---|---|---|
| **A. 抗菌药物治疗性应用点评** | ~10（#14、#23、#37、#76、#87、#95、#125、#189、#196、#210）| 指南明确（卫健委《抗菌药物临床应用管理办法》、Sanford、Uptodate）；结构化判断（适应症/品种/剂量/疗程）；医学意义大；二院强关注专项 | 剂量调整涉及肝肾功能推导，facts gap 可能暴露 |
| **B. 心内科多重用药相互作用** | ~5（#1、#79、#184、#190）| Micromedex/Lexicomp 规则明确；输出结构清晰（警报级/药物对/机制/建议）| DSL 表达 N×N 药物对阵表，blueprint 当前不支持 loop_over，强烈暴露 DSL gap |
| **C. 老年患者 STOPP/START 筛查** | ~8（#56、#61、#64、#69、#75、#91、#111、#124）| 规则集丰富（STOPP v2 80+ 条、START 30+ 条），是 DSL 压力测试理想场景 | 规则 100+ 手工 blueprint 化成本高；facts 需要 comorbidity + medication + ADL 多域 |

**推荐 A**：结构化最强、指南来源最清晰、对 facts_contract 的压力中等（肝肾功能是临床药学共用前置，不是抗菌药独有），给后续 family 的基建复用价值最高。

B/C 可作为 Phase 5 第二/第三批。

#### D.1.2 Triple Gap Study

选定 pilot 后，**在开任何代码之前**，手工完成三项 gap study：

**1) Facts Gap Study**
- 从 pilot 的 3-5 份源文档提取"推断需要哪些 patient_facts 字段"
- 对照当前 `extract_patient_facts.py` + `chart_qc_inpatient_v1` 实际产出字段
- 产出 `tasks/gap-studies/facts-gap-2026-04-{date}.md`：每字段标 `{name, path, required_for, current_extractable: yes/partial/no, action}`
- 判断是否需要新建 `clinical_pharmacy_facts_v1` preset（预期：是）

**2) Section Gap Study**
- 用 pilot 的 5 份脱敏病历跑 `build_document_scan_bundle` 当前版本
- 对照 pilot skill 需要读的章节（长期医嘱单、临时医嘱单、体温单、检验报告、病程记录等）
- 产出 `tasks/gap-studies/section-gap-2026-04-{date}.md`：每 section 标 `{type, needed_by_rules, preset_identifiable: yes/partial/no, action}`
- 判断是否需要 `inpatient_cn_v2`（预期：是，细化医嘱分类 + 报告分类）

**3) DSL Gap Study**
- 从 pilot 选 3-5 个 skill，**以源文档为依据**手工写 BlueprintIR YAML
- 跑现有 `compile_blueprint(ir)`，记录 warnings 和编译失败
- 产出 `tasks/gap-studies/dsl-gap-2026-04-{date}.md`：列出 blueprint schema 不能表达的能力
- 预期缺口：`loop_over`（N×N 药物对）、`derived_fact`（eGFR 计算写回 patient_facts）、`conditional_applies_when`（按 patient state 分支）、`checkpoint_sequence`（Naranjo 多步）

**Phase 1 gate**：3 份 gap study 文档齐全 + 至少 1 位药师评审 pilot 病种的 skill 边界。

### Phase 2 — 基建补齐 + Blueprint Normalizer（2-3 周，部分可并行）

Phase 1 gap studies 的结论直接驱动 Phase 2 工作项。按优先级：

#### D.2.1 Canonical contract 执行（1-2 天）

- 在 `skill_service.publish_version` 加入 canonical 契约校验（见 §C）
- 增加迁移标记字段 `migrated_from_excel_row`（可选，审计用）
- `profile_router.py` 不改（当前语义正确；让 skill 走 medical pipeline 的正确做法是让它成为 medical_strict + clinical_case，而不是放开 general_flexible 路由）

#### D.2.2 Facts contract 扩展（基于 Facts Gap Study，3-5 天）

- 新建 `backend/app/chart_platform/presets/facts_contracts/clinical_pharmacy_facts_v1/manifest.json`
- 字段覆盖：`lab_results.creatinine`、`lab_results.egfr`、`lab_results.alt`、`lab_results.ast`、`lab_results.albumin`、`lab_results.platelet_count`、`lab_results.wbc`、`vitals.body_weight`、`vitals.height`、`vitals.bsa`、`liver_function.child_pugh_grade`（派生）、`renal_function.crcl`（派生）、`allergies[]`、`medications[]`（扩展字段：indication、start_date、route、dose_mg_per_day）、`comorbidities[]` 等。**最终清单由 Facts Gap Study 决定**
- 扩展 `extract_patient_facts.py`：
  - 关键字段切换为 `llm_client.call_structured` + Pydantic schema（regex 对自由文本数值抽取稳定性不够）
  - 派生字段：eGFR、CrCl、BSA、Child-Pugh 按源字段可用时自动计算，计算公式版本化登记
  - 缺字段返回 `{value: null, reason: "source_missing" | "parse_failed" | "multiple_candidates"}`
- `mappings.py` 的 `FACT_NAME_MAP` 同步扩展；`test_blueprint_compiler.py::TestMappingConsistency` 全绿
- 新增 `backend/tests/unit/test_clinical_pharmacy_facts_extraction.py`：用 pilot 的 5 份脱敏病历做 regression 基线

#### D.2.3 Section taxonomy v2（基于 Section Gap Study，3-5 天）

- 新建 `backend/app/chart_platform/presets/sections/inpatient_cn_v2.json`，**不热改 v1**
- 补 gap study 列出的 section types：长期医嘱单、临时医嘱单、体温单、心电图检查单、超声检查报告单、医学影像检查报告、护理记录细化等
- Feature flag：`SECTION_PRESET_V2_ENABLED=false`（默认关闭）；pilot skill 在 `skill_versions.section_schema_preset` 显式指定 v2 时才用 v2
- 兼容策略：v1 继续被 chart QC 和其他 existing skill 使用；v2 仅新迁移的 pilot skill 使用；两版本并存 2-3 个月后根据反馈决策是否废弃 v1
- 同步更新 `mappings.py` 的 `SECTION_NAME_MAP`，允许按 preset 切换
- 回滚路径：`skill_versions.section_schema_preset` 改回 `inpatient_cn_base_v1` 即回滚单 skill；整体回滚靠 feature flag
- `test_blueprint_compiler.py::TestMappingConsistency` 对 v2 也跑一遍

#### D.2.4 Blueprint schema 扩展（基于 DSL Gap Study，按需，2-5 天）

只实现 gap study 证实 pilot 必需的扩展。保守估计需要：

- `ClinicalLineIR.loop_over: Optional[str]`（例如 `"medications[*]"`）→ 编译期展开成逐项 checkpoint
- `ClinicalLineIR.pairwise: bool`（搭配 loop_over）→ 展开成 N×N
- `unit_type: "derive_fact"`（派生事实 unit），输出写回 `state.patient_facts`，供后续 unit 使用
- `applies_when` 结构化条件已存在（`schema.py:10-16`），仅需补 fact_path 引用支持

每个扩展同步：
- `backend/app/blueprint/schema.py` + `parser.py` + `compiler.py`
- `mappings.py` drift guards
- `test_blueprint_compiler.py` 新增 10+ 用例
- `run_reasoning_units.py` 运行时支持（loop 展开、derive_fact 写回）

**如果 gap study 显示 pilot 不需要某项扩展，不做**。避免预投。

#### D.2.5 Blueprint Normalizer（归一化层，3-5 天）

- 新增 `backend/app/services/blueprint_normalizer/`
  - `sources.py`：输入源管理（源文档 PDF + 可选 Excel row + 可选药师口述纪要）
  - `extract.py`：LLM 调用（`llm_client.call_structured`），从源文档中抽出 `ClinicalLineIR` 列表草稿；**强制引用源文档的具体条款位置**（章节/页码/段落 id）
  - `align.py`：把 Excel row（如果用户提供了）与源文档结果交叉校验：Excel 给出的 review_goal / output 结构应与源文档推导结果一致，冲突时以源文档为准，差异落 warning
  - `validate.py`：调用 `mappings.py` 的白名单，section_role / fact_path 必须存在；不存在时返回给人审阅
  - `submit.py`：产出 YAML，提交给已有 `POST /chart-studio/blueprints/compile`（`chart_studio.py:1441`）
- 关键约束：
  - **来源文档是主输入**。没有源文档，normalizer 拒绝产出
  - Excel row 是辅助对齐参考；只有 Excel 没有源文档的 skill，normalizer 要求先上传源文档
  - 每个 clinical_line 必须关联 `source_doc_id + anchor`（页码/段落），落库为 `method_source_doc_id`
  - 输出 blueprint YAML 中 `blueprint_version` = source doc hash 的前 8 位，保证可追溯
- 新增 `backend/app/api/v1/blueprint_normalizer.py`：`POST /blueprints/normalize/preview`、`POST /blueprints/normalize/commit`
- 新增 `backend/tests/unit/test_blueprint_normalizer_extract.py`、`test_blueprint_normalizer_align.py`（mock LLM）
- 新增 `backend/tests/integration/test_normalizer_to_compile_pipeline.py`：对 1 份真实指南 PDF + 1 份 Excel row，跑完整 normalize → compile，断言输出 reasoning_schema 非空且通过现有 `validate_reasoning_schema`

#### D.2.6 Evidence binding policy 调整（2-3 天）

- `bind_evidence.py` 新增 `evidence_kind` 字段：`case_chunk | kb_chunk | derived_fact | calculation`
- `derived_from_facts` kind 的 finding 豁免 "无 chunk citation → blocked"（`apply_guardrails.py` 同步改）——但必须引用 `patient_facts.<path>` 作为证据
- `_chunk_priority` 加 `clinical_context` 维度：
  - `judgment_type=renal_dosing | hepatic_dosing | dose_calculation` → case chunk 含"肌酐/eGFR/ALT/AST/体重"加权 +0.6（超过 KB 加权）
  - `judgment_type=indication | contraindication` → KB chunk（指南/说明书）加权保持不变
- `clinical_context` 由 reasoning_unit 声明，compiler 从 blueprint 的 `judge` 字段推断（hint 机制）
- 单测覆盖 4 种 judgment_type × case/kb 优先级

#### D.2.7 观测基建（1-2 天）

- `run_summary_audit` / `method_audit` 表新增字段：`evidence_citation_count`、`blocked_reason`、`insufficient_info_reason`、`method_compile_hash`、`method_source_doc_id`
- Grafana 或 PG view：`v_method_run_quality`（近 7 天 runs 的证据充分性、blocked 比例、平均 latency、错误分布）
- `frontend/src/app/(admin)` 加 `/method-audit` 页面展示 view

### Phase 3 — Pilot 打样 + 专家评审（2-3 周）

- 用 Phase 2 的 normalizer + compiler，对 pilot 病种的 3-5 个 skill 做 end-to-end
- 每个 skill 流程：源文档 upload → normalize preview → 药师修订 blueprint → compile → publish → 跑 5-10 份脱敏病历 → reviewer 盲评
- Reviewer 用 Phase 0 rubric 打分，2 位 reviewer 独立打分后计算 kappa
- 发布 3 轮迭代：
  - 轮 1：首次跑通，记 baseline 指标
  - 轮 2：根据 reviewer 反馈修 blueprint / 扩 facts / 调 evidence policy，重跑
  - 轮 3：若达门槛则 pilot 通过，否则 root-cause 分析决定是否继续或回退 pilot 选择
- **硬门槛（全部达标才算 Phase 3 通过）**：
  - Thinking Consistency ≥ 90%（AI 每个 finding 能追溯到 blueprint 的哪条 clinical_line + checkpoint）
  - Evidence Sufficiency ≥ 80%（非 insufficient_info findings 有 ≥ 1 条高置信证据；证据来源可以是 case_chunk、kb_chunk、derived_fact、calculation）
  - Expert Agreement Cohen's kappa ≥ 0.7（AI finding 严重级 vs 药师判定）
  - 严重误报率 ≤ 10%（"警戒/拦截"级 finding 中药师判定为无临床意义的比例）
  - 无证据 blocked 比例 ∈ [5%, 40%]（0 说明 guardrail 形同虚设，>40% 说明证据不足/facts 抽取不稳过度保守）

### Phase 4 — 基础设施收尾（与 Phase 3 部分并行，1-2 周）

- Method Studio UI：Document-first pipeline 串起来（上传、解析、distill preview、人工校核、publish），复用 `chart-workbench-guided-skill-creation-design-v2-2026-04-17.md` 的组件
- Reviewer 后台：blueprint/schema diff viewer、run 结果 inline 标注、rubric 打分表
- 审计字段 E2E 贯通：`method_source_doc_id`、`method_compile_hash`、`evidence_citations` 在前端 reviewer 页面可查可导
- 执行配置化：`DOCUMENT_SECTION_LLM_CLASSIFIER_ENABLED`、`SECTION_PRESET_V2_ENABLED`、`CLINICAL_PHARMACY_FACTS_V1_ENABLED`、`EVIDENCE_BINDING_POLICY_V2_ENABLED` 四个 feature flag，分别 pilot 环境开启，生产默认关闭直到 Phase 3 达标

### Phase 5 — 按 skill family 扩展（Phase 3 通过后启动）

- **每个新 family 都重跑 Phase 1 的 Triple Gap Study**（facts/section/DSL），不假设已有基建够用
- 推荐顺序：
  1. 抗菌药点评（pilot 本身）
  2. 心内科多重用药相互作用（压 DSL loop_over）
  3. 老年 STOPP/START（压 DSL 规则集规模）
  4. 入院评估（facts_contract 使用广度验证）
  5. 用药教育（`unit_type=education` 的 artifact_preview 路径验证）
  6. ADR 因果评估（Naranjo → 验证 checkpoint_sequence 扩展）
  7. 其他 family
- 每 family 独立通过同套硬门槛才算 done
- **不追求 219 全覆盖**。如果某个 family 在 gap study 阶段发现 DSL/facts 扩展代价过大，或指南依据不充分，该 family 留 chat 或独立 Analytics 模块

---

## E. 验收（整体）

### E.1 Phase 3 单病种 pilot 通过门槛

见 §D.Phase3 硬门槛五项。

### E.2 Phase 5 每 family 通过门槛

与 Phase 3 同，且：
- 源文档绑定完整率 100%（每个 skill 都有 `method_source_doc_id`）
- Method audit 字段完整率 100%
- 至少 2 位 reviewer 参与 rubric 打分

### E.3 观测指标（持续）

- `v_method_run_quality` 仪表板每周 review
- 编译失败率、dry-run 失败类型分布
- 证据不足 blocked 比例趋势
- 专家退回原因分布

---

## F. 资产清单

### F.1 Preset（versioned，不热改）

- `backend/app/chart_platform/presets/sections/inpatient_cn_v2.json`（Phase 2 新增）
- `backend/app/chart_platform/presets/facts_contracts/clinical_pharmacy_facts_v1/manifest.json`（Phase 2 新增）
- 原有 `inpatient_cn_base_v1` + `chart_qc_inpatient_v1` 保留，chart QC 继续用

### F.2 新增代码模块（按阶段）

**Phase 2**：
- `backend/app/services/blueprint_normalizer/{__init__,sources,extract,align,validate,submit}.py`
- `backend/app/api/v1/blueprint_normalizer.py`
- `backend/app/llm/prompts/normalizer_extract_clinical_lines.md`
- `backend/tests/unit/test_blueprint_normalizer_*.py`
- `backend/tests/integration/test_normalizer_to_compile_pipeline.py`
- `backend/tests/unit/test_clinical_pharmacy_facts_extraction.py`

**Phase 2 修改**：
- `backend/app/graph/nodes/extract_patient_facts.py`（LLM 化关键字段 + 派生字段）
- `backend/app/graph/nodes/bind_evidence.py`（evidence_kind + clinical_context）
- `backend/app/graph/nodes/apply_guardrails.py`（derived_fact 豁免）
- `backend/app/blueprint/{schema,parser,compiler,mappings,validator}.py`（按 DSL gap study 结论选择性扩展）
- `backend/app/services/skill_service.py`（publish_version 加 canonical 契约校验）
- `backend/app/core/database_pg.py`（audit 字段扩展）
- `backend/app/services/launch_contract_service.py`（如有需要修 canonical 推断）

**Phase 4**：
- `frontend/src/app/(admin)/method-studio/*`（Document-first pipeline UI）
- `frontend/src/app/(admin)/method-audit/*`（审计查询页）
- `frontend/src/app/(admin)/reviewer/*`（rubric 打分界面）

### F.3 Fixture 与样本

- `storage/method-pilot/source-docs/<pilot>/`：Phase 0 上传的源文档
- `storage/method-pilot/sample-cases/<pilot>/`：Phase 0 脱敏病历
- `backend/tests/fixtures/method-pilot/canonical-state-<pilot>.json`（3 份 canonical + 1 份 adversarial，供 dry-run 和单测）

### F.4 文档

- `tasks/gap-studies/facts-gap-2026-04-{date}.md`（Phase 1）
- `tasks/gap-studies/section-gap-2026-04-{date}.md`（Phase 1）
- `tasks/gap-studies/dsl-gap-2026-04-{date}.md`（Phase 1）
- `tasks/method-pilot-rubric-2026-04-{date}.md`（Phase 0）
- `tasks/clinical-pharmacy-method-pilot-2026-04-17-v2.md`（本文件）

---

## G. Step 4 v2：脚本能力决策（重写论证）

v1 用关键词计数，分类不稳定。v2 按 **任务能力分层** 重分类：

| 能力分层 | 定义 | 219 中命中数 | workbench 是否需要脚本 |
|---|---|---|---|
| L0 纯算术 | 加减乘除、比较、枚举判断 | ~200 | 否（LLM 原生够） |
| L1 临床公式 | CrCl/eGFR/BSA/BMI/Child-Pugh/QTc/Naranjo 等公式化计算 | ~80 | 否（通过 `unit_type=derive_fact` 固化公式即可，Phase 2 基建） |
| L2 单病例规则集 | DDI 对阵、STOPP/START、适应症/禁忌匹配 | ~60 | 否（`loop_over` + `pairwise` + `applies_when` 可表达） |
| L3 跨病例统计 | PRR/ROR/贝叶斯、中位值对比、队列漂移 | ~4（#48/112/142/217）+ DRG 2 | **是** —— 但属于独立 Analytics 模块，不进 skill 框架 |
| L4 文件导出 | xlsx/pdf/docx 附件产出 | 0（Excel output_prompt 未明确要求）| 出现需求时再设计 generate_report post-processor，不靠 skill 内部脚本 |
| L5 外部依赖 | 调外部 API（PubMed、Micromedex live query）| 少数 case report skill 模糊提到 | 走 KB 同步机制，不是 skill 内部 |

**结论**：L0-L2 不需要脚本能力，完全可以靠 DSL 扩展 + facts 派生覆盖；L3 以上数量小且职责独立，不应塞进 skill 框架。

**保留触发条件**：如果 Phase 5 扩展中发现某 family 有 > 10 个 skill 落在 L3+，且业务必须，重新评估。目前否。

---

## H. 风险、回滚、观测

### H.1 核心风险

| 风险 | 触发条件 | 缓解 |
|---|---|---|
| Phase 0 材料不齐（脱敏病历/reviewer/源文档任一）| 药学专家资源或合规流程没就绪 | **Phase 0 不通过不开 Phase 1**；这是硬 gating |
| pilot 病种选错（抗菌药 facts gap 过大）| Facts Gap Study 显示 > 30 个字段需要扩展 | Phase 1 gate 时换候选 B / C |
| Blueprint schema 扩展爆炸（Phase 2.4 一发不可收）| DSL gap 项 > 5 个，且彼此耦合 | 只做 pilot 必需的，不做"为未来考虑的" |
| LLM normalizer 幻觉源文档条款 | prompt 设计不严格，LLM 捏造条款引用 | 强制引用"页码+段落 id"，可机械核对；normalizer 输出必须被药师审阅通过才 commit |
| Expert kappa 不达标（< 0.7）| pilot 跑完 3 轮仍然不一致 | root-cause：rubric 不清？blueprint 缺步骤？facts 不准？证据 miss？分别有不同补救 |
| Section v2 / facts_contract v1 上线挤压 chart QC | schema 改动引起回归 | feature flag + preset 版本化 + 每 PR 跑 chart QC 回归 baseline |

### H.2 回滚

每个 Phase 可独立回滚：
- Phase 2 基建：feature flag 关闭 → 回到当前 workbench 状态
- Phase 3 pilot 发布：skill draft 化、revoke publish → 不影响线上
- Phase 4 UI：前端独立发布，可下线单页
- Phase 5 每 family：独立 skill 集合，单独 revoke

### H.3 观测（上线后必需）

- Grafana / PG view：`v_method_run_quality`
- 指标：编译成功率、dry-run 失败类型分布、retrieval 命中率、blocked 比例、专家退回原因分布、平均 run latency、facts 抽取缺失率（按字段）
- 告警：blocked 比例突增（> 60%）或 facts 缺失率突增（> 50%）触发企微告警

---

## I. 里程碑与时间表

| Phase | 时长 | gating 交付物 |
|---|---|---|
| Phase 0 | 1 周 | 材料清单 + rubric + pilot 病种确认 |
| Phase 1 | 1-2 周 | 三份 gap study md + 药师认可的 pilot 边界 |
| Phase 2 | 2-3 周 | 基建 + normalizer + evidence policy v2，全部 feature flag 门控 |
| Phase 3 | 2-3 周 | 3-5 个 pilot skill 通过硬门槛（kappa/thinking/evidence/fp/blocked）|
| Phase 4 | 1-2 周（与 Phase 3 并行） | Method Studio + 审计 + Reviewer UI |
| Phase 5 每 family | 2-3 周/family | 该 family 所有 skill 通过同硬门槛 |

**pilot 完整闭环**：8-12 周。  
**不做保证全量 219 接入的承诺**——家族级推进节奏由硬门槛决定，而非排期倒推。

---

## J. 仍需用户决策的问题（Phase 0 必须关闭）

1. **pilot 病种 A/B/C 三选一**——推荐 A（抗菌药），最终由药学专家决定
2. **源文档能拿到哪些版本**：卫健委抗菌药物临床应用管理办法、院内抗菌药物管理细则、Sanford 年度指南、《抗菌药物临床应用指导原则》等；需要清单 + 脱敏可用性确认
3. **脱敏病历 5-10 份的来源**：二院还是其他？脱敏责任方？合规材料？
4. **2-3 位 reviewer 药师名单**：姓名、资质、可投入时长
5. **rubric 评分细则**初稿谁起草：研发+药师联合，起草周期 3 天
6. **canonical 契约是否要起一个新 `execution_profile` 值**（如 `clinical_pharmacy_strict`）以示与 chart QC 的 `medical_strict` 区分；或共用 medical_strict（更简单，推荐共用）
7. **Phase 5 的 family 推进顺序**（第二批是 B 心内科多重用药还是 C 老年 STOPP/START）

---

## K. 本 plan 与既有文档的关系

- **遵从**：`00_READ_FIRST_FOR_CODER_CLAUDE.md:7-12`（Document-first + 单病种深打样 + 审计字段）、`METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:38-72`（Method Studio/Runtime 双轨 + 成功指标）
- **复用**：`tasks/reasoning-unit-design-2026-04-06.md`（reasoning_unit DSL 基础）、`tasks/chart-workbench-guided-skill-creation-design-v2-2026-04-17.md`（Method Studio UI 组件 / wizard 设计）、`tasks/llm-section-classifier.md`（section 识别 opt-in 机制）
- **取代**：`tasks/erhospital-219-skills-workbench-onboarding-2026-04-17.md`（v1）—— 保留供对照，不实际执行
- **相关但独立**：跨病例 Analytics 模块（L3 能力）—— 未来独立 task，不在本 plan

---

## L. Review / Lessons（待回填）

- Phase 0 通过后回填：材料就绪实际耗时、pilot 病种最终选择及理由
- Phase 1 通过后回填：三份 gap study 关键发现、与预期偏差
- Phase 3 通过后回填：硬门槛五指标实际值、未达标根因、修复方式
- Phase 5 每 family 完成后回填：复用了哪些基建、新增了哪些扩展、工作量对比 pilot
