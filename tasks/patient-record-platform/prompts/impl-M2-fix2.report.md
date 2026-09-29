已修复表格提示过度报警。阅读视图现在为每个表格返回 `structure_defect`（布尔值）和 `structure_note`（说明文字或 `null`），保留原有字段。前端仅在 `structure_defect === true` 时显示橙色警告；旧接口缺少该字段时不显示橙色警告。

当前实际产生的 `structure_issues` 中，**“表格没有 HTML 单元格，保留原始草稿”属于缺陷**；“原生几何表格候选；行列和合并关系尚未核对”及两种“OCR 数值尚未对齐”说明均不属于缺陷。明确记录的行列冲突、合并异常、结构缺失、解析失败和单元格越界也会判为缺陷。样例 1 第 28 页的三份表格表示均为 `structure_defect=false`，并保留温和说明。

验证：病历模块 **96/96** 通过，最终读取回归 **11/11** 通过；前端病历测试 **19/19**、路由台账 **75/75**、Phase 0 门禁及 TypeScript 检查通过。后端全量运行 **10,408** 项，失败 91、错误 219、跳过 63；相对基线仅新增已知的 **5 条沙箱 `ps` 相关失败**。详见[验证证据](</Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m2-fix2/README.md>)和[基线逐项差异](</Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m2-fix2/backend-baseline-diff.txt>)。未提交、推送、切换分支或启动服务。