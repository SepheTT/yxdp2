已仅修改 [run_trial.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-phase3/tasks/patient-record-platform/evaluation/skill-trial/run_trial.py)：精简输入、按 `fact_refs` 回填原文和页码、校验台账漏项/多项/重复项、限定两次 thinking-off 调用，并生成 v1 对照报告。

已执行 `prepare`，未调用模型、未提交，v1 保持不变。最终输入包含 **9 条医嘱、0 条出院带药、96 项患者事实**。离线实测 **18,982 tokens**（包含公开 Qwen3 ChatML 模板），低于 30k；院内模型别名的实际网关 token 数待 `run` 确认。

本次使用纯词法检索，未调用 embedding：

| 搜索查询 | 命中文档 |
|---|---|
| 左颌下淋巴结切除活检术 注射用头孢噻肟钠 围手术期 抗菌药物 预防 给药时机 疗程 抗菌药物临床应用指导原则 2015 | 《中国成人社区获得性肺炎诊断和治疗指南（2016年版）》p5、6；未命中新增指南 |
| 儿童 注射用头孢噻肟钠 抗菌药物 剂量 体重 给药频次 | **《抗菌药物临床应用指导原则（2015年版）》p26、21**；《抗菌药物药代动力学/药效学理论临床应用专家共识》p3 |
| 注射用头孢噻肟钠 iv drip 溶媒 配伍 静脉滴注 | 《中国成人社区获得性肺炎诊断和治疗指南（2016年版）》p10；未命中新增指南 |

产物：[REVIEW-v2.md](/Users/ryan/.yxdp2/prp-phase3-gold/skill-trial-v2/REVIEW-v2.md)。台账覆盖率和引用有效率目前标为“未运行”，不做临床判断。

Claude 在已注入平台凭据的环境执行以下命令；脚本不加载 `.env`：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-phase3

PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python \
  tasks/patient-record-platform/evaluation/skill-trial/run_trial.py --mode run

PYTHONDONTWRITEBYTECODE=1 backend/.venv/bin/python \
  tasks/patient-record-platform/evaluation/skill-trial/run_trial.py --mode review
```