# Phase 0 Gate Review（预审稿 / Codex Round 1）

## 1. 当前状态

- `review_status`: `preliminary_not_final`
- `scope`: `WP-1` 至 `WP-6` 首轮手工产物
- `reviewer`: `codex`
- `date`: `2026-04-12`

本文件不是最终 Gate 通过单，而是首轮预审稿。  
当前还缺：

- 临床专家对 `golden-cases/*/agreed.json` 的正式签核
- `WP-7` Phase 1 DDL 草稿与可实施性验证
- 第二执行人的完整 Run 2 文档已 check in，且 revision 复跑结论为：当前样板无新的 blocking issue，可进入 Gate Review
- 其中无争议的微调已吸收：
  - `脑血供差` 术语统一
  - `STROKE-GP-01` worked example
  - `facts_contract_gating_spec_ref`
  - Gate 2 对 `confidence = medium` 的记账规则
- 当前边界冻结决定：
  - `STROKE-BLEED-02` 在“家属拒绝治疗 + restart plan 缺失”场景下，Phase 0 / Phase 1 基线继续保持 `issue`
  - 该边界后续可在 WP-5 扩样或 Phase 5 runtime 验证后再讨论是否细化为 `needs_review` / `insufficient`

## 2. 已纳入评审的产物

- bundle 样板：
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/clinical-bundle/bundle-sample.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/clinical-bundle/bundle-sample.json)
- event graph：
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-a-event-graph.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-a-event-graph.json)
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-b-event-graph.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-b-event-graph.json)
- gating / pack format：
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase0-facts-contract-gating-spec.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase0-facts-contract-gating-spec.md)
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase0-pack-format-minimal-schema.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase0-pack-format-minimal-schema.md)
- golden seed：
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/golden-cases/case-a/agreed.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/golden-cases/case-a/agreed.json)
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/golden-cases/case-b/agreed.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/golden-cases/case-b/agreed.json)
- 首轮虚拟运行：
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/case-a-run-1-codex.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/case-a-run-1-codex.md)
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/case-b-run-1-codex.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/case-b-run-1-codex.md)
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/case-a-run-2.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/case-a-run-2.md)
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/case-b-run-2.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/case-b-run-2.md)
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/run-2-feedback-to-codex.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/run-2-feedback-to-codex.md)
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/run-2-revision-feedback-to-codex.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/run-2-revision-feedback-to-codex.md)

## 3. Gate 结果（预审）

| Gate | 要求 | 当前结论 | 说明 |
| --- | --- | --- | --- |
| Gate 1 | Schema 完备性 | `provisional_pass` | 当前 8 个 atomic check、required episodes、required event types、facts gating 都能用统一 schema 表达 |
| Gate 2 | Golden 符合率 >= 85% | `provisional_pass` | 当前 2 份病例对 provisional agreed seed 一致率 `16/16 = 100%`；`medium` 项按同权计入，但需单列审视脆弱一致 |
| Gate 3 | 事件图可计算 | `pass` | 至少 6 个 deterministic signal 已能直接由 event graph 纯规则计算 |
| Gate 4 | Hybrid 可验证 | `pass` | 5 个 hybrid signal 已完成 n=3 手工模拟投票 |
| Gate 5 | Fallback 被真实触发 | `pass_with_drill` | 通过 Case B 的受控遮罩演练验证 `degrade_to_manual_review` 传导路径 |

## 4. 关键说明

### 4.1 Gate 2 只是 provisional

虽然当前与 `agreed.json` 的对照结果是 `16/16` 一致，且第二执行人的完整 Run 2 文档已经归档，但仍存在一个前提：

- `agreed.json` 目前仍是 `provisional_seed_pending_clinician_signoff`

因此 Gate 2 只能记为 `provisional_pass`，不能视为最终通过。

补充规则：

- `confidence = medium` 的 agreed 项，在 Gate 2 中暂按同权计入一致率
- 但必须在 Gate Review 中单独列成：
  - `stable_medium_agreement`
  - 或 `fragile_agreement`

### 4.2 Gate 5 的通过方式

Gate 5 不是靠自然缺失触发，而是通过 Case B 的受控遮罩演练完成：

- 保留 `clinical_flags.has_gi_bleed_signal = true`
- 人为移除 `adverse_events[]`
- GI bleed 分支的 `require_all` 失效
- 按 bundle 的 `on_missing = degrade_to_manual_review` 把 coverage 问题传导到出血相关 checks

这说明 `facts_contract` 的 fallback 不是空定义，而是能落到具体受影响 check 的。

## 5. 当前仍未完成的事项

### 5.1 第二执行人独立运行

当前状态：`complete_but_not_final_closed`

说明：

- 第二执行人的完整 Run 2 文档已纳入仓库：
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/case-a-run-2.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/case-a-run-2.md)
  - [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/case-b-run-2.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/virtual-runs/case-b-run-2.md)
- revision 复跑结果与 provisional golden 一致，当前无新的 blocking divergence
- 如后续再修改 `STROKE-BLEED-02` 的规则边界，则建议只对该 finding 相关路径做一次 targeted re-check，而不是整包重跑

### 5.2 临床专家签核

待完成：

- `golden-cases/case-a/*`
- `golden-cases/case-b/*`

目前这些文件只能当“种子答案”，不能当最终临床真值。

### 5.3 WP-7 已扩展为 Phase 1 双轨执行包

当前状态：`drafted_as_dual_track_pending_execution`

已产出草稿：

- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-ddl-draft.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-ddl-draft.md)
- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-schema-feasibility-note.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-schema-feasibility-note.md)
- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-model-fit-eval-plan.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/phase1-model-fit-eval-plan.md)

待完成：

- Track A：
  - canonical metadata / package substrate / run-level trace 的正式实现
- Track B：
  - `Qwen3.5 27B / 35B / MiniMax 2.5` 的 model-fit evaluation
  - 在 Clinical 自动化 runtime 开工前产出 recommendation memo
- 也就是说，Phase 1 不再只等 DDL / schema 评审，而是按双轨并行推进

## 6. 预审判断

当前 Phase 0 的状态可以表述为：

> 我们已经用同一套 bundle schema、event_graph schema、facts_contract gating、sampling_config 和 evidence_policy，
> 把 2 份真实脑卒中病例手工走完了一轮六层真值流；
> 当前结果与 provisional golden seed 一致，且最新 revision feedback 认为可以启动 Gate Review；
> 最终 Gate Review 仍需等待临床专家签核，而 `STROKE-BLEED-02` 的家属拒绝治疗场景已在 Phase 0 基线中冻结为 `issue`。

## 7. 下一步建议

1. 让临床专家确认 `golden-cases/*/agreed.json`
2. 按双轨启动 Phase 1：
   - Track A：实现 canonical model / package substrate / trace
   - Track B：执行 model-fit evaluation，并在 Clinical runtime 前产出 recommendation memo
3. 如临床专家对 `STROKE-BLEED-02` 的冻结边界提出异议，再单独开一条 targeted review，不回退 Phase 0 主体结论
