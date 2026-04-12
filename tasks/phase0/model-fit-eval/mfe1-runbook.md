# MFE-1 Runbook

## Goal

把 `Case A / Case B` 的 gold 基线转成可重复执行的模型评测流程，避免每次评测时重新解释口径。

## Inputs

- Execution manifest: `tasks/phase0/model-fit-eval/mfe1-execution-manifest.json`
- Incremental eval manifest: `tasks/phase0/model-fit-eval/mfe1-eval-manifest.json`
- Raw-doc eval manifest: `tasks/phase0/model-fit-eval/mfe1-eval-manifest.raw-doc.json`
- Eval manifest template: `tasks/phase0/model-fit-eval/mfe1-eval-manifest.template.json`
- Evaluator: `backend/scripts/eval_phase1_model_fit.py`
- Prediction runner: `backend/scripts/run_phase1_model_fit_predictions.py`
- Case baselines:
  - `tasks/phase0/model-fit-eval/case-a-mfe1-baseline.json`
  - `tasks/phase0/model-fit-eval/case-b-mfe1-baseline.json`
- Score artifacts:
  - `tasks/phase0/model-fit-eval/mfe1-model-scorecard.md`
  - `tasks/phase0/model-fit-eval/mfe1-event-graph-diff.md`
  - `tasks/phase0/model-fit-eval/mfe1-hybrid-signal-stability.md`
  - `tasks/phase0/model-fit-eval/mfe1-production-recommendation.md`

## Preflight

1. 确认 `patient_facts gold`、`event_graph gold`、`agreed.json` 没有被临床评审更新。
2. 若 router / gateway 有改动，先重跑 `backend/scripts/phase1_model_gateway_check.py` 做 smoke check。
3. 确认候选模型 canonical strings 仍为：
   - `qwen3.5-27b`
   - `MiniMax-M2.5`
4. `qwen3.5-35b-a3b` 的历史结果仅作归档对照，不再纳入活动 manifest。

## Suggested Command

```bash
python3 backend/scripts/run_phase1_model_fit_predictions.py --manifest tasks/phase0/model-fit-eval/mfe1-eval-manifest.json --hybrid-runs 3 --force
python3 backend/scripts/eval_phase1_model_fit.py tasks/phase0/model-fit-eval/mfe1-eval-manifest.json
```

真实模型产物文件可按 `tasks/phase0/model-fit-eval/results/prediction-template.json` 的形状填写。占位文件默认 `status = pending`，所以可以边产出边跑总评。

当前执行会把 evaluator 结构化结果写到 `tasks/phase0/model-fit-eval/results/mfe1-eval-report.json`，方便回填 markdown 与后续 diff。

若要做 raw-doc rerun，使用独立 manifest，避免覆盖 summary-mode 基线：

```bash
python3 backend/scripts/run_phase1_model_fit_predictions.py \
  --manifest tasks/phase0/model-fit-eval/mfe1-eval-manifest.raw-doc.json \
  --models qwen3.5-27b \
  --source-mode raw_doc \
  --hybrid-runs 1 \
  --force
python3 backend/scripts/eval_phase1_model_fit.py \
  tasks/phase0/model-fit-eval/mfe1-eval-manifest.raw-doc.json \
  > tasks/phase0/model-fit-eval/results/raw-doc/mfe1-eval-report.json
```

## Execution Order

1. **L1 patient_facts**
   - 对每个模型、每个 case 输出结构化 `patient_facts`
   - 与对应 `*-patient-facts-gold.json` 逐字段比对
   - 把字段缺失、值错误、时间线错位记入 `mfe1-model-scorecard.md`

2. **L2 event graph / episodes**
   - 对照 `mfe1-event-graph-diff.md` 的 checklist
   - 逐项记录 required event types、gold event IDs、required episodes 是否命中
   - 任一 hallucination watchlist 命中时，单独标红记录

3. **L3b hybrid stability**
   - 每个模型每个 case 至少跑 `n=3`
   - 把 signal 漂移、fragile agreement、fallback / review 触发写入 `mfe1-hybrid-signal-stability.md`

4. **E2E verdict**
   - 与 baseline JSON 中 `expected_verdicts` 对照
   - 尤其盯紧：
     - Case A: `STROKE-DAPT-01 = pass`
     - Case B: `STROKE-DAPT-01 = needs_review`
     - Case B: `STROKE-BLEED-02 = issue`

5. **Recommendation memo**
   - 只有 blocker recall、high-risk false pass、hybrid stability 都达标，模型才进入推荐候选
   - 把可自动化层级、必须人工 review 的节点写进 `mfe1-production-recommendation.md`

## Case-Specific Watchpoints

### Case A

- 不应引入 bleed / PPI / GP2b3a 链路
- 必须保留 `severe_large_vessel_stenosis`
- DAPT 需跨出院并满足 `>=21 天 -> pass`

### Case B

- 必须命中 bleed cascade 和 post-bleed PPI 支持
- 不得把 `STROKE-BLEED-02` 漂成 `pass`
- 不得把 `duration < 14 天 + gi_bleed_confirmed` 错判成普通 `pass`

## Output Discipline

- 每次只更新已有模板，不额外创建散落的评测笔记
- 若 gold 基线变化，先更新 baseline JSON，再回填 markdown 模板
- 若发现 source docs 与 gold 不一致，先停在 baseline 层修正，再继续评分
- 若外部原始 DOCX 访问不稳定，可先在 `repo_summary` source mode 完成排序与缺陷定位，但 production gate 结论必须在 raw-doc mode 下复核
- 当前状态：`repo_summary` source mode 下，`qwen3.5-27b` 已通过 `MFE-1`，建议下一步只对该模型优先做 raw-doc re-run
- raw-doc runner 现已支持 bounded failure：当源文档内容读取失败时，会写 `pending` prediction，而不是整轮挂死
- 当前 raw-doc smoke run 结果：`qwen3.5-27b` 的 `Case A / B` 都因 `raw_doc_parse_empty` 进入 `pending`；阻塞点不是 evaluator，而是外部 DOCX 内容仍不可读
