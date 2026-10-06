# #686 材料批次自锁修复

日期：2026-10-06。工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-batchlock`；分支：`fix/material-batch-lock`；实际验证 HEAD：`551013f3634c9b34285909732d5ab1723ab4ab05`（#686 合并提交）。本次没有提交、推送、合并、部署或重启服务。

## 目标与完成条件

关闭一个已证实问题：同一就诊的材料批次读取不能等待本运行宿主连接持有的版本行锁；保留冻结版本、实时 ACL 与原文 receipt 的原有核验；外部数据库锁竞争必须有界并使当前子检查进入可解释终态。验收：真实 PG 多连接复现修前 `transactionid` 等待；修后完整三批成功；取消/剩余 wall deadline 不再被该锁无限阻断；大病历、小病历、L7 及独立库全量后端 0 失败，测试库结束 drop。

只处理材料运行的连接/锁边界，不改变分批大小、模型、Skill 配置、检索、证据准入、并发或外部批量截止政策。原有 `tasks/lessons.md` 和既有 `.codex-out` 文件保留。

## 真实问题与代码因果链

用户提供的 Claude 本机证据：父 run `de8ade77-ece9-43c6-b2df-c21b8a7f0e2f`；病历 1223249 子 run `a02de556-4373-4b6c-9371-34cbce2038aa`；encounter `d5405d51-51fe-438d-9244-5d15346bea4b`；version `ece93700-48dc-49af-8465-513ee7f3af36`。11:06:23 启动，最后一次模型调用 11:07:53；11:11 请求取消，超过 900 秒仍 running。84474 idle in transaction，最后查询取消状态，持有版本事务锁；84485 等待 `encounter_versions` 行的 transactionid 锁约 15 分钟。Claude 终止 84485 后运行失败。本次没有重读生产患者原文、重跑真实模型或再次终止生产连接；以下是上述 SQL 与独立读取当前代码的对应关系。

| 连接 | 创建者与调用链 | 锁/事务行为 |
|---|---|---|
| A：84474 对应宿主连接 | `batch_check_service.py:285` 的子线程由 `ctx.conn_factory()` 开连接 → `encounter_skill_run_launch.execute_child()` → `general_task_service.run_skill_sync(conn, ...)` → `_execute_deep_agent(conn=conn)` → `run_tool_runtime_agent(host_conn=conn)` → `run_record_agent(conn=host_conn)` | 开始/进度/终态由外层提交；材料运行和证据门不自行提交。首批报告经 `patient_record_result_contract.validate_report:569` 或 `material_blocks/l7_report.validate:213` 调 `start_run_context(..., lock=True)`，取得版本行 `FOR UPDATE`。 |
| B：84485 对应工具读取连接 | `medication_batches.run_batches:181–187` 新建 Preparation，执行本批用药 block → `Preparation.original/call` → 原 tool dispatcher → `patient_record_tool_catalog.tool_catalog` executor → 原 `_execute_read:77` 再调用 `get_conn()` | `execute_general_tool:64` → `new_qa_context` → `start_run_context(lock=True)` → `authorized_version` → `patient_record_access.version:23–31`，执行证据中的 `FOR UPDATE OF v`；读取后还会 `revalidate(lock=True)` 和 `mark_returned`，最后才 commit。 |

工具 catalog 原先还有一次短连接做 live actor/binding 预检查，但未加版本锁、退出即释放；它不是持续等待的 B。`patient_record_medication_tool.load_list:44` 的独立 repeatable-read/read-only 投影连接只读取冻结 generation，也不是加版本行锁的连接，保持原样。

为什么 A 不提交：报告证据门需要把冻结身份重验与结果写入放在调用方事务边界中。首批 gate 返回后，`run_batches` 继续准备下一批原文；下一子循环的 preparing/prepared/judging 进度回调在准备完成后才有机会运行，因此还没有走到既有 `conn.commit()`。`_general_run_cancel_requested:3245` 在 A 上读取消状态，不会提交或释放先前行锁，正好解释最后 SQL 是取消查询但 A 仍 idle in transaction。

等待关系：Python 同步线程等待 B 的 SQL 返回；B 在 PG 等 A 持有的版本行；A 只有 Python 继续执行才会提交。这是应用层自锁；A 没有在 PG 等 B，数据库看不到完整死锁环，不能指望 PG deadlock detector 自动解除。小病历通常只走单份报告：原文工具连接先读完并提交，最后 gate 才在 A 上锁版本，没有后续批次重锁。

为什么 B 的“读取”原先也要 `FOR UPDATE`：此工具不仅读取原文，还创建 QA consumer 和 returned-source receipt，并在发布交付前重验版本。`start_run_context` 比较 document/file/hash/parse/revision/page manifest，拒绝作废版本及内容变更；`patient_records.py:496–505` 的作废/恢复路径也锁版本并更新 status/revision。锁使“通过冻结重验 → 登记可引用交付”期间不能并发改版本，避免 TOCTOU。直接删锁会弱化语义；改 B 为 `FOR SHARE` 仍与 A 的 `FOR UPDATE` 冲突；提前提交 A 会另改冻结/结果保存边界。最小解法是在同一事务、同一连接上重验与登记。

## 修复与边界

1. `material_blocks/transaction.py` 提供 run-local `HOST_CONNECTION` 与 `material_connection_scope`。仅已有 material_plan 的运行设置宿主连接；作用域退出或异常时恢复 ContextVar。它不持有一个跨模型/进度回调的 savepoint，也不提交事务。
2. 原 catalog 授权/dispatcher 不变。在该作用域内，病历同步 read executors 复用 `dispatch_ctx.host_conn`；对象身份不匹配即 `PATIENT_RECORD_SCOPE_INVALID`。仍调用原 `start_run_context`、`execute_general_tool`、`new_qa_context`、`revalidate(lock=True)`、receipt 登记/返回校验。原文权限、版本锁、同 run/source scope 和模型实际交付门均保留。提交/回滚仍归调用者所有。普通工具调用和异步 Source QA 的原执行方式不变；声明式分批路径没有模型补充 QA 回合。
3. 每次同步病历读取、每次材料报告 gate（含单批失败后的 omission gate）使用短 savepoint，临时设置事务本地 `lock_timeout = min(1000ms, 剩余原就诊 wall budget)`，最低 1ms。各批使用原 started 时间，不能重置截止。正常返回恢复旧 timeout；异常回滚 savepoint，旧设置和外层事务可用性恢复。savepoint 范围只覆盖一次数据库操作，兼容 `run_skill_sync/_run_task` 的进度回调提交。

   `SHOW lock_timeout` 在进入 `conn.transaction()` **之前**执行：原宿主连接 autocommit=false，若进度回调刚提交、连接为 IDLE，该查询先开启调用者拥有的隐式事务，再建立 savepoint。否则 psycopg 会把 `transaction()` 当成顶层事务并在退出时自动 commit。新增真实 PG 负例曾观察到其他连接可提前看到 1 个 QA consumer；修正后该计数为 0，宿主仍 INTRANS，rollback 由调用者执行。详见 `replay-idle.log` 和新增 `test_idle_host_read_keeps_receipts_uncommitted_until_caller_decides`。
4. 外部版本锁超时转为明确 `PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT`。当前**就诊子检查**失败，外层既有失败保存路径写 status/error/ended_at；不将未完成冻结核验伪装成成功 omission，不修改批量中其他就诊的政策。若取消恰好在锁等待中到达，最多等待上述锁上限后进入 failed 终态并保留 cancel_requested_at；本次没有重写“失败与取消竞态谁优先”的全局策略。

1 秒是外部锁竞争的 fail-fast 上限，不是扩充运行预算；接近 900 秒时由剩余预算进一步收窄，已超期的终态核验只能等待 1ms。这样既消除同运行跨连接等待，也避免第三方长事务再次隐藏取消和截止。`lock_timeout` 约束每次锁等待，不是 statement_timeout，也不声称解决模型、网络或所有慢 SQL 的硬中断问题。没有改变连接池获取 timeout、全局 DB 设置或部署参数。

## 回归证据

新增 `backend/tests/unit/test_material_batch_lock_pg.py`，全部使用独立真实 PostgreSQL、多个真实连接和合成材料；生成模型为本地 fake。

- 修前复现：A 经真实报告 gate 获取版本锁，再执行真实取消查询；B 执行真实 catalog 读取；第三连接实际观察 B `wait_event=transactionid`、`pg_blocking_pids` 包含 A，以及 A `idle in transaction`。B 自带 800ms lock timeout / 3s statement timeout，线程 join 有界，结束 rollback，不会挂死。
- 修前完整三批复现：内存中暂时禁用新增连接作用域/锁 guard，恢复原连接边界；60 条合成治疗用药、24/24/12 批，通过真实 catalog/context/receipt/gate，在后续批次遇到 `LockNotAvailable ... encounter_versions`。仅替换运行中函数，没有回退生产文件或导出仓库副本。见 `.codex-out/material-batch-lock/replay-old.log`（1 个预期失败，runner 断言该失败类型后退出 0）。最初修前测试日志另见 `red.log`。
- 修后：同样三批全成功，60 条 facts/ledger 保留、全部原文 read 使用宿主 backend PID；其他连接不能读取尚未提交的 QA consumer，也不能修改被冻结版本；调用方 rollback 后没有残留 consumer。实时用户失效及版本 revision 漂移仍被拒绝。
- 外部锁竞争：超时错误明确；外层连接还能查询，旧 lock_timeout 恢复，未完成 consumer 回滚。
- worker 终态：持锁期间另一个真实连接请求取消，或原 900 秒只剩约 0.2 秒；真实 `_run_task` 失败保存路径写 `failed/ended_at/PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT`，取消标记保留。截止样例断言总耗时 <0.8 秒，取消样例 <3 秒。
- 既有进度回调提交：三个批次仍完成，不出现 psycopg 的“transaction context 内禁止 commit”。
- 进度提交后的 IDLE 连接：读取不自行提交 receipt，其他连接不可见，caller rollback 保持原事务所有权。

最终相关回归 **177 项通过，33.314 秒**，包括新增 PG 锁回归 8 项、250 条大病历/小病历/旧 L7 分批、材料 PG 保存、tool catalog，以及 L7 维度、说明书、草稿、规则门等。两个纯 Mock 草稿测试仅在 fixture 中屏蔽真实 PG lock guard；相应事务语义由新增真实 PG 测试验证，未用 Mock 的成功替代 PG 证据。日志：`.codex-out/material-batch-lock/target-verified.log`。

**最终冻结稿全量后端：12,570 项，0 failures、0 errors、114 skipped（实际执行 12,456 项），557.786 秒，进程退出码 0。** 全新独立库 `material_batch_lock_verified_test` 从空库初始化；生产补丁和测试的 7 个文件 SHA-256 在全量前后完全一致，未在最终全量过程中修改。`git diff --check` 通过。

连接隔离日志仅出现 `material_batch_lock_verified_test`，非本地网络尝试为 0。最终终态确认后，`material_batch_lock_test`、`material_batch_lock_full_test`、`material_batch_lock_verified_test` 三个本任务创建的库全部已 drop；`pg_database` 复核剩余数 **0**。不操作生产数据库或运行进程。证据：`.codex-out/material-batch-lock/full-backend-verified.log`、`final-hashes.json`、`verification.json`、`database-drop.log`、`verified-isolation/`。先前全量在补充事务边界负例期间运行，未作为最终稿的验收证据；本节只采用最后一次完整重跑。

最终全量命令（执行前创建上述空的 `*_test` 库，执行后已 drop）：

```bash
ALLOW_UNSAFE_REPO_STORAGE=true \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/material_batch_lock_verified_test \
TEST_ISOLATION_REPORT_DIR="$PWD/.codex-out/material-batch-lock/verified-isolation" \
TMPDIR="$PWD/.codex-out/material-batch-lock/tmp" \
PYTHONPATH="$PWD/backend" \
PYTHONPYCACHEPREFIX="$PWD/.codex-out/material-batch-lock/pycache" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py'
```

真实 PG 锁回归单独重现可在同样隔离环境运行 `-m unittest tests.unit.test_material_batch_lock_pg -v`；修前完整三批负例 runner 为 `.codex-out/material-batch-lock/replay_old_boundary.py`，仅在内存恢复旧连接边界并断言预期锁超时。

所有临时脚本、日志、hash、数据库隔离记录均位于 `.codex-out/material-batch-lock/`。测试 bootstrap 在应用导入前开启 test mode、跳过仓库 `.env`、mock 模型、使用私有 Redis、限制生产 DB 和非 loopback 网络；本次没有读取仓库 `.env` 或打印患者原文。`ALLOW_UNSAFE_REPO_STORAGE` 仅供 `.codex-out` 下的临时测试 fixture 使用，没有更改应用配置。

## Claude 真实复验步骤（本次未执行）

1. 确认执行 backend/worker 实际加载本补丁，记录代码 SHA/补丁 hash、进程 cwd 与冻结 skill/version；按已有授权处理服务切换。不得把仍运行旧代码的服务当成修后证据。保留相同已批准的非禁用模型、focus、KB、冻结材料计划和预算，不修改 Skill 或发布策略。
2. 同三份病历通过当前授权批量入口跑两次：两个新父 run、六个新子 run。沿用相同 trial/正式模式，每轮请求 `POST /api/v1/skill-runs/batch-check`，输入 `skill_id/skill_version_id/encounters/focus/trial`。旧样本 ID 来自既有大病历报告，发起前核实当前冻结绑定与可执行版本：

| 样本 | encounter_id | version_id |
|---|---|---|
| 1223249 | `d5405d51-51fe-438d-9244-5d15346bea4b` | `ece93700-48dc-49af-8465-513ee7f3af36` |
| B | `92c20642-c4de-40d4-ad2b-a904c1d168d3` | `6ea3cfa0-8ce0-48b3-a92b-de17d1631d59` |
| C | `6fb013d6-efbc-4eda-9354-86038cd01f2a` | `ddacf3e9-064b-402c-b8f9-b76336d43816` |

3. 每轮用 `GET /api/v1/skill-runs/{parent}/batch-check` 及各子报告/trace 核查：开始/结束/终态、真实模型调用时间与 usage、material_batch_plan、逐批条数、draft/gate 状态、wall budget reason。1223249 在首批核验之后应继续下一批准备与模型调用；小病历维持单报告行为。完整冻结导航 expected IDs 与最终 ledger IDs 一致、无重复；每条有可核验结论或具体未查原因。源投影 partial 与专业判断不足不能被本修复当作完整成功。
4. 在两轮过程中观察**这些新 run 的连接**，只记录 PID/state/wait_event/blocking PIDs/事务年龄和版本绑定，不输出患者文本或整段 query。不得再出现同子 run 的连接等待该 run 宿主版本行锁。外部锁竞争若出现，应短时失败为上述专用错误，不能仍 running 15 分钟；无需 `pg_terminate_backend` 才能结束。
5. 抽查每批至少一个事实/问题及可用 KB 引用：绑定 run/version/parse/source_ref/范围/页码/receipt、实际交付与合并后的问题编号一致；跨批原文不能被未收到该材料的模型引用。由药师另行核查临床结论，不能用“未死锁”或“父 run success”代替专业正确性。
6. 另做一项受控取消/竞争检查：准备期间请求取消，确认子运行有 ended_at 且不依赖手工杀连接。若人为持版本锁，只在获得授权后使用短事务和自动 rollback；应收到专用单项失败，其他病历保留原结果。900 秒测试只验证截止，不为复验改大预算。保存脱敏计数与 IDs 即可。

两轮真实复验未执行，不据本报告宣称上线或临床验收通过。当前本地 `origin/main` 已推进至 `ef6648f298cd33cb611cb49c9fe1d9eaff9108ef`（#687 批量子检查截止修复），改动文件与本补丁无重叠；本次保留用户指定现有工作树 HEAD，不混入该独立政策修复。Claude 复验必须记录实际加载的基线及包装层截止，不把 #687 的新行为当成本次测试已证明。

## Now / Later / Not needed

Now：复用宿主连接、保留版本锁和 receipt 核验、材料 DB 锁等待有界、真实 PG 回归及独立库全量验证。

Later：Claude 上述三份病历各两次真实运行与药师核验；另行发布授权。

Not needed：删锁/换共享锁、提前提交证据门事务、全局模型/并发/预算调整、新队列/服务、Skill 接线或 UI 改版。

状态：实现、真实 PG 多连接回归和冻结稿全量后端验证 READY；真实生成模型与临床复验未执行。

READY
