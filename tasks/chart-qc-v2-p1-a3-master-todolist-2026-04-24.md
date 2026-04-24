# Chart QC V2 P1-A3 Master Todolist

生成日期：2026-04-24  
版本：v4（R3 返修，含 R4 P2 小修）  
目标分支：`refactor/chart-qc-v2-p1-a3`  
范围：只生成 master todolist；本文件不开发生产代码、不产 commit、不 push。

## §0 范围声明

- 本文件是 P1-A3 的 master todolist，用于拆分地图和依赖排序，不是任何一个子任务的完整实装派工单。
- P1-A3 交付目标：`CHART_QC_RULE_GATE_V2=true` 在真实 chart QC run 中对非病理科 ER-34 产生真实 suppress，病理科 ER-34 pass-through。
- Non-goals：
  - `formal-vs-content-qc-execution-2026-04-22.md` §5.1 的 verifier 8 步重写，放 P2。
  - 新 catalog 方案 A/B，放 P2。
  - CI `continue-on-error` 收紧，放 P3。

## §1 上游约束复述

### 1.1 Required P1-A3 Work Mandates

M1. subtype populator：真实生产链路必须写入 chart asset/subtype 数据。当前代码中 `INSERT INTO chart_document`、`INSERT INTO document_subtype_audit`、`INSERT INTO source_file` 在 `backend/app` 内无生产写入方，P1-A3 需要补齐。

M2. active finding → document subtype join key：当前 `_build_platform_finding` 只写 `_checkpoint_id` 和 `trigger_conditions[].checkpoint_id`，不写 `chart_document_id` 或 `source_file_id`。P1-A3 必须给 runtime finding 提供可审计 join key，不能靠标题、文件名、正文推断 subtype。

M3. canonical persistence：suppressed finding 的 canonical source 必须是 `qc_finding` 或过渡期 `findings.jsonl`。不得新建 `qc_suppressed_log`，不得把旁路 sidecar 定义为 canonical source。

M4. runtime hook：调用 `evaluate_chart_qc_rule_gate_v2(finding, enabled=..., qc_verifier_context=...)`，并把 `RuleGateVerdict.warning` dict append 到 `state["warnings"]`。

M5. aggregate bucket filter：`aggregate_findings.py` 分桶进入 `issue` / `needs_plan` / `ok` / `insufficient` bucket 前，必须先过滤 `finding.get("_suppressed_by_rule_gate") is True` 或 `finding.get("suppressed_by_rule_gate") is True` 的 finding，并跳过所有 doctor report bucket。P1-A2 的 SUPPRESS primitive 保留原 `finding_type`；如果缺少该 filter，suppressed ER-34 会以 `issue` 或 `needs_plan` 进入医生报告。

M6. blocked/suppressed precedence：P1-A3 接 runtime 前必须决定 `blocked=True` finding 是否进入 evaluator。默认建议是 blocked 优先，`blocked=True` finding 跳过 evaluator，避免 SUPPRESS handler 把 prior blocked 状态改成 `blocked=False`。

M7. observability：记录 `rule_gate_v2_suppressed_count`，至少进入日志；如已有 metrics state 约定，再写入对应 metrics。

M8. E2E：真实 chart QC run 中 explicit non-pathology ER-34 应被 suppress；pathology report 的 ER-34 应 pass-through。

### 1.2 Bridge Hard Rules

- 继承的 5 份架构文档不动，除非另有明确评审理由。
- `_call_llm_raw_messages` 签名零 diff。
- bypass 条件必须继续是四条件 AND。
- legacy ID 规则不动：`finding_id = f"{run_id}::{short_id}"` / `evidence_id = f"{finding_id}::{idx}"`。
- `qc_verifier/` 包不得 `from app.graph.nodes.*` import 任何符号。
- `CHART_QC_RULE_GATE_V2` 默认 `false` 不翻；`test_chart_qc_flag_defaults.py` 继续守默认值。

### 1.3 P1-A2 契约保留项

- P1-A1.g low-level contract 保留：`check_er34_hard_gate({"rule_code": "ER-34"}, None)` 仍返回 `SUPPRESS`。
- Runtime 应使用 `evaluate_chart_qc_rule_gate_v2`；subtype 缺失或 `unknown_report` 时只 pass-through 并返回 warning dict。
- `aggregated_findings_json` 可能出现 nullable verifier fields：`status`、`verifier_status`、`suppressed_reason`、`pre_suppress_finding_type`、`suppressed_original_*`、`suppressed_by_rule_gate`。这些字段 durable 但非 canonical。
- `scripts/run_micro_regression.sh --mode=ab` 的 P1-A2 evaluator probe 是 synthetic contract probe，不代表 production runtime 已接线。

## §2 子任务拆分

### S1a. Subtype Classifier
- scope：补 `document_subtype_audit.rule_based_subtype` / `llm_subtype` / `final_subtype` 的真实 producer，classifier 策略按 §4.7 决策。不写 DB、不改 finding、不接 runtime。
- 覆盖 mandate：M1。
- 前置依赖：无；S1b 的硬前置。
- 关键接口 / 契约：
  - 当前 `rule_based_subtype` / `llm_subtype` / `final_subtype` 在 `backend/app` 只有 DDL 列定义，零 producer。
  - `final_subtype` 对 ER-34 只需稳定区分 `pathology_report`、`unknown_report`、其他非病理字符串。
  - 不从 finding title 或 finding 正文反推 subtype；classifier source 必须来自 chart document/document metadata 或显式 classifier output。
- 验收线：新增 subtype classifier 单测，覆盖病理、非病理、unknown；S1a 用 minimal document metadata fixture，S6 用完整 chart QC case fixture，二者 subtype 期望必须对齐。
- 复杂度：M/L，取决于 §4.7。
- 可并行？可先行；S1b 依赖它。

### S1b. Chart Asset DB Populator + Join Key + Context Writer
- scope：使用 S1a classifier output 写 `source_file` / `chart_document` / `document_subtype_audit`；让 `_build_platform_finding` 输出 `_chart_document_id` / `_source_file_id`；`GraphState` 新增 `qc_verifier_context` key。S1b 负责完整 writer 路径，populator 与 context writer 可同节点或拆两节点，但都在 S1b scope 内。不做 runtime hook、aggregate filter、canonical suppressed persistence。
- 覆盖 mandate：M1、M2。
- 前置依赖：S1a。
- 关键接口 / 契约：
  - 当前 `_build_platform_finding(*, cp_id, result, reasoning, recommendation, kb_query_hints, cp_info, review_type, unit_name, unit_idx) -> dict[str, Any] | None`。
  - 当前 output 已有 `_checkpoint_id`、`trigger_conditions[].checkpoint_id`；P1-A3 必须补 `_chart_document_id`、`_source_file_id`。
  - S1b owns `state["qc_verifier_context"]` writer；S3 只读取。
  - `qc_verifier_context` writer 可能拆两段：populator 时填 document 维度 maps；findings 构建后补 `document_subtype_by_finding_id`。派工单需显式 writer 调用点。
  - resolver 已支持 `document_subtype_by_finding_id`、`document_subtype_by_section_id`、`document_subtype_by_chart_document_id`、`document_subtype_by_source_file_id`，并读取 `chart_document_id` / `_chart_document_id`、`source_file_id` / `_source_file_id`。
  - DB 列以 `database_pg.py` 为准：`source_file.source_file_id/storage_file_id/display_name/mime_type/page_count`；`chart_document.chart_document_id/source_file_id/normalized_title/document_type/start_page/end_page/issued_at/page_spans/text_hash`；`document_subtype_audit.subtype_audit_id/chart_document_id/rule_based_subtype/llm_subtype/final_subtype/decision_source/audit_payload`。
- 验收线：
  - 单测列表：新增 chart asset DB populator 单测；扩展 `_build_platform_finding` 相关单测；保留 `tests.unit.test_qc_verifier_subtype_context`。
  - 手工验收命令：真实 fixture run 后，`SELECT count(*) FROM source_file` / `chart_document` / `document_subtype_audit` 均非零；单测断言三表 insert 路径被调用。
- 复杂度：L。
- 可并行？S1a 后启动；完成后才能打开其他 S 的生产集成窗口。

### S2. Canonical Persistence For Suppressed Findings
- scope：按 DB path 实现 suppressed finding 的 canonical source，且保证 SUPPRESS 后的审计面可回放。S2 不依赖 S3 代码；unit 验收使用 synthetic sentinel fixture（手动构造 `_suppressed_by_rule_gate=True` / `suppressed_by_rule_gate=True` finding），真实 runtime 整合验收推到 S6。不得新建 `qc_suppressed_log`，不得把 `state["suppressed_findings"]`、sidecar、`aggregated_findings_json` 定义为 canonical。
- 覆盖 mandate：M3。
- 前置依赖：S1b、S2a；§4.1 已选择 DB path，S2a 不再是条件分支。
- 关键接口 / 契约：
  - 当前 `ReviewWorkflow._persist_findings(self, state: GraphState) -> None` 写 legacy `findings` / `evidence_links`，并更新 `review_runs.aggregated_findings_json`。
  - formal §5.2 约束：`qc_finding.status='na'` 且 `verifier_status='suppressed'`；`suppressed_reason` 写入 audit 可读位置；canonical source = `qc_finding` 或 `findings.jsonl`。
  - P1-A2 schema fields：`status`、`verifier_status`、`suppressed_reason`、`pre_suppress_finding_type`、`suppressed_original_reasoning_path`、`suppressed_original_conclusion`、`suppressed_original_recommendation`、`suppressed_by_rule_gate`。
  - legacy ID 规则不动。
- 验收线：
  - merge-gate：新增 canonical persistence 单测，使用 synthetic sentinel fixture；`CHART_QC_RULE_GATE_V2=false` 下 legacy `findings` / `evidence_links` / `aggregated_findings_json` 写入零 diff；`rg -n "qc_suppressed_log|suppressed_findings" backend/app` 不得出现 canonical 写路径。
  - 整合级：真实 suppressed run 后查询 `qc_finding WHERE verifier_status='suppressed'`，此项统一归入 S6。
- 复杂度：L+，DB path 已选定。
- 可并行？S1b 后可与 S3、S4 并行设计；S2 merge-gate 只需 unit 级，真实级验收推到 S6。

### S2a. DDL Expand-Only For DB Path
- scope：§4.1 已选择 DB path，本子任务必须启动。新增 expand-only DDL/migration，覆盖 `qc_finding`、`qc_evidence`、可能的 `qc_finding_targets`，以及 FK、索引、初始化/迁移脚本。不接 runtime、不写 projection、不改变 legacy read path。
- 覆盖 mandate：M3。
- 前置依赖：§4.1 DB path 决策；DDL feasibility review 沿用 Phase 1 既有 gate 流程（等同深度）。
- 关键接口 / 契约：当前 `backend/app/core/database_pg.py` 对 `qc_finding` / `qc_evidence` / `qc_finding_targets` 零定义；formal §5.2 要求 suppressed 为 `status='na'`、`verifier_status='suppressed'`。
- 验收线：schema/migration 单测覆盖表、FK、索引；DB path S6 改为查询 `qc_finding WHERE verifier_status='suppressed'`。
- 复杂度：L+。
- 可并行？可在 S1b 后与 S3/S4 并行，但必须先于 DB path 的 S2 写入。

### S3. Runtime Hook + Blocked Precedence
- scope：在 runtime postprocess path 接入 `evaluate_chart_qc_rule_gate_v2`，读取 `get_settings().chart_qc_rule_gate_v2` 与 `state["qc_verifier_context"]`，把 `RuleGateVerdict.warning` dict append 到 `state["warnings"]`；同时确认 `blocked=True` finding 是否跳过 evaluator。不做 aggregate bucket filter、不做 canonical persistence。
- 覆盖 mandate：M4、M6。
- 前置依赖：S1b。
- 关键接口 / 契约：
  - `_node_postprocess_findings(state: GraphState) -> GraphState` 当前只调用 `postprocess_findings(findings)`。
  - `postprocess_findings(findings: list[dict[str, Any]]) -> list[dict[str, Any]]` 当前不收 settings 或 context。
  - `evaluate_chart_qc_rule_gate_v2(finding: dict[str, Any], *, enabled: bool, qc_verifier_context: dict[str, Any] | None = None) -> RuleGateVerdict`。
  - `RuleGateVerdict.warning` 类型为 `dict[str, Any] | None`；已有 warning dict append 约定是 `state["warnings"]`。
  - `SUPPRESS` primitive 会写 `_suppressed_by_rule_gate=True`、`suppressed_by_rule_gate=True`、`blocked=False`，所以 blocked precedence 必须在 evaluator 前解决。
  - `state["qc_verifier_context"]` 由 S1b populate；S3 不承担 writer。
- 验收线：
  - 单测列表：新增 runtime hook tests，按 handoff §3 使用 `get_settings.cache_clear()`；保留 `tests.unit.test_chart_qc_er34_evaluator`、`tests.unit.test_apply_rule_gate_verdict`、`tests.unit.test_sync_surface_suppressed`。
  - 手工验收命令：`CHART_QC_RULE_GATE_V2=true PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_chart_qc_er34_evaluator -v`，并跑新增 runtime hook tests。
- 复杂度：M。
- 可并行？S1b 后可与 S2、S4 并行；与 S4 保持独立 review。

### S4. Aggregate Bucket Filter
- scope：在 `aggregate_findings.py` 进入 `issue` / `needs_plan` / `ok` / `insufficient` bucket 前过滤 `_suppressed_by_rule_gate=True` 或 `suppressed_by_rule_gate=True` 的 finding，跳过所有 doctor report bucket，并保留 raw audit surface 给 S2/S5 消费。无 sentinel 时必须 no-op，可安全先于 S3 merge。不做 runtime hook、不做 canonical persistence。
- 覆盖 mandate：M5。
- 前置依赖：S1b；可用 P1-A2 sentinel fixture 先测，不依赖 S3 代码。
- 关键接口 / 契约：
  - `aggregate_findings(state: GraphState) -> GraphState` 当前 Step 1 直接按 `finding_type` 分桶。
  - sentinel 字段 `_suppressed_by_rule_gate`、`suppressed_by_rule_gate` 已由 `_apply_rule_gate_verdict` 写入。
  - **红线：SUPPRESS 保留 finding_type 带来的连锁后果** - 不能靠 `finding_type` 判断是否排除；漏 filter 会让 suppressed ER-34 以 `issue` / `needs_plan` 进入医生报告。
- 验收线：
  - 单测列表：新增 aggregate suppressed filter 单测；保留 `tests.unit.test_aggregated_finding_item_verifier_fields`。
  - 手工验收命令：构造含 `finding_type="issue"` 且 `suppressed_by_rule_gate=True` 的 state 跑新增单测，确认 `state["report_sections"]` 四桶均不含该 finding。
  - flag-agnostic regression：无 sentinel 字段的 finding 100% 保留在原 bucket；`CHART_QC_RULE_GATE_V2=false` 下 P1-A2 bucket/aggregate 相关测试全绿。
- 复杂度：S/M。
- 可并行？S1b 后可与 S3 并行；不得和 S3 合并为同一子任务。

### S5. Observability
- scope：记录 `rule_gate_v2_suppressed_count`，至少进入日志；如仓库已有 `state["metrics"]` 惯例则沿用，否则按 §4.5 保持开放。不得把 observability 载体定义为 canonical suppressed source。
- 覆盖 mandate：M7。
- 前置依赖：S1b；建议在 S3 输出 warning/count 形态确定后落地。
- 关键接口 / 契约：
  - 计数名固定为 `rule_gate_v2_suppressed_count`；S5 派工单需定 per-run 还是 cumulative。
  - warning 仍走 `state["warnings"]`，但 warning 不等于 metrics。
  - logger 已在 `aggregate_findings.py` 中使用；是否写 `state["metrics"]` 是开放决策。
- 验收线：
  - 单测列表：新增 observability 单测，覆盖 0、1、多条 suppressed。
  - 手工验收命令：真实 flag=true run 后能在日志或选定 metrics sink 看到 `rule_gate_v2_suppressed_count`；unknown subtype warning 不刷屏的策略按 §4.6 决策。
- 复杂度：S。
- 可并行？S3 形态确定后可并行于 S2 收尾。

### S6. E2E Runtime Acceptance
- scope：新增真实 chart QC run 级 E2E，证明非病理科 ER-34 suppress、病理科 ER-34 pass-through，并验证 aggregate bucket 不含 suppressed finding、canonical source 可审计。必须使用显式 subtype fixture 触发非病理 suppress，不能只跑可能大量 `unknown_report` 的 production case。不做新的 catalog 方案、不收紧 CI。
- 覆盖 mandate：M8，串联 M1-M7。
- 前置依赖：S1a、S1b、S2a、S2、S3、S4。S5 不作为 hard prereq，可与 S6 并行。
- 关键接口 / 契约：
  - `CHART_QC_RULE_GATE_V2=true` 触发真实 runtime 行为；`false` 仍保持 P1-A2 regression。
  - `evaluate_chart_qc_rule_gate_v2` 的 `unknown_report`/缺 subtype pass-through warning contract 不变。
  - `scripts/run_micro_regression.sh --mode=ab` 仍是 synthetic contract probe，不能替代 E2E。
  - §4.1 DB path 下验收 `SELECT * FROM qc_finding WHERE verifier_status='suppressed'`。
- 验收线：
  - 单测列表：新增 E2E runtime test；保留 P1-A2 10 个相关 unit tests 与 A/B harness。
  - 手工验收命令：`CHART_QC_RULE_GATE_V2=true` 跑显式 subtype chart QC fixture，确认非病理科 ER-34 suppressed、病理科 ER-34 pass-through；再跑 `bash scripts/run_micro_regression.sh --mode=ab`。
- 复杂度：L。
- 可并行？不可并行收尾；只能作为整体验收门。

## §3 执行顺序与并行度
```mermaid
flowchart LR
  S1a["S1a Subtype classifier"] --> S1b["S1b Chart asset DB populator + join key"]
  S1b --> S2["S2 Canonical persistence"]
  S2a["S2a DB DDL"] --> S2
  S1b --> S3["S3 Runtime hook + blocked precedence"]
  S1b --> S4["S4 Aggregate bucket filter"]
  S3 --> S5["S5 Observability"]
  S2 --> S6["S6 E2E"]
  S3 --> S6
  S4 --> S6
```

- 关键路径：S1a → S1b → S3 → S6，同时 DB path 已选定，S2a → S2 → S6 是同等关键路径。
- 可并行开发窗口：S1b 验收后，S4 可先落为 no-op filter；S2a、S2、S3、S4 可拆给不同子任务并行；S5 在 S3 的 count/warning 形态稳定后并行，且不阻塞 S6。
- 推荐落库顺序（工程默认）：S1a → S1b → S4 → S3 → S2a → S2 → S5 → S6；S2 merge 仅需 unit 级，真实 suppressed run 验收统一在 S6。
- Review 边界：S3 runtime hook 与 S4 aggregate filter 必须独立 review，避免“接了 evaluator 但漏分桶过滤”的假完成。

## §4 开放决策
§4.1 / §4.8 为 gate-level，已由 reviewer 敲定；§4.2~§4.7 为 dispatch-level，可在对应子任务派工单里 resolve。
1. Canonical persistence：已选择 DB path。当前 `database_pg.py` 无 `qc_finding` / `qc_evidence` / `qc_finding_targets` 定义，不能把 DB path 当小改；S2a 必须做 expand-only DDL + migration，S2 复杂度升为 L+，S6 验收查询 `qc_finding WHERE verifier_status='suppressed'`，并检查 evidence/target FK。JSONL path 作为弃用备选，不进入 P1-A3 实装。
2. Chart asset populator 触发点：新建独立 graph node，还是嵌入 `parse_pdf` / `chunk_and_index` 下游？任何选项都必须保证 populator 在 `_node_postprocess_findings` 前执行。
3. Populator 是否需要 idempotency，保证同 case 重跑不翻倍？若选不需要，S6 E2E 必须跑 fresh DB 或 test transaction rollback；若需要，用 `source_file.storage_file_id`、`chart_document` 实例唯一键或其他判等策略。
4. `blocked=True` finding 是否跳过 evaluator？handoff §1 建议 blocked 优先，但 runtime hook 子任务必须确认。
5. Observability 走 log 还是 `state["metrics"]`？如果仓库已有 metrics 惯例则沿用，否则保持开放。
6. `unknown_report` / subtype 缺失时的 warning 是否要 rate-limit 日志，避免真实 case 刷屏？
7. Subtype classifier 策略：rule-based（从 `normalized_title` / `document_type` / metadata 判定）、LLM、还是混合？LLM path 必须兼容 `LLM_MOCK_MODE=true` deterministic 契约；这决定 S1a 复杂度、S1b 写入字段完整性和 S6 fixture 稳定性。
8. Chart asset canonical source & `ChartAssetsJsonStore` 处置：已选择 DB-only。
   - DB 为 canonical（已选）：S1b 只接 DB，JsonStore 不接线；S6 查 DB chart asset rows。
   - DB + JsonStore 双写：JsonStore 只作旁路审计；S1b 复杂度上升，S6 必须验证 DB/JSON 一致且 canonical 仍是 DB。
   - JsonStore 作为 P1-A3 阶段 canonical：DB populator 推迟，M1 需重评；S2/S6 验收改读 chart asset JSON，并记录切 DB 计划。
   - 与 §4.1 耦合矩阵：当前组合为 §4.1 DB path + §4.8 DB-only；§4.8 JsonStore canonical 与 DB path 不兼容。

## §5 风险矩阵
| 风险 | 影响 | 前置预防措施 |
|---|---|---|
| Aggregate filter 缺失 | suppressed ER-34 以 `issue` / `needs_plan` 进医生报告，bridge Blockers §2 已警示 | S4 独立子任务和独立单测；S6 E2E 必查 `report_sections` 四桶均排除 suppressed |
| `_build_platform_finding` 改动破坏 P1-A1 utilities flag-independence | `test_chart_qc_rule_gate_ab_parity.py` 或 A/B harness 变红 | S1b 只做 additive fields；每轮跑 P1-A2 regression 和 `scripts/run_micro_regression.sh --mode=ab` |
| Populator 缺 idempotency | 同 case 重跑导致 `chart_document` 行数翻倍，context maps 产生歧义 | §4.3 若判定需要 idempotency，先定判等策略；S1b 单测覆盖重复 run，不等 S6 才发现 |
| Canonical path 被旁路 sidecar 偷换 | audit tab、replay、live 数据形态分叉 | §4.1 已定为 DB path；review 中 grep `qc_suppressed_log` 和 sidecar canonical 写法 |
| §4.4 若选“不跳过 evaluator”，SUPPRESS handler 会把 prior `blocked=True` 清成 `False` | 阻塞中的 finding 被悄悄转回 active，语义污染 | §4.4 默认建议 blocked 优先；若选不跳过，S3 派工单必须为 blocked 路径加 unit test，断言 `blocked` 字段零 mutation |
| subtype 缺失 warning 刷屏 | 真实病例日志噪声过高，掩盖有效 suppressed count | §4.6 先定限流策略；S5 单测覆盖缺 subtype 多条 finding 的日志/metrics 行为 |

## §6 整体验收线
- `CHART_QC_RULE_GATE_V2=false`：所有 P1-A2 既有 38 单测 + A/B harness 仍绿，作为 regression。
- Aggregate filter flag-agnostic regression：无 sentinel finding 在 `CHART_QC_RULE_GATE_V2=false` 下保持原 bucket，不能因永久 filter 代码路径产生行为变化。
- `CHART_QC_RULE_GATE_V2=true`：真实 case 产生正确 suppress 行为，且 aggregate bucket 正确排除 suppressed finding。
- E2E：非病理科 ER-34 suppress，病理科 ER-34 pass-through。
- E2E canonical audit 按 DB path 验收：查 `qc_finding WHERE verifier_status='suppressed'`，并核对 evidence/target FK。
- Chart asset canonical 按 DB-only 验收：查 DB 三表，JsonStore 不接线。
- 新 runtime 测试按 handoff §3 的 `get_settings.cache_clear()` 模式书写。
- CI `chart-qc-rule-gate-v2` job 仍保持 `continue-on-error: true`，P1-A3 不动 CI 语义。
- 建议 regression 命令：`bash scripts/run_micro_regression.sh --mode=ab`，以及 P1-A2 相关 unit tests：
  `tests.unit.test_qc_verifier_er34`、`tests.unit.test_qc_verifier_rule_identity`、`tests.unit.test_qc_verifier_subtype_context`、`tests.unit.test_chart_qc_er34_evaluator`、`tests.unit.test_apply_rule_gate_verdict`、`tests.unit.test_sync_surface_suppressed`、`tests.unit.test_aggregated_finding_item_verifier_fields`、`tests.unit.test_chart_qc_micro_regression`、`tests.unit.test_chart_qc_rule_gate_ab_parity`、`tests.unit.test_chart_qc_flag_defaults`。

## §7 不允许范围
- 不修改继承的 5 份架构文档。
- 不改 `_call_llm_raw_messages` 签名。
- 不改 bypass 四条件 AND。
- 不改 legacy `finding_id` / `evidence_id` 命名规则。
- 不让 `qc_verifier/` import `app.graph.nodes.*`。
- 不把 `CHART_QC_RULE_GATE_V2` 默认值改成 true。
- 不从标题、文件名、正文推断 subtype；只能消费显式 subtype 或 DB/context join。
- 不新增 `qc_suppressed_log`，不把 sidecar、`state["suppressed_findings"]`（当前代码零出现，列入为未来防御）、`aggregated_findings_json` 定义为 canonical source。
- 不把 suppressed finding 伪装成普通 `insufficient`，也不靠 `blocked=True` 表示 suppress。
- 不把 S3 runtime hook 与 S4 aggregate bucket filter 合并交付。
- 不在 master todolist 内展开任何子任务伪代码、逐行 diff 或测试函数正文。

## §8 Review 节奏计划
- 本 master todolist 自身走 1~2 轮 review，不走 P1-A2 的 5 轮节奏；master 层面主要看拆分、依赖和禁区是否完整。
- 每个子任务的派工级任务单启动前单独再走 review，沿用 P1-A2 停止信号：连续 2 轮 P0=0 且 P1≤1 即停。
- Master 本身不展开任何子任务的伪代码或行级改动；S1a-S6 后续各自写派工级任务单。

## §9 Open Questions（非决策）
- 已升级到 §4.1：`qc_finding` / `qc_evidence` / `qc_finding_targets` 当前 schema 缺失不是普通 open question；DB path 必带 S2a。
- 已拆成 S1a：`document_subtype_audit.rule_based_subtype` / `llm_subtype` / `final_subtype` 当前无 producer，classifier 不再藏在 populator 内。
- 已分配给 S1b：`GraphState` 未声明 `qc_verifier_context` key，S1b 负责新增 key 并 populate writer；S3 只读。
- S1b 派工前调研项：`_build_platform_finding` 两个 call site 只传 checkpoint/unit 信息；document/section identity 的权威来源需在 `document_sections_bundle` / `platform_document_outputs` / parsed assets 中确认。
- 已升级到 §4.8：`ChartAssetsJsonStore` 类已定义但当前无 graph node call site；它和 DB populator 同为空白接线，canonical source不再留给 S1b 派工单临场决定。
