---
agent: Claude Code
timestamp: 2026-04-24T07:30:00Z
---

# Cowork Bridge

## Session Summary

本次会话完成 Chart QC V2 重构 **P1-A2（ER-34 rule gate 契约级底座）** 的完整 review + 实装 + merge。接手 2026-04-24 P1-A1 已 merge 的状态（main 含 `088b0e2` merge commit + `8b9dd34` cowork handoff），对 codex 产出的 P1-A2 任务单 v1 进行**5 轮严苛评审**（R1~R5），每轮把结构性问题摊给作者返修。任务单历经 3 次正式返修（v1→v3），v1 的 6 个 P0 + 17 个 P1 在 v3 里全部闭合，最终只剩 1 条 P2 + 3 条 P3 polish。**v3 派工成熟，codex 实装一次通过**，40+ 单测全绿，A/B harness 端到端绿。

任务单核心收敛到"砍小范围路径 B"：P1-A2 只交付**契约级底座**（rule identity + subtype resolver + evaluator + SUPPRESS primitive + schema 扩展 + micro probe），**不接 runtime**。P1-A3 才真正启用生产 suppress —— 需先补 subtype populator、finding join key、canonical persistence、aggregate bucket filter。R4 发现的"Step 7-8 给 SUPPRESS 制造虚假缺失信息文本"通过 v2→v3 的双保险（SUPPRESS handler 备份审计文本 + `sync_finding_surface_with_type` defensive guard）彻底闭合。

6 条 commit（`747029a`～`c956a83`）经 PR #150 以 `--merge` 模式 merge 进 main（merge commit `0eb4e42`，15:24 完成）。本地 38 单测全绿，A/B harness 两子目录（`p1a1_utility_probe` diff=0 + `p1a2_er34_evaluator_probe` expected-delta 校验）全绿，bridge convention 保留远端 `refactor/chart-qc-v2-p1-a2` 分支作历史回溯点。

## Key Changes

### 任务单与 handoff 文档
- `tasks/chart-qc-v2-p1-a2-engineering-tasklist-2026-04-24.md` — [NEW] 461 行，v3 终稿，§4 记录 6 个已决策事项
- `tasks/chart-qc-v2-p1-a3-subtype-runtime-handoff-2026-04-24.md` — [NEW] 45 行，handoff 显式覆盖 populator/join key/canonical persistence/aggregate filter/blocked-suppressed/observability/E2E/downstream schema/cache_clear/P1-A1.g contract/CI

### `qc_verifier/` 纯函数扩展（commits c5b384f / 307f416）
- `backend/app/qc_verifier/rule_identity.py` — [NEW] `get_rule_code_candidates` + `is_er34_finding`，支持 `_checkpoint_id`/`trigger_conditions[].checkpoint_id` active 字段 + `rule_code`/`rule_id`/`checkpoint_id` 前向兼容
- `backend/app/qc_verifier/subtype_context.py` — [NEW] `resolve_document_subtype_for_finding`，4 层优先级：local finding fields → trigger conditions → context maps (finding_id/section_id/chart_document_id/source_file_id)。空字符串/空白归一为 None，`unknown_report` 原样返回
- `backend/app/qc_verifier/er34_evaluator.py` — [NEW] `evaluate_chart_qc_rule_gate_v2(finding, *, enabled, qc_verifier_context)`，safe wrapper 包 `check_er34_hard_gate`：subtype 缺失/unknown_report 只 pass-through + warning dict，不 suppress
- `backend/app/qc_verifier/er34_gate.py` — 改用 `is_er34_finding` 替换 `rule_code in ER_34_RULE_CODES`，既有 `None → SUPPRESS` 语义保留

### SUPPRESS primitive + schema（commit 034abb8）
- `backend/app/graph/nodes/finding_postprocess.py` — `_apply_rule_gate_verdict` 新增 SUPPRESS 分支（11 mutations：`verifier_status`/`status`/`suppressed_reason`/`_suppressed_by_rule_gate`/`suppressed_by_rule_gate`/`pre_suppress_finding_type`/3 个 `suppressed_original_*`/`blocked=False`）；`sync_finding_surface_with_type` 加 defensive guard（双 sentinel 兼顾）
- `backend/app/schemas/reviews.py` — `AggregatedFindingItem` 新增 8 个 nullable verifier 字段 + `model_config = ConfigDict(extra="ignore")` + 补 `from pydantic import ConfigDict`

### Micro A/B harness（commit acd5ea0）
- `scripts/run_micro_regression.sh` — `--mode=ab` 输出两子目录 `p1a1_utility_probe/` 和 `p1a2_er34_evaluator_probe/`；P1-A1 probe 保留 `diff -r` 局部校验，P1-A2 probe 用 Python expected map；fixture subtype_hint vs expected_verdicts.document_subtype 一致性强制；no-context probe 断言 true path 不 suppress；末尾仍调 P1-A1 parity unit test 保原契约
- `.github/workflows/case-platform-v15-regression.yml` — job 名从 "A/B parity" 改 "A/B contract"（仍 `continue-on-error: true`，P1-A3 接线后再收紧）

### 单测（7 个新文件 + 3 个扩展）
- [NEW] `test_qc_verifier_rule_identity.py`（3 用例）
- [NEW] `test_qc_verifier_subtype_context.py`（6 用例）
- [NEW] `test_chart_qc_er34_evaluator.py`（7 用例，含 enabled/disabled/missing/unknown/pathology/non-pathology/context_map 分支）
- [NEW] `test_sync_surface_suppressed.py`（2 用例，双 sentinel 验证）
- [NEW] `test_aggregated_finding_item_verifier_fields.py`（2 用例，显式测 model_dump 行为 + underscore 被丢弃）
- [扩展] `test_qc_verifier_er34.py` — 新增 `test_active_checkpoint_fields_are_er34`，保留 P1-A1.g `None → SUPPRESS` 断言
- [扩展] `test_apply_rule_gate_verdict.py` — 新增 `test_suppress_action_preserves_original_audit_surface`
- [扩展] `test_chart_qc_micro_regression.py` — 新增 `test_fixture_subtype_hint_matches_expected_document_subtype` + `test_run_micro_regression_ab_expected_map`

### 6 条 commit 线性（全已进 main via PR #150）
```
747029a docs(chart_qc): add P1-A2 engineering tasklist
c5b384f feat(qc_verifier): add rule identity and subtype helpers
307f416 feat(qc_verifier): add ER-34 flag-aware evaluator
034abb8 feat(qc_verifier): add SUPPRESS primitive and schema fields
acd5ea0 ci(chart_qc): split rule gate A/B probes
c956a83 docs(chart_qc): add P1-A3 runtime handoff
0eb4e42 Merge pull request #150 from SepheTT/refactor/chart-qc-v2-p1-a2
```

## Decisions Made

1. **砍小范围路径 B 定稿（v2 转向）**：R1 发现"Task 02 DB populator 不存在"后，v2 直接砍掉 load_qc_verifier_context node、runtime wiring、Task 06 readback，只留 pure helpers + primitive + schema + micro probe。理由：生产接入依赖 4 个未落地前置（populator/join key/canonical/aggregate filter），P1-A2 强行接 runtime 就是空承诺
2. **保留 `check_er34_hard_gate(..., None) → SUPPRESS`**（§4 决策 1）：P1-A1.g 契约不动；evaluator 做 safe wrapper，runtime policy 在 subtype 缺失/unknown_report 时 pass-through + warning dict，**不调** `check_er34_hard_gate` 的 None 分支
3. **SUPPRESS 不改 `finding_type`**：保留原类型（issue/needs_plan 等）+ 备份 `suppressed_original_*` 三字段到 sidecar；避免 v1 设计里 `finding_type="insufficient"` 触发 Step 7-8 把 conclusion/reasoning 重写成"缺失关键信息"的语义污染。`sync_finding_surface_with_type` 加 `_suppressed_by_rule_gate`/`suppressed_by_rule_gate` 双 sentinel defensive guard 做第二道保险
4. **双 sentinel `_suppressed_by_rule_gate` + `suppressed_by_rule_gate`**：下划线版本给未来 P1-A3 aggregate filter 在 raw dict（model_validate 前）用；公开版本进 AggregatedFindingItem schema 供 `model_dump()` 持久化。任务单 §4 决策 + handoff §1 写清
5. **`AggregatedFindingItem` 扩展是 durable 但非 canonical**（§1）：`aggregated_findings_json` 新增 8 个 nullable verifier 字段只作 schema 准备，未来 canonical source 必须是 `qc_finding`（DB）或 `findings.jsonl`；不把 sidecar、`state["suppressed_findings"]`、JSONL 旁路当 canonical
6. **P1-A1 utility parity test 保留不改**：v1 的"改名或替换"被 R2 P1 指出误判；v3 明确"保留 `test_chart_qc_rule_gate_ab_parity.py`，新 evaluator 测试新建独立文件"。P1-A1 utilities flag-independence 作为 regression 保险永久在线
7. **CI `continue-on-error: true` 保留**：chart-qc-rule-gate-v2 job 保持 non-blocking（P1-A2 仍 shadow 阶段）；P1-A3 E2E + canonical persistence 完成后才改 hard gate
8. **Warning field 用 dict 不用 string**（R5 P1）：`RuleGateVerdict.warning` 的现有类型是 `dict[str, Any] | None`，对齐 bind_evidence 既有消费方式 `state["warnings"].append(warning)`；evaluator 伪代码 v1 写字符串错，v2 修正
9. **`rule_identity.py` 与 `subtype_context.py` 拆分**：rule identity（身份）vs subtype resolution（文书亚型）语义不同，不合并进单一模块
10. **`"id"` fallback key 存在但低风险**（R5 P3）：`subtype_context._lookup_context_map` 在 `document_subtype_by_finding_id` 的 key_fields 里兜底 `"id"`。当前 `_build_platform_finding` 不写 `id`，无冲突；未来加也易 grep 识别

## Pending Tasks

### 立即（P1-A2 已 merge）
- [x] **P1**: PR #150 merge via `--merge` 模式保留 6 commit 历史（`0eb4e42`）
- [x] **P1**: 远端分支 `refactor/chart-qc-v2-p1-a2` 保留为历史回溯点（`c956a83`），对齐 P0/P1-A1 惯例

### P1-A3 阶段（handoff 文档已就位）
阅读 `tasks/chart-qc-v2-p1-a3-subtype-runtime-handoff-2026-04-24.md` §1 Required Work。核心 8 项：

- [ ] **P1**: **chart asset/subtype populator** —— `INSERT INTO chart_document` / `INSERT INTO document_subtype_audit` / `INSERT INTO source_file` 目前在 `backend/app` 零写入方；必须有 active graph node 产出真实 asset rows
- [ ] **P1**: **active finding → document subtype join key** —— `_build_platform_finding` 只写 `_checkpoint_id` / `trigger_conditions[].checkpoint_id`，不写 `chart_document_id` / `source_file_id`；P1-A3 必须提供 runtime finding 的可审计 join key，不允许靠标题/文件名/正文推断
- [ ] **P1**: **canonical persistence** —— `qc_finding`（DB）或过渡期 `findings.jsonl`；**不得**新建 `qc_suppressed_log` 或把旁路 sidecar 当 canonical（formal-vs-content §5.2 明令）
- [ ] **P1**: **runtime hook** —— `_node_postprocess_findings` 读 `get_settings().chart_qc_rule_gate_v2` 和 `state["qc_verifier_context"]`，调 `evaluate_chart_qc_rule_gate_v2`；把 `verdict.warning` dict append 到 `state["warnings"]`
- [ ] **P1**: **aggregate bucket filter**（最关键）—— `aggregate_findings.py` 分桶循环前过滤 `_suppressed_by_rule_gate=True` 或 `suppressed_by_rule_gate=True`，跳过所有 doctor report bucket。因为 P1-A2 SUPPRESS 保留原 `finding_type`，缺少此 filter 会让 suppressed ER-34 以 `issue`/`needs_plan` 进入医生报告
- [ ] **P1**: **blocked/suppressed precedence** —— 默认 blocked 优先，`blocked=True` finding 跳过 evaluator，避免 SUPPRESS handler 把 prior blocked 清成 `blocked=False`
- [ ] **P2**: **observability** —— `rule_gate_v2_suppressed_count` 进日志/metrics
- [ ] **P1**: **E2E test** —— 真实 chart QC run 中 explicit non-pathology ER-34 被 suppress，pathology pass-through

### 更远期
- [ ] **P2**: `formal-vs-content-qc-execution §5.1` verifier 8 步语义重写，让 `CHART_QC_RULE_GATE_V2=true` 产生完整 contract 差异（不只 ER-34）
- [ ] **P2**: 新 catalog 方案 A（编译进 live bundle）+ 方案 B（shadow evaluator）+ A/B 脚本
- [ ] **P3**: 观察 shadow 2 周后的行为 diff，决定 `continue-on-error: false` 切换时机
- [ ] **P3**: Phase W1 切流后详情页读路径 hybrid_w1 → qc_tables 的时机

## Blockers & Notes

### 无阻塞
P1-A2 已完全 merge，main 干净，38 单测 + A/B harness 全绿。P1-A3 可直接启动。

### 注意事项 / 风险点

1. **P1-A2 不等于 "ER-34 已生效"**：`CHART_QC_RULE_GATE_V2=true` 在当前 main 上对任何真实 case **没有行为变化**（runtime 没接）。误以为 flag 翻 true 就启用是错的。**P1-A3 必须同时完成 runtime hook + aggregate filter + populator**，三者少一个都会出问题（handoff §1 全覆盖）

2. **SUPPRESS 保留 `finding_type` 的连锁后果**：P1-A2 SUPPRESS 不改 `finding_type`，这意味着 P1-A3 aggregate bucket filter 是 **mandatory**（不是 nice-to-have）。如果 P1-A3 执行者只接 postprocess runtime hook 但漏了 aggregate filter，suppressed ER-34 会带着 `finding_type="issue"` 流入医生报告红色问题点桶，语义灾难。handoff §1 第 5 条显式 mandate 了这条

3. **`_build_platform_finding` 的 join key 缺口是 P1-A3 最硬的骨头**：finding dict 里没有 `chart_document_id` / `source_file_id`。`resolve_document_subtype_for_finding` 的 context maps 分别按 finding_id/section_id/chart_document_id/source_file_id 查，**但 finding 本身没带后两个 key**。P1-A3 populator 写了 chart_document 还不够，必须同时改 `_build_platform_finding` 把 `_chart_document_id` / `_source_file_id` 写入 finding，否则 context maps 用不上

4. **PR merge 模式选择**：走 `--merge` 保留 6 commit 历史（与 P1-A1 PR #147 一致）。未来若有相同阶段性交付，沿用该 pattern（不 squash，不 rebase-merge）

5. **远端分支布局现状**（用于历史回溯）：
   - `main` @ `0eb4e42` — P1-A2 merged HEAD
   - `refactor/chart-qc-v2-p1-a2` @ `c956a83` — P1-A2 历史
   - `refactor/chart-qc-v2-p1` @ `d9ab0b8` — P1-A1 历史
   - `refactor/chart-qc-v2` @ `1666bfc3` — P0 历史

6. **Review 节奏经验**：P1-A2 任务单走了 5 轮 review + 3 次返修，每轮采纳率 100%。R4 出现 1 次 false positive（被我自己在 R5 核验后撤回）—— 说明越到后期越要**反向验证自己**，不是继续堆问题。R5 后即使发现"问题数"继续下降，结论（派工级成熟）已不再变化 → 应停止 review 不再深挖。未来多轮 review 的**停止信号**：连续 2 轮 P0=0 且 P1≤1

7. **硬规则继续遵守**（从 P1-A1 继承，未变）：
   - 不修改 5 份架构文档（除非有评审理由）
   - `_call_llm_raw_messages` 签名零 diff
   - bypass 条件必须是四条件 AND
   - legacy ID 规则不动（`finding_id = f"{run_id}::{short_id}"` / `evidence_id = f"{finding_id}::{idx}"`）
   - `qc_verifier/` 包**不得** `from app.graph.nodes.*` import 任何符号
   - `CHART_QC_RULE_GATE_V2` 默认 `false`，P1-A3 production 接线前不改

8. **Codex 行为模式更新**：
   - 本次 P1-A2 执行**一次通过**，没有 P1-A1 时的 29 条意见修订。原因：任务单 v3 已把 11 个详细决策/接口 spec 写死在 §4 + "具体改动" + 伪代码里，留给 codex 自由发挥的空间极小
   - codex 会自主拆分 commit 边界（P1-A2 的 6 条 commit 拆分质量优于 P1-A1）
   - codex 会主动遵守"涉及文件"列表（本次没有越界新建文件）
   - codex 会把 P1-A2 本身不做但 handoff 需明说的事项落到 handoff 文档里（§1 完整 8 条 P1-A3 mandate）

## Context

### 当前分支与提交状态（2026-04-24 P1-A2 merge 完成后）
- **Main HEAD**: `0eb4e42 Merge pull request #150 from SepheTT/refactor/chart-qc-v2-p1-a2`
- **P1-A2 commit 序列已进入主线**: `747029a`（tasklist）→ `c956a83`（handoff），共 6 条按 task 顺序线性排列
- **PR**: https://github.com/SepheTT/yxdp2/pull/150（MERGED at 2026-04-24T07:24 by SepheTT，`--merge` 模式）
- **Worktree 布局**:
  - main: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2/`
  - p1-a2 worktree: `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-chart-qc-v2-p1-a2/`（本文件所在）
  - p1 worktree `yxdp2-chart-qc-v2/` 已被清理（P1-A1 merge 后手动删除）

### 本次会话的文档产出
- 任务单真相源：`tasks/chart-qc-v2-p1-a2-engineering-tasklist-2026-04-24.md`（v3 终稿，461 行）
- P1-A3 handoff：`tasks/chart-qc-v2-p1-a3-subtype-runtime-handoff-2026-04-24.md`（45 行）
- 上游约束：`tasks/formal-vs-content-qc-execution-2026-04-22.md` §5.1-§5.2（verifier 8 步契约 + canonical persistence rules）

### 关键验收命令
```bash
# 全量单测（38 个相关用例）
cd backend && PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest \
  tests.unit.test_qc_verifier_er34 \
  tests.unit.test_qc_verifier_rule_identity \
  tests.unit.test_qc_verifier_subtype_context \
  tests.unit.test_chart_qc_er34_evaluator \
  tests.unit.test_apply_rule_gate_verdict \
  tests.unit.test_sync_surface_suppressed \
  tests.unit.test_aggregated_finding_item_verifier_fields \
  tests.unit.test_chart_qc_micro_regression \
  tests.unit.test_chart_qc_rule_gate_ab_parity \
  tests.unit.test_chart_qc_flag_defaults -v

# A/B harness（两子目录 + Python expected map）
bash scripts/run_micro_regression.sh --mode=ab
```

### 接手建议（cowork sync 时）
1. **先读这份 bridge 和 P1-A3 handoff**（`tasks/chart-qc-v2-p1-a3-subtype-runtime-handoff-2026-04-24.md`），handoff §1 8 条 P1-A3 mandate 是进入生产启用的完整 checklist
2. 确认 main HEAD 是 `0eb4e42`：`git log main --oneline | head -3`
3. **P1-A2 已 merge** → 直接启动 P1-A3 工作：写 P1-A3 任务单（参 P1-A2 v3 任务单的写法模板，§4 决策 + §5 具体改动 + §6 不允许范围 + §7 验收 + §8 测试 + §9 回滚）。先拆**第一个可派工子任务**，避免一次 8 条 mandate 全塞任务单
4. **P1-A3 第一个子任务建议**：**join key populator（finding 层面）**—— 让 `_build_platform_finding` 输出 `_chart_document_id` / `_source_file_id`，配合新建 chart asset populator 写 DB。join key + populator 是 P1-A3 其他 5 条 mandate 的前置依赖，先落地可以让剩余工作并行
5. **下次开 PR 的默认路径**（延续 P1-A1/P1-A2 先例）：本地全绿 → 直接 `gh pr create` + `gh pr merge --merge`，不等 CI（CI job 作为事后审计 trail；`chart-qc-rule-gate-v2` job 仍 `continue-on-error: true`）
