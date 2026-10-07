# 逐对象失败隔离

状态：READY。父调度统一失败隔离已完成，最终离线验收通过，测试库已删除。

## 冻结目标

任意对象子执行/准入/采用异常只形成该对象的失败缺口；兄弟对象继续，已封存对象不重跑。父运行通过完整对象分母汇总，存在缺口时需人工核对；病历身份、权限、冻结版本、取消及控制/持久化不可用仍由父级检查终止。

范围：父调度与病历工具参数反馈。未修改 skill/version、模型路由、服务部署或业务数据；无真实模型调用、commit/push。

分支 `fix/per-object-failure-isolation`；起点 `e7b09abf0422e84ba99d6faf3fe436454cda2df7`，与核验时 `origin/main` 一致。起始唯一未跟踪目录 `.codex-out/` 未改动。

## 原始证据与因果链

业务库连接后的第一条 SQL 为 `SET default_transaction_read_only=on`，提交后核验 `SHOW transaction_read_only = on`，仅 SELECT 运行/ledger 元数据，无病历正文。

- Skill `2b37e769-dfcf-42e3-8e2c-32dddb510e1c`；测试版本 `3fb15a5f-9f71-476d-99f1-bbf9e3b195c2`。
- Preview `f496d0ea-4146-429f-9251-5cb177d1657d`：父 failed，`error_text=PATIENT_RECORD_REPRESENTATION_INVALID`，`error_stage=source_identity`。
- 子运行 `ae89d966-d51b-48e1-8b14-edc26d11edc0` 同样 failed/source_identity。items 0/1/2 success；3/4 `record_object_parent_stopped`，子 cancelled/user_stop；5/6/7 `record_object_parent_failed`，6/7 无子运行。

非表格单元请求 `table_text` → slim reader 的 HTTP 422 或 generic reader 的 ValueError → 病历工具入口未提供统一可修正反馈；部分 HTTP 异常被 deep-agent 统一标为 source_identity → 父 observe/start 信任子 error_stage 并抛出 → 共享 dispatcher 取消 active siblings → 父失败收尾关闭剩余 ledger。另一个出口是未 claim 的 Future.result() 异常直接升级父失败。SQL 特例隔离及引用级降级不能封住这些出口。

修复前新增测试实际运行：3 项，失败 2、错误 5；证明共享 dispatcher 尚无对象异常回调，普通失败缺 safe_reason。参数场景的原始父失败同时由业务只读记录确认。

## 实现与理由

- 扩展既有 `workflow_item_dispatch.dispatch_items` 的对象异常边界及 `on_item_error` 持久化回调，复用 user_table_review/workflow_v2 的调度器与 iteration ledger；没有另建病历调度系统。不按异常类或错误码决定是否继续兄弟对象。
- record 父调度不再信任子 source_identity/quota 标签判断整批命运。准入异常、Future 异常、子失败及子结果无法采用均记录对象失败；回调本身的写库失败继续向父传播。live executor 的观察失败不伪造子 terminal。失败项持久化 error_code/safe_reason，保留 attempt 历史和成功对象。
- 父级仍实时复核病历身份/权限、试跑管理员权限、skill 版本指纹和取消；终态汇总前再复核。不从子级报错推断父权限失效或平台不可用。
- 恢复及汇总采用失败也属于对象缺口；无法采用的旧成功子结果只重试该对象。continue 入口以已通过的实时权限/冻结版本检查为依据，不再让历史上继承的 source_identity 阻挡合法重试。
- `BoundDocumentInput.dispatch` 为 slim/generic 两种病历读工具提供同一参数反馈入口：错误返回 `ok=false`、`record_tool_arguments_invalid`、`retryable=true`、明确页码/单元/表示/continuation 修正提示，不能引用。返回之前再次校验授权，身份/权限类错误仍抛出。slim 页码不存在按参数 HTTP 422 表达，不改变公共病历页面 API。
- 保持原 check_items 汇总合同：部分对象成功时 completion=partial，零成功时 not_completed，缺口均 needs_manual。父状态 success 代表完成对象汇总，不代表完整审核或可自动签署。

## 回归与验收

新增 `test_per_object_failure_isolation` 8 项，已登记 `scripts/acceptance/offline_manifest.json`：

1. 任意 start/Future 异常后继续后续对象，无兄弟取消。
2. 父身份检查及失败持久化不可用仍终止。
3. 未知异常、被误标 source_identity 的子错误 → 兄弟 success、父 partial/needs_manual。
4. 两种真实注册读工具的表示错误、页码越界、未知 continuation，由 mock 模型在同一子运行修正；全部对象 complete，attempt=1。
5. 真实父 binding 身份失效仍终止。
6. 历史错误继承 source_identity 的有效父可继续。
7. 无法采用的成功子结果只重试该对象，成功兄弟保持原 child/attempt。
8. 恢复观察无本地 Future 时，已 terminal 的子异常仍隔离，live 子保留终态写入权。

修订旧预期：任意 preclaim 错误不再期待整批失败；单子 quota 标签不再暂停兄弟；SQL 准入失败采用统一错误码。

最终新增模块：8 项通过，12.139s。此前定向相关套件 87 项通过；最终验收包含当前全部新回归。

| 验收 | 执行数 | 失败 | 错误 | 跳过 | 用时 | 退出码 |
|---|---:|---:|---:|---:|---:|---:|
| 平台离线验收 | 811 | 0 | 0 | 0 | 157.546s | 0 |
| 仓库根全量 unittest | 13,544 | 0 | 0 | 114 | 679.057s | 0 |

全量跳过项由仓库已有集成环境/功能条件控制；没有将跳过项宣称为通过。日志 `/tmp/fanisol-acceptance-final2.log`、`/tmp/fanisol-full-final2.log`；新模块日志 `/tmp/fanisol-new-final2.log`。

最终 `DROP DATABASE fanisol_acc_test` / `DROP DATABASE fanisol_full_test` 已完成；删除前各库连接数均为 0，删除后 `pg_database` 返回两库均不存在。仅操作这两个指定测试库。

平台命令：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/fanisol_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
TEST_ISOLATION_REPORT_DIR=/tmp/fanisol-acceptance-final2-isolation \
bash scripts/acceptance/run_platform_acceptance.sh
```

全量命令（仓库根）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/fanisol_full_test \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-fanisol/backend \
TEST_ISOLATION_REPORT_DIR=/tmp/fanisol-full-final2-isolation \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

测试入口在 app 导入前启用 `tests.support.test_env`，不加载 `.env`、强制 mock、禁用模型注册路由并阻断外网及运行中 Redis/Qdrant 端口。最终连接审计 `/tmp/fanisol-{acceptance,full}-final2-isolation/database-connections.log` 仅各自的 `fanisol_acc_test` / `fanisol_full_test`。源码冻结摘要 `/tmp/fanisol-final-source-hashes.json`；后续核验未漂移。

## Now / Later / Not needed

Now：上述离线验收、源码无漂移核验、`git diff --check` 及测试库清理均完成。Later：用户另行授权的真实试跑验证，本次不执行。Not needed：新增服务、模型政策调整、Skill 改造、错误码特例列表、性能基准或部署。

## 最终交付文件与冻结摘要

生产文件：`workflow_item_dispatch.py`、`record_per_object_fanout.py`、`tool_runtime/bound_document_input.py`、`patient_record_slim_tools.py`。测试文件：新增统一隔离回归模块，调整旧 fanout/SQL 隔离断言；验收清单登记新模块。本报告为唯一新增任务说明。

源码在最终两套验收前冻结，完成后 SHA-256 再核验一致：

```text
214e68bba9000870ec81a139d6601f2a9899bcc53e0e5d63b327d471d46d2dd3  backend/app/services/workflow_item_dispatch.py
c42505d0d147e526d6391d171db0d05cb78685675ec040e71d33d34a6902835f  backend/app/services/record_per_object_fanout.py
a51876287090a04189a659e2eb514c9182db6d42fd9acdeb8361b6518ae84227  backend/app/services/tool_runtime/bound_document_input.py
6ba9a4dfe84dcfa7ba6f73326fa9379894a34ffc522269ea629f127b64f1638a  backend/app/services/patient_record_slim_tools.py
a733d89c521e4dbd2da42edde767d5a53da8675da6bc166e91140994a669ac0f  backend/tests/unit/test_per_object_failure_isolation.py
59a4963447941834945ed1a73bc7be88230b76c1538466c0dfb9ee34e3be1999  backend/tests/unit/test_record_per_object_fanout.py
171bf7d20fef6057890c16a7ba9d50aaae302eec066be0a33601c8dc4633dc53  backend/tests/unit/test_per_object_context_txn.py
7ae4a979364e03caf284c396ad4c9fea5780dd0e7b882b5b564e01c277aacea4  scripts/acceptance/offline_manifest.json
```

无 commit/push、无真实模型调用、无应用服务重启、无业务库数据写入；未读取或打印 `.env`，未使用或配置禁用模型/供应商。
