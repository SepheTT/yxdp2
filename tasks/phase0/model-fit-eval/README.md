# Phase 1 Model-Fit Eval Artifacts

本目录用于承接 `phase1-model-fit-eval-plan.md` 中 `MFE-1` 及后续评测产物。

当前已落地：

- `case-a-patient-facts-gold.json` - Case A 的逐字段 `patient_facts gold`
- `case-b-patient-facts-gold.json` - Case B 的逐字段 `patient_facts gold`
- `case-a-mfe1-baseline.json` - Case A 的机读 baseline：event requirements + agreed verdict
- `case-b-mfe1-baseline.json` - Case B 的机读 baseline：event requirements + agreed verdict
- `mfe1-execution-manifest.json` - MFE-1 的模型、case、metrics 与产物清单
- `mfe1-eval-manifest.template.json` - 真实模型输出接 evaluator 的 repo-native 模板
- `mfe1-eval-manifest.json` - 当前可直接运行的增量 manifest
- `mfe1-eval-manifest.raw-doc.json` - raw-doc source mode 的独立 manifest（不覆盖 summary-mode 结果）
- `mfe1-runbook.md` - MFE-1 的执行顺序、watchpoints 与输出约束
- `backend/scripts/eval_phase1_model_fit.py` - MFE-1 评分脚本骨架，读取 manifest 并输出结构化报告
- `backend/scripts/run_phase1_model_fit_predictions.py` - 真实 case 文档 → prediction JSON 的生成脚本
- `mfe1-patient-facts-index.md` - gold 来源、覆盖约束与后续核对点
- `mfe1-model-scorecard.md` - 模型打分总表（已回填本轮结果）
- `mfe1-event-graph-diff.md` - event graph 差异评审（已回填本轮结果）
- `mfe1-hybrid-signal-stability.md` - hybrid signal 稳定性记录（已回填本轮结果）
- `mfe1-production-recommendation.md` - 生产推荐 memo（已回填本轮结果）
- `results/prediction-template.json` - 单个模型 / case 产物的 JSON 形状模板
- `results/<model>/case-*-prediction.json` - 本轮真实 prediction 结果
- `results/mfe1-eval-report.json` - 本轮 evaluator 的结构化总报告
- `results/raw-doc/<model>/case-*-prediction.json` - raw-doc smoke / formal rerun 的独立结果目录
- `results/raw-doc/mfe1-eval-report.json` - raw-doc manifest 的当前结构化报告

建议使用顺序：

1. 先核对两个 `patient_facts gold` 与 virtual run / gate review 是否一致。
2. 再用两个 `*-mfe1-baseline.json` 把对应 `event_graph gold`、`required_event_types/episodes` 与 `agreed verdict` 串到 scorecard 与 diff 文档。
3. 按 `mfe1-execution-manifest.json` 与 `mfe1-runbook.md` 执行模型评测。
4. 最后基于 `MFE-1` 实测结果填写 recommendation memo。

## Current Execution Note

- 当前 runner 已支持两种 source mode：
  - `repo_summary`：从 `virtual-runs/case-*-run-2.md` 的病例摘要段和 `golden-cases/*/source-note.md` 生成 prediction
  - `raw_doc`：直接读取仓库内 `tasks/phase0/raw-doc-inputs/` 的 `.docx` 副本
- raw-doc 路径现已读通，并完成首轮正式评测：
  - `MiniMax-M2.5`：raw-doc `n=3` 通过 `MFE-1`
  - `qwen3.5-27b`：在补齐时间线 cleanup 后，raw-doc `n=3` 通过 `MFE-1`
  - `qwen3.5-35b-a3b`：历史 exploratory 对照已完成，raw-doc `n=3` 未稳定过线，现已退出活动评测范围
- 当前 raw-doc 结构化总报告以 `results/raw-doc/mfe1-eval-report.json` 为准；它已经优先于旧的 summary-mode 排序结论
- 因此，当前最可信的 production recommendation 是：
  - 默认推荐：`MiniMax-M2.5`
  - 已完成 `n=3` 验证的备选：`qwen3.5-27b`
  - `qwen3.5-35b-a3b` 的结果仅作为历史归档保留，不再继续测试
