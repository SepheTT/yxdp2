# NL Clinical Method Authoring v1 Roadmap（2026-04-17）

> 本文档是 **主纲**，只定义 v1 薄链路承诺的事。
>
> 配套文档：
> - `tasks/nl-clinical-method-authoring-adr-appendix-2026-04-17.md` — 所有未验证/延后决策的 ADR
> - `tasks/nl-clinical-method-authoring-v1-impl-sketch-2026-04-17.md` — v1 slice 的实现草案
>
> 取代：
> - `tasks/erhospital-219-skills-workbench-onboarding-2026-04-17.md`（已删）
> - `tasks/archive/clinical-pharmacy-method-pilot-2026-04-17-v2.md`（已归档）
> - `tasks/natural-language-skill-authoring-capability-roadmap-2026-04-17.md`（已归档）

---

## 0. Scope 与反 Scope

### 0.1 v1 Scope（唯一承诺）

**NL Clinical Method Authoring v1** — 让医生通过自然语言描述 + 源文档绑定，产出**病历驱动（case-workflow）的临床 skill**。唯一承诺的薄链路：

```
医生 NL 描述 + 源文档
       ↓
[Normalizer] NL → BlueprintIR YAML（受现有 mappings 白名单约束）
       ↓
[现有 compile_blueprint] → reasoning_schema
       ↓
[Preview 反向渲染] 生成医生可读的自然语言块
       ↓
医生审阅 → 批准 或 修改 NL 重新生成（无增量 diff）
       ↓
[Scoped publish 校验] 填 canonical 字段 + 校验审计字段
       ↓
发布（production 或 draft-only，按 source_type 决定）
```

#### v1 `publish` 的语义（2026-04-19 新增，B1 决策 #2 强制前提）

**v1 的 `publish` ≠ 临床生产使用**。`publish` 的真实语义是：

1. skill 进 library（可被 review selector 发现 + 被 demo/内部测试使用）
2. method 审计链完整：`method_version` / `method_source_doc_id` / `method_compile_hash` / `evidence_citations` 齐
3. skill 被标记为"技术层可演示"状态

**`publish` 不保证的**：

- **不直接对真实患者使用**——每个 skill 在进入真实临床工作流前必须经过独立的**"医生 1:1 打磨 + 验收"流程**（不在本 v1 scope 内，由产品/临床侧另行安排）
- 不代表已通过临床药师签核（主纲 §4 Validation Lane 的 2 位药师 rubric 打分在打磨流程里完成，v1 范围内仅存 baseline 定义）
- 不代表 `rubric 红标`（如 `numeric_threshold_downgraded`）已被人工复核——红标在打磨流程到位前仅为**视觉提示**，供后续打磨环节识别重点核对项

**对外沟通要求**：

- demo / 宣介材料必须同步写 "阈值类 skill 为退化呈现；任何 skill 临床正式使用前需打磨"
- 不能把 v1 `publish=true` 宣称为 "临床可用"

这个定位是决策 #2 采纳选项 A（`numeric_threshold_downgraded → publishable=true + rubric 红标`）的**强制前提**。定位失守则决策 #2 退回选项 B（`publishable=false`）。详见 `tasks/nl-authoring-b1-decision-sheet-2026-04-19.md` §决策 #2。

### 0.2 v1 明确不覆盖（反 Scope）

下列能力 **v1 不建**；每一条有对应 ADR 记录决策依据和延后条件：

- **非病历驱动的 skill**（通用药学问答、教育卡、科研文献分析）→ ADR-02
- **跨病例/队列统计的 skill** → 不在 skill 框架内，属独立 Analytics 模块
- **Ambiguity 主动澄清交互**（LLM 问医生）→ ADR-08
- **Recompile 的增量 diff**（修订只走"重新生成"，不走字段级 diff）→ ADR-09
- **Clinical Facts Schema + 派生字段 + 公式 registry** → ADR-03
- **Section preset inheritance + `inpatient_cn_v2`** → ADR-04
- **DSL 扩展**（数值 ops / iterate / output_schema）→ ADR-05
- **Evidence kind 扩展 + policy 档位扩展 + platform bypass 修复** → ADR-06、ADR-07
- **批量迁移 Excel 里 219 个 skill** → 不覆盖；Excel 仍只是需求画像参考

### 0.3 v1 能产出什么 skill、产不出什么

**能产出**：

- 医生 NL 描述能映射到**现有 `mappings.py:22-34` 的 9 个 section semantic_role** + **现有 `FACT_NAME_MAP` 的 fact path 白名单**的 skill
- 判决结构用现有 4 档（`pass / needs_plan / issue / insufficient`）
- `applies_when` 用现有 4 个 op（`truthy / equals / not_equals / contains`）
- 单 unit 单 checkpoint 粒度
- 证据策略用现有两档（`block` / `downgrade_to_insufficient`），默认 `downgrade_to_insufficient`

**退化可发（warnings + rubric 红标，仍 `publishable=true`）**：

- 需要数值阈值声明的 skill（`eGFR < 60`）→ 走字符串 `contains` 退化，warnings 含 `numeric_threshold_downgraded`
- 需要多段建议性输出的 skill（剂量建议 + 监测计划 + 替代药）→ 退化为单段自由文本

**产不出（`publishable=false`）**：

- 需要逐项遍历的 skill（逐药物审查）→ Normalizer 在 warnings 里告知 `iterate_required`
- 需要派生字段的 skill（基于 eGFR 推结论）→ warnings `insufficient_mapping_coverage`
- 超出 `mappings.py` 白名单的 section/fact → `insufficient_mapping_coverage`

**发布门槛（2026-04-19 修订）**：`insufficient_mapping_coverage` / `iterate_required` 这两类 Normalizer 状态**不允许发布**（与 `publishable=false` 对应），要求医生调整描述或等对应 ADR 决议。"退化可发"的两类保留 `publishable=true`，但 dry-run rubric 强制标注"已退化，需 reviewer 重点核对准确性"。**这是 v1 的特性**——强制用真实需求驱动后续能力扩展，而不是预投。

**关于"退化可发"的 `publish` 语义**：见 §0.1 "v1 `publish` 的语义" 段。v1 `publish` 不等于临床使用；退化 skill 的真实临床投放由独立的"医生 1:1 打磨流程" 兜底。rubric 红标在打磨流程建立前为视觉提示（见 §4.2）。

### 0.4 实施前 3 大风险与开工门槛

本方案不是“文档评审通过就直接写代码”的类型。它最容易先失败的不是 DDL 或 API，而是以下 3 个结构性风险；因此 **PR1 开工前必须先过 Gate 0**（详见 execution backlog）。

**风险 1：NL 表达力风险**

- 当前链路本质上是“自然语言 → 受白名单约束的 BlueprintIR”，不是开放式方法生成器
- 医生真实输入很容易超出 `mappings.py` 的 section / fact 白名单、`compile_blueprint` 的单 unit 粒度、以及现有 `applies_when` 表达力
- 典型失败形态：preview 频繁 reject，医生认为“我描述清楚了但系统不会写”，效率和接受度一起下降

**开工门槛**：

- 先用 10-15 条真实医生风格输入做 mapping coverage spike
- 至少 60% 能进入 preview happy path；所有失败样本都能归类到明确原因（`insufficient_mapping_coverage` / `iterate_required` / `numeric_threshold_downgraded` 等）
- 若失败样本主要集中在“数值阈值 / 逐项遍历 / 派生字段”三类，且占比 > 40%，则 **暂停 PR1**，先回 ADR-03/05 重评估

**风险 2：Runtime 契约风险**

- 即使 NL 能编成 reasoning_schema，也不代表发布后一定会稳定进入 `case + clinical_case + medical_strict` 的正确运行路径
- 当前 medical pipeline、router、launch contract 都有既有语义；只要 canonical 字段装配漏一项，skill 就可能“能发布但跑错入口”
- 典型失败形态：preview/publish 都成功，但真实 run 没进 `ReviewWorkflow`，或者在 reviewer 入口表现为 general/chat 行为

**开工门槛**：

- 在写前端前，先跑通 1 条“生成 draft → publish → 真实 case run”后端 smoke
- 必须证明新生成 skill 会进入 medical review pipeline，而不是 general engine / chat contract
- 若 smoke 不能稳定通过，**暂停 PR2**，先修 contract 装配与 publish gate

**风险 3：验证可信度风险**

- v1 的 facts、dry-run、evidence 约束仍是薄的；尤其 platform findings 还存在 `_source_unit` bypass 已知限制
- 这意味着“能编译、能运行”不等于“医生会相信它能用于发布”
- 典型失败形态：fixture technical pass 很高，但 expert agreement 不稳；或者 findings 因证据不足大量落到 insufficient / blocked，导致 publish 链形同虚设

**开工门槛（2026-04-19 修订）**：

Gate 0 只保留**两条并行**硬阻断，对应风险 1 和风险 2；风险 3 的 trust baseline 下沉为 PR3 前置，不阻断 PR1 开工：

- **G0-T1**：mapping coverage spike（对齐风险 1，见 backlog）
- **G0-T2**：真跑端到端 smoke（对齐风险 2，4 条签收项见 backlog），必须证明 draft dry-run 入口、publish readiness 替代 sandbox gate、run_purpose 默认过滤、draft hash 非稳定指纹标记

trust baseline / reviewer rubric 从 Gate 0 移出，作为 PR3 前置；允许 PR1/PR2 在 Gate 0 过后开工，但**不得宣称"可发布"**，真正 production publish 需 PR3 baseline 就位。

写入这组风险的目的，不是削弱方案，而是避免把"薄链路可实现"误读成"自由自然语言自动产出 production-ready skill"。

---

## 1. 与前两版的关系

| 版本 | 状态 | 主要错误（avoid 重蹈） |
|---|---|---|
| v1: `erhospital-219-skills-workbench-onboarding` | 已删 | 把 Excel 当迁移清单；Step 1 误以为改 gate 就行；重造 DSL compiler；SQL 字段名错 |
| v2: `clinical-pharmacy-method-pilot-v2` | 已归档 | 把"能力储备"改成"单病种闭环 pilot"；仍围绕 219 全量 |
| v3: `natural-language-skill-authoring-capability-roadmap` | 已归档 | Normalizer 过度居中；§6 settled 过度冻结；文档类型混杂；数据模型描述错位；iterate 低估 |

### 本版（v4）的自我约束

- **文档类型分离**：主纲 / ADR 附录 / Implementation Sketch 三份文件，不再混杂
- **主纲只承诺 v1 薄链路**，所有 A/B/C/E 大扩展移入 ADR
- **现状描述严格按真实代码和真实 DB schema 落图**（见 §2）
- **无 "settled" 措辞**；所有 NL authoring 之外的判断都进 ADR 附录的 "Decision deferred" 状态
- **clinical_experience 在 v1 是 draft-only**，不允许发布到 production（ADR-10）
- **publish 校验是 scoped 钩子**，不污染 `skill_service.publish_version` 主路径（Impl Sketch §4）

---

## 2. 真实现状对账表

codex 之前指出我们有一批数据模型描述错位。下表是**按真实 DB schema 和真实代码**重新盘点，作为所有后续设计的事实底座。

### 2.1 `skills` 表（`database_pg.py:247-298`）

| 列 | 类型 | 备注 |
|---|---|---|
| `skill_id` | String PK | — |
| `skill_scope` | String, 默认 `general` | `case` / `general` |
| `execution_profile` | String, 默认 `medical_strict` | `medical_strict` / `general_flexible` |
| `domain_engine` | String | 可为 `clinical` |
| `default_launch_contract_json` | Text | JSON |
| `applicable_review_type` | String | — |

### 2.2 `skill_versions` 表（`database_pg.py:303-344`）

| 列 | 类型 | 备注 |
|---|---|---|
| `section_schema_json` | Text | **完整 schema JSON，不是 preset 引用**（v3 文档误把它写成 preset 列，已改）|
| `facts_contract_json` | Text | 同上 |
| `authoring_meta_json` | Text | preset 引用实际住这里（`authoring_meta_json.preset_refs`）|
| `reasoning_schema_json` | Text | — |
| `runtime_mode` | String, 默认 `default` | `default` / `chat` / `artifact_editor` / `deep_agent_workspace` / `workflow` |
| `runtime_adapter` | String | `clinical_case` / `prompt` / `workflow` / `deep_agent` / 等 |
| `launch_contract_json` | Text | — |
| `is_published` | Integer（不是 `status='published'`）| 0/1 |
| `compiled_dsl_json` | Text | — |

**无**：`section_schema_preset`、`facts_contract_preset`、`source_type`、`source_doc_ids`、`last_dryrun_run_id`、`dryrun_approved_at`（这些在 v3 文档中被当作已有字段使用，实际都需要新增或复用其他载体）。

### 2.3 关键代码锚点

| 能力 | 文件:行号 | 现状说明 |
|---|---|---|
| Blueprint deterministic compiler | `backend/app/blueprint/compiler.py:377` | `compile_blueprint(ir) -> CompileResult`；无 LLM |
| Blueprint IR | `backend/app/blueprint/schema.py:8-24` | `ClinicalLineIR`：name / judge / applies_when / pass_when / needs_plan_when / issue_when / ignore / sections_required/optional / facts_required/optional |
| Blueprint compile HTTP API | `backend/app/api/v1/chart_studio.py:1441` | `POST /chart-studio/blueprint/compile`；stateless，不写 DB |
| Section role 白名单 | `backend/app/blueprint/mappings.py:22-34` | 9 项 |
| Fact path 白名单 | `backend/app/blueprint/mappings.py:37-54` | 5 项左右 |
| Profile router | `backend/app/graph/profile_router.py:45-48` | 硬拒 `general_flexible` 走 medical pipeline |
| Canonical 推断 | `backend/app/services/launch_contract_service.py:139-151` | `runtime_adapter=clinical_case` 或 `domain_engine=clinical` → `runner_scope=case` |
| Analysis skill gate | `backend/app/services/review_service.py:1196-1200` | 当前只校 `execution_profile=medical_strict` + `applicable_review_type != 'general_task'` |
| Publish 入口 | `backend/app/services/skill_service.py:2170` | `publish_version(conn, skill_id, version_id, release_note)`；通用路径，服务 general/workflow/imported 全部 skill family |
| Patient facts 抽取 | `backend/app/graph/nodes/extract_patient_facts.py:725` | 分段 LLM，`httpx.post` 绕开 `llm_client.call_structured` |
| **Clinical 决策事实抽取**（**已存在**，v3 错写成 greenfield）| `backend/app/graph/nodes/extract_clinical_facts_v1.py` + `workflow.py:23,154,199,229-232` | 产出 `clinical_decision_facts`（`state.py:36`），和 `patient_facts` 并存 |
| Platform findings 证据 bypass | `backend/app/graph/nodes/bind_evidence.py:55-56`、`backend/app/graph/nodes/aggregate_findings.py:420+`、`backend/app/graph/nodes/run_reasoning_units.py:1755-1756` | `_source_unit=True` 全局跳过证据降级 |
| `_ensure_analysis_skills` | `backend/app/services/review_service.py:1196-1200` | 只接 `medical_strict` + 非 general_task |

### 2.4 关键优先级文档

按 `00_READ_FIRST_FOR_CODER_CLAUDE.md:7-12` + `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:38-72`：

- **最高架构**：Document-first Method Distillation + Evidence-constrained Runtime
- NL Authoring 是**给医生的入口之一**，不是架构中心
- 审计字段强制：`method_version` / `method_source_doc_id` / `method_compile_hash` / `evidence_citations`
- 成功指标：**Thinking Consistency / Evidence Sufficiency / Expert Agreement**（不是吞吐量）

---

## 3. v1 薄链路定义

### 3.1 承诺交付（minimum viable vertical）

**前端**：

- `/admin/skills/nl-author`（新页）
  - NL 描述输入框（任务目标 / 适用人群 / 判断标准 / 输出要求 / 依据）
  - 源文档绑定区：上传 PDF / 从 KB 选择 / 勾选"经验性 skill"（`source_type=clinical_experience`）
  - Preview 展示区：触发条件 / 判断要点 / 病历章节 / 输出样例 / 证据要求（自然语言 + 可视化块）
  - 修订区：自然语言重新输入（v1 不做字段级编辑；不做增量 diff）
  - 试跑区：选 fixture 病历跑一轮，展示 finding 列表

**后端**：

- 新模块 `backend/app/services/skill_normalizer/`
  - `intent_parse.py` — LLM #1：NL → 6 元组（任务 / 适用人群 / 判断 / 信息源 / 输出 / 依据）
  - `source_binder.py` — 绑定源文档或标 `clinical_experience`
  - `ir_generator.py` — LLM #2：6 元组 + 源文档片段 → BlueprintIR YAML，**受 `mappings.py` 白名单硬约束**
  - `validator.py` — 预校 mappings 白名单；超出时返回 `insufficient_mapping_coverage`
  - `preview_renderer.py` — reasoning_schema → 医生可读块
  - `publish_gate.py` — scoped publish 校验（只对 `authoring_source=nl_clinical_method_authoring_v1` 的 skill 生效）

- 4 个 API（2026-04-19 修订）：
  - `POST /skill-normalize/preview` — NL + source → preview + warnings + draft_id
  - `POST /skill-normalize/revise` — draft_id + 新 NL → 重新生成完整 preview（v1 无 diff）
  - `POST /skill-normalize/dryrun` — 新增，接 `draft_version_id`，跑一个 `run_purpose='authoring_dryrun'` 的 review run，返回 run_id + findings（详见 impl sketch §3.4、§5.2）
  - `POST /skill-normalize/publish` — 按 source_type **上游分流**：`clinical_experience` 不调 `skill_service.publish_version`，保持 `is_published=0`，返回 200 + `status='draft_only'`；`guideline_doc` / `hospital_protocol` 调 `skill_service.publish_version`（其 sandbox gate 已改为调 `resolve_publish_readiness()`，承接 dry-run 批准），返回 200 + `status='published'`。详见 §4.4 + impl sketch §5.3

- 现有 `POST /chart-studio/blueprint/compile` **直接复用**，不修改

### 3.2 利用现有能力 as-is（不改）

v1 薄链路 **不修改** 以下文件：

- `backend/app/blueprint/{schema,compiler,parser,mappings,validator}.py`
- `backend/app/chart_platform/presets/sections/inpatient_cn_base_v1.json`
- `backend/app/chart_platform/presets/facts_contracts/chart_qc_inpatient_v1/*`
- `backend/app/graph/nodes/extract_patient_facts.py`
- `backend/app/graph/nodes/extract_clinical_facts_v1.py`
- `backend/app/graph/nodes/bind_evidence.py`
- `backend/app/graph/nodes/run_reasoning_units.py`
- `backend/app/graph/nodes/aggregate_findings.py`
- `backend/app/graph/profile_router.py`
- `backend/app/services/launch_contract_service.py`

**`backend/app/services/skill_service.py` 有可控修改**（2026-04-19 修订，对齐 ADR-20）：`publish_version()` 里 `if not is_general: fetch sandbox_runs` 段改为调 `resolve_publish_readiness()`；其他主逻辑不动。原方案"单行 dispatch 不改主逻辑"的承诺在代码事实前不成立（`skill_service.py:2242` 硬门），不改则 NL-authored 发布系统性失败。

`backend/app/services/skill_run_router_service.py` 的 `_load_skill_route_meta` 也会有小改动（去掉"无 published 则 fallback draft"的 CASE；没 published 就拒绝路由），属于保守收严，不放大 v1 scope。

除上两条外，这些文件的能力在 v1 阶段按现状被消费。任何触发修改上列文件的需求，必须先走 ADR 流程（见附录）。

### 3.3 新增 DB 字段（最小集）

详细 DDL 见 Impl Sketch §2。本文只列目的与归属决策：

- **`skill_versions.authoring_source`** (VARCHAR NOT NULL, default `manual`) — 取值 `nl_clinical_method_authoring_v1` / `manual` / `imported` 等。**归属版本级（不是 skill 级）**，原因见 ADR-15；用于 publish 分流 scoped gate
- `skill_versions.source_type` (VARCHAR) — `guideline_doc` / `hospital_protocol` / `clinical_experience`
- **`skill_versions.method_source_doc_id`** (VARCHAR) — **主来源文档 UUID（单数）**，对齐 `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md:62` 审计字段强制要求。非 `clinical_experience` 时必填；`clinical_experience` 时为 NULL。值为 `source_doc_ids_json` 中被标记为"主来源"的那一份（通常是 Normalizer 引用条款最多的文档或医生人工指定）
- `skill_versions.source_doc_ids_json` (TEXT) — JSON array，**完整多文档集合**（含主来源和补充来源）；`clinical_experience` 时为空
- `skill_versions.method_version` (VARCHAR) — 语义版本
- `skill_versions.method_compile_hash` (VARCHAR) — SHA-256
- `skill_versions.last_dryrun_run_id` (VARCHAR, loose FK) — 挂最近一次试跑的 run_id
- `skill_versions.dryrun_approved_at` (TIMESTAMP) — 医生在 UI 批准试跑的时刻

**`method_source_doc_id` 与 `source_doc_ids_json` 的关系**（ADR-16）：

- `method_source_doc_id` 是**主来源**（单数，用于审计主链、method 追溯、同 skill 的版本对比）
- `source_doc_ids_json` 是**完整来源集合**（多数，含主来源 + 所有补充文档）
- 约束：若 `source_doc_ids_json` 非空，`method_source_doc_id` 必须是其中一个 UUID
- `clinical_experience` 时两者都为 NULL；审计链用 `source_type='clinical_experience'` + skill 作者 ID 兜底追溯

其他扩展（`clinical_facts_schema_ref` / `section_preset_ref` 等）**不加**，通过既有 `authoring_meta_json` 承载引用关系。

**防漂移约束**（ADR-15）：

- `publish_version` 的 scoped dispatch 必须按 **`skill_versions.authoring_source`** 分支，**禁止**按 skills 表字段分支（因为同一 skill 可能有不同 authoring path 的版本并存）
- Migration 对已有行回填 `manual`；新建 version 必须显式写 authoring_source
- 旧版本不回溯改；publish 时只看当前要发布的这个 version 的 authoring_source

### 3.4 明确不做（v1 阶段）

见 §0.2 反 Scope。每条对应 ADR 记录延后条件。

### 3.5 风险：mapping 覆盖天花板

v1 薄链路受 `mappings.py` 白名单硬约束。预期：

- **前期**（v1 上线后前 N 个 skill）：大量 skill 命中 `insufficient_mapping_coverage`，Normalizer warnings 指出缺 XX section_role 或 XX fact_path
- **响应机制**：每条 warnings 分类汇总，触达某阈值（如同一 section_role 缺失 ≥ 3 次）启动对应 ADR 评估
- **不是 bug 是特性**：强制真实需求驱动扩展，避免预投

对应观测指标见 §5。

### 3.6 v1 已知限制：Platform findings 的 `_source_unit` evidence bypass

**v1 不修复此问题**。本节明确记录限制、影响、监控与重评估条件，避免误以为已解决。

#### 限制描述

v1 薄链路生成的 skill 在运行时走 `run_reasoning_units` platform 路径。现有代码对 platform findings（`finding._source_unit=True`）**全局跳过证据降级**：

- `backend/app/graph/nodes/bind_evidence.py:55-56` — platform findings 跳过 insufficient 降级
- `backend/app/graph/nodes/aggregate_findings.py:420+` — platform findings bypass 证据门（issue/needs_plan 桶无证据不降级）
- `backend/app/graph/nodes/run_reasoning_units.py:1755-1756` — platform findings 跳过"无病历原文证据"的 block/downgrade

#### 影响范围

- v1 发布的所有 NL-authored skill 都受影响（因为默认走 platform_prompt 路径）
- Finding 的 evidence 字段可能为空或仅含 LLM 在 task_template 内自主引用的文本
- Reviewer 在 UI 看到 finding 时，**缺少可机器验证的 section_id + char_range 依据**
- 风险：LLM 可能在 task_template 里引用实际不存在的章节片段，当前无校验

#### 为什么 v1 不修

- 涉及 3 处代码协调修改，改动面独立评估未做
- 修复正确方案需要先决定 evidence kind 结构（见 ADR-06 延后状态）和 evidence validator（校验引用的 section_id + char_range 真实存在）
- 在无 evidence kind 架构下强行让 platform findings 产出 evidence，可能引入 "LLM 幻觉引用" 新风险

#### 如何监控

**重要前置**：`_source_unit` 标记目前**仅活在内存 state**（`run_reasoning_units.py` 给 finding 打标后，`aggregate_findings.py:420+` 等节点消费），**`findings` 表 schema 不持久化这个字段**（真实表字段见 `database_pg.py:642`：`finding_id / run_id / finding_type / risk_level / trigger_conditions_json / reasoning_path / recommendation / confidence_score / blocked`）。v1 不改 findings 表；监控采用**近似方案**：

**近似方案**：通过 `skill_versions.authoring_source` 反查哪些 run 是 NL-authored skill 产生的，聚合这些 run 的 `findings` 与 `evidence_links` 关系。理由：NL-authored skill 走 platform 路径产生的 findings 约等于带 `_source_unit=True`（走 platform 轨），虽有少量漏（rule-based 分支也可能产出 findings）但对聚合指标足够。

v1 必须随 §5 观测一起上线的 **bypass 专项监控**（所有 SQL 基于真实表：`findings` / `evidence_links` / `review_runs.skill_ids_json` / `audit_runs.skill_version_bundle_json`，详细 SQL 见 Impl Sketch §7.5）：

| 专项指标 | 定义 | 告警阈值 |
|---|---|---|
| NL-authored finding 空 evidence_links 占比 | 对 `authoring_source='nl_clinical_method_authoring_v1'` 的 skill 产生的 `findings`，关联 `evidence_links` 表为空的比例 | > 30% 告警 |
| Reviewer "无法判断依据" 打分 | Validation lane rubric 的"证据充分性"项 < 3 分的 finding 比例 | > 20% 告警 |
| 抽样 red-team 命中 | 每月 1 轮：从近 30 天 NL-authored skill run 抽 10 份 `findings`，人工核对 evidence_links 的 `quote_text` 是否真实出现在病历章节中 | 发现幻觉引用 ≥ 1 次告警 |

**精确方案延后**：要精确监控"platform finding 且无 evidence"需给 `findings` 表加 `source_kind` 或 `is_platform_source` 列。这个改动面涉及 `run_reasoning_units.py` 写入 + `aggregate_findings.py` 聚合 + `bind_evidence.py` 写入链路，属于 ADR-14 范围，v1 不做。

#### 重评估触发信号（进入 ADR-14 评估）

- 任一监控指标持续 2 周超阈值
- Reviewer 累计反馈 "AI 给的依据找不到" ≥ 3 次
- Red-team 抽样发现 LLM 幻觉 section 引用 ≥ 1 次
- v1 发布 skill 数 ≥ 10 后，上述三条任一命中 → ADR-14 从 Deferred 转 Under Review

在 ADR-14 决议前，v1 保持这条已知限制不修。

---

## 4. Validation Lane（强制）

codex P0-2 要求"能力储备与验证闭环不可分开"。v1 必须配套以下验证轨，否则不允许任何 NL-authored skill 进入 production。

### 4.1 Fixture

- **Canonical fixtures**（3 类）：
  - 典型住院病历（中等复杂度 + 章节完整 + OCR 质量高）
  - 老年多重用药病历（多系统 + 长用药史）
  - 肿瘤住院病历（抗肿瘤 + 检查检验报告多份）
- **Adversarial fixture**（1 类）：
  - 脏 OCR + 章节顺序错乱 + 部分必需章节缺失
- **脱敏责任**：脱敏责任人 + 合规签字文档必须齐全才允许入库

Fixture 必须有对应的**专家 baseline**：每份 fixture 由至少 2 位药师独立标注"如果我做这份病历的 XX 审查，我会给出什么 finding"，作为 expert agreement 的参照。

### 4.2 Reviewer + Rubric

**Reviewer**：至少 2 位药师（包含 1 位高级职称），独立评审每份 draft skill 的 dry-run 输出。

**Rubric**（5 维度，每维度 1-5 分）：

1. 证据充分性：finding 是否都指向可核对的病历/指南原文
2. 思考一致性：finding 的逻辑链是否能追溯到 skill 声明的判断规则
3. 临床合理性：finding 的判决（issue/needs_plan/reasonable/insufficient）是否与药师判断一致
4. 输出结构完整性：是否缺失关键模块（如只报问题没给建议）
5. 严重性分级正确性：风险标签（high/medium/low）是否匹配临床严重度

**Rubric 红标的分阶段语义（2026-04-19 新增，B1 决策 #2 配套）**：

v1 阶段的 preview/rubric 打分界面会对某些退化路径（`numeric_threshold_downgraded` 等）显示**红标视觉提示**。红标的真实作用随阶段不同：

| 阶段 | 红标受众 | 红标作用 |
|---|---|---|
| v1 阶段（当前，无临床药师打磨流程）| 作者 + 内部 demo | **仅为视觉提示**，不作为 publish 门禁；提示"这条是退化产出，真实临床使用前必须打磨" |
| 打磨流程到位后 | 临床药师 | 打磨环节的**重点核对锚点**，被 rubric 打分消费（"证据充分性" + "临床合理性"两项必验）|

在打磨流程建立前，红标不会阻断 publish；但会在 preview 面板持续存在，作为打磨环节读取的遗留信号。对齐 §0.1 "v1 `publish` 的语义" 里"publish ≠ 临床使用"的定位。

### 4.3 Thresholds（发布门槛）

NL-authored skill 允许 **publish 到 production** 的硬门槛（`source_type != clinical_experience`）：

| 指标 | 阈值 |
|---|---|
| Fixture 覆盖 | ≥ 3 份 canonical + 1 份 adversarial 全部跑过 |
| Expert agreement Cohen's kappa | ≥ 0.7 |
| 证据充分性评分均值 | ≥ 4.0/5 |
| 严重性分级误报率（false-high-severity）| ≤ 10% |
| Dry-run technical pass rate | 100%（不允许 pipeline exception） |

### 4.4 `clinical_experience` 在 v1 是 draft-only

ADR-10 决议：`source_type=clinical_experience` 的 skill 在 v1 阶段**不允许发布到 production**。

**Publish 语义（统一口径，避免歧义）**：

- `POST /skill-normalize/publish` 对 `source_type=clinical_experience` 的 draft **走专门分支**：
  - **不调** `skill_service.publish_version`
  - 仅更新 skill_versions 的审计字段（method_compile_hash / method_version 等），`is_published` 保持 `0`
  - API **返回 200** + `status='draft_only'` + `reason='clinical_experience_draft_only'`
  - 对医生是成功路径（创建 draft 成功，明确告知限定为 draft），不是错误
- `POST /skill-normalize/publish` 对 `guideline_doc` / `hospital_protocol` 走通用路径调 `publish_version`，成功返回 200 + `status='published'`
- publish_gate 内的 `clinical_experience_production_forbidden` 检查**保留作为后备防线**（其他代码路径意外调 publish_version 时拦住），但正常流程不触发
- 允许 clinical_experience draft 在工作台以 **draft 模式运行**（skill 选择器用特殊标记，不进 review pipeline 主生产流）
- 未来（ADR-10 触发解除条件）：由质控办手工升级 draft → production，条件是额外补充源文档 **或** 累计 draft mode 通过 ≥ 10 份 fixture

### 4.5 Publish 后告警与人工复核（不自动 revoke，不污染 status 枚举）

**v1 不做自动 revoke**（避免误伤在途生产 review）。机制改为"告警 → 人工复核 → 人工决定处置"。

**重要约束**（对齐 codex P1 反馈）：**v1 不新增 `skills.status='suspended'` 枚举值**。现有 status 枚举（`draft/published/archived`）跨 lifecycle / market / 生命周期多处消费（`skill_lifecycle_service.py:95,146` / `schemas/market.py:19`），加新值会打穿市场接口、生命周期转换、列表页过滤等多处。改用**独立的"受限发布标记"**：新增 `skills.publish_restricted` BOOLEAN（默认 `false`），与现有 status 枚举**正交**。

| 信号 | 自动动作 | 人工动作 |
|---|---|---|
| 任一 §5 观测指标跌破告警阈值 50%（持续 2 周）| 企微/邮件告警 → 质控办 + skill 作者 + 运维，写 `nl_authoring_alerts` 表 | 48 小时内人工 review，决定：① 回 draft（skill_versions.is_published=0），② rollback 到上个版本，③ 接受告警不动作（需说明） |
| Reviewer 或药师用户反馈严重问题 | 无自动动作 | 质控办收集反馈 → 走上述人工 review 流程 |
| 连续 2 个版本被人工 rollback | 自动设 `skills.publish_restricted=true` + 通知质控办 | 新版本发布需额外审批 token；解除 restricted 需至少 1 位高级职称药师签字调 `POST /skills/{id}/lift-restriction` |
| 自动 revoke | **不做**（v1 范围内禁用）| — |

**`publish_restricted` 与现有 status 枚举的正交关系**：

- status 枚举（`draft/published/archived`）不变，继续控制 lifecycle 转换
- `publish_restricted=true` 只影响**新版本发布**：`publish_version` 检测到 `skills.publish_restricted=true` → 拒绝或要求 extra token
- 不影响：当前已发布版本的运行、archive 流程、市场列表展示（可选在 UI 加"受限"标记，不是状态）

实现见 Impl Sketch §7.4。

---

## 5. 观测指标（六类，强制）

codex P1-5 要求。下表是 v1 上线必须同步上线的观测。

| 指标 | 定义 | 数据源 | 告警阈值 |
|---|---|---|---|
| 1. NL → IR 成功率 | 从 NL 进入到成功生成 BlueprintIR YAML 的比例 | `skill_normalizer` 日志 | < 70% 持续 4 周告警（v1 早期可能波动，不误报）|
| 2. Compile 失败分类 | YAML parse / mapping drift / schema validation 三类分布 | `chart_studio.blueprint_compile` 错误堆栈 | 任一类 > 20% 告警 |
| 3. Dry-run 通过率 | 发布前试跑 no-exception 的比例 | `review_service` run status | < 90% 告警 |
| 4. Evidence sufficiency | 发布后生产 run 的 finding 证据覆盖率 | `aggregate_findings` 输出聚合 | < 80% 告警 |
| 5. Expert agreement | 采样 run 的药师 vs AI kappa | Reviewer 人工打分 | < 0.6 告警 |
| 6. 回退率 | 30 天内版本被**人工** rollback 或重大修订的比例 | publish 事件流 + §4.5 人工处置记录 | > 15% 告警 |

**告警行为**：触发告警 = 通知人工（企微/邮件），不自动动作。处置流程见 §4.5。

**额外特定观测**（Mapping 覆盖天花板）：

- `insufficient_mapping_coverage` warnings 按 `missing_role` / `missing_fact_path` 分类汇总
- 累计同一缺失项 ≥ 3 次 → 触发对应 ADR review（看是否升级决策）

**额外特定观测**（`_source_unit` bypass，见 §3.6）：

- Platform finding 空 evidence 占比 > 30% 告警
- Reviewer "证据充分性"评分 < 3 的 finding 比例 > 20% 告警
- Red-team 抽样幻觉引用 ≥ 1 次告警

仪表板：`v_nl_authoring_quality`（PG view 或 Grafana 面板），每日刷新，每周 review 会。

---

## 6. v1 完成信号

v1 薄链路被认为"**跑通**"的充分条件：

1. 至少 3 份由医生 NL 输入 + 产出的 skill 通过 §4.3 全部 thresholds
2. 医生用户路径上**从未**接触过任何 §2.4 规范中禁止暴露的技术字段（blueprint YAML / reasoning_schema / selectors 等）
3. §5 六类观测指标有完整 30 天生产数据
4. `insufficient_mapping_coverage` warnings 的分类汇总被 review 过，至少一条 ADR（A/B/C/E 中任意）由真实 warnings 驱动被触发评估（不一定决议通过；关键是**数据驱动**而非预投）
5. `clinical_experience` draft-only 策略至少有 1 份真实 draft 走过，验证门禁有效

达到上列 5 条之后，才启动 A/B/C/E 的能力扩展（按 ADR 决议执行）。

---

## 7. 本文档的 Review 挑战邀请

请 codex 重点审视以下**仍存在判断风险**的点：

1. §3.5 "Mapping 覆盖天花板是特性不是 bug"——真的能撑住医生体验吗？如果前 10 个 skill 都因 mapping 不够被拒，医生流失，ADR 流程再好也白搭。是否需要加"Normalizer 用 warnings + 半自动建议"做降级体验
2. §3.6 `_source_unit` bypass v1 不修的限制——v1 已知限制明确标注，监控指标已布；但前 10 个生产 skill 如果都命中"空 evidence > 30%" 告警，ADR-14 的触发会不会太晚（用户已经受损）？
3. §4.4 `clinical_experience` draft-only——阈值（累计 draft mode 通过 ≥ 10 份 fixture）合理吗？太严可能永远不升级，太宽又失去管制意义
4. §4.5 告警 + 人工复核的 48 小时响应窗口——能不能真做到？如果做不到，"不自动 revoke" + "不扩展 status 枚举"（ADR-17）会让问题 skill 继续跑多久？可能需要补"告警期间 publish_restricted 自动触发"的折中，但 v1 范围内仍需人工
5. §5 观测指标 1 "NL → IR 成功率 < 70% 持续 4 周告警"——阈值没有经验数据支持；v1 上线早期很可能持续低于 70%，4 周窗口也没做数学模型
6. §2.3 "v1 不修改 `profile_router.py`"——但 `profile_router.py:45-48` 对 general_flexible 的拒绝会不会在某些 NL skill 变 clinical_case 的过程中绕不开？
7. §3.3 `authoring_source` 放 `skill_versions`（决策已做，ADR-15）——防漂移约束"publish 分支必须按 version 看"是否会被其他后续改动破坏？需要 linter/test 守护吗？

---

## 8. 参考文档

- `00_READ_FIRST_FOR_CODER_CLAUDE.md`
- `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`
- `tasks/reasoning-unit-design-2026-04-06.md`
- `tasks/chart-workbench-guided-skill-creation-design-v2-2026-04-17.md`
- `tasks/nl-clinical-method-authoring-adr-appendix-2026-04-17.md`（本文配套）
- `tasks/nl-clinical-method-authoring-v1-impl-sketch-2026-04-17.md`（本文配套）
- `tasks/nl-clinical-method-authoring-v1-execution-backlog-2026-04-17.md`（本文配套，可执行 backlog）

---

## 9. Review / Lessons（待回填）
