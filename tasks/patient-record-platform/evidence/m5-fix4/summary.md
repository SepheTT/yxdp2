# M5 fix4 验证记录

- 范围：病案号和入院日期相同、住院次数不冲突时允许人工核对后追加或合并；`matched_by=medical_record_no+admission_date`，提示 `admission_count_missing`。医院未确认时同时保留 `hospital_unconfirmed`。
- 测试先行：`upload-red.log` 和 `merge-red.log` 各有 1 个新增前端用例失败；实现后 `upload-green.log` 3/3、`merge-green.log` 9/9 通过。后端新增用例的预期失败运行被本机端口绑定权限阻断，见 `backend-red.log`。
- `npm run test:patient-records`：通过，14 个测试文件共 51 个 TAP 用例，见 `frontend-patient-records.log`。
- `npm run test:phase0-capabilities`：通过，路由登记 75/75，其他检查脚本通过，另有 8 个 TAP 用例通过，见 `frontend-phase0-capabilities.log`。
- `npx tsc --noEmit -p tsconfig.json`：退出码 0，见空输出的 `frontend-tsc.log`。工作区已有的 `frontend/tsconfig.json` 改动未纳入本次修改。
- 指定后端模块命令：退出码 1，测试环境导入时隔离 Redis 试图绑定 `127.0.0.1` 临时端口，报 `PermissionError: [Errno 1] Operation not permitted`；0 个业务用例执行，unittest 报 4 个导入错误。见 `backend-module.log`。未运行后端全量测试。
- 后端四个变更文件 `py_compile` 通过；`git diff --check` 通过。
