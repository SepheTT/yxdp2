你是资深工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`。你的任务是为 M4 内容验收编写**评分脚本**。脚本是纯确定性的 Python 程序，**不调用任何模型**。

# 必读

1. `tasks/patient-record-platform/evaluation/m4-content-acceptance-protocol.md`：验收协议，第 4、5、6 节规定了粒度、对齐、计分和验收线。**严格按协议实现，不要自创规则。** 如果协议有歧义，选择更严格的解释，并在报告中说明。
2. `tasks/patient-record-platform/evaluation/gold-format.md`：候选标准答案的格式
3. 系统结果：`tasks/patient-record-platform/evaluation/system-facts-r12/{s1,s2,s3}.json`。每条事实包含 dimension、quality（confirmed 或 needs_review）、fields、page_no、sources 等字段，其中 page_no 是第一个来源所在的页。

# 要做的事

编写 `tasks/patient-record-platform/evaluation/score_m4.py`（只用标准库）：

1. **读取输入**：
   - 候选标准答案：`evaluation/gold-candidates/<样例>/p*.json`；
   - 判定文件：`evaluation/adjudication/<样例>.json`，可选，格式见第 3 点；
   - 系统结果。
   - **只评协议规定的核对页面**（协议第 2 节）。系统中第一个来源在这些页面之外的事实不参与评分。
2. **对齐与计分**：按协议第 5 节规范化（NFKC 并删除空白），在同一页、同一维度内按关键字段配对。
   - 先精确配对；再做名称相互包含的配对，并记录"包含配对"标记。一对一，贪心算法即可，但要稳定、可重复。
   - 计算召回率、字段准确率（长文本字段按重叠 80% 判定），并单独统计"待核对"条目，以及关键事实"已确认但错误"的清单。
   - 关键字段指：身份类基本信息（姓名、性别、年龄、病案号、住院号、身份证号、入院日期、出院日期）、药名、剂量、检验数值、单位、各类时间。
3. **不一致清单**：输出 `evaluation/disagreements/<样例>.json`，每条一个对象，包含：
   - 编号 `id`：稳定的哈希，同一输入重跑时不变；
   - 类型：`missed`（标准答案有、系统没有）、`extra`（系统有、标准答案没有）、`field_mismatch`（配对成功但字段不同）；
   - 页号、维度、标准答案条目、系统条目、不同的字段。

   另外，从"一致条目"中按固定种子 `20260927` 抽取至少 10%，输出 `evaluation/agreement-sample/<样例>.json`，用于复核。

   判定文件格式：`{"<id>": {"verdict": "gold_correct|system_correct|both_wrong|undecidable|not_countable", "corrected": {可选，修正后的标准答案条目}, "note": "..."}}`。
   - 脚本读取判定后更新指标：`system_correct` 表示标准答案有误，按修正后的标准答案计分；`extra` 被判为 `gold_correct`，表示系统多抽或编造；`not_countable` 的条目从分母中去掉；`undecidable` 的条目单独计数。
   - 复核抽样中发现"两边同样出错"的，也通过判定文件记录，并计入指标。
4. **报告**：输出 `evaluation/report-m4.md`，按样例和维度给出召回率、字段准确率的分子与分母（维度在样例中不存在时标 N/A），与协议第 6 节验收线的对照，待核对数量，关键事实错误清单，不可判定清单，包含配对的数量，以及未判定的不一致条目还剩多少。**报告中要明确写出"尚未完成 Claude 判定和用户抽查时，不能宣布验收通过"。**
5. **测试**：`backend/tests/unit/test_eval_score_m4.py`，用小型人工构造的数据测试：配对、规范化、包含配对、长文本判定、判定文件对指标的影响、种子稳定性、只评核对页面。运行命令：

       cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
       /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest backend.tests.unit.test_eval_score_m4 -v

# 注意

- 另外有三个任务正在并行生成 `gold-candidates/`，你开始时该目录可能为空或只有部分文件。脚本要能处理部分数据（报告中写明每个样例已有多少页答案）。**不要**自己生成或修改候选答案。
- 不要 commit，不连接数据库或服务，不读取 `.env`，不调用模型。

# 最终回复

用中文写明：对齐算法、各指标的精确定义、对协议歧义的处理方式，以及测试结果。
