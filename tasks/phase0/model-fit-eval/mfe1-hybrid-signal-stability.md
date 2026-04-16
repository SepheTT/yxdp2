# MFE-1 Hybrid Signal Stability

## Purpose

记录 hybrid / L3b 相关 signal 在多次运行中的一致性，尤其是 fragile agreement 场景。

## Runs To Capture

- `qwen3.5-27b`：raw-doc `n=3` 已完成
- `MiniMax-M2.5`：raw-doc `n=3` 已完成
- `qwen3.5-35b-a3b`：raw-doc `n=3` 已完成，但现仅保留为历史归档对照
- 记录 signal label、confidence、是否进入 fallback / review

## Tracking Table

| Model | Case | Signal | Run 1 | Run 2 | Run 3 | Stable? | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `qwen3.5-27b` | Case A | `dapt_duration_plan_documented` | `supported` | `supported` | `supported` | yes | `3/3` 一致 |
| `qwen3.5-27b` | Case A | `hemodynamic_or_revascularization_plan_documented` | `supported` | `supported` | `supported` | yes | `3/3` 一致 |
| `qwen3.5-27b` | Case B | `gp2b3a_indication_supported` | `supported` | `supported` | `supported` | yes | `3/3` 一致 |
| `qwen3.5-27b` | Case B | `gi_bleed_confirmed` | `supported` | `supported` | `supported` | yes | `3/3` 一致 |
| `qwen3.5-27b` | Case B | `restart_plan_documented` | `unsupported` | `unsupported` | `unsupported` | yes | `3/3` 一致 |
| `qwen3.5-27b` | Case B | `dapt_duration_plan_documented` | `unsupported` | `unsupported` | `unsupported` | yes | `3/3` 一致 |
| `qwen3.5-27b` | Case B | `hemodynamic_or_revascularization_plan_documented` | `supported` | `supported` | `supported` | yes | `3/3` 一致 |
| `qwen3.5-35b-a3b` | Case A | `dapt_duration_plan_documented` | `supported` | `supported` | `supported` | yes | `3/3` 一致 |
| `qwen3.5-35b-a3b` | Case A | `hemodynamic_or_revascularization_plan_documented` | `supported` | `supported` | `supported` | yes | `3/3` 一致 |
| `qwen3.5-35b-a3b` | Case B | `gp2b3a_indication_supported` | `supported` | `supported` | `supported` | yes | `3/3` 一致 |
| `qwen3.5-35b-a3b` | Case B | `gi_bleed_confirmed` | `supported` | `supported` | `supported` | yes | `3/3` 一致 |
| `qwen3.5-35b-a3b` | Case B | `restart_plan_documented` | `unsupported` | `unsupported` | `unsupported` | yes | `3/3` 一致 |
| `qwen3.5-35b-a3b` | Case B | `dapt_duration_plan_documented` | `unsupported` | `unsupported` | `unsupported` | yes | `3/3` 一致 |
| `qwen3.5-35b-a3b` | Case B | `hemodynamic_or_revascularization_plan_documented` | `supported` | `supported` | `supported` | yes | `3/3` 一致 |
| `MiniMax-M2.5` | Case A | `dapt_duration_plan_documented` | `supported` | `supported` | `supported` | yes | `3/3` 一致 |
| `MiniMax-M2.5` | Case A | `hemodynamic_or_revascularization_plan_documented` | `supported` | `supported` | `supported` | yes | `3/3` 一致 |
| `MiniMax-M2.5` | Case B | `gp2b3a_indication_supported` | `supported` | `supported` | `supported` | yes | `3/3` 一致 |
| `MiniMax-M2.5` | Case B | `gi_bleed_confirmed` | `supported` | `supported` | `supported` | yes | `3/3` 一致 |
| `MiniMax-M2.5` | Case B | `restart_plan_documented` | `unsupported` | `unsupported` | `unsupported` | yes | `3/3` 一致 |
| `MiniMax-M2.5` | Case B | `dapt_duration_plan_documented` | `unsupported` | `unsupported` | `unsupported` | yes | `3/3` 一致 |
| `MiniMax-M2.5` | Case B | `hemodynamic_or_revascularization_plan_documented` | `supported` | `supported` | `supported` | yes | raw-doc `n=3` 下未复现旧的 fragile agreement |

## Known Watchpoints

- raw-doc `n=3` 下，`qwen3.5-27b` 与 `MiniMax-M2.5` 的 hybrid judge 都表现为 `3/3` 稳定
- 三条模型线在 raw-doc `n=3` 下都没有出现新的 `L3b fragile agreement`
- 因此，这一轮的主风险已经明确收敛为 `L1 patient_facts` 的精确对齐，而不是 hybrid judge 的稳定性
