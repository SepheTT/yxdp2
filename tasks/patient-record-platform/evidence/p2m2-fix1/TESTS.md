# 已执行验证

| 范围 | 实际结果 | 证据 |
|---|---|---|
| 先写真实录制片段测试 | 9 项，13 个失败子断言、3 错误，先红后改生产代码 | test-first.log |
| 最终 M1/M2/修复专项 | 74 项全部通过，其中 fix1 新增 16 项 | focused-final.log |
| 两题原始流程精确重放 | Q03 54/54、Q06 295/295 事件匹配；原事实数均 0 | 两个 *-checkpoint.json |
| 仅替换 gate 的检查点重放 | Q03 12/12、Q06 1/2 可进入新语义核验；没有模拟模型判定 | 两个 *-checkpoint.json |
| 新输入静态预算投影 | 分类 645→115/69，2/1 批；Q06 16 个血氧相关原文凭据进入前 4 批；宽泛剩余仍超预算 | budget-projection.json |
| 后端病历模块 | unittest 报告 Ran 381；1 failure、27 errors，非全绿 | patient-record-module.log |
| 上项唯一 failure 的定向复核 | 1 项通过；是离线 runner 未传 PYTHONPATH 给 CLI 子进程，已修复 runner，无产品修改 | module-cli-recheck.log |
| 前端病历模块 | npm run test:patient-records 退出 0；Node test runner 统计 55 项通过，另外 Chat/Picker 两个自定义测试脚本报告 passed | frontend-patient-records.log |
| git diff --check | 通过 | 工具执行记录 |

27 个 errors 全部是 `TEST_PG_DSN` 缺失：17 个 setUpClass 阻断、10 个测试体 setup 阻断；没有尝试连接数据库。unittest 的 Ran 381 不包含未进入的 setUpClass 测试体，不能将 381-27 称为通过数，也不能将尚未运行的数据库测试称为跳过后全绿。

唯一断言失败 `test_cli_without_policy_is_offline` 的子进程找不到 `app.services.patient_record_pages`，原因是 runner 只设置父进程 sys.path。补充 PYTHONPATH 后只复跑这 1 项并通过。未为本任务修改页面读取或第三层事实整理代码。

本轮按照用户禁止 DB/服务的要求，使用 `run-offline-tests.py`：设置 YXDP2_TEST_MODE，绕过测试包自动启动 DB/Redis 的 fixture，拒绝 socket connect/bind 与 psycopg 连接。没有运行会自动启动服务的标准集成入口。这里的未验证原因是任务授权边界/离线隔离，不声称本轮实际尝试绑定端口后被系统拒绝。

Claude 后续在专用测试环境运行病历模块与 PG 集成；尤其验证本轮工具 match_context 的真实登记/权限/续读、最终引用回查与持久化。单元替身不替代数据库行为。
