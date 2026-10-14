# Record dispatch light — 2026-10-14

**Verdict: BLOCKED。** 调度与清理修复完成，回归通过；C02589 默认 900 秒未完成准备，四个重复版本未作废，Physical footprint/整机内存指标受沙箱限制未取得。

## 冻结目标与范围

阻止病历 cron 在不可取消的线程中加载大病历，避免超时后继续持有内存、事务和行锁。验收：dispatch 仅执行有上限的元数据查询与去重入队；所有候选可跨轮到达；同版本忙时跳过；重活在 spawn 子进程内，超时/取消 terminate→join→kill→join；真实验证结束后关闭临时 worker，无其残留连接。

基线：`fix/record-dispatch-light`，HEAD `9064b3013196bc769b1c30e8dbf3db7a19c8b87c`。原有 `.codex-out/` 未改动。没有 Git 写操作、浏览器、SSH、中间机、模型配置变更或主栈重启。

## 根因复核

同意。基线 facts `pending()` 在持有 parse-run 行锁的事务中调用 `schedule()`，后者 `manifest()`/`facts.build_work()` 读取并构造大输入；Source QA `pending()` 无上限并逐版本调用重型 `schedule_version()`。二者通过 `asyncio.to_thread` 运行。arq 对 cron 的 900 秒取消只取消等待协程，不能停止执行线程。

亲读主检出现存 worker 日志：14:26:41、14:41:36、14:56:38 facts 反复 900 秒 TimeoutError；Source QA 同样反复超时，栈落在 dispatch 的 `asyncio.to_thread(pending)`。事故时 13.3 GB worker / 23 GB swap / 8 个 PG 连接来自用户既有调查，本轮不将其冒称为实测。当前数据库确认五个 C02589 版本各有 128,754 个 content units。

## 修复

- `patient_record_job_process.py`：小型共用子进程清理 helper；10 个版本 / 100 个现有任务的 keyset 轮转；dispatch DB 事务设置 2 秒 statement timeout、100 ms lock timeout。子进程使用独立 PostgreSQL 断连检查，杀进程后服务端长查询也能释放。
- arq 会浅拷贝每次任务的 ctx，所以 worker startup 初始化共享嵌套游标字典，避免游标每轮丢失造成 LIMIT 饥饿。
- facts：dispatch 分别查询版本和 generation ID；新准备任务在子进程中执行 schedule；parse/version 锁 SKIP LOCKED，锁后重新检查已有 generation。过期 generation 的租约恢复移到 claim，不在 cron 修改任务。
- Source QA：快扫/全扫仅查版本 ID；子进程准备任务执行 schedule_version，随后去重入队 build。claim 后遇到 version 忙时跳过并退回 pending，不把忙误判为作废、不消费执行 attempt。
- structure：pending 中 HIS 快照/目录与 PDF schedule 的准备工作移到子进程。重复 HIS 目录准备不再重读快照。
- processing：pending 中打开 PDF 的 backfill 和可能调用 structure schedule 的过期批次恢复移到执行任务。dispatcher 仅查 ID，claim 用 SKIP LOCKED。
- snapshots/identity：dispatch 本身仅元数据处理，保持原逻辑；执行入口的重型 to_thread 改用同一子进程边界。identity 保持原默认队列 1800 秒外层上限，病历队列保持 900 秒。

不改事实规则、HIS 映射、结构化读取/完整性校验、检查执行链、模型和默认超时；不引入新服务或框架。

## 测试与真实验证

单测/回归分批在仓库根执行：

```text
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m unittest <模块> -v
59 模块：654 tests / 80.168s / OK / skipped=28
16 个额外直接引用模块：153 tests / 31.631s / OK / skipped=3
新增真实测试库 12 版本跨轮准备并发布：1 test / 5.960s / OK
合计 808 次测试执行：777 通过、31 跳过、0 失败/错误。
```

模块范围：facts、Source QA、structure、identity、processing、HIS snapshot 的所有命名测试，再补齐直接引用这六个服务的测试与 compact-not-facts。完整 75 模块清单见 `record-dispatch-light.test-modules.txt`。31 次跳过依赖缺失的历史录制，未冒称验证；执行数包含 unittest 收集的已有 fixture 继承用例，不冒称 808 个独立场景。测试隔离在 test 数据库/临时 Redis，不碰生产库病例；真实验证另用既有 get_settings/get_conn 连接本机业务库。

关键新增验证：dispatch 查询打桩禁读 content units / snapshot_json / 行锁 / 写入；arq ctx 浅拷贝下轮转 27 个永久候选；真实 PG keyset 翻页/回绕；真实 12 个版本超过 10 上限后全部准备并发布；两个连接对同版本/同 generation 忙时跳过；Source QA claim 后锁忙退回 pending 不消耗 attempt；真实 spawn 超时/取消后 PID 消失、无遗留 executor 线程、PG 连接归零；模拟 terminate 不响应时 kill+join；子进程异常退出不会冒称成功。

真实 worker：PID 42029，子进程短超时 PID 42035、默认 PID 42200；模块路径确认来自本工作区。临时验证使用原 facts dispatch / run_schedule_facts / prepare_facts / 子进程 helper；ARQ max_jobs=1、独立临时队列、仅允许目标版本入队，未消费主 facts 队列。不是对完整默认 FactsWorkerSettings 的所有 cron / Source QA 流程做全量验收；Source QA 本轮的证明范围为相关测试及共用清理边界。

| 指标 | 5 秒边界 | 默认 900 秒边界 |
|---|---:|---:|
| dispatch 耗时 | 0.010757 s | 0.004169 s |
| arq 准备任务实际耗时 | 5.025230 s，CancelledError | 900.156077 s，CancelledError |
| 子进程采样峰值 RSS | 1,590,607,872 B（1.481 GiB，短采样） | 2,947,727,360 B（2.745 GiB） |
| 父 worker RSS 入队前 / 当轮峰值 / 清理后 | 107.19 / 107.36 / 58.45 MiB | 59.94 / 61.19 / 40.25 MiB |
| 同版本第二次准备跳过耗时 | 0.001764 s | 0.001054 s |
| worker/子进程读 units 的连接峰值 | 1 | 1 |
| 清理后子进程 / executor 线程 | 已消失 / 0 | 已消失 / 0 |
| 目标 generation / 重试候选 | 0 行 / 仍可重新入队 | 0 行 / 仍可重新入队 |

默认子进程最后采样 899.382 秒，当前 RSS 675,577,856 B；硬边界终止，没有增大 900 秒默认值。完整事实生产耗时未取得，未进入 run_facts / 模型生产阶段。准备事务被杀后回滚，未持久化 generation，因而没有可增加的 generation attempt；既有 generation 的 interrupted→pending/failed、attempt 上限由相关真实测试库回归验证。

短超时摘要里曾记录 2 个连接，核对为父进程初始化时的空闲池连接，不是被杀子进程残留；默认子进程清理后该轮连接数为 0。父池最终关闭后，独立复查 `pg_stat_activity` 的全部 `record-validation-*` 连接为 **0**，整个库 active/idle-in-transaction content-units readers 为 **0**。临时 worker 日志 `VALIDATION_WORKER_STOPPED`，工具会话退出码 0，lsof 不再显示 PID 42029。作废验证 PID 19173 也通过工具中断退出，无其遗留事务。

`top` PhysMem、`sysctl vm.swapusage` 被沙箱 Operation not permitted 拒绝；`vmmap --summary` 返回 255，无法取得 Physical footprint。上表明确是 RSS，不能用它替代 Physical footprint 或整机 swap 证明。两次验证父进程峰值/清理后 RSS 都未呈逐轮累积，但不能据此宣称完成指定 Physical footprint 验收。

实际字节、PID、连接数、最终版本状态与代码 SHA256 见 `record-dispatch-light.evidence.json`。

## 独立阻塞

`patient_record_snapshots.py:build_manifest` 对每条明细遍历全部 units，是 O(detail_count × unit_count)。C02589 两者均为 128,754 时单次约 16,577,592,516 次比较。`load_snapshot()` 调用此完整性重建，facts schedule 的 readiness/manifest 和产品作废路径也调用 load_snapshot。

已经通过产品 `void_version()` 路径尝试作废；读快照运行超过 8 分钟，未提交。工具会话中断后事务回滚，五个版本仍 active，无该作废验证事务残留。没有直接删表行或绕过产品服务。

计划保留 `5d9a8e1a-d759-48f0-a8b6-15d53c12243e`（2026-10-14 13:54:45，上海时间）。计划作废但本轮未完成：

| version_id | 创建时间（上海） | 最终状态 |
|---|---|---|
| 20dde55e-e6cb-4dba-aebc-b91567dd8f3a | 2026-10-14 14:09:03 | active，未作废 |
| 0bc54294-7be6-47b6-b8e8-4feab724aea2 | 2026-10-14 14:16:33 | active，未作废 |
| d9b1361d-16fa-4e26-8417-7aec785c3b71 | 2026-10-14 14:23:29 | active，未作废 |
| b8baeb95-ff5b-47bb-9d18-1c08cd6ef9e8 | 2026-10-14 14:35:18 | active，未作废 |

实际作废清单为空。该慢路径属于用户明确排除的读取逻辑，未擅自修复。临时 worker 使用独立队列和单版本入队过滤器、max_jobs=1，防止四个重复版本参与重活；没有消费主队列或启动主检出 worker。

## Now / Later / Not needed

Now：调度轻量化、可终止子进程、SKIP LOCKED、轮转、测试及真实边界验证。

Later：需单独处理 O(N²) 完整性重建后，再通过原产品路径作废重复版本并完成 C02589 全程处理验收；保持跨分支范围边界。

Not needed：新框架、新基础设施、大重构、模型切换、提高 900 秒默认上限或扩大并发。


## 改动文件

生产代码（8 个）：

- `backend/app/patient_record_worker.py`
- `backend/app/services/patient_record_job_process.py`
- `backend/app/services/patient_record_facts_storage.py`
- `backend/app/services/patient_record_sourceqa_jobs.py`
- `backend/app/services/patient_record_structure_storage.py`
- `backend/app/services/patient_record_processing.py`
- `backend/app/services/patient_record_snapshots.py`
- `backend/app/services/patient_record_identity.py`

测试（7 个）：

- `backend/tests/unit/test_patient_record_dispatch_light.py`
- `backend/tests/support/record_dispatch_child.py`
- `backend/tests/unit/test_patient_record_facts_storage.py`
- `backend/tests/unit/test_patient_record_sourceqa_auto_index.py`
- `backend/tests/unit/test_patient_record_structure_storage.py`
- `backend/tests/unit/test_patient_record_processing.py`
- `backend/tests/unit/test_his_snapshot_reading_pg.py`

交付记录：本报告、模块清单、测试摘要、实测 evidence JSON。为执行指定命令，本工作区创建了忽略的 `backend/.venv` 软链接，指向既有主检出解释器；没有安装或改动依赖。原有 `.codex-out/` 未改动；没有提交、暂存、push、merge。

执行偏差：早期整段读取测试隔离源码时，工具输出带出测试默认连接配置与合成测试密钥，违反用户输出限制；此报告不重复这些值，后续仅采用字段白名单和摘要。未手工读取秘密环境文件。

## 最终判定

**BLOCKED**：代码修复与测试证据可交给 Claude 审核，但不得将本次任务宣称全部验收完成。未完成条件：四个重复版本作废、C02589 全程成功与完整处理耗时、指定 Physical footprint / PhysMem / swap 数据。现有 O(N²) 校验慢路径需要在用户允许的读取分支范围内解决或提供新的可验证路径；本分支不扩大范围、不提高超时、不重启主栈。
