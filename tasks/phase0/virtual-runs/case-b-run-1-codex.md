# Phase 0 虚拟运行记录：Case B / Run 1 / Codex

## 1. 运行元数据

- `case_id`: `case_b_0447210`
- `executor_id`: `codex_run_1`
- `execution_role`: `primary_manual_executor`
- `bundle_ref`: [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/clinical-bundle/bundle-sample.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/clinical-bundle/bundle-sample.json)
- `event_graph_ref`: [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-b-event-graph.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-b-event-graph.json)
- `golden_ref`: [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/golden-cases/case-b/agreed.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/golden-cases/case-b/agreed.json)
- `status`: `provisional_primary_run`

说明：

- 本记录是 Case B 的首轮手工虚拟运行，不等价于第二执行人独立复核。
- 本记录中的 `kb_evidence` 采用冻结的方法来源文档作为 Phase 0 代理知识依据。

## 2. 病例摘要

- 急性缺血性脑卒中，入院即提示左侧颈内动脉闭塞
- 入院早期有 DAPT，随后短期停氯吡格雷并改为 `替罗非班` 强化抗栓
- `2024-11-21` 停替罗非班并重新加用波立维
- `2024-12-01` 出现咖啡渣样胃液 / 潜血阳性，病程判断消化道出血
- 同时停用阿司匹林、氯吡格雷并给予 `艾司奥美拉唑泵入`
- 出院前未见清晰的抗栓再启动计划

## 3. L1 `patient_facts`

本轮手写 facts 只保留驱动 bundle 的最小集合：

```json
{
  "clinical_typing": {
    "stroke_type": "ischemic"
  },
  "diagnoses": [
    "颈内动脉狭窄脑梗死（急性期）",
    "左侧颈内动脉闭塞"
  ],
  "medications": [
    "阿司匹林 0.1g qd",
    "氯吡格雷 75mg qd",
    "替罗非班 100ml 泵入",
    "瑞舒伐他汀 10mg qd",
    "依洛尤单抗 140mg 皮下注射",
    "兰索拉唑静滴",
    "艾司奥美拉唑 40mg 泵入"
  ],
  "clinical_flags": {
    "has_gi_bleed_signal": true,
    "has_ppi_therapy": true
  }
}
```

## 4. L2 `event_graph`

直接引用：

- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-b-event-graph.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/event-graphs/case-b-event-graph.json)

本轮最关键的事件与 episode：

- `evt_b_009` / `evt_b_012` / `evt_b_013`: 替罗非班开始、持续/加强、停用
- `evt_b_014` 至 `evt_b_018`: 出血前主 DAPT 窗口
- `evt_b_015`: `possible_gi_bleeding`
- `evt_b_020` / `evt_b_021`: 出血后停药与抗栓降阶
- `evt_b_022` / `evt_b_023` / `evt_b_024`: GI bleed 后 PPI 启动 / 静脉 / 泵入
- `intensive_antithrombotic_window`
- `post_gi_bleed_management_window`

## 5. L3a deterministic signals

| signal_id | 结果 | 依据 |
| --- | --- | --- |
| `dual_antiplatelet_exposed` | `true` | 存在 `dual_antiplatelet_regimen` |
| `dual_antiplatelet_duration_days` | `10` | canonical DAPT 主窗口为 `2024-11-21 10:28` 至 `2024-12-01 19:20`，按完整暴露日记为 10 天；即使按更宽松日历天计数也 `< 14` |
| `gp2b3a_exposed` | `true` | 存在 `gp2b3a_exposure_regimen` |
| `intensive_antithrombotic_window_present` | `true` | 存在 `intensive_antithrombotic_window` |
| `possible_gi_bleed_signal_present` | `true` | 存在 `possible_gi_bleeding` 派生事件，且 `clinical_flags.has_gi_bleed_signal = true` |
| `antithrombotic_deescalated_after_bleed` | `true` | 存在 `antithrombotic_stop_after_bleed` / `antithrombotic_deescalation_after_bleed` |
| `ppi_escalated_after_bleed` | `true` | 存在 `ppi_started_after_bleed`、`ppi_iv_after_bleed`、`ppi_infusion_after_bleed` |
| `ppi_cover_present_during_intensive_antithrombotic_window` | `true` | 早期 `兰索拉唑静滴` 与强化抗栓窗口重叠 |
| `high_intensity_lipid_lowering_present` | `true` | 存在 `high_intensity_statin_regimen`，且存在 `statin_plus_pcsk9_regimen` |
| `severe_large_vessel_stenosis_present` | `true` | 存在 `large_vessel_occlusion` 派生事件 |

## 6. L3b hybrid signals

### 6.1 `gp2b3a_indication_supported`

模拟 3 次判读：

1. `true`：病程明确写“脑血供差”“加强抗血小板聚集治疗”
2. `true`：入院早期造影/闭塞背景下可接受为桥接或高缺血风险指征
3. `false`：文书未明确写“桥接到何时”或术后标准化适应证

投票结果：

- `true`（2/3）
- `confidence_bucket = medium`

### 6.2 `gi_bleed_confirmed`

模拟 3 次判读：

1. `true`：咖啡渣样胃液 + 潜血阳性 + 停抗栓
2. `true`：GI bleed 证据链完整，且伴随 PPI 泵入处理
3. `true`：满足 prompt 中的强证据条件

投票结果：

- `true`（3/3）
- `confidence_bucket = high`

### 6.3 `restart_plan_documented`

模拟 3 次判读：

1. `false`：只见停药和 PPI 处理，没有恢复门槛
2. `false`：没有“先单抗后双抗”或时间窗方案
3. `false`：出院前未见再启动计划

投票结果：

- `false`（3/3）
- `confidence_bucket = high`

### 6.4 `dapt_duration_plan_documented`

模拟 3 次判读：

1. `false`：只看到 DAPT 开始，没有疗程节点
2. `false`：替罗非班停用后再启波立维，但未记录 DAPT 维持计划
3. `false`：缺少停药或转单抗的明确计划

投票结果：

- `false`（3/3）
- `confidence_bucket = high`

### 6.5 `hemodynamic_or_revascularization_plan_documented`

模拟 3 次判读：

1. `true`：已有全脑血管造影路径
2. `true`：病程明确写到“补液、扩容，避免血压过低”
3. `false`：缺少更长期的再血管化后续方案

投票结果：

- `true`（2/3）
- `confidence_bucket = medium`

## 7. L4 claim candidates

| check_id | precondition | candidate | 说明 |
| --- | --- | --- | --- |
| `STROKE-TYPE-01` | 命中 | `pass` | 缺血性卒中分型明确 |
| `STROKE-DAPT-01` | 命中 | `needs_review` | `dual_antiplatelet_duration_days = 10`，低于标准疗程，但该短疗程与后续 GI bleed 停药直接相连 |
| `STROKE-LVO-01` | 命中 | `pass` | 大血管闭塞背景下已有造影 / 血流动力学管理记录 |
| `STROKE-GP-01` | 命中 | `pass` | `gp2b3a_indication_supported = true` |
| `STROKE-GP-02` | 命中 | `pass` | 强化抗栓窗口内存在 PPI 覆盖 |
| `STROKE-BLEED-01` | 命中 | `pass` | bleed 后抗栓降阶且 PPI 升级均成立 |
| `STROKE-BLEED-02` | 命中 | `issue` | bleed 后未记录再启动计划 |
| `STROKE-LIPID-01` | 命中 | `pass` | 强化降脂路径成立 |

## 8. L5 verified outputs

### 8.1 证据裁决约定

- `chart_qc` 类 check：病例证据足够即可
- `clinical_decision` / `timing_compliance` 类 check：病例证据 + Phase 0 方法来源文档代理 KB 证据

### 8.2 最终结果

| check_id | verified_output | case_evidence | kb_evidence_proxy |
| --- | --- | --- | --- |
| `STROKE-TYPE-01` | `pass` | 入院记录明确缺血性卒中 / 左侧颈内动脉闭塞 | 方法文档要求先明确分型 |
| `STROKE-DAPT-01` | `needs_review` | canonical DAPT 主窗口仅 10 天，且于 GI bleed 后中断 | 方法文档既要求关注疗程窗，也要求考虑出血导致的非计划中断 |
| `STROKE-LVO-01` | `pass` | 造影 + 闭塞证据 + 扩容/避免低灌注记录 | 方法文档对大血管病变需有血流/再血管化策略 |
| `STROKE-GP-01` | `pass` | 替罗非班强化抗栓记录 + 高缺血风险语义 | 方法文档对桥接/强化抗栓需有指征说明 |
| `STROKE-GP-02` | `pass` | 强化抗栓窗口内已有 PPI 覆盖 | 病例内路径足够，`chart_qc` 裁决 |
| `STROKE-BLEED-01` | `pass` | GI bleed 后停阿司匹林/氯吡格雷 + PPI 泵入 | 病例内管理路径足够，`chart_qc` 裁决 |
| `STROKE-BLEED-02` | `issue` | GI bleed 后未见 restart plan | 方法文档要求出血后恢复策略应被记录 |
| `STROKE-LIPID-01` | `pass` | 瑞舒伐他汀 10mg + 依洛尤单抗 | 方法文档对强化降脂路径的要求 |

## 9. 与 golden answer 对照

对照文件：

- [/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/golden-cases/case-b/agreed.json](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/phase0/golden-cases/case-b/agreed.json)

结果：

- 一致项：`8/8`
- 不一致项：`0`
- 当前一致率：`100%`

注意：

- 当前 `agreed.json` 仍是 `provisional_seed_pending_clinician_signoff`
- 其中 `STROKE-DAPT-01` 与 `STROKE-BLEED-02` 仍是最需要临床复核的边界项

## 10. facts_contract gating 演练（受控遮罩场景）

为了验证 Gate 5，本轮额外做一个受控遮罩演练：

- 变体：保留 `clinical_flags.has_gi_bleed_signal = true`，但人为移除 `adverse_events[]`
- 触发规则：GI bleed 条件分支的 `require_all` 不再满足
- 预期 fallback：`degrade_to_manual_review`

对受影响 check 的预期：

- `STROKE-BLEED-01`：不能继续以完整 bleed 管理链裁决，应降为 `needs_manual_review` 或 `insufficient`
- `STROKE-BLEED-02`：同样进入 `needs_manual_review` 或 `insufficient`

说明：

- 这不是新的真实病例结论，而是 Phase 0 用来验证 `facts_contract` fallback 能否把 coverage 问题正确传导到受影响 check
- Gate Review 中只把它当作 gating drill，不当作 golden answer 主对照集的一部分

## 11. 当前结论

- Case B 已经能把 `GPIIb/IIIa -> 强化抗栓窗口 -> GI bleed -> 停药/PPI -> restart plan 缺失` 这一条复杂路径完整走通
- 主路径对 provisional golden seed 当前完全一致
- 同时还能提供一个受控 gating drill，用来证明 `facts_contract` 的 fallback 不只是纸面定义
