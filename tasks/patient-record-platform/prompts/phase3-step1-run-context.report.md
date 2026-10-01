**READY：第 1 步专项交付完成，88 项测试通过；指定测试集合尚未全绿。未提交、未推送。**

1. **文件与原因**：新增 `patient_record_run_context.py` 和 `patient_record_tool_catalog.py`；修改病历工具、证据、Source QA、DDL 和 tool_runtime 接线，复用原查阅算法。完整文件清单与原因见[交付报告](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-p3-s1/tasks/patient-record-platform/phase3-step1-run-context-report.md)。

2. **数据结构**：新增 `encounter_run_bindings`；QA 表新增 `general_run_id`，`binding_id` 改可空，加二选一 CHECK。旧行均有 binding_id，新增列为 NULL，满足约束。迁移及“已有对象跳过 DDL”已在测试库验证。

3. **统一授权**：general_run 每次重新加载宿主用户、权限和固定版本快照；chat 保留原 start_context、发布复核、mark_returned 顺序。分类/搜索候选不可引用，原文或 QA 已读引用须通过交付校验；增强与手写提示保留。

4. **不可达确认**：当前宿主没有 encounter_context 的生产者，也没有 bind_run 调用点；仅声明工具不能授权。API、输入类型、UI、Node/pi host/profile/grant 和 pi executor 均未修改。

5. **测试结果**：确认导入本 worktree 的 app。专项 **88/88 通过**。从 backend 执行指定 discover 命令：
   - `-p 'test_patient_record*.py'`：补齐 PYTHONPATH 后，661 项、27 个错误，全部为缺失历史 replay 文件。
   - `-p 'test_tool_runtime*.py'`：202 项、2 项已有 golden 失败；已核实基线 schema 与当前一致。
   
   PG、私有 Redis、端口未被沙箱阻止；仅连接测试库，未调用真实模型。`git diff --check` 通过。

6. **未做与疑问**：未实施第 2 步输入/模型锁定、报告/UI、用药清单；未重启业务服务、写主库或操作其他 worktree。无新增设计疑问；历史夹具和 golden 问题已记录，留给 Claude 沙箱外全量验证。