# Chart QC V2 Post-P1-A3 Execution Roadmap

生成日期：2026-04-24
版本：v1
性质：把 Claude 长版 roadmap 压缩成 Phase A-H 的执行路线图。本文不是派工级任务单。

---

## §0 使用原则

本文件只回答：P1-A3 merged 后，后续开发按什么顺序走。

真正开工某个 phase 前，再单独写该 phase 的详细任务单。不要提前把 A-H 全部写成大派工单，因为后半段依赖前半段的 shadow 数据和 reviewer 决策。

每份派工级任务单必须包含：scope、non-goals、已决策事项、涉及文件、接口/schema 契约、测试列表、手工验收命令、回滚方案、review 重点。

review 停止信号沿用 P1-A2/P1-A3：连续 2 轮 `P0=0` 且 `P1<=1`。

P 字母有两种用法，后续 review 必须区分：

- 项目阶段 P0/P1/P2：来自 legacy-migration 的迁移阶段。
- review 优先级 P0/P1/P2/P3：来自 bridge pending tasks 和 review 发现项。

本文的 Phase A-H 是执行路线图，不再沿用 P1-An 命名；bridge pending tasks 的 P2/P3 会在本文映射到具体 Phase。

---

## §1 P1-A3 后的基线

P1-A3 已 merge：

- PR #155，merge commit `9a168a7`
- `CHART_QC_RULE_GATE_V2` 默认仍为 `false`
- canonical persistence 选了 DB path
- chart asset canonical 选了 DB-only

P1-A3 已完成：

- ER-34 runtime hook
- rule-based document subtype classifier
- chart asset DB populator
- finding join keys：`_chart_document_id` / `_source_file_id` / `_section_id`
- suppressed-only `qc_finding` / `qc_evidence` / `qc_finding_targets`
- aggregate bucket suppressed filter
- metrics + E2E acceptance

P1-A3 未完成：

- `qc_rules/catalog/`、`qc_rules/loader.py`、`qc_rules/shadow_evaluator.py`
- `qc_report/compiler.py`、`qc_report/projection.py`
- `qc_projection_manifest`
- full `qc_finding` materialization：每个 applicable pair 一行 `pass/fail/na/blocked`
- W1 cutover 与 W2-W5 cleanup

已存在 flags：

- `CHART_QC_NEW_CATALOG`
- `CHART_QC_CATALOG_SHADOW_EVAL`
- `CHART_QC_COMPILER`
- `CHART_QC_PROJECT_TO_REVIEW_RUNS`
- `CHART_QC_READ_SOURCE`
- `CHART_QC_RULE_GATE_V2`

注意：正确 flag 名称是 `CHART_QC_PROJECT_TO_REVIEW_RUNS`，不是 `QC_PROJECT_TO_REVIEW_RUNS`。

---

## §2 Phase A-H 总览

| Phase | 名称 | 目标 | 建议 PR 形态 |
|---|---|---|---|
| A | 决策收口 | 锁定后续关键架构决定 | 文档 review |
| B | Projection Manifest DDL | 单独补 `qc_projection_manifest` | 小 PR |
| C | Catalog + Verifier Shadow | 建 catalog + shadow evaluator，并归属 verifier 8 步重写 | 中/大 PR，可拆 |
| D | Compiler Shadow | 建 compiler/projection shadow + full `qc_finding` | 大 PR，可拆 |
| E | Shadow Review | 跑 shadow diff，形成 go/no-go | 观察期 + 报告 |
| F | W1 Cutover | `projection.py` 成为 chart QC primary writer | 高风险 PR |
| G | Coverage Unification | coverage 展示归 compiler，runtime recovery 保留 | 小/中 PR |
| H | W2-W5 Post-MVP | 双读、切读、停 legacy、清理旧表 | 多个后续 PR |

推荐顺序：

```text
A -> B -> (C || D) -> E -> F -> G -> H
```

并行窗口：

- C/D 的方案可以并行讨论。
- D 的代码依赖 B；D 的派工单可以在 C 方案收口后并行准备。
- C catalog shadow 与 D compiler shadow 是两条轴线，可分别跑。
- F 之前必须做 C+D 组合验收。

---

## §3 Phase 卡片

### Phase A：决策收口

目的：避免每个派工单都重新争论架构。

必须锁定：

- `projection.py` 在 `CHART_QC_COMPILER=new_primary` 后拥有 chart QC canonical write ownership。
- P1-A3 `_persist_rule_gate_qc_rows` 是 bridge，不是长期 writer。
- full `qc_finding` materialization 放 Phase D shadow 阶段。
- `CHART_QC_READ_SOURCE` 已存在，W2/W3 直接使用。
- subtype 真相源在 Phase C 任务单里决定。

输出：本 roadmap + Phase B 任务单。

### Phase B：Projection Manifest DDL

目的：给 compiler/projection shadow 补最小 DDL 前置。

做：在 `backend/app/core/database_pg.py` 增加 `qc_projection_manifest`，补 schema tests，确认 `init_pg_tables()` 可创建。

不做：不建 compiler/projection，不写 shadow rows，不改 flag 默认值。

门槛：schema test 绿，现有测试不回归，live output 零变化；DDL feasibility review 沿用 Phase 1 既有 gate（等同深度）。

任务单：`tasks/chart-qc-v2-phase-b-qc-projection-manifest-tasklist-2026-04-24.md`

### Phase C：Catalog + Verifier Shadow

目的：建立新 catalog 和 shadow evaluator，并把 formal §5.1 verifier 8 步语义重写归属到这一阶段处理；整个阶段不影响医生可见结果。

做：新增 `qc_rules/catalog/`、`qc_rules/loader.py`、`qc_rules/shadow_evaluator.py`、shadow-only graph node、catalog A/B diff 工具。

必须决定：`chart_parser/vocab/subtypes.yaml` 是否成为 subtype 真相源。不要让 YAML subtype 规则和 P1-A3 hardcoded classifier 长期双源并存。

还必须决定：formal §5.1 verifier 8 步重写是并入 Phase C 同 PR，还是拆成 Phase C.2 子 PR；但它不再悬空到 D/F 之后。

门槛：`CHART_QC_NEW_CATALOG=false` 下 live output 零 diff；`CHART_QC_CATALOG_SHADOW_EVAL=shadow_run` 只产 shadow 数据。

任务单：`tasks/chart-qc-v2-phase-c-catalog-verifier-shadow-tasklist-2026-04-24.md`

### Phase D：Compiler Shadow

目的：建立新 compiler/projection shadow 链，并开始 full canonical `qc_finding` 语义。

做：新增 `ReportInputs`、`build_report_inputs`、`qc_report/compiler.py`、`qc_report/projection.py`、`compile_report_from_state`、`compile_report_from_run`。

关键点：shadow 写 `qc_projection_manifest(kind='shadow')`；shadow 中 full materialize `qc_finding` 为 `pass/fail/na/blocked`。

必须决定：`build_report_inputs` 与 P1-A3 已有 `build_chart_asset_payloads(state)` 的整合关系，避免 chart asset 归一化逻辑双写。

不做：不启用 `CHART_QC_COMPILER=new_primary`，不 bypass `_persist_findings`，不切 detail read path。

门槛：state/run compiler parity；legacy output 零 diff；shadow projection 与 legacy persisted output 可 diff。

任务单：`tasks/chart-qc-v2-phase-d-compiler-shadow-tasklist-2026-04-24.md`

### Phase E：Shadow Review

目的：让 C/D 的 shadow 数据跑足观察窗口，再决定能不能进入 W1。

做：每日 catalog live-vs-shadow diff；每日 compiler legacy-vs-shadow diff；统计 jaccard、field drift、row-count drift；产出 reviewer/doctor sign-off。

硬规则：14 天 shadow 观察不能用几条本地 case 替代。F 前必须做 C+D 组合验收。

门槛：drift 可解释，无 stale canonical rows，无重复 rows，无 P1 级 semantic regression。

任务单：`tasks/chart-qc-v2-phase-e-shadow-review-tasklist-2026-04-24.md`

### Phase F：W1 Cutover

目的：`projection.py` 成为 chart QC primary writer，同时继续写 legacy projection，保证旧 UI/API 不崩。

做：启用 `CHART_QC_COMPILER=new_primary` 路径；`projection.py` 写 canonical qc tables + legacy projection；禁用、删除或并入 P1-A3 `_persist_rule_gate_qc_rows`。

bypass 条件必须全真：pure chart QC；`CHART_QC_COMPILER='new_primary'`；`state['chart_qc_projection_status']=='ok'`；非 fallback path。

门槛：chart QC primary path 成功；mixed/non-chart QC 仍 legacy；fallback 强制 legacy；`CHART_QC_COMPILER=legacy` 可回滚。

任务单：`tasks/chart-qc-v2-phase-f-w1-cutover-tasklist-2026-04-24.md`

### Phase G：Coverage Unification

目的：最终报告中的 coverage 展示归 compiler 管理，runtime recovery 保留。

做：compiler 统一产出 `summary.coverage`，聚合 `coverage_recovery_*` events。

不做：不删除 `retrieve_evidence._ensure_source_coverage`，不删除 `run_skill_reasoning._apply_coverage_recovery`，不动未接线的 `strategy_review.py`。

门槛：coverage 展示稳定，evidence recovery 不回归，report diff 可解释。

任务单：`tasks/chart-qc-v2-phase-g-coverage-unification-tasklist-2026-04-24.md`

### Phase H：Post-MVP W2-W5

目的：W1 稳定后，逐步把读写都迁到 canonical qc tables，再清理 legacy。

| 子阶段 | 目标 | 触发条件 |
|---|---|---|
| W2 | 双读：detail 同时读 legacy 与 qc tables，只记录 diff | W1 稳定 |
| W3 | 切读：detail/read API 读 `qc_finding` / `qc_evidence` | W2 diff 归零 |
| W4 | 停 legacy projection：`CHART_QC_PROJECT_TO_REVIEW_RUNS=false` | W3 稳定 90 天 |
| W5 | legacy 表 rename/archive/drop | W4 稳定后 |

现在不写完整 W2-W5 派工单。到 W1 稳定后，按 W2/W3/W4/W5 分别拆。

step 9 代码退役项也归入 Phase H：

| 子项 | 触发条件 |
|---|---|
| 退役 `_persist_findings` bypass + `is_fallback` keyword 参数 | W4 关投影后 |
| 退役 `finalize_run.derived_views_json` merge | W4 关投影后，或明确保留为正式契约 |
| 6 个 `CHART_QC_*` flag 默认 on 后最终删除 | 所有 Phase stable |

### Bridge Pending Tasks 映射

| bridge 条目 | review 优先级 | Phase 归属 |
|---|---|---|
| formal §5.1 verifier 8 步语义重写 | P2 | Phase C，必要时拆 Phase C.2 |
| 新 catalog 方案 A/B + A/B 脚本 | P2 | Phase C |
| 观察 shadow 2 周后决定 CI/flag 收紧 | P3 | Phase E |
| 详情页读路径 `hybrid_w1` -> `qc_tables` | P3 | Phase H / W3 |

---

## §4 立即行动建议

我建议下一步这样走：

1. Review 本 A-H roadmap。
2. 写 Phase B 派工级任务单。
3. Phase B 任务单过 review 后，开 DDL 小 PR。
4. Phase C 任务单随后准备，但先解决 subtype 真相源。
5. Phase D/F 不要现在展开，等 B/C 决策落地后再写。

如果你更想先做业务可见进展，可以把 Phase C 放到 Phase B 前面；但推荐仍是 Phase B 优先，因为它小、稳、可独立 merge，会给后续 compiler/projection 降噪。

---

## §5 为什么不能一次性都写完

不能一次性开发 A-H，也不该一次性写完全部详细任务单：

- Phase C 的 subtype source 会影响 classifier、catalog、compiler。
- Phase D 的 shadow diff 会决定 Phase F 怎么切。
- Phase E 的 14 天观察会产生新的 go/no-go 证据。
- Phase F 的 bypass 条件必须基于 D/E 的结果，不应提前写死。
- Phase H 是 post-MVP cleanup，过早展开会制造假确定性。

稳妥节奏：

```text
Roadmap review
-> Phase B tasklist
-> Phase B PR
-> Phase C tasklist
-> Phase C PR + shadow
-> Phase D tasklist
-> Phase D PR + shadow
-> Phase E sign-off
-> Phase F W1 cutover
-> Phase G Coverage Unification
-> Phase H W2-W5 + code retirement
```

---

## §6 决策登记

| ID | 决策 | 状态 |
|---|---|---|
| D1 | `projection.py` 在 `new_primary` 后拥有 chart QC canonical write ownership | 建议锁定 |
| D2 | `_persist_rule_gate_qc_rows` 是 P1-A3 bridge，不是长期 writer | 建议锁定 |
| D3 | full `qc_finding` materialization 放 Phase D shadow 完成 | 建议锁定 |
| D4 | 正确 flag 是 `CHART_QC_PROJECT_TO_REVIEW_RUNS` | 已核对 |
| D5 | `CHART_QC_READ_SOURCE` 已存在 | 已核对 |
| D6 | Catalog shadow 与 compiler shadow 可并行，F 前组合验收 | 建议锁定 |
| D7 | subtype YAML 与 hardcoded classifier 的真相源关系 | Phase C 必须解决 |
| D8 | formal §5.1 verifier 8 步语义重写归属 | Phase C，必要时拆 Phase C.2 |

---

## §7 明确不做

- 不一次性开发 A-H
- 不一次性写 A-H 的全部派工单
- 不在 roadmap 里展开伪代码或逐行 diff
- 不 flip chart QC flags 默认值
- 不修改继承架构文档
- 不修改 CI `continue-on-error`
- 不把 shadow 数据当正式医生报告
