PARTIAL（代码与离线验收完成；真实验收未达到两个新实例均成功处理任务的条件）

# 多运行实例域任务归属

## 冻结目标与根因

工作区 `yxdp2-wt-rtisolation`，分支 `fix/runtime-instance-job-ownership`。完成条件：不同 runtime schema 的实例共享 PostgreSQL 时，恢复、投递和 worker 领取只处理本实例的域任务；外来任务不加锁、不改写、不结算失败；合法旧任务在默认单实例下继续处理；引用改动模块的单测全通过、平台零跳过，并通过正常队列完成 2–3 个真实问题，模型请求不超过 30 次。

已核对 `AGENTS.md` 的 Decision and Execution Standard、两份优先架构文档及 `deep-retrieval-leftovers.report.md` 的“两条失败路径”。原因链是：公共 `domain_tool_jobs` 无实例筛选 → 主仓 reconciler 把隔离任务投进主仓 Redis → 主仓 worker 按自己的 schema 查不到因果条目 → 执行与失败封装都报因果错误 → 等到截止才取消结算。约 140ms 是截止后的结算延迟，不能靠延长工具预算修复。

## 最小实现：复用现有持久化归属，零 DDL

归属依据为本实例 `AGENT_RUNTIME_PG_SCHEMA.agent_operation_index` 中的 `run_id`，并与公共 `agent_run_bindings` 的 `run_id/session_id` 配对。Node 现有 operation 投影持久化这两个身份，`run_id` 已有唯一索引；没有新增实例协议、数据库列或 JSON 内部字段。

- `agent_runtime_job_ownership_service.py`：共用 SQL 归属谓词和 invocation 列表过滤。schema 名称先验证，再引用。
- `agent_runtime_async_tool_service.py`：恢复扫描在 `ORDER BY / LIMIT / FOR UPDATE SKIP LOCKED` 之前过滤归属，包含 running、已有收据和 terminal 无收据各分支。外来积压不会占用本实例恢复批次；取消入口也不能改写外来任务。
- `agent_default_tool_executor_service.py`：`_load_job` 在加锁前过滤；错队列消息返回 `claimed=false`，不 dispatch、不写失败收据。所有单条/批量投递再次筛选，外来列表为空时不连接 Redis；执行后结算也重新读取归属。
- `test_runtime_instance_job_ownership.py`：12 项实际 PostgreSQL 测试，两个 runtime schema 共享同一套域表。manifest 原有组及顺序保留，仅在末尾追加这一组。

`agent_runtime_reconciler.py` 无需改动：其既有投递路径调用已过滤的恢复结果和投递函数。因果校验、不可重放保护、证据门、工具期限、模型和排名没有改变。本实例的坏因果数据及 stale attempt 仍进入原安全处理，不把这些错误藏到归属判断中。

**兼容边界：**任务不需要新 owner 字段；默认 schema 仍是 `agent_runtime`，有现存 runtime run/session 的历史任务沿同一路径处理。缺失 runtime 记录或会话身份不匹配的孤立记录保留原状，不推定给默认实例，否则会重新打开抢领漏洞。同一个 runtime schema 表示同一个逻辑执行域；需要隔离的实例必须使用不同 schema。没有 DDL、迁移、回填或旧行重写，因此没有新增列影响 `releases/*/snapshot.py` 的表结构比对；未改发布脚本。

## 离线验证

证据目录：`runtime-instance-job-ownership.evidence/`。

|检查|实执行结果|证据|
|---|---|---|
|修前红测：用 HEAD 原生产函数运行新回归|12 项，9 失败、1 错误、0 跳过|`red.log` / `red-exit.json`|
|定向回归：引用两个改动服务及新增服务的全部单测，另含 reconciler 单测|105 项通过，0 失败/错误/跳过；3.732s|`focused.log` / `focused-exit.json` / `focused-modules.json`|
|首轮平台|2939 项，1 失败、0 错误、0 跳过；726.812s|`first-platform.log` / `first-platform-exit.json`|
|第二轮平台|2939 项，1 失败、0 错误、0 跳过；747.794s|`retry-platform.log` / `retry-platform-exit.json`|
|文件夹选择器 DOM 模块独立复测|1 项通过，0 失败/错误/跳过；9.583s|`dom-recheck.log` / `dom-recheck-exit.json`|
|默认 schema 历史任务只读检查|新谓词选中 502 条既有 terminal 任务；未执行/改写这些任务|`default-legacy-read-check.json`|
|最终平台|2939 项全通过，0 失败/错误/跳过；770.186s|`platform.log` / `platform-exit.json`|

首轮平台失败为已有 `test_post_explain_transport_regressions` 对 Node reporter 格式的断言：Node 的四项实际子测试全部通过，但直接 Node 启动给了 TAP，包装断言需要 spec。验证启动器改用既有约定的 `node-spec.sh` 后全量重跑，没有修改该测试或 Node 产品代码。第二轮出现未改动的文件夹选择器 DOM 断言失败；该模块独立复测通过，未改其源码或测试，保留失败记录并进行第三轮全量验收。恢复批次测试随后加强了夹具，让外来任务确定排在本实例前面，再完整执行上述 105 项。

新回归实际覆盖：A/B 各自恢复和领取；外来 running/never/terminal/已有收据及 host 原值不变；外来任务不持锁；错队列不执行/不写收据；单条与批量投递过滤；无新增归属字段、无因果 entry 的旧任务仍可领取；本实例 never-replay 继续阻断；缺失 runtime/错 session 不 fallback；外来取消和期限结算不改写；默认 schema 和无效标识符。

## 真实验证：30/30，未通过

正常 API→Redis→ARQ worker→收据流程；没有绑定执行者立即领取，没有替换 dispatch。临时 API 只启用同一个域任务恢复函数，关闭无关的全局 bootstrap/修复。使用不同 runtime schema、空的独立 Redis DB、独立临时服务认证和仓外临时存储。模型配置经主仓指定脚本加载，实际 chat 模型均为 `qwen3.8-27b`，没有换模型、改注册表或修改主仓配置。

|请求|实例|实际模型审计数|域任务结果|最终回执与结论|
|---|---|---:|---|---|
|L05 头孢噻肟钠说明书禁忌|A|10|采样9个任务；多个被旧主仓执行，其余也有业务/安全失败|未 qualified；不通过|
|L06 维泊妥珠单抗说明书禁忌|B|1|Query 未由 B 正常结算；旧主仓仍参与|未 qualified；不通过|
|L07 特立妥单抗说明书禁忌|A|1|A 自己执行，但返回 `agent_host_tool_snapshot_stale`|未 qualified；不通过|
|I_A 明确调用 list_skills|A|5|1个域任务由 A 正常 worker 处理，`status=succeeded`|qualified；本实例正向成功样本|
|I_B 明确调用 list_skills|B|7|第1个无 B 成功收据、错误类型与旧主仓路径一致，执行者未独立确认；第2个由 B 自己处理，但匹配能力不可执行，业务拒绝|qualified；**不能当成 B 工具成功**|
|I_B_exact 复用 A 成功的 keyword/limit|B|5条审计，实际只剩4次发送额度|唯一域任务失败，非 B 的成功收据，执行者未独立确认；随后请求上限触发|`agent_model_stream_error`，未 qualified；不通过|

最终实际发送 **30次：chat 28、其他模型请求2**，包括生成、复核、检索模型请求和重试。计数器安装在 backend 和 worker 的实际 HTTP 发送边界，共用文件锁，第31次发送被阻止。失败前的零模型请求启动和非 native 路由探针均未计成成功样本，没有重置已使用的真实请求额度。

**旧主仓抢领有直接证据。** 对第一组精确 invocation 查询主仓 `review-worker.err.log`：采样11个域任务中，6个出现在主仓 worker 日志；第一组错误含 `AgentDefaultToolExecutionError`、`AgentToolCausalOrderError` 及缺失收据。A/B 新 worker 的结果按其进程、invocation 和本实例 runtime run 存在性对应。没有观察到新 A/B worker 成功收据属于对方；但第三个旧主仓仍能执行它们的任务，故这不构成完整的 A/B 正向验收。B 自己返回的业务拒绝也与抢领分开报告。

`CompletionReceipt.qualified` 不替代工具成功或说明书答案语义正确。两个 inventory 回执均 qualified，但只有 A 的一次工具调用实际 succeeded。没有为达到通过率放宽因果、业务或证据门，也没有调大截止、用同步绑定执行者绕开队列，或突破模型请求上限。

**结论：真实验收未通过，整体 PARTIAL。** 当前补丁的 SQL/worker 防御通过离线实测；不能据此声称当前本机旧栈环境已隔离或深检已可信。需要所有参与共享数据库的旧 backend/reconciler、worker 更新后重启，再完成真实正向验收。本任务明确禁止操作主仓，未执行该发布阶段。

证据：`deep-*-result.json`、`native-inventory-*-result.json`、`I_B_exact-result.json`、对应 worker outcome 日志、`old-main-worker-proof.json`、`all-real-worker-proof.json`、`real-request-budget.json`。最初普通 inventory 请求未进入 native runtime、0模型/0域任务，保存在 `nonnative-*`，不冒充真实验证。

启动准备问题均单独保留，未归因给本次归属代码：候选 Redis DB 非空拒绝；服务认证格式；Node 最小连接池为2；Python gateway 必须先就绪；存储必须在仓外；登录返回字段为 token；继承的 opt-in 模型 capture 路径写入被沙箱拒绝。临时实例关闭该 capture，未修改主仓 capture 文件。`first-* / second-* / retry-* / readiness-* / storage-gate-* / login-contract-* / capture-permission-*` 保存失败记录，均0实际模型请求。不得把这些入口失败算成隔离修复效果。

## 交付边界、清理与后续

启动前共执行23次实际 PG 门检查，最高 `pg_stat_activity=43`，没有遇到≥45，无需进入每分钟等待。门记录见 `resource-gates.jsonl` / `resource-gate-summary.json`。

没有 Node 产品源码或 dist 改动；未触发 tsc/dist 同步条件。平台包含的既有 Node 断言在最终整套验收通过。manifest 原131组内容和顺序保留，仅末尾追加本任务1组。

最终检查：本任务15个域任务均已结算为 terminal，非终态0；残留的一个过期任务通过原期限取消/结算接口收尾，未领取或派发执行。测试数据库与所有本任务 runtime schema 已删除，临时存储与精确私有 Redis 结果键已清理；未 flush、未操作 Redis DB0。8018/8118/8019/8119 无监听；任务创建的依赖链接已移除。生产/测试/manifest 哈希与冻结 HEAD 一致，`git diff --check` 通过。见 `expired-own-job-cleanup.json`、`final-checks.json`。

后续独立读取当前主仓日志对本次样本已无精确匹配；不覆盖早先保存的6条正匹配，也不据此对后续调用作全覆盖执行者归因。日志是否轮转/替换未核实。

主仓8000/3000最后均HTTP 200。每次单个临时实例入口内部的前后监听者相同；结束时另一执行进程的独立复核显示 PID 集合不同，原因未核实，因此**不宣称整段任务主仓 PID 全程不变**。本任务没有发出主栈启动/停止/重启命令；只停止自己启动的子进程。

只改此工作区文件；没有 Git 写操作、commit/push、SSH、主仓文件修改或 8000/3000 重启。未打开或打印 `.env`/secrets、真实凭据、真实内部绑定/签名或患者信息。修前工具输出曾包含一行合成测试夹具的 attempt/session 身份；保留日志已去掉该合成身份载荷，没有真实绑定或签名暴露。

- Now：最小代码修复、规定单测与平台验收完成；真实验证如实记录为未通过，30次上限已停止，报告与清理完成。
- Later：Claude 提交及合并后，让使用共享库的旧 backend/reconciler 和 worker 全部更新、重启。只更新隔离实例不能阻止旧代码继续抢领；本次没有操作这些服务。
- Not needed：新增数据库列/实例字段、跨 schema 扫描猜 owner、Redis 归属替代 PG 真相、放宽因果/证据规则、延长截止、改模型/检索/前端或扩大评估。
