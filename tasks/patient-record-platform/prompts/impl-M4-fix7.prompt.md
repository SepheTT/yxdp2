你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`，最新提交在 `0f26b932e` 之后，规则版本 `patient_record_facts/15`）。

# 背景

M4 内容验收已完成一轮判定：标准答案已按判定结果修正。用户决定**分开验收**，只有"转录完整"的页面必须达到验收线（召回率 ≥95%，字段准确率 ≥98%）。

系统 r14 在转录完整页面上的现状：

| 样例 | 召回率 | 字段准确率 |
|---|---|---|
| s1 | 89% | 96% |
| s2 | 78% | 89% |
| s3 | 77% | 92% |

本任务**只修事实层**，目标是让转录完整的页面达到验收线。**门禁不能放宽**：值只能来自原文，出处必须可核对。

# 必读

- `tasks/patient-record-platform/evaluation/m4-content-acceptance-protocol.md`：第 4、5、6 节，以及第 7 节全部修订记录
- `tasks/patient-record-platform/evaluation/gold-format.md`
- `tasks/patient-record-platform/evaluation/transcript-coverage.json`：各页是否"转录完整"
- `tasks/patient-record-platform/evaluation/disagreements/{s1,s2,s3}.json`：r14 与修正后标准答案的不一致清单，**只看转录完整页面上的条目**
- `tasks/patient-record-platform/evaluation/adjudication-applied-r14/`：判定结论。其中 `gold_correct` 表示系统有误，`note` 写了原页上看到的内容。可以用它理解错误模式，但**不要照这些具体条目写特例**。
- 夹具 `backend/tests/fixtures/patient_record_facts/eval_pages/`，以及 `backend/app/services/patient_record_facts*.py` 和两份提示词

# 做法

1. 用脚本把转录完整页面上的不一致条目，按"维度 × 类型 × 不同字段"归类，找出条目数最多的若干类。对每一类，都要用夹具中的真实单元查明根因。
2. Claude 已知的几类问题（请核实，并补充你新发现的类别）：
   - **电子表单的值只取了第一块，或把选项说明也并进了值**。例如 s1 第 1 页"性别"的值变成"2 1.男2.女"，"出生地"只剩"山东省"（原页为"山东省 菏泽市 鄄城县"）。
   - **检验参考范围混入了异常箭头**，例如"↓ 13--33"。箭头应归入 abnormal_flag。
   - **检查报告的结论和所见被截断**，只取到第一句。
   - **叙述中的检验和用药没带上原文里写明的日期**。只能取原文中明确属于该项目的日期，不能拿文书的记录时间来充当。
   - **诊断的类别、疑似或排除属性，以及医嘱的途径和频次，字段不一致**。
   - **s2 基本信息召回率只有 51%**。请查明原因，可能是首页编码项或表单字段没有抽到。
3. 按根因用确定性规则修复，确实需要时再调整提示词。每一类都要用夹具中的真实页面写回归测试。
4. 用"夹具 + 录制的模型输出"做不到离线评估的部分，写进报告；Claude 会用真实模型重跑后再评分。

`RULESET` 升到 `patient_record_facts/16`。

# 测试与纪律

- 先写测试。开发过程中只跑改动涉及的测试，**不要跑后端全量测试**。结束前把全部病历模块跑一遍：

      cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
      export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
      export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
      export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
      /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'

- 不要 commit、push 或切换分支；不要启动或停止服务；不要连接 `pharmacy_review_prp_dev`；不要发送真实模型请求；不要读取 `.env`；不要改前端；不要修改 `evaluation/` 下的文件；不要改 `patient_record_pages.py` 和页面质量相关代码（另有任务在改）。
- 证据放到 `tasks/patient-record-platform/evidence/m4-fix7/`。

# 最终回复

用中文写明：

- 归类统计（前若干类及其条数）；
- 每一类的根因、修法和测试；
- 预计能收回多少条不一致；
- 测试统计；
- 仍然存在的风险。
