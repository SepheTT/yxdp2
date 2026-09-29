三项修复已完成，未提交、推送或切换分支。

1. **审计写入**：[建表约束和已有库迁移](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/core/database_pg.py:2343)均加入 `patient_record`、`patient_record_identity`、`patient_record_pages`。隔离测试库验证了新建库写入、旧约束升级后写入，以及迁移重复执行。
2. **通用类型**：[类型规则](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_structure.py:17)新增“评估量表”（营养筛查、疼痛评分、跌倒风险等）、“核查表”、“委托书”、“麻醉小结”和“证明”（含入院证）；[模型提示词](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/llm/prompts/tasks/patient_record_type_v1.md)同步更新。麻醉小结单列，因为它是总结文书。`RULESET` 升至 `/3`，使旧结果重新计算。
3. **空白页与边界**：纯水印页作为 `blank_page` 保留，不进入文书范围；跨空白页强制断开，心电图参数组合产生表单变化候选。真实 M2 离线回放确认样例 3 的第 21、24 页不属于任何文书，第 20 页 CT 与第 22–23 页心电图分开。

**验证**：定向测试 28/28 通过，fix1 断言保持通过；三份离线回放调用数为 12、3、27，均低于 40 次上限。全量测试 10,450 项，91 失败、219 错误、63 跳过；与 M1 前基线相比，仅新增已知的 5 条 `ps` 沙箱失败，无其他新增失败。[完整证据与比对](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m3.1-fix2/README.md)。未发送真实模型请求。