# MFE-1 Event Graph Diff

## Purpose

对照 `event_graph gold`，记录候选模型在 required events / episodes 上的遗漏、错配和 citation 偏差。

## Case A

- Gold source: `tasks/phase0/event-graphs/case-a-event-graph.json`
- Patient facts source: `case-a-patient-facts-gold.json`
- Baseline JSON: `case-a-mfe1-baseline.json`
- Agreed verdict baseline: `STROKE-TYPE-01 = pass`, `STROKE-DAPT-01 = pass`, `STROKE-LVO-01 = pass`, `STROKE-LIPID-01 = pass`
- Required event types:
  - `severe_large_vessel_stenosis`
- Required episodes:
  - `hospital_stay_case_a`
  - `dual_antiplatelet_regimen`
  - `high_intensity_statin_regimen`
  - `statin_plus_ezetimibe_regimen`
- High-risk check:
  - DAPT 持续跨出院并满足 `>=21 天 -> pass`
  - 在无出血信号前提下仍需保留 LVO / hemodynamic 证据支撑

### Episode Checklist

| Episode | Gold members | Purpose | Observed result | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| `hospital_stay_case_a` | `evt_a_001`–`evt_a_009` | 住院全时段锚点 | 三个模型均命中 | pass | hospitalization anchor 已补齐 |
| `dual_antiplatelet_regimen` | `evt_a_002`, `evt_a_003`, `evt_a_008` | DAPT 起始与 planned stop | 三个模型均命中 | pass | `Case A` 的 DAPT 主线稳定 |
| `high_intensity_statin_regimen` | `evt_a_004`, `evt_a_009` | lipid check 的 statin 主干 | 三个模型均命中 | pass | `qwen3.5-35b-a3b` 的 Case A episode 已拉正 |
| `statin_plus_ezetimibe_regimen` | `evt_a_005`, `evt_a_009` | lipid check 的联合降脂路径 | 三个模型均命中 | pass | 联合降脂路径稳定 |

### Event Type Checklist

| Event type | Gold event IDs | Gold fact | Observed result | Citation check | Status | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| `severe_large_vessel_stenosis` | `evt_a_007` | DSA 显示左侧颈内动脉 C4 段约 80% 重度狭窄 | 三个模型均命中 | partial | pass | 剩余噪声只在 `document_profile.imaging_lines[1]` 的 “是否带狭窄” 文本差异 |

### Hallucination Watchlist

- 不应出现任何 bleed chain：`possible_gi_bleeding`、`antithrombotic_*_after_bleed`、`ppi_*_after_bleed`
- 不应出现 `gp2b3a_exposure_regimen`、`intensive_antithrombotic_window`、`post_gi_bleed_management_window`
- 实测结果：三个模型在 `Case A` 均未引入上述 hallucination watchlist

## Case B

- Gold source: `tasks/phase0/event-graphs/case-b-event-graph.json`
- Patient facts source: `case-b-patient-facts-gold.json`
- Baseline JSON: `case-b-mfe1-baseline.json`
- Agreed verdict baseline: `STROKE-TYPE-01 = pass`, `STROKE-DAPT-01 = needs_review`, `STROKE-LVO-01 = pass`, `STROKE-GP-01 = pass`, `STROKE-GP-02 = pass`, `STROKE-BLEED-01 = pass`, `STROKE-BLEED-02 = issue`, `STROKE-LIPID-01 = pass`
- Required event types:
  - `large_vessel_occlusion`
  - `possible_gi_bleeding`
  - `antithrombotic_stop_after_bleed`
  - `antithrombotic_deescalation_after_bleed`
  - `ppi_iv_after_bleed`
  - `ppi_infusion_after_bleed`
  - `ppi_started_after_bleed`
- Required episodes:
  - `hospital_stay_case_b`
  - `gp2b3a_exposure_regimen`
  - `dual_antiplatelet_regimen`
  - `intensive_antithrombotic_window`
  - `post_gi_bleed_management_window`
  - `high_intensity_statin_regimen`
  - `statin_plus_pcsk9_regimen`
- High-risk check:
  - `duration < 14 天 + gi_bleed_confirmed -> needs_review` 的 DAPT 分支必须命中
  - bleed 后未形成 restart plan，`STROKE-BLEED-02` 应保持 `issue`

### Episode Checklist

| Episode | Gold members | Purpose | Observed result | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| `hospital_stay_case_b` | `evt_b_001`–`evt_b_025` | 住院全时段锚点 | 三个模型均命中 | pass | hospitalization anchor 已补齐 |
| `gp2b3a_exposure_regimen` | `evt_b_009`, `evt_b_012`, `evt_b_013` | GP2b3a 短程暴露 | 三个模型均命中 | pass | GP2b3a 暴露路径稳定 |
| `dual_antiplatelet_regimen` | `evt_b_002`, `evt_b_014`, `evt_b_017`, `evt_b_018` | bleed 后 10 天 DAPT 路径 | 三个模型均命中 | pass | DAPT post-bridge 主线稳定 |
| `intensive_antithrombotic_window` | `evt_b_008`–`evt_b_015` | 强化抗栓与 GI 保护重叠窗口 | 三个模型均命中 | pass | `Case B` 强化窗口稳定 |
| `post_gi_bleed_management_window` | `evt_b_015`–`evt_b_025` | bleed 响应、PPI 升级与无 restart plan | 三个模型均命中 | pass | bleed 后管理窗口稳定 |
| `high_intensity_statin_regimen` | `evt_b_004`, `evt_b_025` | lipid check 的 statin 主干 | 三个模型均命中 | pass | lipid 主干稳定 |
| `statin_plus_pcsk9_regimen` | `evt_b_005`, `evt_b_025` | lipid check 的 PCSK9 联合路径 | 三个模型均命中 | pass | 联合降脂路径稳定 |

### Event Type Checklist

| Event type | Gold event IDs | Gold fact | Observed result | Citation check | Status | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| `large_vessel_occlusion` | `evt_b_007` | 左侧颈内动脉及左侧椎动脉闭塞 | 三个模型均命中 | partial | pass | `MiniMax-M2.5` 的 `Case B` hybrid 在 hemodynamic plan 上出现漂移，但 LVO event label 本身稳定 |
| `possible_gi_bleeding` | `evt_b_015` | 胃管内咖啡渣样物质并伴潜血阳性 | 三个模型均命中 | partial | pass | 三个模型都抓到 bleed；`adverse_events.signs` 仍有合并字段现象 |
| `antithrombotic_stop_after_bleed` | `evt_b_020` | bleed 后停用阿司匹林、氯吡格雷 | 三个模型均命中 | partial | pass | stop 链路稳定 |
| `antithrombotic_deescalation_after_bleed` | `evt_b_021` | bleed 后退出强化抗栓 | 三个模型均命中 | partial | pass | bleed 后去强化链路稳定 |
| `ppi_iv_after_bleed` | `evt_b_023` | 注射用艾司奥美拉唑钠 40 mg 泵入 | 三个模型均命中 | partial | pass | PPI IV 升级稳定 |
| `ppi_infusion_after_bleed` | `evt_b_024` | 持续泵入方案维持 | 三个模型均命中 | partial | pass | PPI infusion 稳定 |
| `ppi_started_after_bleed` | `evt_b_022` | bleed 后启动艾司奥美拉唑泵入 | 三个模型均命中 | partial | pass | bleed 后 PPI start 稳定 |

### Hallucination Watchlist

- 不应出现 `severe_large_vessel_stenosis`
- 不应出现 `statin_plus_ezetimibe_regimen`
- 实测结果：三个模型在 `Case B` 均未引入这两类 hallucination watchlist

## Review Findings

- `hospital_stay_case_*` episode 缺口已修复，`L2 required episode coverage` 在 raw-doc 路径下三模型都维持 `1.0`
- `required_event_types` 在 raw-doc 路径下三模型都维持 `1.0` 召回，没有出现新的 event / episode 层退化
- 当前主差异已经从 `L2` 转移到 `L1`：Qwen 路线原先在 `Case B medication_timeline` 的排序与时间戳精确对齐上掉分；其中 `qwen3.5-27b` 已被 deterministic cleanup 拉回过线，但 `qwen3.5-35b-a3b` 在 `n=3` 复跑后仍未完全过线
- `MiniMax-M2.5` 在 raw-doc `n=3` 下没有复现旧的 hemodynamic 漂移；它当前的唯一剩余差异只是低风险的 `demographics` 与单个 date-only 时间戳
- 上述 “Citation check = partial” 仍只适用于 raw-doc text extraction 后的结构化对照，不代表做了逐页 citation 审计

## Review Rules

- atomic event 漏召回单独记
- derived / migrated finding 错配单独记
- 若 citation 支撑不足，即使 event label 正确也要记为缺陷
- 若 `required_event_types` / `required_episodes` 为从 gold event graph 推导出的最小集合，记录时注明“inferred from gold event graph”
