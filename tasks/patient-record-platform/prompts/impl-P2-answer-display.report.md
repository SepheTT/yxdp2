已在指定分支和 `835933a49` 上完成修改，未提交，也未连接数据库或启停服务。

- [PatientRecordAnswer.tsx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/chat/PatientRecordAnswer.tsx:28) 改用现有 Markdown 渲染器展示答案，保留软换行、列表和表格；[MarkdownRenderer.tsx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/chat/MarkdownRenderer.tsx:33) 让 `[S1]` 引用可点击。核验提示与手写汇总现在位于正文前，逐段提示仍就近显示，调用详情仍折叠。
- [PatientRecordMessage.tsx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/chat/PatientRecordMessage.tsx:9) 使完整答案只在卡片展示一次，同时保留失败状态文字；[PatientRecordChat.tsx](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/src/components/chat/PatientRecordChat.tsx:84) 对首次展示和历史回显共用该组件。
- [patient_record_sourceqa_enhanced.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/backend/app/services/patient_record_sourceqa_enhanced.py:569) 按原文单元与标记位置去重：首次引用显示完整提示，后续显示“含手写，见上”；顶部汇总和持久化的 `answer_body` 采用同一结果。

验证：病历前端套件 **56/56**、4 个专项测试脚本、TypeScript typecheck、后端增强相关测试 **61/61**、默认 `offline_tests.py` **6/6** 均通过。日志见 [RESULTS.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/tasks/patient-record-platform/evidence/p2-answer-display/RESULTS.md)。

**Claude 浏览器复核：**打开截图对应的 Q10、Q02 会话，检查 Markdown、提示顺序、Q10 手写提示次数和 `[S1]` 原页跳转；随后刷新页面并模拟断线重连，确认回显一致且答案没有重复正文。浏览器复核尚未执行。