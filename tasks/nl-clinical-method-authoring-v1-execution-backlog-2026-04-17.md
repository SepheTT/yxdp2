# NL Clinical Method Authoring v1 — Execution Backlog（2026-04-17）

> **严格绑定 v1 薄链路**，不扩张到 A/B/C/E 大能力。每条任务都可拿去起 PR。
>
> 配套主纲：`tasks/nl-clinical-method-authoring-v1-roadmap-2026-04-17.md`
> 配套 ADR：`tasks/nl-clinical-method-authoring-adr-appendix-2026-04-17.md`
> 配套实现草案：`tasks/nl-clinical-method-authoring-v1-impl-sketch-2026-04-17.md`

---

## 分组（2026-04-19 修订）

- **Gate 0 — 开工前风险清单**（**2 个前置任务并行**；原 G0-T3 trust baseline 下沉为 PR3 前置，不阻断开工）
- **契约决策时点**（新增节，见下文；B/C 决策随 T3/T4-T5 节奏拍板）
- **PR1 — 后端骨架 + DDL + scoped publish gate + preview 最小链路**（**7 个任务**，新增 T4a resolver 切换、T4b 去 draft fallback）
- **PR2 — 前端最小页 + preview + warnings + dry-run approval**（3 个任务）
- **PR3 — validation lane + fixtures + metrics + dashboard + 告警人工复核**（4 个任务，含 T2a 前置核实任务）

共 **16 个任务**。任务内依赖用 `前置` 字段标出。

---

## Gate 0 — 开工前风险清单

### [G0-T1] Mapping coverage spike — 医生自然语言表达力摸底

**目标**：在写任何 API 前，先验证 v1 的 `mappings.py` 白名单 + BlueprintIR 表达力，能否承接真实医生风格输入；明确哪些失败属于 v1 有意拒绝，哪些失败说明 scope 设错了。

**涉及文件 / 模块**：

- `backend/app/blueprint/mappings.py`（只读核对，不改）
- `backend/app/blueprint/compiler.py`（只读核对，不改）
- `tasks/nl-clinical-method-authoring-v1-roadmap-2026-04-17.md` §0.4 / §3.5（回填结论）
- 新增 `tasks/nl-authoring-gate0-mapping-coverage-note-2026-04-18.md`

**具体动作**：

1. 收集 10-15 条真实医生风格输入，覆盖：
   - 可映射 happy path
   - 数值阈值（如 `eGFR < 60`）
   - 逐项遍历（如逐药审查）
   - 派生字段/公式
   - 多段输出要求
2. 对每条输入做人审编译演练：
   - 能否落到现有 section / fact / precondition 白名单
   - 若不能，失败主因是什么
   - 是否属于 v1 明确拒绝而非 bug
3. 形成失败类型分布和建议动作：继续 v1 / 缩 scope / 触发 ADR

**前置依赖**：无

**验收标准**：

1. `tasks/nl-authoring-gate0-mapping-coverage-note-2026-04-18.md` 完成，逐条记录样本、是否可编译、失败原因、建议
2. 至少 **60%** 样本能进入 preview happy path；失败样本均能归类，不允许出现大量“说不清为什么失败”
3. 若“数值阈值 / 逐项遍历 / 派生字段”三类合计占失败样本 > 40%，文档必须显式写明：**暂停 PR1，先回 ADR-03/05**
4. 备忘录获产品/临床 owner 至少 1 人确认，才能进入 PR1-T1

**Out of scope**：

- 不修改 `mappings.py`、`compiler.py` 或任何 runtime 代码
- 不为了提高覆盖率临时放宽白名单
- 不在 Gate 0 阶段承诺 DSL 扩展

---

### [G0-T2] Runtime contract smoke — **真跑 smoke**（2026-04-19 修订）

**目标**：在进入 PR1-T4/T5 实现前，跑通一条可验证的端到端 smoke，证明 NL-authored skill 的 dry-run → publish → production review run 链路在现有代码事实上能咬合。**不再是"写备忘录"任务，是可运行代码 + 签收证据。**

**涉及文件 / 模块**：

- 只读核对：`backend/app/graph/profile_router.py`、`backend/app/services/launch_contract_service.py`、`backend/app/services/review_service.py`、`backend/app/services/skill_service.py:2170-2338`（publish_version）、`backend/app/services/skill_run_router_service.py:87-147`
- 新增 smoke 脚本：`scripts/gate0_nl_authoring_smoke.py`（端到端）
- 产出备忘：`tasks/nl-authoring-gate0-runtime-contract-smoke-2026-04-18.md`（记录 smoke 结果 + 失败排查顺序）

**具体动作**：

1. 造一份最小 NL-authored draft version（直接写 DB，不依赖还不存在的 Normalizer API；`authoring_source='nl_clinical_method_authoring_v1'` + 固定 reasoning_schema + `run_purpose` 相关字段到位）
2. 跑 `POST /skill-normalize/dryrun` 的最小等价逻辑（临时放 scripts 里；正式 API 在 PR1-T4 建）：写 `review_runs` + `run_purpose='authoring_dryrun'`；走 review workflow
3. 模拟 approve：写 `skill_versions.last_dryrun_run_id` + `dryrun_approved_at`
4. 调 `publish_version()`（已按 D8 接入 `resolve_publish_readiness`）；断言 publish 成功，**不走 sandbox_runs 路径**
5. 跑一次 production review（skill_id 路径），断言 run 进 `ReviewWorkflow`，`run_purpose='production_review'`

**前置依赖**：impl sketch §4.7 `resolve_publish_readiness()` 的最小可用实现（可在 smoke 脚本里临时内联，不算 PR1 代码）

**验收标准（4 条必须同时过）**：

1. **draft dry-run 能跑**：`POST /skill-normalize/dryrun` 的等价逻辑能跑起 `is_published=0` 的 draft version，run 完成并产出 ≥1 条 finding
2. **publish readiness 替代 sandbox gate**：`publish_version()` 对这个 version 发布成功，**不查 `sandbox_runs`**；现有 `manual` skill 的 publish 测试全绿（回归）
3. **run_purpose 默认过滤生效**：dry-run 那条 run 在 `production_skill_runs_view`、`list_skill_runs` 默认返回、`v_nl_authoring_evidence_link_monitor` **都不出现**；production review 那条 run 在上述视图/接口都正常出现
4. **run_purpose 可分类区分 draft 与 production**（作为 method_hash 稳定性的**代理信号**；2026-04-19 修订——原方案塞 `audit_runs.trace_json` 不可行，该列不存在，真实列名是 `retrieval_trace_json`，见 `database_pg.py:694`；且 `retrieval_trace_json` 语义是 retrieval 阶段 trace，不该承担 method 状态标记）：draft dry-run 对应 row 的 `review_runs.run_purpose='authoring_dryrun'`；production run 对应 row 的 `run_purpose='production_review'`；两者显式不同。最终字段级 `method_hash_stable` / `is_draft_audit` 设计推迟到 ADR-14 / PR3 范围，本 Gate 0 阶段不做。详见 `tasks/nl-authoring-gate0-runtime-contract-smoke-2026-04-18.md` §2 签收项 ④ 说明

任一条未过 → **PR1-T4/T5 不得开工**（但 T1/T2/T3 可以并行推进，不阻断 DDL 和 normalizer 模块骨架）。

**Out of scope**：

- 不在 Gate 0 阶段写完整 Normalizer（intent_parse / ir_generator 的完整实现属 PR1-T2）
- 不改 `profile_router.py` / `review_service.py` 主逻辑
- 不实现前端

---

## 契约决策时点（2026-04-19 新增）

B/C 组决策不阻断 PR1 开工，但有明确的**最晚决策时点**，避免写到中途发现契约没定：

| 决策项 | 最晚时点 | 理由 |
|---|---|---|
| source doc 权限/可见性规则（D18）| PR1-T3 前 | T3 的 `source_binder` 就要用；用错维度（visibility_scope vs kb_tier）会把 production source gate 实现错 |
| 数值阈值 skill 政策（D15）| PR1-T3 前 | T3 的 acceptance criteria 在定义 `publishable=true/false`；必须先确认"退化可发 + rubric 红标" |
| `applicable_review_type` 枚举 + 推断规则 | PR1-T4/T5 前 | 影响 canonical contract 和 runtime 对接；T4 gate 校验 / T5 canonical 装配前必须冻结 |

任一决策超过最晚时点未拍板 → **对应 PR 任务暂停**，由项目 owner 发起决策会议。

---

## PR1 — 后端骨架

### [PR1-T1] DDL migration — skills + skill_versions 新增字段（ADR-15/16/17 落地）

**目标**：为 v1 薄链路准备 DB schema，落实 ADR-15（`authoring_source` 版本级）、ADR-16（`method_source_doc_id` 主来源）、ADR-17（`publish_restricted` 独立 flag 不扩 status 枚举）。

**涉及文件 / 模块**：

- `backend/app/core/database_pg.py`（新增 Column + migration DDL）
- `backend/app/core/migrations/`（如项目有独立 migration 目录，加新 migration 文件）

**具体改动**（按 impl sketch §2.1 + §2.2）：

```sql
-- ADR-17: 独立 publish_restricted flag，不扩展 skills.status 枚举
ALTER TABLE skills ADD COLUMN IF NOT EXISTS publish_restricted BOOLEAN NOT NULL DEFAULT false;

-- ADR-15: authoring_source 版本级
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS authoring_source VARCHAR NOT NULL DEFAULT 'manual';
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS source_type VARCHAR;

-- ADR-16: method_source_doc_id 主来源（单数，审计主字段），对齐最高优先级文档
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS method_source_doc_id VARCHAR;

ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS source_doc_ids_json TEXT;
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS method_version VARCHAR;
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS method_compile_hash VARCHAR;
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS last_dryrun_run_id VARCHAR;
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS dryrun_approved_at TIMESTAMP;
```

**回填策略**：

- 旧 skill_versions 行回填 `authoring_source='manual'`（default 自动生效）
- 旧 skills 行 `publish_restricted=false`（default 自动生效）
- 其他新字段不回填（allow NULL）

**前置依赖**：无

**验收标准**：

1. Migration 能在本地 + CI 干净跑过；回滚脚本可用
2. 新字段在 SQLAlchemy ORM 模型里对应可读可写
3. **ADR-15 守护测试**：新增 `tests/unit/test_skill_versions_authoring_source_default.py`
   - 旧代码路径（手工新建 / bundle import）不显式传 authoring_source → 默认 `manual`
   - `nl_clinical_method_authoring_v1` authoring 路径创建 version 时**必须显式传**（此验证等 PR1-T5 落地后补进 integration 测；T1 阶段先断言 default 生效）
4. **ADR-17 守护测试**：新增 `tests/unit/test_skill_publish_restricted_default.py`
   - 现有 skill 插入不传 publish_restricted → 默认 false
   - 现有 `skill_lifecycle_service` 和 `market` 相关测试全绿（无回归）—— `publish_restricted` 与 status 枚举正交，不污染现有逻辑
5. **ADR-16 守护测试**：新增 `tests/unit/test_method_source_doc_id_default.py`
   - 新 version 不传 method_source_doc_id → 默认 NULL（清楚表达"尚未指定"）
   - 约束（非 clinical_experience 必填 + 必须在 source_doc_ids_json 内）由 PR1-T4 的 publish_gate 执行，不在 DDL 层

**Out of scope**：

- 不实现 publish scoped gate 的校验逻辑（PR1-T4）
- 不实现 publish_restricted 的 publish 时检查（PR3-T3）
- 不新增任何针对 `clinical_facts_schema` / `section_preset` 的列

---

### [PR1-T2] skill_normalizer 模块骨架 + LLM prompts

**目标**：建立 `skill_normalizer` 模块目录，实现 intent_parse / source_binder / ir_generator / validator / preview_renderer 的首版逻辑 + 对应 prompt 文件。

**涉及文件 / 模块**：

- 新增 `backend/app/services/skill_normalizer/`
  - `__init__.py`
  - `models.py`（Pydantic：`IntentTuple` / `ClinicalLineDraft` / `BlueprintDraft` / `PreviewDict` / `SourceSpec`）
  - `intent_parse.py`（LLM #1）
  - `source_binder.py`（校验 kb_documents 存在 + clinical_experience 模式）
  - `ir_generator.py`（LLM #2：6 元组 → BlueprintDraft；Pydantic enum 硬约束 section_role / fact_path 白名单）
  - `validator.py`（Draft 的结构/语义预校）
  - `preview_renderer.py`（reasoning_schema → 医生可读块）
- 新增 `backend/app/llm/prompts/skill_normalizer/`
  - `intent_parse.md`
  - `ir_generate.md`
  - `preview_render.md`（可用模板代替 LLM 调用）
- 新增 `backend/tests/unit/`
  - `test_skill_normalizer_intent_parse.py`（mock LLM）
  - `test_skill_normalizer_ir_generator.py`（mock LLM + enum 约束用例）
  - `test_skill_normalizer_validator.py`
  - `test_skill_normalizer_preview_renderer.py`

**前置依赖**：PR1-T1（模块需要新字段来 persist draft）

**验收标准**：

1. `intent_parse.parse(nl)` 输入医生 NL，输出 `IntentTuple`（缺失维度字段为 `None` 不伪造）
2. `ir_generator.generate(intent, source)` 在 `SECTION_NAME_MAP`（`mappings.py:22-34`，9 项）+ `FACT_NAME_MAP`（`mappings.py:37-54`）+ `_SUPPORTED_OPS`（`compiler.py:179`，4 项）白名单外的输出会被 Pydantic 拒绝
4. `validator.validate(draft)` 能识别：`clinical_lines` 为空、`judge` 过短/过长、`sections_required` 为空、`applies_when` path 不在白名单
5. `preview_renderer.render(reasoning_schema)` 不输出任何技术字段名（`section_selectors` / `fact_selectors` / `unit_id` 等），只输出医生可读结构（主纲 §3.1）
6. 所有单测 mock LLM，不实际调用远端

**Out of scope**：

- 不实现 HTTP API endpoint（PR1-T4）
- 不实现 publish_gate（PR1-T4）
- 不实现 method_compile_hash（PR1-T5）
- 不做数值比较 op 支持（ADR-05a Deferred）
- 不做 iterate（ADR-05b Deferred）
- 不做 ambiguity 主动澄清（ADR-08 Deferred）

---

### [PR1-T3] blueprint compile 复用 + draft 持久化

**目标**：连通 `skill_normalizer` 到现有 `compile_blueprint`；把 preview 流程的中间产物持久化到 `skill_versions`（`is_published=0`）。

**涉及文件 / 模块**：

- 新增 `backend/app/services/skill_normalizer/pipeline.py`（串联 intent_parse → source_binder → ir_generator → validator → compile_blueprint → preview_renderer → persist draft）
- 可能直接函数调用 `app.blueprint.compiler.compile_blueprint` + `app.blueprint.parser.parse_blueprint`（不走 HTTP 自调），见 `chart_studio.py:1441` 的等价逻辑
- `skill_versions` 持久化逻辑：authoring_meta_json 写入 nl_input / intent / blueprint_yaml / warnings / mapping_coverage
- 新增 `backend/tests/integration/test_normalizer_to_compile_pipeline.py`（端到端 happy path + mapping miss path，mock LLM）

**前置依赖**：PR1-T2

**验收标准**：

1. 输入示例 NL + 有效 source_doc_id，pipeline 端到端产出合法 `reasoning_schema`（通过 `validate_compiled_schema`）
2. 输入要求数值阈值的 NL（如"eGFR < 60 的患者调整剂量"），pipeline 返回：
   - warnings 含 `numeric_threshold_downgraded` 标记
   - `publishable=true`（B1 决策 #2 选项 A：退化到 contains）
   - **`degraded_markers` 含一条 `{code: 'numeric_threshold_downgraded', severity: 'red', ...}`**（2026-04-19 新增，B1 决策 #2 红标承载位；impl sketch §4.5）
   - 红标在 v1 阶段仅为视觉提示，不作发布门禁（主纲 §4.2）
3. 输入要求逐项遍历的 NL（如"对每种抗菌药检查适应症"），pipeline 返回 warnings 含 `iterate_required` + `publishable=false`
4. 输入要求白名单外 section 的 NL（如"查麻醉记录"，目前 mappings 无此 role），返回 `insufficient_mapping_coverage` 且 `missing_items=["麻醉记录"]`
5. **(2026-04-19 新增 D18，2026-04-19 修订 helper 名)** source_binder 对 production source_type（`guideline_doc` / `hospital_protocol`）按 impl sketch §4.2 的权限栈校验：
   - **viewer 可读**：对每个 doc_id 调 `library_access_service.check_user_can_read_doc(conn, user_id=..., is_admin=..., doc_id=...)`（真实函数签名 `library_access_service.py:144`，**conn 之后是 keyword-only**，必须 kwargs）；不使用不存在的 `visibility_where_for_docs`，也不调下划线开头的 `_build_kb_tier_visibility`
   - **production source 额外 predicate**：查 kb_documents 的 `kb_tier` + `visibility_scope`，放行：`kb_tier='system'` / `kb_tier='department'`（可读由上一步校过）/ `kb_tier IS NULL AND visibility_scope IN ('system','shared')`；拒绝：`kb_tier='personal'` / `kb_tier IS NULL AND visibility_scope='user'`
   - 错误语义：`source_doc_not_accessible` 422（不可读） / `source_doc_not_allowed_as_production` 422（可读但不可作 production source）
6. 成功 draft 在 `skill_versions` 有行：
   - `is_published=0`
   - `authoring_source='nl_clinical_method_authoring_v1'`（显式写入，不依赖 default；对齐 ADR-15 防漂移）
   - `method_source_doc_id` 由 Normalizer 按引用条款最多原则推断（ADR-16；多份并列时 warning 要求医生人工指定）
   - `source_doc_ids_json` 含完整来源集合，且 `method_source_doc_id ∈ source_doc_ids_json`
   - `authoring_meta_json` 含中间产物 + `method_source_selection_rationale`

**Out of scope**：

- 不实现 publish API（PR1-T5）
- 不实现 revise 的 diff 机制（ADR-09 Deferred；revise=重新走 pipeline）
- 不做跨 draft 的关联追踪（新 draft 不 link 旧 draft）

---

### [PR1-T4] HTTP API endpoints（preview / revise）+ scoped publish gate

**目标**：暴露 `/skill-normalize/{preview,revise}` 两个 HTTP endpoint；实现 `publish_gate` 并通过单行 dispatch 挂到 `publish_version`（按 impl sketch §4.6）。

**涉及文件 / 模块**：

- 新增 `backend/app/api/v1/skill_normalizer.py`
  - `POST /skill-normalize/preview`（按 impl sketch §3.1）
  - `POST /skill-normalize/revise`（§3.2）
- 新增 `backend/app/services/skill_normalizer/publish_gate.py`
  - `validate_nl_authored_publish(conn, skill_id, version_id, *, user_id, is_admin)` 函数（2026-04-19 修订签名；`user_id / is_admin` 作 keyword-only，用于 publish-time source-doc 权限重校调 `check_user_can_read_doc`，见 impl sketch §4.6；**必须按 `skill_versions.authoring_source` 分支，禁止读 skills.\* 分支**）
- 修改 `backend/app/services/skill_service.py:2170` `publish_version`
  - **签名扩 keyword-only 可选参数** `user_id: Optional[str] = None, is_admin: bool = False`（向后兼容）
  - 替换原 `if not is_general: fetch sandbox_runs` 段为调 `resolve_publish_readiness(conn, skill_id, version_id)`
  - 调 `validate_nl_authored_publish(conn, skill_id, version_id, user_id=user_id or "system", is_admin=is_admin)`
- 新增 `backend/tests/unit/test_skill_normalizer_api.py`（HTTP 层）
- 新增 `backend/tests/unit/test_skill_normalizer_publish_gate.py`（各错误分支 + 正常放行）
- 新增 **ADR-15 守护测试** `backend/tests/unit/test_authoring_source_dispatch_is_version_scoped.py`：构造同一 skill_id 的两个版本，一个 `authoring_source='manual'`，一个 `authoring_source='nl_clinical_method_authoring_v1'`；断言 publish gate 只对后者生效，且未读取任何 `skills.*` 字段做分支判断
- 新增 **ADR-15 第二条守护测试** `backend/tests/unit/test_nl_authoring_writes_source_explicitly.py`：mock `skill_normalizer.pipeline` 创建 version 的调用，断言 SQL insert 显式携带 `authoring_source='nl_clinical_method_authoring_v1'`（不依赖 DEFAULT）
- 新增 **ADR-16 审计 invariant 测试** `backend/tests/unit/test_method_source_doc_id_invariants.py`：
  - 非 clinical_experience + method_source_doc_id 空 → 拒发
  - method_source_doc_id 不在 source_doc_ids_json 集合内 → 拒发
  - clinical_experience + method_source_doc_id 非空 → 拒发

**前置依赖**：PR1-T3

**验收标准**：

1. `POST /skill-normalize/preview` 输入合法体返回 preview + draft_id；输入越界（非 case scope / 缺 source 字段）返回明确 4xx
2. `POST /skill-normalize/revise` 基于 draft_id + 新 NL 返回新 preview + 新 draft_id；旧 draft 保留
3. `publish_gate` 对所有 impl sketch §4.6 列出的违反路径都有 1 条单测覆盖：
   - `canonical_contract_violation`
   - `audit_field_missing: method_version` / `method_compile_hash` / `method_source_doc_id` / `source_doc_ids`
   - `audit_invariant_violation: method_source_doc_id not in source_doc_ids_json`
   - `audit_invariant_violation: clinical_experience must have empty doc fields`
   - `source_type_invalid`
   - `dryrun_not_approved`
   - `clinical_experience_production_forbidden`
4. ADR-15 守护测试两条都过：scoped dispatch 仅按 `skill_versions.authoring_source` 分支；NL path 显式写入不依赖 default
5. ADR-16 invariant 测试过
6. 对 `authoring_source != 'nl_clinical_method_authoring_v1'` 的版本 publish（包括 `manual` / `imported`），gate 直接 return，零行为变化 —— 现有 `publish_version` 测试全绿
7. **(2026-04-19 新增 D5)** `/skills/{skill_id}/versions`（`skills.py:391`）按角色过滤：非 owner/admin 默认不返回 `is_published=0 AND authoring_source != 'manual'` 的行；owner/admin 看全部
8. **(2026-04-19 新增 B1 决策 #3)** `POST /skill-normalize/{preview,revise}` 的 `applicable_review_type_hint` 请求参数（impl sketch §3.1/§3.2）：
   - 传 null → Normalizer 按 §4.3 五条推断规则走
   - 传白名单 6 个值之一 → Normalizer 跳过推断直接采纳（`review_type_source='author_hint'`）
   - 传 `clinical_event_review` / `general_task` / 其他非白名单值 → 422 `applicable_review_type_not_allowed`
9. **(2026-04-19 新增 B1 决策 #3)** 响应体 4 个 review_type 字段联动 publishable（impl sketch §3.1 Response）：
   - `review_type_source='undetermined'` 或 `'candidate_pending_confirmation'` → `publishable=false`（即便其他条件全过）
   - `review_type_source='auto_inferred'` / `'author_hint'` 且值在白名单 → publishable 由 warnings / mapping_coverage 决定
   - preview 和 revise 响应**对称**，四字段完全相同（impl sketch §3.2 Response）
10. **(2026-04-19 新增 B1 决策 #3 + ADR-02 配套)** NL 命中 clinical_event 意图时 ir_generator 返回 `out_of_v1_scope: clinical_event_not_supported_in_v1`，不进 persist（单测覆盖）
11. **(2026-04-19 新增 P1 身份传递)** publish_gate 的 source-doc 二次校验单测：
    - 造 NL-authored draft + source_doc `kb_tier='system'` → publish_gate 通过
    - preview→publish 之间把 source_doc 的 `kb_tier` 改为 `'personal'` → publish 抛 `audit_invariant_violation: source_doc_access_changed`
    - viewer 身份是 system（不传 user_id/is_admin）→ 走默认权限语义，current 实现下 admin-like 通过（需在实现中明确边界）
12. **(2026-04-19 新增 P1 身份传递)** publish_version 完整兼容性回归（2026-04-19 对齐真实直连调用点清单）：
    - 生产调用点：`backend/app/api/v1/chart_studio.py:921`、`backend/app/api/v1/skills.py:433,460`、`backend/app/api/v1/skill_studio.py:1408,1611`
    - 脚本调用点：`backend/scripts/phase4_persist_chart_qc_authoring.py:151`、`backend/scripts/publish_stroke_review_0413_v13[0123].py`（4 个）
    - 测试调用点：`test_phase3_launch_contract.py:244` / `test_skill_editor_backend.py:136,175` / `test_skill_import_pipeline.py:164` / `test_external_skill_import.py:985` / `test_workflow_skill_runtime.py:388`
    - 所有这些不传 `user_id`/`is_admin` → `publish_version` 走默认值 `"system"`/False → 对非 NL 版本 `validate_nl_authored_publish` 直接 return → 零行为变化

**Out of scope**：

- 不实现 `/skill-normalize/publish`（PR1-T5；需要 method_compile_hash 先落地）
- 不做告警/人工复核（PR3-T3）
- 不实现 `publish_restricted` 检查（PR3-T3 落地）
- 不改 `profile_router.py`

---

### [PR1-T4a] `visible_skill_versions` view + resolver 切换（2026-04-19 新增，对齐 ADR-18/D3/D4）

**目标**：建 `visible_skill_versions` 默认安全 view + 3 个 resolver 函数，把现有 4 个"latest-any-version"消费点切过去。

**涉及文件 / 模块**：

- 新增 `backend/app/services/skill_version_resolver.py`（3 函数：`resolve_latest_published` / `resolve_latest_for_authoring` / `resolve_version_for_run`，见 impl sketch §6a.2）
- 新增 view（`database_pg.py` + migration）：`CREATE VIEW visible_skill_versions AS SELECT * FROM skill_versions WHERE is_published = 1`
- 改消费点：
  - `backend/app/services/market_service.py:20` → `resolve_latest_published`
  - `backend/app/api/v1/chart_studio.py:800` → `resolve_latest_for_authoring(viewer)`
  - `backend/app/services/skill_service.py:1032` `list_skill_versions` → 按角色过滤
- 新增测试：
  - `backend/tests/unit/test_skill_version_resolver.py`（3 函数各自行为）
  - `backend/tests/integration/test_visible_skill_versions_view.py`（view 正确隐藏 `is_published=0`）
  - `backend/tests/unit/test_resolver_consumers_regression.py`（market / chart_studio / list_versions 切 resolver 后行为不变）

**前置依赖**：PR1-T1

**验收标准**：

1. View 建立，`SELECT * FROM visible_skill_versions WHERE skill_id=X` 只返回 `is_published=1` 行
2. 3 个 resolver 单测过：author view / public view / run view 的行为符合 §6a.2 规范
3. 4 个消费点切换后，现有 market lifecycle / chart studio 编辑 / skill 列表相关测试全绿
4. 非 owner/admin 访问 `/skills/{id}/versions` 看不到他人的 NL authoring drafts（`is_published=0 AND authoring_source='nl_clinical_method_authoring_v1'`），但看得到自己的以及任何人的 published 版本

**Out of scope**：

- 不加 `visibility_scope` 或 `is_authoring_draft` 新字段（ADR-18 Decision）
- `_load_skill_route_meta` 去 draft fallback 在 PR1-T4b

---

### [PR1-T4b] `_load_skill_route_meta` 去掉 draft fallback（2026-04-19 新增，对齐 D11）

**目标**：移除 `skill_run_router_service.py:101` 的"无 published 则 fallback draft"的 CASE；没 published 就拒绝路由。

**涉及文件 / 模块**：

- 改 `backend/app/services/skill_run_router_service.py:87-129` `_load_skill_route_meta`
  - 原 `ORDER BY CASE WHEN is_published = 1 THEN 0 ELSE 1 END, created_at DESC, skill_version_id DESC LIMIT 1`
  - 改为 `WHERE is_published = 1 ORDER BY created_at DESC, skill_version_id DESC LIMIT 1`
  - 若没 published version，返回 `None`，上层照"skill not found or not routable"逻辑处理
- 新增测试：
  - `backend/tests/unit/test_load_skill_route_meta_no_draft_fallback.py`：构造"只有 draft、无 published"的 skill，断言 route_meta 返回 None / skill_run 拒绝路由
  - 回归：现有所有 published skill 的路由行为不变

**前置依赖**：PR1-T1

**验收标准**：

1. 只有 draft 的 skill 不能通过 `POST /skill-runs` 跑（走现有 error path）
2. 有 published 的 skill 路由行为和改动前完全一致
3. 现有 runtime router / skill_runs 集成测试全绿

**Out of scope**：

- 不改 runner 的运行期行为
- 不替 `POST /skill-runs` 加"允许传 version_id"功能（那是 PR1 的 `POST /skill-normalize/dryrun` 负责）

---

### [PR1-T5] method_compile_hash 计算 + publish API + canonical 自动装配

**目标**：实现 `method_compile_hash` 计算、自动装配 canonical 字段、暴露 `/skill-normalize/publish` endpoint 并接入 `publish_gate`。

**涉及文件 / 模块**：

- 新增 `backend/app/services/skill_normalizer/hash.py`
  - `compute_method_compile_hash(reasoning_schema_json) -> str`（impl sketch §5.5）
  - `get_mappings_snapshot_hash() -> str`
- 修改 `backend/app/api/v1/skill_normalizer.py`
  - `POST /skill-normalize/publish`（impl sketch §3.3）
- 修改 `backend/app/services/skill_normalizer/pipeline.py`
  - Publish 流程（impl sketch §5.3 显式分流）：
    1. 计算 method_compile_hash
    2. 更新 skill_versions 审计字段（method_version / method_compile_hash）
    3. **按 source_type 上游分流**：
       - `clinical_experience` → **不调** `skill_service.publish_version`，保持 `is_published=0`，返回 200 + `status='draft_only'`
       - `guideline_doc` / `hospital_protocol` → 调 `skill_service.publish_version`（触发 scoped gate），成功返回 200 + `status='published'`
  - Canonical 字段自动装配（impl sketch §6）：skills 表写入 `skill_scope=case / execution_profile=medical_strict / domain_engine=clinical`；skill_versions 写入 `authoring_source=nl_clinical_method_authoring_v1 / runtime_adapter=clinical_case / runtime_mode=default`
- 新增 `backend/tests/unit/test_skill_normalizer_hash.py`
  - 同一 reasoning_schema_json + 同一 mappings → 同 hash
  - reasoning_schema 变 → hash 变
  - mappings.py 的 SECTION_NAME_MAP 变 → hash 变（通过 mock）
- 新增 `backend/tests/integration/test_nl_authored_skill_publish.py`（端到端 publish happy path + clinical_experience draft-only path）

**前置依赖**：PR1-T4

**验收标准**：

1. `compute_method_compile_hash` 对同输入稳定返回同 hash（SHA-256 hex）
2. `mappings_snapshot_hash` 覆盖 SECTION_NAME_MAP + FACT_NAME_MAP + CONDITION_MAP
3. `POST /skill-normalize/publish` 对 `guideline_doc` / `hospital_protocol` source_type 的合法 draft：
   - 调 `skill_service.publish_version` 走通用路径 + scoped gate
   - 成功后 `is_published=1`，返回 **200** + `{status: "published", reason: null}`
4. `POST /skill-normalize/publish` 对 `clinical_experience` source_type 的合法 draft：
   - **不调** `skill_service.publish_version`（走 skill_normalizer 专门分支）
   - `is_published` 保持 `0`
   - 返回 **200** + `{status: "draft_only", reason: "clinical_experience_draft_only"}`
   - **不返回** 409；409 错误码专为 `dryrun_not_approved` 等真实错误场景保留
5. Canonical 字段在 publish 时由系统强写，不接受 request 内传入
6. Publish 后 skill_versions 行 method_version / method_compile_hash / authoring_source 非空
7. **defense-in-depth 断言**：构造一个绕过 skill_normalizer 直接调 `skill_service.publish_version` 的测试，传入 `source_type='clinical_experience'` 的 version；publish_gate 的后备检查必须抛 `clinical_experience_production_forbidden` —— 验证后备防线有效（正常流程走不到此分支，但后备必须在）
8. **(2026-04-19 新增 D1)** `compute_method_compile_hash` 纳入 `reasoning_schema + mappings_snapshot + section_schema_json + facts_contract_json` 四项（impl sketch §5.5）；单测：任一项变 → hash 变；report_template 变 → hash 不变（防御测试）
9. **(2026-04-19 新增 D9)** publish 链路幂等物化 `skill_kb_bindings`：
   - publish 成功后，`source_doc_ids_json` 每个 doc_id 在 `skill_kb_bindings` 有一行 `binding_scope='specific_skill' / binding_role='reference' / enabled=true`
   - **republish 测试**：同一 draft version publish 两次不撞唯一键（`(skill_id, doc_id)` unique on `database_pg.py:1703`）；第二次命中 UniqueViolation 时当已绑定继续
   - `enabled=false` 的旧绑定在 republish 时 UPDATE 回 true
   - 旧绑定在新 doc 集合里缺失的，**v1 不删**（需 ADR）
10. **(2026-04-19 新增 D7/D8/ADR-20)** `publish_version` 的 sandbox gate 改为调 `resolve_publish_readiness()`：
    - 对 `authoring_source='manual'` / `'imported'` 版本，resolver 查 `sandbox_runs.passed=1`，行为与原 `skill_service.py:2242-2292` 等价（回归测试必须过）
    - 对 `authoring_source='nl_clinical_method_authoring_v1'` 版本，resolver 查 `last_dryrun_run_id + dryrun_approved_at` + 确认 `review_runs.run_purpose='authoring_dryrun'`
    - `execution_profile='general_flexible'` 走 `kind='general_skip'`
    - `PublishReadiness` 只三字段 `kind / approved / source_run_id`，**不外露 `source_run_purpose`**
11. **(2026-04-19 新增 D16)** publish 并发防护：`publish_version` 的 `UPDATE ... is_published=0 WHERE skill_id=%s` + `UPDATE ... is_published=1` 两步加事务级锁（`SELECT ... FOR UPDATE` on `skills.skill_id`）；单测：构造两个并发 publish 同 skill 的不同 version，断言其中一个被阻塞后读到最新状态，不产生"两版同时 is_published=1"或"丢失 is_published=1"
12. **(2026-04-19 新增 B1 决策 #3)** `publish_gate` 校 `applicable_review_type` 白名单（impl sketch §4.6 扩展）：
    - Publish 前查 `skills.applicable_review_type`，必须在 6 个白名单内（B1 决策 #3）
    - 命中 `clinical_event_review` / `general_task` / 其他非白名单值 → 抛 `applicable_review_type_not_allowed`
    - 单测覆盖：三种非白名单值各一条
13. **(2026-04-19 新增 P1 身份传递)** `/skill-normalize/publish` API endpoint 必须显式传 `current_user`：
    - endpoint 取 `current_user: CurrentUser = Depends(require_role("member"))`
    - 调 `publish_version(conn, skill_id, version_id, release_note, user_id=current_user.user_id, is_admin=current_user.role=='admin')`
    - 单测：非 system 身份路径 + system 身份路径各一条，均能达到预期 readiness 判定
    - **守护测试**：断言 endpoint 永远不会以 `user_id=None` 调 `publish_version`（参数显式传递）

**Out of scope**：

- 不把 preset 版本独立纳入 hash（ADR-13 v1 scope，section_schema/facts_contract 已 inline 入 hash）
- 不做 publish 后的监控/告警（PR3）
- 不做 publish 时的 skill_kb_bindings 删绑（v1 不支持 doc 集合缩减）

---

## PR2 — 前端最小页

### [PR2-T1] 主页骨架 + NLInputPanel + SourceBinder

**目标**：建 `/admin/skills/nl-author` 页面骨架，实现 NL 输入和源文档绑定组件。

**涉及文件 / 模块**：

- 新增 `frontend/src/app/(admin)/skills/nl-author/page.tsx`
- 新增 `frontend/src/app/(admin)/skills/nl-author/components/`
  - `NLInputPanel.tsx`（NL 描述输入 + 5 个维度引导性 placeholder）
  - `SourceBinder.tsx`（上传 PDF / 从 KB 选择 / 勾选 clinical_experience 三模式切换）
- 新增 `frontend/src/lib/api/skill_normalizer.ts`（API client，调 PR1-T4 的 `preview`）
- 新增 `frontend/src/app/(admin)/skills/nl-author/types.ts`（共享 TS 类型，镜像后端 Pydantic 模型）

**前置依赖**：PR1-T4（API 可调）

**验收标准**：

1. 页面路由可访问（`/admin/skills/nl-author`），权限校验按现有 admin 页面模板
2. NLInputPanel 支持长文本输入（≥ 5000 字符），占位文本引导医生按"任务目标 / 适用人群 / 判断标准 / 输出要求 / 依据"结构写
3. SourceBinder 三模式切换互斥：
   - "上传 PDF"：走现有文件上传流程并产生 kb_documents 记录
   - "从 KB 选择"：调现有 KB API 拉列表，支持多选
   - "勾选经验性"：UI 显著标红/灰 + 显示 "此 skill 将标记为 clinical_experience，v1 阶段仅可 draft 运行不可发布到生产"（ADR-10）
4. 提交按钮 disabled 直到 NL 非空 + source 满足约束
5. 提交后调用 preview API，loading 态 + 错误展示

**Out of scope**：

- 不显示 preview 内容（PR2-T2）
- 不做试跑（PR2-T3）
- 不做自然语言修订的 UX 细节（合并到 PR2-T2）
- 不暴露任何技术字段（blueprint YAML / reasoning_schema / selectors）

---

### [PR2-T2] PreviewPanel + WarningsPanel + RevisionPanel

**目标**：展示 Normalizer 生成的 preview + warnings；支持"重写 NL"式修订（v1 无字段级 diff，ADR-09）。

**涉及文件 / 模块**：

- 新增 `frontend/src/app/(admin)/skills/nl-author/components/`
  - `PreviewPanel.tsx`（展示触发条件 / 判断要点 / 病历章节 / 输出样例 / 证据要求 5 模块；**严格不显示任何 YAML / schema / 技术字段名**；2026-04-19 新增：识别响应 `degraded_markers` 并按 `severity='red'` 渲染高亮提示）
  - `WarningsPanel.tsx`（展示 warnings 列表，按 `insufficient_mapping_coverage` / `numeric_threshold_downgraded` / `iterate_required` / `applicable_review_type_undetermined` / `out_of_v1_scope` 分类 + 各自医生可读的解释）
  - `RevisionPanel.tsx`（显示当前 NL + "修改 NL 重新生成" 按钮；点击后回到 NLInputPanel 并把当前 NL 填入可编辑区；保留上一版 preview 并排对比）
  - **`ReviewTypeSelector.tsx`**（2026-04-19 新增，B1 决策 #3 承载位）：下拉 `auto` + 6 个允许值 `chart_qc_case_review / medication_analysis_case_review / stroke_medication_review / pneumonia_medication_review / ppi_medication_review / antibiotic_medication_review`；读取 preview 响应的 `applicable_review_type` / `review_type_source` / `candidate_review_types` / `needs_review_type_confirmation` 4 字段决定渲染；作者改下拉 → 标记 dirty + revise 时把 `applicable_review_type_hint` 一并传回
- 修改 `frontend/src/lib/api/skill_normalizer.ts`：加 `revise` 调用（request/response 含 4 个 review_type 字段）
- 更新 `page.tsx` 状态机：Input → Preview → (Revise → Preview) → Publish（由 PR2-T3 接入）

**前置依赖**：PR2-T1

**验收标准**：

1. Preview 展示结构完整对应 `PreviewDict`（主纲 §3.1 + impl sketch §4.5）
2. PreviewPanel 的 DOM 里 grep 不到 "blueprint" / "reasoning_schema" / "section_selector" / "fact_selector" / "unit_id" 等技术词（可写自动化 UI 测断言）
3. WarningsPanel 对每类 warning code 有对应的医生可读描述（不暴露原 code）
4. `publishable=false` 时 "发布" 按钮 disabled，说明原因
5. RevisionPanel "重新生成" → 调 revise API → 展示新 preview；原 preview 并排保留
6. E2E 手工测：走一遍 happy path + 一遍 warnings path，体验通顺
7. **(2026-04-19 新增 B1 决策 #3)** `ReviewTypeSelector.tsx` 行为：
   - 响应 `review_type_source='auto_inferred'` / `'author_hint'` → 下拉显示已确定值，允许作者改但不强制
   - 响应 `review_type_source='candidate_pending_confirmation'` → 下拉预填 `candidate_review_types[0]`，显示"请确认"红色提示 + "发布"按钮 disabled 直到作者显式保存选择
   - 响应 `review_type_source='undetermined'` → 下拉空（占位"请选择"），"发布"按钮 disabled 直到作者选
   - 作者改下拉 → 标脏 → revise 调用带 `applicable_review_type_hint` 重跑 pipeline
   - 传入非白名单值 → 后端 422，UI 展示错误
8. **(2026-04-19 新增 B1 决策 #2 红标)** `PreviewPanel` 识别响应 `degraded_markers` 数组：
   - `severity='red'`（如 `numeric_threshold_downgraded`）→ 该 clinical_line 对应 UI 块加红色边框 / 警告图标 + 悬停 tooltip 显示 `message`
   - `severity='yellow'` → 黄色提示，不阻止发布
   - 红标**不阻断发布按钮**（v1 仅为视觉提示，主纲 §4.2）

**Out of scope**：

- 不做字段级 diff（ADR-09 Deferred）
- 不做交互式澄清（ADR-08 Deferred）
- 不做多人协作编辑

---

### [PR2-T3] DryRunPanel + dryrun approval 回写

**目标**：让医生在发布前用 fixture 试跑 draft skill，并在 UI approve 以写入 `dryrun_approved_at`。

**涉及文件 / 模块**：

- 新增 `frontend/src/app/(admin)/skills/nl-author/components/DryRunPanel.tsx`
  - 列出可选 fixture（来自 PR3-T1 建好的 fixture 目录）
  - "开始试跑" 按钮 → **调新增 `POST /skill-normalize/dryrun`**（传 `{draft_version_id, fixture_id}`）（2026-04-19 修订 D6，不再复用 `POST /skill-runs`——原因：`SkillRunCreateRequest` 只接单个 `skill_id: str` 且要求 `is_published=1`，无法跑 draft，见 impl sketch §3.4）
  - 轮询 run 状态（或走 SSE），结束后展示 finding 列表
  - "Approve 试跑 / Reject 并修订" 两个按钮
- 新增后端 API（在 PR1-T4 阶段或 PR2-T3 阶段补齐）：
  - `POST /skill-normalize/dryrun` - 见 impl sketch §3.4
  - `POST /skill-normalize/dryrun-approve` - body: `{draft_version_id, run_id}`；校验 run 状态 = completed 且 `run_purpose='authoring_dryrun'`；更新 `skill_versions.last_dryrun_run_id = run_id` + `dryrun_approved_at = now()`
- 修改 `frontend/src/app/(admin)/skills/nl-author/page.tsx`：接入状态 Input → Preview → DryRun → Publish
- 修改 `frontend/src/lib/api/skill_normalizer.ts`：加 `dryrunApprove` 调用

**前置依赖**：PR2-T2 + PR3-T1（fixture 就绪）

**验收标准**：

1. DryRunPanel 能选 fixture 并触发 run；run 完成后展示 findings
2. Approve 后 `skill_versions.dryrun_approved_at` 有值；publish 按钮启用
3. Reject 回到 RevisionPanel
4. 未通过 dryrun approval 试图调 publish → 后端 `publish_gate` 返回 `dryrun_not_approved`
5. `clinical_experience` skill 在 DryRunPanel 可以试跑（draft-mode run 允许），但 publish 按钮始终 disabled 并标明原因

**Out of scope**：

- 不实现 fixture 具体内容（PR3-T1）
- 不做 run 结果的 rubric 评分界面（暂由 PR3 的 validation lane 独立流程处理）

---

## PR3 — Validation lane + 观测 + 告警

### [PR3-T1] Fixture 目录结构 + schema + 占位

**目标**：建立 fixture 目录约定（主纲 §4.1），提供 schema 验证器 + 占位文件，便于后续合规流程填入真实脱敏病历。

**涉及文件 / 模块**：

- 新增 `backend/tests/fixtures/nl_authoring/`
  - `schema.json`（fixture 文件的 JSON schema：必需字段 patient_record_text / expected_sections / expected_facts / expert_baseline_findings 等）
  - `canonical_cases/typical_inpatient.json`（占位，字段结构完整，`patient_record_text=""` + 注释 "填入前需走合规流程"）
  - `canonical_cases/elderly_polypharmacy.json`（占位）
  - `canonical_cases/oncology_inpatient.json`（占位）
  - `adversarial_case/dirty_ocr_missing_sections.json`（占位）
  - `nl_inputs/*.txt`（代表性 NL 示例，无病历内容）
  - `README.md`（合规流程说明 + 如何填入真实脱敏病历 + 脱敏责任人签字约定）
- 新增 `backend/tests/unit/test_nl_authoring_fixtures_schema.py`（校验所有 fixture 符合 schema）
- 新增 `backend/app/services/skill_normalizer/fixtures_registry.py`
  - `list_available_fixtures() -> list[FixtureMeta]`
  - `load_fixture(fixture_id) -> Fixture`
  - **本 PR 的 `load_fixture` 对占位 fixture 返回明确错误 `fixture_content_not_populated`**（UI 层捕获并提示）

**前置依赖**：无

**验收标准**：

1. Fixture 目录和 schema 建立
2. `fixtures_registry.list_available_fixtures()` 返回 4 条占位 meta
3. `load_fixture()` 对 `patient_record_text=""` 的占位返回 `fixture_content_not_populated` 错误
4. 所有占位 fixture 通过 schema 校验单测
5. README 清晰描述"此 PR 只建结构，真实病历由合规流程填入"

**Out of scope**：

- 不包含任何真实病历数据（合规流程独立）
- 不做 expert baseline 打标签（需药师参与，独立于本 PR）

---

### [PR3-T2a] 前置核实：findings / audit_runs / evidence_links 持久化模型

**目标**：core 前置 —— 核实 bypass 监控 view 依赖的真实表字段与 JSON 内部结构，产出**一份"数据源核实备忘录"**供 PR3-T2 实施使用；**本任务不改代码也不建 view**，只读代码 + 写备忘。

**涉及文件 / 模块（只读）**：

- `backend/app/core/database_pg.py`（`findings:642` / `evidence_links:660` / `review_runs:495` / `audit_runs:685`）
- `backend/app/graph/nodes/audit_persist.py`（`audit_runs.skill_version_bundle_json` 写入实际格式）
- `backend/app/graph/nodes/aggregate_findings.py` / `bind_evidence.py`（确认 `_source_unit` 仅 in-memory）
- `backend/app/graph/nodes/run_reasoning_units.py`（确认 platform 轨 findings 写入路径）

**产出**：新增 `tasks/nl-authoring-findings-persistence-note-2026-04-17.md`（或并入 impl sketch 附录），必须包含：

1. **`findings` 表实际字段清单 + 是否持久化 `_source_unit`**（结论：不持久化，确认范围在内存）
2. **`audit_runs.skill_version_bundle_json` 的 JSON 内部 schema**（找 `audit_persist.py` 的写入代码，写明键名结构：是 `{version_ids: [...]}` 还是 `{skill_id: version_id}` 还是其他）
3. **`findings.created_at` 实际类型**（TEXT / TIMESTAMP 哪个）+ 可否直接参与 `date_trunc('day', ...)` 时是否需要 cast
4. **`review_runs.skill_ids_json` 内部结构**（array of skill_id 还是 array of skill_version_id）+ 反查 version 需要走哪条 join
5. **近似监控方案的覆盖度评估**：rule-based 路径 findings 和 platform 路径 findings 能否通过 `authoring_source` 区分（若两种路径都在同一 skill_version 下产 findings，近似方案失真多少）
6. **SQL 草案 fix 点**：impl sketch §7.5 的 SQL 哪些地方在真实 schema 下要改

**前置依赖**：无

**验收标准**：

1. 备忘录覆盖上列 6 点，每点引用具体文件:行号
2. 若发现 impl sketch §7.5 SQL 有 **任何**无法直接落地的字段访问，备忘录明确指出 + 给可落地替代
3. 备忘录获质控办 / 技术 lead 至少 1 位签字确认，PR3-T2 方可开工

**Out of scope**：

- 不改代码
- 不建 view
- 不改 findings 表 schema（扩展 `source_kind` 列属 ADR-14 范围）

---

### [PR3-T2] 观测：事件表 + 采集 + PG view + mapping gap 追踪 + bypass 监控

**目标**：实现主纲 §5 六类观测指标 + `_source_unit` bypass 专项近似监控（主纲 §3.6 / ADR-14）+ mapping gap ADR 触发器。**SQL 基于 PR3-T2a 核实后的真实 schema**。

**涉及文件 / 模块**：

- DDL 新增表（在 `database_pg.py` + migration）：
  - `nl_authoring_events`（event_id / event_type / skill_version_id / payload_json / success / failure_kind / created_at）
  - `nl_authoring_mapping_gaps`（id / gap_kind / missing_item / draft_id / created_at）
- **(2026-04-19 新增 D10/ADR-19)** DDL 加字段 + 新视图：
  - `review_runs` ADD COLUMN `run_purpose VARCHAR NOT NULL DEFAULT 'production_review'`
  - `general_runs` ADD COLUMN `run_purpose VARCHAR NOT NULL DEFAULT 'production_review'`（两张底表都要加，因为 `skill_runs_view` 是 UNION ALL，见 `database_pg.py:2585-2641`）
  - `CREATE OR REPLACE VIEW skill_runs_view` — 两个 UNION 分支都 SELECT `run_purpose`
  - `CREATE OR REPLACE VIEW production_skill_runs_view AS SELECT * FROM skill_runs_view WHERE run_purpose = 'production_review'`
  - **切消费点默认视图**：`list_skill_runs` (`skill_run_router_service.py:735`)、`audit_service` 的生产审计查询、`scheduled_task_service`、`run_artifact_service`、chat/general 的默认 run feed 全部切到 `production_skill_runs_view`；只有 authoring 页面/API 显式读 `skill_runs_view`
  - **不加 `audit_runs.audit_scope`**（ADR-19 冗余，可 join `review_runs.run_purpose`）
- 新增 `backend/app/services/skill_normalizer/metrics.py`
  - `record_preview(...)` / `record_compile_failure(...)` / `record_dryrun(...)` / `record_mapping_gap(...)`
  - 采集点嵌入 PR1-T3 的 pipeline 和 PR1-T4 的 API 层
- 新增 PG views（migration 脚本）：
  - `v_nl_authoring_quality`（impl sketch §7.2）
  - `v_nl_authoring_mapping_gaps`（§7.3）
  - `v_nl_authoring_evidence_link_monitor`（§7.5，**SQL 基于 `production_skill_runs_view`** 避免 authoring_dryrun 污染，2026-04-19 修订；并结合 PR3-T2a 核实结果）
- 新增 `backend/tests/unit/test_skill_normalizer_metrics.py`
- 新增 `backend/tests/integration/test_v_nl_authoring_evidence_link_monitor.py`：
  - 造 2 条 NL-authored runs 的 findings（1 条带 evidence_links，1 条空）
  - 断言 view 返回 `empty_evidence_ratio = 0.5`
- 可选：`frontend/src/app/(admin)/method-audit/page.tsx` 简单展示三份 view 数据

**前置依赖**：PR1-T5 + **PR3-T2a**（必须先有核实备忘录）

**验收标准**：

1. 每次 preview / compile / dryrun / mapping gap 都有对应事件落表
2. PG view 能返回合理聚合（本地测试：插 10 条 mock 事件验证指标计算正确）
3. `v_nl_authoring_evidence_link_monitor` 直接在真实表上跑通（PR3-T2a 修订后的 SQL，无字段不存在错误）
4. Mapping gap view 按 occurrence_count 降序；超过阈值（同项 ≥ 3 次）在文档中被 mark 为 "ADR 触发候选"
5. 观测 dashboard（或 view 查询）每日运维会上可读
6. **(2026-04-19 新增 D10/ADR-19)** `production_skill_runs_view` 正确过滤：
   - 造 1 条 `run_purpose='authoring_dryrun'` 的 review_run + 1 条 `run_purpose='production_review'` 的 review_run + 1 条 general_run
   - 断言 `production_skill_runs_view` 只返回 2 条（两条 `production_review`），不含 dry-run
   - `skill_runs_view` 原样返回全部 3 条
   - `list_skill_runs`、`v_nl_authoring_evidence_link_monitor` 等切换视图后 dry-run 那条不出现
7. **(2026-04-19 新增)** 现有非 authoring 的 run 列表/监控/schedule 消费点回归测试全绿（general 列表不被过滤空）

**Out of scope**：

- 不做 expert agreement 的自动计算（依赖人工 rubric 打分，独立流程）
- 不做 evidence sufficiency 的精确算法（v1 用近似：finding.evidence_links 非空比例；精确方案需改 findings 表加 source_kind 列，属 ADR-14 范围）
- 不改 findings 表 schema

---

### [PR3-T3] 告警 + 人工复核 + publish_restricted 自动触发（主纲 §4.5 落地）

**目标**：实现告警通道 + 人工处置 API + 连续 2 次 rollback 自动设 `publish_restricted=true`；**不做自动 revoke，不扩展 `skills.status` 枚举（ADR-17）**。

**涉及文件 / 模块**：

- DDL 新增表：
  - `nl_authoring_alerts`（alert_id / skill_version_id / metric_name / threshold / observed_value / created_at / resolved_at / resolved_by / resolved_action / resolve_note）
  - `skill_publish_approval_tokens`（token_id / skill_id / granted_by / granted_at / consumed_at / expires_at）— 单次有效审批 token
- 新增 `backend/app/services/skill_normalizer/alerting.py`
  - `check_and_alert(metric_name, value, threshold, version_id)`（impl sketch §7.4）
  - 接入企微/邮件 webhook（复用项目现有通知基建）
- 新增 `backend/app/services/skill_normalizer/restriction.py`（ADR-17）
  - `check_restriction_trigger(skill_id)` — 连续 2 次 non-accept resolve → 设 `skills.publish_restricted=true`
  - `lift_restriction(skill_id, approver, note)` — 由高级职称药师解除
- 修改 `backend/app/services/skill_service.py:2170` 的 `publish_version`
  - 新增一条 check：`if skill["publish_restricted"] and not consume_approval_token(...)` → 抛 `publish_restricted_requires_approval_token`
- 新增 API：
  - `POST /skill-normalize/alerts/{alert_id}/resolve` — body: `{action: "rollback_to_prev" | "downgrade_to_draft" | "accept_no_action", note}`
  - `POST /skills/{id}/approve-next-publish` — 质控办 role 生成单次 token（返回 token_id）
  - `POST /skills/{id}/lift-restriction` — 高级职称药师 role，`skills.publish_restricted=false`
  - 权限：复用现有 RBAC；质控办 / 高级职称角色用现有 role 定义或 JSON 字段标记
- 定时任务（arq worker 或 cron）：每日扫描 PG views，指标超阈值且持续 2 周未处置 → 调 `check_and_alert`
- 新增 `backend/tests/unit/test_skill_normalizer_alerting.py`、`test_skill_normalizer_restriction.py`
- 新增 `backend/tests/integration/test_alert_resolve_to_rollback.py`
- 新增 **ADR-17 正交性守护测试** `backend/tests/unit/test_publish_restricted_orthogonal_to_status.py`：
  - 设 `publish_restricted=true` 的 skill，其 `status='published'` 的 lifecycle 测试（archive / restore / market listing）全部行为不变
  - 现有 `skill_lifecycle_service` 和 `schemas/market.py` 相关测试全绿

**前置依赖**：PR3-T2

**验收标准**：

1. 手工触发一条指标超阈值 → webhook 发送 + DB 落 `nl_authoring_alerts` 行
2. `POST /alerts/{id}/resolve` 支持 3 种 action，每种行为正确：
   - `rollback_to_prev` → 当前版本 `is_published=0`，上一版本 `is_published=1`（如有）
   - `downgrade_to_draft` → 当前版本 `is_published=0`
   - `accept_no_action` → 只写 resolve 记录，不改状态
3. 连续 2 次 resolve action ≠ `accept_no_action` → `skills.publish_restricted=true`；webhook 通知质控办
4. `publish_restricted=true` 的 skill 再次 publish → 需要先 `POST /skills/{id}/approve-next-publish` 获得 token，publish 请求带 `approval_token_id` 通过；无 token 返回 403 + `publish_restricted_requires_approval_token`
5. Publish 成功后 token 被标 `consumed_at`，不可复用
6. `lift_restriction` API 需要高级职称药师 role；成功后 `publish_restricted=false`
7. 告警超过 48 小时未 resolve → **发二次通知但仍不自动动作**（v1 选择：仍信人工；如需补"超时自动 downgrade_to_draft"需走另一 ADR）
8. **ADR-17 正交性守护测试过**：`publish_restricted` 不影响任何 lifecycle / market / install / archive 行为

**Out of scope**：

- 不做 revoke 自动化（v1 明确不做）
- 不新增 `skills.status='suspended'` 枚举值（ADR-17）
- 不做精细 RBAC 改造（复用现有角色体系）
- 不做告警升级（PagerDuty 等）集成
- 不在 market 列表按 restricted 过滤（保持发现性）

---

## 依赖关系图（2026-04-19 修订）

```
G0-T1 (mapping spike)    ─┐
G0-T2 (真跑 smoke)       ─┴─→ 只阻断 PR1-T4/T5 和 PR2-T3；T1/T2/T3 可以并行开工

PR1-T1 (DDL: skill_versions + review_runs/general_runs.run_purpose)    PR3-T2a (findings 持久化核实备忘)
   ↓                                                                        ↓
PR1-T2 (Normalizer 模块骨架)  [B/C 决策时点: T3 前]
   ↓
PR1-T3 (pipeline + 权限校验 + 数值阈值政策)
   ↓
PR1-T4 (API: preview/revise + publish_gate)  [B 决策时点: T4/T5 前]
   ├── PR1-T4a (visible_skill_versions view + resolver 切换)   ─┐
   ├── PR1-T4b (去掉 draft fallback)                           ─┤ 并行
   ↓                                                            │
PR1-T5 (publish API + hash + KB binding 物化 + 并发锁 + resolve_publish_readiness)

PR1-T4 完成 → 可以启动 PR2:
   PR2-T1 (前端输入) → PR2-T2 (preview) → PR2-T3 (dryrun, 需 PR3-T1 + 后端 dryrun API)

PR3:
   PR3-T1 (fixture, 无前置)
   PR3-T2a (持久化核实备忘，无前置) ─┐
   PR1-T5 (publish+hash)           ──┴── PR3-T2 (观测 + production_skill_runs_view)
                                          ↓
                                       PR3-T3 (告警 + publish_restricted)
```

- Gate 0 只阻断 **PR1-T4/T5 + PR2-T3**；PR1-T1/T2/T3 可以并行 Gate 0 开工
- PR1-T4a/T4b 可跟 PR1-T4 并行（两者不冲突）
- PR2-T3 额外前置：PR1-T4 的 `POST /skill-normalize/dryrun` 端点
- trust baseline（原 G0-T3）下沉为 PR3 前置，不阻断 PR1/PR2

---

## 各 PR 范围边界守则（2026-04-19 修订）

- **PR1 不触碰前端**（前端全在 PR2）
- **PR2 不改 DDL 或后端业务逻辑**（只加前端页 + 薄 API client）
- **PR3 不扩展 v1 薄链路能力范围**（仅观测 / fixture / 告警配套）
- **任何 PR 都不能**：
  - 修改 `backend/app/blueprint/{schema,compiler,mappings,parser,validator}.py`
  - 修改 `backend/app/graph/nodes/bind_evidence.py`、`aggregate_findings.py`、`run_reasoning_units.py`
  - 修改 `backend/app/graph/profile_router.py`
  - 新增 `clinical_facts_schema` preset
  - 新增 `inpatient_cn_v2` preset
  - 扩展 DSL `applies_when` ops

- **PR1-T5 / PR1-T4b 允许修改**（2026-04-19 新增，对齐 D8/D11）：
  - `backend/app/services/skill_service.py:2170-2338` `publish_version` 函数（sandbox gate 换成 `resolve_publish_readiness`；加并发锁）
  - `backend/app/services/skill_run_router_service.py:87-129` `_load_skill_route_meta`（去 draft fallback）
  - 这两处是经过 codex 评审 + 收敛备忘（`tasks/nl-authoring-convergence-note-2026-04-19.md` §2.1）的可控修改，不算越出 v1 scope

以上任一触碰（除开最后一条的两项）= 越出 v1 scope，必须走对应 ADR 流程。

---

## 非 Backlog 内容（显式不在本 backlog）

- A 维度扩展（ADR-03 / ADR-11 / ADR-12）
- B 维度扩展（ADR-04）
- C 维度扩展（ADR-05a / 05b / 05c）
- E 维度扩展（ADR-06 / ADR-07）
- D 维度进阶（ADR-08 主动澄清 / ADR-09 增量 diff）
- ADR-14 修复 platform bypass
- 跨 skill family 的批量迁移
- 生产 rollout / 部署 / 灰度策略（另立 ops task）

---

## 交付顺序建议（非承诺，2026-04-19 修订）

1. **Gate 0：G0-T1 + G0-T2 并行开工**（G0-T3 trust baseline 下沉为 PR3 前置）
2. PR1-T1 → PR1-T2 → PR1-T3（搭骨架）——Gate 0 期间就可推进
3. **PR3-T1 + PR3-T2a 尽早启动**（都无前置，核实备忘与 fixture 目录都不阻塞 API）
4. Gate 0 过后：PR1-T4 + PR1-T4a + PR1-T4b 并行 → PR1-T5（publish 链 + hash + KB 物化 + 并发锁）
5. PR2-T1 → PR2-T2 → PR2-T3（前端串起来；PR2-T3 需后端 `/skill-normalize/dryrun` 端点已在 PR1-T4 落地）
6. PR3-T2 → PR3-T3（观测 + 告警最后接入；PR3-T2 同时落 `run_purpose` DDL + 切默认视图）
7. **契约决策时点**：source doc 权限 + 数值阈值政策必须在 PR1-T3 开工前拍板；applicable_review_type enum 必须在 PR1-T4/T5 开工前拍板

---

## Review / Lessons（待回填）
