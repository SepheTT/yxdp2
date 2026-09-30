已完成[接线方案](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-phase3/tasks/patient-record-platform/phase3-slice1-wiring-plan.md)。

- **推荐六步：** 共享病历工具 → 一次就诊输入与27B锁定 → 报告引用校验和保存 → 双入口及结果挂回 → 创建助手目录与试跑发布门 → 首个场景事实层验收。
- **关键缺口：** 病历工具依赖chat上下文；通用输入会文本化；现有KB校验不能替代病历引用校验；发布门存在`general_skip`。pi另有授权及证据回执事务边界待迁移时补齐。
- **待决定：** 是否以结构化JSON作为权威报告、结果是否继承病历读权限，以及事实层验收阈值。文件已列出五个固定测试版本、现场证据和调查查询。

仅新增方案文件；既有修改保持原样。未修改生产代码、数据库，未调用真实模型、运行测试、重启服务或提交推送。

[创建协议第4步](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-phase3/docs/skill-authoring/SKILL_CREATION_PROTOCOL.md:27)要求“最后必须明确询问用户是否确认”。是否确认这份方案及上述选择？本次工作止于方案交付。

