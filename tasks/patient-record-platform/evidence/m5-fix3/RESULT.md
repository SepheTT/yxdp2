# M5 fix3 验证记录

- 后端新增 3 个接口用例：追加确认、合并成员、作废版本。隔离测试启动时，`isolated_redis.py` 绑定 `127.0.0.1:0` 被当前执行环境拒绝（`PermissionError: [Errno 1] Operation not permitted`），用例未运行到断言。指定的病历模块命令结果为 4 个导入错误；见 `backend-patient-records-test.txt`。单独执行新增 3 个用例同样在测试启动阶段受阻；见 `backend-red.txt`。
- `npm run test:patient-records`：48/48 通过，包含新增的合并对照表和相似之处用例；见 `patient-records-test.txt`。
- `npm run test:phase0-capabilities`：通过；75/75 路由、25 个开关检查、8/8 Node 用例；见 `phase0-capabilities-test.txt`。
- `npx tsc --noEmit -p tsconfig.json`：通过；见 `tsc.txt`（成功时无输出）。
- Python `py_compile` 与 `git diff --check`：通过。
