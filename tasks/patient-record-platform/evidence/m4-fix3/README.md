# M4 fix3 离线验证

- 工作树：`feat/patient-record-center-phase1`，起点 `515d88f3d`；未提交、未推送、未切换分支。
- 规则：`patient_record_facts/11`。费用字段为 `name, code, quantity, unit, unit_price, amount, date`；`name` 及 `quantity/amount` 至少一项必须有原文。费用文书中的药品、收费项目仅入费用维度。
- 确定性门禁：费用文书的医嘱或手术候选，仅在字段及出处可转换时转为费用；否则 `needs_review / WRONG_DIMENSION`。基本信息中名称为明显测量项且值有数字时转为生命体征。模型自判无法辨认单列 `MODEL_DECLARED_UNREADABLE`。
- 针对性测试先失败后通过：`backend/tests/unit/test_patient_record_facts_fix3.py` 最终 8 项通过；`RecordFacts.dom.test.tsx` 最终 6 项通过。
- 后端指定病历模块回归：226 项通过。见 `backend-patient-record-tests-final.log`。测试仅使用指定 `pharmacy_review_prp_test` DSN；运行中有既有 MuPDF 格式警告，不影响测试结果。
- `npm run test:patient-records`：30 项通过。见 `frontend-patient-record-tests.log`。
- `npm run test:phase0-capabilities`：能力目录、路由和权限检查通过；其中 Node 测试 8 项通过。见 `frontend-phase0-tests.log`。
- `npx tsc --noEmit -p tsconfig.json`：退出码 0，无诊断。见 `frontend-tsc.log`（空文件）。
- 未发送真实模型请求，未启动或停止服务。真实模型内容质量不由上述离线检查证明。
