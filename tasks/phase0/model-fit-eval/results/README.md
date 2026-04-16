# MFE-1 Results Layout

本目录承接真实模型运行产物，供 `backend/scripts/eval_phase1_model_fit.py` 读取。

## Directory Convention

- `results/qwen3.5-27b/case-a-prediction.json`
- `results/qwen3.5-27b/case-b-prediction.json`
- `results/MiniMax-M2.5/case-a-prediction.json`
- `results/MiniMax-M2.5/case-b-prediction.json`
- `results/raw-doc/qwen3.5-27b/case-a-prediction.json`
- `results/raw-doc/qwen3.5-27b/case-b-prediction.json`
- `results/raw-doc/MiniMax-M2.5/case-a-prediction.json`
- `results/raw-doc/MiniMax-M2.5/case-b-prediction.json`

历史归档结果仍保留：

- `results/qwen3.5-35b-a3b/case-a-prediction.json`
- `results/qwen3.5-35b-a3b/case-b-prediction.json`
- `results/raw-doc/qwen3.5-35b-a3b/case-a-prediction.json`
- `results/raw-doc/qwen3.5-35b-a3b/case-b-prediction.json`

## Required JSON Shape

每个 prediction 文件至少包含：

- `status`（占位文件用 `pending`；真实结果去掉或改成非 pending）
- `patient_facts`
- `event_graph.events`
- `event_graph.episodes`
- `verdicts`
- `hybrid_signal_runs`

推荐直接从 `prediction-template.json` 复制一份，再填真实产物。

## Evaluation Command

```bash
python3 backend/scripts/eval_phase1_model_fit.py tasks/phase0/model-fit-eval/mfe1-eval-manifest.template.json
```

raw-doc 独立评测使用：

```bash
python3 backend/scripts/eval_phase1_model_fit.py tasks/phase0/model-fit-eval/mfe1-eval-manifest.raw-doc.json
```

当某个模型 / case 的 prediction 文件尚未就位时，不要提前运行总评；先把缺失文件补齐。
现在 evaluator 已支持增量执行：缺文件或 `status = pending` 的 case 会被标成 `pending`，不会把整轮评测直接打断。
raw-doc 目录当前活动评测只保留两模型；`qwen3.5-35b-a3b` 的结果目录作为历史归档继续保留。最新活动基准结论以 `results/raw-doc/mfe1-eval-report.json` 为准。
