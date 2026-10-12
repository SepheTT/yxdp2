# 能力专属对话附件运行提前显示失败

READY：根因修复、真实流复现、DOM 回放、全部有效引用回归及平台零跳过验收完成。

## 冻结目标与边界

工作区 `yxdp2-wt-pinnedstream`，分支 `fix/pinned-skill-stream-premature-failure`，基线 `aa18b5617748e586ca10a8f24076f82e49a54791`。已读 AGENTS 决策标准、优先开发指南和 `ui-walkthrough-create-use.report.md`，并核对深度检索报告的跨实例抢领路径。

完成条件：上传附件的专属运行在未结束时保持“正在处理你的请求”；成功后直接出现结果；整次运行确实失败时才显示“未能完成”；已被接收的附件芯片立即清空。普通对话、纯文字专属对话、贴内容和能力选择续跑保留既有状态语义。

范围只有上传读取工具的成功标记、前端生命周期推导、接收后的附件清理和对应回归。不改 ACL、可读文件集合、解析版本、安全降级、读取上限、知识库证据授权、模型路由、全局 worker/reconciler 或发布策略。仅合成材料，内容质量和临床结论不在验收范围。

## 根因与完整事件证据

只读查询指定原会话，两次运行 `05454e0f-c84b-4d58-b796-b5a31206812e`、`40f8b3d3-b8fb-4d49-b3d2-09dc787b022c` 均为 success；事件顺序都是 started → llm_round_started → read_uploaded_file started → read_uploaded_file failed/error → llm_round_started → completed → completed。仅读取运行状态及事件类型/序号/状态/标签，没有读取原患者正文。

隔离空库重新走创建表单 → prepare/generate → 精确版本试跑 → 关联试跑 → 仅本人发布 → 专属会话 → multipart 合成 TXT 上传 → 携带 file_ids 的 messages 请求。ASGI send 边界逐块记录真实事件时刻，避免 TestClient 的最终缓冲响应丢掉中间时序。

|基线请求的时刻|流式内容|实际含义|
|---|---|---|
|25 ms|9: run_skill 工具调用|专属能力开始|
|1,031 ms|2: started / llm_round_started，running|整次运行进行中|
|3,037 ms|2: tool_call_started → tool_call_failed/error → llm_round_started/running|读取步骤被误记失败，模型继续生成|
|40,137 ms|2: completed/done 两条，随后 a: run_skill 结果|运行完成，结果到达|
|40,139 ms|0: 正文；d: finishReason=stop|正常结束；没有提前结束或 SDK 协议错误|

基线完整脱敏序列 **46 行**：9 ×1、2 ×42、a ×1、0 ×1、d ×1。每一行保留原次序、协议类型和时间；工具/进度字段使用公开字段白名单，省略内部元数据。见 [baseline-stream-events.json](pinned-skill-stream-premature-failure.evidence/baseline-stream-events.json)。

因果链有三个确定断点：

1. `_build_uploaded_file_tools` 的正常 KB chunks、PDF 已存文本、非 PDF 提取返回都有 content，却没有 `ok`；deep-agent 运行层按 `tool_payload.get("ok")` 写进度，所以成功读取被记为 `tool_call_failed/error`。安全降级分支本来已有 `ok: true`。
2. `mergeRunProgressState` 用最新步骤的 status 作为整次运行状态；`runStatusHints` 又扫描所有历史事件，只要出现 error 就把本轮判为失败。即使同一批里下一条已恢复 running，历史错误仍压过 running。原代码的真实流 DOM 回放确实得到 failed，而后台仍在执行。
3. 芯片只在 `onFinish` 且非 error 时清空。5 秒时运行并未结束，当然没有触发该清理；页面的红色失败是展示推导，不能证明请求被拒绝或流结束。

## 最小改动与必要性

- `general_task_service.py`：仅在三个已有正常读取返回增加 `ok: true`，修正成功读取的步骤元数据。没有改内容、权限、查询、版本谓词或限制。
- `run-progress.ts`：步骤的 done/error 不再代表整次运行终态；生命周期事件、显式持久状态和既有 Pi activity 分别保持自己的权威。防止成功子工具也提前关闭处理中/轮询。
- `assistantTurnView.ts`：run_skill 的已知生命周期决定运行状态，历史步骤失败继续作为诊断；进行中的运行在流断开或历史补拉时仍显示处理中。整次 failed/cancelled/blocked 的既有终态处理保留。Default Agent 的 activity/Completion 逻辑保持原路径。
- `ChatView.tsx`：冻结本次请求实际发送的上传 ID，HTTP 成功接收后只清除这些芯片；HTTP 拒绝时保留。后续上传、未发送文件和引用资料不被一并清除。

这些改动分别闭合错误事件来源、错误终态推导及错误清理时机，没有依靠隐藏错误、忽略真实失败或人为等待固定秒数。

## 真实验证与 DOM 验证

三轮真实链路均后台 success，运行 input_files 包含本次文件，轨迹包含 read_uploaded_file，输出及持久 assistant 正文包含只存在于附件的 `FILE-739-UNIQUE`。

|阶段|流时长|事件行数|读取步骤|真实模型请求|
|---|---:|---:|---|---:|
|基线|40.139 s|46|错误标记 error|3|
|前端修复后|31.103 s|37|仍有原错误标记；DOM 可保持处理中|3|
|全部修复后|49.139 s|55|11.040 s 为 tool_call_finished/done；整次运行继续到 49.138 s|3|

累计 **9/20 次真实模型 HTTP 请求**，发送前有累计限额。没有重抽答案来淘汰失败样本；两次启动配置故障发生在模型调用前，都是 0 次请求，临时库已清理。时间差来自不同真实样本，本任务不声称改善模型耗时。

最终序列见 [stream-events.json](pinned-skill-stream-premature-failure.evidence/stream-events.json)，运行核对见 [live-summary.json](pinned-skill-stream-premature-failure.evidence/live-summary.json)。最终合成输出 582 字；验证的是附件交付与界面状态，不评价药历医学质量。

DOM 使用真实 `@ai-sdk/react useChat` 和完整 `ChatView`，按逐行顺序回放基线及修复后的真实序列，在子步骤后及结果前主动暂停，检查处理中；结果到达后无需刷新显示，经过终态补拉仍保持，最终投影 success。另覆盖：整次 failed + finishReason=error、失败运行的已接收附件清空、HTTP 400 保留未发送附件、无附件纯文字专属会话。见 [live-wire-dom.log](pinned-skill-stream-premature-failure.evidence/live-wire-dom.log)。

普通对话/一次性能力选择用 ChatView.skill-menu DOM；Pi 父级处理中/真实失败用 ChatView.pi-runtime DOM 和 parent-status 全模块；PPI 选择续跑用 capabilitySelection、AgentActivityCard DOM 及 chat_skill_selection_recovery；贴内容路径用 chat_pasted_content_questions/matrix/followups。这里区分 DOM/离线回归与真实模型运行，不宣称已做本机浏览器验收。浏览器仍由 Claude 合并后按原页面流程复验。

## 最终验证

- 146 个后端引用模块全量执行：2,770 项，失败/错误 0；14 条 skip 记录为 2 个缺合成 FK 的类、6 项 gated PostgreSQL 竞态、6 项已退役直接创建/edit/eval 接口。随后在隔离空库补齐合成 FK 并启用 PostgreSQL 竞态，**16 项通过，失败/错误/跳过 0**。当前有效回归合计 **2,774 项通过**；6 个已退役接口保留原 skip，不计为通过，不恢复旧协议。原标记与原因见 related-retry.log。
- 上传读取回归覆盖非 PDF、PDF 已存文本、当前解析 chunks 的成功标记；越权文件仍拒绝，16,000 字上限仍成立。PostgreSQL 竞态补跑证明取消/失败不会被迟到的成功写回覆盖。
- 20 个前端引用测试文件全部通过，包含完整 ChatView DOM、普通对话、纯文字、PPI 选择续跑和 Pi 父级状态。原来断言 direct Skill 被子工具错误直接标为 failed 的旧期望，改为本任务明确要求的运行生命周期语义；Default Agent 的原回退断言保留。
- 最终代码 tsc `--noEmit --incremental false` 通过。
- **最终平台验收：2,926 项，失败 0、错误 0、跳过 0**，耗时 715.110 秒。第一轮 2,923 项仅为中间结果，最终证据是 acceptance-retry.log。
- Git diff whitespace 检查通过；后端 diff 经断言只有三个新增成功标记；实现/测试文件哈希保存，供 Claude 提交前核对。

汇总：[verified-summary.json](pinned-skill-stream-premature-failure.evidence/verified-summary.json)、[最终平台日志](pinned-skill-stream-premature-failure.evidence/acceptance-retry.log)、[补跑结果](pinned-skill-stream-premature-failure.evidence/seeded-races-summary.json)。

manifest 仅末尾追加“能力专属对话流式运行状态与附件接收清理”；原 129 组内容与顺序逐项相等，最终 130 组。见 [manifest-check.json](pinned-skill-stream-premature-failure.evidence/manifest-check.json)。

## 隔离与交付边界

真实实例使用独立空数据库、私有 Redis 6437、临时 storage，生命周期启动未执行，不触发主仓修复或 reconciler。模型注册、路由与健康配置仅在内存中复制到空库；模型配置只由主仓 run-with-local-env.sh 加载。入口将可能出现的域任务直接交给本工作区 executor 立即领取，不采用全局共享队列竞争；没有修改生产领取策略。该验证路径不证明共享 public.domain_tool_jobs 的跨实例抢领风险已修复。

Git 仅只读；不做 stage/commit/push，不改主仓源码、不重启主仓服务、不 SSH。原有 `.codex-out/` 保留。全部测试结束后，本轮依赖软链接已移除；只读查询确认临时数据库剩余 0，私有 Redis 6437 已关闭。见 cleanup-check.json。

Now：本缺陷根因闭合、比例适当的回归与真实流验证。Later：Claude 提交/合并后浏览器复验；跨实例领取归属另行处理。Not needed：调模型、放宽文件/证据安全边界、扩大性能评测、改药历/PPI 内容或部署。
