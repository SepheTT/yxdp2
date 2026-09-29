# P2 答案展示离线验证

- 基线：`feat/patient-record-center-phase1`，`835933a49`。既有 `m1-browser` 截图和其他未跟踪文件未改动。
- 先写的失败测试：`red-frontend-answer.log`（Markdown 原样输出）、`red-frontend-message.log`（消息组件尚不存在）、`red-backend-offline.log`（缺少手写汇总）、`red-frontend-linebreak.log`（软换行样式缺失）、`red-frontend-failed-status.log`（失败状态文字被隐藏）。`red-backend.log` 是常规 unittest 的隔离 Redis 启动被沙箱拦截；后续改用仓库的 `offline_tests.py`。
- 前端 `npm run test:patient-records`：14 个带计数的测试文件，共 56/56 通过；另 `PatientRecordAnswer.test.tsx`、`PatientRecordAnswer.dom.test.tsx`、`PatientRecordMessage.test.tsx`、`PartialPublication.test.tsx` 均通过。`tsc --noEmit` 通过，`typecheck.log` 为空。
- 后端通过 `offline_tests.py`：增强及部分发布相关 8 模块共 61/61 通过；默认隔离测试 6/6 通过。此 runner 禁止网络、数据库和子进程。
- `git diff --check` 通过。未连接数据库、未启停服务、未做浏览器复核；首次展示及历史回显的等价性由同一消息组件和 JSON 往返渲染测试覆盖。浏览器视觉与交互需 Claude 复核。
