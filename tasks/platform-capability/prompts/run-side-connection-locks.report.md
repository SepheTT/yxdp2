# Run 副连接自锁修复与系统排查

日期：2026-10-06。工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-draftlock`；分支：`fix/run-side-connection-locks`；基线 HEAD / 本地 `origin/main`：`30f53097b5eb90d3b5a984d235d1085697f7e053`。未提交、推送、合并、部署或重启服务。原有 `tasks/lessons.md` 与既有 `.codex-out` 文件保留。

## 目标和完成条件

关闭一个问题：运行线程不能同步等待另一个连接取得本线程事务已持有的 run / 冻结版本 / 运行子表行锁。草稿仍为 best-effort，存储失败不能损坏报告事务；必须持独立事务的运行副连接有锁等待上限。验收包括真实 PG 多连接负例、成功/异常终态保存、实际 streaming 入口的合成运行、独立库全量后端 0 failures / 0 errors，结束 drop 测试库。

不修改模型、Skill、材料计划、检索、证据门、并发数、900 秒预算、临床判定或 UI。不调用真实生成模型，不读取仓库/后端 `.env`，不输出患者原文，不复制或导出仓库。临时脚本、日志和隔离记录全部在 `.codex-out/run-side-connection-locks/`。

## 根因及“终止 B 后仍不恢复”

问题 run：`c0f9d0b0-c11d-46be-b501-fe08f979e10d`；skill `c97f625d-3569-4ef6-bb6a-cda89f00b5eb` / version `2d6027fd-10cd-48cc-ad04-733a27b1e240`（当前 DB 只读核实）。用户提供的 L7 / s4 证据与本机 Claude 历史诊断互相对应：

- 2026-10-06 11:43:14 UTC，A = PID 11457，`idle in transaction` 2:53:22，最后查询是 `SELECT status, cancel_requested_at FROM general_runs WHERE run_id=$1`。
- B = PID 10280，`active / Lock / transactionid` 2:52:18，正在 `INSERT INTO patient_record_report_drafts(...)`。
- Claude 在 11:43:54 UTC 调用了 `pg_terminate_backend(10280)`，返回 true。随后只查询了 **11457 和 10280** 的状态，11:44:10 UTC A 仍 idle in transaction。11:44:17 的查询显示 run 仍 running，模型调用仍只有原来的一次。11:49:29 开始本地栈重启。
- 本次只读查询当前 DB：该 run 是 `deep_agent / tool_runtime_v1 / studio_eval`，created_at = `2026-10-06T08:49:51.651065+00:00`，started_at 为空；最终 `failed / startup_recovery`，ended_at = `2026-10-06T11:49:49.743602+00:00`，错误是 2 小时 stale 回收。只有一条回收事件，草稿为 0。未重跑或修改该 run。

原始本机历史记录：`~/.claude/projects/-Users-ryan-Documents-dev-vscodeprjs-yxdp2/adf39573-044a-4822-8b18-bd9f12d6dab4.jsonl`，诊断记录索引 23729–23767。本次只提取事务诊断、时间、PID、命令类型与终态元数据，没有输出患者或模型正文。

第一处等待：`material_blocks/runtime.py:619` 同步调用原 `drafts.persist()`；它另开 B。`patient_record_report_drafts.run_id` 外键检查取得父行 `FOR KEY SHARE`，与 A 的 `FOR UPDATE` 冲突。`label_catalog.freeze()` 原来在主连接锁 run 并写 options；外层事务尚未提交，普通取消 SELECT 不释放这个锁。Python 等 B、PG 的 B 等 A；A 在 PG 内只是在等客户端，因此数据库 deadlock detector 看不到完整的应用层环。模型预算和取消检查只能在 DB 调用返回之后运行。

**第二处等待是独立的确定代码缺陷，解释为什么只杀 B 不够：** streaming deep-agent 在 `skill_run_service.py:861` 的 `with get_conn() as agent_conn` **内部**调用 `_finish_streamed_execution()`。旧代码在 execute 返回后、主连接尚未提交前，调用 `_update_run_success()`；后者再开 C，并对同一 run `SELECT ... FOR UPDATE`。A 即使只持 `FOR NO KEY UPDATE`，C 的 `FOR UPDATE` 仍会冲突。旧 `_finish_streamed_execution()` 的异常分支还会在未释放 A 时另开 failed writer，形成第三次等待。

所以草稿 B 被终止、异常被 best-effort handler 捕获之后，线程能够走到报告核验和终态保存，又在 C 的 SQL 阻塞；不需要发生第二次模型调用。Claude 后续 PG 查询只筛选旧的两个 PID，不能排除新 C。这个 run 的 `studio_eval`、空 started_at 和无 started 事件也符合 streaming 直接执行路径，而非 `run_skill_sync()` 的 started 提交路径。

没有重启前的 Python 栈或 C 的现场 PID，不能把它们伪装成已采集证据。但以上调用顺序直接来自当前代码，真实 PG 回归独立重现了“execute 已返回 → success 副连接被 A 阻挡 → failed 副连接仍被 A 阻挡”。另一个负例也证明：杀一个草稿连接不会释放 A，后续修复轮次的新 INSERT 仍能再次等同一 A。两条路径都已修复，未假设杀一次连接能够结束运行。

## 实现和事务边界

1. `drafts.persist(..., conn=conn)`：所有保存、取消前审核、失败审核和最终审核调用都明确传入运行主连接（`material_blocks/runtime.py:619,622,681,692,704`）。用已有 `bounded_lock_wait()` 建立短 savepoint：最多等待 `min(1000ms, 剩余运行预算)`，最低 1ms；成功恢复旧设置，SQL 错误回滚 savepoint。没有重试，不提交、不回滚主事务；返回 false 并记录 run/round/operation，日志不含模型或患者正文。Standalone 调用保留，但同样有界。
2. Streaming 成功终态复用 `agent_conn`：`_finish_streamed_execution(..., conn=agent_conn)` → `_update_run_success(..., conn=conn)`。最终报告、receipts、草稿和终态事件在执行线程的最终边界一起 commit。直接调用 `_update_run_success(conn=host)` 本身不提交 host，提交权属于完成执行的宿主。
3. Streaming 异常先 `conn.rollback()`，释放本线程的 run / 版本 / receipt 锁，再用独立、有界的连接保存 failed。这样 failed 不被外层异常退出再回滚。终态存储本身发生 SQL 错误也走这条路径；若数据库持续不可用，错误继续抛给 streaming 上层并记录日志，不无限等待或宣称 success。
4. `label_catalog.freeze():237` 改为 `FOR NO KEY UPDATE`：此操作只更新非键 options，仍需串行更新和终态/actor/declaration 检查，不需要排斥 FK `KEY SHARE`。真实 PG 验证新锁允许另一连接插入子表，但仍排斥另一个目录更新锁。
5. `core/database.py:100` 的 `bounded_run_connection()` 仅管理新借出的独立连接。统一 1000ms **session** lock_timeout，初始化时提交会话设置，使它跨 child/progress commit 仍生效；结束先提交或回滚其自身事务，恢复旧 setting，恢复失败即关闭连接，避免污染连接池。不自动重试。超时记录 `RUN_SIDE_CONNECTION_LOCK_TIMEOUT` 后向已有 best-effort 或 fail-closed handler 抛出。连接池获取仍使用现有有限 acquisition timeout；没有改变全局 pool 或数据库配置。真实 PG 路径不会跳过保护；非 PG adapter 分支只支持原有离线 Mock fixtures。

为什么不提前提交主事务：`general_runs` 的目录行本身无需在整个模型运行期间独占。其当前寿命来自宿主事务，streaming 主连接此前没有 progress commit；版本/实际交付 receipt/结果门也在这个事务内。单纯为“释放 run 锁”增加中途 commit，会一并释放版本锁并改变证据、冻结及报告的原子边界。本次减弱 run 行锁的强度、移除与自身争锁的副连接，并在已有最终边界提交；没有把证据事务拆开。正常非 streaming 的既有进度提交边界保持不变。

草稿仍是复盘数据，不是报告发布条件。合法的 success/failed 报告结果正常提交时保留草稿；如果执行线程抛异常、主事务整体回滚，未提交的草稿也回滚。这是复用主事务的明示取舍，避免为了草稿保存修改临床结果事务语义。

## 系统排查清单

以连接创建点、事务提交点、直接 SQL 和调用到的领域服务为依据。初始化后的真实 PG 中，直接引用 `general_runs` 的 FK **共 7 条**：drafts、events、general_runs.parent_run_id、encounter_run_bindings、library_saved_artifacts，以及 iteration_items 的 parent/child 两列。还追踪了 `patient_record_qa_runs.general_run_id → encounter_run_bindings.run_id` 的间接关系及冻结版本锁。

下表行号对应本补丁。`NKU` = FOR NO KEY UPDATE；`KS` = 外键检查 FOR KEY SHARE。普通非键 UPDATE 通常取得 NKU；插入父行尚未提交时，即使没有显式 FOR UPDATE，副连接 FK 检查也会等待父事务。SQL 的表级 RowExclusiveLock 本身不是此次互相阻挡的原因。

| 点（文件:行，均相对 backend/app/services） | 表 / 锁 | 是否可能冲突及处理 |
|---|---|---|
| `material_blocks/drafts.py:24,37`；`material_blocks/runtime.py:619,622,681,692,704` | drafts INSERT 的父 run KS；review UPDATE 的草稿行 NKU / 唯一键等待 | **是，已修复**。运行 save/review 同一主连接、短 savepoint；外部竞争超时 false，只记日志；standalone 同样有界。 |
| `material_blocks/label_catalog.py:237,266` | general_runs 原 FOR UPDATE → NKU，随后 options UPDATE | 主连接，不创建副连接。只需串行非键更新；新锁兼容子表 KS。调用方 `runtime.py:476` 已有 bounded savepoint；不删冻结检查，不提前提交。 |
| `skill_run_service.py:861,879,1149,1191,1193,1277` | streaming finalizer 的 general_runs FOR UPDATE / UPDATE、general_run_events FK KS | **是，已修复第二次自锁**。success 复用执行连接；异常先 rollback 再独立 failed；standalone finalizer 有 session timeout 和 savepoint。 |
| `general_task_service.py:4578` | default prompt 进度 INSERT general_run_events；run KS、(run_id,seq) 唯一键等待 | **是，已修复**。仍用独立连接及时向 SSE 提交；1000ms session timeout，失败只记日志，不影响报告。event service 的至多 5 次 seq 冲突循环不会吞掉 SQL lock timeout。 |
| `general_task_service.py:5581` | background 异常 writer UPDATE general_runs、INSERT events | 外层主连接正常已退出；另一个并发 writer 仍可能争锁。现在独立连接统一有界；保留原失败保存及日志逻辑。 |
| `general_run_lifecycle_service.py:44`；`general_task_service.py:1711` | child reservation / cancel 的 pg_advisory_xact_lock（invocation键） | 不是 run 行 FK 锁，但会等待；独立 child 使用 wrapped connection，故同样受1000ms上限。成功绑定在模型前commit，不持该事务锁跨模型调用；未删除其cancel原子性。 |
| `general_run_lifecycle_service.py:89,109` | mark_run_terminal：run UPDATE；独立终态 event INSERT FK KS / seq | **是，已修复**。两段独立事务都有限。终态先 durable，best-effort 事件失败不回滚终态；UPDATE 超时抛异常。 |
| `general_run_lifecycle_service.py:134,138,404` | async/sync/custom-factory heartbeat UPDATE 同一 general_runs 行 | **是，已修复**。新连接统一有界；接收显式 conn 的 UPDATE 也有短 savepoint。heartbeat handler 捕获，下一正常心跳周期再尝试；不阻塞主运行退出。 |
| `general_run_lifecycle_service.py:253,314,326` | 取消意图 UPDATE 同一 run/descendants；cancel/cleanup events FK KS / seq | **是，已修复**。UPDATE 有界，冲突抛错不假报取消成功；best-effort 事件在单独 bounded savepoint 内，错误不毒化已写取消意图。 |
| `tool_runtime/orchestration_tools.py:1982` | run_skill 子连接 INSERT general_runs(parent_run_id)、events、encounter bindings | **是，已修复**。同步父运行等待 child；parent FK 或复用子行可能争锁。子连接 session timeout 跨整个 child 的既有 commit；原 child exception / observation handler 返回可解释失败。不得借此提交父事务。 |
| `tool_runtime/orchestration_tools.py:375,2078` | failure snapshot SELECT；artifact bridge 写 chat/files/messages | 不是 run FK writer；failure snapshot 无行锁，bridge 没有上述 FK，也不在运行主事务锁同一 run。保持原连接方式。 |
| `tool_runtime/patient_record_tool_catalog.py:79,92,191` | _execute_read 新建 QA/receipts，版本 FOR UPDATE；QA continuation 版本 FOR UPDATE；预检普通 SELECT | **是，已修复剩余 fallback**。planned material read 已按 #690 复用主连接及 budget-aware retry；普通 read 与 QA continuation 的独立连接现在 session 有界。预检纯 SELECT 不加保护、不提交主事务。 |
| `patient_record_sourceqa_service.py:112,125,197,208,216` | QA consumer INSERT（间接 FK）；QA 状态 FOR UPDATE/UPDATE；finish/return 版本 FOR UPDATE 和 receipt 写入 | **是，已修复**。异步 consumer/checkpoint/publication/terminal/delivery 保留独立事务，全部有限；失效按原 QA failure 或外层 run failure 处理。模型 resolver、live 预检、索引调度连接没有 run 锁，保持原方式。 |
| `managed_external_operation_executor.py:142,316,473,482,515` | 外部写 guard 对 general_runs FOR UPDATE；started/finished/read events run KS / seq | **是，已修复**。必须独立提交 started 后才允许出站，不能换主连接；guard connection 统一有限。claim 超时在网络请求之前抛错；finish 失败交原未确认写入/终态链处理，不增加网络重试。 |
| `general_workflow_v2_runtime.py:1372` | ExecutionContext.conn_factory 的所有副连接 | **统一入口**。包装调用方/默认 factory，下面各 worker/forwarder/table/child 都继承跨提交的 session timeout；不在多线程间共享 coordinator 主连接。 |
| `general_workflow_v2_executors.py:1788,1896` | child cancel forwarder UPDATE 子 run；skill worker INSERT child parent FK、events/bindings | **是，已处理**。以上 wrapped factory；forwarder 超时记录 warning 后可再次观察，stop join 仍有限；child failure 走原 NodeFailure，不能一直等待父锁。 |
| `general_workflow_v2_executors.py:445,576,982,1016,2195,2361` | 文档/grounded units/KB search、外部能力解析、表格读材 | 多数普通 SELECT / retrieval，非 run FK writer；共同 factory 也有界。实际外部 effect 的写 guard另列；表格后续冻结另列。 |
| `general_workflow_v2_runtime.py:294,319,1112` | 取消状态/iteration advisory projection SELECT | 无行锁，正常不与 A 冲突；使用共同 factory。 |
| `general_workflow_v2_runtime.py:388,1244,1330` | coordinator 主连接 UPDATE trace / freeze checkpoints；session try advisory executor lock | 同一主连接，checkpoint commit 后才派发 workers；`pg_try_advisory_lock` 不等待。没有同步调用另一个 parent writer时仍持 checkpoint 更新锁的路径。 |
| `batch_check_service.py:111,143,169,175` | freeze parent FOR UPDATE / UPDATE、创建 general_runs children(parent FK)、iteration ledger INSERT | 全在同一主连接冻结，子创建 `commit_launch=False`；正常冻结/准备 commit 后才 dispatch，不能把这些操作拆到副连接。 |
| `batch_check_service.py:182,195,328,350` | control heartbeat run UPDATE；child cancel UPDATE；child 独立执行连接 | **是，已处理**。child 继承 wrapped factory；control_conn 复用 coordinator，心跳/取消操作本身的 bounded savepoint 保证对子运行锁等待有限。 |
| `batch_check_service.py:288,364` | prepare/retry 同连接创建 child + ledger 后 commit；future failure 修正 queued child UPDATE | prepare commit 在提交 future 前；control 不保留子运行行锁再等待 future。独立 child 锁有界；PG 控制失败按原上层失败路径停止派发。 |
| `batch_check_service.py:453,712` | API authorize/continue/cancel 的 parent FOR UPDATE；取消 active child UPDATE | **是，已修复 active-child 竞争**。授权锁及取消写入有 bounded savepoint；cancel 不宣称一个未写成功的意图已生效。continue 持 try advisory executor lock后才重新派发。 |
| `encounter_skill_run_launch.py:68,114` | load/retry child FOR UPDATE、版本 FOR UPDATE / skill_version SHARE；clone parent FK、binding FK | 在提供的 child/control 连接上，无内部 get_conn。运行 child 继承 wrapped factory；冻结后 run_skill_sync 提交 running/started 再执行模型；retry 由 executor try lock防止旧执行者仍活跃时重跑。 |
| `workflow_v2_iteration_store.py:21,64,82,108,122,141` | iteration INSERT parent/child FK；attempt/response/result FOR UPDATE / CAS UPDATE | 无内部新连接。batch control或wrapped worker factory；模型调用前后写 cost/response，结果与 item terminal同事务。storage失败停止派发，不能把草稿的 best-effort 套用到必需 ledger。 |
| `table_review_service.py:125,232,346,537,547` | freeze general_runs FOR UPDATE / UPDATE；iteration ledger FK、cost/model_response/result 行锁 | **是，已统一处理**。所有执行连接来自 wrapped factory，commit 后调用模型；异常转 workflow_table_store_failed/NodeFailure，不增加模型重试。parent/table-items session executor锁是 try advisory，非等待。 |
| `table_review_service.py:593,658` | public continue/cancel UPDATE general_runs | 无内部副连接；table freeze/checkpoint 已在模型调用前提交，执行 workers不长持 parent row。此类请求没有本任务自锁环；运行侧的 parent writer现有统一上限。未扩展为全平台 API SQL 超时政策。 |
| `general_agent_runtime_service.py:628`；`deep_agent_tool_runtime_service.py:3245,3835` | 附件 chunk 普通 SELECT；取消普通 SELECT；material agent传 host_conn | 没有 run FK 写或同 run行锁。deep_agent的 material/tool/external/child路径已按以上实际服务追踪，没有额外隐藏写连接。 |
| `patient_record_medication_tool.py:41` | 独立 repeatable-read/read-only 药物投影连接 | 仅读冻结 generation，不加版本 FOR UPDATE，不写 QA/receipt，无上述 FK；保持原样。 |
| `library_saved_artifact_service.py:129` | library_saved_artifacts INSERT run FK KS | 用户手动“保存产物到资料库”，不是上述 runtime 自动回调；服务接收调用者 conn、不内部开连接。已列入全部 FK 清单，未改变此独立产品功能。 |
| `tool_runtime/assets/tool_runtime_helper.py:230`；model registry audit | SQLite sandbox本地库；LLM audit的 run identity为审计值 | 不写上述 PG run FK表、不加同 run行锁。没有因此引入全局数据库/模型审计策略变化。 |

排查原始搜索清单留在 `connection-sites.txt`、`run-write-sites.txt`、`runtime-lock-sites.txt`。上表没有把“表名有 run_id”误当成外键，也没有把 plain SELECT 误当成行锁。

## 验证

新增 `backend/tests/unit/test_run_side_connection_locks_pg.py`：真实 PostgreSQL 两/三连接、全合成数据，无模型网络；测试 SQL 使用 5 秒 statement ceiling，连接建立 2 秒，thread join / streaming waiter 均有上限。覆盖：

- 修前 FK `transactionid` 等待及实际 pg_blocking_pids；只终止**测试库**副连接后，第二个 writer再次等同一宿主。
- 主连接 save/review、重复主键真实 SQL 错误、未提交可见性、rollback和原 timeout恢复，保存不自行 commit。
- 尚未提交的父 run：副连接失败、同主连接成功；仅减弱目录锁不是完整修复。
- 草稿行被另一个事务锁住：一次 timeout → false，主事务仍能写 success；standalone FK竞争不重试。
- NKU 与子表 KS 的兼容性，以及两个冻结 updater之间的排斥关系。
- 独立连接 session timeout 跨 commit有效，异常后恢复原 4s 设置及事务可用性；heartbeat/terminal writer有限。
- 原 streaming finish在execute已返回后仍争主锁，success/fallback-failed 两连接都受阻。
- host finish把草稿与终态一起提交；执行异常先释放锁，再独立 durable failed；terminal event真实 SQL异常不把success误保存。
- **实际 stream_skill_run入口**，合成deep-agent返回前持有run锁并触发草稿真实SQL错误，8秒内结束且保存success/ended_at；不是仅Mock finalizer返回成功。

补充 `test_l7_label_sections.py` 断言 runtime每一次draft save/review都传**同一个**host连接，防止只修第一轮、漏掉失败/取消审核。

相关执行证据：早期目标组34项/18.268秒，相邻组235项/17.864秒，streaming修复组61项/13.690秒，最后目标组102项/14.783秒，均通过。这些组有重叠，不相加冒充独立覆盖数。日志在 `.codex-out/run-side-connection-locks/`。

**最终冻结稿全量后端：12,758 项，0 failures、0 errors、114 skipped（实际执行 12,644 项），553.469 秒，退出码 0。** 全新独立库 `run_side_connection_locks_verified_test` 从空库初始化；16 个后端修改文件的 SHA-256 在全量前后完全一致，未在最终全量中修改代码。新增真实 PG 多连接守护 14 项全部实际执行。`git diff --check` 通过。

进程含 bootstrap/退出总时间 563.974 秒；外层测试 runner另有1800秒进程上限，不能无限挂死。证据：`full-backend-verified.log`、`verified-start-hashes.json`、`verification.json`。`verified-isolation/database-connections.log` 仅出现 `run_side_connection_locks_verified_test`，非本地网络尝试为0。

早期全量也有12,753项通过，但它启动后发现并补修了streaming finalization，不作为最终稿验收。上述数字来自最后一次冻结后完整重跑；不混用旧测试结果。

最终进程退出后，本任务创建的 `run_side_connection_locks_test`、`run_side_connection_locks_full_test`、`run_side_connection_locks_verified_test` 已全部 drop；`pg_database` 复核剩余数 **0**。证据：`database-drop.log`。没有停止、终止或修改生产服务/数据库连接；pg_terminate_backend只在独立测试库负例中执行。

最终全量命令（运行前创建全新 *_test 空库，运行后已drop）：

```bash
ALLOW_UNSAFE_REPO_STORAGE=true YXDP2_TEST_MODE=1 LLM_MOCK_MODE=true \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/run_side_connection_locks_verified_test \
TEST_ISOLATION_REPORT_DIR="$PWD/.codex-out/run-side-connection-locks/verified-isolation" \
TMPDIR="$PWD/.codex-out/run-side-connection-locks/tmp" \
PYTHONPATH="$PWD/backend" \
PYTHONPYCACHEPREFIX="$PWD/.codex-out/run-side-connection-locks/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py'
```

实际采用 `.codex-out/run-side-connection-locks/run_full_verified.py` 包装上述命令，记录PID、hash、退出码及外层超时。单独复现守护时在同样隔离设置和独立空库下运行 `-m unittest tests.unit.test_run_side_connection_locks_pg -v`，也必须结束drop。

测试bootstrap在应用导入前启用test mode、跳过root/backend `.env`、mock模型、开私有Redis并限制生产DB/非loopback网络。`ALLOW_UNSAFE_REPO_STORAGE`只允许临时fixture位于`.codex-out`，没有修改应用配置。

## Claude 用 L7 跑 s4 一次的真实复验步骤（本次未执行）

1. 确认 backend实际加载本补丁，记录进程cwd、HEAD、上述文件hash及启动时间；按既有服务操作授权加载代码。旧进程不会因为文件已改自动具备全部新行为。不修改Skill、发布状态或模型路由，使用原已批准、非禁用的精确模型。
2. 从当前UI/API重新确认L7的完整skill/version ID及s4冻结encounter/version绑定。按原问题的**saved-version streaming studio_eval**入口 `POST /api/v1/skill-editor/{skill_id}/versions/{version_id}/preview-stream` 跑一次（保持现有 `inputs`、附件和 `runtime_options`），保持focus、KB、材料计划和预算一致；从响应 `X-Run-Id` 记录新run ID。不能用batch或queued成功代替streaming问题复验。
3. 记录新run的首轮模型开始/返回、草稿保存/审核状态、最终trace/status/ended_at；终态与输出必须持久化，刷新页面仍可读。草稿内容只在原有受控owner接口人工查看，不写入报告/终端。草稿若因外部竞争丢失，应有 `PATIENT_RECORD_DRAFT_STORAGE_FAILED` 的run/round/operation，而报告继续核验。
4. 观察新run的连接元数据及blocker：PID、state、wait_event、pg_blocking_pids、事务年龄即可；不要输出SQL参数、患者/模型正文。查询**全部相关连接/等待边**，不要只盯原先A/B PID。既不能出现draft副连接永久等自己的host，也不能在模型返回后出现stream finalizer的新连接等host。无需pg_terminate_backend才能完成。
5. 核查最终报告的原文/KB引用仍属于本次run、冻结version/parse和实际交付receipt。没有材料/依据的项继续是明确未完成或需确认；“未挂死”不是临床正确性验收，临床内容由药师核查。
6. 如果运行接近原900秒预算，记录budget reason和真实terminal；不要为复验调大时限。如果现场仍卡住，在重启/杀连接**之前**保存当前所有blocker和安全的Python调用栈（函数/文件/行号，不抓locals正文），以区分数据库等待和模型网络等待。本任务不要求额外真实模型轮次或人为持锁实验。

Now：连接/事务边界修复、锁等待上限、PG多连接回归、全量后端和清理。Later：上述L7/s4单次真实复验、临床核验及另行发布。Not needed：提前提交证据门、移除版本锁、全局超时/模型政策、增加服务、调并发/预算、Skill接线。

状态：实现、系统排查、真实PG回归、最终全量和测试库清理完成；Claude真实模型/临床复验尚未执行。

READY
