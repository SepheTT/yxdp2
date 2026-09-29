# P2 QA 对照开关离线证据（2026-09-28）

目标：仅六个 `patient_record_qa_*_v1` 任务可在显式设置 `PATIENT_RECORD_QA_COMPARISON_MODEL=deepseek-v4-flash` 时使用对照模型；正式任务路由仍为 qwen3.8-27b。

## 执行结果

- 先写测试。标准 Python 测试入口在执行用例前被 `tests.support.test_env` 的隔离 Redis 临时端口绑定阻断：`PermissionError: [Errno 1] Operation not permitted`，见 `canonical-bootstrap-blocked.log`。没有连接数据库或调用真实模型。该环境无法取得标准入口的先红后绿结果。
- 在 `YXDP2_TEST_MODE=1` 下，仅跳过会启动隔离 Redis 并初始化测试数据库的 `test_env.bootstrap()`，执行纯离线的 `test_patient_record_models`、`test_patient_record_p2m2`、`test_patient_record_qa_comparison`：47/47 通过，见 `backend-targeted.log`。此运行不是完整的标准后端套件。
- 答案卡片静态渲染测试通过，见 `frontend-answer.log`。
- `npm run test:patient-records` 通过：14 个 Node 测试组共 55 项通过，另有 PatientRecordChat 与 PatientRecordPicker DOM 脚本通过，见 `frontend-module.log`。
- `tsc --noEmit --incremental false` 通过，见空的 `frontend-tsc.log`。`git diff --check` 通过。

## 安全与限制

- 对照分支按 `m.model_name` 精确查询 `llm_model_registry`，要求模型和供应商均 `enabled`、具有 `chat` 能力、且只有一个候选；继续调用 `assert_model_allowed`、`assert_api_base_allowed`。未命中、歧义、禁用或禁用别名/地址均失败，无默认回退。
- 对照分支在 `ensure_patient_record_task_routes` 前返回，离线测试断言该函数及 `upsert_task_route` 未调用；未进行实际数据库快照对比，因为本任务禁止连接数据库。正式路由代码未修改。
- 此环境不能绑定临时端口。请 Claude 在可绑定端口、隔离测试库可用的环境中运行标准病历后端模块套件；不要连接生产数据库或调用真实模型。参考命令：`PYTHONPATH=backend PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest discover -s backend/tests/unit -p 'test_patient_record*.py' -v`。
- 工作树原有的 `frontend/tsconfig.json` 修改及其他未跟踪目录/日志未触碰；未提交或切换分支。
