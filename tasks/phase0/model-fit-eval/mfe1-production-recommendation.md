# MFE-1 Production Recommendation

## Decision Frame

- Primary candidate: `MiniMax-M2.5`
- Secondary candidate: `qwen3.5-27b`
- Archived historical comparison: `qwen3.5-35b-a3b`
- Allowed runtime layers: `MiniMax-M2.5` 与 `qwen3.5-27b` 可进入下一阶段 shadow / reviewer-assist；`qwen3.5-35b-a3b` 的历史结果保留，但不再进入后续活动测试
- Mandatory fallback / human review points: `patient_facts` 抽取、Case B 的 `medication_timeline` 时间线精确对齐、`followup_plan` 与 bleed 后管理窗口的结构化稳定性

## Evidence Inputs

- `mfe1-model-scorecard.md`
- `mfe1-event-graph-diff.md`
- `mfe1-hybrid-signal-stability.md`
- `tasks/phase0/phase0-gate-review.md`
- `results/raw-doc/mfe1-eval-report.json`

## Recommendation Memo

### Summary

本轮以 **raw-doc source mode** 为准。当前有两种候选模型稳定通过 `MFE-1` hard gate：

- `MiniMax-M2.5`
- `qwen3.5-27b`

`qwen3.5-35b-a3b` 在 quick eval 曾过线，但在 raw-doc `n=3` 复跑后又回落到 fail；该结果现只作为历史归档保留。

### Why This Default

- `MiniMax-M2.5` 不是当前分数第一，但它是**当前验证最完整的默认推荐**：raw-doc `n=3` 已完成，且六项 gate 指标全部达标：`L1 = 0.9689`、`L2 event recall = 1.0`、`L2 episode coverage = 1.0`、`L3b agreement = 1.0`、`E2E verdict accuracy = 1.0`、`high_risk_false_pass_count = 0`
- `MiniMax-M2.5` 在 `Case A / Case B` 的 verdict 全命中，raw-doc `n=3` 下 hybrid 全稳定
- `qwen3.5-27b` 现在也已 raw-doc `n=3` 过线：`L1 = 0.9591`，其余 gate 指标仍全满，因此它已升级为可用的 secondary candidate
- `qwen3.5-35b-a3b` 说明同一套 deterministic cleanup 对更大 Qwen 路线有帮助，但帮助不足以让它在 raw-doc `n=3` 下稳定过线：当前 `L1 = 0.9248`
- 这意味着当前 production default 优先级已无需再在 `MiniMax-M2.5` 与任何第三候选之间纠结；真正可进入下一阶段的只有 `MiniMax-M2.5` 与 `qwen3.5-27b`

### Where It Still Fails

- `MiniMax-M2.5` 仍有少量非阻塞 L1 偏差：`Case A` 的 `document_profile.imaging_lines[1]` 文本多了“狭窄”；`Case B` 仍把一次时间戳写成 date-only
- `qwen3.5-27b` 当前剩余差异已经回到低风险级别：`demographics.age/sex` 与两个 date-only 时间戳
- `qwen3.5-35b-a3b` 当前仍然卡在 `L1 patient_facts`：同样的 deterministic cleanup 足以救回 `qwen3.5-27b`，却不足以把它拉到 `0.95` 之上；该问题不再继续投入时间深挖
- 当前真正未收口的问题已不再是“是否继续追 35B”，而是如何把 `MiniMax-M2.5 + qwen3.5-27b` 平稳带入下一阶段 shadow / reviewer-assist

### Rollout Constraint

- 本轮 recommendation 已切换到 `raw_doc` source mode；仓库内 `tasks/phase0/raw-doc-inputs/` 的 `.docx` 副本已经读通
- 因此当前 recommendation 不再是 “summary-mode provisional”，而是 “raw-doc first-pass recommendation”
- 即便如此，当前通过的两个模型推荐层级都仍是 shadow / reviewer-assist，而不是直接跳到无人值守自动出 finding
- 下一轮优先做的是围绕 `MiniMax-M2.5 + qwen3.5-27b` 落 reviewer-assist 与 shadow 验证，而不是继续扩第三候选

### Re-run Trigger

- 临床专家更新 `agreed.json`
- `patient_facts gold` 或 `event_graph gold` 发生变化
- gateway / router 的 canonical model string 或行为发生变化
- raw-doc runner、timeline normalization 或 hybrid judge prompt 再次发生变动
