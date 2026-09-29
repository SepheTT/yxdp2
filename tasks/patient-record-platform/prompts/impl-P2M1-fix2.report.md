已在指定分支修复这 3 个问题，未提交或推送。

1. **概况误报 80 页。** 实际查询已通过 `SELECT *` 取出 `quality_grade`；根因是概况用英文评级值判断，而持久化评级是中文。现在沿用现有评级，分别列出“低可信度页”和“需核对页”。回归测试直接读取测试库中的页面状态与评级。

2. **读原文重复提示。** 结果现在按页分组，同页同一质量只说明一次；单元之间使用轻量分隔，保留每个单元的出处按钮。

3. **跨表示重复命中。** 搜索现在按同页片段的归一化文字合并相同或包含关系的结果，不使用 bbox，并保留全部 `unit_id` 和表示形式的出处。`total` 仍是合并后的片段数，`match_count` 仍是合并前的命中次数；问答后续使用的搜索结果也走这条合并路径。

**验证：** `npm run test:patient-records` 通过（51 个命名测试，另有 2 个 Chat 脚本通过）；TypeScript 检查通过。后端测试已先写好，但测试环境启动隔离 Redis 时绑定本地端口被沙箱拒绝，**0 项后端测试实际执行**；涉及的 4 个 Python 文件语法检查通过。记录见 [验证证据](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2m1-fix2/verification.md)。