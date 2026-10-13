# 对账日志第二刀：批量暂时不可达汇总与终态退出轮询

结论：**READY**。要求的 PG 回归、引用模块单测及平台离线验收全部通过，零失败 / 错误 / 跳过。目标为同一轮暂时性失败最多一行 warning，确认结束的历史运行自然退出后续查询；未结束运行、未完成投影和 provisioning 恢复继续工作。基线 `964fb7aed9dad84de2644ed5a0ca0c893c5041dc`，分支 `fix/reconcile-quiet-and-skip-finished`。现场数量来自用户提供的 Claude 只读核对；本次没有访问中间机，以下现场效果是推算。

## 根因及最小改动

1. `agent_run_bindings.active` 代表绑定已激活，不代表引擎仍在运行。既有枚举只有 provisioning / active / failed。正常 terminal lookup 只跳过当轮，不持久记录，下轮仍满足 active + started_at + lease 到期的选择条件。
2. #915 的 deferred 日志按 run 节流；首次遇到 575 个失败运行仍会同时输出 575 行。客户端 `_log_request_failure` 又逐请求输出 warning，未受对账节流控制。
3. chat turn / Host 的终态不能覆盖无 chat turn 的运行，也不能单独证明引擎已终态；反过来，引擎终态并不证明聊天投影已完成。因此不改 active 的含义，不把正常结束写成 failed，也不依靠 Host 关闭来跳过查询。

新增可空 `agent_run_bindings.terminal_confirmed_at`，既加入 SQLAlchemy 新表定义，也通过现有启动迁移执行 `ADD COLUMN IF NOT EXISTS ... TIMESTAMPTZ`。没有默认值、历史 backfill、状态枚举修改或删除旧列。旧的 575 个绑定保留 NULL；运行时恢复后，首次取得可靠 terminal lookup 的运行自然留下标记，不需要批量生产修复。

Node 的 `lookupRun` 返回持久 operation index 中的 engine_state 与 prepared identity；`startRun` 遇到 terminal 直接返回 lookup，不重新驱动运行（`agent-runtime.ts` 的 lookupRun / startRun）。本次只读取这些代码，没有修改 Node 行为。

## 选择条件与写入依据

| 路径 | 新条件 / 行为 |
| --- | --- |
| provisioning | 原 lease 到期条件和有界 prepare 恢复原样保留 |
| active、未 started | 原 start lease 条件 + `terminal_confirmed_at IS NULL` |
| active、已 started | 原 start lease 条件 + “标记为 NULL，或仍存在关联的非 terminal chat turn” |
| 成功 terminal lookup | 返回的 run_id / session_id / attempt_id 均非空且匹配绑定，才写入标记；UPDATE 再核对实时身份、active 状态和 start lease |
| terminal，但未 started | 同时用 COALESCE 补记 started_at，防止再次启动；不是一次真实 start 的声明 |
| 未终态、身份缺失 / 不匹配、查询失败 | 不写终态标记，继续既有选择与恢复 |

时间标记只确认引擎不可继续运行，**不是 CompletionReceipt 或已投影证明**。存在非终态 chat turn 时，即使已有标记，binding 查询仍保留；独立 chat projection owner 的选择条件没有变化。投影失败可继续查运行、读取 committed messages 并原子生成原有 receipt；只有轮次完成后才退出 binding 的再次选择。非终态 turn 查询复用已有 runtime_run_id 唯一索引，不新增索引。

#911 的实例归属 SQL、#915 的 10 分钟 / 24 小时收尾条件、心跳复核、事务收尾与 failed 语义均未修改。

## 日志行为与现场推算

绑定对账、会话投影与整个后台 pass 使用可嵌套的上下文：同一 pass 的同一 run / 错误类型只计一次。不可达（含超时）和 5xx 改为一行 `agent_runtime_reconcile_deferred unreachable=N server_error=M not_found_waiting=K error_codes=...`，不输出 ID 列表或异常正文。同一 logger 的相同错误类型 / 数量签名 600 秒内不重复；数量或类型改变立即输出，健康 pass 清除节流，下次故障重新输出。节流是进程内的，重启后首轮重新记录。

直接 lookup 的 404 等待仍复用 #915 的有界逐 run 10 分钟 warning。消息投影接口的 404 仍保留原有诊断，不计入“运行不存在等待收尾”。未知异常保持原异常传播或 logger.exception 的完整堆栈。

客户端仅在对账调用处包围 GET run/session lookup 的上下文，抑制对应 404、5xx、网络不可达 / 超时的 `_log_request_failure`。httpx 对这些 GET 的失败 INFO 回执也受同一局部上下文限制，避免出现另一种 O(N) 日志。其他调用者、events/messages/live/POST、拒绝错误、格式错误和未知异常保持原诊断；没有全局关闭 httpx logger。

| 场景（warning 口径） | #915 上线后的实测输入 | 本改动的推算 |
| --- | --- | --- |
| 启动头 3 分钟，持续同签名不可达 | deferred 约 578 行 + request_failed 约 1,235 行，合计约 1,813 行 | 同签名仅首轮 1 行；每轮最多 1 行暂时故障汇总。状态 / 数量改变会新记一行，不能保证所有启动过程总共只有 1 行 |
| 稳态 8 个 404 等待孤儿 | request_failed 约 48 行 / 分钟，另有逐 run 节流 warning | request_failed 为 0；保留至多 8 行 / 10 分钟的孤儿提醒，长期均值约 0.8 行 / 分钟；无暂时故障时不额外汇总 |
| 8 个孤儿按原规则收尾后 | 原 #915 已可停止这些孤儿查询 | 保留原收尾，后续该批查询 / warning 均为 0；收尾 info 保留 |

表格只比较所述故障 warning；原有 reconcile_complete 等其他 INFO 仍保留。第一轮运行时不可达时仍需查询尚未确认的旧运行；恢复并确认 terminal 后才减少流量。若 575 个 active 包含剩余 8 个孤儿、其余 567 个都已引擎终态且投影完成，则 GET 从约 575 / 轮、3,450 / 分钟自然降到 8 / 轮、48 / 分钟，降约 98.6%；尚未结束或未完成投影的运行另行继续计入。此比例依赖该现场假设，不是部署实测。

## 验证

最终执行使用既有 test bootstrap，关闭真实模型并隔离网络和数据库；测试库按批次独立命名，数据为合成 fixture。没有读取业务库、配置秘密或患者记录。主仓 Python 环境及 Node 依赖只作为只读运行依赖；工作区的 Node node_modules 链接没有修改主仓。

| 验证 | 实际数字 | 结果 |
| --- | --- | --- |
| #915 基线 / 修改后原回归 | 2 模块，37 项 | 通过，0 失败 / 错误 / 跳过 |
| #915 + 新 PG 独立回归 | 3 模块，52 项，其中新增 15 项 | 通过，0 失败 / 错误 / 跳过 |
| 引用模块全部单测 + 受影响 provisioning PG 集成回归 | 73 模块（72 单测 + 1 集成），794 项，62.969 秒 | 通过，0 失败 / 错误 / 跳过 |
| 平台离线验收 | 142 组、294 模块、3,056 项，844.764 秒；退出码 0 | 通过，0 失败 / 错误 / 跳过 |
| manifest | 原 141 组逐项不变，仅末尾追加 1 组 | 通过 |
| git diff --check / 文件哈希 | 8 个源码 / 测试 / manifest 文件与最终执行开始时一致；HEAD / 分支未变 | 通过 |

新 PG 回归覆盖 25 个不可达运行一行汇总、真实 httpx 替身超时 / 500 / 503、600 秒边界与恢复后重记、两条对账路径合并且去重、混合 404 等待计数、消息投影 404 不冒充运行丢失、无轮次 / 已终态轮次确认一次后停止、未完成投影失败重试后收敛、未终态多种状态持续查询、身份不符不标记、未 started 的 terminal 不重启、lookup 后新 start lease 阻止写入、未知异常堆栈、普通调用者及 events 失败日志保留。

测试准备中，临时 PG initdb 被沙箱禁止创建共享内存，未启动；随后通过标准 bootstrap 的测试默认凭据连接独立命名测试库，未读取任何配置秘密。首次全文引用搜索还把 12 个集成模块纳入扩展执行：888 项、1 失败 / 15 错误 / 29 跳过，不计为验收通过。相关 3 个错误来自 Phase-3 手写旧 schema 缺新增列；已同步该 fixture 的列与最小 chat turn 表。其余 Phase-6 集成错误 / 失败来自既有 #911 operation index 归属 fixture 缺表，不在本次单测要求或平台 offline manifest 内，未修改这些无关集成模块。第二次执行 793 项、0 失败 / 3 错误 / 0 跳过，暴露 fixture 列替换未生效，修正后再完整执行；这些失败记录均保留。为避免在测试代码变化后沿用旧执行，首轮未完成平台验收已中断留档，最终验收重新完整启动并全部通过。没有将中断、跳过或单项重跑记作完整通过。

证据位于 `reconcile-quiet-and-skip-finished.evidence/`：独立 PG / 全部引用单测 / 完整验收日志及 JSON 数字、失败与中断记录、unit-modules.json、source-hashes.json、manifest-before.json / manifest-proof.json、各批次连接与网络隔离记录、测试启动器。

## Now / Later / Not needed

- Now：局部批量日志汇总、可靠终态确认、投影保留、expand-only 列及上述验证。
- Later：未在中间机部署和复核实际流量；由后续发布环节处理。无关 Phase-6 集成 fixture 问题不在本次代码修复范围。
- Not needed：生产批量改数据、真实模型、Node 行为修改、基础设施或模型策略变更、3000 / 8000 重启、SSH、Git 写操作、commit / push。
