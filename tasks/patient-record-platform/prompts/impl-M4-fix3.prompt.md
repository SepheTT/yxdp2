你是资深全栈工程师。工作目录 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl`（分支 `feat/patient-record-center-phase1`，最新提交 `515d88f3d`）。

M4 第三层事实整理的前后端都已提交，目前规则版本是 `patient_record_facts/10`。本任务是根据真实运行结果和用户的新决定，做一轮小范围改进。

# 必读

- `tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md`：L 节最后一条，**费用单独成维度**
- `tasks/patient-record-platform/evidence/m1-browser/FINDINGS.md`：末尾的 M4 真实运行记录
- 后端：
  - `backend/app/services/patient_record_fact_schema.py`
  - `backend/app/services/patient_record_facts.py`
  - `backend/app/services/patient_record_facts_storage.py`
  - 两份任务提示词 `backend/app/llm/prompts/tasks/patient_record_fact_*.md`
- 前端：
  - `frontend/src/components/patient-records/RecordFacts.tsx` 及其测试
  - `frontend/src/lib/api.ts` 中的事实类型

# 要做的事

1. **新增第八个维度"费用"（`billing`）**。
   - **字段**：项目名称 `name`、编码 `code`、数量 `quantity`、单位 `unit`、单价 `unit_price`、金额 `amount`、日期 `date`。
   - **原值规则**：与其他维度一致，所有值都是原文逐字片段。
   - **核心字段**：`name`，以及 `quantity`、`amount` 两者中至少一个。
   - **来源规则**：费用清单（文书类型中含"费用"）上的药品和收费项目只能进"费用"，**不能**进"医嘱／用药"或"手术／操作"，也不能静默丢失。
   - **做法**：
     - 表头映射提示词和抽取提示词中写明这条规则；
     - 门禁中加一道确定性保护：来自费用类文书的医嘱或手术事实，若字段能对应上费用字段，就改记为费用；对应不上，就登记为待核对，原因码为 `WRONG_DIMENSION`。**不允许悄悄丢掉。**
   - **同步修改的地方**：`DIMENSIONS`、占位值规则、核心字段、汇总和列表接口、前端的维度导航与列定义（时间、项目、编码、数量、单价、金额、出处）。
   - **前端**：费用维度的列里，**不要自行计算或汇总金额**。
2. **出入量归入生命体征**。"入量""出量"及其数值是护理测量值，应归入生命体征，不属于基本信息。
   - 在两份提示词中写明；
   - 门禁中加一道保护：基本信息的名称如果是明显的测量项（入量、出量、体温、脉搏、呼吸、血压、心率、血氧等），并且值含有数字，就改记为生命体征。
3. **模型判定无法辨认的单元**。这类单元目前的原因码是笼统的 `FACT_STEP_FAILED`。
   - 改为独立的原因码 `MODEL_DECLARED_UNREADABLE`，说明文字为"原文难以辨认，请查看原页"；
   - 它与程序异常要能区分开；
   - 界面失败清单中显示这句说明。
4. `RULESET` 升到 `patient_record_facts/11`。

# 测试

先写测试，覆盖以下几点：

- 费用清单表格行进入"费用"维度；
- 费用文书里的药品不会出现在"医嘱／用药"中；
- 无法改记的项目登记为 `WRONG_DIMENSION`（待核对）；
- 出入量归入生命体征；
- 模型判定无法辨认时，原因码正确；
- 前端显示费用维度的八个导航项和费用列，并且不做金额汇总。

开发过程中只跑改动涉及的测试文件，**不要跑后端全量测试**。结束前跑：

- 后端病历模块：

      cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl
      export TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_prp_test
      export PYTHONPYCACHEPREFIX=/tmp/pycache-prp
      export PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend
      /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s backend/tests -p 'test_patient_record*.py'

- 前端（先 `cd frontend`）：`npm run test:patient-records`、`npm run test:phase0-capabilities`、`npx tsc --noEmit -p tsconfig.json`

# 纪律

- 不要 commit、push 或切换分支；不启动或停止服务。
- 不连接 `pharmacy_review_prp_dev`；不发送真实模型请求；不读取 `.env`；不引入 MiniMax。
- `frontend/tsconfig.json` 中由开发服务自动产生的改动不算你的改动。
- 证据放到 `tasks/patient-record-platform/evidence/m4-fix3/`。

# 最终回复

用中文写明：

1. 费用维度的字段和来源规则；
2. 两道门禁保护的规则；
3. 界面的改动；
4. 测试统计。
