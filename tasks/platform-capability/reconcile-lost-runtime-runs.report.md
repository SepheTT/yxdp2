# 对账遇到丢失运行的收尾与日志降噪

结论：READY。全部要求的回归与平台离线验收已通过，零跳过。代码变更仅在当前工作区；测试使用隔离测试库；未进行 Git 写操作、服务重启、SSH、真实模型调用或生产数据修复。

## 目标与根因

目标：只有运行查询明确返回不存在、本实例归属可证明、最近活动已超过 10 分钟时，才收尾为失败终态；其他情况保留重试，已知故障不再输出完整 Traceback。

现场数量与日期来自用户提供的 Claude 中间机核对，本次没有连接中间机或读取生产数据。当前基线为 `ba1c054c97e494824bede84011c53f4538df0c92`，分支 `fix/reconcile-lost-runtime-runs`。

已从当前代码独立核对的因果链：

1. `reconcile_session` 对绑定的轮次调用 `lookup_run`。Node 的 `lookupRun` 从运行时自己的 `agent_operation_index` 取运行；没有记录时抛出 `agent_runtime_run_not_found`，HTTP 层转为 404。
2. Python 客户端将 404 映射为 `AgentRuntimeNodeError(agent_runtime_node_not_found, status_code=404, reachable=True)`。
3. 原对账通用异常分支打印完整堆栈，再将轮次留在 `projection_failed`，错误码为 `agent_chat_reconcile_failed`。后台下次仍能选中它，没有终态收敛。
4. 原异常分支每次刷新 `updated_at`。如果直接以这个时间增加宽限检查，反复失败会让宽限永远不过期。

## 判定依据与保守边界

### 错误分类

只有直接 `lookup_run` 抛出的 **错误码 `agent_runtime_node_not_found` + HTTP 404 + reachable=True** 进入丢失运行判断。消息列表、投影等后续步骤的 404 不代表运行丢失，不会触发该收尾。

客户端静态错误码还包括 `agent_runtime_node_unreachable`、`agent_runtime_node_server_error`、`agent_runtime_node_invalid_response`、`agent_runtime_node_request_rejected`、`agent_runtime_node_service_token_invalid`；其他 4xx 也可能携带响应给出的业务错误码。超时/网络不可达映射为 unreachable，5xx 映射为 server_error。这两类保持原有非终态恢复路径，但只打印一行 warning。未知异常、未知拒绝与异常响应仍保留完整堆栈。

### 实例归属

在 #911 已有 `agent_runtime_job_ownership_service` 中增加同语义的查询函数：本实例 `AGENT_RUNTIME_PG_SCHEMA` 的 `agent_operation_index.run_id/session_id` 必须与公共 `agent_run_bindings.run_id/session_id` 配对，同时匹配轮次的 runtime session。原域任务的归属 SQL 条件不变。

公共 binding 的 `operation_id`、`attempt_id`、创建时间和 provisioning owner 并没有持久的实例 schema 身份；它们不能单独证明“本实例曾创建”。运行时 index 也没有独立的永久历史归属备份。**Node 查询运行和本次归属检查使用同一张 index；在 schema 一致且 index 已删除的稳定情形，真实 404 对应的归属无法证明。此类历史孤儿不会自动关闭，只降为 warning 并保留。** PG 正向用例用 Node 故障替身模拟“404 但本实例归属证据仍在”，没有把这类合成用例描述为真实 Node 存储丢失的实测。

schema/index 不存在、没有配对记录、其他实例有记录、本地 run 的 session 不匹配，一律不能授权收尾；不扫描其他实例 schema，不以默认 schema 或公共 attempt 兜底。Host 的 session/attempt 与 binding 不一致也保留。

### 宽限与并发

使用局部常量 `LOST_RUNTIME_RUN_GRACE = 10 分钟`，不增加配置或修改全局部署策略。现有 prepare/start 默认超时均为 30 秒；10 分钟为其 20 倍，且活动中的 provisioning/start lease 也会阻止收尾。

收尾前在同一事务中锁住轮次、绑定与已有 Host，并锁住用于证明归属的本地 operation 记录。重新核对实时身份和最近活动：轮次创建/更新时间/心跳、binding 创建/激活/启动/prepare 时间、Host 更新时间/心跳都不得晚于 `now - 10 分钟`；等于阈值允许收尾。轮次更新时间缺失、或已记录的活动时间不合法，不授权收尾。并发新增心跳会阻止用旧快照收尾。

已知故障不再刷新失败轮次的 `updated_at`，避免将失败轮询冒充活动；正常运行的心跳更新保持原样。非本实例或归属未知的直接运行 404 不改变轮次、binding 或 Host。本实例的新失败若未过宽限，则复用既有 `projection_failed/agent_chat_reconcile_failed` 加入后台重试，保留更新时间和心跳；这保证用户关闭页面后仍能在宽限到期时自然对账，不新增重试队列。

## 改动与用户可见结果

- `agent_runtime_chat_adapter.py`：仅在直接运行查询的明确 404 分支进入受保护的丢失投影；复用 `project_terminal_turn`、既有 compact terminal receipt 与 `_reconcile_failed_host_run`，没有新状态机。
- `agent_runtime_job_ownership_service.py`：增加严格 run/session 归属查询，复用原 schema 校验；原 #911 域任务归属门禁没有放宽。
- 成功收尾时：轮次 `state=terminal`，`state_version` 增加，设置 `terminal_at` 和 `error_code=agent_runtime_run_lost`；对应 Host attempt 原子转为 terminal。
- binding 没有 `terminal` 状态，既有枚举为 provisioning/active/failed。丢失运行采用既有 `failed` 与 `failed_at` 写法：active 转 failed，已经 failed 的保留原失败时间。这样退出 `reconcile_once` 对 active/provisioning binding 的恢复选择；不再启动或 resume 已丢失运行。
- 终态 receipt、轮次、binding 和 Host 在一个事务提交；receipt 写入失败全部回滚。receipt 只有失败状态与错误码，不调用缺失 session 的消息接口，不生成 final message 或伪造回答。
- `chat-review-failure.ts`：现有失败展示映射增加中文“这次运行已中断，请重新发送。”没有断言所有丢失都由服务重启造成。现有终态 UI 在实时及重载历史中结束该轮。
- 已知 not_found/unreachable/server_error 每轮输出一行 warning，包含 `turn_id/run_id/error_code`，无异常正文或堆栈；未知错误仍使用 `logger.exception`。Node 客户端原有请求失败日志保持原状。
- `offline_manifest.json`：仅在末尾追加新 PG 模块，原有 139 组及模块列表完全保留。

## 验证记录

首次平台验收的 Node 合同用例发现本工作区缺少 `agent-runtime/node_modules`（缺包 `ajv`）。在本工作区添加指向主仓已有依赖的软链接后，该合同的 3 项 Node 测试通过，0 失败/跳过；没有安装依赖或改动主仓。首次失败与后续完整重跑分别保存日志。已中断不可能通过的首轮及准备过程的未完成运行；最终完整验收使用独立命名的本地测试数据库，避免共享测试库并发影响。未完成运行不计为通过。独立测试库准备阶段曾因连接格式不是应用要求的 URL 而失败（0 项执行）；修正测试启动参数后，最终完整验收通过。

所有数据库用例通过现有 test bootstrap 使用隔离的本地测试数据库及合成数据；没有读取患者记录或生产库。测试模式忽略工作区配置秘密，模型关闭；测试网络隔离日志随证据保留。

| 验证 | 执行数字 | 结果 |
| --- | --- | --- |
| 首轮新 PG 回归 | 18 项 | 通过，0 失败/错误/跳过 |
| 最终新 PG 回归（独立执行） | 21 项 | 通过，0 失败/错误/跳过 |
| 全部引用模块单测及新增 PG 回归 | 19 模块，258 项（包含最终 21 项新 PG 回归） | 通过，0 失败/错误/跳过 |
| 前端相关回归 | 7 文件，Node runner 37 项 | 通过，0 失败/跳过；另有文件内部断言，未重复计数 |
| 平台离线验收 | 140 组，3,025 项，758.852 秒 | 通过，0 失败/错误/跳过；进程退出码 0 |
| `git diff --check`、manifest 原条目比对 | 通过 | 没有空白错误；139 组原条目不变 |

新 PG 回归覆盖本实例/超宽限终态与退出再次选择、未过宽限后自然到期、最近 turn/Host 心跳和 binding 启动、10 分钟边界、非本实例、index 记录丢失、schema 丢失、session/attempt 不匹配、活动 start lease、binding 已 failed、unreachable/503 多次重试无堆栈、正常 running 和正常 terminal、后续消息接口 404、未知异常完整堆栈、并发心跳、投影失败事务回滚、原 running 轮次未过宽限时进入既有后台重试并在到期后收敛。

证据目录：`reconcile-lost-runtime-runs.evidence/`，含 `pg.log`、`pg-final.log`、`unit.log`、`unit-final.log`、`unit-modules.json`、`unit-summary.json`、`frontend.log`、`acceptance.log`、`manifest-proof.json`、`source-hashes.json`、`acceptance-summary.json`、`verification-summary.json` 和隔离记录。

## Now / Later / Not needed

- Now：上述受保护收尾、已知错误日志降噪和回归验证。
- Later：如果还要求自动收尾 index/schema 已删除的历史孤儿，需要另行确认可持久证明实例归属的方案。本次没有添加元数据字段、迁移历史归属或猜测实例身份。
- Not needed：批量数据修复、真实模型、服务重启、基础设施变更、Git 写操作、提交或合并。

最终核对：6 个源码/测试/manifest 文件哈希与完整验收开始前一致；manifest 原有 139 组未变化；验收记录的数据库全部为测试库。中间机历史轮次未实测、未部署，本报告不声称现场 11 轮均已收尾。

## 第二轮：index 已删除的历史／重启孤儿收尾

本节覆盖第一轮中“归属未知始终保留”和 Later 的历史孤儿限制；第一轮验证数字保留为历史记录。目标是让直接运行查询明确返回不存在的长期孤儿退出对账，且新活动与暂时性故障不能误触发终态。现场事实来自用户提供的 Claude 只读核对：10 个反复 404 的运行，本实例 index 全部不存在；binding 为 active 8 个、failed 2 个，只有 2 个有 projection_failed 轮次，其余 8 个没有轮次。本轮没有连接中间机。

### 规则与阈值理由

- 直接 `lookup_run` 的 `agent_runtime_node_not_found + HTTP 404 + reachable=True` 才能触发新增收尾；消息投影接口的 404、不可达／超时／5xx、其他拒绝都不触发。
- 保留“本实例 run/session 归属可证明 + 无活动至少 10 分钟”的快速路径。新增局部常量 `LOST_RUNTIME_RUN_STALE_GRACE = timedelta(hours=24)`：全部活动时间严格早于 `now - 24 小时` 时，即使无法证明实例归属，也允许收尾。恰好 24 小时仍等待下次对账。
- 24 小时远大于正常运行的心跳间隔及已有 30 秒 prepare/start 超时，能保护部署、启动及短暂失联。用户确认的部署前提是，共享库隔离测试实例的生命周期远短于 24 小时，其 24 小时前的运行不可能仍活动。因此没有增加持久实例身份、数据库迁移或全局配置。
- 两条路径共用 `agent_session_binding_service.lost_runtime_run_binding`。核对 turn 的创建／更新／心跳，binding 的创建／激活／启动／prepare／absence_observed_at，Host 的创建／更新／心跳；必需时间（turn updated_at、binding created_at）缺失、任一已记录活动时间非法、身份／attempt 不一致、有效 start/provisioning lease 都阻止收尾。失败轮询不刷新这些活动时间，也不新增 absence marker 来把历史孤儿再延迟一天。

### 原子性、恢复与日志

轮次路径先锁实时 turn，再在同一事务锁 binding 与 Host、重新读取活动时间；10 分钟路径仍锁本地 operation 归属记录。复用第一轮失败投影：`terminal / agent_runtime_run_lost`、失败 receipt、Host 终态及 binding failed 原子提交，失败全部回滚。用户可见文案仍为“这次运行已中断，请重新发送。”没有调用已丢失 session 的消息接口或伪造回答。

binding 路径先锁对应轮次再锁 binding／Host，只处理没有轮次的 active binding；存在轮次则留给原子投影，避免提前失败破坏 receipt 收尾。符合条件时复用 `failed / failed_at=COALESCE(failed_at, now)`，下一轮不再被选择。provisioning 的既有有界恢复逻辑保持原样。未知归属、未过阈值的已绑定 running 轮次进入现有 projection_failed 后台恢复选择，保留活动时间，使用户关页面后仍会自然收尾。

提交成功后仅记一条 info，包含 `run_id / turn_id / reason=run_lost_stale`；没有轮次时 `turn_id=None`。两条对账路径共享有界进程内 warning 节流（最多 4096 个 run）：同一错误与恢复状态 10 分钟内不重复记录，错误／状态变化立即记录，运行恢复或成功收尾时清除节流记录。没有全局修改 httpx 日志策略；未收尾时底层请求仍会产生其原有请求日志，收尾后由于退出选择，不再产生这些运行的 GET 404 循环。

### 中间机 10 个运行的预期效果

上线时若这 10 个运行的全部活动时间均已早于 24 小时阈值，首次对账即可完成：2 个有轮次的运行生成失败终态并关闭对应 Host，已 failed 的 binding 保留原 failed_at；8 个仅有 active binding 的运行置 failed。后续轮次和 binding 对账均不再查询它们，不再发生 404 循环。这里是根据现场状态与规则推导的预期，不是中间机实测。

必须保留阈值约束：10 月 13 日 02:51 新建的孤儿，在同日 22:00（本轮核对时间，Asia/Shanghai）尚未满 24 小时；如果上线时仍未满 24 小时，它会继续保留，待 10 月 14 日 02:51 后、且没有更新活动时间的首次对账收尾。不能在遵守 24 小时规则的同时承诺它当天上线立即收尾。

### 第二轮验证

完整验收首次运行在 OCR spawn 用例重新导入测试启动器时，因启动器缺少 main 入口保护而重复执行验收、覆盖日志；已中断，不计为通过。启动器补上 `if __name__ == "__main__"`，随后改用全新命名测试库完整重跑，保留中断日志。产品代码未因此修改。修正启动器后的完整运行执行 3,041 项、1 失败、0 错误／跳过；唯一失败是既有 `EnhancedFilePicker.folder-list.dom.test.tsx:113` 查找按钮的 DOM 子用例。该用例等待请求发起后直接查询按钮，尚未等待按钮渲染；独立复跑通过，提示时序偶发失败。保留完整失败日志，再用新命名测试库完整重跑；没有修改这个不相关组件或测试，也不把单项复跑当成完整验收通过。最终结论：**READY**。最终完整重跑全部通过，零失败／错误／跳过，进程退出码 0；此前失败的 DOM 子用例本次也通过。所有执行使用新命名的隔离测试库及既有 test bootstrap，Node／模型使用替身；没有 Git 写操作、SSH、部署、服务重启或生产数据修复。manifest 仅在原 140 组末尾追加新 PG 模块组，原条目不变。

| 验证 | 实际执行 | 最终结果 |
| --- | --- | --- |
| 第一轮及第二轮独立 PG 回归 | 2 模块，37 项（第一轮 21，第二轮 16） | 通过，0 失败／错误／跳过 |
| 引用改动模块的全部单测及 PG 回归 | 21 模块，281 项（包含上述 PG 用例） | 通过，0 失败／错误／跳过 |
| 前端相关回归 | 7 文件，Node runner 37 项 | 通过，0 失败／跳过 |
| 平台离线验收最终完整重跑 | 141 组、293 模块、3,041 项，863.305 秒 | 通过，0 失败／错误／跳过；退出码 0 |
| 最终文件／manifest／差异核对 | 8 个源码／测试／manifest 哈希与验收前一致；原 140 组不变，仅末尾追加 1 组；git diff --check | 通过 |

第二轮证据目录：`reconcile-lost-runtime-runs.evidence/round2/`。新增 PG 模块覆盖 index 缺失的旧轮次／仅 binding 收尾与下一轮不再查询、24 小时边界、所有活动字段、近期 Host 心跳、查询后并发新活动、暂时性故障与错误分类、10 分钟 binding 快速路径、原子投影回滚、未知归属运行进入后台恢复，以及两条路径日志节流和恢复后重新记录。

Now：24 小时兜底、原子活动检查、停止终态重查、warning 节流及本节回归。Later：无本轮必需后续。Not needed：历史实例身份迁移、全局模型／部署策略、生产批量修复、提交、推送或 SSH。
