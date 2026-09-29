# P2 M1 fix2 验证

## 修改范围

- 概况：沿用 `document_parse_pages.quality_grade` 的“低可信度”“需核对”评级，分别列页。
- 读原文：按页汇总质量和提示，同页单元只以分隔线区分，保留各单元出处按钮。
- 搜索：同页跨单元的命中片段按 NFKC 和空白归一化后比较；文字相同或包含时合并展示，保留全部物理出处。`total` 为合并后的片段数，`match_count` 为合并前的文字命中次数。

## 执行记录

- 前端回归先失败：`PatientRecordChat.test.tsx` 中同页两单元的质量说明实际出现 2 次，期望 1 次。
- 后端新增两项针对性回归：真实测试库页面状态及评级；同页正文/表格重复搜索与多出处。后端测试启动阶段被沙箱阻止：`tests.support.test_env` 启动隔离 Redis 时 `socket.bind(("127.0.0.1", 0))` 报 `PermissionError: [Errno 1] Operation not permitted`。因此后端测试执行数为 0，未验证通过；待可绑定端口的环境运行。
- Python `py_compile`：4 个涉及文件通过。
- `npm run test:patient-records`：51 个命名测试通过，0 失败；另有 PatientRecordChat 和 PatientRecordPicker/PatientRecordChat DOM 两个脚本通过。完整输出见 `frontend-patient-records.log`。
- `npx tsc --noEmit -p tsconfig.json`：通过，0 错误；输出见 `frontend-tsc.log`。

没有启动或停止应用服务，没有访问 `pharmacy_review_prp_dev`，没有提交或推送。
