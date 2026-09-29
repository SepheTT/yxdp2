已完成 M4 小范围改进，规则版本升为 `patient_record_facts/11`，未提交或推送。

- **费用维度**：新增项目名称 `name`、编码 `code`、数量 `quantity`、单位 `unit`、单价 `unit_price`、金额 `amount`、日期 `date`。值须逐字来自原文；必须有项目名称，且数量、金额至少有一项。文书类型含“费用”的药品和收费项目只归入费用。
- **两道门禁**：费用文书中误归为医嘱或手术的事实，有可核对的费用字段才改记；无法改记则以 `WRONG_DIMENSION` 登记待核对。基本信息中“入量”“出量”等明显测量项且值含数字时，改记为生命体征。
- **界面**：新增第八个“费用”导航项，展示时间、项目、编码、数量、单价、金额、出处，不计算或汇总金额。模型自判无法辨认使用 `MODEL_DECLARED_UNREADABLE`，失败清单显示“原文难以辨认，请查看原页”。
- **测试**：后端病历模块 **226 项通过**；前端病历测试 **30 项通过**；Phase 0 能力检查通过；TypeScript 检查无错误。记录见 [m4-fix3 证据](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m4-fix3/README.md)。未发送真实模型请求。