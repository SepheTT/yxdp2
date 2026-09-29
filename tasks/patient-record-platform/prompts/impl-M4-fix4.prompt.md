你是资深后端工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`）。

M4 事实整理（规则版本 `patient_record_facts/12`）已经做了第一次内容评分。结果：候选召回率约 60–70%，字段准确率约 77–92%，离验收线（召回率 ≥95%，字段准确率 ≥98%）还很远。

Claude 按类别抽查后，定位出**系统侧**需要修复的问题。本任务**按根因修复**以下问题，**不放宽任何门禁**。

# 必读

- `tasks/patient-record-platform/evaluation/m4-content-acceptance-protocol.md`：第 4 节粒度规则，以及第 7 节修订记录（用户确认的补充规则）
- `tasks/patient-record-platform/evaluation/gold-format.md`：候选答案的写法，它反映了用户确认的粒度
- 评分产出：
  - `tasks/patient-record-platform/evaluation/report-m4.md`
  - `evaluation/disagreements/{s1,s2,s3}.json`：不一致清单，含系统条目与候选条目
  - `evaluation/gold-candidates/`：候选答案，**正在按补充规则修订，内容可能随时变化**
  - `evaluation/system-facts-r12/`：系统结果
- **真实输入夹具**：`backend/tests/fixtures/patient_record_facts/eval_pages/{s1,s2,s3}/`，包含：
  - `content_units.csv`：各核对页的全部内容单元，列与 `document_content_units` 相同，`*_json` 列是 JSON 文本；
  - `pNNN_transcript.json`：页面制品；
  - `structure_result.json`：文书目录结果。

  可以用这些夹具复现问题，并据此写回归测试。
- 代码：
  - `backend/app/services/patient_record_facts.py`
  - `patient_record_facts_storage.py`
  - `patient_record_fact_schema.py`
  - 两份任务提示词

# 要修的问题

**A. 身份信息重复**

- **现象**：电子版的每份文书（化验单、医嘱单、护理单等）表头都印着性别、年龄、病案号、床号、住院日期等身份信息，系统逐份抽取。s1 的基本信息因此多抽约 200 条。
- **要求**：同一份病历中，名称和值规范化后都相同的身份类基本信息，合并成**一条事实，保留全部来源**。
  - 名称规范化要把"床  号""床号"视为相同，只去除空白。
  - 合并要在确定性的环节完成，例如发布前的汇总阶段。
  - 值不同的（例如两处年龄不一致），**不能合并**，都要保留。
  - 发布时的重新校验和事实 ID 的稳定性必须保持。

**B. OCR 表格的续行被拆成新行**

- **现象**：以 s3 第 40–46 页医嘱单为例。一条医嘱折行后，系统出现了 name 为 "¬"、"¬q12h iv drip" 的碎片事实；而真正的那条医嘱反而缺少途径、频次和停止时间。
- **要求**：在表格的行处理中识别续行，并把它们并回上一行，由规则确定，不靠模型。续行的判断依据例如：日期、时间等关键列为空，只有医嘱内容或途径列有文字，或者以组合符号开头。
- **注意**：组合符号（┐┘¬ 等）表达的组合关系要保留，继续按现有的 combination 规则处理。
- **测试**：用夹具中的真实页面写回归测试。

**C. 电子版无线表格重建覆盖不全**

- **现象**：s1 第 24 页血常规，候选答案有 23 项，系统只抽到 11 项。
- **要求**：用夹具分析是哪些行没有被重建，原因可能是跨列合块、行高不齐、表头识别等，修复重建算法。
- **判定**：判定仍然要保守。不能可靠归列的块，照旧退回为普通文字，不能丢弃。
- **测试**：用 s1 第 24–27 页夹具写回归测试。

**D. 护理记录的生命体征漏抽**

- **现象**：s3 的护理记录（例如第 60、62、63、67、69、74、82、85、86、91、108、110 页）中，生命体征共漏抽约 112 条。
- **要求**：用夹具查明原因（可能是表头映射、续行、手写单元、多列同时间等），然后修复。意识状态按新规则计入生命体征，name 为"意识"。

**E. 提示词与门禁的约定对齐**（依据用户确认的补充规则）

- 医嘱单的每一行都计入医嘱／用药，包括非药物医嘱；
- 不整理评估量表的小项和总分；
- 不整理文书本身的记录时间；
- 剂量和单位分开存放；
- 时间只照抄原文，不补日期。

以上写进两份提示词。其中可以用规则判定的部分（例如"××记录时间"形态的基本信息），在门禁中加确定性过滤，登记为 no_fact，原因码为 `NOT_COUNTED_BY_RULE`。

**其他**：`RULESET` 升到 `patient_record_facts/13`。

# 测试与纪律

- 先写测试。开发过程中只跑改动涉及的测试文件，**不要跑后端全量测试**。结束前跑一次全部病历模块：

      cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
      export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
      export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
      export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
      /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'

- 不要 commit、push 或切换分支；不启动或停止服务；不连接 `pharmacy_review_prp_dev`；不发送真实模型请求；不读取 `.env`；不改前端；**不修改 `evaluation/` 下的任何文件**。
- 证据放到 `tasks/patient-record-platform/evidence/m4-fix4/`。

# 最终回复

用中文写明：A–E 每项的根因、修法和回归测试；用夹具离线复算的效果（例如 s1 第 24 页现在能重建多少行）；测试统计；仍然存在的风险。
