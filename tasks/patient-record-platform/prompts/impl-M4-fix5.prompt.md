你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`，最新提交 `5ebb68382`，规则版本 `patient_record_facts/13`）。

第二次内容评分（系统 r13）后，Claude 定位了下面这些**系统侧**问题。请按根因修复，**不放宽门禁**。

# 必读

- `tasks/patient-record-platform/evaluation/m4-content-acceptance-protocol.md` 第 4 节，以及第 7 节修订记录中的两批用户补充规则
- `tasks/patient-record-platform/evaluation/gold-format.md`
- 评分产出：`evaluation/report-m4.md`、`evaluation/disagreements/*.json`（本轮对应系统 r13）、`evaluation/system-facts-r13/`
- 真实输入夹具：`backend/tests/fixtures/patient_record_facts/eval_pages/{s1,s2,s3}/`
- `backend/app/services/patient_record_facts*.py` 及两份提示词

# 要修的问题

**A. 数值与单位混在一起**

- 现象：生命体征 value 出现 "37.2℃"、"87/59mmHg"、"24次/分钟"；检验 result 出现 "54.70 g/L"。
- 要求：用确定性规则拆开，得到 value 或 result 为数值部分、unit 为单位部分。
  - 拆出的两部分都必须是原文子串；
  - 已有 unit 字段且与拆出的单位一致时，不重复写入；
  - 拆不开或有歧义时保持原样，不猜测；
  - 规则路径和语义路径都要处理；
  - 数值的标准化（normalized）要随拆分一起更新。

**B. 基本信息标签带标点**

- 现象：标签名出现 "性别：""年龄：""入院时间："，导致与"性别"不能合并去重。
- 要求：basic_info、vital_sign 等"标签类名称"去掉首尾的冒号和空白。
  - 去掉后的名称仍须能在原文附近找到；现有的标签校验规则不变。
  - 身份信息合并时，名称按去掉标点和空白后的结果比较。

**C. 叙述中的多项检验合成了一条**

- 现象：s2 第 9 页病程记录里写着"红细胞 2.63×10^12/L、血红蛋白 85.00 g/L、血小板 74.00×10^9/L"，系统抽成了一条"血分析+有核红"。
- 要求：
  - 在提示词中写明：一个检验项目一条事实；
  - 门禁加一道保护：检验事实的 result 中含有多个"项目名 + 数值"组合的，拒绝该条，原因码 `LAB_ITEMS_MERGED`。

**D. 转录中的 LaTeX 标记（只调查和记录，不改转录层）**

- 现象：OCR 转录文字里出现了 `\times 10^{12} / \mathrm{L}` 这类 LaTeX 写法。
- 要求：先查清它们在转录层的来源（例如 MinerU 的行内公式）和出现频率（用夹具统计）。在证据中说明：
  - 应该在哪一层修，以及修复方案；
  - 事实层是否需要在核查"值是否逐字出现在原文中"时做等价处理。**本任务不改转录层**，只给出结论和建议。

**E. 按新规则调整提示词和门禁**

- 不整理：图表曲线估读值、表单勾选项、作为基本信息的整段叙述（例如 name 为"主要症状""入院情况""现病史"的基本信息）。
- 病案首页编码项照抄原值，计入基本信息。
- 能确定判断的部分（例如长度超过阈值的整段叙述作为 basic_info.value），在门禁中过滤，登记为 no_fact，原因码 `NOT_COUNTED_BY_RULE`。

**其他**：`RULESET` 升到 `patient_record_facts/14`。

# 测试与纪律

- 先写测试，用夹具中的真实页面写回归测试。开发过程中只跑改动涉及的测试；**不跑后端全量测试**。结束前跑全部病历模块：

      cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
      export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
      export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
      export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
      /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'

- 不要 commit、push 或切换分支；不启动或停止服务；不连接 `pharmacy_review_prp_dev`；不发送真实模型请求；不读取 `.env`；不改前端；不修改 `evaluation/` 下的文件。
- 证据放到 `tasks/patient-record-platform/evidence/m4-fix5/`。

# 最终回复

用中文写明：

- A–E 各项的根因、修法和测试；
- D 的调查结论和建议；
- 测试统计。
