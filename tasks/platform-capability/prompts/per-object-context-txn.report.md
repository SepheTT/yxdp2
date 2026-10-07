# #765/#767：逐药首轮上下文与事务隔离修复

状态：**READY**（限定为本次代码修复和离线验收；真实 s4 未重跑）。

## 冻结目标与边界

- 目标：逐药首轮只准备该对象相关原文与必要就诊片段；原文超预算改为有真实偏移的片段及补读入口。单对象准备/登记 SQL 失败后，该对象写入终态，父运行继续调度并汇总真实缺口。
- 完成条件：新增合成回归通过；平台离线验收全过、无跳过；仓库根全量零失败/错误；删除 `fanctx_acc_test` 与 `fanctx_full_test`。
- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-fanctx`。
- 分支：`fix/per-object-context-txn`；基线/当前 HEAD：`8fb2e8670785bcb446bf04e7ef8b5235d7af7553`。
- 不调用真实模型、不重启服务、不写业务库、不 commit/push；不读/打印 `.env`，未调用或配置被禁模型/provider。原有 `.codex-out/` 保留。
- 未修改文档分段/结构路径、共享 `workflow_item_dispatch` 或 `workflow_v2_iteration_store`。

## 原始失败证据与因果链

业务库每次直接连接后的第一条 SQL 均为 `SET default_transaction_read_only=on`，提交后确认 `SHOW transaction_read_only=on`，再执行 SELECT。没有导入应用设置或执行业务写入。

固定证据：skill `2b37e769-dfcf-42e3-8e2c-32dddb510e1c`，未发布版本 `3fb15a5f-9f71-476d-99f1-bbf9e3b195c2`；encounter `00a594b9-7e1e-45a7-8cc0-e00202f6bbbf` / version `3ee31eea-2c07-4795-ab39-1b12b2ecb8c2`；父运行 `6542b307-6ac3-4bc2-9bb2-7720dfd212d7`。

当前只读记录：父 failed，错误为事务已中止；item 1 failed / `record_object_initial_context_exceeds_budget`；items 3–7 failed / `record_object_parent_failed`；items 0、2 的子运行仍 running 且已记录取消意图。实际存在 4 个子运行，其中第 4 个在认领前取消；所有子运行模型审计均为 0。这些历史业务记录没有被本任务改写。

### 上下文膨胀

旧 `BoundDocumentInput` 已把子运行用药导航限制为一个对象，因此不是把全药导航重新复制给每个子运行。问题在后续准备：

1. 给每个子运行预取完整 documents/sections 目录。
2. 读取本药、同组关联及字段出处的物理单元。
3. 随后遍历所有非医嘱章节，并追完每次 continuation；结构不完整时改为遍历全部物理页。
4. 返回的原文同时在 `items[].text` 和 `results[].content` 中进入模型输入。
5. 任一累计输入超过 48,000 token 就直接抛错，发生在第一轮模型请求之前。

本次只读量化：冻结目录 51 个章节，其中非医嘱章节 49 个；按章节 unit_ids 累计 `full_text` 为 421,971 字符。该数是旧路径计划预读的总量（含跨章节重复单元），不是失败时已经发送的输入；`items/results` 会进一步重复正文。每个对象的完整导航 JSON 约 5,001–8,731 字符。日志在 `_prefetch_scoped_originals` 非医嘱章节读取后明确抛出初始上下文预算错误。

### SQL 首因与错误扩大

日志：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2/storage/dev-processes/backend.err.log`；约 3838 行的父失败栈是后续传播。更早的错误及该栈中的原始异常均包含 `DeadlockDetected`，不是 `InFailedSqlTransaction` 自己成为首因。

日志与代码可定位的病历读取首个实质 SQL 错误为：

```sql
SELECT v.*, f.original_name, f.file_size_bytes, f.storage_backend,
       f.storage_key, f.stored_path, f.source_channel, d.owner_kind
FROM encounter_versions v
JOIN documents d ON d.document_id = v.document_id
JOIN files f ON f.file_id = v.file_id
WHERE v.version_id = %s AND d.owner_kind = 'encounter'
  AND f.source_channel = %s
FOR UPDATE OF v;
```

调用链：`BoundDocumentInput._prefetch_scoped_originals` → `dispatch` → `BoundRecordReader.read` → `new_qa_context` → `start_run_context(lock=True)` → `patient_record_access.version`。日志约 4089–4110 行显示 PID 78163/77748/77747 的等待环，涉及 transaction 12675360/12675367 及 `encounter_versions` tuple (0,20)。更早的失败写回栈约 1153–1180 行还显示 `general_runs` 外键检查的 `SELECT 1 ... FOR KEY SHARE OF x` 死锁；对应 Python 边界是 `run_skill_sync` 的失败 `UPDATE general_runs ... RETURNING run_id`。并发 Rich 日志有交错，不能仅凭应用日志还原全部服务器语句的严格时间顺序；以上明确区分了原文登记死锁、失败登记死锁与之后的中止事务错误。

**连接事实修正：** `execute_child` 原本已通过 `get_conn()` 为各子运行分别拿连接，父子并非共同使用一个 psycopg Connection。问题是同一子运行把多次原文登记留在一个长事务中：持有病历版本锁，且 `load_child`/`clone_child` 的 `FOR UPDATE` 排斥收据/子运行外键所需的 KEY SHARE。SQL 失败后，同一连接的失败写回、后续清理和 advisory unlock 没有先回滚。父观察到子状态仍 running，再从已结束的 Future 收到异常，遂作为宿主控制失败中止整批。

### 为什么模型调用为 0

预算异常和读取死锁都在 `BoundDocumentInput` 构造/初始原文准备期间；模型 messages 尚未进入调用。未调度项和认领前取消项同样没有模型调用。`llm_call_audit=0` 与日志调用栈互相印证，不能把本次失败归因于模型输出。

## 最小修复

- `bound_document_input.py`：子运行只给单对象精简导航，完整对象与出处仍保存在宿主台账/合同。首轮不复制完整章节目录；只预读本对象/关联字段出处、一个不超过 2,000 字符的就诊章节，并通过现有搜索与原文工具补取本药名称、体重、手术名称/时间的匹配窗口。其余章节按现有目录工具补读。
- 原文准备累计上限为完整请求预算的 40%，且相对已有输入最多追加 25% 预算；按真实序列化请求大小二分截短，保持原 source_ref 与绝对偏移，只发送真实原文前缀。删除重复 `results` 正文和 source 中的完整 excerpt；给出原定位重读入口及已有 continuation。可靠的晚位置行/字符出处会续读到目标位置，不盲目追完整单元。截短尾段没有实际发送权威。
- 逐对象 profile 的每次工具登记在执行者自己的连接上形成短事务：成功提交、失败回滚；病历版本/FK 锁不跨后续登记、等待或模型调用。
- `record_per_object_fanout.py`：认领/父 admission 锁使用 `FOR NO KEY UPDATE`，保持写入串行化并允许外键 KEY SHARE。clone 的子运行、绑定和 ledger 作为一个 admission 事务，失败全部回滚；对象 admission SQL 错误登记为本对象缺口后继续后续对象。
- `run_skill_sync`：逐对象异常路径先 rollback，再取 submission_input/写终态。
- `execute_child`：执行器退出异常路径兜底 rollback 并封存 queued/running 子运行的 failed/cancelled + ended_at，避免原始 SQL 错误被中止事务/解锁异常覆盖。真正仍在执行的超时工作线程继续保留原来的取消意图与终态所有权；没有强制伪造终态。
- 未新增重试模型调用、全局事务协议、表结构、服务或全局模型策略。

## 回归与验收

新增 `backend/tests/unit/test_per_object_context_txn.py` 共 9 项，并登记到 `scripts/acceptance/offline_manifest.json`。复用既有合成运行 fixture；只有原 fixture 的断言增加了 admission_sql 场景。

| 检查 | 实际执行结果 |
| --- | --- |
| 修改前既有 fanout 回归 | 33 项通过，27.482s |
| 新上下文回归修改前 | 2 项均复现 `record_object_initial_context_exceeds_budget` |
| 新登记边界回归修改前 | 复现登记后 `INTRANS`，不能满足应释放事务的 `IDLE` 断言 |
| 新回归修改后 | 9 项通过，6.830s |
| 平台离线验收 | 764 项，失败 0、错误 0、跳过 0，138.043s |
| 仓库根全量 | 13,497 项，失败 0、错误 0、跳过 114，659.685s；退出码 0 |
| git diff --check | 通过 |
| 两测试库 DROP | 已完成；删除前两库连接数均为 0，删除后 pg_database 查询结果为空 |

新回归验证：超长原文可截短并提供补读；未知定位不遍历病历/continuation；可靠晚位置医嘱续读到本对象；未发送尾段/邻药不可引用；真实 PostgreSQL 准备阶段除零只使本药失败，父随后完成另一药，结果保留 8/12 已解决项和 4 个真实缺口，无 running 子运行；每次登记释放事务；登记错误保持先前已提交状态；认领锁允许另一连接插入 QA 收据；认领前异常正确收尾；admission 中途 SQL 失败回滚已插入的子运行/绑定，父继续且不产生孤儿运行。

执行命令（均从 worktree 根目录）：

```bash
PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/fanctx_acc_test \
PYTHON_BIN=/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
TEST_ISOLATION_REPORT_DIR=/tmp/fanctx-acc-isolation \
bash scripts/acceptance/run_platform_acceptance.sh

PYTHONPYCACHEPREFIX=/tmp/pycache \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/fanctx_full_test \
PYTHONPATH=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-fanctx/backend \
TEST_ISOLATION_REPORT_DIR=/tmp/fanctx-full-isolation \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

测试进程的 bootstrap 在应用导入前启用 mock、忽略 `.env`、阻断外网和业务 Redis/Qdrant 端口并把 PostgreSQL 路由至指定测试库。隔离日志记录的数据库目标分别只有 `fanctx_acc_test`、`fanctx_full_test`。日志保存在 `/tmp/fanctx-acceptance.log`、`/tmp/fanctx-full.log`、`/tmp/fanctx-regression.log`；修改前日志 `/tmp/fanctx-baseline.log`、`/tmp/fanctx-red-context.log`、`/tmp/fanctx-red-sql.log`。

## Now / Later / Not needed

- Now：上述上下文与事务根因修复、合成及离线测试、清理两个测试库。
- Later：真实 s4 重跑及历史残留子运行的修复操作。用户本次明确禁止真实模型/业务库写入/服务重启，因此没有执行，也不将离线通过描述为真实 s4 已成功。
- Not needed：文档分段改动、共享 dispatcher/ledger 改造、全局模型配置变更、大规模模型基准、新服务或迁移。

## 最终文件与验证日志 SHA-256

| 文件 | SHA-256 |
| --- | --- |
| `backend/app/services/general_task_service.py` | `660616a5154a73ff7193ce72f5104b0a354f3ff4182c7aa5c4353c6081bf127f` |
| `backend/app/services/record_per_object_fanout.py` | `a797acbcd6f3ddd96bd7001584e3aaedb74c48950e16ae8135574fe411a33a56` |
| `backend/app/services/tool_runtime/bound_document_input.py` | `75f27b83349821327f227e1eca8fe8a85bcfe248c5d3120a3f050fba21031752` |
| `backend/tests/unit/test_record_per_object_fanout.py` | `8b4dd555cd1d285fd16d5fb41f531c76bb54600294d8f89dfbe5eefff77fb25f` |
| `backend/tests/unit/test_per_object_context_txn.py` | `d3c73b16f7c625ede0ee1dc16ea415b2767fe9656d5e0043e00f21dca0d93dc4` |
| `scripts/acceptance/offline_manifest.json` | `e669c0727f7af57cd230d017d4d6e3be516983626768bd8728459c89cf9170da` |
| `/tmp/fanctx-acceptance.log` | `a5b224702c5d60fa4c235473b7bd385cd3d1fe62400184007d91d6b50dfc9371` |
| `/tmp/fanctx-full.log` | `a3aec4d194d77ac692347f1dc5af8db1411eb2182cf711d58968375f2c6f3352` |
| `/tmp/fanctx-regression.log` | `848b085e952b944a0de8d41045965e51cc15287306a1743dfd0e7362084824b9` |

全量的 114 个 skip 已计入以上结果；新增 9 项没有 skip。跳过项包括需显式启用的 PG/沙箱检查、宿主进程元数据检查及未随 Git 交付的历史真实证据夹具，其中包括 `3ee31eea-2c07-4795-ab39-1b12b2ecb8c2` 的真实病历夹具；本次没有据此声称已完成实际病例验证。测试结束后未再修改生产代码。报告不包含患者原文，仅记录定位 ID、数量和错误链路。

最终复核：6 个已测试代码/测试/manifest 文件与全量启动后记录的 SHA-256 完全一致，HEAD/分支未变化，git diff --check 通过。
