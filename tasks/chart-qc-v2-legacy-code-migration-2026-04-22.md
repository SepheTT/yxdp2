# 旧代码去留决策 + 迁移顺序

> 日期：2026-04-22（第二版：起点态建模修订）
> 范围：**仅旧代码迁移判断**。不重讨论目标态（见另四份文档）。
> 关联：
> - `chart-qc-v2-foundation-redesign-2026-04-22.md`（总蓝图）
> - `chart-assets-db-model-2026-04-22.md`（数据资产层）
> - `formal-vs-content-qc-execution-2026-04-22.md`（执行分流）
> - `finding-source-review-ui-2026-04-22.md`（复核 UI）
>
> **第一版修订说明**：初版把 `deep_agent_tool_runtime_service` 误判为 QC 主链、把 `inpatient_cn_base_v1.json` 误判为规则混载荷、把 `skill_kind='chart_qc'` 当成切流维度——三处起点态都错了。本版以仓库真实接线点为准重写。

---

## 0. 设计边界

- **只做去留判断**，不画新架构。
- **先核实仓库真实状态**，不基于方案文档里漂移的符号做决策。
- **判断空间（五选一）**：保留不动 / 短期止血 / 抽离成新模块 / 长期废弃 / 立即禁止继续扩展。
- **每项输出**：现状（grep 可验）、判断、原因、风险、替代、迁移步骤、验收。

---

## 0.1 前置依赖声明（不存在即 P0 前置任务）

以下对象在方案文档里被引用，但**当前仓库中尚不存在**。本迁移稿**不默认它们已存在**；依赖它们的步骤明确标为"需先落地该对象"。

| 对象 | 当前状态 | 被引用处 | 本稿定位 |
|---|---|---|---|
| `qc_projection_manifest` 表 | 仅设计稿中定义 | `formal-vs-content-qc-execution §6.5.2b` | **步骤 6 的子任务**：新 compiler 上线前必须先建表 |
| `qc_finding` / `qc_evidence` / `qc_run` / `qc_finding_targets` 等新 DB 对象 | 仅设计稿中定义 | `chart-assets-db-model §2/§3` | **步骤 6-7 的前置**；DDL 在 chart-assets 里，本稿仅引用 |
| `qc_finding_feedback` 表 | 仅设计稿中定义 | `finding-source-review-ui §6.1` | **与本稿无直接依赖**，UI 工作流单独推进 |
| `qc_evidence_anchor_miss` 表 | 仅设计稿中定义 | `finding-source-review-ui §5.4.1` | **与本稿无直接依赖** |
| `qc_projection.py` / `qc_report/compiler.py` / `qc_verifier/rule_gate.py` 等新模块 | 不存在 | `foundation-redesign §11.2` 新包目录 | **本稿步骤 3-6 的产物** |
| `qc_report/compiler.py` **三 symbol**：`_assemble_report(inputs)` / `compile_report_from_state(state)` / `compile_report_from_run(qc_run_id, conn)` | 不存在 | 本稿 §2.10 | **步骤 6 的子任务**；双入口共享 assembler 是 canonical contract，混用两入口即视为违规 |
| **`build_report_inputs` LangGraph 节点** + `GraphState.report_inputs: ReportInputs \| None` 字段 | 不存在 | 本稿 §2.10 | **步骤 6 的子任务**；`compile_report_from_state` 的上游生产者，无此节点 `from_state` 无法运行 |
| **`projection.py` 写 qc_* 表能力**（`qc_run` / `qc_finding` / `qc_evidence` / `qc_finding_targets` / `qc_projection_manifest` 的 INSERT/UPSERT 链）| 不存在 | 本稿 §2.10 步骤 (d) | **步骤 7 的子任务**；没有它 `compile_report_from_run` 永远读不到数据、P1 backfill 无法落地。**W1 阶段就必须同时写 qc_\* 和 legacy 两套**，不能只写 legacy |
| **`state['chart_qc_projection_status']`** 字段 + `_persist_findings(..., is_fallback: bool)` 的 keyword 参数 | 不存在 | 本稿 §2.10 / §4 步骤 7 | **步骤 7 的子任务**；bypass 三条件判定依赖 `projection_status`；异常路径走 `is_fallback=True` 显式跳过 bypass |
| `qc_rules/loader.py::load_active_catalog` + `augment_skill_bundle`（**方案 A：live 桥接器**） | 不存在 | 本稿 §2.3b | **步骤 5 的子任务**；只解决灰度正式态；shadow 比对要另一个产出机制 |
| `qc_rules/shadow_evaluator.py` + `evaluate_shadow_catalog` LangGraph 节点（**方案 B：shadow 产出机制**）| 不存在 | 本稿 §2.3b | **步骤 5 的子任务**；没有它，shadow 阶段"A/B"只有 live 一侧结果，jaccard 指标成空转 |
| `storage/qc_catalog_shadow/<review_run_id>.jsonl`（P0 sidecar）/ `review_runs.derived_views_json.chart_qc_review.shadow_catalog_findings` 字段 | 不存在 | 本稿 §2.3b | shadow 结果落盘路径 |
| `scripts/qc_catalog_ab.py` | 不存在 | 本稿 §2.3b | live vs shadow 对齐 + jaccard 报告 |

---

## 1. 当前仓库真实锚点核对表

### 1.1 错名对齐（方案文档历史引用 → 真实符号）

| 旧文档引用 | 仓库真实状态 | 建议引用 |
|---|---|---|
| `document_section_llm_enricher.py` | **不存在** | `backend/app/services/document_section_llm_classifier.py`（subtype 判别）+ 待新建 `backend/app/chart_parser/subtype_router.py` |
| `_apply_single_enrichment` | **不存在** | pure function `subtype_router.route_subtype()`，写入由编排层做 |
| `api/v1/chat.py::_start_skill_run` | **不存在** | 真实入口链：`api/v1/skill_runs.py::create_skill_run_endpoint` → `skill_run_router_service.py::create_skill_run` / `create_skill_run_stream` → `create_review_queued`（case 分支）|
| `skill_kind='chart_qc'`（切流维度）| **不存在**。`skills.skill_kind` 列存在但取值不是 `chart_qc` | **真实切流维度**：`runner_scope='case'` + `capability_type='chart_qc'` + `applicable_review_type='chart_qc_case_review'` + `execution_profile='medical_strict'` |

### 1.2 QC 主链真实接线（按 workflow.py 的有向边 grep 验证）

`backend/app/graph/workflow.py` 的 `add_node` / `add_edge` / `add_conditional_edges` 是活跃链路的唯一真相。**仅仅节点文件存在不等于在主链上**。

| 层 | 真实承载 |
|---|---|
| HTTP 入口 | `api/v1/skill_runs.py::create_skill_run_endpoint` + `api/v1/reviews.py` |
| Router | `skill_run_router_service.py::create_skill_run(_stream)`：在 line 679-681 先调 `_resolve_runner_scope(skill)`；若 `== 'general'` → `_create_general_skill_run()` 直接返回；否则 → `_build_case_review_request` → `create_review_queued` |
| Case Review 执行 | `review_service.py::create_review_queued` → arq worker → LangGraph workflow |
| LangGraph **活跃节点**（按 `add_node` 出现顺序） | `ingest_case` → `blocked_ingest` \| `parse_pdf` → `chunk_and_index` → `extract_patient_facts` → `extract_clinical_facts_v1` →[blocked?]→ `blocked_structured_facts` \| `load_skill_version` →[blocked?]→ `blocked_skills` \| `build_document_sections` → `build_extension_facts` → `derive_skill_views` →[cond]→ `run_reasoning_units` → `run_skill_reasoning` → `retrieve_evidence` →[blocked?]→ `blocked_kb` \| `bind_evidence` → `assess_findings` → `postprocess_findings` → `aggregate_findings` → `generate_report` → `finalize` → END |
| LangGraph **未接线的节点文件**（存在但未 `add_node`）| `gate_rules.py` / `pre_retrieve_kb.py` / `strategy_review.py` / `structured_reasoning.py` / `run_rule_engine.py` / `audit_persist.py`。**不能**作为迁移锚点 |
| **不存在的节点文件**（方案稿里曾提及）| `apply_guardrails.py`（从来没有这个文件）|
| 报告落库（workflow 级副作用，**不在单一节点**）| <br>• `workflow.py::_persist_findings(state)`（line 300）：`INSERT INTO findings` (line 320) + `INSERT INTO evidence_links` (line 347) + `UPDATE review_runs SET aggregated_findings_json = ..., missing_facts_raw_json = ...` (line 378)<br>• `_persist_findings` 被调两处：line 174 和 line 296<br>• `finalize_run.py::node_finalize`（line 209）：`UPDATE review_runs SET derived_views_json = ...` |

### 1.3 概念单元 → **活跃**承载对照（只列在主链上真的起作用的文件）

| 历史概念 | 真实活跃承载 | 非活跃（禁止锚到这里）|
|---|---|---|
| P0a smart guard | 分散在：`bind_evidence.py`（evidence 绑定过滤）/ `postprocess_findings`（`finding_postprocess.py`）/ `assess_findings_with_llm.py`（LLM 验证）/ `retrieve_evidence.py::_ensure_source_coverage`（line 325）。初版锚到 gate_rules + apply_guardrails 错了 | `gate_rules.py`（未接线）/ `apply_guardrails.py`（不存在）|
| P0b fission | **QC 主链里不存在**（LangGraph 是 deterministic，主链边里无 retry/revise loop）。fission 只存在于 `deep_agent_tool_runtime_service`（general/chat Skill 用），与 case review 无关 | N/A |
| coverage tracking | `retrieve_evidence.py::_ensure_source_coverage`（line 325 + line 942）+ 同文件 `evidence_coverage_low` 警告（line 1073+）+ `run_skill_reasoning.py::_apply_coverage_recovery`（line 317）+ `coverage_recovery_mode` / `coverage_recovery_applied` 事件（line 441/467）。初版锚到 strategy_review 错了 | `strategy_review.py`（未接线）|
| P1 compiler | **分三层**：<br>• 节点层：`aggregate_findings.py` + `generate_report.py`<br>• workflow 副作用层：`workflow.py::_persist_findings`（line 300，写 findings / evidence_links / aggregated_findings_json / missing_facts_raw_json）<br>• finalize 层：`finalize_run.py::node_finalize`（line 209，写 derived_views_json）<br>初版只锚到三节点、漏了 workflow 级副作用和 finalize 写入 | `strategy_review.py` / `audit_persist.py`（未接线）|
| `derive_skill_views` | 已在活跃链路里（`build_extension_facts → derive_skill_views`，在 reasoning 之**前**），是 skill 运行时视图派生，**不是**最终报告 compiler。初版把它纳入 compiler 范围也不精确 | —— |

---

## 2. 逐条迁移判断

### 2.1 `document_section_llm_enricher.py`

| 项 | 内容 |
|---|---|
| 现状 | **不存在**。真实符号 `document_section_llm_classifier.py` |
| 判断 | **5. 立即禁止继续扩展**（以该名字）|
| 原因 | 错名引用会让新人搜不到，或在分支上重建同名模块造成双轨 |
| 风险 | 低（文档层）；中（认知层）|
| 替代 | `document_section_llm_classifier.py` + 新建 `chart_parser/subtype_router.py`（四层 cascade）|
| 迁移步骤 | (a) 所有 `tasks/*.md` 引用改为真名（已做）。(b) 新 subtype 判断**不允许**新建 `*_enricher.py`；一律 `subtype_router.py`。(c) code review checklist 加硬规则 |
| 验收 | `grep -r "document_section_llm_enricher" backend/app/` 零命中（不检 `tasks/`——设计稿里为了对齐历史错误会保留反向引用说明）|

### 2.2 `_apply_single_enrichment`

| 项 | 内容 |
|---|---|
| 现状 | **不存在**。历史方案里代表 "LLM 反复 write/merge/retry/fission" 的函数名 |
| 判断 | **5. 立即禁止继续扩展** |
| 原因 | 该心智模型若被视为合法，会在新代码里重建 retry loop；但 LangGraph 主链本身就是 deterministic，不需要这种模式 |
| 风险 | 高（若新人视其为合法模式会带回 retry loop）|
| 替代 | `subtype_router.route_subtype(doc) -> SubtypeAuditDTO` 纯函数；写入由编排层统一做 |
| 迁移步骤 | 在 `00_READ_FIRST_FOR_CODER_CLAUDE.md`（仓库最高优先级开发规范，见项目 CLAUDE.md 声明）加硬规则："subtype / section 判断函数必须是 pure function，禁止内部 write result file / retry loop / fission"；`CLAUDE.md` 做镜像或索引（指向 `00_READ_FIRST_FOR_CODER_CLAUDE.md` 对应章节）；code review checklist 把该规则设为阻塞项 |
| 验收 | 新增代码 code review 不放过内部写文件 + 含 retry 的 enrichment 函数 |

### 2.3 `inpatient_cn_base_v1.json`

| 项 | 内容 |
|---|---|
| 现状 | **存在**：`backend/app/chart_platform/presets/sections/inpatient_cn_base_v1.json`。真实内容是 **section schema preset**：顶层 `schema_id` / `schema_name` / `dedupe_window_chars` / `short_section_merge_threshold_chars` / `max_sections_per_batch` / `batch_category_keys` / `sections[]`；section 项只有 `section_type` / `checklist_category` / `semantic_roles` / `keywords` / `is_required` / `is_multi_instance`。**不是**规则混载荷 |
| 判断 | **1. 保留不动** |
| 原因 | 这份 JSON 的职责是 section 切分元数据，`build_document_sections` 等 LangGraph 节点依赖它。它**不是** formal/content/subtype 规则 catalog 的来源——初版把它当"拆三份"的源头是起点态建模错误 |
| 风险 | 低（若误拆会破坏 section 切分管线）|
| 替代 | 无。形式/内涵/subtype catalog 是**新增资产**（见下"派生结论"），不是从本 JSON 拆分 |
| 迁移步骤 | (a) **不动** `inpatient_cn_base_v1.json` 的结构与用途。(b) 新增 `qc_rules/catalog/formal_*.yaml` / `content_*.yaml` 作为规则 catalog；与本 JSON 并列、不互相引用。(c) 新增 `chart_parser/vocab/subtypes.yaml` 作为 subtype 词表；同样与本 JSON 独立。(d) 若未来 section schema 需要扩展字段（如每个 section_type 关联哪些 rule_family），走 `inpatient_cn_base_v2.json` 或平级 sidecar，不回填到 v1 |
| 验收 | `build_document_sections` 节点继续读 v1 JSON 无 regression；新 catalog 加载路径与 v1 JSON 无交叉引用 |

**派生结论（修订初版错误）**：规则 catalog 是**新增资产**，不是从 `inpatient_cn_base_v1.json` 拆出来的。医生 sign-off / shadow 运行 / A/B 比对的对象是新 catalog 的**建设**过程，不是拆分。

### 2.3b 新规则 catalog 到活跃主链的桥接（派生条目）

新 `qc_rules/catalog/*.yaml` 和 `chart_parser/vocab/subtypes.yaml` 是**新增资产**（见 §2.3 派生结论），但光有文件还不够——必须**明确它们如何进入活跃规则主链**（当前主链 = `load_skill_version` 从 `skill_versions` 表加载的 `skill_dsl_bundle / skill_meta_bundle`）。否则 `CHART_QC_NEW_CATALOG=true` 只是"多读了几份 yaml"，不影响 live QC，也拿不到可比的 A/B。

| 项 | 内容 |
|---|---|
| 判断 | **3. 抽离成新模块**（桥接器是新模块）|
| 原因 | yaml catalog 与 `skill_versions` 里的 DSL bundle 属于两套形态；必须定义转换/合并边界，否则 A/B 不成立 |
| 风险 | 中。桥接方案选错会污染 live QC 结果或让 A/B 失去意义 |
| 替代（方案 A，**灰度 / cutover 正式态**）| **编译 + augment 策略**：新增 `qc_rules/loader.py::load_active_catalog(flag=CHART_QC_NEW_CATALOG) -> CatalogBundle`；再在 `load_skill_version` 节点末尾调 `augment_skill_bundle(skill_dsl_bundle, skill_meta_bundle, catalog_bundle)`：<br>• yaml 里**每条** `is_active=true` 的 rule **编译**成 `skill_dsl_bundle` 的增量项（形式与现有 DSL 对齐）<br>• 冲突规则（同 rule_code 已在 `skill_versions`）走"catalog 胜出并在 `skill_meta_bundle.overrides` 留记录"<br>• `CHART_QC_NEW_CATALOG=false` 时整个 `augment_*` 调用被跳过，`skill_dsl_bundle` 与今日严格一致 |
| 替代（方案 B，**shadow 阶段 A/B 产出机制**——即便 catalog 全 `is_active=false` 也要跑得出 shadow 结果）| **平行 evaluator 策略**：新 catalog 走独立 `qc_rules/shadow_evaluator.py`。实现要点：<br>• 加 flag `CHART_QC_CATALOG_SHADOW_EVAL`（默认 `off`；`shadow_run` 启用）<br>• `load_skill_version` 末尾把新 catalog 编译成一份 `shadow_skill_dsl_bundle`（与 live bundle 平级，独立于 `is_active`——即使全 false 也会被编译成可执行的 shadow 规则集）<br>• 在 `assess_findings` / `aggregate_findings` 之后新增 `evaluate_shadow_catalog` 节点（flag on 时才接入），按 shadow bundle 独立执行规则，产出 **`shadow_findings`**<br>• `shadow_findings` **不进** `findings` / `evidence_links` / `aggregated_findings_json`——落到 `review_runs.derived_views_json.chart_qc_review.shadow_catalog_findings`（P0 阶段用 JSONL sidecar `storage/qc_catalog_shadow/<review_run_id>.jsonl` 过渡）<br>• A/B 比对脚本 `scripts/qc_catalog_ab.py` 读 live `findings` vs `shadow_catalog_findings`，按 `(rule_code, chart_document_id)` 对齐算 jaccard / 差集<br>• **与方案 A 的关系**：方案 B 是 shadow 的**产出机制**；方案 A 是 shadow 验证通过后把 rule `is_active=true` 真正切进 live 的机制。两者按序使用：先 B 做 shadow → 医生 sign-off → A 逐条灰度 |
| 迁移步骤 | (a) 步骤 5 前半：写 `qc_rules/loader.py` + `augment_skill_bundle`（方案 A 的编译器）+ `qc_rules/shadow_evaluator.py`（方案 B 的 shadow 执行）；单测覆盖 conflict / shadow / is_active toggle 情况。(b) 加 `evaluate_shadow_catalog` LangGraph 节点，`CHART_QC_CATALOG_SHADOW_EVAL=shadow_run` 才接入；落 `shadow_catalog_findings` 到 `derived_views_json.chart_qc_review.shadow_catalog_findings` 或 JSONL sidecar。(c) shadow 2 周：`CHART_QC_NEW_CATALOG=false`（live 不变）+ `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run`（shadow 独立跑）；`scripts/qc_catalog_ab.py` 每日跑 jaccard 报告。(d) 医生签核一条 rule 后，把对应 yaml 条目 `is_active=true`，并把 `CHART_QC_NEW_CATALOG=true` 开启；灰度按 rule 粒度滚动。shadow 持续跑以监控还没切的 rule |
| 验收 | 见 §8 步骤 5 更新后的清单；核心不变式：**"有 shadow 结果集"是步骤 5 的硬前置**，只有 `shadow_catalog_findings` 能实际产出且非空，jaccard / A/B 指标才有意义 |

### 2.4 `deep_agent_tool_runtime_service.py`

| 项 | 内容 |
|---|---|
| 现状 | **存在**。承载 tool-runtime loop。按 `runner_scope='general'` 分支进入，由 `_create_general_skill_run` 使用——**不在 case review 主链上**。case review 走 `create_review_queued → LangGraph workflow`，与本服务零直接依赖 |
| 判断 | **1. 保留不动**（case review 不经过它，无需剥离）+ **审计** |
| 原因 | 初版把它当 "QC 主链主要承载" 是错的。当前 QC 主链是 LangGraph workflow，本服务只服务 general/chat Skill。fission loop 的问题只在 general Skill 场景里体现，不影响病历质控 |
| 风险 | 低（不动它本身无风险）；中（若未来误接到 case review 会把 fission 带入 QC）|
| 替代 | 无（保留原职责）|
| 迁移步骤 | (a) **不新增**回退 flag `CHART_QC_USE_DEEP_AGENT`（初版设计的这个 flag 基于错误前提，已删）。(b) 审计：`grep -r "deep_agent" backend/app/graph/ backend/app/services/review_service.py` 确认 case review 主链零引用；若有引用视为误接，立刻修。(c) Router preflight assertion 的正确位置：`skill_run_router_service.create_skill_run()` 内 **`_resolve_runner_scope(skill)` 调用之后、两分支（general vs case）分叉之前**（`skill_run_router_service.py:679-681` 当前代码形态），检查 "`capability_type='chart_qc'` 但 `runner_scope='general'` " 即抛错。**不要**把 assertion 放在 `_build_case_review_request` 里——那里已经是 case 分支内部，根本碰不到被误判成 general 的 chart_qc skill。若嫌改 `create_skill_run` 侵入性大，亦可改为在 `_create_general_skill_run` 入口处加同一个 assertion（兜底更早）。(d) `deep_agent_tool_runtime_service` 自身职责不变 |
| 验收 | **主**：单测构造 "skill `capability_type='chart_qc'` + `_resolve_runner_scope` 判成 general" 的请求 → `create_skill_run` 在两分支分叉前抛错；同样构造直调 `_create_general_skill_run` 也抛错（兜底）；正常 chart_qc + case 请求回归无差异。**背景审计**：`grep -r "deep_agent" backend/app/graph/` 零命中（仅确认存量事实、防回归，不作为 preflight 生效证据）|

### 2.5 `general_task_service.py`

| 项 | 内容 |
|---|---|
| 现状 | **存在**。`_call_llm_raw_messages`（私有，第 3829 行）是所有 LLM 调用的真实落点；LangGraph 节点和 deep_agent 都走它 |
| 判断 | **1. 保留不动**（签名）+ **2. 短期止血**（内部注入 adapter）|
| 原因 | 签名稳定且调用面广；新 replay adapter 只需在内部注入，不改签名。这是 LangGraph workflow 与 general Skill 共用的基础设施 |
| 风险 | 低（adapter 走 env flag 控制，默认行为与今日一致）|
| 替代 | 无。`_call_llm_raw_messages` 就是新架构 replay 层接入点 |
| 迁移步骤 | (a) 新建 `qc_regression/llm_replay.py`（record / replay / live 三模式）。(b) `_call_llm_raw_messages` 内部按 `QC_LLM_MODE` 走 adapter 或直连。(c) 所有上层调用者零改动。(d) CI 启用 replay 模式跑 5 种子 fixture |
| 验收 | 现有 unit/integration test 全绿；CI replay 模式 5 种子 fixture 秒级通过 |

### 2.6 `api/v1/chat.py::_start_skill_run`

| 项 | 内容 |
|---|---|
| 现状 | **不存在**。真实入口链见 §1.2 |
| 判断 | **5. 立即禁止继续扩展**（以该名字）|
| 原因 | 错名引用；若不改，派工后工程师徒劳搜索 |
| 风险 | 低（文档层）|
| 替代 | `skill_run_router_service.create_skill_run*` + `create_review_queued` |
| 迁移步骤 | (a) 所有 `tasks/*.md` 引用改为真入口链（已做）。(b) 新代码 QC 触发**必须**经 `api/v1/skill_runs.py::create_skill_run_endpoint`；不允许在 `api/v1/chat.py` 新增 QC 入口 |
| 验收 | `grep -r "chat\.py::_start_skill_run" tasks/ backend/` 零命中 |

### 2.7 P0a smart guard（真实承载 = **活跃节点内分散的 guard 逻辑**）

| 项 | 内容 |
|---|---|
| 现状 | 初版锚到 `gate_rules.py` + `apply_guardrails.py` **错了**：`gate_rules.py` **存在但未接入**活跃 workflow；`apply_guardrails.py` **根本不存在**。今天真正起作用的 guard/applicability 逻辑分散在**活跃节点**里：<br>• `bind_evidence.py`（evidence 绑定时的过滤）<br>• `finding_postprocess.py`（被注册为 `postprocess_findings` 节点）<br>• `assess_findings_with_llm.py`（LLM 验证阶段）<br>• `retrieve_evidence.py::_ensure_source_coverage`（line 325） |
| 判断 | **3. 抽离成新模块**（但抽离对象改为上述活跃点，不是未接线的 gate_rules）|
| 原因 | ER-34 等 subtype-specific hard gate 必须有统一样板；当前散落在 4 个活跃节点里，新规则难以按同一套模型写 |
| 风险 | 中高。改动点在生产路径上；迁移每一步都要能通过 5 种子 fixture 回归 |
| 替代 | - `qc_verifier/rule_gate.py`：通用 applicability（document_type / section_type / subtype）+ unknown_report 行为（见 `formal-vs-content-qc-execution §4.4`）<br>- `qc_verifier/er34_gate.py`：subtype-specific hard gate 样板 |
| 迁移步骤 | (a) **前置**：grep 四个活跃节点，列出每一处涉及 rule applicability / severity 过滤 / confidence 阈值 / evidence 完整性校验的代码块，标注它们各自对应目标态 verifier 的哪一步（`formal-vs-content-qc-execution §5.1`）。(b) 把这些代码块收归到 `qc_verifier/rule_gate.py` + `er34_gate.py`。(c) 四个活跃节点改为调 verifier util，不再内联判断。(d) `gate_rules.py` 等未接线节点**不动**——本来就不跑，不要为了"看起来一致"改它们 |
| 验收 | 5 种子 fixture（尿常规/CT/心电图/血常规/真病理）经新 verifier 后 ER-34 只在真病理 fail；其他 na/suppressed；`bind_evidence.py` / `finding_postprocess.py` / `assess_findings_with_llm.py` / `retrieve_evidence.py` 四文件的 guard 类内联代码已迁移（git diff 行数下降可见）|

### 2.8 P0b fission

| 项 | 内容 |
|---|---|
| 现状 | **QC 主链（LangGraph workflow）里不存在 fission**。只有 `deep_agent_tool_runtime_service` 的 general Skill 场景里有 tool-runtime fission loop |
| 判断 | **1. 保留不动**（general/chat 场景）+ **5. 立即禁止继续扩展**（case review / QC 主链）|
| 原因 | 初版判断"从 QC 废弃 fission"是错的——QC 本来就没用。真正的风险是未来新 QC 代码（例如 `qc_semantic/scout.py`）**引入** fission loop。要做的是在新代码中禁止，不是在老代码中删除 |
| 风险 | 高（若 new QC 代码引入 fission，70 秒预算无法兑现 + 结果不稳）|
| 替代 | 新 QC 代码走 deterministic bundler + 单 bundle 单调用（见 `formal-vs-content-qc-execution §4.2b`）。超 budget → `status=blocked, suppressed_reason='bundle_over_budget'`，不做 chunk+merge |
| 迁移步骤 | (a) **`00_READ_FIRST_FOR_CODER_CLAUDE.md`**（仓库最高优先级规范）加硬规则："QC 链路代码禁止 retry loop / chunk+merge / tool-runtime fission。超 budget 即 blocked"；`CLAUDE.md` + code review checklist 做镜像并设为阻塞项。(b) `qc_semantic/scout.py` 等新模块的 code review 明确拦截任何 retry 实现。(c) `deep_agent_tool_runtime_service` 自身不动 |
| 验收 | 新 QC 代码的 AST / 关键词 grep 不含 retry / fission / chunk_merge 字样；50 页病历新 QC run 耗时 < 3 min（live）|

### 2.9 coverage tracking（真实承载 = `retrieve_evidence.py` + `run_skill_reasoning.py` 的活跃 coverage 逻辑）

| 项 | 内容 |
|---|---|
| 现状 | 初版锚到 `strategy_review.py` **错了**——该节点未接入活跃 workflow。今天真正仍在影响运行结果的 coverage 相关逻辑都在活跃节点里：<br>• `retrieve_evidence.py::_ensure_source_coverage`（line 325 + 942）—— 控制 evidence 源覆盖<br>• `retrieve_evidence.py` 的 `evidence_coverage_low` 警告事件（line 1073+）<br>• `run_skill_reasoning.py::_apply_coverage_recovery`（line 317）—— 受 `coverage_recovery_mode` 配置控制<br>• `run_skill_reasoning.py` 的 `coverage_recovery_applied` / `coverage_recovery_failed` / `coverage_recovery_unknown_rule` 事件（line 345/410/467）|
| 判断 | **3. 抽离成新模块**（概念保留，实现重写，但抽离对象改为上述活跃点）|
| 原因 | 旧 coverage 逻辑与 evidence 召回、recovery 重跑强耦合；新架构需要把 coverage **独立**为 compiler 产物的一部分（`summary.coverage.*` / `summary.formal.coverage_gap_rate` / `summary.cross.missing_required_docs`）|
| 风险 | 中。`_apply_coverage_recovery` 会触发补救 reasoning；改动如果让此机制失效会降低召回率。必须与种子 fixture 对 A/B 比对 |
| 替代 | - `qc_report/compiler.py::build_summary_coverage(...)` 产出最终报告里的 coverage 指标<br>- formal `coverage_gap_rate = blocked / total_pairs`（独立桶，`formal-vs-content-qc-execution §1.3.3`）<br>- cross `summary.cross.missing_required_docs[]`（§6.2）<br>- `retrieve_evidence.py::_ensure_source_coverage` 的 *召回阈值* 逻辑：保留在活跃节点内（这是运行时召回控制，不是报告口径）；但把 `evidence_coverage_low` 事件的定义挪到 compiler 侧做最终归类 |
| 迁移步骤 | (a) 划清边界：**运行时召回控制**（`_ensure_source_coverage` / `_apply_coverage_recovery`）继续留在 `retrieve_evidence.py` / `run_skill_reasoning.py`；**最终报告 coverage 指标**由 compiler 独立计算。(b) `coverage_recovery_applied` 等事件在 compiler 里统一聚合到 `summary.coverage` 的明细字段。(c) `strategy_review.py` 等未接线节点**不动** |
| 验收 | `summary.formal.coverage_gap_rate` 对 OCR 差病历显著 >0；`summary.cross.missing_required_docs` 在缺文书 case 上非空；`coverage_recovery_*` 事件仍按原节点触发但被 compiler 纳入 `summary.coverage`；`coverage_recovery_mode` **三个真实合法值**（`off` / `insufficient_only` / `full`，见 `backend/app/core/config.py:87,209`）对种子 fixture 的 A/B 行为与迁移前完全一致；不接受非法值（config 层对非法值回落到 `insufficient_only`，验收时传非法值应命中此 fallback 日志）|

### 2.10 P1 compiler（真实承载 = **节点层 + workflow 副作用层 + finalize 层**三处写入）

| 项 | 内容 |
|---|---|
| 现状 | 初版只列了 `aggregate_findings + generate_report + derive_skill_views` 三节点，**漏掉了 workflow 级真实写入**。真实 legacy 写入分布在三层：<br>• **节点层**：`aggregate_findings.py` + `generate_report.py`<br>• **workflow 副作用层**：`workflow.py::_persist_findings(state)`（line 300）——在 line 174 / line 296 被调用；内部 `INSERT INTO findings`（line 320）+ `INSERT INTO evidence_links`（line 347）+ `UPDATE review_runs SET aggregated_findings_json = ..., missing_facts_raw_json = ...`（line 378）<br>• **finalize 层**：`finalize_run.py::node_finalize`（line 209）`UPDATE review_runs SET derived_views_json = ...`<br>`derive_skill_views` 在活跃链路的 reasoning **之前**（`build_extension_facts → derive_skill_views → …`），是 skill 运行时视图派生，**不是**报告 compiler |
| 判断 | **3. 抽离成新模块**（重写为 `qc_report/compiler.py` + `qc_report/projection.py`，切流边界必须同时覆盖三层写入点）|
| 原因 | 旧 legacy 路径只知 finding 列表 + severity；新三栏 + sidecar（`findings_index` / `findings_subject` / `evidence_anchors`）+ legacy flat 兼容三份输出，职责差别大，重写比改造快。**但**如果只盯节点不管 workflow 级副作用，新旧会双写、旧 `_persist_findings` 覆盖新结果，Phase W1 切流就会失败 |
| 风险 | 中高。三层写入必须**原子接管**；遗漏任何一层都会让新 compiler 成果被旧写入覆盖 |
| 替代 | **compiler 拍板双入口 + 共享 assembler**（避免 state-based 与 run-based 实现冲突）：<br>• `qc_report/compiler.py::_assemble_report(inputs: ReportInputs) -> ReportPayload` —— **pure function**，两个入口共享。输入是值对象（finding 列表、subject map、evidence anchors 等），不访问 DB 也不读 GraphState<br>• `qc_report/compiler.py::compile_report_from_state(state: GraphState) -> ReportPayload` —— **LangGraph 节点用**。精确接线：`generate_report` 之后、`projection.py` 之前（见下"live 路径的完整链"）；从 GraphState 组装 `ReportInputs` 后委托 `_assemble_report`<br>• `qc_report/compiler.py::compile_report_from_run(qc_run_id: str, conn) -> ReportPayload` —— **离线/回放/backfill 用**。从 `qc_run / qc_finding / qc_evidence / qc_finding_targets` 表重放；组装 `ReportInputs` 后委托 `_assemble_report`。供 P1 backfill 端点和 Phase W2 diff 使用，不接入 live 写路径<br>• **canonical contract**：live 写路径只用 `compile_report_from_state`；backfill/replay 只用 `compile_report_from_run`；**禁止**让 LangGraph 节点调 `from_run`（pre-finalize 时 qc_* 表还没写入，结果非决定性）<br><br>**`ReportInputs` 上游生产链（补前置）**：`GraphState` 当前**不存在** `findings_subject / evidence_anchors / findings_index` 字段，必须新建：<br>• `ReportInputs` shape：`{findings: list[FindingRow], findings_subject: dict[finding_id, Subject], evidence_anchors: dict[evidence_id, Anchor], findings_index: dict[finding_id, IndexEntry], coverage: CoverageSummary, unknown_documents: list[...], source_files: list[...]}`<br>• **新增 LangGraph 节点** `build_report_inputs`（精确接线：`generate_report` 之后、`compile_report_from_state` 之前；**不是**紧随 `aggregate_findings`）：从 `state['findings']` / `state['skill_meta_bundle']` / `state['chart_document_meta']` 等字段组装 `ReportInputs`，并把结果挂到 `state['report_inputs']`<br>• **GraphState 新增字段**（不是直接塞 sidecar map，而是挂一个 typed 容器）：`report_inputs: ReportInputs | None`（`build_report_inputs` 填写，`compile_report_from_state` 读取）<br>• `compile_report_from_state(state)` 读的是 `state['report_inputs']`；如果该字段不存在视为 builder 节点未运行，直接抛错——不自行重建以避免两处逻辑漂移<br>• **live 路径的完整链（canonical 唯一真相版本，含 `generate_report` 真实位置）**：<br>&nbsp;&nbsp;`aggregate_findings → generate_report → build_report_inputs → compile_report_from_state → projection.py → finalize_run(merge)`<br>&nbsp;&nbsp;**`generate_report` 保留在链上原位不动**（紧随 `aggregate_findings`）：它产出 `state['report']`，而 `state['report']` 是 `finalize_run` 生成 `analysis_result_json` / `platform_context_json` 的上游——这两字段不归 chart_qc 切流管（见下），因此 `generate_report` 必须仍在链里。<br>&nbsp;&nbsp;两个新节点 `build_report_inputs` 和 `compile_report_from_state` 插在 `generate_report` **之后**、`projection.py` 之前：它们只消费 `state['findings']` / `state['skill_meta_bundle']` / `state['chart_document_meta']` 等 chart_qc 资产，**不**消费 `state['report']`；顺序互不依赖，排在 `generate_report` 后只是为了保持原 live 字段顺序不被搅乱。<br>&nbsp;&nbsp;缺任何一节都视为 pipeline 不完整。<br>• `qc_report/projection.py::project_to_review_runs(review_run_id, payload: ReportPayload, conn)` 在同一事务内完成写入（**新 qc_\* 写入 + legacy 兼容 双路**）：<br>  1. **新 qc_\* 写入**（让 `compile_report_from_run` 有输入可读）：`INSERT qc_run` / `UPSERT qc_finding` / `UPSERT qc_evidence` / `UPSERT qc_finding_targets` / `UPSERT qc_projection_manifest(kind='primary')`。**没有这一条，`compile_report_from_run` 就是空壳**——W1 阶段就必须同时写 qc_* 表，不能只写 legacy；否则 P1 backfill / W2 双读 diff 都拿不到输入<br>  2. **Legacy 兼容**：`INSERT/UPSERT findings + evidence_links`（**保留 legacy ID 规则**：`finding_id = f"{run_id}::{short_id}"`，`evidence_id = f"{finding_id}::{idx}"`，见 `workflow.py:316/343`。`review_service.py:2391-2402` 依赖此规则做 `analysis_result_json` → DB finding 的 enrich 回填；擅改会静默破坏详情页）<br>  3. `UPDATE review_runs SET aggregated_findings_json = ..., missing_facts_raw_json = ...`（legacy flat 兼容）<br>  4. `derived_views_json.chart_qc_review` 子节点写入（方案 A = `finalize_run` merge；方案 B = `GraphState` 承载）<br>  5. 写回 `state['chart_qc_projection_status'] = 'ok'`（供 `_persist_findings` 的 bypass 三条件之一判定）<br>  **事务边界**：1-4 同事务；任一失败整体回滚 + state 标 `'failed'` + 异常抛出到 workflow 层（这时会走 except 分支的 fallback `_persist_findings(..., is_fallback=True)`）<br><br>• **`analysis_result_json` / `platform_context_json` 不归 chart_qc compiler 管**。它们是 `finalize_run` 既有产出，由平台侧通用逻辑生成并消费（`review_service.py:2160/2386/2449`），与 chart_qc 切流解耦；`projection.py` 不写这两字段，`finalize_run` 原写入保持不变 |
| 迁移步骤 | (a) **前置**：`qc_projection_manifest` 表 DDL 落地（§0.1）。(b) 新 compiler 作为 LangGraph 节点**并行**接入（精确接线：`generate_report` 之后、`projection.py` 之前；不是紧随 `aggregate_findings`），只读不写（影子运行 2 周）。(c) 与三层旧写入产出做 **post-persist apples-to-apples** diff（见 §4 步骤 6）。(d) Phase W1 切流：新 `projection.py` 接管 findings / evidence_links / aggregated_findings_json / missing_facts_raw_json 四份写入。**关于 `_persist_findings` 的 bypass**（必须严格条件，防误伤异常路径 / mixed-review_type run）：<br>&nbsp;&nbsp;**前置事实**：(i) `capability_type` 不是 run 级单值，按 `review_type` 挂在 `skill_meta_bundle[review_type].capability_type`（见 `load_skill_version.py:487`）；case run 允许多 review_type 并存。(ii) `_persist_findings` 在 `workflow.py` 被调两处：line 174（`node_finalize` 正常 finalize 路径）+ line 296（`run()` 的 `except Exception` 异常兜底路径，`_make_blocked_report` 后的 fallback 持久化）。<br>&nbsp;&nbsp;**严格 bypass 条件（三合一必须全部为真）**：<br>&nbsp;&nbsp;1. **Pure chart_qc run**：`all(meta.capability_type == 'chart_qc' for meta in state['skill_meta_bundle'].values())`——任意 review_type 的 capability 不是 chart_qc 都**不 bypass**（mixed run 走 legacy 以避免非 chart_qc 部分 finding 丢失落库）<br>&nbsp;&nbsp;2. **Flag 开启**：`CHART_QC_COMPILER == 'new_primary'`<br>&nbsp;&nbsp;3. **新 projection 已成功**：`state.get('chart_qc_projection_status') == 'ok'`（由 `projection.py` 成功后写回 state 的显式标记；失败 / 未执行都是非 `'ok'`）<br>&nbsp;&nbsp;**路径隔离**：异常路径（`workflow.py:296`）调用 `_persist_findings` 时**永远不 bypass**——异常兜底必须保留 legacy 写入能力，否则 chart_qc run 在 projection 前崩溃会连 blocked snapshot 都没有。实现上建议 `_persist_findings(state, *, is_fallback=False)` 加一个 keyword 参数：line 174 默认 `is_fallback=False` 走三条件判定；line 296 显式传 `is_fallback=True` 跳过任何 bypass 判定、强制走 legacy 写入<br>&nbsp;&nbsp;**不得粗暴把整个函数禁用或改为 chart_qc 专属**。(e) 同批**改造 `finalize_run`**：采用方案 A 的 merge 策略，或方案 B 的 `GraphState` 承载。(f) 其他 `capability_type` 或 mixed run 走 `_persist_findings` / `finalize_run` 原路径，语义零变更 |
| 验收 | 5 份真实 run 新旧产出逐字段 diff 仅差新增字段；老详情页读 `aggregated_findings_json` + `missing_facts_raw_json` 正常；`derived_views_json` 同时含旧有字段和新 `chart_qc_review` 子节点，且连跑两次 `chart_qc_review` 不会被 finalize 覆盖丢失；`qc_projection_manifest` 对所有 run 都有记录；同一 `review_run_id` 跑两次 findings 表**不翻倍**；其他 review_type 的端到端行为零回归。<br>**`_persist_findings` 触发条件化**（严格对齐 bypass 四条件契约，不能 blanket）：<br>&nbsp;&nbsp;• **pure chart_qc run + `CHART_QC_COMPILER=new_primary` + `state['chart_qc_projection_status']=='ok'` + 正常 finalize 路径**（`workflow.py:174`）→ early-return，插桩/log 确认**未**触发底层 INSERT/UPDATE<br>&nbsp;&nbsp;• **mixed review_type run**（任一 `meta.capability_type != 'chart_qc'`）→ 仍触发 legacy 全量写入<br>&nbsp;&nbsp;• **projection 失败**（`projection_status != 'ok'`）→ 不 bypass，legacy 兜底写入<br>&nbsp;&nbsp;• **异常路径**（`workflow.py:296` except 分支，`is_fallback=True`）→ **永远触发** legacy 写入以保底 blocked snapshot |

---

## 3. 判断总览

| # | 模块 | 判断 |
|---|---|---|
| 1 | `document_section_llm_enricher.py` | 5. 禁止扩展（已不存在的错名）|
| 2 | `_apply_single_enrichment` | 5. 禁止扩展（同上）|
| 3 | `inpatient_cn_base_v1.json` | 1. **保留不动**（它是 section schema preset，不是规则混载荷）|
| 3b | 新规则 catalog 到 `skill_dsl_bundle` 的桥接器（**新增条目**）| 3. 抽离新模块 `qc_rules/loader.py` + `augment_skill_bundle`；方案 A（编译进 bundle）为正式态，方案 B（平行 evaluator）仅 shadow |
| 4 | `deep_agent_tool_runtime_service.py` | 1. **保留不动**（非 QC 主链）+ 审计防误接 |
| 5 | `general_task_service.py` | 1. 保留不动 + 2. 内部注入 adapter |
| 6 | `api/v1/chat.py::_start_skill_run` | 5. 禁止扩展（已不存在的错名）|
| 7 | P0a smart guard（= 活跃节点 `bind_evidence` / `finding_postprocess` / `assess_findings_with_llm` / `retrieve_evidence` 内分散逻辑）| 3. 抽离 |
| 8 | P0b fission | 1. 保留（general/chat）+ 5. 禁止扩展（QC 新代码）|
| 9 | coverage tracking（= `retrieve_evidence._ensure_source_coverage` + `run_skill_reasoning._apply_coverage_recovery`）| 3. 抽离（拆为运行时召回 + 报告指标两层）|
| 10 | P1 compiler（= `aggregate_findings` + `generate_report` + **`workflow._persist_findings`** + **`finalize_run.node_finalize`**）| 3. 抽离（重写实现，三层写入点一并切流）|

---

## 4. 迁移顺序（最小风险优先，已重新锚到 LangGraph）

| 步 | 主题 | 内容 | 时长 | 风险 |
|---|---|---|---|---|
| **1** | 文档对齐 + flag 骨架 | 统一 `tasks/*.md` 错名（#1 #2 #6）；按 §5 flag 表在 `config.py` 新增**全部 flag（当前 8 个，见 §5）**；不得凭记忆传"加 3 / 7 / 其他数字"——**以 §5 表为唯一真相，未来新增 flag 必须先 update 该表再在其他地方引用** | 0.5 天 | 零功能风险 |
| **2** | replay adapter 注入 `general_task_service.py` | `qc_regression/llm_replay.py` 骨架 + `_call_llm_raw_messages` 内部按 `QC_LLM_MODE` 分支；record 模式先上，CI 跑 replay | 1 天 | 低 |
| **3** | 抽离活跃节点内的 guard 逻辑 → `qc_verifier/` | 把 `bind_evidence.py` / `finding_postprocess.py` / `assess_findings_with_llm.py` / `retrieve_evidence.py` 四个**活跃节点**里的 rule applicability / severity 过滤 / confidence 阈值 / evidence 完整性校验代码块抽到 `qc_verifier/rule_gate.py` + `er34_gate.py`；活跃节点改为调 util；`gate_rules.py` 等未接线节点**不动** | 1.5 天 | 中（核心逻辑迁移，改动在生产路径）|
| **4** | Router preflight 防误接 | Assertion 放在 `skill_run_router_service.create_skill_run()` 内 **`_resolve_runner_scope(skill)` 调用之后、两分支分叉之前**（`skill_run_router_service.py:679-681`）；检查"`capability_type='chart_qc'` 但 `runner_scope='general'`"立即抛错。**不要**放进 `_build_case_review_request`——那是 case 分支内部，误判成 general 的 chart_qc skill 根本进不来。兜底可在 `_create_general_skill_run()` 入口再加一道同样 assertion。同时审计 `grep -r "deep_agent" backend/app/graph/` 零命中 | 0.5 天 | 低 |
| **5** | 新建规则 catalog + **桥接到活跃主链** + **可执行 shadow**（见 §2.3b；不是"拆" `inpatient_cn_base_v1.json`）| (i) 新增 `qc_rules/catalog/formal_*.yaml` / `content_*.yaml` / `chart_parser/vocab/subtypes.yaml`。(ii) **方案 A（灰度正式态）**：`qc_rules/loader.py::load_active_catalog` + `augment_skill_bundle`——把 yaml 里 `is_active=true` 的 rule 编译进 `skill_dsl_bundle`。(iii) **方案 B（shadow 产出机制）**：`qc_rules/shadow_evaluator.py` 编译全部 catalog（含 `is_active=false`）为独立 `shadow_skill_dsl_bundle`；新增 LangGraph 节点 `evaluate_shadow_catalog`，flag `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run` 时接入；产出 `shadow_catalog_findings` 落到 `derived_views_json.chart_qc_review.shadow_catalog_findings`（或 JSONL sidecar `storage/qc_catalog_shadow/<review_run_id>.jsonl`）。(iv) Shadow 2 周：`CHART_QC_NEW_CATALOG=false` + `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run`；`scripts/qc_catalog_ab.py` 每日读 live `findings` vs `shadow_catalog_findings` 算 jaccard。(v) 医生 sign-off 后翻 yaml `is_active=true` + 开 `CHART_QC_NEW_CATALOG=true`，按 rule 粒度灰度 | 5 天（含医生 review 等待）| 中 |
| **6** | `qc_projection_manifest` DDL + 新 compiler 影子运行（**apples-to-apples + 精确接线**）| 先建 `qc_projection_manifest` 表（前置依赖，§0.1）。**新节点精确接线**（与 §2.10 canonical live 链严格一致）：`aggregate_findings → generate_report → build_report_inputs → compile_report_from_state → projection.py → finalize_run(merge)`；`build_report_inputs` + `compile_report_from_state` 必须插在 **`generate_report` 之后、`projection.py` 之前**（不是紧随 `aggregate_findings`——`generate_report` 必须先跑，因其产出 `state['report']` 是 `analysis_result_json / platform_context_json` 的上游）。**shadow 阶段 diff 必须同口径**，不能前插 pre-finalize 对比旧的 post-persist。正确做法：<br>• **选择（推荐）post-persist vs post-shadow-projection**：shadow 阶段让 `projection.py` 跑**完整流程**但写到 shadow 存储（新建 `qc_projection_manifest.kind='shadow'` 行，或 JSONL sidecar `storage/qc_compiler_shadow/<review_run_id>.jsonl`）；旧链路仍走原 `_persist_findings` + `finalize_run`；diff 在两份已 persist 的产出之间做，字段形态一致<br>• 或（次选）**pre-persist vs pre-persist**：把旧链路的对比基线也改成 `aggregate_findings` 产出的内存态（要 monkey-patch `_persist_findings` 的写入行为改为打 snapshot）；实施成本更高，不推荐<br>• **禁止**"前插内存态 vs 后落库态"这种混合口径 diff——会得出"看起来 diff 很小、实际切流还是炸"的假阴性 | 3 天构建 + 14 天影子运行 | 中 |
| **7** | Phase W1 切流（三层写入同时接管；**bypass 必须严格三条件 + 路径隔离**）| 新 `projection.py` 原子接管：(i) `findings` + `evidence_links` INSERT（取代 `workflow._persist_findings` line 320/347）(ii) `review_runs.aggregated_findings_json` + **`missing_facts_raw_json`** UPDATE（两字段一起，后者 `review_service` 仍在消费）(iii) `derived_views_json.chart_qc_review` 子节点（因 `finalize_run.py:195-225` 是整字段 UPDATE，走方案 A merge 或方案 B `GraphState` 承载，见 §2.10）。**`_persist_findings` bypass 必须三合一条件全真**：①pure chart_qc（`all(meta.capability_type=='chart_qc' for meta in skill_meta_bundle.values())`；mixed run 不 bypass）②`CHART_QC_COMPILER='new_primary'` ③`state['chart_qc_projection_status']=='ok'`（projection 成功才允许 bypass）。**路径隔离**：异常路径（`workflow.py:296` except 分支）永远不 bypass，通过 `_persist_findings(..., is_fallback=True)` 显式跳过 bypass 判定。其他 capability / mixed run / projection 失败 / 异常路径 原路径不动 | 1 周滚动 | 中高（finalize_run merge 改动面大；插桩验证"chart_qc pure + projection ok + 正常路径"时 early-return、其他所有组合都走 legacy；`derived_views_json.chart_qc_review` 未被 finalize 覆盖）|
| **8** | coverage tracking 解耦 | 运行时召回（`retrieve_evidence._ensure_source_coverage` + `run_skill_reasoning._apply_coverage_recovery`）**保留**在原活跃节点；最终报告 coverage 指标由 compiler 统一产出；`coverage_recovery_*` 事件在 compiler 里聚合到 `summary.coverage` 明细。`strategy_review.py` 等未接线节点**不动** | 1 天 | 低 |
| **9** | MVP 后评估与遗留清理 | (a) 老 `aggregate_findings` 节点是否下线；**`generate_report` 保留**（仍是 `analysis_result_json` / `platform_context_json` 的上游，`finalize_run` 原链路仍在用）；`derive_skill_views` 保留（活跃链路仍在用）。(b) 老 `aggregated_findings_json` / `missing_facts_raw_json` flat 兼容是否可停写。(c) **退役 `_persist_findings` 的四条件 bypass 分支**（真实契约：`pure chart_qc(all meta) ∧ CHART_QC_COMPILER='new_primary' ∧ state['chart_qc_projection_status']=='ok' ∧ !is_fallback`，不是两条件简化版）：老详情页读路径完全切到 `qc_tables` 后，整条 bypass 逻辑 + `is_fallback` keyword 参数一并删除，函数恢复为通用写口。(d) **退役 `finalize_run` 的 `derived_views_json` merge 逻辑**：若 chart_qc 完全不再需要 legacy `derived_views_json` 输出，把 merge 恢复为原整字段 UPDATE；否则保留 merge 作为正式契约。(e) `CHART_QC_COMPILER` / `CHART_QC_PROJECT_TO_REVIEW_RUNS` / `CHART_QC_NEW_CATALOG` / `CHART_QC_CATALOG_SHADOW_EVAL` / `CHART_QC_RULE_GATE_V2` / `CHART_QC_READ_SOURCE` 等 flag 是否可默认 on 并最终删除 | MVP 后 1 个月 | 低 |

**总节奏**：P0 = 步骤 1-4（~3.5 天）；P1 = 步骤 5-8（~3-4 周含影子运行）；P2 = 步骤 9。

---

## 5. Env Flag 清单（唯一真相表）

**所有 flag 必须在 `backend/app/core/config.py` 声明**。当前这些 flag 都**不存在**，属于步骤 1 的产出；在步骤 1 之前不要假设它们可用。

| Flag | 默认值 | 生效阶段 | 控制范围 | 回退语义 |
|---|---|---|---|---|
| `QC_LLM_MODE` | `live` | 步骤 2 起 | `_call_llm_raw_messages` 行为 | `live` = 与今日完全一致；`record` = 同时写 trace；`replay` = 不调真 LLM，读 trace |
| `QC_LLM_TRACE_DIR` | `storage/llm_traces/` | 步骤 2 起 | trace 落盘路径 | 仅影响 record/replay |
| `CHART_QC_RULE_GATE_V2` | `false` | 步骤 3 起 | 活跃节点（`bind_evidence` / `finding_postprocess` / `assess_findings_with_llm` / `retrieve_evidence`）是走新 `qc_verifier/` util 还是老内联逻辑 | `false` 保留老内联；`true` 启用抽离后的 verifier util |
| `CHART_QC_NEW_CATALOG` | `false` | 步骤 5 起（方案 A，见 §2.3b） | 新 catalog 是否**编译进 live `skill_dsl_bundle`** | `false` = live 规则行为与 `main` 分支一致，`augment_skill_bundle` 不调用；`true` = catalog 里 `is_active=true` 的 rule 被 compile 进 bundle，影响 live reasoning |
| `CHART_QC_CATALOG_SHADOW_EVAL` | `off` | 步骤 5 起（方案 B，见 §2.3b） | 是否启用 shadow evaluator 产 `shadow_catalog_findings` | `off` = 不接入 `evaluate_shadow_catalog` 节点，shadow 无产出；`shadow_run` = 节点接入，shadow bundle（含 `is_active=false` 全量 catalog）独立执行，finding 落 sidecar。**与 `CHART_QC_NEW_CATALOG` 正交**：shadow 阶段常见组合是 `NEW_CATALOG=false + SHADOW_EVAL=shadow_run` |
| `CHART_QC_COMPILER` | `legacy` | 步骤 6-7 | 选择 compiler 实现 | `legacy` / `new_shadow`（双跑不写）/ `new_primary`（新写，旧 fallback）|
| `CHART_QC_PROJECT_TO_REVIEW_RUNS` | `true` | 步骤 7 起（Phase W1-W4）| 新 compiler 是否投影回 legacy 表 | `false` = 仅适合 W5+ 老表归档阶段 |
| `CHART_QC_READ_SOURCE` | `hybrid_w1` | 步骤 7 起 | 详情页读路径 | `hybrid_w1` / `qc_tables`（W3 切换到后者）|

**flag 数量口径**：**共 8 个**（`QC_LLM_MODE` / `QC_LLM_TRACE_DIR` / `CHART_QC_RULE_GATE_V2` / `CHART_QC_NEW_CATALOG` / `CHART_QC_CATALOG_SHADOW_EVAL` / `CHART_QC_COMPILER` / `CHART_QC_PROJECT_TO_REVIEW_RUNS` / `CHART_QC_READ_SOURCE`）。步骤表、checklist、风险表全部引用本表，不得出现"加 3 个 flag" / "7 个 flag" 之类的局部表述；新增 flag 必须先 update 本表再其他地方引用。

**注意**：初版设计的 `CHART_QC_USE_DEEP_AGENT` 和 `CHART_QC_ALLOW_FISSION` **已删除**——前者基于"deep_agent 是 QC 主链"的错误前提；后者基于"QC 主链有 fission"的错误前提。两者都不成立。

---

## 6. 风险与回滚

| 风险 | 触发条件 | 回滚动作 |
|---|---|---|
| replay adapter 漏 record 某类调用 | 步骤 2 上线第一周 | `QC_LLM_MODE=live` 立即恢复；排查漏点补 record |
| 新 `qc_verifier/rule_gate.py` 漏判某规则 | 步骤 3 后 5 种子 fixture 回归 | `CHART_QC_RULE_GATE_V2=false` 回到老内联；修 verifier util 后再切 |
| `deep_agent` 在 case review 中被误接 | 步骤 4 审计发现 | router preflight assertion 抛错；修正误接代码 |
| 新 catalog 与**当前 live skill bundle**（`load_skill_version` → `skill_dsl_bundle / skill_meta_bundle / facts_contract_json / section_schema_json` 这条 live rule path）产出不一致 | 步骤 5 A/B 比对 jaccard < 0.95 | `CHART_QC_NEW_CATALOG=false` 回到当前 live rule path；逐条审查 yaml 转录；A/B 基线是 live bundle，**不是**某个静态 JSON 文件 |
| 新 compiler 字段与老详情页不兼容 | 步骤 6-7 | `CHART_QC_COMPILER=legacy` 立即切回；排查 `aggregated_findings_json` flat 兼容字段 |
| **shadow diff 口径混合（前插 vs 后落库）导致假阴性** | 步骤 6 | 立即把 shadow 基线切到 post-persist（`projection.py kind='shadow'` 或 sidecar）；重跑 2 周 diff；仅在口径一致下才允许进入步骤 7 |
| **compiler 两个入口被混用**（LangGraph 节点误调 `from_run` 或 backfill 误调 `from_state`）| 步骤 6-9 | grep 确认调用方向；在 `compile_report_from_run` 入口加 runtime assertion "禁止在 LangGraph 执行期调用"（检查 call stack 或显式 marker） |
| **legacy ID 规则漂移导致详情页 enrich 静默失效** | 步骤 7 | `CHART_QC_COMPILER=legacy` 立即切回；检查 `projection.py` 是否保留 `run_id::short_id` / `finding_id::idx` 规则；`review_service.py:2391-2402` 的 enrich 回归必过 |
| **`analysis_result_json` / `platform_context_json` 被误接管** | 步骤 7 | 立即从 `projection.py` 删除相关写入；恢复 `finalize_run` 原生成链；chart_qc 切流不碰这两字段（只碰 `derived_views_json.chart_qc_review` 子节点）|
| **Mixed review_type run 被误 bypass**（任一 review_type 非 chart_qc 却走 early-return）| 步骤 7 | bypass 三条件之一 `all(meta.capability_type=='chart_qc')` 失守；立即 `CHART_QC_COMPILER=legacy` 回退；修 `_persist_findings` 入口判定，使用 `all(...)` 而非 `any(...)` |
| **chart_qc run 在 projection 前崩溃导致连 blocked snapshot 都没有** | 步骤 7 | 说明异常路径（`workflow.py:296` except 分支）的 `_persist_findings` 被 bypass 误伤；立即检查 `is_fallback=True` 参数是否显式传入；在异常路径补回 legacy 写入 |
| **`compile_report_from_state` 缺 `ReportInputs` 上游生产** | 步骤 6 | `build_report_inputs` 节点未接入或 `state['report_inputs']` 为空；补该节点在 `aggregate_findings` 后立即接入；单测覆盖"缺 builder → `compile_report_from_state` 抛错而非静默跑" |
| **`qc_*` 表未在 live path 写入导致 `compile_report_from_run` 空壳** | 步骤 7 | `projection.py` 漏写 qc_* 表；W2 / backfill 拿不到输入；必须把新 qc_* 写入补回 projection 事务内 |
| 新链路投影写坏 `findings` 表 | 步骤 7 | 先停写：`CHART_QC_PROJECT_TO_REVIEW_RUNS=false`；用 `qc_projection_manifest`（前置依赖，必须在步骤 6 建好）清理本次投影的 id 集合；回 `CHART_QC_COMPILER=legacy` |
| 未来新 QC 代码引入 fission | code review 未挡住 | 代码回滚；把硬规则补进 `00_READ_FIRST_FOR_CODER_CLAUDE.md`（根源），`CLAUDE.md` + code review checklist 同步镜像 |

**通用红线**：任何时刻 `review_runs.run_id` 的老详情页都必须可打开（即便展示"等待回填"），不允许出现"run 本身访问报 500"。

---

## 7. 与其他四份文档的映射

| 本文章节 | 对应目标态文档 |
|---|---|
| §2.1 / §2.2 / §2.6（禁用错名）| `foundation-redesign §11.1` 迁移处置表 |
| §2.3 `inpatient_cn_base_v1.json` 保留不动 | `build_document_sections` 节点契约不变；规则 catalog 是新增资产，见 `formal-vs-content-qc-execution §3` |
| §2.4 `deep_agent` 审计防误接 | `formal-vs-content-qc-execution §11` 两段式执行；`foundation-redesign §11.2` `qc_runtime/orchestrator.py`（可选；若 LangGraph 已经承载也可不建）|
| §2.5 `general_task_service.py` 注入 adapter | `foundation-redesign §10` LLM replay；§10.3 挂接点 |
| §2.7 活跃节点内 guard 抽离（`bind_evidence` / `finding_postprocess` / `assess_findings_with_llm` / `retrieve_evidence`）| `formal-vs-content-qc-execution §5.1` verifier 8 步 |
| §2.8 fission 只禁新代码 | `formal-vs-content-qc-execution §4.2b` deterministic bundler |
| §2.9 coverage 从 `retrieve_evidence` / `run_skill_reasoning` 活跃逻辑抽报告层指标（运行时召回保留）| `formal-vs-content-qc-execution §1.3.3` 不变式 + §6.2 summary buckets |
| §2.10 新 compiler 接管三层写入（节点层 + workflow 副作用层 + finalize 层）+ **双入口 canonical contract**（`_assemble_report` / `compile_report_from_state` / `compile_report_from_run`）+ **保留 legacy ID 规则** + **不接管 `analysis_result_json` / `platform_context_json`** | `formal-vs-content-qc-execution §6` Compiler + §6.5 投影；`finding-source-review-ui §3.1.1` hybrid read |
| §5 唯一 flag 表 | 统一在 `backend/app/core/config.py`；`finding-source-review-ui §3.1.1` 读路径 flag 引用同表 |
| §0.1 前置依赖 | `chart-assets-db-model §2/§3`（DDL）；`formal-vs-content-qc-execution §6.5.2b`（`qc_projection_manifest` 设计）|

---

## 8. 验收 Checklist（跨步骤汇总，引用 §5 唯一 flag 表）

- [ ] **步骤 1：文档 + flag 骨架**
  - [ ] `grep -r "document_section_llm_enricher\|_apply_single_enrichment\|chat\.py::_start_skill_run\|skill_kind='chart_qc'" backend/app/` 零命中——仅检**可执行代码路径**。`tasks/` 设计稿里这些字符串会作为"错名/废弃引用"的反向说明保留（见 §1.1 对齐表 + §2.x 各条"现状"栏），不算迁移未完成。若需严格一些：`grep -rE "document_section_llm_enricher\|_apply_single_enrichment\|chat\.py::_start_skill_run\|skill_kind=.chart_qc." backend/app/ -- ':!backend/app/tests/fixtures/'` 同样应零命中 |
  - [ ] §5 表里**全部 8 个 flag**在 `config.py` 可读；切换值不抛异常；无未列入表的 `CHART_QC_*` / `QC_LLM_*` flag；grep `backend/app/core/config.py` 列出的 `CHART_QC_*` / `QC_LLM_*` flag 集合与 §5 表一一对应
- [ ] **步骤 2：replay adapter**
  - [ ] `QC_LLM_MODE=replay` 下 5 种子 fixture 秒级通过（CI 绿）
  - [ ] `QC_LLM_MODE=live` 下现有 unit/integration test 全绿
- [ ] **步骤 3：gate 抽离**
  - [ ] 5 种子 fixture ER-34 仅在真病理 fail；其他 na/suppressed
  - [ ] `CHART_QC_RULE_GATE_V2=false` 切回老路径通过回归
  - [ ] 四个活跃节点（`bind_evidence.py` / `finding_postprocess.py` / `assess_findings_with_llm.py` / `retrieve_evidence.py`）guard 类内联代码行数显著下降（git diff 可见，核心逻辑已迁到 `qc_verifier/`）；`gate_rules.py` / 其他未接线节点在 diff 里零改动
- [ ] **步骤 4：router preflight**
  - [ ] **主验收（断言抛错，而非 grep 存量事实）**：单测构造 `skill.capability_type='chart_qc'` 但 `_resolve_runner_scope` 判成 `general` 的请求 → `create_skill_run` 在分支分叉前立即抛错；同样构造直接调用 `_create_general_skill_run` 的单测也抛错（兜底点）
  - [ ] **主验收**：构造 `capability_type='chart_qc'` + 正常 case 请求 → 正常走 case 分支 + LangGraph workflow，回归零差异
  - [ ] **背景审计（非主验收）**：`grep -r "deep_agent" backend/app/graph/` 零命中。这条仅确认存量事实，**不能**单独证明 preflight 生效；保留只为防回归
- [ ] **步骤 5：新规则 catalog + 桥接（方案 A）+ shadow 产出（方案 B）**
  - [ ] `inpatient_cn_base_v1.json` 内容零变化（diff 与 `main` 分支）
  - [ ] 方案 A：`qc_rules/loader.py::load_active_catalog` + `augment_skill_bundle` 单测覆盖：默认 / conflict / is_active toggle
  - [ ] 方案 A：`CHART_QC_NEW_CATALOG=false` 时 `skill_dsl_bundle` / `skill_meta_bundle` 与 `main` 分支 byte-wise 一致
  - [ ] 方案 A：任一条 rule `is_active=true` + `CHART_QC_NEW_CATALOG=true` 后的 A/B 差异仅限该 rule 涉及的 finding
  - [ ] 方案 B：`qc_rules/shadow_evaluator.py` + `evaluate_shadow_catalog` 节点存在；单测覆盖 catalog 全 `is_active=false` 也能编译出非空 `shadow_skill_dsl_bundle`
  - [ ] 方案 B：`CHART_QC_NEW_CATALOG=false` + `CHART_QC_CATALOG_SHADOW_EVAL=shadow_run` 下，5 种子 fixture **能产出**非空 `shadow_catalog_findings`（落 `derived_views_json.chart_qc_review.shadow_catalog_findings` 或 JSONL sidecar）；live `findings` 完全不变
  - [ ] `scripts/qc_catalog_ab.py` 能从同一 run 的 live / shadow 两份产出算 jaccard；阈值：成熟 catalog jaccard ≥ 0.95，开发期无阈值只看报告
  - [ ] `is_active=true` 的 rule 全部有 `clinical_reviewer` 字段
- [ ] **步骤 6：qc_projection_manifest + compiler 影子（canonical contract + 同口径 diff + 上游生产链）**
  - [ ] `qc_projection_manifest` 表已建；支持 `kind IN ('primary','shadow')`，DDL 与 `formal-vs-content-qc-execution §6.5.2b` 一致
  - [ ] `qc_report/compiler.py` 导出 `_assemble_report(inputs)` / `compile_report_from_state(state)` / `compile_report_from_run(qc_run_id, conn)` 三个 symbol；单测覆盖"同一 `ReportInputs` 经两入口得到相同 `ReportPayload`"
  - [ ] **新节点精确接线**（与 §2.10 canonical live 链一致）：`aggregate_findings → generate_report → build_report_inputs → compile_report_from_state → projection.py → finalize_run(merge)`；`build_report_inputs` 必须在 **`generate_report` 之后、`projection.py` 之前**（**不是**紧随 `aggregate_findings`）；`GraphState.report_inputs` 字段已在 state schema 声明；单测构造 "`build_report_inputs` 被插在 `generate_report` 之前" 的 workflow 应被 lint / unit test 拦下
  - [ ] **`compile_report_from_state` 在 `state['report_inputs'] is None` 时抛错**（`MissingReportInputsError` 或同类），不静默重建
  - [ ] LangGraph 节点只调 `compile_report_from_state`；grep 确认 backfill / replay 端点只调 `compile_report_from_run`；两边**不交叉使用**
  - [ ] Shadow 阶段 diff 是 **post-persist apples-to-apples**：旧链路走 `_persist_findings + finalize_run`、新链路 `projection.py` 写 shadow 存储（`kind='shadow'` 或 sidecar），两份均为已持久化产出后再 diff。5 份真实 run diff 仅差新增字段
  - [ ] 禁止"前插内存态 vs 后落库态" 混合口径 diff（grep shadow 脚本确认）
- [ ] **步骤 7：Phase W1 切流（三层写入 + legacy 兼容面完整）**
  - [ ] `review_runs.aggregated_findings_json` 仍是 legacy flat；`derived_views_json.chart_qc_review` 含三栏 payload + findings_index / findings_subject / evidence_anchors
  - [ ] **`analysis_result_json` + `platform_context_json` 由 `finalize_run` 原链路继续生成**（chart_qc 切流不接管）；`review_service.py:2160/2386/2449` 对这两字段的消费无回归
  - [ ] **Legacy ID 规则严格保留**：新 `projection.py` 写入的 `findings.finding_id = f"{run_id}::{short_id}"`、`evidence_links.evidence_id = f"{finding_id}::{idx}"`（对齐 `workflow.py:316/343`）；`review_service.py:2391-2402` 按 short_id 回填 `insufficient_cause / degraded_from / raw_reasoning_path` 的 enrich 流程无回归
  - [ ] `findings` + `evidence_links` INSERT 走新 `projection.py`
  - [ ] **`_persist_findings` bypass 严格三条件**（pure chart_qc ∧ `CHART_QC_COMPILER='new_primary'` ∧ `state['chart_qc_projection_status']=='ok'`），单测覆盖：<br>&nbsp;&nbsp;- pure chart_qc + flag + projection ok → early-return（插桩确认）<br>&nbsp;&nbsp;- pure chart_qc + flag + projection **failed** → **不 bypass**，legacy 兜底写入<br>&nbsp;&nbsp;- mixed review_type（任一 capability 非 chart_qc）→ **不 bypass**，全量 legacy 写入<br>&nbsp;&nbsp;- 异常路径（`workflow.py:296` except 分支，`is_fallback=True`）→ **永远不 bypass**，保证 blocked snapshot 落库
  - [ ] **新 qc_\* 表写入**：`projection.py` 在同事务内 UPSERT `qc_run` / `qc_finding` / `qc_evidence` / `qc_finding_targets` / `qc_projection_manifest(kind='primary')`；用 `compile_report_from_run(qc_run_id, conn)` 对同一 run 重放能得到与 live `compile_report_from_state` 等价的 `ReportPayload`（单测硬验证）
  - [ ] 其他 `capability_type` / mixed run 的 case review 走 `_persist_findings` / `finalize_run.node_finalize` 原路径，行为完全不变
  - [ ] 老详情页 `/reviews/{id}` 和导出 `/reviews/{id}/export` 行为不变（enrich 字段、platform_document_outputs、shared-safe 视图全部回归）
  - [ ] `qc_projection_manifest` 对本阶段所有 run 都有记录；同一 review_run_id 跑两次 findings / qc_finding 都不翻倍
- [ ] **步骤 8：coverage 解耦**
  - [ ] `retrieve_evidence._ensure_source_coverage` + `run_skill_reasoning._apply_coverage_recovery` 保留在活跃节点
  - [ ] 最终报告 `summary.coverage` 由 compiler 产出；`coverage_recovery_*` 事件出现在 `summary.coverage` 明细里
  - [ ] `strategy_review.py` 等未接线节点在 git diff 里零改动
- [ ] **步骤 9：MVP 后评估 + 遗留清理**（非硬指标；推进前完成读路径切换 + chart_qc 规则 catalog 全量 active）
  - [ ] 评估老 `aggregate_findings` 节点的 legacy 聚合角色是否下线；**`generate_report` 保留**（仍是 `analysis_result_json` / `platform_context_json` 的上游，`finalize_run` 原链路仍在消费）；`derive_skill_views` 保留（活跃链路仍在用）；除非未来先把 `analysis_result_json` / `platform_context_json` 的整条生成链一并迁离，否则 `generate_report` 不得下线
  - [ ] 评估 `aggregated_findings_json` + `missing_facts_raw_json` flat 兼容停写的时机
  - [ ] 退役 `_persist_findings` 里的**四条件 bypass gate**（真实契约：`pure chart_qc(all meta) ∧ CHART_QC_COMPILER='new_primary' ∧ state['chart_qc_projection_status']=='ok' ∧ !is_fallback`，不是两条件简化版）+ `is_fallback` keyword 参数一并删除（详情页切到 qc_tables 后）
  - [ ] 退役 `finalize_run` 的 `derived_views_json` merge 逻辑（若 chart_qc 不再需要 legacy 产出）；或固化 merge 作为正式契约
  - [ ] `CHART_QC_*` 系列 flag 评估删除条件与顺序

---

## 9. 一句话决策

> **起点态要锚到 LangGraph workflow，不要错认 deep_agent 为 QC 主链**；
> **不存在的符号立即禁写（#1 #2 #6 + `skill_kind='chart_qc'`）**；
> **`inpatient_cn_base_v1.json` 保留不动（它是 section schema，不是规则载荷）**；
> **规则 catalog 是新建资产（#3 派生结论），gate 从活跃节点抽离（#7），fission 只禁新代码不删老服务（#8），compiler 重写接管三层写入——节点层 + `workflow._persist_findings` + `finalize_run`（#10）**；
> **全部迁移动作由 §5 唯一 flag 表统一管控。**

派工时本文是起点，前四份是终点。两边合起来构成完整的"当前 LangGraph workflow → 新架构"工程路径。
