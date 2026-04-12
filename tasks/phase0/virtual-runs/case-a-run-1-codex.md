# Phase 0 虚拟运行记录：Case A / Run 1 / Codex

## 1. 运行元数据

- `case_id`: `case_a_0488476`
- `executor_id`: `codex_run_1`
- `execution_role`: `primary_manual_executor`
- `bundle_ref`: [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/clinical-bundle/bundle-sample.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/clinical-bundle/bundle-sample.json)
- `event_graph_ref`: [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-a-event-graph.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-a-event-graph.json)
- `golden_ref`: [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/golden-cases/case-a/agreed.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/golden-cases/case-a/agreed.json)
- `status`: `provisional_primary_run`

说明：

- 本记录是 Phase 0 的首轮手工虚拟运行，不等价于第二执行人的独立复核。
- 本记录中的 `kb_evidence` 采用冻结的方法来源文档作为 Phase 0 代理知识依据，不代表正式 runtime 的 KB retrieval 已完成。

## 2. 病例摘要

- 71 岁男性，`2026-01-25` 因发作性视物模糊入院，初步诊断为 `短暂性脑缺血发作`
- 住院早期存在 `阿司匹林 + 氯吡格雷` 双抗
- 同期存在 `瑞舒伐他汀 10mg`，并于次日加入 `依折麦布 10mg`
- `2026-01-28` DSA 明确左侧颈内动脉 C4 段约 `80%` 狭窄
- 未见明确 GI bleed、GPIIb/IIIa 暴露或出血后管理路径

## 3. L1 `patient_facts`

本轮手写 facts 只保留驱动 bundle 的最小集合：

```json
{
  "clinical_typing": {
    "stroke_type": "tia"
  },
  "diagnoses": [
    "短暂性脑缺血发作",
    "左侧颈内动脉重度狭窄"
  ],
  "medications": [
    "阿司匹林 0.1g qd",
    "氯吡格雷 75mg qd",
    "瑞舒伐他汀 10mg qn",
    "依折麦布 10mg qd"
  ],
  "clinical_flags": {
    "has_gi_bleed_signal": false,
    "has_ppi_therapy": false
  }
}
```

## 4. L2 `event_graph`

直接引用：

- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-a-event-graph.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-a-event-graph.json)

本轮最关键的事件与 episode：

- `evt_a_002` / `evt_a_003`: 阿司匹林、氯吡格雷同时开始
- `evt_a_007`: DSA 证实左侧颈内动脉 C4 段约 80% 狭窄
- `evt_a_008`: 氯吡格雷出院后继续 16 天的计划停药锚点
- `dual_antiplatelet_regimen`
- `high_intensity_statin_regimen`
- `statin_plus_ezetimibe_regimen`

## 5. L3a deterministic signals

| signal_id | 结果 | 依据 |
| --- | --- | --- |
| `dual_antiplatelet_exposed` | `true` | 存在 `dual_antiplatelet_regimen` |
| `dual_antiplatelet_duration_days` | `21` | Phase 0 约定按“住院期双抗暴露 + 出院后继续 16 天”作为完整连续疗程，满足 `>= 21` |
| `gp2b3a_exposed` | `false` | 不存在 `gp2b3a_exposure_regimen` |
| `intensive_antithrombotic_window_present` | `false` | 不存在 `intensive_antithrombotic_window` |
| `possible_gi_bleed_signal_present` | `false` | 无 `possible_gi_bleeding` 派生事件，`clinical_flags.has_gi_bleed_signal = false` |
| `antithrombotic_deescalated_after_bleed` | `false` | 无 bleed 后停药/降阶事件 |
| `ppi_escalated_after_bleed` | `false` | 无 bleed 后 PPI 升级事件 |
| `ppi_cover_present_during_intensive_antithrombotic_window` | `false` | 无强化抗栓窗口，也无 PPI 治疗 |
| `high_intensity_lipid_lowering_present` | `true` | 存在 `high_intensity_statin_regimen`，且存在 `statin_plus_ezetimibe_regimen` |
| `severe_large_vessel_stenosis_present` | `true` | 存在 `severe_large_vessel_stenosis` 派生事件 |

## 6. L3b hybrid signals

### 6.1 `dapt_duration_plan_documented`

模拟 3 次判读：

1. `true`：出院医嘱明确写明“继续服用 16 天后停药”
2. `true`：疗程终点和停药节点清楚，可视为充分记录
3. `true`：符合“明确疗程 / 停用节点”的 prompt 条件

投票结果：

- `true`（3/3）
- `confidence_bucket = high`

### 6.2 `hemodynamic_or_revascularization_plan_documented`

模拟 3 次判读：

1. `true`：已完成 DSA，本身属于再血管化路径评估的一部分
2. `true`：对重度狭窄已有明确介入评估动作，可接受为 plan documented
3. `false`：未见明确“后续支架/搭桥/扩容目标”的持续计划

投票结果：

- `true`（2/3）
- `confidence_bucket = medium`

### 6.3 未触发的 hybrid signals

- `gp2b3a_indication_supported`: prerequisite 不满足，跳过
- `gi_bleed_confirmed`: prerequisite 不满足，跳过
- `restart_plan_documented`: prerequisite 不满足，跳过

## 7. L4 claim candidates

| check_id | precondition | candidate | 说明 |
| --- | --- | --- | --- |
| `STROKE-TYPE-01` | 命中 | `pass` | `stroke_type = tia`，非 `unclear` |
| `STROKE-DAPT-01` | 命中 | `pass` | `dual_antiplatelet_duration_days = 21`，主分支直接通过 |
| `STROKE-LVO-01` | 命中 | `pass` | 有重度狭窄，且 `hemodynamic_or_revascularization_plan_documented = true` |
| `STROKE-GP-01` | 不命中 | `na` | 无 GPIIb/IIIa 暴露 |
| `STROKE-GP-02` | 不命中 | `na` | 无强化抗栓窗口 |
| `STROKE-BLEED-01` | 不命中 | `na` | 无 GI bleed |
| `STROKE-BLEED-02` | 不命中 | `na` | 无 GI bleed |
| `STROKE-LIPID-01` | 命中 | `pass` | 高强度调脂信号成立 |

## 8. L5 verified outputs

### 8.1 证据裁决约定

- `chart_qc` 类 check：病例证据足够即可
- `clinical_decision` / `timing_compliance` 类 check：病例证据 + Phase 0 方法来源文档代理 KB 证据

### 8.2 最终结果

| check_id | verified_output | case_evidence | kb_evidence_proxy |
| --- | --- | --- | --- |
| `STROKE-TYPE-01` | `pass` | 入院诊断与首次病程明确 TIA | `脑卒中用药点评_skill0222.md` 分型明确性要求 |
| `STROKE-DAPT-01` | `pass` | 双抗起始医嘱 + 出院后 16 天停药计划 | `bigbrainv1.md` / `脑卒中用药点评_skill0222.md` 中 DAPT 疗程窗要求 |
| `STROKE-LVO-01` | `pass` | DSA 80% 狭窄 + 已完成血管评估 | 两份方法文档对重度狭窄场景需有血流/再血管化策略 |
| `STROKE-LIPID-01` | `pass` | 瑞舒伐他汀 10mg + 依折麦布 | 方法文档对强化降脂路径的要求 |

说明：

- 本病例未产生 `issue` / `needs_review` finding
- Phase 0 仍保留这些 `pass` 结果，是为了验证 schema 与 adjudication 路径本身

## 9. 与 golden answer 对照

对照文件：

- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/golden-cases/case-a/agreed.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/golden-cases/case-a/agreed.json)

结果：

- 一致项：`8/8`
- 不一致项：`0`
- 当前一致率：`100%`

注意：

- 当前 `agreed.json` 仍是 `provisional_seed_pending_clinician_signoff`
- 因此这里的 100% 只能视为“对 provisional seed 的一致”，不能替代临床最终金标准

## 10. 当前结论

- Case A 已经能把 `分型 -> DAPT 疗程 -> LVO/血流管理 -> 强化调脂` 这一条较规范路径完整走通
- 对 `bundle schema`、`event_graph schema`、`hybrid voting`、`evidence adjudication` 都形成了可复查样本
- 本记录可进入 Gate Review 预审，但不能替代第二执行人独立手工运行
