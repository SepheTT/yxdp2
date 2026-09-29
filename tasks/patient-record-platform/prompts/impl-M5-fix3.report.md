已完成读取与展示修复，未改写历史数据，也未改动后端 `match_identity` 判定逻辑。后端从合并成员的有效版本身份确认中，按确认时间汇总去重的医院和来源；列表、详情及合并候选接口都返回 `hospital_values`、`source_values`，原有单值字段保留并在原值为空时回退到汇总首值。

**三处界面在代码路径上已一致**：列表和详情标题使用汇总值；合并弹窗的候选标签、对照表使用汇总值，“相似之处”按两侧集合交集判断。弹窗测试已覆盖多值展示和有、无交集两种情况。尚未做浏览器复验。

测试统计：前端病历 **48/48** 通过；Phase 0 检查通过（75 条路由、25 个开关检查、8/8 个 Node 用例）；TypeScript 检查通过。后端新增了 3 个用例，但指定模块命令在隔离 Redis 绑定本机端口时被执行环境拒绝，产生 **4 个导入错误，业务断言未执行**，因此不能报告后端通过。日志见 [m5-fix3 验证记录](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/m5-fix3/RESULT.md)。未 commit、push 或切换分支。