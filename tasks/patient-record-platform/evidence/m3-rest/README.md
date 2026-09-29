# M3.3 / M3.4 / M3.6 验证记录

- `backend-search-reading.txt`：真实 M2 回放样例 1 第 28 页“甲泼尼龙”、样例 3 第 40 页“哌拉西林”，加接口与裁剪边界测试；15/15 通过。表格文字与结构的重复表示只计一次。
- `backend-patient-records.txt`：`test_patient_record*.py` 全部 142/142 通过，使用隔离测试库 `pharmacy_review_prp_test`。
- `backend-full.txt`：全量 10,454 项；91 failures、219 errors、63 skipped。与指定 M1 前基线逐个比较见 `baseline-comparison.json`：当前 310 个失败 ID，基线 306 个；新增 5 个均为已知沙箱 `ps` / 进程起始时间相关测试，另有 1 个基线失败不再出现，其他新增失败为 0。全量测试本身未全绿。
- `frontend-patient-records.txt`：22/22 通过，包含目录跳转、连续搜索定位、零结果与失败区分、表格两种状态、目录进度阶段。
- `frontend-route-ledger.txt`：75/75 路由登记一致。
- `frontend-phase0-capabilities.txt`：8/8 通过。
- `frontend-tsc.txt`：`npx tsc --noEmit -p tsconfig.json` 退出码 0，无输出。

未启动服务、连接应用库或 `pharmacy_review_prp_dev`，未发送真实模型/OCR 请求。按任务纪律未做浏览器实测；1366/1440/窄屏表现仍需在允许启动服务的验收阶段以浏览器确认。
