你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`，最新提交 `66066f0bf`，规则版本 `patient_record_facts/17`）。

这是用户同意的"追加修复 2–3 轮"中的**第 2 轮**。如果最后一轮之后仍然达不到验收线，就暂停 M4 内容验收，所以这一轮要**抓收益最大的问题**。

# r17 的结果（只算转录完整的页；验收线：召回率 ≥95%、字段准确率 ≥98%）

| 样例 | 召回率 | 字段准确率 |
|---|---|---|
| s1 | 90.4% | 98.5% |
| s2 | 83.3% | 92.0% |
| s3 | 80.6% | 91.2% |

各维度的明细见 `tasks/patient-record-platform/evaluation/report-m4.md`，不一致清单见 `evaluation/disagreements/*.json`（r17）。主要缺口如下：

- 手术／操作：s1 5/17、s2 1/6；检查报告：s1 4/9。
- 检验：s1 86/96；s3 在转录完整页上 89/159，多是粘贴检验单，位于第 25–37、39 页。
- 基本信息：s1 104/118、s2 59/76、s3 60/83。
- 医嘱：s2 20/29。
- 生命体征：s3 在转录完整页上 169/259。
- 字段准确率：s2 的诊断字段 167/185、医嘱字段 33/41；s3 的检验字段、生命体征字段。

# 回归保护（这一轮必须使用）

r17 的真实输入快照和模型原始输出录制在 `~/.yxdp2/prp-gold/replay-r17/{s1,s2,s3}.snapshot.json` 与 `{s1,s2,s3}.calls.jsonl` 中。用法见 `tasks/patient-record-platform/evidence/m4-fix8/README.md`（`app.services.patient_record_facts_replay` 和 `evaluation/regress_m4.py`）。

- 每一处规则层面的改动，都要用录制重放，并和 r17 的重放基线对比。**任何维度的指标都不能下降。**如果改了提示词，涉及的请求会显示为"未重放"，这部分要在报告里写清楚。
- **先查清一个差异**：同一份 s1 录制，当前代码重放后比真实发布多出 2 条事实，是第 4 页的两份完整检查报告（超声、磁共振），真实发布里没有。请找出原因。如果是真实运行路径中的 bug（例如并发、缓存或状态差异导致正确的事实被丢掉），就修掉，并写测试。

# 要求

- 用不一致清单加夹具（`backend/tests/fixtures/patient_record_facts/eval_pages/`），按"维度 × 类型"找出根因，优先修收益最大的几类。门禁不能放宽，也不要针对单个条目写特例。
- `RULESET` 升到 `patient_record_facts/18`。
- 先写测试。开发时只跑改动涉及的测试，**不要跑后端全量**。结束前跑全部病历模块：

      cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
      export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
      export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
      export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
      /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'

- 不要 commit、push 或切换分支；不要启停服务；不要连接 `pharmacy_review_prp_dev`；不要发送真实的模型请求；不要读取 `.env`；不要改前端；不要修改 `evaluation/` 下已有的文件（可以新增）。
- 证据放到 `tasks/patient-record-platform/evidence/m4-fix9/`。

# 最终回复

用中文写明：

- 第 4 页差异的根因和修法；
- 各类问题的根因、修法和测试；
- 重放回归的结果：相对 r17 各维度指标的前后对比，以及"未重放"的请求数；
- 测试统计；
- 你预计真实运行能达到的水平，以及理由。
