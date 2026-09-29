# 阶段 2 M1 浏览器验收修复

## 四个问题

1. 概况：`processing.SUCCESS` 为 tuple，原表达式与 set 做 `|` 导致 500。改为 tuple 成员判断；失败时聊天区显示带操作名与 HTTP 状态的文字错误，概况结果缺字段时也显示错误文字。新增真实常量测试及独立测试库上的真实页面状态/HTTP 路由测试。
2. 原文：原实现每次只取一个单元。现在一轮按页面阅读顺序装入至多 8000 UTF-8 字节的多个完整单元，只有单元本身装不下时才切分；每个返回单元独立登记出处，continuation 指向下一段或下一单元。离线测试覆盖短单元同轮与长单元跨轮无丢失、无重复。
3. 选择器和页头：使用 `uniqueIdentifiers`、`FIELD_LABEL`、`encounterLocationValues` 生成带标签的去重摘要，入院日期只显示一次；版本状态复用 `versionStatusLabel`，上传时间按中文日期时间显示。绑定视图补充医院与来源。DOM 测试覆盖重复号、日期、中文状态与时间。
4. 搜索：同页同单元同表示内，命中上下文窗口相交或相邻时合并。`total` 表示合并片段数，`match_count` 表示原始命中次数；每条出处覆盖合并后的命中跨度。离线测试覆盖 3 次命中合并成 2 条及出处范围。

## 验证

- 后端离线单元：`backend-offline-unit.log`，65/65 通过，禁止网络和数据库连接。真实常量、原文和搜索新增断言均通过。
- 后端 Python 编译：`backend-pycompile.log`，通过。
- 病历模块原命令：`backend-patient-record-module.log`，发现阶段 4 个导入错误，0 个业务测试执行。隔离测试 Redis 申请 127.0.0.1 端口时被环境拒绝（`PermissionError: Operation not permitted`）。真实 PostgreSQL 页面状态测试未执行。没有连接 `pharmacy_review_prp_dev`。
- `npm run test:patient-records`：`frontend-patient-records.log`，命令通过；51 个 `node:test` 用例通过，另两个 Chat 文件的自有断言通过。
- `npm run test:phase0-capabilities`：`frontend-phase0-capabilities.log`，命令通过；8 个 `node:test` 用例及前置能力检查通过。
- `npx tsc --noEmit -p tsconfig.json`：`frontend-tsc.log`，0 错误。
- Chat 相关现有测试：`frontend-chat-related.log`，9 个测试文件均通过。原 `npm run test:chat-pi-runtime` 通过 `tsx` CLI 启动时因 Unix socket 绑定 EPERM 被阻断，因此以 `node --import tsx` 运行同一组 3 个文件，并连同 6 个相关文件运行通过。

未启停服务，未做浏览器复验；由 Claude 在可绑定端口的环境复跑真实库及浏览器验收。
