# MFE-1 Patient Facts Gold Index

## Purpose

把 `Case A / Case B` 的 `patient_facts gold` 从 run 文档中的最小示例，补成可逐字段对照的评测基线。

## Inputs

- Plan: `tasks/phase0/phase1-model-fit-eval-plan.md`
- Gate review: `tasks/phase0/phase0-gate-review.md`
- Case A run: `tasks/phase0/virtual-runs/case-a-run-2.md`
- Case B run: `tasks/phase0/virtual-runs/case-b-run-2.md`
- Case A event graph: `tasks/phase0/event-graphs/case-a-event-graph.json`
- Case B event graph: `tasks/phase0/event-graphs/case-b-event-graph.json`

## Artifacts

- `case-a-patient-facts-gold.json`
  - Stroke typing: `tia`
  - Key nuance: 非出血路径；`restart_strategy` 保持 `null`
  - Gating-critical fields: DAPT start, clopidogrel planned stop, DSA narrowing, no GI bleed / no PPI
  - Expected verdict anchor: `STROKE-TYPE-01 = pass`, `STROKE-DAPT-01 = pass`, `STROKE-LVO-01 = pass`, `STROKE-LIPID-01 = pass`
- `case-b-patient-facts-gold.json`
  - Stroke typing: `ischemic`
  - Key nuance: GI bleed signal + PPI therapy 并存；家属拒绝治疗后未形成 restart plan
  - Gating-critical fields: DAPT interruption / restart, tirofiban window, PPI sequence, occult blood positive
  - Expected verdict anchor: `STROKE-DAPT-01 = needs_review`, `STROKE-BLEED-01 = pass`, `STROKE-BLEED-02 = issue`

## Coverage Checklist

- 患者标识、临床分型、诊断
- 用药清单与关键时间线
- 关键 procedure / imaging 线索
- `clinical_flags`
- `adverse_events` 与 `labs`
- `followup_plan` 中 restart / timing 的显式缺失

## Next Fill Items

- 把对应 `required_event_types` / `required_episodes` 清单同步到 `mfe1-event-graph-diff.md`
- 把 `agreed verdict` 与高风险 blocker 指标同步到 `mfe1-model-scorecard.md`
- 若临床专家更新 `agreed.json`，需重新核对这两份 gold 的约束是否变化
