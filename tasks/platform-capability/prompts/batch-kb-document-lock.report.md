# 批量子检查 kb_documents 行锁修复

日期：2026-10-06。工作树：`yxdp2-wt-kblock`；分支：`fix/batch-kb-document-lock`。
基线 HEAD：`668b06268`，已含 #697 (`eb639bec6`) 和 #699 (`bc85648f5`)。

## 目标与完成条件

消除确认说明书读取之间的排他行锁：三个独立运行主事务同时读取同一组确认卡，全部返回可引用章节，且不依赖其他运行提交。保留确认卡/源快照一致性、ACL、证据资格和 #699 锁等待上限。真实 PG 并发回归通过，独立空库全量后端测试零失败，测试库结束后删除。

本次只改说明书读锁。没有修改 skill、模型、批量并发度、运行事务提交策略或部署状态；没有提交、推送。

## 原始故障与本机只读核实

批量能力 `a24a56ef-2498-4951-bf1b-404a53a15af1`，版本 `7e815907-b3d7-43c7-ab62-8a41955c5fa0`；子能力 `2b37e769-dfcf-42e3-8e2c-32dddb510e1c`，版本 `fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516`。用户提供的同三份病历是 1238805、1217263、1223249；最后一份两轮失败，单独 L7 同类病历成功。

直接连接本机 PG，设置事务只读和 3 秒 statement_timeout，仅读取运行状态、时间、身份字段、冻结目录中的 doc_id。未读取/输出患者原文、报告正文或 `.env`。

| 轮次 | 父运行 | 失败子运行 | UTC 开始 → 结束 | 总耗时 |
|---|---|---|---|---|
| 1 | `1afeb5e5-589e-4afa-878b-32c1e0491418` | `e6d8633f-8b5e-46fc-abbc-a359fd615aee` | 13:01:31.426549 → 13:02:06.209456 | 34.783 秒 |
| 2 | `821ab967-79c5-4913-be90-f516fcc56a4c` | `35ae677d-87c2-4dee-a9b5-6965e121509f` | 13:02:48.083021 → 13:03:23.856102 | 35.773 秒 |

两条记录均为 `failed`，error_text 均含 `lock timeout`、`kb_documents` 和 `(18,15)`。这里的约 35 秒是整个子运行耗时，不是 #699 的锁等待设置值。

当前 `ctid=(18,15)` 对应 `e2ae073a-4a4a-4661-8927-8d97c5e015e0`，为 `drug_label / confirmed`。ctid 会随更新改变，本次映射仅表示查询时状态。

两轮失败子运行的冻结目录均含该 doc_id。各轮另一个成功子运行也含该 doc_id，且在失败时仍处于执行时间区间：

| 轮次 | 与失败子运行共享该卡的成功子运行 | UTC 开始 → 结束 |
|---|---|---|
| 1 | `265da0d4-b71d-41d6-820c-2421803f7b50` | 13:01:31.424940 → 13:02:37.114118 |
| 2 | `f5ea43d1-492b-4f73-aec1-1ef8a78b15c0` | 13:02:48.078895 → 13:03:57.637287 |

另外两个成功子运行 `1467f4e4-e546-44d9-9139-6f8499bf3e3e` / `22b05d9f-ed75-4ff2-94e5-7e3b9c5d90d1` 的目录是另一组 doc_id。

**证据边界：**调查时 `pg_blocking_pids` 已没有活动阻塞；本机 `log_lock_waits=off`、`logging_collector=off`，没有取得故障当时的 blocker PID。对应说明书在 13:00–13:05 UTC 没有 identity event，但这不能排除所有后台写入。因此，历史上某个具体 PID 的归属不能补造。已验证的结论是：同批次存在共享卡的运行时间重叠；实际调用链有读读互斥；相同机制在真实多连接测试中复现并确认 blocker PID。无需假设后台作业或副连接自锁才能复现故障。

## 加锁调用链与冲突对象

`general_workflow_v2_runtime` 并发调度 → `general_workflow_v2_executors.exec_skill` 使用各自的 `ctx.conn_factory()` → `encounter_skill_run_launch.execute_child` → `run_skill_sync` → `run_tool_runtime_agent(host_conn=conn)` → `material_blocks.runtime.run_record_agent` → `LabelReader.card_fragments` → `document_identity_extractor.load_document(lock=True)`。

旧代码执行 `SELECT d.* ... FOR UPDATE OF d`，随后在源 files 行执行 `FOR SHARE`。成功退出 `bounded_lock_wait` 的嵌套 savepoint 不释放行锁，锁一直属于调用者主事务，到其下一次 commit/rollback 才释放。该事务包括冻结、材料交付和运行处理，不能把 savepoint 当作短事务。

| 路径 | 原锁/读写行为 | 判断 |
|---|---|---|
| `label_catalog.freeze` | `general_runs FOR NO KEY UPDATE`；目录/确认卡 inventory 是普通 SELECT | 不对 kb_documents 加排他锁；各子运行 run_id 不同 |
| `LabelReader.card_fragments` | **kb_documents FOR UPDATE**；files FOR SHARE | 本次根因：读取者彼此排斥，也排斥 FK KEY SHARE |
| `document_identity_service.mutate` / `refresh_after_activation` | `load_document(lock=True)`，UPDATE 身份字段/事件 | 合法管理写入，保留排他锁 |
| `document_source_version_service.transition` | 按排序后的文档 ID 调用 `load_document(lock=True)`；更新版本关系 | 合法版本写入，保留排他锁 |
| gateway 资格校验 / `purpose_pins` / 默认版本过滤 | 普通 SELECT，比较 ACL、revision/hash、源身份 | 未发现这条说明书读取路径额外加 kb_documents 排他锁 |
| 引用 kb_documents 的 FK 写入 | PostgreSQL 内部 `FOR KEY SHARE` | 会被旧 FOR UPDATE 阻塞；通常自身不是阻塞读取的排他锁来源 |

本机确认 FK 引用表包含 `kb_chunks`、`document_retrieval_projections`、`skill_kb_bindings`、`kb_document_identity_events`、`distilled_documents`、`rule_asset_sources`、`rule_collections` 和 kb_documents 自引用。测试也实际复现旧读锁阻塞 FK 插入。

## 修复与理由

1. `load_document` 增加明确的 `lock='share'` 读取模式，执行 `FOR SHARE OF d`；`lock=True` 继续执行 `FOR UPDATE OF d`，默认仍为普通读。两个锁定模式都保留 backing file 的 `FOR SHARE`。
2. 仅 `LabelReader.card_fragments` 改用共享读锁。已有卡 revision/hash、源 snapshot、active parse/projection、片段文本 hash/锚点、读取前后 ACL 和 receipt 检查不变。
3. #699 的 `RUN_SIDE_LOCK_WAIT_MS=1000`、副连接 session 超时、LabelReader 的 `bounded_lock_wait` 及预算收紧机制均保留；不增加 retry 或延长超时。

选择 SHARE 的原因：SHARE 与 SHARE/KEY SHARE 兼容，三个子运行和普通 FK 引用不会互相阻塞；同时拒绝非 key 的卡修订、active projection/版本状态更新和删除。单独 KEY SHARE 会允许非 key UPDATE，不能保持当前 read/receipt 的一致性。管理写入仍可能等待读者事务结束，这是保留现有一致性的必要代价；这种竞争受现有锁等待上限约束。

Now：修读读互斥和验证一致性。Later：只有真实证据表明管理写入延迟成为问题，才单独评估更短的快照读事务。Not needed：改变全局运行事务、增大超时、降低批量并发、修改模型或后台作业。

## 已执行回归

新增真实 PG 测试在 `backend/tests/integration/test_label_catalog_pg.py`，使用合成确认卡、原文片段和独立 schema，不调用生成模型。

- `test_three_open_run_transactions_read_same_two_cards`：三个不同 run_id、三个 PG 连接，独立冻结同两张卡；用 barrier 同时启动读取，全部完成前不释放任何主事务。每个运行必须交付两张卡的有效章节、无 reason_code，监控连接确认无 blocker。
- `test_legacy_exclusive_document_lock_has_real_blocker_and_bounded_failure`：持有旧式 `FOR UPDATE`，另一个运行通过真实 LabelReader 读取。监控确认 `wait_event=transactionid` 且 `pg_blocking_pids` 指向持锁连接；读取在现有约 1 秒上限抛 `LockNotAvailable`，不无限挂起。修复后此测试仍通过，也覆盖管理员排他写入的兜底。
- `test_read_protects_card_and_file_but_allows_document_fk_writes`：读者主事务保持打开，FK 插入能提交；卡 revision、active projection、source_version_state 和 files hash 更新都被阻止。读者 rollback 后写入能提交，冻结旧卡再次读取得到 `label_source_changed`。

**先失败后修复：**生产修复前新增三项测试执行结果为 1 failure、1 error、1 pass。两个并发读者抛 `LockNotAvailable`；FK 插入的错误 CONTEXT 明确包含内部 `SELECT ... FOR KEY SHARE OF x` 和 kb_documents tuple locking。原始日志：`.codex-out/kb-document-lock/baseline.log`。

**修复后定向回归：60 tests，0 failure / 0 error，14.137 秒。**包括确认卡 PG/对抗测试、source-version PG 测试和 #699 副连接/streaming PG 测试。日志：`.codex-out/kb-document-lock/focused.log`。

测试过程中补齐了新增第二张合成卡的「禁忌」章节；缺章时原安全逻辑正确返回 `section_heading_missing`，并非生产代码回归。首次全量运行已加载未补齐的 fixture，主动中断后重建空库；该中断运行不算通过。日志保留为 `.codex-out/kb-document-lock/full-backend-initial-interrupted.log`。

**最终全量后端：12,777 tests，0 failure / 0 error，114 skipped，541.584 秒；进程退出码 0。**114 个跳过项不计作通过；无跳过上述新增并发回归。使用重建后的独立空库 `yxdp2_kblock_full_20261006_test`，日志为 `.codex-out/kb-document-lock/full-backend.log`。

全量隔离连接日志的数据库名称集合仅为 `yxdp2_kblock_full_20261006_test`，`nonlocal-attempts.log` 为 0 行。定向和全量使用的两个库 `yxdp2_kblock_baseline_20261006_test` / `yxdp2_kblock_full_20261006_test` 均已正常 DROP；随后查询 `pg_database`，这两个库剩余记录为 `[]`。证据：`.codex-out/kb-document-lock/cleanup.json`。未对产品库执行 DDL 或写入。

### 可复执行命令

在本 worktree 根目录运行；解释器复用主 checkout 的现有 venv，PYTHONPATH 明确指向本 worktree，不复制仓库。预先新建下述独立空测试库；不得使用产品库或共享 `pharmacy_review_test`。

```bash
ALLOW_UNSAFE_REPO_STORAGE=true \
TMPDIR="$PWD/.codex-out/kb-document-lock/tmp" \
PYTHONPYCACHEPREFIX="$PWD/.codex-out/kb-document-lock/pycache" \
PYTHONPATH="$PWD/backend" \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/yxdp2_kblock_full_20261006_test \
TEST_ISOLATION_REPORT_DIR="$PWD/.codex-out/kb-document-lock/final-isolation" \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
  -m unittest discover -s backend/tests -p 'test_*.py' -v \
  > .codex-out/kb-document-lock/full-backend.log 2>&1
```

`ALLOW_UNSAFE_REPO_STORAGE` 仅用于遵照本任务把一次性测试存储留在 `.codex-out`，不改产品配置。测试 bootstrap 在 app 导入前禁用真实模型、忽略产品 `.env`，使用私有 Redis 和独立 PG，禁止非 loopback 网络及产品 Redis/Qdrant 端口。

## Claude 真实复验步骤（尚未执行）

本任务未调用真实生成模型；以下是交给 Claude 的两轮业务复验，而不是已通过的真实批量声明。

1. 先核实实际运行 backend 的代码路径/版本包含本修复及 #697/#699。若尚未切换到修复版本，用项目 canonical local-stack 流程切换/重启，记录 runtime path、Git SHA、进程身份；不可把仅工作树文件变化当成已部署。
2. 保持原确认卡、默认范围、批量 max_concurrency=3、模型和能力版本不变，使用正式批量能力 `a24a56ef-2498-4951-bf1b-404a53a15af1` / 子能力 `2b37e769-dfcf-42e3-8e2c-32dddb510e1c`，确认冻结子版本仍为 `fe86e2d3-27b3-4fd2-ba9a-bbdeeaf16516`。按原顺序选择 1238805、1217263、1223249，不发布或改写 skill。
3. 启动第一轮新正式批量，记录父 run_id 和三个子 run_id。运行中通过独立只读 PG 监控 `pg_stat_activity.wait_event`、`pg_blocking_pids(pid)` 和 `pg_locks`；记录与 kb_documents 相关的 pid/lock mode/阻塞边，禁止输出患者原文和整条 SQL 参数。
4. 第一轮完全结束后，对同三份病历启动第二轮全新正式批量；再次记录父/子 ID、冻结 scope 中的说明书 doc_id/card_revision/hash/source_snapshot 和锁观测。不得只重试旧失败项替代这一轮。
5. 两轮均检查：3/3 子检查成功、父运行成功；1223249 不再出现 kb_documents lock timeout；三个子运行的实际执行时间有重叠；共享确认说明书无读读 blocker；L7 `material_medication_lookup` 有实际章节/receipt 交付且版本仍匹配；最终业务报告/CompletionReceipt 合格。状态成功或目录准入本身不证明有效证据交付。
6. 将 2 个父运行、6 个子运行的状态/耗时、共享说明书身份、锁观测和最终完成资格写入复验记录。若仍失败，保存当时 blocker PID、阻塞连接所属 run/job 和安全脱敏的调用栈，按实际因果链继续定位；不得去掉 #699 或提高超时掩盖故障。

预计历史异常由读读互斥消除；真实病历业务结论和两轮正式批量成功仍需上述复验证据。

结论：READY。代码修复、真实 PG 多连接回归、全量后端零失败和独立库清理已完成；Claude 正式两轮业务复验为交付后的验证步骤。
