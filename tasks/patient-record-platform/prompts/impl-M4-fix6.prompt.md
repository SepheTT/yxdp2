你是资深后端工程师。工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`，最新提交 `19856f815`，规则版本 `patient_record_facts/14`）。

# 问题

体温单这类**横排的测量表**抽不出来。

- **现象**：s3 第 55 页是体温单。下方表格里印着数字的有这些行：呼吸（每天 6 个时间点，同一格里上下错开写两个数）、血压、入量、出量、大便次数，共约 58 条测量。系统基本都没抽到。
- **原因**：这张表是"行是测量项目，列是日期和时间点"的横排结构。现在的表格处理假设"每行一条记录、每列一个字段"，映射不成立，整表退回语义抽取，结果基本为空。
- **相关性**：体温单是各医院通用的文书，s1 第 35 页的体温单也有同样的结构。
- **协议规则**（`tasks/patient-record-platform/evaluation/m4-content-acceptance-protocol.md` 第 4 节及第 7 节）：只画成曲线、原页没有印出数字的数值**不计入**；表格里**印出来的数字要计入**，每次测量算一条生命体征，由项目、数值和时间组成。

# 要求

支持"**项目 × 时间点**"的横排测量表，用确定性规则逐格生成事实：

1. **识别**。表头由日期行和时间点行组成，例如日期行 "2024-01-09 | 10 | 11 …"，时间点行 "3 7 11 15 19 23"；第一列是项目名，例如 "呼吸(次/分)"、"血压(mmHg)"、"入量(ml)"。
   - 可以扩展现有的表头映射契约，例如新增一种由模型声明的"横排"方式，由模型指出项目列、日期行、时间行；也可以用规则直接识别。
   - 无论哪种方式，**数值都只能由规则从单元格原文复制**，不能让模型复述数值。
2. **生成事实**。每个非空单元格生成一条生命体征：
   - name：项目名。去掉括号中的单位，括号中的单位写入 unit。
   - value：单元格原文。
   - time：按原文拼出"日期 + 时间点"。只能拼接原文里有的片段，不补年份。例如日期列只写了"10"，就照写"10"，不能补成"2024-01-10"。
   - 出处：该单元格所在的单元。
3. **跨列单元格**。入量、出量、大便等按天填写的行会跨多个时间点列。这类单元格对应该日期整天，不对应某个时间点，time 只写日期。
4. **同格多值**。同一格里上下错开写的两个呼吸数，分别对应相邻的两个时间点。只有当版式能够可靠区分时才拆开；不能可靠区分的，这一格整体保留为一条事实，标为待核对，不猜测。
5. **不生成事实的内容**：非数值的说明（例如"卧床""死亡""手术"），不作为生命体征数值；空白格。这两类都登记为 no_fact。
6. 覆盖和门禁规则不变：**每个单元格恰好有一个最终状态**，事实必须逐字来自原文。

# 输入与测试

- 真实夹具：`backend/tests/fixtures/patient_record_facts/eval_pages/s3/`，其中第 55 页的数据在 `content_units.csv` 和 `p055_transcript.json` 里；s1 第 35 页的数据在 `eval_pages/s1/` 下。**先查看夹具中这两页的 OCR 或文字层表格结构**，再设计识别方法。
- 页面图片（只供你理解版式，不作为数据来源）：`~/.yxdp2/prp-gold/pages/s3/p055.png`。
- 先写测试，用这两页的真实数据写回归测试。验证内容：呼吸、血压、入量、出量、大便都能按格生成事实；非数值说明不生成数值；覆盖完整；发布时的重新校验能通过。

开发过程中只跑改动涉及的测试，**不要跑后端全量测试**。结束前跑一遍全部病历模块：

    cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
    export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
    export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
    export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
    /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'

`RULESET` 升到 `patient_record_facts/15`。

# 纪律

- 不要 commit、push 或切换分支；不要启动或停止服务。
- 不要连接 `pharmacy_review_prp_dev`，不要发送真实的模型请求，不要读取 `.env`。
- 不要改前端，不要修改 `evaluation/` 下的文件（另有任务正在其中写入）。
- 证据放到 `tasks/patient-record-platform/evidence/m4-fix6/`。

# 最终回复

用中文写明：

1. 夹具中这两页的表格结构是怎样的；
2. 识别方法和生成规则；
3. 离线复算的结果：两页各生成多少条，按项目分别统计；
4. 测试统计；
5. 有哪些局限。
