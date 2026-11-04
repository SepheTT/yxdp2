# 运行限额可见性方案（2026-11-04，阶段 1）

**阶段 2 已获准实施（2026-11-04）；按用户调整分批交付，未完成项不得声称已接通。**

最短做法：把各运行器已经知道的限额、实际交付范围和提交缺口，归到现有 `runtime_limits / trace / material_coverage / analysis_completion / result_completion`；分页和增量提交能解决的，在原运行器内继续；停止后仍有缺口的，结果页与统计必须同时说明。不能靠统一放大数字，也不能只增加一条警告文字。

## 1. 冻结目标、证据与边界

- 工作区：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-limitvis`；分支 `feat/run-limit-visibility`；核对时 HEAD 与 `origin/main` 均为 `1c46b88a084bdac26921fd64edef013a8d977952`。
- 开始时唯一工作树条目为未跟踪的 `tasks/execution-limits-audit-2026-11-04.md`。保留它；本阶段仅新增本方案，不修改生产文件、不改分支、不暂存或提交。
- 已阅读 `AGENTS.md` 十条执行标准、`CLAUDE.md` 的运行时与约定、`00_READ_FIRST_FOR_CODER_CLAUDE.md`，以及上一轮审计全文（85 组限额目录、风险分级、两端近 30 天统计）。下文接入位置已重新查看当前源码；统计数字来自上一轮报告，**不是本轮重新查库的结果**。
- 未读配置文件、密钥、令牌或 secrets；未调用模型、查询 PG、打开业务页面、跑测试、重启服务或访问远程机器；未访问 `../yxdp2-wt-ledgerbudget`。
- 用户给定的三机 `patient_record_facts_enabled=False` 作为本方案输入，不假称本轮验证。源码 `backend/app/services/material_blocks/templates.py:60` 确认停用 facts 时新建模板返回 `ledger_mode=not_applicable`。**不把空用药清单当成零工作量或已完成证明。**

**唯一目标**：现行流程新建的技能及其调用路径，命中实际执行/交付上限后，不再静默缩小处理范围；每个终态都能解释“哪个上限、实际值和来源、剩下什么、下一步是什么”，列表与统计能找出成功但未完成的运行。

**完成条件（阶段 2 的验收条件，本轮未执行）**：

1. 第 4 节每条路径都有正反例：确实停止且有遗漏、分批后完成、全部交齐后才命中收尾限额、完整性未知。
2. 限额摘要在持久化终态、详情、作者结果、批量行、筛选与统计中一致；外层 `success` 不能掩盖未完成，`manual_required` 也不能被一概当未执行。
3. B 本批仅将累计/单次输入命中接入 A，说明有效值、来源、已用量和缺口；108 万顶、正文公式与父池分配保持现状，工作量预算设计保留在 Later。
4. C 的四项以及第 7 节 Now 条目，要么在原有续读/分批机制内完成，要么精确保留缺口；没有“切掉尾部后缩小分母并报告完整”的分支。
5. 同一原文窗口的返回、实际送入模型、完成判断和提交是不同事实；引用仍只授权实际交付的文本，不扩大证据窗口。

**已核对的因果链**：

`平台/技能/冻结/环境/模型容量` → `实际限额取交集` → `工具/节点只交付部分或模型未交齐结果` → `缺口散落在不同 trace、报告或错误里，有的没有记录` → `success 与完成情况分离、只按 failed 的统计漏报`。

上一轮报告本机累计输入命中 445 次，其中明确不完整 346 次、已完整 99 次；中间机为 125 / 94 / 30。报告另指出本机正文公式正式病历样本 88 次明确不完整。这支持补足命中可见性和统计，预算公式本批不改，不能证明每次命中都失败，不能证明新实现的通过率。

## 2. A：统一记录，保留现有事实所有者

### 2.1 落在哪里

不加新数据库表、监控服务、队列或业务运行协议。逻辑放在现有 `runtime_limits.py`（限额解析、归一化）与 `check_result_completion.py`（完成情况投影）附近；各运行器只补充自己掌握的事实。

|已有记录|增补方式|
|---|---|
|`skill_version_snapshot_json._runtime_limits`；工作流 `options_json._workflow_runtime_limits`；批量 marker / item frozen input|仍是预算真源。新增工作量推导依据和逐限额来源；开始执行后不被展示层改写|
|`general_runs.trace_json`|在现有 trace 信封增加一个小的 `runtime_limits` 终态摘要：冻结引用、`hits`、由既有完成字段推导的 `result_completion` 列表摘要。`agent_trace/workflow_trace` 保留原始步骤，不再各造一份独立计算结果|
|`agent_trace_json / workflow_trace_json`|运行器原始证据与异常局部 trace 继续保存；仅作为归一化输入。不要把整个 trace 复制到摘要|
|`material_coverage / completion / analysis_completion`|继续由对应报告/台账在封存前决定，记录未读、未提交、分母未知。归一化器不能改临床结论或重新判定引用|
|普通对话 `agent_host_runs` 的冻结合同、round/tool receipt；`chat_messages.tool_result_json` 终态回执|Python 宿主把同结构 `runtime_limits` 摘要投影到现有终态回执，随已有消息原子保存。Node 不再计算一份不同的预算|
|Source QA `chat_agent_turns.dispatch_context_json` 内已有问答 state / traces / budget，及终态 tool result|在已有 state 保存同结构摘要并在终态回执投影；不强制塞进 `general_runs`|
|作者结果 `author_result_json`，批量报告现有 `batch_reports` 状态|主执行和整理分别记阶段。作者整理失败信息归到父运行 trace 的 `runtime_limits`；批量报告补充生成阶段通过现有事件/父 trace 投影，保留 `batch_reports.failure_code` 原始错误|

这是一份限额事实结构在不同现有容器中的适配，不是用一个新“完成状态”取代所有运行时合同。根 trace 的列表摘要是可重建投影；详情投影与写入摘要必须调用同一套归一化规则。

### 2.2 字段定义

`runtime_limits` 原有 `S/C/T/O` 等字段不改含义；终态摘要增量字段如下。小版本使用 `visibility_version=1`，不另起一套业务 schema。

|字段|定义与约束|
|---|---|
|`frozen_ref`|现有运行/合同/marker 的定位，含 run/turn、版本或合同 hash；没有快照则为空并写明原因|
|`hits[]`|只记录实际发生的裁切、拒绝、耗尽或预留收尾触发；正常翻页、参数正好等于上限而没有尾部，不据此伪造命中|
|`hits[].code / raw_codes[]`|规范化代码及原始码；保留原码便于复核，不从中文错误字符串猜精确值|
|`limit_key / phase`|例如 `C`、`max_steps`、`document_extract.max_chars`；阶段取 `admission/prepare/read/retrieve/assess/submit/finalize/organize/queue`|
|`owner`|runtime、run/turn、node、item/child 的稳定定位；父聚合记录引用子命中，不能把子上限伪称父上限|
|`effective_value / unit`|实际比较时的上限；单位明确为 `tokens/chars/utf8_bytes/seconds/calls/objects/rows/units/files`，不可换用字节与字符；未知用 null|
|`used / attempted / reserved`|已用、下一次申请、预留收尾；可空。附 `measurement=actual/estimated/unknown`。尚未用满 C 但加上下轮与预留会越界，应如实说明“剩余额度不足以继续并收尾”|
|`source / origin / constraints[]`|`source` 为实际值的直接来源，`origin` 为冻结前来源；`constraints` 按已知值列出被取最小值的约束、字段定位和来源，不靠固定全局优先级猜|
|`enforced`|必须为 true 才计入执行限额命中；shadow、UI 等待上限另列诊断，不算运行停止|
|`effect`|`continued`（曾裁切但后来补全）、`incomplete`、`complete_before_stop`、`unknown`；最终根据覆盖/提交记录更新，不用“曾截断”永久污染完成状态|
|`unfinished[]`|结构化未完成范围，见下表；没有证据时不可写 `remaining=0`|
|`next_step`|`action`、中文说明、可用动作引用和 `available`；动作仅取现有 `continue/retry/rerun_narrower/open_original/manual_review`；无真实续跑能力就不显示“继续”按钮|
|`evidence_refs[]`|trace 步骤/节点/item/交付窗口的定位，不含材料正文、病人姓名或完整工具参数|
|`result_completion`|复用当前投影的 `complete/incomplete/coverage_unknown/processing`、counts、pending、manual；增加限额摘要的显示引用。不是第二套业务完成状态|

`unfinished[]` 每项包含 `kind`（`unread/unsubmitted/truncated/not_started/unorganized`）、`scope_ref`（已有文档/版本/对象/节点/字段定位）、`range`（页、unit、字符区间、表格行或 object/check pair）、`expected/delivered/submitted/remaining` 可空计数、`known`、`unknown_reason`。区间沿用原工具坐标；不得用“读取了 X 字”换算成“读到第 X 页”。

**来源枚举**：`platform_default`（含源码常量/平台公式）、`skill_declared`、`frozen`、`environment`、`model_registry`、`unknown`。例如 `source=frozen, origin=platform_default`；registry 的 O 再夹紧技能 max_tokens 时两条约束都保留。环境值只在实际解析点记录有效数值和配置键名，不保存环境文件、连接串或凭据。历史值无法确定时保留 unknown，不拿今天的默认值补写。

示例（字段值仅用于说明，不是实测）：

```json
{
  "visibility_version": 1,
  "frozen_ref": {"run_id": "example", "path": "_runtime_limits"},
  "hits": [{
    "code": "cumulative_input_cap", "raw_codes": ["cumulative_input_cap"],
    "limit_key": "C", "phase": "read", "owner": {"run_id": "example"},
    "effective_value": 600000, "unit": "tokens", "used": 545000,
    "attempted": 30000, "reserved": 60000, "measurement": "estimated",
    "source": "frozen", "origin": "platform_default", "enforced": true,
    "effect": "incomplete",
    "unfinished": [{"kind": "unread", "scope_ref": {"document_id": "doc-example"},
      "range": {"page_from": 25, "page_to": 30}, "known": true, "remaining": 6}],
    "next_step": {"action": "rerun_narrower", "available": true,
      "text": "请按未读的第25—30页缩小范围重新运行"},
    "evidence_refs": ["agent_trace.steps:tool_loop_finalize"]
  }]
}
```

### 2.3 规范化代码表

同一限额不按业务名称重复建码；用 `limit_key/phase/owner` 区分节点和阶段。

|规范化代码|当前原始码/现象映射|完成语义|
|---|---|---|
|`input_cap`|`input_cap`、`source_qa_input_capacity_exceeded`、普通对话 single input budget、`decision_batch_input_cap`|单次上下文容不下；不是累计成本|
|`cumulative_input_cap`|同名、父池 reserve 拒绝、启用了累计输入合同的宿主 input budget|区分对象份额与父池；普通对话未启用 C 时不能硬映射为 C|
|`output_cap`|`output_truncated/report_output_truncated/finalize_output_truncated`、provider `finish_reason=length`、`agent_review_output_truncated`|完整已验证批次保留；残缺 JSON/工具调用不作为提交|
|`max_steps`|同名、tool_call_batch_truncated|保存没执行的调用标识/数量，不能将尾部直接当不存在|
|`max_rounds`|同名、局部对话 model budget、section 固定轮数、report_round_limit|实际门禁属于 model attempts 时用下一行，不能混淆步骤、回合和传输重试|
|`model_attempt_cap`|同名、宿主 parent model attempts、Source QA call_limit|记录逻辑调用与传输尝试各自计数，不重复扣同一预留|
|`time_cap`|time_cap、report_deadline、明确的 parent_deadline、author_result_budget_exhausted|记录阶段与总/对象作用域；进入收尾的预留也要显示|
|`node_time_cap`|workflow_node_timeout、object_timeout|子节点/对象时间到，剩余对象不能被“父成功”覆盖|
|`queue_time_cap`|source_qa_queue_expired|尚未开始，不写成已阅读后超时|
|`execution_count_cap`|workflow_execution_limit_exceeded|图执行次数，不是模型调用次数|
|`read_window_cap`|分页 max_chars/max_bytes/max_units、文件窗口、网络正文上限、单节资料截短|后续完整补读则 effect=continued，不自动判任务不完整|
|`read_total_cap`|读取总字节/动作上限、source QA supplement_limit、search_limit_reached|记录仍需读但未交付范围；检索次数与阅读动作分别写 limit_key|
|`object_count_cap`|record_object_capacity_exceeded、document_section_object_limit、iteration items/文件数显式超额|保留完整请求/枚举数；未枚举尾部则范围未知|
|`submission_row_cap`|row_limit、10000 行资格裁剪、写入/草稿总大小拒绝|不能把只保存的前 N 行当覆盖分母|
|`tool_result_cap`|stdout/stderr、SQLite 行/字段/响应体上限|保留完整结果位置或不可续读原因；和模型单次输入区分|
|`result_projection_cap`|作者整理材料摘要、持久化 output 上限、导出单元格上限|主执行可以已完成；整理/显示未完成单独标注|
|`context_history_cap`|聊天/作者历史窗口、单条历史正文裁剪|历史省略不等于当前资料未读；影响当前指代/要求时为 unknown，不能宣称所有历史都已读取|
|`retrieval_window_cap`|候选数、parent context budget、provider recall、上下文 token 窗口|通常是检索范围说明；不把没召回的整个库都算“未检查项”|
|`retry_cap`|明确的恢复/纠正次数耗尽|必须有计数门禁证据；引用错误本身属于证据问题，不自动算限额|

旧预取 `prefetch_time_cap/prefetch_response_cap` 仅在读历史记录时兼容映射到 time/read_total，**不修其执行器**。`findings_complete`、重复调用防停滞、`item_submission_correction`、`decision_collection_stalled`、cancelled、provider_error、execution_interrupted 保留原分类；只有确实触发“计数上限”才附限额事实，不把所有停止码都归入限额。泛化 TimeoutError 和 worker 消耗未知保留阶段与未知值，不能反推 360/900 秒。

### 2.4 终态规则

1. 先记实际交付和已接受提交，再归一化，不用模型自述覆盖宿主缺口。报告内容的变化必须在 `common_result_exit_service.py:183` 的提交/封存前发生；封存后只增加 trace 或展示投影。当前 seal 的结果 hash 覆盖 `output/output_object`（`:41`），不能为加提示破坏已封存结果。
2. `check_result_completion.py:85` 已有“整表台账全部交齐后正常预算收尾”的例外，继续保留，且不能推广到增量阅读的病历。需人工判断是已交付的结论，未检查才是执行缺口。
3. 读取范围已全交付不代表已全提交；反过来，存在不相关资料的 continuation 也不必然使窄问题未完成。仅对冻结/明确请求的必需范围算缺口。
4. 无逐项清单的新病历技能，保留 `ledger_mode=not_applicable` 的自述范围语义；已证实截断/停止必须显示 incomplete，其他没有分母的情况不能凭空制造逐药分母，也不能标“全病历检查完毕”。
5. 父流程取实际执行分支的未完成范围并合并子项摘要；汇总文字不能抹掉子项缺口。父有输出且子项没交齐，父状态可仍 success，完成投影必须 incomplete。
6. failed/cancelled/异常早退同样生成摘要；发生在创建 run 前的容量预检，在现有错误响应附同结构，不为统计虚构运行。进程被强杀只能由现有恢复路径记录已知中断，不能伪称知道其精确耗尽值。
7. 用 `(owner, limit_key, code, phase, scope)` 去重；详情保留过程命中，统计区分“命中过但补全”“命中且未完成”“命中前已交齐”“无法确定”。
8. 独立批量报告在父运行终态之后生成，不能回写父执行状态或整块覆盖旧trace。用现有 `general_run_events` 追加阶段终态，按已确认的报告请求/快照定位做幂等投影；需要合入父摘要时用条件更新/锁避免覆盖并发续跑的摘要。报告耗尽与批量对象耗尽分别统计。

## 3. 展示与筛选

复用 `CheckCompletion` 和作者结果的 attention/技术详情区域，不给每条路径单独写一套警告组件。普通对话/资料问答在现有终态卡片中消费相同的中文投影。主提示由宿主生成，模型不能删除；正文不暴露 C/S、JSON、ledger 等实现词。

|场景|一句话示例|
|---|---|
|有可靠页段与数量|读到第24页时，本次剩余额度已不足以继续；第25—30页还没读，请按这6页重新运行。|
|只有字符定位|这个文件只读了前16000字，后面还有23800字未读，请分段处理。|
|表格增量提交中输出触顶|已保存18项结果，另外7项还没提交；请查看未完成项后重试。|
|分段已有继续入口且可重试|这3段还没整理完，已保存的结果仍在，可点“继续整理”。|
|对象数预检阻断|本次有351个对象，超过一次可处理的300个；尚未开始检查，请分批运行。（300为已批准的本次准入值）|
|全部交齐后限额收尾|各项结果已全部提交；最后整理文字时达到本次上限，不影响已保存的逐项结果。|
|只整理失败|检查结果已保存，但还没整理成你要求的样子，请先看原始结果。|
|未能确定尾部数量|部分资料还没读完，剩余数量暂时无法确定；请按列出的文件和章节补查。|
|检索窗口正常选取|本次依据来自已返回的资料片段，未逐篇读完整个资料库。（只在任务要求全量时升级为缺口）|
|队列等待超限|后台等待时间过长，这次还没有开始读取资料，请稍后重试。|

默认一条摘要；多个独立缺口显示“还有 N 处未完成”，可展开范围。技术详情折叠显示实际限额/单位、used/attempted/reserved、直接来源/原始来源、冻结引用和原始码；列表只投影代码、计数与安全文案，不加载/泄露正文。无法证明存在的“继续”按钮不显示；已有继续接口还须遵守身份、冻结源版本、重试次数和消费未知的约束。

列表新增与外层执行状态并列的完成筛选：`全部 / 已完成 / 未完成 / 覆盖范围待核对`；快捷选项“成功但未完成”严格等于 `status=success AND result_completion.state=incomplete`。另可按规范化代码筛选。整理失败另提供阶段维度，不能把执行已完成偷换成未检查。

**必须在分页前筛选并正确计 total**。当前 `skill_run_router_service.py:643` 先 count、`:652` 后 LIMIT，`:660` 才补当前页完成投影；不能只在前端过滤一页。新摘要允许 SQL 只取小投影。历史记录依据已保存 report 的现有规则作只读兼容投影，复杂/缺证据的留 unknown；历史兼容 SQL 与 Python 投影必须用同一 fixture 验证，禁止通过整页读取巨型 trace 来猜总数。

统计改为 `run/turn 归属 + 路径 + phase + code + effect`，报告去重运行数与未完成数，保留外层失败数。父与子分别展示且提供“根任务口径”，不能把二者相加当用户操作次数。同一运行多个原因也不能相加当运行总数。聊天 turn 和技能 run 保留各自来源与编号，不虚构共同表。现有审计函数提供按时间窗的只读统计，不引入定时监控设施。

## 4. 各路径接入点（当前代码已亲自核对）

表内 `S/` = `backend/app/services/`，`F/` = `frontend/src/`，`API/` = `backend/app/api/v1/`。行号均对应上述 HEAD。

|路径|生产/读取事实的位置|终态、展示接入与最小改动|
|---|---|---|
|技能工具运行时|`S/deep_agent_tool_runtime_service.py:4002` 创建预算、`:5005` 步数门禁、`:5027` 预算异常、`:5739` 工具批次裁剪、`:6305` 轮数收尾、`:6341` 仅提交收尾|在门禁点记有效值与未执行范围；`:7062` 最终 trace、`:7144` 完成投影、`:7147` submit_result，连同异常 partial_trace/取消早退送到共同持久化出口|
|病历技能，新目录按需读|`S/tool_runtime/bound_document_input.py:89` delivery、`:169` 目录分页、`:180` 按对象重新 apply/freeze；`S/tool_runtime/document_delivery.py:96` returned、`:108` actual-send、`:164` 历史压缩；`S/tool_runtime/bound_record_reader.py:243` continuation|复用 registry 的送达区间；`S/material_blocks/skill_input.py:1532` 停止原因、`:1634` analysis_completion，`bound_document_input.py:499` finish；可读、已返回、实际送达分开，补未读目录/窗口，不修旧预取协议|
|病历按对象|`S/record_per_object_fanout.py:372` 总数上限、`:396` 冻结子输入、`:533` dispatch、`:537` 未完成对象|`:330` completion、`:351` 父结果、`:566` 子对象 trace 聚合；完整 object_ids 分母不能按批次缩小|
|表格逐项、新 check_items|`S/structured_table_result_service.py:93` 截断 JSON 整行恢复；`S/deep_agent_tool_runtime_service.py:5163` length 后退出；`S/check_items_contract.py:886` 补缺合同|复用增量 append 和保存的 pair；`S/user_table_review.py:201` marker、`:216` 预算、`:249` 父池；`S/check_result_completion.py:338` 每行投影；保留一条坏引用降人工的既有机制|
|流程普通逐项/节点|`S/general_workflow_v2_executors.py:447` document_extract、`:1051` 检索聚合裁剪、`:1108` LLM、`:1908` 子技能状态、`:2140` iteration；`S/general_workflow_v2_runtime.py:332` 父时间、`:540` 执行次数、`:1033` 节点时限|`runtime.py:399` checkpoint trace、`:1179` 逐项输出、`:1575` 正常出口及异常/cancel 出口，聚合下游使用的截短输入与缺子项；非检查类流程也得到 result_completion|
|病历批量/表格批量|`S/batch_check_service.py:53` 子等待预算、`:74` 批量时间推导、`:509` 子完成投影、`:631` 子报告读取、`:655` counts；`S/user_table_review.py:225` 全部冻结输入、`:240` 未完成续跑预算|统一子行完成情况与父 counts；复用 workflow_item_dispatch / iteration_store；只续未完成对象，不自动重跑已成功或消费未知子运行|
|文档分段|`S/document_section_organize.py:125` 50 段门禁、`:139` 补边界政策、`:637` 完成判定、`:721` finish_section；工具 runtime `:4555/:4884` 4 轮限制|先在段内用冻结预算增量提交；段间仍由工作流调度；`:898` 已有 continue_sections 只重试可重试段，并不保证段内断点增量续写|
|流程/批量汇总|流程 `S/general_workflow_v2_executors.py:2288` output、runtime `:1630` LLM adapter；独立汇总 `S/batch_report_service.py:138` generate、`:155` 30轮/900秒、`:319` decision解释4096输出|LLM adapter `:1677` 当前只保留文字，须在丢弃响应信封前观察 finish_reason/实际 max_tokens；批量报告 `:55` view、`:270/:277` 成败写入与现有 failure_code/父运行事件接摘要，汇总必须保留未完成对象数；不能继续只落通用generation_failed而丢掉精确原因|
|普通对话（Node + Python）|`S/agent_runtime_phase6_host_service.py:52` 父合同（C不启用）、`:317` 工具预留、`:714` 开轮、`:752` 取父/局部限额、`:790` 字节门禁；`API/chat.py:1239` 附件片段|`S/agent_runtime_chat_adapter.py:1041` project_terminal_turn 终态投影、`:1168` 终态 JSON、`:1209` turn终态；基于宿主 round/tool receipts 记码；`F/components/chat/ChatView.tsx:3244` 终态 answer_display 接同一提示|
|资料问答/检索|`S/source_qa_service.py:1062` ReadingBudget、`:1132` 输入门禁、`:1146` 输出4096、`:1233` 调用次数；`S/document_source_reading_service.py:698` 裁剪/读取状态；`S/document_retrieval_gateway.py:3313` limitations|`source_qa_service.py:948` finish、`:988` result、`:1005` display；`S/source_qa_contract.py:429` host_gaps、`:466` 公开投影；`F/components/chat/SourceQaSources.tsx:53` 状态、`:86` 技术详情。不让模型 completeness 覆盖 host_gaps|
|作者结果整理|`S/general_task_service.py:1671` organizer、`:1684` 输出8000、`:1691` 300秒/父deadline、`:1699` 开调用最低余量；`S/author_result_service.py:494` 两次、`:100/:129` 整理材料摘要|在整理调用前后记录时间/输入/输出/次数命中，`:511` not_organized 保留；不重新执行技能，不篡改主报告，整理完成与主执行完整性分列|
|共同持久化|`S/general_task_service.py:2378` submit、`:2384` 作者结果、`:2415` trace、`:2582` 正常终态、`:2663` 异常；worker对应 `:6143/:6160/:6208/:6282`|在成功/失败/取消的同一条件终态写入前生成摘要；`S/trace_view_service.py:12` 扩展现有信封。终态仲裁/取消优先级不变|
|详情/作者结果/批量行|`S/skill_run_router_service.py:1047` 投影；`S/skill_result_view_service.py:19` completion_view、`:277` 批量行、`:534` counts；`F/components/skill-run/RunResultRenderer.tsx:67`、`F/components/result-view/AuthorResult.tsx:145`、`F/components/skill-run/BatchCheckSummary.tsx:78`|复用 CheckCompletion/attention，作者有 shape、无 shape、原始结果回退都可见；`F/components/result-view/BatchResultTable.tsx` 的行视图同步消费同一投影|
|列表/统计|`API/skill_runs.py:170` query 参数；`S/skill_run_router_service.py:621` 列表、`:660` 当前页 completion；`F/components/skill-run/SkillRunsBoardPage.tsx:193/:452`；`S/execution_budget_audit_service.py:309/:338`|新增完成/限额筛选并在 SQL 分页前生效；审计从 failed + 文本匹配改读同一规范化摘要与历史只读兼容层；不能只补 UI badge|

### 接入的实际边界

- 普通对话、Source QA 与 `general_runs` 是不同持久化生命周期，不能只改 `submit_result` 就宣布覆盖所有路径。
- `for_saved_run` 当前只识别检查合同（`check_result_completion.py:57`），无 shape 普通文本/流程也须接摘要；decision 分支在 `skill_result_view_service.py:22` 提前返回，也要保留限额提示，但不改 decision 计算规则。
- `general_task_service.py:244` 的 32000 字持久化裁剪，对带 result_submission 或 patient_record_report_active 的新结果已绕过。不要把它谎报成所有新技能都会裁；异常未封存/其他仍经过该分支的路径需记录裁切，见第 7 节。
- batch_report 的 GET 有恢复写入（`batch_report_service.py:70`），本轮没有调用；真实验收不能把这个 GET 当成纯只读 PG 诊断。

## 5. B：本批只接命中可见

不改累计输入公式、不移除 108 万顶、不改父池分配或公平份额。`cumulative_input_cap / input_cap` 走 A，记录实际有效值、来源、已用量及未完成范围。原工作量预算设计完整保留在第 10.1 节 Later，须凭新数据另行决定。

## 6. C：四项明确处理

|项|已核对的根因|建议处理方式与 Now 验收|
|---|---|---|
|流程文件16000字|`general_workflow_v2_executors.py:531/:550/:556/:563` 四条来源分支；degraded helper `document_table_page_safety_service.py:482` 同样切片|**Now：仅可见+未完成**。当前节点输出只有单个 text，不能附 continuation 就声称下游自动读完；保留 original/delivered 范围、所有来源统一记 read_window_cap。已解析 canonical 文档可复用 `read_skill_kb_section` 或 grounded_structure_extract 的已有分单元执行；自动改变图的输出形状/调度不是本轮最短修复。Later 再在明确需要全篇的流程接原有按单元处理，不能重新拼出无限 text|
|长表格输出触顶退出|`deep_agent_tool_runtime_service.py:5163` 记录 length 后 break；未进入既有仅提交收尾|**Now：增量提交**。保存且验证完整批次，剩余 pair 从冻结台账取；在现有预算内仅开放 append_table_rows 继续/纠正，完成时用 can_finish_items。无台账的普通表格只恢复完整行并标未提交范围未知；不得从残缺半行或模型“complete”猜完。若没有可验证进度，有限纠正后停止并走 A。复用现有 submit-only，不无限续写工具参数|
|单份病历50对象|`record_per_object_fanout.py:372` 在调度前抛错；`:533` 已有可控并发调度器|**已批准 Now：分波**。每波50、并发仍3、总准入300；完整 object_ids 分母、已有 item store、每项额度、父池与取消语义不变。51—300分波，>300明确阻断并列出全部未启动对象。300是本次明确批准的新容量政策。|
|文档分段固定4轮|runtime `:4515` 提示写死4次、`:4555` max_attempts5、`:4884` range4、`:6305` 无条件轮数停止；`:6319` 普通收尾排除section|**Now：复用预算+增量提交**。同一段主范围已完整预取（`:4510`），按冻结工作量和实际已接受行/已覆盖范围驱动后续提交，仍受 S/C/T/有限 attempts；外层range、预算和提示同步退掉4轮假设。不以“又调用一次”算进度，不固定再加4轮。无进度走已有重复/纠正门禁，预算不足保存已交批次和 gap_units；段间复用现有工作流调度，跨运行继续复用 continue_sections，不新增通用断点系统|

“继续”有两层：本次运行内增量提交可复用 accumulator；已停止后的 continue_sections 会重试未完成段，当前不证明能从该段已交行号接着写。若要跨运行精确续接一段的 accumulator，属于 Later，需要独立身份/去重验收，不能在本方案中暗称已具备。

## 7. 额外同类扫描清单

扫描了 `backend/app/services`、`backend/app/api/v1`、`backend/app/retrieval`、`backend/app/parsing`、`backend/app/llm`、`agent-runtime/src` 和 `frontend/src` 的代码文本；未扫描配置/秘密数据文件。第一轮切片/SQL LIMIT/.slice 词法扫描有 **1316处候选、393个文件**，另补查单数字切片、响应 length、分页和隐式限制。候选数不是缺陷数；下表按模型/用户交付口合并同机制，列明实际看过上下文后的分类。不把静态扫描说成真实运行证据，也不声称字符串扫描能证明没有动态遗漏。

### 7.1 可续读（Now：接命中摘要；已有续读补全则不算最终未完成）

|位置|实际情况与处理|
|---|---|
|`S/tool_runtime/read_skill_kb_section_tool.py:173/:343`；`S/tool_runtime/bound_record_reader.py:243`|章节/目录分页、字符窗口与 continuation；保留原页/偏移，终态用实际送达范围扣除已补读范围|
|`S/patient_record_tools.py:101/:294`；`S/patient_record_slim_tools.py:137`|工具分页和搜索预览；可按原文定位补读。snippet 不算全单元覆盖|
|`S/deep_agent_tool_runtime_service.py:3187`；`S/sandbox_backend_adapter.py:463/:791`|read_file 支持 offset，当前返回内容/offset/max_chars但没有可靠的总长/has_more；补 EOF/下一偏移元数据，不能把正好12000字当确定截断或确定全文|
|`S/document_source_reading_service.py:527/:942/:2036`、`:698/:1049`|query/find/browse 窗口；已返回 omitted、text_budget_exhausted、truncated/next 导航。A只投影确实必需但没读的单位；find预览不能授权为证据|
|`S/decision_fact_collection.py:317`|按 request_room 缩正文/列表并撤销 continuation，已有“其余未读、按原定位重读”提示；续读必须缩小原定位，不能沿被撤销 cursor 跳过尾部，A补准确的未送达范围|
|`S/tool_runtime/bound_document_input.py:264/:288/:327`|初始对象片段占输入比例，有按需补读通知；只预取一部分是正常行为，最终未补到必需片段时才判未完成|
|`S/tool_runtime/kb_delivery.py:11`；`S/tool_runtime/general_skill_payload.py:11/:38`|检索片段有 original_chars/truncated；章节模型投影是无损分组且检查剩余请求容量，不是静默将全部材料砍到32000。保持引用边界并接A|
|`S/tool_runtime/reference_data_tools.py:192/:204`|数据包正文每节4000带truncated，但截断后的同一节当前没有偏移续读；一次请求>10节直接裁列表。**章节列表可分批**；正文先标未完成，不能声称同工具已可读尾部。Later可复用现有章节窗口机制做数据包定位读取，不能仅重复同请求|
|`API/chat.py:1239/:1243`|附件每份8000、总16000文字带截断标记；源文件仍在。将完整文件标识保留供已有读取工具使用，当前任务要求全文而未补读时才标缺口；不要只在 content 字符串追加提示|
|`S/sandbox_backend_adapter.py:368/:703`；`S/deep_agent_tool_runtime_service.py:3384`|适配器stdout16000，宿主可 offload 全文并读文件。但宿主 `:3393` 又裁成4000，`stdout_truncated` 只检查>16000，**4001—16000会丢尾且标false**。Now按真实交付阈值 offload/标记；stderr `:3394` 的2000裁剪也补声明，无完整落盘则标尾部不可续读|
|`S/tool_runtime/assets/tool_runtime_helper.py:188/:247`|SQLite fetchmany(max_rows+1)、字段和响应总长均有truncated。行可用同一只读查询的稳定排序/keyset继续；字段需明确列/长度读取。A区分行、字段、响应裁剪，不把查询LIMIT当全表分母|

### 7.2 可分批（Now：保留分母；重用调度/提交，不新增运行器）

|位置|实际情况与处理|
|---|---|
|`S/structured_table_result_service.py:112/:118`|10000行资格裁剪已有row_limit；补未提交行范围进入A。分批提交仍遵守当前结果总容量，不承诺append可绕过总行上限|
|`S/general_workflow_v2_executors.py:473/:2151`；`S/general_workflow_v2_registry.py:108`|最多50文件、普通iteration50、执行次数500有显式拒绝。按现有专门批量/分组调用处理；本轮不自动改变用户流程图或全局放大节点限制|
|`S/document_section_organize.py:125`|段数>50无法合并时明确报错，非静默前50；可以分文档范围重新运行，先补A的未启动段范围，不顺便扩容全部流程iteration|
|`S/tool_runtime/reference_data_tools.py:204`；`S/label_qa_source_service.py:83/:197/:213`|说明书工具章节数、问答识别最多3目标/每目标2节/总6000字符。保留截掉的目标/章节计数，工具可分次查章节；Source QA本轮没有自动批量多个问答，先明确未覆盖并建议拆问，不编写药物特例调度|
|`S/deep_agent_tool_runtime_service.py:5739`|同一模型响应的工具调用超过剩余次数，只保留前部，已有trace/warning；记录未执行的tool_call_id/数量和作用域，不能从原消息删除后就遗忘。阶段2只补A，不改工具权限/无限执行|
|`S/authoring_assist_service.py:412/:433/:454/:461`|结果样式建议裁30选项、结论12选项、20字段/节。应在确认前预览明确“有要求尚未纳入”，不能静默应用部分。**Later**：这是创建阶段的样式准入，超出本次作者结果整理；先列风险，不改创建/确认协议或自动拆多个样式|

### 7.3 暂时仅标未完成/范围未知（Now 接 A，能力扩展 Later）

|位置|实际情况与最小处理|
|---|---|
|`S/general_workflow_v2_executors.py:1051`|检索内容join后60000裁剪；hits单独还在，但下游取text时确实少了尾部。记录text和hits实际消费差异；不能把可查的hits当已交给下游。明确原文/引用窗口，暂不改图输出协议|
|`S/document_table_page_safety_service.py:480/:482`；`S/ingest_service.py:194`|degraded安全文本再裁字符无裁切元数据；通用inline提取有文字截断标记。接到实际caller的delivery元数据，保留安全排除页和容量省略两种不同缺口，不放宽表格/图像安全门禁|
|`S/author_result_service.py:100/:129/:150/:155/:209`|整理模型只见600字依据/1500字对象前缀，尚无逐前缀省略元数据。主结论全记录仍在；标整理材料有省略及原结果入口，不能称引用整段都送达；不重做主检查。仅引用卡预览缩短且完整原文可打开时可归无害展示，不误降主执行|
|`S/author_result_service.py:494/:509`；`S/general_task_service.py:1699`|整理2次、8000输出、300秒，纠错历史只带2000字符；当前not_organized有兜底，但没保留精确限额。补organize阶段码/未整理字段；没有可靠字段分母就标整体整理未完成|
|`S/general_workflow_v2_runtime.py:1677`|LLM响应取content后丢finish_reason；汇总/普通text即使length也可能是貌似正常字符串。Now在适配器保留终止元数据再投影A，不能只靠JSON解析失败发现截断；返回类型变化须补当前mock/caller兼容|
|`S/batch_report_service.py:211/:319`|汇总沙箱再次裁stdout/stderr；单次解释4096未显式观察length。沿用stdout落盘和A组织阶段记录；报告生成失败和批量核查未完成分开，不修改已核查结论|
|`S/source_qa_service.py:53/:59`；`S/patient_record_sourceqa_reading.py:41`|只送最后4条历史、每条2000字符。记历史省略元数据；不把历史assistant当事实依据。当前问题依赖被省掉的历史时不得声称已理解全部要求，提示重新写明；不新增长期记忆|
|`S/source_qa_service.py:792/:803/:807`|补检结果popitem、模型reading_scope/feedback省略；已有trace但公开结果不一定指出哪些未送模型。A投影model-visible缺口与必需范围，不改变来源准入或偷偷再次授予被省掉的证据|
|`S/document_dual_layer_rag_service.py:1488/:1495/:1502/:1537`|Answerability模型只见有限候选及各段前缀，当前meta记录visible_candidate_count，不能因此认定各段尾部也可见。Now投影检索/判断窗口与省略范围；候选裁剪本身不自动判任务失败，但不能将前缀判断包装成整节覆盖。检索/Rescue/准入算法不在本轮改动|
|`API/chat.py:1152/:1164`；`API/chat.py:1696/:1711`|附件数量/历史文件引用有列表截取。部分是旧helper；新入口需核对当前附件校验/全文件列表，只有确实省略请求目标才记未开始范围。已被入口拒绝的超数量不算静默；旧helper专属执行不修|
|`S/general_task_service.py:249`|32000字持久化裁剪已对封存新结果绕过。若未封存异常路径仍经过它，必须记录保存丢失；不加旧路径恢复能力。正常新技能用负例验证不会误报该上限|
|`S/chat_content_work_context_service.py:70/:206/:369`|历史引用最多100、产物候选有complete标记、current evidence超过最大直接不提供。只记当前上下文候选省略/未知；不把候选列表当已读取材料，不自动引入更多历史/产物|
|`S/patient_record_result_contract.py:702`；`S/structured_table_result_service.py:304`|一致性复核最多6引用、每段1200；主报告保留完整依据。若只用于抽样复核需明确复核范围；不要把复核“通过”升级成原始依据全量核查。接assess阶段范围提示，不扩展复核预算|
|`S/patient_record_structure.py:152/:178/:326`|分类/边界模型用前若干unit、长unit头尾并有中部省略文字；是结构识别采样，不是技能全文交付。Now承接已有结构partial/未知到材料覆盖；改变结构识别算法 Later，不能因本次可见性修改事实抽取方向|
|`S/authoring_form_describe_service.py:186`；`S/general_authoring_session_service.py:1211/:1232/:2439`|创建助手名称缩短、历史选取、会话轮数。历史选择保留最早需求并有省略标记，放不下则拒绝（`:1241`）；不是静默放弃要求。名称是显示边界；创建会话补充统一诊断归Later，本次不改其合同|

### 7.4 无害可不管/已有正确边界（不扩实现）

|位置/机制|不按漏项修的原因|
|---|---|
|`S/general_workflow_v2_executors.py:340/:353/:494/:1082/:1239/:2020`；`S/general_workflow_v2_runtime.py:1194`|trace文字400、预览hits10/items20，真实RuntimeValue/逐项输出另存。只截诊断预览，不证明模型只读400字；完整性摘要本身不能复用这20条当分母|
|`S/general_workflow_v2_runtime.py:883`|恢复输出32KiB放不下会返回不可复用，不截断checkpoint冒充可续跑；保留现状|
|`S/general_workflow_v2_executors.py:1504`|用户明确配置的list_operator offset/limit是目标范围选择，input_count/output_count已记录；不自动推翻为必须处理被过滤的全部输入|
|`S/tool_runtime/skill_rules_tool.py:35`|4000字符节按段切成多个可选章节，长规则返回目录；无尾部丢失，不需要放大单节|
|`S/patient_record_search.py:67`|HTML table_rows 的前500行当前不在上述现行物理读取路径上：`patient_record_tools.py:152` 直接解析全部HTML行，search的table_text `:79`也全部解析。不能据孤立函数推断新技能丢第501行；保留caller核对，不改死/非当前交付helper|
|`S/tool_runtime/search_skill_kb_tool.py:332/:403/:412`|query200字符是audit/display缩短，不是这些位置把真实检索query裁200；不误修|
|`S/tool_runtime/search_skill_kb_tool.py:601/:714`；`S/document_retrieval_gateway.py:2031/:2102/:2886/:3313`；`backend/app/retrieval/pg_fts.py` 的召回LIMIT|检索rank窗口、parent上下文窗口有meta/limitations。按窄问答语义不是全库处理分母；A记录范围/降级，不无差别增top_k。只有全篇要求被窗口截住才算未完成|
|`S/kb_fast_answer_service.py:1018`|Fast Answer候选的有限搜索窗口，不是全篇任务。保留读取路径和证据权限，不借机重写检索；与上表Answerability正文前缀的实际省略分开|
|`S/skill_result_view_service.py:547/:576`；`S/document_parsed_content_service.py:423/:640`|用户列表分页有total/offset、引用卡预览可开原文。不是运行范围减少；当前只要保证A文案不被同类短标签吞掉|
|`S/file_preview_service.py:184/:205`；`S/chat_artifact_service.py:439`；`S/chat_inline_artifact_service.py:540`|标明示例行/摘要/截断的预览，源文件保留。用来发现任务不是承诺读全文，不增全量预取；原始提取器未显式标记长度时按7.3接交付元数据|
|`S/batch_export_presentation.py:33/:152`；`S/batch_check_export_service.py:69`；`S/user_table_review_export_service.py:150`|Excel32767限制已提示运行详情；长引用有分片/附表。导出可有损但原结果保留，不改Excel格式容量，A仅在导出视图说明|
|`S/patient_record_pages.py:351`；`S/document_distillation_pipeline.py:346`；`S/document_section_service.py:1023`|循环分片遍历全部输入，不是仅取首片。蒸馏/OCR明确超容量报错的门禁按A承接现有错误，不开启新的入库/OCR改造|
|`agent-runtime/src/runtime/agent-runtime.ts:512/:934`；`agent-runtime/src/postgres/storage.ts:1064`|持久事件分页与1000条内存回放窗口，PG另有完整事件；不是1000条后丢运行内容|
|`agent-runtime/src/providers/yxdp-python-gateway.ts:372`；`agent-runtime/src/runtime/json-review.ts:71`|SSE缓冲切分、代码围栏/JSON协议处理，不是语义正文容量截断|
|`backend/app/llm/chat_tools.py:448`；`S/tool_runtime/orchestration_tools.py:886/:1320`|能力发现候选有上限、旧chat helper与当前宿主不同；不是已选技能的执行分母。只投影当前真实调用的发现限制，不修旧普通对话fallback|
|`S/skill_service.py:900/:1174`、`S/check_result_completion.py:35`、错误/标题/文件名/哈希切片、各处LIMIT 1|摘要、标签、标识符、选当前版本、存在性检查与安全错误展示；不承担全量材料/结论交付。不能把所有LIMIT或[:N]都当缺陷|

**扫描后的实现纪律**：只有表中确认影响交付的 Now 位置改生产逻辑；明确只能可见的条目只加范围事实，不趁机造新工具。若阶段2发现此前未列的实际交付裁切，使用同一结构补入清单；若要增加自动续读/调度能力，先说明该条为何不能仅标未完成并取得范围确认。

## 8. 退场项（同批覆盖所有入口后才退）

|退场项|替代及历史边界|
|---|---|
|单病历4×正文、108万顶及 `C_source=record_text_formula`|**本批不退场**；仅记录命中事实。替代设计为 Later，未获准修改|
|section的提示“最多4次”、外层range4、max_attempts5三处不一致约束|同一冻结预算+真实提交进度；三处一起替换，不能只删一层|
|原50对象“整份容量”判定|已批准改为每波50、并发3、总准入300；完整分母不变，超额列出全部未启动对象|
|新记录中重复的泛化“本次未能形成完整结果”、缺少output_truncated专用原因等|由统一码→大白话渲染器生成；历史 stop_label 保留为只读fallback，不修旧执行器|
|UI靠中文warning字符串推断限额、多个结果组件各自拼次数/截断文字|改读同一摘要；warning中非限额的证据/数据缺失提示继续由原所有者负责，不清空全部warnings|
|统计仅 `failed + error_text含exceeded max_steps`|改为规范化hit与completion联合统计；保留外层failed计数和原始数据，旧指标若还展示须注明“旧失败口径”，本批切换后停止作为唯一限额统计|
|当前页补completion后再在前端筛“成功但未完成”的潜在实现|由后端分页前筛选与正确total替代，不保留两套筛选含义|
|新生产者重复写入含义相同的限额别名|新记录只产规范码+raw_codes；旧 `stop_reason/completion/material_coverage/analysis_completion` 是被复用的业务事实，**不是要删除的旧字段**。只停止重复推导，不破坏现有报告/封存|

统一展示上线前，必须逐一验证作者shape、无shape、病历、表格、文档、批量、普通对话、Source QA、decision结果的入口。未覆盖的入口保留原提示并列出阻塞，不能提前宣称已被取代。

## 9. 验证与本机真实验收（计划，均未执行）

### 9.1 先测什么

|验证层|最少有意义的反例与判断|
|---|---|
|结构/归一化单测|同一hit重复出现只计一次；frozen与origin分离、环境/registry夹紧来源、值未知、字符/字节、预留触发尚未用满、影子不计；新增trace不改封存字节；生成中取消仍由取消赢|
|完成情况单测|success+未读/未提交；完整表格预算收尾；病历已读但未交齐；需人工已交付不计未检查；无台账facts关闭且expected=[]不算全查完；普通文本/decision/无shape也有提示；历史缺证据留unknown|
|B 本批边界|现有正文公式、108万顶、父池/份额不变；累计/单次输入命中的有效值、来源、已用量、预留与缺口可见；工作量公式与异质池测试随 Later B 实施|
|文件/截断|16001字以及尾部唯一标记；KB/inline/local/degraded四来源；检索聚合60001字；read_file正好窗口/多1字；stdout4001/16001、stderr2001；SQLite101行/长字段；不要以“看到截断标志”代替验证缺口范围|
|增量/分波|长表格length出现在残缺JSON与完整批次两种位置；已交行不重复；引用失败仅该项人工；第5次section仍有新行能继续、无进度停止；51对象跨两波；容量政策批准时300/301边界、父取消/超时完整列出未启动对象|
|流程/对话|LLM plain text finish_reason=length；失败iteration后仍出汇总；父成功子未完成；Source QA读到了但没送模型、队列未启动、阅读/输出/调用分别耗尽；普通对话父48与局部合同不同、未启用C不能误报C|
|API/统计|>1页且目标记录在第2页；分页前筛选、total正确、权限隔离、父子去重；列表/详情/批量/统计同fixture结论；新摘要与历史fallback相同反例保持一致|
|前端DOM|AuthorResult、RunResultRenderer、BatchResultTable、BatchCheckSummary、Chat终态卡、SourceQaSources；首屏一句话、技术折叠、无原始敏感参数、只在存在真实续跑能力时显示继续|

优先扩展现有测试：`test_runtime_limits_derived.py`、`test_skill_tool_loop_budget.py`、`test_check_result_completion.py`、`test_execution_budget_audit_service.py`、`test_record_per_object_fanout.py`、`test_general_workflow_v2_runtime.py`、`test_source_qa_contract.py`，以及现有 AuthorResult/BatchResultTable/BatchCheckSummary DOM 测试。按所改模块选择，避免全仓重复大跑；涉及PG的测试必须使用现有 test_env 隔离数据库，绝不对业务库建表/删数据。

测试启动从仓库根使用模块导入，继承 `tests.support.test_env`；`backend/app/core/config.py:627` 已明确在测试模式跳过环境文件。不得直接运行会绕过隔离的单文件，测试运行器本身也必须先核对不会读取被禁止的配置/凭据。阶段2可使用以下现有测试命令（仅计划，不是本轮已通过）：

```bash
YXDP2_TEST_MODE=1 PYTHONPYCACHEPREFIX=/tmp/limitvis-pycache backend/.venv/bin/python -m unittest backend.tests.unit.test_runtime_limits_derived backend.tests.unit.test_skill_tool_loop_budget backend.tests.unit.test_check_result_completion backend.tests.unit.test_execution_budget_audit_service -v
```

前端从 frontend 目录用已有 node/tsx 测试方式执行选中的 DOM 文件；阶段2先核对新增fixture与依赖，不安装新服务。无需为文档变更跑生产构建。

### 9.2 本机真实验收

1. 只在本机现有测试/试跑入口，用合成文档、合成病历、长表格验证，保持facts关闭。至少一例按现行流程新建的 `ledger_mode=not_applicable` 技能；不重新维护被排除的旧技能。
2. 先用受控低测试预算稳定触发每种A码，核对真实有效值；再以正常冻结预算跑关键边界。两者证明不同事实，低预算触发成功不能代替正常预算下的完成验收；B公式本批不改。
3. 针对原88条类型的正文预算反例，仅取经允许的脱敏/合成等价工作量，先选短正文多任务、目录碎片多、依据多这3类；再测长表格、51对象、>4次段提交。**不是重跑88条，也不是大规模模型评测。** 每项保留run id/冻结数值/送达范围/提交缺口/结果页证据。
4. 完成后刷新页面、从列表进入详情、展开批量行、查看原始结果；验证摘要不依赖内存流状态。对聊天同时核对终态回执与可见文本，不能以HTTP200/CompletionReceipt/有token代替答案和覆盖验收。
5. 用权限允许的本机只读PG查询复核冻结与终态字段。先 `information_schema.columns` 核对字段；仅取代码/数值/数量/编号，禁止导出原文或整个trace。旧报告的统计不作为新实现验收结果。
6. 使用现有受治理且非禁用模型；本方案不选模型、不改路由。真实试跑脚本交用户在沙箱外执行，须走现行创建流程、合成材料、facts关闭和非禁用模型；本任务不重启服务、不操作远程。

本轮无需查PG或跑测试才能完成方案，因此没有需要用户现在在沙箱外执行的命令。后续若确需只读核对，可以用现有本机认证方式（不把密码放命令行）执行下列字段探测；不要在分享输出时附连接串/凭据：

```bash
psql -X -h 127.0.0.1 -p 5432 -U postgres -d pharmacy_review <<'SQL'
BEGIN READ ONLY;
SET LOCAL statement_timeout = '15s';
SELECT table_name, column_name, data_type
FROM information_schema.columns
WHERE table_schema='public'
  AND table_name IN ('general_runs','chat_agent_turns','agent_host_runs','agent_host_rounds','batch_reports')
  AND column_name IN ('run_id','turn_id','runtime_run_id','status','state','error_code',
      'trace_json','agent_trace_json','workflow_trace_json','skill_version_snapshot_json',
      'output_object_json','options_json','dispatch_context_json','frozen_json','failure_code')
ORDER BY table_name,ordinal_position;
ROLLBACK;
SQL
```

这条只查字段，不连接远程、不调用应用、不读任何环境文件。具体运行数据查询应在字段结果核对后按真实列名补齐；不能提前编一条假设所有路径都在general_runs里的统计SQL。

## 10. Now / Later / Not needed 与非目标

|级别|工作|为什么现在需要 / 延后的结果|
|---|---|---|
|Now A|统一限额事实、各路径终态接入、同一完成投影、首屏文案、分页前筛选、只读统计|解决当前已证实的漏报；只改工具runtime不能覆盖聊天/QA/整理。上述跨路径接线已是本次明确范围，不扩展运行协议|
|Later B|第10.1节工作量预算、108万顶与正文公式替代、父池/份额修改|本批不改成本政策；先通过A积累实际命中与缺口数据|
|Now C|长表格增量提交、section按预算和进度提交；文件16000与其余截断先有明确缺口|关闭本次明确的静默交付和固定轮数问题；现成的增量提交不需要新运行器|
|Now C3（已批准）|每波50、并发3、总准入300|完整 object_ids 分母不变；超过300明确阻断并列出全部未启动对象|
|Now 扫描同类|第7节真实交付口补has_more/范围、stdout4000标志错误、workflow length信封丢失、整理/Source QA省略投影|各自防止已核对的具体省略继续被当完整；不增加业务规则，不自动批量穷举整个知识库|
|Later|流程document_extract自动分单元流转、数据包长章节续读、跨运行段内精确续接、更多异质预算标定|需要改变数据流/定位或恢复合同；Now仍如实报未完成，暂不承诺一键自动补齐|
|Later|基于日统计的校准、索引优化、OCR/结构识别采样策略、定时worker与内层时间一致性|当前缺少本范围内独立阻塞证据；先有统一记录，后按真实命中率决定，不能提前造监控设施|
|Not needed|旧逐药8次、旧10/12步、检查器30拆条、旧45秒/128预取的执行修复|用户已定旧技能重建；只读历史兼容展示不等于继续维护旧运行器|
|Not needed|全平台去硬顶、默认轮数全部拉高、全局启用C/换模型、启用facts、技能特例、历史运行回填或全量重跑|没有必要性证据；改变成本/证据/平台方向且超出范围|
|Not needed|新服务/队列/额度表、跨机器部署、普通对话回退旧控制器、全面重写runtime/Artifact/治理|现有冻结、trace、分批与结果投影已能承担本目标|

### 10.1 Later B：按工作量冻结累计输入，不以正文乘四代表整次工作

#### B.1 当前问题与保留项

`runtime_limits.py:246/:260` 目前 `C=min(1080000,max(C_base,4*record_text_chars))`；`:292` 只取已绑定 parse 的正文长度。它无法表达目录翻页、同一材料按多项检查、外部依据、纠错和作者整理。

更隐蔽的一层是 `bound_document_input.py:180` 会按 `len(delivery.expected)` 再调用 `apply_budget`；后者 `runtime_limits.py:334` 重新 derive 后又在 `:338` 套正文公式。只改启动冻结函数会被这里覆盖；facts 关闭时 expected 为空，尤其不能让它退成“没有对象所以没有工作”。

保留已有 S/O、总时间、父 deadline、按需读和压缩；一般 general 路径 C 原本未启用（`runtime_limits.py:341`），本任务不扩大成全平台强制累计限额。保留 `ToolLoopBudget.request_growth`（`:75`）、actual usage 扣缓存（`:131`）、单次输入检查与收尾预留（`:169/:186`）。**额度大小改变，不重写计费口径。**

#### B.2 建议口径（Later；本批未批准实施）

建立一个通用工作量输入，放在现有冻结 `runtime_limits.workload`，由病历、文档、表格和流程可提供的元数据填入；不识别药名、诊断或技能名称，不从提示词自然语言猜业务对象数。

|工作量|来源与未知处理|
|---|---|
|`navigation_calls`|冻结目录的对象/章节数与现有目录 page_size 推得；只查元数据，不在启动时预读全正文|
|`read_windows`|必需材料的 unit 数、各 unit 长度/实际读取窗口、表格行窗口。长单元按实际分页大小算多次；不能用全文总字数直接乘固定倍数。新无台账病历至少按绑定目录的物理窗口估算，不使用空 medication_entries|
|`assessment_units`|有 check_items 分母时为对象×检查项；无业务对象台账时用声明 checks（没有则1个任务单位）与材料窗口作容量估算，`denominator_known=false`。预算代理单位永不成为“都查完了”的分母|
|`assessment_calls`|复用现有 route `calls_per_check`：病历2，通用/表格3；此数已包含依据查找/判断的预留，不再额外重复加每项同样两次依据调用。声明明确需要的额外依据窗口可单列，必须有来源|
|`repair_calls`|复用选中运行器已有的纠正/提交收尾次数，按其实际阶段规划；不再隐藏在“正文四倍”中，也不无限增加|
|`organization_calls`|只有确实存在 author_shape 或汇总阶段才计，复用已有最多2次/该汇总器现有次数；执行与整理预算分开可见|

建议首版公式（参数与依据一并冻结，不作为已验证的性能结论）：

```text
N = navigation_calls + read_windows
    + assessment_units * calls_per_check + extra_reference_calls + repair_calls
C_body = max(C_base, ceil(1.25 * prompt_p95(route) * N) + close_reserve)
C_item = C_body + C_organize
```

- `C_base`、25% 余量和每 route `prompt_p95` 复用 `runtime_limits.py:188` 的现有标定；当前 record=44436、general/user_table=57304 tokens/调用（`:201`）。它是保守的请求成本代理，不是每个新窗口实测必耗这些 token，也不是 `S × 最大轮数`。
- `close_reserve` 复用现有 60000 基线预留与实际 `ToolLoopBudget._closing_reserve` 门禁；运行时仍按真实下一次请求估算检查，不承诺固定60000必定够。公式中的 read 与 assessment 分项须有互斥的调用归属，避免一次调用既算读又算判断。
- 去掉单病历108万的正文封顶；保持平台明确的对象数/任务范围准入及父池约束，**不是取消成本边界**。首版不自动追加预算、不中途更换模型。
- 若 unit 长度缺失，按已知 unit 数×一个已选窗口作保守估算并写 `workload_basis=metadata_fallback`；若绑定范围/目录完整性本身未知，沿用有限基线并明确 `workload_unknown`、可能未完成，不能估成0或自称全量预算。
- 只为明确选择/要求的目标冻结工作量，不因为检索工具可访问整个库，就把全库当必读。B 不要求预取全部材料，只读取冻结源的导航/长度元数据。
- 预算最终冻结必须在绑定身份、目录/对象枚举完成、第一笔模型消费之前；`apply_budget(objects=...)` 应使用同一已冻结 workload/计算版本，避免再次套旧公式或丢掉推导依据。若原运行已经消费，则维持其冻结值，不能重算伪装未消费的新预算。
- 初始公式需要第 9 节的小样本校准。它可能显著增加 C 与潜在费用，不承诺按公式增加额度就一定完成；S/T/输出和模型行为仍可使其提前停止，全部走 A。

容量示例：20个必需读取窗口、2次目录、6个检查单位×2调用、2次纠正，N=36，record的 `C_body=2059620` tokens（另加确有需要的整理预留）。这是建议公式的上界演算，已超过旧108万；不是实测消耗或价格。批量按项相加会进一步放大总上界，须确认成本边界后实施。

#### B.3 对批量额度池的影响与必须同改的接线

1. **父池等于所计划的工作总和**：异质病历 `C_parent=sum(C_item_i)+C_summary`；同质表格可继续 `N*C_item`。所有项、失败重试、作者整理和父汇总归属明确，同一项内部重试不获得新的一整份 C。
2. 不能把提高后的病历 C 塞进旧父池。现有 `general_workflow_v2_runtime.py:1448` 已以 `max(workflow_C, children_cumulative)` 冻池，`runtime_limits.py:116` 已读取子冻结值；本次沿用并保证绑定工作量完成后再求和。`user_table_review.py:216/:249` 的同质父池求和保留。
3. 修改 **`runtime_limits.py:343` 的 `ceil(parent_C/object_count)` 公平份额**。工作量不同的病历须从已有 item frozen input 读取自己的 C_i，不能拿平均值导致重病历被截、轻病历闲置；表格同质时仍可均分。父池与每项上限同时有效。单份内部按对象分波时，父准备/整理只记一次，各对象子预算按自身需读窗口计算；不能每个对象重复预留整份病历的全部工作。
4. `reserve_pool` 在 `runtime_limits.py:125/:150` 原子准入继续保留；当前父池使用 `max(estimated, actual)`，usage 记录在 `:164`。不在本任务顺便重写预估结算算法。增加 usage/估计差额的可见性，不能把总 prompt（含缓存）冒充累计非缓存消耗。
5. 工作流的 `workflow_cumulative`（`:466`）需纳入真实冻结子预算和汇总工作；动态绑定未取得 workload 时不超卖父池。无法在第一次消费前完成冻结的分支先记“工作量未知/父池不足、未完成”，不运行中无界抬池。
6. T 本次不随 C 自动放大：仍按当前整波时间公式、并发和父 deadline。若新 C 足够但真实样本改撞时间上限，先由 A 展示，再凭证据讨论时间标定；不能把性能、全局模型或 worker 政策夹带进 B。
7. 旧 freeze/已经启动的运行不回填。已有“继续”仍受原父池/对象尝试数限制；不能借新公式给旧任务无限续命。新建运行才按新版本公式冻结。

## 11. 已批准范围与交付边界

1. B 仅可见，108 万顶、正文公式、父池分配均不改；第 10.1 节设计保留 Later。
2. C3 批准每波 50、并发 3、总准入 300；超过 300 列出全部未启动对象。
3. A 全路径、C 增量/分波、额外 Now 交付裁切可见按本方案实施；流程自动全文化、长说明书续读、跨运行段内断点为 Later，不给无真实能力的继续按钮。
4. 不提交、不合并、不重启、不访问远程或相邻 ledgerbudget 工作区。后端测试保持现有 test_env 隔离，需要 PG 时交用户从仓库根代跑。

阶段 2 按可运行批次交付；具体完成与未完项以实施记录及真实测试结果为准。
