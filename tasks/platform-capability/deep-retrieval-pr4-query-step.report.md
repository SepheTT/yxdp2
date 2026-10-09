# 深度检索第4步：Query复核预留重复计算

基线 `0d233646acd6fecad07384cd110db8f69a25288a`，工作区 `yxdp2-wt-drquery`，分支 `perf/deep-retrieval-query-step`。开始时 HEAD=origin/main。执行期间 origin/main 前进到 `a4a89f238`，合入AI批注修复、runtime-limits-derived和能力详情页PR5。只读重核：Query工具、复核/摘录构造器、受控合同及父边界文件均未改变；executor新增的是run_skill派发参数。主分支的预算冻结/模型容量合同已变化，**本次before/after及所有测试仍只针对冻结0d233646a，不能将旧预算before与新预算after混比**。合并时须保留双方manifest追加项，并重新冻结新运行合同供Claude复测。本工作区没有合并、commit或push。

## 1. 定位结论及其证据边界

本机同型合成范围复现的主要残差是 **`_budgeted_result → measured → _maximum_reviewer_input_bytes` 的复核输入容量预留计算**，不是最后组装发布内容，也不是模型调用。该函数位于 `backend/app/services/agent_controlled_excerpt_tool_service.py`。

因果链如下：

1. Query 完成候选阅读和全范围 availability 核对后进入 `_budgeted_result`，处于已有 `validated_elapsed_ms` 计时之外。
2. 为保留 Explain/Revise→独立 Review 的原容量门，`_maximum_reviewer_input_bytes` 枚举候选的合法最坏形状。本次5个已读单位共29种形状，每种都执行 `build_explanation_candidate`、`build_isolated_review_context`、`project_isolated_review_agent_context` 和精确JSON字节测量。
3. 复核构造携带全部冻结文档身份与全范围 `source_coverage`，并在既有模型视图/契约转换中重复深拷贝、哈希、序列化。因此成本随范围内容增加。
4. 首轮不适配既有容量时，`measured` 先去掉导航动作再算一次，之后去掉 Explain/Revise再量生成器请求。前两轮的复核问题、已读单位、coverage、revision及序列化前后缀完全相同，却重做同一个29形状预留，共58份复核上下文。不是58次模型调用。
5. 最后 `_fixed_terminal` / `fixed_controlled_excerpt_result` 组装终止结果只占约1毫秒。大 `publication_result` 与大范围相关，但其最终组装不是本次主要耗时。

350份的临时 `perf_counter` 分段（回调用离线序列化替身；嵌套计时，不能全部相加）：

|函数|优化前累计毫秒 / 次数|优化后累计毫秒 / 次数|
|---|---:|---:|
|`execute_controlled_excerpt_tool`|4152 / 1|2081 / 1|
|`_budgeted_result`|4129 / 1|2054 / 1|
|`_maximum_reviewer_input_bytes`|4080 / 2|2003 / 1|
|`build_isolated_review_context`|2795 / 58|1342 / 29|
|`project_isolated_review_agent_context`|1202 / 58|622 / 29|
|`_measure_next_input`（离线替身）|37 / 4|39 / 4|
|`fixed_controlled_excerpt_result`|1 / 1|1 / 1|

**不把本机结果冒充中间机完整13秒的计时归属。** 本机无 profiling 的350份复现约4.01秒，确认了同型路径及重复工作的函数级来源。中间机CPU、实际已读单位/阅读组数、coverage大小、Node HTTP回调、executor二次加载、回执写入/commit等未取得独立钟，不能将这13秒全部定量归给此函数。中间机合并后仍须由Claude按原调用复测；不承诺直接省掉13秒。

增长关系在本样本中是：范围扩大增加每份复核上下文的处理量，容量触发点又使预留计算从1遍变2遍。150→350近似随内容线性增长；50→150含容量分支突变，**不能据此宣称已证明算法随文档数超线性增长**。

## 2. 复现方式

构造N=1/50/150/350的等价合成冻结范围，除第一个既有公开测试文档外，文档/解析/投影/文件身份使用确定性UUID宽度，标题、原文和哈希全由公开测试夹具生成，固定5个候选。350份工具结果为165,534 UTF-8字节，接近中间机大结果的数量级。

入口是生产 `execute_controlled_excerpt_tool` 的 composable Query 域路径：原合同/hash、动作校验、编号签发、availability身份/版本核对、完成循环、精确复核容量预留、预算筛选、固定终止、localize、原有v2父任务边界签发及结果哈希均执行原函数。授权快照、检索返回、正式阅读返回、数据库stats和前史用固定证据替身；同时测不带next_request_measurement标记的历史输入合同和带该标记的合同；两者都保留原父边界测量，后者另有Query动作筛选的三次测量。逐次记录完整public_result哈希，未起Node HTTP服务。

这是用户允许的**等价合成范围离线重放**，不是350份真实资料的数据库ACL/检索端到端测试。没有启动8016或任何现有服务，没有正式库写入。专门测试库仅供隔离测试使用，不复制正式资料；真实模型/embedding/重排外呼均为0。计时只在测量脚本的临时函数包装器中使用 `perf_counter`，输出invocation_id、阶段、毫秒与次数，未添加生产观测字段。

本机150/350份固定旧容量下返回的是本地完成的预算失败发布状态；域/回执`succeeded`不等于答案已发布。保留该结果正是本次等价条件，不能为跑通而扩大容量。提供的中间机摘要不足以确认其`publication.status`，因此本报告不将这个合成结果解释为中间机医学回答质量结论。

## 3. 最小优化及理由

生产只改 `_budgeted_result`：在该函数本次调用内保存一个 `reviewer_input_reserve` 整数；当动作筛选仍需要Explain/Revise时复用已算出的预留量。不省略合法候选形状，不裁复核证据，不改变输入字节算法；仍测量每一轮变化后的生成器请求和回调。

为什么安全：`measured` 各轮只改变生成器可用动作、导航显示和`reading_closed_for_input_budget`。`_maximum_reviewer_input_bytes` 实际读取的问题、单位、coverage、revision、合同、conversation及projection在本次预算决策内不变；新Query/Read/Find进入新的 `_budgeted_result` 时局部值重新为空。错误路径仍抛给既有fail-closed处理，未跨请求缓存ACL或来源。

Now仅消除已证实的一次重复预留。Later可研究29种形状之间不变证据的重用，但需要独立字节等价证明，本次不做。更改Query发布结构、长期缓存、新服务、模型/候选/预算/时限/证据门和独立Review策略均不需要。

## 4. 等价性与规模对照

原始版本从冻结HEAD的工具服务源码加载为独立模块，优化版使用本工作区源码；同夹具AB/BA交替，各N3组，冷样本单列保留。对照直接比较完整JSON的UTF-8字节，包括所有私有Host状态、状态hash、publication和publication_hash，**允许内容差异为零**。8份冻结基线（N=1/50/150/350 × Query测量标记开/关）来自优化前源码，unit test再次核对字节长度、SHA256、回调顺序及每次public_result hash。

规范回执使用实际 `_receipt_payload` 和schema校验，在固定receipt_id、invocation_id、created_at下逐字节对照。线上回执唯一允许的非语义差异是执行时间事实、实际时间戳及新生成的回执/调用身份；其中执行事实会连带改变含它的容器哈希。未把固定回执投影对照称为真实DB INSERT/commit测量，也未验证真实Node HTTP传输。

无profiling、只对域入口包一次 `perf_counter` 的主耗时中位数（毫秒）：

|授权范围N|优化前|优化后|减少|
|---|---:|---:|---:|
|50|293.276|284.119|3.12%|
|150|1831.071|957.039|47.73%|
|350|4012.893|2054.381|48.81%|

同路径回调计时对照也保留在JSON：350份before有/无细分包装为4152.312/4148.140毫秒，after为2081.211/2136.031毫秒。单对照有运行抖动，不能精确扣除计时开销；主曲线不启用内部细分包装。

50份未触发第二次预留，微小差异只作噪声；本项收益来自取消第二遍，并没有让一次完整预留变快。冷样本、全部原始样本、基线源码hash、直接字节等价断言和嵌套分段见 `deep-retrieval-pr4-query-step.evidence/scale-and-equivalence.json`；重放脚本为 `scripts/validation/deep_retrieval_query_step_perf.py`。原retrieval时间被固定输入排除，此表不能当作全Query线上dispatch或enhanced端到端提速。

## 5. 离线验收与清理

相关6个测试模块：160项通过、零跳过（`related-tests.log`）。新增模块3项，包含8组冻结字节基线、预算动作筛选时只计算一次及跨Query不复用。

平台正式manifest仅在末尾追加该模块。完整平台验收：2,128项，通过，失败0、错误0、跳过0，退出码0，套件534.064秒（包装进程539.484秒；`platform-acceptance.log`、`platform-exit.json`）。

首轮平台验收因本工作区缺前端/Node依赖，2项失败、12项错误、零跳过；原日志保留为`platform-acceptance.initial.log`。只临时链接主仓已有node_modules，不安装或修改主仓依赖。受影响14个模块113项复查全通过、零跳过（`dependency-check.log`），随后完整重跑平台验收通过。该首轮失败不计为通过。

test-all启动门：第一次pg_stat_activity=50，等待一分钟；第二次=45，才启动，记录在`test-all-gate.jsonl`。test-all通过，脚本退出码0（包装进程1,155.002秒）：后端unittest报告Ran 14,454，OK，skipped=114；即实际执行通过14,340项，条件跳过114项。后端套件1,135.486秒，HMAC proxy pytest 3/3通过（0.17秒）。114项跳过逐项及26组理由保存在`test-all-skips.json`，包括opt-in集成测试、未随Git交付的私有历史夹具、退役Python路径及sandbox进程元数据不可用等；未为本次扩大这些开关。本次新增和平台验收均零跳过。

测试隔离数据库连接日志只有`drquery_pr4_20261010_test`。全部套件结束后已删除该专用测试库，删除后pg_database查无该库（`cleanup.log`）。两个本次创建的依赖链接已核对目标后移除（`dependency-cleanup.json`）。没有启动临时后端/worker/Node服务，没有重启现有服务，没有生产计时改动需要卸载；只保留离线可复现测量脚本。已有`.codex-out/`和方案文件保持原样；diff --check通过，未暂存。

**READY（冻结分支的离线实现与验收交付）。** 中间机13秒的完整分段归属和真实端到端收益仍由Claude合并后复测，本报告不把合成曲线当真实交付时间。
