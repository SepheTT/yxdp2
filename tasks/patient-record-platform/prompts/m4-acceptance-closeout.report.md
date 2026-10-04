已修复两个缺陷、修订候选金标准并完成离线复算，无指标退步。**仍 NOT READY**：s1/s4/s5 召回率为 **91.87%／79.61%／77.92%**。未提交、未调用真实模型。

[报告与复核材料位置](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4close/tasks/patient-record-platform/prompts/m4-acceptance-closeout.report.md)。全套测试未全绿，基线差异和复跑结果已记录。

先向进程提供现有 `SETTINGS_ENCRYPTION_KEY`，不读取 `.env`，再运行：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4close
M4_CLOSEOUT="$HOME/.yxdp2/m4-closeout-20261004"

PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review \
LLM_ENABLED=true LLM_MOCK_MODE=false MODEL_REGISTRY_ENABLED=true \
PYTHONPATH=backend backend/.venv/bin/python \
tasks/patient-record-platform/evaluation/run_m4_real.py \
--execute-real --manifest "$M4_CLOSEOUT/manifest.json" \
--run-dir "$M4_CLOSEOUT/real" --runs 2

backend/.venv/bin/python tasks/patient-record-platform/evaluation/closeout_m4.py \
--run-dir "$M4_CLOSEOUT/real" \
--evaluation-dir "$M4_CLOSEOUT/evaluation" \
--output-dir "$M4_CLOSEOUT/real-score"
```