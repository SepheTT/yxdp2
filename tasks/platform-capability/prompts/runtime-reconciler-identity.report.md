BLOCKED

旧 Chat 后台恢复身份边界修复，2026-10-08。工作区为 `yxdp2-wt-reconciler`，分支 `fix/runtime-reconciler-identity`；开始时 HEAD 与本地 `origin/main` 同为 `24b26b20651ae25e9eecaf9ed6f141b472fc0a11`。开始时只有既有未跟踪 `.codex-out/`，未改动它。

**结论：后台越界重派发和非法 projection_failed 写入已修复；无身份旧行的一次终态收敛无法在现有约束下实现，且全量验收受 PG 锁表资源限制未全过。** 没有把跳过恢复称为进入终态。没有修改状态/身份约束、制造 runtime 身份、伪造 Source QA 合同或添加迁移脚本。

冻结目标：恢复 owner 只处理有权处理的 turn，无法恢复的无身份旧 turn 合法终止一次，之后不再派发或改行；有身份 turn 的恢复保留。可测条件是同会话混合身份的 PG 复现不再报 CheckViolation、后台多轮不派发/改动无身份兄弟行、有身份投影可完成，及无身份行确有合法终态。最后一项存在下述合同缺口，不能宣称完整 READY。

**亲自核对的根因与证据**

读取了主仓 `tasks/platform-capability/prompts/middle-test-defects.report.md` 末节，以及 middletest 工作区 `tasks/evidence/main-release-20261008/` 的 `middle-full-test.md` 第 6 节、`final-diagnostics.json`、`snapshot-all-diff.json`、`backend-errors-summary.json`。本地源码与记录的链路一致：

1. `_reconcile_projection_failed_chat_turns` 以 `error_code='agent_chat_reconcile_failed'`、非 terminal 且有 runtime_run_id 的行选择会话。
2. `reconcile_session` 展开会话的全部非 terminal turn，以及需要收尾 Host 的 terminal turn。会话被选中并不证明兄弟 turn 已有 runtime 身份。
3. 无 run_id 的普通兄弟行调用 `dispatch_turn`。若被冻结的 dispatch 上下文允许走到 provision，先提交 provisioning 和 `state_version+1`，随后才调用 Runtime provision。
4. provision 失败后，原异常分支无条件写 projection_failed；无 run_id 的普通 turn 不满足 `ck_chat_agent_turn_runtime_identity`，写入失败。之前的 provisioning 提交不会被回滚，下一轮又能重做。

修复前使用真实 PG 约束、真实 dispatch 的 provisioning 写入，仅替换 Node/provider 边界，重现了 `state_version=150696 → 150697` 后的 `ck_chat_agent_turn_runtime_identity` CheckViolation。新回归首次执行 7 项、4 errors，包含上述混合会话复现及无 planned run_id 的直接恢复失败。原始日志：`/tmp/runtime-reconciler-identity-20261008-evidence/red.log`。

历史证据显示 `chat_turn_357673c0…` 无 runtime_run_id、provisioning、version 150696；`chat_turn_579caf4a…` 有 run_id、projection_failed。同属 `372da515-26c0-4c4f-84a9-1405c97affdc`。快照只证明旧行变化，本轮 PG 复现证明上述 causal chain 能产生相同约束错误及版本增长；没有 SSH 或重新查询中间机，不能重建历史每一次改动。

**当前补丁**

| 文件 | 必要改动 |
| --- | --- |
| `backend/app/services/agent_runtime_reconciler.py` | 会话选择要求完整 runtime 身份；调用投影专用恢复模式。后台 owner 不再借兄弟行触发新的 dispatch。 |
| `backend/app/services/agent_runtime_chat_adapter.py` | 增加 `runtime_projection_only`，SQL 在展开会话时排除不完整身份行；默认普通会话恢复路径保留。异常 UPDATE 依据数据库当前行要求两个 runtime ID 都存在，防止非法写入；不依赖 dispatch 前的旧快照。 |
| `backend/tests/unit/test_runtime_reconciler_identity_pg.py` | 新增 7 项真实 PG 回归；真实生产表及约束、唯一测试记录。Node/provider 替身用于失败复现与终态投影；另两项分别模拟 dispatch 已写回身份后抛错及核对 Source QA dispatch 归属。 |
| `backend/tests/unit/test_agent_runtime_reconciler.py` | 核对后台 owner 传递投影专用模式。 |
| `scripts/acceptance/offline_manifest.json` | 纳入新 PG 回归与 owner 测试。 |

回归覆盖：连续三轮 Node 失败时无身份普通兄弟行及 Source QA 兄弟行都不被后台 dispatch、完整行快照不变；有身份 turn 真实取消终态投影只发生一次、下一轮不再被选中；等待态恢复；dispatch 前失败不写非法状态；dispatch 已提交身份后失败仍可合法写 projection_failed；普通会话 Source QA 恢复仍走原 owner；PG 拒绝普通无身份行进入现有非 accepted/provisioning 状态及不存在的 failed/abandoned 状态。

**无法完成的一次合法终态改动**

`core/database_pg.py` 的表定义和初始化 DDL 都规定：普通 Chat 无完整 runtime 身份时仅允许 accepted/provisioning；terminal、projection_failed、lifecycle_blocked 等均要求完整身份。无 run_id 的例外只适用于带 runtime_session_id、受支持 Source QA 版本、read_text 效果、匹配 chat_session_id、64 字符合同 hash、合法执行 token 的 Source QA。将旧普通 turn 伪装为该模式会改变执行身份，不是合法收尾。

状态枚举中没有 failed/abandoned，也没有可用于无身份普通 turn 的其他终态。真实 PG 回归已逐一验证拒绝写入。故在“身份约束不放宽、不手工改旧数据、不迁移”的要求下，不存在所要求的那一次合法终态 UPDATE。

预期旧行变化：无 run_id 的 `chat_turn_357673c0…` 在修好的后台投影恢复中是 **零次改动、零次 dispatch**，仍保留原 provisioning/version；不是一次终态收敛。有身份的 `chat_turn_579caf4a…` 继续原恢复逻辑，若 Runtime 可用并提供可投影终态，会合法进入 terminal 一次，之后不再被后台选中；若 Runtime 持续不可用，仍按原逻辑重试，不能承诺本地补丁会立即使它终态。

普通会话读取仍保留原 accepted/prepare 恢复路径；没有把“无写回 run_id”一律判为不可恢复，因为已有 prepare 的崩溃恢复需要这条路径。它可能对具备冻结 dispatch 上下文的无身份行重新 provision，异常保护只阻止非法 projection_failed 写入。因此这份补丁只证明已观察到的后台循环关闭，不能声称该旧行在所有入口下终态化或永不再变化。

Now：交付本次后台身份边界补丁及验证。Later：若仍要求无身份普通旧行自然进入终态，需要另行明确其合法失败/放弃合同与允许的约束范围；当前没有授权自行新增。Not needed：数据迁移、伪造身份、模型/部署政策改动、重启或发布。

**验证记录**

独立 PG 数据库：`runtime_reconciler_20261008_1135_test`，本机 loopback。使用主仓 Python 虚拟环境及 `FRONTEND_TEST_NODE_MODULES=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/frontend/node_modules`，测试 bootstrap 在应用导入前隔离 DB/network/storage、强制 mock、禁用真实模型路由。

| 执行 | 结果 |
| --- | --- |
| 修复前新 PG 回归 | 7 项，4 errors；已复现原始 CheckViolation |
| 修复后新回归 + owner + 现有 Phase-6 PG 集成 | 66 项全过，0 failures/errors/skips；包含并发 dispatch/reconcile 及已有 prepare 的恢复 |
| `scripts/acceptance/run_platform_acceptance.sh` | 858 项全过，0 failures/errors/skips，170.418 秒 |
| `scripts/test-all.sh` | 退出码 1；unittest 段执行 13585 项，0 failures、3 errors、114 个既有 skips，769.283 秒。三个 error 均为 PG out of shared memory；脚本未进入 HMAC 段。 |
| 单独执行脚本中的 HMAC proxy pytest 段 | 3 passed，退出码 0；不作为整个 test-all.sh 通过的证据。 |
| 独立测试数据库删除 | 已 DROP DATABASE 并核对 pg_database 中剩余 0；删除前连接 0，没有终止其他连接。 |

全量错误位置：`test_ppi_v10_pg.ConcurrentTableV10PG.tearDownClass`、`test_ppi_v7_pg.ConcurrentTablePG.test_query_quota_signal_survives_waiting_for_other_query_workers`、后者的 `tearDownClass`。异常均为 `psycopg.errors.OutOfMemory: out of shared memory`，提示 `max_locks_per_transaction`；其中两个发生于既有 `test_patient_record_api.py` 基类的 DROP SCHEMA CASCADE。没有发现本次新增回归失败。

后续只读核对：现有 PG 实例 `max_locks_per_transaction=64`、`max_connections=100`；另两个任务测试库在 pg_locks 中分别持有 1826 和 1522 条锁记录，另一库还有 152 条。本次测试库在全量进程退出后只余诊断查询自己的锁，无残留测试连接；两个清理失败的 schema 留在本次库内，随数据库一起删除。不同数据库仍共享实例的锁表，因此数据库名称隔离不能隔离此资源限制。

尝试 `/private/tmp` 下一次性 PG 测试实例以隔离锁表；initdb 在 bootstrap 阶段因 `shmget: Operation not permitted` 退出，当前沙箱不允许创建所需共享内存。没有启动新实例，initdb 自行删除 data 目录，剩余目录也已清理。没有修改现有 PG 配置、重启服务、关闭其他任务连接，或为全量测试修改无关 PPI/测试基础设施代码。该环境下不能承诺或宣称 test-all.sh 全过。

验证日志和隔离审计位于 `/tmp/runtime-reconciler-identity-20261008-evidence/`：`red.log`、`targeted.log`、`offline.log`、`all.log`、`proxy.log`、`private-pg-init-failed.log`、`cleanup.json`。定向、离线及全量 unittest 的非本机网络尝试日志均为空，DB 连接审计仅含指定测试库。没有真实模型调用、写 `pharmacy_review`、SSH、服务重启、commit 或 push。

执行命令使用 `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/runtime_reconciler_20261008_1135_test`、`PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python`，分别运行 `bash scripts/acceptance/run_platform_acceptance.sh` 和 `bash scripts/test-all.sh`；两者均指定上述 FRONTEND_TEST_NODE_MODULES 及 TEST_ISOLATION_REPORT_DIR。定向运行：`python -m unittest tests.unit.test_runtime_reconciler_identity_pg tests.unit.test_agent_runtime_reconciler tests.integration.test_agent_runtime_phase6_pg -v`，PYTHONPATH 指向本工作区 backend。

交付判定 BLOCKED：无身份旧 turn 无合法终态；全量验收另被 PG 锁表资源及沙箱限制阻断。已完成授权范围内的后台修复、PG 回归、离线验收、全量实跑与清理。后续需要先明确无身份终态合同，并提供锁资源独立、可启动的 PG 测试环境；未将这些前置条件伪装为已完成。
