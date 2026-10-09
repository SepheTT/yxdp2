# 逐对象并发预算上下文修复

状态：**READY**。两个缺陷已修复；平台验收零跳过、test-all 完整通过，专用测试库与临时依赖链接已清理。

## 目标与边界

关闭两个已观测平台缺陷：并发材料读取能够使用所属运行的原始预算重试锁；新逐对象运行的冻结 q 与派发并发同源。完成条件是失败路径离线复现、针对性回归、平台验收零跳过及完整 test-all，并删除本次专用测试库。

工作区：`yxdp2-wt-fanoutfix`；分支：`fix/per-object-fanout-budget-context`；基线 HEAD / 本地 origin/main：`93711c8586cbe001ac2f252b8825132f6aa02cae`。初始只有用户既有未跟踪 `.codex-out/`，保留。执行中只读检查远端 main，读到 `cfcdbc4224c56a971fb3d91baa6625cd31ad9235`；仅在临时目录读取该提交，5 个涉及的生产源文件与初始基线完全一致（`remote-source-check.json`）。没有更新主仓 Git 元数据或本工作区分支。

## 根因证据

真实复跑报告第 3 节、第 6 节 B/E：对象首轮前材料锁超时 `no_run_budget`，模型调用 0；新冻结 q=1 与实际派发 3 不一致。没有读取含患者原文的 JSON。

B 包含两个独立断点：

1. `workflow_item_dispatch` 使用裸线程池，提交不复制 ContextVar。离线作用域中的父 `RunBudget` 存在，worker 内 `ACTIVE.get()` 仍为 None。修复前新增测试实际执行 9 项，4 失败、3 错误；父预算及上下文继承断言失败，缺少新并发辅助函数的 3 错误不作为根因证明。
2. `BoundDocumentInput` 并未建立材料 `RunBudget`，它的预算权威是 `ToolLoopBudget`。首轮前材料目录冻结及补读只建立连接范围；原锁代码只识别材料 ACTIVE。复制上下文也无法凭空传递一个从未激活的材料预算。必须把既有通用循环预算接到锁等待，不能新授额度。

直接执行 HEAD 原代码的离线复现（`baseline_reproduction.py` / `baseline.log`）证实：父预算存在，但 worker 未接收到；worker 与绑定材料补读均首次锁冲突后 `no_run_budget`、尝试 1 次；原代码冻结 q=1，21 对象展开 T=19500。该复现退出 0，使用合成输入和 `LockNotAvailable`，没有模型调用。

归因边界：真实逐对象路径并非没有冻结额度，也并非应该另建一个材料预算；子运行已有 ToolLoopBudget，但锁消费者未识别/激活它。共享线程池的 ContextVar 丢失另由失败测试独立证明；仅复制父 Context 不能关闭真实绑定材料路径的断点。

真实锁冲突的持锁者未被报告中的事后锁快照证明。本修复不推断持锁者，不改事务提交策略或把真实锁冲突当成不存在；使用合成瞬时冲突检验原预算内重试及诚实失败。

E：`freeze_version` 未向 `derive_budget` 传 concurrency，默认 q=1；对象规模展开沿用冻结值；派发器调用硬编码 3。四检查、21 对象的旧 T=19500 秒，新 q=3 时 T=6900 秒，S/O/C 与公式保持不变。

## 改动与理由

- 共享派发器：每次 submit 独立 `copy_context().run`。所有使用该派发器的适配器及恢复派发受益，避免共享同一个 Context 并发进入，也不在特定对象入口补预算。
- 材料锁：识别当前通用循环预算，沿用其 started/clock/remaining；没有通用预算时仍沿用材料 RunBudget。两者均不存在时仍在首次锁超时后报告 `no_run_budget`。取消、时间耗尽和 savepoint 行为保留。
- 通用绑定材料适配器：目录冻结、附加材料准备、统一工具派发在连接范围内激活所属 loop，退出后恢复 ContextVar；覆盖父预读、子预读和模型补读，不新建材料调用额度。
- 并发冻结：唯一宿主常量为 3；新逐对象运行以它冻结 q，实际派发读取冻结 q。恢复旧 q=1 的运行以 q=1 派发，保持预算原值；无预算快照的历史运行保留原派发并发 3。无新配置项。

Now：以上接线及离线验证。Later：真实模型复跑另行安排。Not needed：改模型、S/O/C 公式、证据门、table_submit_required、max_steps、技能内容、手机适配、服务重启或发布。

## 测试结果

证据目录：`per-object-fanout-budget-context.evidence/`。

| 验证 | 实际结果 | 证据 |
|---|---|---|
| 修复前新增失败测试 | 9 项；4 失败、3 错误，作为失败记录保留 | `before.log` |
| 首轮修复后纯离线回归 | 9 项全部通过 | `after.log` |
| 当前针对性回归 | 195 项；首次有 1 个既有耗时断言失败，无错误/跳过 | `targeted.log` |
| 上述失败单独复核 | 1 项通过，覆盖取消/过期两个场景，未放宽断言 | `timing-recheck.log` |
| 平台 manifest 验收 | 2238 项 / 531.011 秒；失败 0、错误 0、跳过 0，退出 0 | `platform.log`、`platform-exit.json` |
| test-all 后端 | 14523 项 / 1033.233 秒；失败 0、错误 0、既有跳过 114 | `test-all.log`、`test-all-exit.json` |
| test-all HMAC proxy | 3 项 / 0.13 秒全部通过，整个脚本退出 0 | `test-all.log` |
| 最终源码、manifest、清理 | 7 个源文件哈希一致；manifest 仅末尾追加 1 组；测试库删除确认；临时链接 2 个移除；diff --check 退出 0 | `source-sha256.json`、`final-check.json`、`database-cleanup.json`、`dependency-cleanup.json` |

当前新增模块共 11 项，包含 2 项 PostgreSQL 合成验收；在针对性回归、平台验收和 test-all 中均通过，无新增 skip。现有 `test_runtime_limits_derived`、record fanout、material blocks、材料大批次、材料锁、对象上下文事务、失败隔离、共享派发器测试均已实际执行。

针对性首轮唯一失败为既有 `test_worker_persists_terminal_failure_even_with_cancel_or_expired_deadline` 的 deadline 场景：整体收尾 0.8825 秒，门槛 0.8 秒。该路径使用旧材料 RunBudget，没有经过共享逐对象派发器；锁等待额度的计算等价于原逻辑。未证明这一次耗时波动的具体外部原因；不把它归因于环境来免责。单独原样复核通过，最终完整 test-all 中亦原样通过。未修改此测试、阈值或其生产失败收尾逻辑；首次失败记录仍保留，不将首次结果改写成通过。

平台与 test-all 启动前 pg_stat_activity 分别为 43、38；达到 45 时按分钟等待复查（`gates.jsonl`），不终止其他进程的连接。检查入口自身的测试 bootstrap 会建立连接池，后期门禁在统计前释放本入口自己的池，避免检查工具抬高计数；不更改阈值。本任务的基线复现、针对性回归、失败复核、平台验收与 test-all 严格顺序执行，使用进程排他锁防止本任务重复启动。其他测试库连接只记录计数，不能单独证明另一套测试正在运行。新测试覆盖并发 worker 父预算、缺预算诚实失败、每次提交 Context 隔离、绑定材料自身 loop 时钟、过期预算仍诚实返回 time_cap、冻结 q/派发一致及旧冻结不变；另有真实 PostgreSQL 合成锁重试及合成父子运行预读验收。

test-all 的 114 个 skip 来自原有条件：61 项 PostgreSQL 显式 opt-in/专用条件，37 项私有或真实数据/捕获包缺失，12 项已退役合同，2 项沙箱中缺 OS 进程元数据，1 项真实沙箱镜像，1 项需编译 Node 投影。完整逐项原因保存在 `test-all-skips.json`；没有修改 skip 条件，不把这些项目计为已验证。要求零跳过的平台验收实际执行 2238 项且零跳过。

可复核入口：新增测试模块 `backend/tests/unit/test_per_object_fanout_budget_context.py`；平台 `scripts/acceptance/run_platform_acceptance.sh`；全量 `scripts/test-all.sh`。本轮复用主仓现有 Python/Node 依赖，未安装依赖；测试连接信息只由项目测试 bootstrap 在进程内使用。

## 操作边界

没有真实模型调用，没有修改主仓、技能、业务库、模型配置；没有重启服务、SSH、commit/push。仅在工作区临时链接既有 node_modules 供离线测试，验收后核对并移除。测试使用专用 `fanout_budget_20261010_test`，隔离连接日志只有该库；所有套件结束后已删除，查询 pg_database 确认不存在。既有 `.codex-out/` 保留，未暂存文件。

操作偏差：首次读取 AGENTS.md 的整段工具输出含文档示例连接串，违反“不打印 DSN 值”；后续输出已过滤敏感行，本文不保存该值。未打开 `.env`、`.env.*` 或 `secrets/`。本次测试连接信息仅由项目测试 bootstrap 在进程内使用，不打印环境变量或凭据。临时验收入口首次将 libpq 参数格式用于测试 URL，bootstrap 初始化失败；改为沿用项目测试 URL、只替换专用数据库名后继续。这是入口准备失败，不计为任何测试通过，也未为此修改生产代码。
