**READY：本轮专项完成，完整回归未全绿。**

声明 `encounter` 输入后，统一归一化为 `kind=patient_record_report`，清空自定义 `required_keys`，记录非阻断提示“已改用系统规定的病历报告格式”。候选校验、Apply、版本创建和包导入共用此规则；普通 Skill 不变。

本轮修改 8 个后端实现/提示词文件、1 个测试文件；完整文件清单见[交付记录](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-rc/tasks/patient-record-platform/phase3-authoring-report-format-report.md)。

| 检查 | 结果 |
|---|---|
| 创作回归 | 295 项通过，含专项 12 项 |
| Skill 回归 | 896 项：16 失败、5 错误 |
| 病历回归 | 806 项：27 错误，全部因历史 replay 文件缺失 |
| TypeScript、diff 检查 | 通过 |

Skill 的 16 失败、3 错误已在改动前代码复现；另外 2 错误来自旧测试的相对路径假设。

**已导入的 6a 包无需因此重导入。** 根据导入记录，它的字段已符合宿主契约，运行校验由 encounter 绑定启用。已有数据库声明不会自动更新；以后保存新版本即可归一化。

仅使用测试库；未读写主库、调用真实模型、重启服务或提交。

