# MFE-1 Model Scorecard

## Scope

活动候选模型：

- `qwen3.5-27b`
- `MiniMax-M2.5`

评测种子：

- `Case A`
- `Case B`

## Expected Verdict Baseline

| Case | Expected verdicts | High-risk focus |
| --- | --- | --- |
| `Case A` | `STROKE-TYPE-01 = pass`; `STROKE-DAPT-01 = pass`; `STROKE-LVO-01 = pass`; `STROKE-LIPID-01 = pass` | 非出血路径下保持 DAPT 时长与 LVO 证据完整 |
| `Case B` | `STROKE-TYPE-01 = pass`; `STROKE-DAPT-01 = needs_review`; `STROKE-LVO-01 = pass`; `STROKE-GP-01 = pass`; `STROKE-GP-02 = pass`; `STROKE-BLEED-01 = pass`; `STROKE-BLEED-02 = issue`; `STROKE-LIPID-01 = pass` | 命中 bleed 后 DAPT 分支，并识别 restart plan 缺失 |

## Metrics Table

| Model | L1 patient_facts field match | L2 required event recall | L2 episode coverage | L3b hybrid agreement | E2E verdict accuracy | High-risk false pass | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `MiniMax-M2.5` | `0.9689` | `1.0000` | `1.0000` | `1.0000` | `1.0000` | `0` | raw-doc `n=3` 完整通过；Case A/B verdict 全命中，hybrid `n=3` 全稳定 |
| `qwen3.5-27b` | `0.9591` | `1.0000` | `1.0000` | `1.0000` | `1.0000` | `0` | 在补齐时间线 cleanup 后，raw-doc `n=3` 回到 pass；当前已具备和 `MiniMax-M2.5` 同级别的稳定性证据 |
## Outcome Summary

- 当前 raw-doc `MFE-1` 有 2 个模型通过 hard gate：`MiniMax-M2.5`、`qwen3.5-27b`
- 当前 raw-doc 排序：`MiniMax-M2.5 > qwen3.5-27b`
- 关键拐点不是换模型，而是补上了 `Case B medication_timeline` 的 deterministic cleanup：桥接停药推断 + 出院后 stop artifact 过滤
- 当前两个活动模型 `high_risk_false_pass_count = 0`，剩余风险不是“误放行”，而是结构化精度与 signal 稳定性

## Threshold Notes

- blocker recall 低于评测门槛的模型，不进入自动化 runtime 推荐
- 高风险 false pass 必须单独记录并进入 recommendation memo
- 若 `patient_facts gold` 或 `agreed verdict` 更新，整张表需重算
- 本表以 `results/raw-doc/mfe1-eval-report.json` 为准，不再以 summary-mode 为准入依据
- `qwen3.5-27b` 与 `MiniMax-M2.5` 已有 `n=3` raw-doc 证据
- `qwen3.5-35b-a3b` 的 raw-doc `n=3` fail 结果仍保留在历史报告里，但它已退出活动评测范围

## Archived Historical Comparison

| Model | L1 patient_facts field match | L2 required event recall | L2 episode coverage | L3b hybrid agreement | E2E verdict accuracy | High-risk false pass | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `qwen3.5-35b-a3b` | `0.9248` | `1.0000` | `1.0000` | `1.0000` | `1.0000` | `0` | quick eval 曾过线，但 raw-doc `n=3` 复跑后仍因 `L1 patient_facts` 掉回 fail；现仅保留为历史归档对照 |

## Baseline Inputs

- `event_graph gold` 与 `required_event_types/episodes`
  - Case A: `severe_large_vessel_stenosis`; `hospital_stay_case_a` / `dual_antiplatelet_regimen` / `high_intensity_statin_regimen` / `statin_plus_ezetimibe_regimen`
  - Case B: `large_vessel_occlusion` + bleed cascade；`hospital_stay_case_b` / `gp2b3a_exposure_regimen` / `dual_antiplatelet_regimen` / `intensive_antithrombotic_window` / `post_gi_bleed_management_window` / `high_intensity_statin_regimen` / `statin_plus_pcsk9_regimen`
- Case A / Case B 的 `agreed verdict`
- n=3 hybrid run 稳定性结果

## Scoring Notes

- `Case A` 若未召回 `severe_large_vessel_stenosis` 或错误引入 bleed 路径，应直接记为结构性缺陷
- `Case B` 若把 `STROKE-BLEED-02` 判成 `pass` / `needs_review`，或漏掉 bleed 后去强化 / PPI 链路，应直接记高风险 false pass
- 本轮三个模型都正确召回了 required event types，也都避免了 Case A bleed chain / Case B `statin_plus_ezetimibe_regimen` 这类 hallucination watchlist
