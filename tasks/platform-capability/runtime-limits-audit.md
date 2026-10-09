# 平台运行额度与时限只读审计

**READY — 审计可用于决策；不表示预算调整或真实复跑已完成。**

审计日期：2026-10-09（Asia/Shanghai）。工作区 `yxdp2-wt-limits`，分支 `audit/runtime-limits`；代码冻结点 `5a4a6992a7c23dd84c7859614cb2af681b31bfbc`。开始盘点时，本地 `origin/main` 与 HTTPS `git ls-remote origin refs/heads/main` 均为该 SHA；盘点期间origin/main又合入#833，增量核对见附录B（不改分支）。已读 AGENTS.md Decision and Execution Standard 和两份优先架构文档。

本轮唯一目标：识别哪些现有保护阻止合法任务完成，形成可复核的最小调整清单。完成条件：覆盖指定运行路线的限制、定义和历史，近 14 天只读实测，触顶交付行为，分级建议及复跑验收。只新增本报告；不修改生产代码、主仓、环境配置或数据库，不重启、不调用真实模型、不 SSH、不提交/推送。PPI 第 11 轮结束后，另行授权实施。

## 1. 改变决策的结论

1. **单次输入不能继续全平台写死为 60000。** Qwen3.8-27b 在窗口内有 714 次 6–10 万、2568 次 10–15 万、11 次 ≥15 万输入成功调用，最大 191239 tokens。但这只是传输能力证据，不是长输入理解质量认证；早期 L7 探针报告曾记录 56643 输入正确、113242 输入错误，必须把“能接收”和“能正确执行”分开。
2. **病历还有更低的 48000 和固定累计 360000，不能靠改全局环境变量解除。** `bound_document_input.py:39-45` 取宿主和材料计划最小值；`material_blocks/contracts.py:62-65` 禁止技能配置超过平台 LIMITS。最新 s1/s4 确实再次碰撞这两道保护。
3. **480 秒不能既用于一次判断，也用于一个包含任意数量检查的用户对象。** 用户表格有一个独立账本项在约 480.033 秒被置为待继续，错误码 `workflow_node_timeout`。固定 PPI 的单次 LLM 与用户技能的多轮检查不是同一种任务；时限应按冻结检查数和该路线实测推导。
4. **已有收尾比早期好，但仍不等于任务完成。** 716 个 run 有明确 `input_cap`，其中 688 个顶层为 `success`。结果合同会补出 not_checked/missing_items；通用文本路线没有同等强制遗漏对账。8 个 run 记录收尾输出截断，17 个记录收尾仍因 input_cap 失败。
5. **不能把所有 400/失败归为“平台太严格”。** PPI 25 次 HTTP 400 的已保存正文均为账户状态/欠费拒绝；事实抽取有 7825 次 HTTP 400 没有保存响应正文，不能归因于上下文。还有上游 504、协议 JSON 错误及证据不合格。放宽预算不能修复这些问题。
6. **Now：按模型推导单次容量、按任务规模推导时间/累计预算、统一公开未完成原因。Later：每项最小工作集、历史卸载、按需恢复。Not needed：无限轮次、全平台一起翻倍、放松证据校验、在批量运行中部署。**

## 2. 口径、数据可信度与限制

数据库通过独立 psycopg 连接，连接启动参数为：

```text
-c default_transaction_read_only=on
-c statement_timeout=20000
-c lock_timeout=1000
```

首次 SELECT 验证 `current_database()=pharmacy_review`、`transaction_read_only=on`、`default_transaction_read_only=on`；所有连接仅 SELECT，结束 rollback/close。没有导入应用启动、初始化表、调用服务执行器。凭据只用于连接，不进入报告。

调用统计来自一个只读事务：**2026-09-25 19:41:54.221925+08 至 2026-10-09 19:41:54.221925+08**；73191 HTTP attempts、73075 distinct logical_call_id。8130 attempts 缺 prompt_tokens，耗时字段均有值。随后用短只读事务查询运行、账本和结果合同；正在运行的 PPI 会继续更新状态，所以不同统计表是相邻观察快照，不能跨表直接相加当作同一个冻结全集。

- 单次 token、调用耗时：`llm_call_audit`；p50/p95 为 PostgreSQL percentile_cont，空 usage 排除，耗时包含失败请求。按任务和 source_kind 分组，另外 join general_runs 得到真实路线。
- 调用次数：HTTP attempt 与 logical_call 分别计数。run_id 可关联时按 run；否则 source_id 是会话/版本/探针实体，**不能当 run_id**。创建助手 source_id 常为 `general_authoring:<session>`，同一 session 多轮会累计。
- run 墙钟：general_runs.duration_ms，只对已有值统计；和并发模型请求的 elapsed_ms 求和不同。顶层 success 是交付/执行状态，不证明临床完成。
- 失败/截断：独立解析 agent_trace_json、workflow_trace_json、trace_json 的明确 reason/error/failure/warnings，并按 run_id 去重；再查逐项账本 error_code、输出 completion、Chat/tool receipts。不同限制可在同一 run 出现，不可相加求失败总数。
- llm_call_audit 没有独立 finish_reason 列。达到 requested max_tokens 不足以证明 length；报告仅把保存了明确 length/截断原因的记录算作确定截断。旧 400 没有正文时，“未见上下文拒绝”只表示**未留证**，不能表述为证明没有拒绝。
- source_qa/enhanced 的 Chat 样本仅 22/3 turns；文档蒸馏窗口只有视觉结构任务调用，未出现完整蒸馏抽取/覆盖审计路线样本。经典 clinical LangGraph、部分 legacy deep_agent 也缺可关联调用。没有样本的限制标“待实测”，不补造 p95 或 0 次。
- 主仓可见 HEAD 为 `22fb839a8`，与本审计 HEAD 不同。未检查/改变运行进程的部署版本；源码默认、磁盘环境文件和 frozen runtime snapshot 分开陈述。新代码中的 360 秒不会自动修改旧 turn 冻结的 180 秒。

## 3. 运行路线与预算链

缩写：S=单次模型输入；C=累计输入；O=输出；A=次数；T=墙钟；D=工具/传输 deadline。所有 token 都说明是估算还是 provider usage，字符/UTF-8 字节不能直接等同 token。

| 路线 | 当前主要控制链及定义位置 | 覆盖/覆盖限制 | 判定与最小动作 |
|---|---|---|---|
| Default Agent / Pi 普通父任务 | `agent_runtime_phase6_host_service.py:47-55`：48 model attempts、192000 序列化字节/请求；`agent_model_gateway_service.py:52,86-93`：默认 O=16384；`agent_default_policy.py:30-31`：工具300步、子技能2 | 普通 policy 可配置部分工具策略；父模型上限硬编码，没有 registry 能力字段 | 单次字节上限不是模型窗口；按模型推导，保留独立父任务成本边界。没有48次触顶样本，不先扩大次数 |
| Pi controlled document / enhanced 本地证据任务 | `agent_controlled_excerpt_contract_service.py:54-68,401-410`：legacy4、bounded8模型/工具；reading7、source24000B、旧累计96000B；doctor16模型/工具、reading12、source48000B、单次192000B。现代 composable 父任务用48/192000链，不能把旧累计字段当所有新合同都仍执行 | `DOCUMENT_SOURCE_QUOTE_RESOURCE_POLICY` 可选 default/doctor_test（配置项见附录）；不是按模型容量自动覆盖 | 深度多药题要按子问题计阅读预算；先证明读到/核验到，不因候选进入前12就算完成 |
| Pi工具 | `agent_default_tool_spec_service.py:415-425`：run_skill1800s；文件/代码/Artifact clamp(SANDBOX_TIMEOUT_SECONDS,1,1800)s；其他包括 document_source_quote30s；`agent_runtime_async_tool_service.py:125` 冻结工具最大 deadline | sandbox部分可环境覆盖；quote没有独立环境项；模型/技能不能延长既有 invocation deadline | quote已留证25次 p95=14.57s/max16.76s、0明确超时；用户所述今日30s碰撞仍需对应invocation留证。建议按该工具同类p95+余量设独立值，不能只改外层而保留内部8s |
| Native default 工具循环 | `general_task_service.py` 原生循环 `_DEFAULT_MAX_TOOL_ROUNDS=30`；ToolLoopBudget S=60000估算、T=900s、收尾预留120s；默认O来自LLM_MAX_TOKENS=2000/版本max_tokens；收尾至少8192 | 三个 SKILL_TOOL_LOOP 环境项全局覆盖；版本可设输出；不按模型；final_output_tokens 没有对应 config/env字段 | S确实过紧。收尾未必装得下、只靠提示说明遗漏；小改模型预算来源和显式coverage摘要 |
| deep_agent / tool_runtime_v1 | `deep_agent_tool_runtime_service.py:194-202,3731-3824,4546,4655-4657`：默认工具300步、模型max_steps+6轮；S60000/T900/预留120；O4000、受约束HTML3000、绑定病历≥16384；execute_command≤30s | agent_policy.max_steps、timeout_override（sandbox生命周期/操作，不是全任务墙钟）、版本llm_config.max_tokens；仍受外层/材料min约束 | 轮数不是当前首要瓶颈；放宽S时保留300工具防失控、stop/repetition和证据门 |
| deep_agent legacy code_block_v1 | `general_agent_runtime_service.py:782-817,1064-1066,1247-1254`：max_steps默认60、模型safety=2×max_steps+10、planning3；O2048/planning1024，execution recovery4096、envelope recovery8192；sandbox默认120s | policy.max_steps/timeout_override及llm_config可覆盖；execution_budget.py 的40代码/300frame等是shadow投影，不要当真执行上限 | 缺当前可关联真实调用样本；先保留，回归旧60样本。不能以shadow指标作已触顶统计 |
| 用户逐对象表格 user_table_review | `user_table_review.py:24,50,158,547,661`：最多60对象，抽取O8192；每对象480s；父T=N×480+600；内层执行用户skill工具循环 | 单对象480硬编码；技能检查数可变化却不影响T；既有账本恢复继承冻结预算 | 已有1项480s触顶，按检查项数/路线推导；既有成功项保留，pending错误可继续，展示具体对象及未完成检查 |
| 固定 ppi_table_review | `ppi_review_workflow.py:10,34-35,75`：60张、v7+默认并发6（允许1–60），O16384；`table_review_service.py:17,25-27`：单张480s、父N×480+600；`general_workflow_v2_runtime.py:1671-1672`：真实LLM单次360s/max_attempts1 | 固定定义参数concurrency可配置，表格480/父公式硬编码；普通workflow500执行/50项不直接套到该专用60项profile | 单次360已有16k输出耗时依据，现阶段保留；父预算未按并发缩短属宽松保护，先测第11轮，不盲目增并发 |
| 病历材料旧planner/report | `material_blocks/run_budget.py:8-13`：S48000、C360000、outer5、total12、QA6；T900、720停止补充；补充2轮/4次/每轮2、QA1、KB3；预取45s/128回应/100万字符 | skill_config.material_plan.limits只能≤平台默认。0值允许声明，应检查零预算语义；不是模型能力 | S/C有触顶实证；按模型及必需工作量推导。保留已交付证据/未处理对象，不先取消次数防线 |
| 病历 bound_document / skill_loop_v1 | `bound_document_input.py:39-45`：min(S60000,plan48000)、min(T900,plan900)、C360000；**whole-record object_scope=None不安装total12 attempts**；有object_scope才设total12，runner再按outer5钳制工具步骤 | 不能把旧outer5/total12无条件套到新整病历loop；每次trace的max_attempts为准 | s1/s4预算快照max_attempts=None；它们首要原因是S/C而非12次。减少历史重复，按冻结对象×检查数算C |
| 病历 per_object | `record_per_object_fanout.py:19,377-393,491`：对象≤50；每对象plan.max_run_seconds（默认900），父按对象数×单对象预算；object_scope内受12尝试/outer5与同一输入上限 | 材料计划只能下调；并行调度及outer父/工具deadline仍能先结束 | 有15项parent_failed、3parent_stopped、1初始上下文超限，不能都归为time_cap。只分对象还不保证每对象全部检查；按对象保留coverage和重试身份 |
| Source QA | `source_qa_contract.py:43-45,93-95`：3模型调用、1补查、1纠正、24000B读入、96000B模型输入、360s；`source_qa_service.py:761,829`：3读动作、O4096 | HEAD已改360；旧frozen180仍用180。无通用deadline/max_calls环境覆盖 | 时间已修，不重复建议180→360；多药/完整枚举首先检查阅读量/3动作是否过小，不能只加时间 |
| 病历 Source QA / enhanced | `patient_record_sourceqa_reading.py:48-52,125-126`：病历deadline环境覆盖60..共享360s，磁盘当前300s；检索覆盖磁盘30s；`patient_record_sourceqa_service.py:107-108`：再取材料剩余时间最小值；enhanced审核/修订每次O16384、同一deadline | env可下调/指定病历时间；enhanced多次审核共享窗口；模型固定资格/证据机制保留 | 除Q&A正文生成还有answerability、semantic review/revision/recheck；以完整链耗时定T，不能用一个生成调用的p95代表整个任务 |
| 病历旧QA staged | `patient_record_qa_service.py:19-23`：17调用、累计保留输入192000（该路径按输入字节保守计量，不是模型窗口）、输出66000、300s；各stage见下表；verify预留45s；tool QA360s/其他30s | 静态全局和stage预算；QA占材料RunBudget中的attempts，嵌套预算可更早结束 | 路径历史/兼容；未留到足够独立样本证明各stage应涨多少。保留核验预留，未处理材料列gap |
| workflow_v2 | `general_workflow_v2_registry.py:106-113`：20顶层节点/40边、body10、items50、concurrency4、执行500、总600s；输出max_tokens200..16384；节点deadline见下表 | 技能图可设生成值/并发，但不能覆盖平台总600及node ceilings；固定batch/table profile可另算父预算 | 普通复杂图可能在总600前来不及多个360s节点；必须按合法图关键路径推导，不能把全部node最大时限简单相加 |
| workflow_v1 legacy | `general_workflow_runtime.py:25,353`：总600s；节点LLM沿通用配置 | 不因V1停建而删运行兼容；无模型容量元数据 | 缺独立证据，暂保留；不要对外宣称和V2同一节点预算 |
| 创建助手 general_capability_authoring | `general_authoring_agent_service.py:108-116,374-401,506-509`：Skill=5+32bundle文件+4=41工具/轮；V2=20节点+40边+4=64工具/轮；T240s；client任务O8000；需求32000字符、history估算40000tokens、会话20轮、TTL24h/apply120s | GENERAL_AUTHORING_TURN_BUDGET_SECONDS可环境覆盖；constructor可测试注入，不是技能/模型能力覆盖。生成skill的max_tokens配置schema目前200..4096 | 已修旧8轮矛盾，仍可能64×单调用时间>240。历史3294调用的usage高不等于turn时限失败；Redis候选整轮失败会回滚。优先给清楚重试/分步说明 |
| 文档蒸馏 | config：单元target12000/max20000chars，max_units32，预算180000累计输入，unit O2500，默认unit4calls/表格自适应≤12，validation repair3，structure_units256、quote1600chars、worker3600s；`document_distillation_pipeline.py:645-650,1451-1473,2829-2893` | DOCUMENT_DISTILLATION_*环境可覆盖部分；表格12/repair3硬编码。max_input_tokens字段在这里是累计输入保护，不等价S | 窗口没有完整extract路线分布；先保留，按单元规模及重试统计定C/T，coverage未完成不能activate |
| grounded_structure_extract | config：interactive20calls/80000chars/180s，batch125calls/500000chars/900s，buffer4000chars；engine override只可收紧calls | 环境可覆盖；workflow节点本身180s可先限住batch引擎 | 不是“把batch设900就可在普通180节点完成”；统一剩余deadline传递，保留不可处理unit清单 |
| batch_check | `batch_check_service.py:19-24,49-76`：1..50病历，child等待=材料计划max_run_seconds或300 + cancel grace5；父ceil(N/concurrency)×child_wait+600；heartbeat15、stale60 | 从冻结子技能材料声明取值；concurrency受workflow定义约束；不是每个子任务固定300 | 这是已按规模推导的路径，应复用思路；超时取消不等于证明子任务terminal，禁止孤儿成功覆盖 |
| 经典clinical LangGraph | run_skill_reasoning每模型8rules/recovery≤8；strategy_review最多2修订；任务输出caps；worker1800s；skill_normalizer推理20logical/30attempt、报告3logical/5attempt为后置soft gate | 规则分组/任务cap多硬编码；无通用每节点360配置；输出上限被LLM_MAX_TOKENS与任务caps取min | 当前窗口无对应真实调用样本；保留证据门，按节点统计后再调整，不借本次PPI审计放大clinical架构 |

表内路径均位于 `backend/app/`（除标明 Node/frontend）。各定义的引入标识符commit、现值落地commit、提交说明和环境变量原式见附录，避免把旧数值当成当前值。

### 3.1 单节点、传输、检索和交付内部控制

| 控制 | 当前值与位置 | 当前是否过紧 / 可覆盖 / 超限出口 |
|---|---|---|
| workflow_v2节点 | `general_workflow_v2_runtime.py:76-97`：start30、document_extract120、grounded180、retrieval120、llm360、transform30、list30、skill300、condition30、merge30、iteration=总600、external60、output30s；max_parallel4 | 硬编码，每节点还受父剩余时间；失效节点不可用残缺输出恢复。skill300可早于内部900结束，普通图应按冻结任务预算协调 |
| 通用模型HTTP | `config.py:697-700`：O2000、timeout90s、retry配置；本机backend环境文件timeout180；病历request=max(config,360) (`general_task_service.py:4491`) | httpx read timeout是等待数据的间隔，不是可靠总墙钟；外层asyncio/deadline才约束任务总时长；重试逐attempt耗预算 |
| Chat流 | `config.py:979`：CHAT_STREAM_TIMEOUT_SECONDS120s，connect10；`llm/chat_stream.py:308-312` 按剩余budget收紧 | 可环境覆盖；不是“整个回答只能120秒”。读不到数据会超时；keepalive并不增加业务deadline |
| Node传输与生命周期 | `agent_runtime_node_client.py:28-36` 默认HTTP10s/connect≤3；provider模型测量3s；runtime preflight HTTP5s；provision/start各30000ms、prepare最多3、leases/reconcile详见附录 | 生命周期错误需区分执行耗时；不统一扩大。invocation30分钟合同ceiling和child worker1800可能先结束合法大batch |
| 调度worker/恢复 | `worker.py:970`1800s、jobs4；scheduled1800/jobs2；distill3600/jobs1；patient_record worker900s，factsrun默认840预留60；KB1800/jobs2；general stale heartbeat600（最少60），旧2hjanitor | 每类作用不同；本机长batch父任务已有>1800s success，不能据worker常量认定全部batch仍受30min硬杀；需要按实际排队/inline/Pi子技能入口协调最早截止 |
| provider quota | `llm/provider_quota.py`识别账户余额/配额，停止继续重试 | 和平台预算无关；保留明确大白话提示，禁止靠换模型/放宽本地限额掩盖欠费 |
| document retrieval gateway | `document_retrieval_gateway.py:59-68`：candidate≤36、provider recall≤90、parent context≤3200tokens、默认3.5s/max8s、启动余量1.9s/lexical0.1s | 调用可下调候选/上下文/传deadline；公共deadline环境8s、embedding2.5s；病历trial可30s。31个run见retrieval_deadline_exceeded，先按CPU/remote排序实测，不统一加长所有检索 |
| 通用KB模型可见量 | `search_skill_kb_tool.py:44-45,196`：≤12证据、parent context≤800chars、Default Agent旧工具每轮search1；技能用native loop预算；`retrieval_context_budget.py:9-12`：parent4/3200tokens、candidate36、child12 | 多药可能缺覆盖；候选筛选/交付不是回答接受。按明确子问题补取+保存未交付，不为更多候选削弱literal引用约束 |
| reading动作/单元 | `document_source_reading_service.py:25-37`：query5单元/12000B、find8/4000B/keyword256B、open4/12000B、browse8/12000B、small-doc8/24000B、turn3动作/24000B | 主动分页，budget exhausted有标记；open完整单元装不下会明确拒绝，不能截断完整证据冒充全文 |
| Source QA同父扩展 | `source_qa_service.py:408-410`每parent6单元/6000B，lookup保留1action/4096B；v3外层phase已预留则改0 | 不是各次都有额外独立24000B；同一ReadingBudget累计扣费。应基于问题规模，而不是改阅读动作后遗漏字节budget |
| controlled回答格式 | `document_source_limited_explanation_service.py:51-71`：review O16384、默认1attempt（recoverable2），segment≤6、refs/segment≤4、每段1200/总4000chars；json review65536B | 这些是表达/验证合同，不是模型窗口。多药题可能无法装成6段；必须显式说明缺口或分段，不能为了通过合同静默合并/漏药 |
| 文件/原文/材料交付 | file_tools helper响应262144chars/执行30s；bound_record_reader每次12000chars/8units；材料medications24000、basics/diagnoses/procedures6000、labs10000、original16000、knowledge42000、compute2000chars | 允许分页/continuation；材料声明max_chars只能≤块定义。前缀截断有无标记须逐工具查验，不把原文、预览和导航混算 |
| PPI/V2交付 | `general_workflow_v2_executors.py:67-70`当前retrieval total60000、单条excerpt与共享MAX_KB_CHUNK_CHARS相同（4000）、document16000chars；`table_review_service.py`judgement input60000chars；表规模5000rows/256columns、同处方100药 | 已有部分PPI摘录放宽，不重复报旧600裁剪为当前全路径事实；仍有格式容量保护。每项完整输入超限需公开失败/续读，不能裁药 |
| 可见输出恢复 | `registry_runtime.py:56-57,972-1005`：visible-output恢复floor256/cap8192，通常一次；deep-agent工具截断也一次恢复；native收尾默认至少8192 | 8192恢复cap不是provider上限；有明确length时按模型O容量及剩余时间推导，禁止不完整JSON被当成功 |
| 保存/预览容量 | workflow可恢复output≤32KiB；item失败模型回应保留65536chars；trace preview400chars；部分诊断数组有限长 | 这是审计/恢复容量，不是模型输入/输出cap；truncated/non-reusable标记应可见，不宜一律放大内存存储 |
| 浏览器等待 | `frontend/src/lib/api.ts:5825` 某绑定辅助轮询默认120000ms | 该函数不是所有模型执行总deadline；不据单一setTimeout认定整个Chat120s。验证具体flow前端是否仍显示正在运行/可回到结果 |

### 3.2 旧QA逐阶段额度

`patient_record_qa_service.py:20-23` 的 tuple 为（逻辑stage次数，保守输入预算，输出预算）：expand(1,4000,2000)、select(2,13000,4000)、extract(4,11500,4000)、compose(1,16000,6000)、followup(2,6000,2000)、follow_extract(2,12000,4000)、verify(4,24000,4000)。合计仍受17 attempts /192000保留输入/66000输出/300s和45s核验预留约束，**不是每stage均可独立吃满次数再重试**。现阶段缺各stage触顶独立实测，建议保留、补齐预算事件和未处理ref，而不是直接翻倍。

### 3.3 结构化模型任务输出

`llm/client.py:236-279`：显式任务预算直接用指定值；caps组取 `max(200,min(LLM_MAX_TOKENS,task_cap))`。因此配置默认2000时，标2500/4000的cap任务也不一定拿到2500/4000。

- 显式：QA expand2000/select4000/extract4000/compose6000/followup2000/verify4000；Chart-QC map4000/facts3000/review5000；视觉structure/table12000；创建助手8000；病历fact extract/clinical/observations/admin8000、table_map3000。
- caps：extract_patient_facts1200、extract_segment_facts1500、rerank600、assess_finding1500、skill_reasoning2500、generate_report1200、artifact_blueprint4000、product_intent600、answerability1800、model_general_answer900。
- 有确定length时按所选模型输出能力和任务条目数调，优先保证完整协议；不能把“输出短”统一归为输入窗口问题。生成skill时 authoring schema 限 max_tokens≤4096，与runtime配置可更大是独立的authoring准入面。

## 4. 引入背景：哪些是实测，哪些只是保护性选择

完整逐定义历史在附录。关键因果链如下：

| 变更 | 当时依据（代码/提交/仓内记录） | 本轮判断 |
|---|---|---|
| `2f90fd9ce` 2026-10-07 通用60000/900/120 | 提交说明强调输入预算及总能收尾；仓内 `prompts/skill-tool-loop-budget.report.md` 记录用户诊断50次14次execution/400，输入63732→73192，并明确当轮未重查生产库 | 是针对一个失败样本的防失控默认，未建立模型能力字段；不能升级为所有模型的实际窗口 |
| 材料初版 `0e53a440f`、后续L7放宽 | 仓内 `limits/prompts/l7-kb-relax.report.md`：30000→48000、120000→360000；24/113累计预算命中，16k输出约205s，报告8192→16384；旧探针56k正确/113k错误 | 有局部任务依据，仍没有覆盖新整病历逐项loop的规模；窗口传输成功并不能推翻长输入质量风险 |
| S3预算/收尾后续修复 | `prompts/s3-record-budget-report.report.md`记录默认包过满、重复原文、格式包装；保留48000/360000，部分路径压缩/公开gap | 不能仅继承旧报告“READY”就当真实s1/s4完成。本轮重新查到84/32对仍未完成 |
| 创建助手 `508519405` 2026-09-30 | 提交明确旧8round无法完成最小V2，改按合法图工具数；240s可配置；`f7c8fc075`10-05去静默需求裁剪 | 次数已变41/64；继续按规模调整T，不再建议恢复旧8轮/16message裁剪 |
| Source QA `2ac73619e` 2026-10-09（#823） | 从180改360并统一plain-language failure | 当前HEAD已经有，旧frozen不会自动迁移；本轮0明确source_qa_deadline不代表用户所述旧超时未发生 |
| 表格480s | `table_review_service.py:15-17` 注释：16k/80tokens/s约205s，LLM360另加120检索/绑定 | 对单次固定PPI有解释；不能据此证明任意用户skill多轮480够。用户对象真实耗尽已留证 |

其他历史提交若仅写“增加功能/稳定运行”而没有测量公式，附录明确视为**未记录数值标定依据**；不把提交标题推断成精确p95。

## 5. 近14天实际用量

### 5.1 按任务/source/model的单次请求

窗口内分组的实际model均为 `qwen3.8-27b`。表中每个分布均为 **p50 / p95 / max**；n是HTTP attempt，OK为status200且error_kind为空；缺usage不能按0计。耗时单位秒。下表包含实际服务调用及admin/synthetic/sandbox，不能把它们混作正式用户成功率。

| task / source_kind | n / OK / 缺prompt | prompt tokens | completion tokens | 单次耗时s |
|---|---:|---:|---:|---:|
| general_task / general_run | 23251/23069/160 | 22528.0/57304.0/73192 | 94.0/1200.0/8192 | 5.12/21.18/191.34 |
| patient_record_fact_clinical_v1 / patient_record | 16638/14173/2465 | 3009.0/5511.0/12116 | 246.0/754.4/2664 | 3.86/10.85/39.86 |
| patient_record_fact_observations_v1 / patient_record | 14266/11803/2463 | 3414.0/6004.0/12366 | 247.0/949.8/2653 | 4.09/12.8/40.84 |
| patient_record_fact_admin_v1 / patient_record | 11045/8579/2466 | 3564.0/5919.8/12081 | 436.0/1289.0/6033 | 5.66/16.76/89.98 |
| general_capability_authoring_v1 / sandbox | 3294/3241/53 | 129457.0/136620.0/149299 | 142.0/1246.0/4190 | 7.49/34.19/180.01 |
| patient_record_fact_extract_v1 / patient_record | 1479/1449/30 | 3614.0/7123.2/27689 | 60.0/1437.0/8000 | 2.07/20.75/115.83 |
| ppi_table_review_v1 / general_run | 1062/1036/26 | 9588.5/17958.25/33124 | 1185.0/4755.75/8192 | 20.69/66.01/114.28 |
| patient_record_skill_run / general_run | 836/834/26 | 26416.5/44435.15/191239 | 273.0/5787.35/9058 | 12.66/69.65/145.44 |
| patient_record_fact_table_map_v1 / patient_record | 829/397/432 | 2334.0/2588.0/2590 | 92.0/263.0/458 | 0.75/4.17/11.65 |
| document_visual_structure_extract_v1 / document_distillation | 106/105/1 | 2411.0/2693.0/3200 | 111.0/1579.6/2723 | 2.94/23.69/45.09 |
| admin_provider_test / admin_test | 104/100/4 | 63.5/8460.0/8460 | 47.0/81.0/109 | 1.73/3.15/3.98 |
| ppi_table_review_v1 / admin_test | 68/66/2 | 76.0/96986.5/113242 | 183.0/8192.0/16384 | 4.31/111.77/204.44 |
| patient_record_type_v1 / patient_record | 51/51/0 | 3890.0/4183.0/5127 | 21.0/22.0/22 | 1.62/2.73/8.83 |
| patient_record_boundary_v1 / patient_record | 43/43/0 | 12718.0/16683.8/17477 | 166.0/169.9/172 | 5.68/7.06/13.63 |
| default_agent_turn_v1 / agent_runtime_run | 32/32/0 | 37860.0/41860.4/42764 | 84.0/99.0/99 | 6.23/33.5/93.05 |
| default_agent_turn_v1 / chat_session | 25/25/0 | 6342.0/9722.8/14339 | 293.0/412.0/1058 | 6.23/14.98/17.93 |
| default_agent_turn_v1 / patient_record | 20/20/0 | 11455.5/14192.4/14390 | 349.0/645.25/669 | 8.66/14.1/14.45 |
| patient_record_identity_v1 / patient_record | 12/12/0 | 1809.5/1918.45/1919 | 106.5/215.65/247 | 2.22/4.42/4.79 |
| general_capability_authoring_v1 / sandbox | 11/11/0 | 9415.0/11580.0/11657 | 532.0/2173.0/2175 | 2.74/11.47/12.82 |
| document_rag_answerability / patient_record | 9/9/0 | 7564.0/8380.2/8415 | 672.0/1736.4/1800 | 12.74/25.45/27.44 |
| patient_record_skill_run / patient_record | 6/6/0 | 10958.5/11416.0/11482 | 356.0/778.75/900 | 8.41/13.66/14.38 |
| general_capability_authoring_v1 / unknown | 3/2/1 | 3700.0/3718.9/3721 | 139.5/187.65/193 | 3.77/54.77/60.44 |
| general_task / admin_test | 1/0/1 | —/—/— | —/—/— | 60.3/60.3/60.3 |

### 5.2 已关联run的调用次数与累计用量

仅包含 `llm_call_audit.run_id = general_runs.run_id` 确切关联。attempt和logical call分别去重；模型累计输入是实际usage求和，和宿主预算估算累计不是同一口径。窗口截断、无usage、跨来源未关联会造成欠计，不能把下表称为所有run的完整生命周期成本。创建助手等不能关联run的实体统计放在下一表。

| runtime / protocol | 已关联run | attempts p50/p95/max | logical calls p50/p95/max | 累计prompt p50/p95/max | 累计completion p50/p95/max | run墙钟s p50/p95/max |
|---|---:|---:|---:|---:|---:|---:|
| deep_agent/tool_runtime_v1 | 1686 | 8.0/19.0/49 | 8.0/19.0/49 | 137209.0/562387.0/4652275 | 3633.0/7243.5/34529 | 85.08/175.9/1100.8 |
| workflow/code_block_v1 | 2 | 78.0/87.0/88 | 78.0/87.0/88 | 278524.0/292669.3/294241 | 37943.5/39526.15/39702 | 225.42/237.41/238.74 |

`general_task` 有9520 attempts以general_run来源记录却未join到当前run；固定PPI1062调用也未join到当前general_runs.run_id。保留source_id和逐项账本证据，不猜测旧run清理/人工探针/关联方式是哪一种原因。

| source_kind / task | distinct实体 | attempts p50/p95/max | logical calls p50/p95/max | 累计prompt p50/p95/max | 累计completion p50/p95/max |
|---|---:|---:|---:|---:|---:|
| general_run/general_task | 2383 | 9.0/18.9/88 | 9.0/18.0/88 | 233275.0/572536.2/1160286 | 2467.0/5934.2/39702 |
| sandbox/general_capability_authoring_v1 | 817 | 4.0/9.0/25 | 4.0/9.0/25 | 258172.0/952988.4/3553616 | 1468.0/3313.4/14720 |
| general_run/patient_record_skill_run | 277 | 2.0/6.2/46 | 2.0/6.2/46 | 65825.0/164378.25/4622428 | 3614.0/11591.5/24794 |
| document_distillation/document_visual_structure_extract_v1 | 106 | 1.0/1.0/1 | 1.0/1.0/1 | 2411.0/2693.0/3200 | 111.0/1579.6/2723 |
| general_run/ppi_table_review_v1 | 35 | 31.0/60.0/60 | 31.0/60.0/60 | 86833.0/836302.6/943735 | 28880.0/163135.6/315510 |
| chat_session/default_agent_turn_v1 | 22 | 1.0/2.0/2 | 1.0/2.0/2 | 7217.5/14338.9/17700 | 299.5/414.25/1058 |
| patient_record/patient_record_fact_clinical_v1 | 10 | 1774.0/3039.6/3864 | 1774.0/3039.6/3864 | 4927954.5/8525149.15/10974802 | 410131.5/819543.25/995851 |
| patient_record/patient_record_fact_admin_v1 | 10 | 1204.0/1839.7/2278 | 1204.0/1839.7/2278 | 3376210.5/5649578.9/6691607 | 476088.5/866906.55/1037736 |
| patient_record/patient_record_fact_observations_v1 | 10 | 1454.5/2554.95/2883 | 1454.5/2554.95/2883 | 4531862.5/7825036.6/8995789 | 355161.5/783320.75/858005 |
| patient_record/patient_record_fact_extract_v1 | 9 | 21.0/409.2/418 | 21.0/409.2/418 | 70674.0/1691126.4/1744774 | 1366.0/166089.0/167407 |
| patient_record/patient_record_fact_table_map_v1 | 9 | 74.0/133.2/136 | 74.0/133.2/136 | 103201.0/155963.0/178815 | 4982.0/7949.8/9345 |
| patient_record/default_agent_turn_v1 | 8 | 2.0/4.0/4 | 2.0/4.0/4 | 23807.5/47628.8/51840 | 816.0/1878.3/1928 |
| patient_record/document_rag_answerability | 8 | 1.0/1.65/2 | 1.0/1.65/2 | 7631.5/10930.6/12332 | 588.0/2559.7/3441 |
| admin_test/ppi_table_review_v1 | 7 | 6.0/20.2/22 | 6.0/20.2/22 | 174.0/430728.3/518442 | 1098.0/45839.2/53269 |
| patient_record/patient_record_boundary_v1 | 6 | 8.0/9.0/9 | 8.0/9.0/9 | 95506.0/113703.5/113750 | 1204.0/1375.0/1375 |
| patient_record/patient_record_type_v1 | 6 | 9.5/10.75/11 | 9.5/10.75/11 | 29285.0/41053.0/42994 | 203.0/228.5/234 |
| patient_record/patient_record_identity_v1 | 6 | 2.0/2.0/2 | 2.0/2.0/2 | 3660.0/3684.0/3685 | 182.5/296.25/325 |
| agent_runtime_run/default_agent_turn_v1 | 3 | 10.0/15.4/16 | 10.0/15.4/16 | 270417.0/512975.1/539926 | 665.0/1307.6/1379 |
| unknown/general_capability_authoring_v1 | 2 | 1.5/1.95/2 | 1.0/1.0/1 | 3700.0/3718.9/3721 | 139.5/187.65/193 |
| patient_record/patient_record_skill_run | 2 | 3.0/3.0/3 | 3.0/3.0/3 | 30176.0/30472.1/30505 | 1286.5/1471.45/1492 |
| admin_test/general_task | 1 | 1.0/1.0/1 | 1.0/1.0/1 | —/—/— | —/—/— |
| admin_test/admin_provider_test | 1 | 104.0/104.0/104 | 104.0/104.0/104 | 216025.0/216025.0/216025 | 4832.0/4832.0/4832 |

### 5.3 完成run墙钟与长输入分布

| runtime/protocol/status | run数 / 有duration | 墙钟s p50/p95/max |
|---|---:|---:|
| deep_agent/tool_runtime_v1/success | 1722/1722 | 82.46/168.28/660.18 |
| default/code_block_v1/success | 932/932 | 72.23/140.65/440.21 |
| workflow/code_block_v1/success | 94/94 | 256.56/2082.45/4384.45 |
| deep_agent/tool_runtime_v1/failed | 82/55 | 50.39/369.63/1100.8 |
| default/code_block_v1/failed | 44/26 | 58.64/254.15/301.21 |
| deep_agent/tool_runtime_v1/cancelled | 12/11 | 46.09/508.71/609.41 |
| workflow/code_block_v1/failed | 8/5 | 212.1/255.56/259.77 |
| workflow/code_block_v1/cancelled | 3/3 | 446.96/462.56/464.29 |
| deep_agent/tool_runtime_v1/running | 3/0 | —/—/— |
| workflow/code_block_v1/running | 1/0 | —/—/— |

workflow success p95约2082s、max4384s，包含batch/table profile；**不能拿混合workflow墙钟反证普通V2总600s失效**。同样，deep_agent success里有预算提前收尾，不能据其p95=168s宣告900s永远够。

| Qwen实际prompt区间 | attempts / OK | max prompt | 单次s mean / p50 / p95 |
|---|---:|---:|---:|
| 100-150k | 2568/2568 | 149299 | 13.47/9.43/36.27 |
| 60-100k | 714/714 | 96683 | 16.8/18.75/32.72 |
| <60k | 61757/61734 | 59994 | 7.04/4.88/19.07 |
| >=150k | 11/11 | 191239 | 5.85/3.48/14.8 |

背景中的6–10万“715次”，本轮固定14天事务为714次。它们是不同观察口径，报告采用当前SELECT结果，不拼成同一统计。≥15万仅11次，小样本且没有逐答案质量标签。

Chat：22个source_qa turns均冻结180s，墙钟p50/p95/max=14.434/23.346/24.954s；3个enhanced turns=110.071/319.228/342.468s（样本过少）。document_source_quote的25个持久工具invocations全部成功，执行p50/p95/max=1.162/14.573/16.760s，未见tool deadline错误。**本机这个存储窗口没有证明用户所述30s事件不存在，只是未找到对应持久失败。**

### 5.4 限制失败、截断和未完成

| 明确限制原因（独立去重run；不跨行相加） | 数量和状态 | 代表ID / 解释 |
|---|---|---|
| input_cap | 716run：688success、28failed | `778751e1-192d-4ca5-a0cf-bb2c798543cd`；`93958e83-1d7f-411e-8494-24dac2a85ae6` |
| cumulative_input_cap | 26run：16success、10failed | `3590a452-91a7-4677-acba-6eb9fd9495a8`；`1d84ccc4-e46d-4e4d-b5df-024b07931c3f` |
| model_attempt_cap | 58run：54success、4failed | `fd9d5e4b-83c6-4796-8f84-bce4dbe7eb16`；病历新整份loop不一定装12attempt限制 |
| max_steps / max_rounds | 16 / 5run有精确reason（另外有文本错误/组合warning，不重复加总） | `65153352-cabc-4856-8604-b776e430a739` / `6d61ca0b-7c73-4142-a6a5-3138c0b752d5` |
| prefetch_time_cap | 6run，均顶层success | `1f658ac8-8cd7-400d-b8e3-3df7f08736f6`；已预取与未预取需分开 |
| retrieval_deadline_exceeded | 31run有精确reason | `94450ea8-5fb8-4bfe-9034-c303dc91febc`；检索局部失败不必导致整个run失败 |
| workflow_node_timeout | generic run trace精确reason未见；逐项账本1项pending | parent `e7265761-90fd-4473-8635-4b368ac91a9c`，review_objects index2；创建至更新480.033s（账本间隔，不冒充完整内部调用分解） |
| time_cap / source_qa_deadline | 本轮所查run/turn中未找到明确精确终止码 | 未留证不是证明上限够；用户事件与持久化缺口分别记录 |
| finalize仍input_cap | 17run明确`tool_loop_finalize_failed:input_cap` | `140bad80-0d2d-424b-b73c-21aefe629362` |
| finalize_output_truncated | 8run：6failed、2success（不同路线可能降级交付） | `5a60ce91-7f4c-41eb-bc3e-6e1e42b84276` |
| 收尾ReadTimeout | 2run | `92e4cc09-7f45-450a-93f6-2cf50b4b72ba` |
| output_truncated | 2run有精确reason | `8158113c-7f56-41a4-941c-a5f82ed282fd`；不含其他命名的finalize截断 |
| 工具调用输出length | 12 HTTP attempts，协议错误明确说明generation length reached | 来自general_task，不把另外10次invalid JSON自动归为length |
| document_section_model_attempt_cap | 账本39failed + 15pending项带该码 | 这是当前item状态，不是54个新run；partial/continue保持存量成功项 |
| record per_object首包超限 | 1failed item，`record_object_initial_context_exceeds_budget` | 并未靠分对象消除单次输入准入限制 |
| provider quota | PPI25次400正文账户拒绝；另1次facts明确provider_quota_exhausted | PPI代表source/run `3dc05bb0-0777-49f6-801f-ed943224d312`；账户额度不是平台input预算 |
| 上游504 / ReadTimeout | general_task123 / 7；authoring3 / 2；PPI ReadTimeout2（探针） | 按HTTP层归因，不能全部计为T900或对象T480失败 |
| 旧facts HTTP400 | clinical2465、observations2462、admin2466、table_map432，合计7825；fact_extract另30 | 正文缺失，不能给context rejection精确次数。未分类必须保留为未知 |
| authoring_turn_budget_exceeded | PostgreSQL不能给可信完整次数 | 当前会话/候选在Redis，nl events不是完整turn账本；不将0行写成0失败 |

代表run的输出合同（本轮独立查询，未输出患者正文）：

| 任务 | run_id | 期望/模型提交/宿主补缺 | 完成与证据 |
|---|---|---:|---|
| 病历s1形态 | `778751e1-192d-4ca5-a0cf-bb2c798543cd` | 84 / 8 / 76 | input_cap；not_completed；8manual_required、76not_checked，resolved=0 |
| 病历s4形态 | `3590a452-91a7-4677-acba-6eb9fd9495a8` | 32 / 4 / 28 | cumulative_input_cap；not_completed；4manual_required、28not_checked，resolved=0 |
| PPI8检查的对象 | `93958e83-1d7f-411e-8494-24dac2a85ae6` | 8 / 6 / 2 | input_cap；partial；6resolved、2not_checked |

两例病历的预算快照均S48000、C360000、max_attempts=None。**“提交8/4”不是“已完成8/4”**：它们的引用/原文资格仍未通过，当前resolved均为0；预算改善后还需独立验收引用和检查质量，不能把总未完成全部归因于预算。

输出completion持久分布：input_cap下23个success/not_completed（补487pairs），22个success/partial（补37），4个success/complete（0补缺）；cumulative_input_cap下2个success/not_completed（补32）。后者只是有该新合同的子集，不能拿2取代所有26个触顶run。另有346个success/partial无stop_reason，不可强行归因预算。

逐项账本总3247项：用户表格success1684、固定PPI1020、document_sections56、batch50、record_per_object11。其余pending/running含尚未执行、用户取消、错误重试、结构缺口等，**不可统一算作额度失败**。

## 6. 每类限制如何判、怎样体面结束、最小改动

“保持”不等于数值已合理认证，而是当前证据不足以扩大。附录每一条定义均映射到本节决策类；同类重复实施点要一起核对。

| 决策类 | 是否过紧 / 推荐值或公式 | 当前收尾与遗漏说明 | 最小改动点 / 风险 |
|---|---|---|---|
| A 单次输入（60000/48000/192000B） | 对已核验Qwen路线宿主S过紧；改为 `min(模型服务实配上下文 - 实际requested_output - 协议/估算余量, 路线质量资格上限)`。未标定模型不能沿用191239为能力宣告 | native有一次最终答复；受保护输入仍超限则failed；新结构化任务补missing | registry+resolver输出能力，预算对象在模型解析后派生。短期只能给独立Qwen试跑进程有限提高（候选120k估算），不作为全局默认、更不作为质量承诺 |
| B 累计输入360000/旧192000/96000B | 累计成本不是上下文窗口。按 `必需调用输入估计之和 + retry allowance + finalization reserve`；逐项按对象/检查数推导，用户可见成本估算 | 26run触顶；s4明确补28not_checked；stop_reason目前只预留一次max_input，submit-only有两轮，必须重新检查预留关系 | RunBudget/ToolLoopBudget分开单次与费用总量；只提C会使重复历史费用线性甚至平方增加，需同时减少重复payload |
| C 轮数/工具/尝试（30、300、5/12、48、41/64） | 只对有必须步骤无法完成的路线提高；至少满足合法步骤数+核验/纠错/收尾次数，按transport attempts扣费 | native/deep触顶可finalize；authoring整轮候选取消，不能承诺保存本轮未验证改动；section按账本交部分 | 保留无进展/重复调用停止；shadow40代码不得当生产强制值。缺触顶实证的48/300保持 |
| D 对象/节点/总体墙钟 | `T_object=固定准备p95 + N_checks×同路线单项p95 + 必需检索p95 + 核验/收尾reserve`；父按并发波次/关键路径+控制余量 | 用户表格/固定PPI/batch已有item ledger，成功项可保留；单run文本可能仅failed通知 | 提取统一deadline计算供冻结、dispatch、inner HTTP、取消、恢复使用；480/300/600硬编码不能互相提前杀。增加用户等待时长，但不等于增加已完成质量 |
| E 传输/工具D（30/90/120/180/360） | p95数据+20–30%余量可作为首轮候选，再用完整任务尾部样本复核；总deadline包含生成和核验，stream read间隔单独控制 | provider/network错误显式失败；quote样本未见30s失败，不能据背景一律60/120 | quote独立配置及reason码，小改；本机普通HTTP180和病历360已存在。sync工具不能抢占，要保障截止后迟到结果不发布 |
| F 检索内部（8s/36/90/12等） | 31个deadlinerun，确有局部过紧迹象；按CPU/remote reranker、查询子题数实測，不与输入窗口共用一个值 | 当前有degraded/unread_admitted与budget信息；未检索到不等于不存在 | 每子题必要候选保留、短预算允许明确降级；模型输入加大不能修复检索deadline。别先扩到全库无界召回 |
| G 阅读动作/字节/单元 | 多药/完整枚举可能过紧；按必要来源单位和模型剩余空间推导，分页优于堆全部历史 | open完整证据装不下会明拒，SourceQA有partial/insufficient与unread清单；部分信息仅在trace | 公开问题子项→已读/未读映射；read count增加时总bytes与每parent量同步评估；保持完整原文/版本资格 |
| H 输出tokens与恢复（2000/4000/8192/16384） | 12次确定工具length、8收尾截断支持逐任务复核。`O=min(模型max_output, task预估完整协议量, C_model-input-margin)` | length不能解析为成功；结构化可降为人工；通用失败没有保存可用部分结果统一模板 | 用模型O派生正常/恢复/收尾值，预留至少一个完整合法response；不能靠输出上限放大去掩盖输入历史膨胀 |
| I 表格/材料/表达格式容量 | 批数60/50、段6/refs4、chars/rows等分别是产品批次、阅读/表达合同，不全是模型能力 | 表格对象/缺口多已对账；部分普通文本前缀和history仍以字符裁剪，完整性不强制 | 本次不重写schema。对真正阻止当前任务的表达边界用分段/子结果+明确未交付；证据缺失仍manual/blocked，不能把格式超限错误吞掉 |
| J 蒸馏/grounded调用和T | 缺真实extract样本，保留180k累计/4–12calls/3600worker；按unit字数和复杂表格的p95测后调整 | unit_complete/coverage blocker，未验证不能激活；结构化抽取unresolved单位 | 不启动大型bench，不修改发布门；先离线验证预算传播，再用户授权少量完整文档 |
| K batch/per_object父预算 | 已有按N/concurrency波次公式，方向合理；检查上层Pi1800和workflow600是否提前结束 | timeout只是取消请求，不是child终止证明；已有成功采纳/继续机制 | 对齐冻结父子deadline、取消grace与恢复，不能用加max_jobs替代解决预算冲突 |
| L 存储/预览/TTL/lease/恢复 | 大多缺触顶实证，保持；它们不是模型能力。20turn/24h可能影响长authoring，需要按实际会话恢复需求另判 | 部分non-reusable/truncated明确；会话过限整轮拒绝说明“拆小修改”，不是传输token问题 | 最少加total/truncated及可恢复说明；调整lease不应随模型T无限变大。先不改变持久化架构 |
| M provider quota/协议/证据 | 不是过紧的平台上下文；不建议放宽 | 账户失败、invalidJSON、未交付/跨范围引用仍需明确失败/manual | 公开技术原因与未完成列表；禁止切换到禁用模型或绕过证据验证 |

**体面结束的统一验收句式**（用户可读，内部码留审计）：

> 本次要求检查84项，已提交8项，其中8项还需核对依据，剩余76项尚未检查。因为本轮可读取的内容已达到上限，系统已保存现有结果。你可以继续检查剩余项，或交由人工核对；本次不能视为全部检查完成。

精确术语随实际合同变化，不能把submitted、addressed、resolved混称已完成。不能只显示“预算耗尽”“input_cap”或绿色success。已有checks/items合同能生成上述信息；通用文本任务至少保存冻结请求子项和明确未完成部分，不要求当前变成全平台复杂计划系统。

## 7. 注册表增加模型容量字段的改动面

本轮数据库information_schema与 `database_pg.py:2510-2533` 均确认 llm_model_registry没有context_window/max_output字段。已有 `capabilities` 是chat/reasoning/vision标签，不表达容量。Node synthetic Model仍固定contextWindow131072/maxTokens16384（`agent-runtime/src/providers/yxdp-python-gateway.ts:582-583`）；它不是实际provider能力来源。

建议最小字段：`context_window_tokens`、`max_output_tokens`，允许未知但不可用虚构值填充；能力来源/核验日期可利用已有version/audit记录或一个轻量metadata，服务端实配限额优先于模型营销规格。同一model_name在不同provider/deployment的能力可能不同，继续按provider+model registry row记录。

| 改动面 | 必需点 | 为什么 / 若延后 |
|---|---|---|
| 数据库DDL/迁移/旧快照 | database_pg、迁移；对旧行nullable兼容；配置version和snapshot包含新字段 | 不改DDL无法持久能力。旧值未知用有界保守fallback+说明，不静默推断 |
| registry API/UI/审计 | llm_registry_service，现有model create/update/schema、admin编辑/展示、If-Match/version检查 | 需要用户审阅准确服务配置；保留禁用模型三层防线和路由资格。UI可后置展示但写入验证不能省 |
| resolution/transport target | ResolvedProvider → ChatCompletionTarget →真实HTTP前预算；保留exact route、session锁定和config版本 | model可按任务变化，预算必须在解析后计算，不能在创建run时拿全局LLM名称猜 |
| 原生/材料loop | ToolLoopBudget、RunBudget、bound_document_input、authoring/structured task输出 | 单次上下文限额由能力派生；累计成本和time仍独立。先覆盖当前PPI/病历故障路线，逐步接其他路线 |
| Pi跨语言契约 | gateway受Host控制的执行/预算投影，synthetic Model参数，schema/hash及旧binding兼容 | 只改Python可能Node仍宣告131072/16384；不能让Node信任客户端自报能力。不可把变更扩大成新的平台协议 |
| 审计/验收 | 保存capacity来源/版本、estimated/actual tokens、output reserve、有效deadline、完成coverage；unknown能力/换route/retry对照 | 能解释为何准入/停止，避免下次又只能靠HTTP400猜 |

这是**跨registry、Python transport、Node合同、两类loop、配置UI/迁移的中等改动**，不是“加两个字段”就完成。最短路径为：先给Python当前故障路线派生预算，保留旧合同兼容；Pi完整投影作为同一能力字段接入的独立验收点，未经批准不顺便改运行架构。

重要边界：context窗口只限定单请求总token；累计input是成本/任务规模预算，不能简单设成context窗口；时间按任务实测，不由context窗口线性自动映射。容量未知时报告缺口，而非照抄synthetic131072。prompt成功191239只建立传输下界，不建立精确window，也不证明所有check正确。

## 8. 分组优先顺序、成本和验证

### 8.1 立即可调（第11轮后，仍需授权；本轮不调）

| 优先级 | 项目 | 候选调整 | 风险与验证 |
|---|---|---|---|
| 1 | 独立Qwen诊断进程SKILL_TOOL_LOOP_MAX_INPUT_TOKENS | 可有限试120000估算；**不设全平台默认**，只当能力派生落地前短期试跑 | 只解除通用60000，病历仍min48000；provider接受≠质量。冻结模型/版本，对照旧新50/60，并查actual request+usage |
| 2 | 运行/收尾/流等待环境 | 保留当前900/120作基线，若同类尾部确需更长，T按check数推导后给隔离环境值；GENERAL_AUTHORING_TURN_BUDGET_SECONDS可按合法任务p95+余量 | 只加T不解决input/cumulative；同步请求/工具仍可能耗尽收尾。240s是否放宽先要turn墙钟，不用34s×64硬算成真实耗时 |
| 3 | 病历QA300/检索30、公共embedding2.5/retrieval8、reranker timeout | 病历源已有独立env；按相应CPU/remote p95调，保留其它短查询交互响应 | 改deadline可能延长排队并拖慢PPI批量；检索效果/读取交付验证分开。Source QA360已在HEAD，部署验证另计 |
| 4 | 蒸馏/grounded配置 | 暂不扩大；有新样本再按unit/p95调 | 缺触顶证据，当前改不会改善已验证PPI/s1/s4目标，延期无当前损失 |

没有 `SKILL_TOOL_LOOP_FINAL_OUTPUT_TOKENS` 的现成环境读取；8192是getattr fallback。不能在报告里推荐设置一个代码不会消费的环境变量。48000/360000/480s/节点600/300等也不能靠新增未接线env绕过。

### 8.2 需小改代码（最小修复包，按顺序）

1. **当前路线的模型预算来源**：补model容量并在已解析target处派生单次S/O；消除材料平台上限只能下调而不能随模型增长的矛盾。未知能力保守处理，session锁定保持。预计中等联动，需迁移/契约回归；它直接改善input_cap，避免其它小模型误用Qwen预算。
2. **规模预算**：固定S和累计成本分离；病历对象×检查、用户表格check_count推导C/T；workflow普通skill节点、Pi run_skill工具、parent deadline用同一冻结结果。不要先改多个常量为一个更大的常量。当前症状改善指标为missing_pairs、workflow_node_timeout及完整任务墙钟。
3. **收尾与公开完成度**：两轮submit-only保留真实时间/次数/输入预算；每个冻结check有明确done/manual/not_checked。首屏/导出用resolved/expected和未完成原因，账本成功不代表整体成功。禁止输出长度或受保护资料过大导致只剩空白/技术码。
4. **只针对已留证工具的deadline/reading瓶颈**：quote独立超时、完整阅读分包与未读标记；按多药子题扩充分配动作，保持同一证据范围和宿主校验。当前数据不能支撑把所有30s工具统一改成几分钟。

### 8.3 需架构改进（Later）

每对象/检查创建最小工作集；原文只按相关条件读取，已完成结论与receipt进宿主持久账本；模型历史用短索引，不把每次工具全结果和全部先前对话重新发送；需要时从相同版本/权限的原文恢复。压缩记录应区分“曾真实交付”“当前仍在模型输入”“仅导航”，禁止总结文字变成证据。

这改善累计成本和长上下文注意力质量，不能以“大模型能吃19万”代替。先在当前checks/items路线实现，保留原有tool/evidence/CompletionReceipt；不新建向量服务、后台agent、通用平台协议或大规模benchmark。

### 8.4 验证方案（本轮全部未执行真实复跑）

| 样本 | 冻结与对照 | 完成条件 |
|---|---|---|
| PPI新50/旧60 | 第11轮先完成；冻结输入哈希、技能版本、模型/route/思考模式；新50走用户逐对象，旧60走既有固定PPI；预算变更前后各一个受控轮次，成本上限提前登记 | 50/60对象全入账；每检查有结果或明确未完成，不能少对象/药物；resolved与人工复核通过数区分；对比input/累计/time/length/format错误、p50/p95/max与总token；错误拒绝不被计成成功 |
| 病历s1/s4 | 复用84/32冻结check pairs及上述run作基线；保持来源/资格/证据规则 | host_missing减少直到0或完整可继续清单；每项原文实际交付、引用通过率/临床复核独立验收；不能把84个宿主补缺行称84项已完成；记录首包、每轮和收尾输入 |
| 深度检索多药题 | 用户批准既定题集，固定资料版本/可访问范围；按每药/条件列必要子题 | 每个子题有已核验答复或具体缺口；候选→admission→reads→model-visible→review→publication分别对账；8s/30s/360s的瓶颈有独立耗时，查未读/旧来源保留；不把pending或insufficient自动判成功 |
| 硬边界/体面收尾 | mock边界下方/等于/上方；不同模型C/O、unknown capacity、极长原始指令、失败重试、取消、迟到结果、两轮submit收尾、跨scope引用 | 有效payload不超模型窗口；无额外未授权工具；已完成结果保留、剩余显式；无空白success；伪/未交付引用仍拒绝 |
| 实施回归 | 仅在新授权实施时跑预算/loop/registry/schema和当前platform验收；按AGENTS边界隔离测试数据库 | 只报实际执行的测试数量；迁移旧registry/frozen turn、Pi hash/schema与兼容旧版本通过；不在本轮跑模型/生产SQL/重启 |

最低观测字段：model_id/config_version/capacity来源、有效S/O/C/T、estimated及actual prompt、attempt/retry、工具与各阶段耗时、stop_reason、expected/submitted/resolved/missing、成本。成本上升以实际tokens核算，等待时间以墙钟核算，质量以逐项正确/误拒/误报和引用校验核算。

停止规则：三次连续动作不改善missing_pairs/目标错误率就回到根因，不能不断加预算；达到冻结完成条件后停止，额外通用化留Later。

## 9. 本轮实际验证和未做事项

已执行：工作区/HEAD/origin/远端SHA核对，源码与Git历史只读查询，数据库schema/usage/trace/ledger/输出合同只读SELECT；报告的数值与摘要交叉检查。未执行任何模型调用、服务/API业务动作、SSH、生产测试、发布或配置修改。历史报告中的测试结果仅用于理解引入原因，本轮不宣称这些测试重新通过。

只读限制没有阻碍此次盘点；数据库错误正文和authoring持久turn计数缺失是观测缺口，影响精确归因，不影响识别已留证的S/C/对象T瓶颈。报告READY可供决策，**实施默认仍未授权**。

## 附录A. 查询口径（可复核，不要求重新跑模型）

```sql
SELECT current_database(), current_setting('default_transaction_read_only'),
       current_setting('transaction_read_only');

-- 所有percentile_cont排除NULL，HTTP尝试不等于逻辑调用。
SELECT task_name, source_kind, model_name,
       count(*) AS attempts, count(DISTINCT logical_call_id) AS logical_calls,
       count(*) FILTER (WHERE prompt_tokens IS NULL) AS missing_prompt,
       percentile_cont(ARRAY[.5,.95]) WITHIN GROUP (ORDER BY prompt_tokens),
       max(prompt_tokens),
       percentile_cont(ARRAY[.5,.95]) WITHIN GROUP (ORDER BY completion_tokens),
       max(completion_tokens),
       percentile_cont(ARRAY[.5,.95]) WITHIN GROUP (ORDER BY elapsed_ms/1000.0),
       max(elapsed_ms)/1000.0
FROM llm_call_audit
WHERE created_at >= now()-interval '14 days'
GROUP BY 1,2,3;

-- 精确run关联另算；source_id不一定是run。
SELECT a.task_name,g.runtime_mode,g.execution_protocol,count(*)
FROM llm_call_audit a LEFT JOIN general_runs g ON a.run_id=g.run_id
WHERE a.created_at >= now()-interval '14 days'
GROUP BY 1,2,3;

-- 结果状态与run.status分别统计，不把success解释为完成全部检查。
SELECT status, output_object_json::jsonb->'completion'->>'status',
       output_object_json::jsonb->'completion'->>'stop_reason',count(*)
FROM general_runs
WHERE created_at::timestamptz >= now()-interval '14 days'
  AND output_object_json IS NOT NULL
  AND output_object_json::jsonb ? 'completion'
GROUP BY 1,2,3;

SELECT profile,status,error_code,count(*)
FROM workflow_v2_iteration_items
WHERE created_at::timestamptz >= now()-interval '14 days'
GROUP BY 1,2,3;
```

其他SELECT覆盖 `chat_agent_turns`（frozen deadline/状态/墙钟），`domain_tool_invocations/jobs/receipts`（工具deadline、执行状态），`patient_record_qa_runs`（实际state与占位元数据区别），`information_schema.columns`（registry能力缺失），`system_settings`（仅非敏感额度键），`llm_model_registry`（模型名/状态，未读密钥）。system_settings没有匹配本轮quota/timeout/input/output预算的独立键；reranker通过其专有配置实现，不能说所有配置都只靠env。authoring会话多数在Redis，本轮没有读取Redis，计数缺口明示。

trace计数只纳入reason/error/failure/warning字段，按每限制distinct run_id；单例metadata只取coverage和completion计数，报告不包含病历正文、个人信息、凭据或原始模型输入。

## 附录B. 审计期间main新增量

最终核对时，本地origin/main更新到 `b95e1a13304a3de629510eb3911ee799b275a8c7`，比工作区HEAD多3提交：`997a22994`、合并同步提交`1c26baef9`、PR #833合并`b95e1a133`。本轮未fetch/checkout/merge，这个引用是并行工作更新的；只读 `git diff HEAD..origin/main` 和 `git show origin/main:<path>` 重新判断。

生产增量仅 `retrieval/pg_fts.py`、`retrieval/pg_qdrant_stack.py`：精确scope一次FTS，昂贵cover-density评分前粗筛，deadline异常明确为lexical_sql，部分已完成候选保留并标degraded。新粗筛 `coarse_limit=max(1024,limit×24)`（pg_fts.py当前main:724），标题词频选择门槛 `max(4,scope_document_count×0.25)`。这是**计算量/候选池保护**，可影响召回；不是模型容量、工具deadline或source QA总T上限。无技能/模型覆盖入口，来源commit `997a22994`，理由为避免通用词触发大量昂贵评分、重复SQL及超时。

因此：附录C的非检索额度定义在最新main仍成立；检索deadline的31个历史run不能直接用来要求继续放宽8s，先验证#833改善。新粗筛可能影响多药题召回，验收必须包含每子题候选/实际读取覆盖。本輪未执行该PR历史benchmark或真实题复跑，不引用其报告的“通过”作为本轮验证。整体建议仍是分层：性能优化与时限标定分别验收，不把#833当成已经解决模型输入/累计预算。

## 附录C. 逐定义/重复实施点目录与Git来源

此目录覆盖正文各路线的预算定义、配置读取、关键重复实施点和相邻传输/交付容量；不把所有格式校验当成模型能力。表达式给出原始默认值、环境项及min/max钳位，派生值请结合第3节。A–M对应第6节：每条沿用该类的证据、推导、收尾和最小动作；无独立触顶事件的定义一律**未标定/先保留**，不是已证明“宽松”。

历史口径：`首次标识符/现值`分别来自git log --reverse -S和git blame HEAD；首次标识符出现不等于后来每次值调整。函数参数/组合表达式无法用完整标识符检索时，仅给现行line来源；不得把重构移位当首次数值引入。正文关键值另以实际commit/仓内背景核对。commit标题在附录D，缺少数值标定的提交不补写理由。

全部Python相对路径基于仓库根。**单次input字段、累计预算字段以及字节字段名称可能相似，请以运行消费代码为准。** 模型覆盖目前普遍缺失；ENV是部署配置，不是某个skill自由越过硬上限。

| # / 决策类 | 定义 file:line / 标识符 | 当前源码值/派生式（单位依名称或正文） | 首次标识符 / 现值commit | 覆盖方式 |
|---|---|---|---|---|
| 1 / I | `agent-runtime/src/providers/yxdp-python-gateway.ts:582`<br>inline | contextWindow: 131_072, | `16a42f7a5（组合/行来源）` / `16a42f7a5` | 无独立技能/模型覆盖；代码/宿主定义 |
| 2 / I | `agent-runtime/src/providers/yxdp-python-gateway.ts:583`<br>inline | maxTokens: 16_384, | `16a42f7a5（组合/行来源）` / `16a42f7a5` | 无独立技能/模型覆盖；代码/宿主定义 |
| 3 / I | `agent-runtime/src/runtime/agent-runtime.ts:1097`<br>inline | signal: AbortSignal.timeout(5_000), | `16a42f7a5（组合/行来源）` / `16a42f7a5` | 无独立技能/模型覆盖；代码/宿主定义 |
| 4 / I | `agent-runtime/src/runtime/agent-runtime.ts:1115`<br>inline | signal: AbortSignal.timeout(5_000), | `16a42f7a5（组合/行来源）` / `a964c182a` | 无独立技能/模型覆盖；代码/宿主定义 |
| 5 / I | `agent-runtime/src/runtime/agent-runtime.ts:1202`<br>inline | !Number.isSafeInteger(item.timeout_ms) \|\| Number(item.timeout_ms) < 1 \|\| Number(item.timeout_ms) > 1_800_000 \|\| | `5f467372b（组合/行来源）` / `5f467372b` | 无独立技能/模型覆盖；代码/宿主定义 |
| 6 / I | `backend/app/core/config.py:663`<br>skill_asset_max_file_bytes | int(os.getenv('SKILL_ASSET_MAX_FILE_BYTES', str(50 * 1024 * 1024))) | `3893a678b` / `3893a678b` | ENV SKILL_ASSET_MAX_FILE_BYTES；硬钳位见原式 |
| 7 / I | `backend/app/core/config.py:664`<br>skill_asset_max_total_bytes | int(os.getenv('SKILL_ASSET_MAX_TOTAL_BYTES', str(500 * 1024 * 1024))) | `3893a678b` / `3893a678b` | ENV SKILL_ASSET_MAX_TOTAL_BYTES；硬钳位见原式 |
| 8 / I | `backend/app/core/config.py:665`<br>skill_asset_max_file_count | int(os.getenv('SKILL_ASSET_MAX_FILE_COUNT', '2000')) | `3893a678b` / `3893a678b` | ENV SKILL_ASSET_MAX_FILE_COUNT；硬钳位见原式 |
| 9 / I | `backend/app/core/config.py:667`<br>patient_record_fact_max_jobs | _strict_bounded_int_env('PATIENT_RECORD_FACT_MAX_JOBS', 2, minimum=1, maximum=64) | `b33a9516b` / `b33a9516b` | ENV PATIENT_RECORD_FACT_MAX_JOBS；硬钳位见原式 |
| 10 / D | `backend/app/core/config.py:672`<br>patient_record_fact_run_seconds | _strict_bounded_int_env('PATIENT_RECORD_FACT_RUN_SECONDS', 840, minimum=1, maximum=840) | `b33a9516b` / `b33a9516b` | ENV PATIENT_RECORD_FACT_RUN_SECONDS；硬钳位见原式 |
| 11 / I | `backend/app/core/config.py:673`<br>patient_record_max_file_size_bytes | int(os.getenv('PATIENT_RECORD_MAX_FILE_SIZE_BYTES', str(1024 * 1024 * 1024))) | `b33a9516b` / `b33a9516b` | ENV PATIENT_RECORD_MAX_FILE_SIZE_BYTES；硬钳位见原式 |
| 12 / I | `backend/app/core/config.py:676`<br>external_facade_global_active_run_limit | int(os.getenv('EXTERNAL_FACADE_GLOBAL_ACTIVE_RUN_LIMIT', '50')) | `ad307c4bd` / `ad307c4bd` | ENV EXTERNAL_FACADE_GLOBAL_ACTIVE_RUN_LIMIT；硬钳位见原式 |
| 13 / L | `backend/app/core/config.py:677`<br>external_facade_active_freshness_minutes | int(os.getenv('EXTERNAL_FACADE_ACTIVE_FRESHNESS_MINUTES', '30')) | `ad307c4bd` / `ad307c4bd` | ENV EXTERNAL_FACADE_ACTIVE_FRESHNESS_MINUTES；硬钳位见原式 |
| 14 / H | `backend/app/core/config.py:697`<br>llm_max_tokens | int(os.getenv('LLM_MAX_TOKENS', '2000')) | `ae26431d7` / `ae26431d7` | ENV LLM_MAX_TOKENS；硬钳位见原式 |
| 15 / E | `backend/app/core/config.py:698`<br>llm_timeout_seconds | int(os.getenv('LLM_TIMEOUT_SECONDS', '90')) | `ae26431d7` / `9d920fa68` | ENV LLM_TIMEOUT_SECONDS；硬钳位见原式 |
| 16 / I | `backend/app/core/config.py:700`<br>llm_retry_backoff_seconds | float(os.getenv('LLM_RETRY_BACKOFF_SECONDS', '1.2')) | `9d920fa68` / `9d920fa68` | ENV LLM_RETRY_BACKOFF_SECONDS；硬钳位见原式 |
| 17 / E | `backend/app/core/config.py:713`<br>pg_timeout_seconds | int(os.getenv('PG_TIMEOUT_SECONDS', '5')) | `9d920fa68` / `9d920fa68` | ENV PG_TIMEOUT_SECONDS；硬钳位见原式 |
| 18 / E | `backend/app/core/config.py:718`<br>qdrant_timeout_seconds | int(os.getenv('QDRANT_TIMEOUT_SECONDS', '10')) | `9d920fa68` / `9d920fa68` | ENV QDRANT_TIMEOUT_SECONDS；硬钳位见原式 |
| 19 / E | `backend/app/core/config.py:724`<br>embedding_timeout_seconds | int(os.getenv('EMBEDDING_TIMEOUT_SECONDS', '30')) | `4b0817495` / `4b0817495` | ENV EMBEDDING_TIMEOUT_SECONDS；硬钳位见原式 |
| 20 / E | `backend/app/core/config.py:725`<br>default_agent_kb_query_embedding_timeout_seconds | _bounded_float_env('DEFAULT_AGENT_KB_QUERY_EMBEDDING_TIMEOUT_SECONDS', 2.5, minimum=0.1) | `dc1815382` / `1c0d63c9a` | ENV DEFAULT_AGENT_KB_QUERY_EMBEDDING_TIMEOUT_SECONDS；硬钳位见原式 |
| 21 / E | `backend/app/core/config.py:730`<br>default_agent_kb_retrieval_deadline_seconds | _bounded_float_env('DEFAULT_AGENT_KB_RETRIEVAL_DEADLINE_SECONDS', 8.0, minimum=0.1) | `dc1815382` / `1c0d63c9a` | ENV DEFAULT_AGENT_KB_RETRIEVAL_DEADLINE_SECONDS；硬钳位见原式 |
| 22 / H | `backend/app/core/config.py:744`<br>kb_fast_max_output_tokens | _strict_bounded_int_env('KB_FAST_MAX_OUTPUT_TOKENS', 2048, minimum=512, maximum=4096) | `009199643` / `009199643` | ENV KB_FAST_MAX_OUTPUT_TOKENS；硬钳位见原式 |
| 23 / L | `backend/app/core/config.py:754`<br>kb_fast_validated_replay_cache_ttl_seconds | _strict_bounded_int_env('KB_FAST_VALIDATED_REPLAY_CACHE_TTL_SECONDS', 86400, minimum=60, maximum=604800) | `2ec8b8f7a` / `2ec8b8f7a` | ENV KB_FAST_VALIDATED_REPLAY_CACHE_TTL_SECONDS；硬钳位见原式 |
| 24 / L | `backend/app/core/config.py:768`<br>document_rag_related_evidence_preview_max_items | max(1, int(os.getenv('DOCUMENT_RAG_RELATED_EVIDENCE_PREVIEW_MAX_ITEMS', '3'))) | `02e6b0a16` / `02e6b0a16` | ENV DOCUMENT_RAG_RELATED_EVIDENCE_PREVIEW_MAX_ITEMS；硬钳位见原式 |
| 25 / L | `backend/app/core/config.py:772`<br>document_rag_related_evidence_preview_max_chars | max(1, int(os.getenv('DOCUMENT_RAG_RELATED_EVIDENCE_PREVIEW_MAX_CHARS', '600'))) | `02e6b0a16` / `02e6b0a16` | ENV DOCUMENT_RAG_RELATED_EVIDENCE_PREVIEW_MAX_CHARS；硬钳位见原式 |
| 26 / E | `backend/app/core/config.py:823`<br>reranker_request_timeout_seconds | _bounded_float_env('RERANKER_REQUEST_TIMEOUT_SECONDS', 15.0, minimum=0.1) | `6f6f18c6d` / `6f6f18c6d` | ENV RERANKER_REQUEST_TIMEOUT_SECONDS；硬钳位见原式 |
| 27 / A | `backend/app/core/config.py:865`<br>anydoc_max_input_bytes | int(os.getenv('ANYDOC_MAX_INPUT_BYTES', str(50 * 1024 * 1024))) | `5a6492219` / `5a6492219` | ENV ANYDOC_MAX_INPUT_BYTES；硬钳位见原式 |
| 28 / E | `backend/app/core/config.py:866`<br>anydoc_timeout_seconds | int(os.getenv('ANYDOC_TIMEOUT_SECONDS', '120')) | `5a6492219` / `5a6492219` | ENV ANYDOC_TIMEOUT_SECONDS；硬钳位见原式 |
| 29 / I | `backend/app/core/config.py:867`<br>anydoc_max_rss_bytes | int(os.getenv('ANYDOC_MAX_RSS_BYTES', str(512 * 1024 * 1024))) | `5a6492219` / `5a6492219` | ENV ANYDOC_MAX_RSS_BYTES；硬钳位见原式 |
| 30 / C | `backend/app/core/config.py:868`<br>grounded_extraction_max_char_buffer | int(os.getenv('GROUNDED_EXTRACTION_MAX_CHAR_BUFFER', '4000')) | `5a6492219` / `5a6492219` | ENV GROUNDED_EXTRACTION_MAX_CHAR_BUFFER；硬钳位见原式 |
| 31 / C | `backend/app/core/config.py:869`<br>grounded_extraction_max_model_calls_interactive | int(os.getenv('GROUNDED_EXTRACTION_MAX_MODEL_CALLS_INTERACTIVE', '20')) | `5a6492219` / `5a6492219` | ENV GROUNDED_EXTRACTION_MAX_MODEL_CALLS_INTERACTIVE；硬钳位见原式 |
| 32 / C | `backend/app/core/config.py:872`<br>grounded_extraction_max_eligible_chars_interactive | int(os.getenv('GROUNDED_EXTRACTION_MAX_ELIGIBLE_CHARS_INTERACTIVE', '80000')) | `5a6492219` / `5a6492219` | ENV GROUNDED_EXTRACTION_MAX_ELIGIBLE_CHARS_INTERACTIVE；硬钳位见原式 |
| 33 / E | `backend/app/core/config.py:875`<br>grounded_extraction_timeout_seconds_interactive | int(os.getenv('GROUNDED_EXTRACTION_TIMEOUT_SECONDS_INTERACTIVE', '180')) | `5a6492219` / `5a6492219` | ENV GROUNDED_EXTRACTION_TIMEOUT_SECONDS_INTERACTIVE；硬钳位见原式 |
| 34 / C | `backend/app/core/config.py:878`<br>grounded_extraction_max_model_calls_batch | int(os.getenv('GROUNDED_EXTRACTION_MAX_MODEL_CALLS_BATCH', '125')) | `5a6492219` / `5a6492219` | ENV GROUNDED_EXTRACTION_MAX_MODEL_CALLS_BATCH；硬钳位见原式 |
| 35 / C | `backend/app/core/config.py:881`<br>grounded_extraction_max_eligible_chars_batch | int(os.getenv('GROUNDED_EXTRACTION_MAX_ELIGIBLE_CHARS_BATCH', '500000')) | `5a6492219` / `5a6492219` | ENV GROUNDED_EXTRACTION_MAX_ELIGIBLE_CHARS_BATCH；硬钳位见原式 |
| 36 / E | `backend/app/core/config.py:884`<br>grounded_extraction_timeout_seconds_batch | int(os.getenv('GROUNDED_EXTRACTION_TIMEOUT_SECONDS_BATCH', '900')) | `5a6492219` / `5a6492219` | ENV GROUNDED_EXTRACTION_TIMEOUT_SECONDS_BATCH；硬钳位见原式 |
| 37 / I | `backend/app/core/config.py:887`<br>document_distillation_unit_target_chars | int(os.getenv('DOCUMENT_DISTILLATION_UNIT_TARGET_CHARS', '12000')) | `880b755d1` / `880b755d1` | ENV DOCUMENT_DISTILLATION_UNIT_TARGET_CHARS；硬钳位见原式 |
| 38 / I | `backend/app/core/config.py:888`<br>document_distillation_unit_max_chars | int(os.getenv('DOCUMENT_DISTILLATION_UNIT_MAX_CHARS', '20000')) | `880b755d1` / `880b755d1` | ENV DOCUMENT_DISTILLATION_UNIT_MAX_CHARS；硬钳位见原式 |
| 39 / I | `backend/app/core/config.py:889`<br>document_distillation_max_units | int(os.getenv('DOCUMENT_DISTILLATION_MAX_UNITS', '32')) | `880b755d1` / `880b755d1` | ENV DOCUMENT_DISTILLATION_MAX_UNITS；硬钳位见原式 |
| 40 / A | `backend/app/core/config.py:890`<br>document_distillation_max_input_tokens | int(os.getenv('DOCUMENT_DISTILLATION_MAX_INPUT_TOKENS', '180000')) | `880b755d1` / `880b755d1` | ENV DOCUMENT_DISTILLATION_MAX_INPUT_TOKENS；硬钳位见原式 |
| 41 / H | `backend/app/core/config.py:891`<br>document_distillation_unit_output_tokens | int(os.getenv('DOCUMENT_DISTILLATION_UNIT_OUTPUT_TOKENS', '2500')) | `880b755d1` / `880b755d1` | ENV DOCUMENT_DISTILLATION_UNIT_OUTPUT_TOKENS；硬钳位见原式 |
| 42 / C | `backend/app/core/config.py:892`<br>document_distillation_max_node_calls | int(os.getenv('DOCUMENT_DISTILLATION_MAX_NODE_CALLS', '4')) | `8f093931b` / `8f093931b` | ENV DOCUMENT_DISTILLATION_MAX_NODE_CALLS；硬钳位见原式 |
| 43 / I | `backend/app/core/config.py:893`<br>document_distillation_max_verified_quote_chars | int(os.getenv('DOCUMENT_DISTILLATION_MAX_VERIFIED_QUOTE_CHARS', '1600')) | `8f093931b` / `8f093931b` | ENV DOCUMENT_DISTILLATION_MAX_VERIFIED_QUOTE_CHARS；硬钳位见原式 |
| 44 / I | `backend/app/core/config.py:894`<br>document_distillation_max_structure_units | int(os.getenv('DOCUMENT_DISTILLATION_MAX_STRUCTURE_UNITS', '256')) | `8f093931b` / `8f093931b` | ENV DOCUMENT_DISTILLATION_MAX_STRUCTURE_UNITS；硬钳位见原式 |
| 45 / E | `backend/app/core/config.py:895`<br>document_distillation_worker_timeout_seconds | int(os.getenv('DOCUMENT_DISTILLATION_WORKER_TIMEOUT_SECONDS', '3600')) | `880b755d1` / `880b755d1` | ENV DOCUMENT_DISTILLATION_WORKER_TIMEOUT_SECONDS；硬钳位见原式 |
| 46 / I | `backend/app/core/config.py:898`<br>pg_pool_max_size | int(os.getenv('PG_POOL_MAX_SIZE', '10')) | `59987573e` / `59987573e` | ENV PG_POOL_MAX_SIZE；硬钳位见原式 |
| 47 / I | `backend/app/core/config.py:923`<br>review_run_reaper_interval_seconds | int(os.getenv('REVIEW_RUN_REAPER_INTERVAL_SECONDS', '60')) | `f7be8b04e` / `f7be8b04e` | ENV REVIEW_RUN_REAPER_INTERVAL_SECONDS；硬钳位见原式 |
| 48 / I | `backend/app/core/config.py:924`<br>nl_authoring_alert_scan_interval_seconds | int(os.getenv('NL_AUTHORING_ALERT_SCAN_INTERVAL_SECONDS', '86400')) | `03af888c5` / `03af888c5` | ENV NL_AUTHORING_ALERT_SCAN_INTERVAL_SECONDS；硬钳位见原式 |
| 49 / D | `backend/app/core/config.py:926`<br>general_authoring_turn_budget_seconds | _bounded_float_env('GENERAL_AUTHORING_TURN_BUDGET_SECONDS', 240.0, minimum=1.0) | `508519405` / `508519405` | ENV GENERAL_AUTHORING_TURN_BUDGET_SECONDS；硬钳位见原式 |
| 50 / L | `backend/app/core/config.py:929`<br>review_run_stale_running_minutes | int(os.getenv('REVIEW_RUN_STALE_RUNNING_MINUTES', '40')) | `f7be8b04e` / `f7be8b04e` | ENV REVIEW_RUN_STALE_RUNNING_MINUTES；硬钳位见原式 |
| 51 / L | `backend/app/core/config.py:930`<br>general_run_stale_heartbeat_seconds | _bounded_float_env('GENERAL_RUN_STALE_HEARTBEAT_SECONDS', 600, minimum=60) | `af8642a9e` / `af8642a9e` | ENV GENERAL_RUN_STALE_HEARTBEAT_SECONDS；硬钳位见原式 |
| 52 / L | `backend/app/core/config.py:931`<br>review_run_stale_enqueue_minutes | int(os.getenv('REVIEW_RUN_STALE_ENQUEUE_MINUTES', '5')) | `f7be8b04e` / `f7be8b04e` | ENV REVIEW_RUN_STALE_ENQUEUE_MINUTES；硬钳位见原式 |
| 53 / I | `backend/app/core/config.py:960`<br>studio_file_limit | os.getenv('STUDIO_FILE_LIMIT', 'false').lower() in {'1', 'true', 'yes', 'on'} | `18d8f14fb` / `18d8f14fb` | ENV STUDIO_FILE_LIMIT；硬钳位见原式 |
| 54 / I | `backend/app/core/config.py:962`<br>studio_max_files | int(os.getenv('STUDIO_MAX_FILES', '8')) | `18d8f14fb` / `18d8f14fb` | ENV STUDIO_MAX_FILES；硬钳位见原式 |
| 55 / I | `backend/app/core/config.py:974`<br>chat_max_history_messages | int(os.getenv('CHAT_MAX_HISTORY_MESSAGES', '20')) | `03c1bb824` / `03c1bb824` | ENV CHAT_MAX_HISTORY_MESSAGES；硬钳位见原式 |
| 56 / C | `backend/app/core/config.py:975`<br>chat_max_tool_rounds | int(os.getenv('CHAT_MAX_TOOL_ROUNDS', '5')) | `03c1bb824` / `03c1bb824` | ENV CHAT_MAX_TOOL_ROUNDS；硬钳位见原式 |
| 57 / A | `backend/app/core/config.py:976`<br>skill_tool_loop_max_input_tokens | int(os.getenv('SKILL_TOOL_LOOP_MAX_INPUT_TOKENS', '60000')) | `2f90fd9ce` / `2f90fd9ce` | ENV SKILL_TOOL_LOOP_MAX_INPUT_TOKENS；硬钳位见原式 |
| 58 / D | `backend/app/core/config.py:977`<br>skill_tool_loop_max_seconds | int(os.getenv('SKILL_TOOL_LOOP_MAX_SECONDS', '900')) | `2f90fd9ce` / `2f90fd9ce` | ENV SKILL_TOOL_LOOP_MAX_SECONDS；硬钳位见原式 |
| 59 / I | `backend/app/core/config.py:978`<br>skill_tool_loop_finalize_reserve_seconds | int(os.getenv('SKILL_TOOL_LOOP_FINALIZE_RESERVE_SECONDS', '120')) | `2f90fd9ce` / `2f90fd9ce` | ENV SKILL_TOOL_LOOP_FINALIZE_RESERVE_SECONDS；硬钳位见原式 |
| 60 / E | `backend/app/core/config.py:979`<br>chat_stream_timeout_seconds | int(os.getenv('CHAT_STREAM_TIMEOUT_SECONDS', '120')) | `03c1bb824` / `03c1bb824` | ENV CHAT_STREAM_TIMEOUT_SECONDS；硬钳位见原式 |
| 61 / E | `backend/app/core/config.py:994`<br>agent_runtime_provisioning_timeout_ms | int(os.getenv('AGENT_RUNTIME_PROVISIONING_TIMEOUT_MS', '30000')) | `16a42f7a5` / `16a42f7a5` | ENV AGENT_RUNTIME_PROVISIONING_TIMEOUT_MS；硬钳位见原式 |
| 62 / C | `backend/app/core/config.py:995`<br>agent_runtime_provisioning_max_prepare_attempts | int(os.getenv('AGENT_RUNTIME_PROVISIONING_MAX_PREPARE_ATTEMPTS', '3')) | `16a42f7a5` / `16a42f7a5` | ENV AGENT_RUNTIME_PROVISIONING_MAX_PREPARE_ATTEMPTS；硬钳位见原式 |
| 63 / E | `backend/app/core/config.py:998`<br>agent_runtime_start_timeout_ms | int(os.getenv('AGENT_RUNTIME_START_TIMEOUT_MS', '30000')) | `16a42f7a5` / `16a42f7a5` | ENV AGENT_RUNTIME_START_TIMEOUT_MS；硬钳位见原式 |
| 64 / I | `backend/app/core/config.py:1012`<br>tool_runtime_evidence_tokens_enabled | _parse_bool_env('TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED', False) | `d5356b827` / `d5356b827` | ENV TOOL_RUNTIME_EVIDENCE_TOKENS_ENABLED；硬钳位见原式 |
| 65 / I | `backend/app/core/config.py:1017`<br>execution_budget_shadow_enabled | _parse_bool_env('EXECUTION_BUDGET_SHADOW_ENABLED', False) | `4e9e14137` / `4e9e14137` | ENV EXECUTION_BUDGET_SHADOW_ENABLED；硬钳位见原式 |
| 66 / E | `backend/app/core/config.py:1021`<br>web_search_timeout_seconds | int(os.getenv('WEB_SEARCH_TIMEOUT_SECONDS', '10')) | `190d7c539` / `190d7c539` | ENV WEB_SEARCH_TIMEOUT_SECONDS；硬钳位见原式 |
| 67 / I | `backend/app/core/config.py:1046`<br>scheduler_max_tasks_per_user | int(os.getenv('SCHEDULER_MAX_TASKS_PER_USER', '10')) | `566480e21` / `566480e21` | ENV SCHEDULER_MAX_TASKS_PER_USER；硬钳位见原式 |
| 68 / I | `backend/app/core/config.py:1047`<br>scheduler_min_interval_seconds | int(os.getenv('SCHEDULER_MIN_INTERVAL_SECONDS', '300')) | `566480e21` / `566480e21` | ENV SCHEDULER_MIN_INTERVAL_SECONDS；硬钳位见原式 |
| 69 / E | `backend/app/core/config.py:1055`<br>sandbox_timeout_seconds | int(os.getenv('SANDBOX_TIMEOUT_SECONDS', '120')) | `6d034558c` / `6d034558c` | ENV SANDBOX_TIMEOUT_SECONDS；硬钳位见原式 |
| 70 / I | `backend/app/core/config.py:1072`<br>vlm_ocr_max_pages | int(os.getenv('VLM_OCR_MAX_PAGES', '240')) | `65058357f` / `1de669931` | ENV VLM_OCR_MAX_PAGES；硬钳位见原式 |
| 71 / E | `backend/app/core/config.py:1073`<br>vlm_ocr_timeout_seconds | int(os.getenv('VLM_OCR_TIMEOUT_SECONDS', '180')) | `65058357f` / `cc345bef7` | ENV VLM_OCR_TIMEOUT_SECONDS；硬钳位见原式 |
| 72 / E | `backend/app/core/config.py:1074`<br>vlm_ocr_retry_local_timeout | _parse_bool_env('VLM_OCR_RETRY_LOCAL_TIMEOUT', True) | `c28305bc8` / `c28305bc8` | ENV VLM_OCR_RETRY_LOCAL_TIMEOUT；硬钳位见原式 |
| 73 / I | `backend/app/core/config.py:1077`<br>auth_user_tokens | os.getenv('AUTH_USER_TOKENS', '').strip() | `8abfa4e97` / `8abfa4e97` | ENV AUTH_USER_TOKENS；硬钳位见原式 |
| 74 / I | `backend/app/core/general_authoring_limits.py:2`<br>AUTHORING_MAX_MESSAGE_CHARS | 32000 | `f7c8fc075` / `f7c8fc075` | 无独立技能/模型覆盖；代码/宿主定义 |
| 75 / J | `backend/app/document_distillation_worker.py:146`<br>max_jobs | 1 | `880b755d1` / `880b755d1` | 无独立技能/模型覆盖；代码/宿主定义 |
| 76 / J | `backend/app/document_distillation_worker.py:147`<br>job_timeout | get_settings().document_distillation_worker_timeout_seconds | `880b755d1` / `880b755d1` | 无独立技能/模型覆盖；代码/宿主定义 |
| 77 / I | `backend/app/graph/nodes/run_skill_reasoning.py:108`<br>MAX_RULES_PER_LLM_CALL | 8 | `59987573e` / `59987573e` | 无独立技能/模型覆盖；代码/宿主定义 |
| 78 / H | `backend/app/graph/nodes/run_skill_reasoning.py:109`<br>MAX_RECOVERY_FINDINGS_PER_REVIEW | 8 | `d9b9e905e` / `d9b9e905e` | 无独立技能/模型覆盖；代码/宿主定义 |
| 79 / I | `backend/app/graph/nodes/run_skill_reasoning.py:112`<br>_split_large_groups.max_per_call | MAX_RULES_PER_LLM_CALL | `59987573e（组合/行来源）` / `59987573e` | 函数调用/声明参数；宿主可钳位 |
| 80 / C | `backend/app/graph/nodes/strategy_review.py:22`<br>_MAX_REVISION_ROUNDS | 2 | `5fc53c1ad` / `5fc53c1ad` | 无独立技能/模型覆盖；代码/宿主定义 |
| 81 / F | `backend/app/graph/retrieval_context_budget.py:9`<br>MAX_MODEL_PARENT_CONTEXTS | 4 | `c9dc1f036` / `c9dc1f036` | 无独立技能/模型覆盖；代码/宿主定义 |
| 82 / F | `backend/app/graph/retrieval_context_budget.py:10`<br>MAX_MODEL_PARENT_CONTEXT_TOKENS | 3200 | `c9dc1f036` / `c9dc1f036` | 无独立技能/模型覆盖；代码/宿主定义 |
| 83 / F | `backend/app/graph/retrieval_context_budget.py:11`<br>MAX_RETRIEVAL_CANDIDATES | 36 | `c9dc1f036` / `c9dc1f036` | 无独立技能/模型覆盖；代码/宿主定义 |
| 84 / F | `backend/app/graph/retrieval_context_budget.py:12`<br>MAX_MODEL_CHILD_EVIDENCE | 12 | `c9dc1f036` / `c9dc1f036` | 无独立技能/模型覆盖；代码/宿主定义 |
| 85 / F | `backend/app/graph/retrieval_context_budget.py:18`<br>bound_parent_contexts.max_parents | MAX_MODEL_PARENT_CONTEXTS | `c9dc1f036（组合/行来源）` / `c9dc1f036` | 函数调用/声明参数；宿主可钳位 |
| 86 / H | `backend/app/graph/retrieval_context_budget.py:19`<br>bound_parent_contexts.max_tokens | MAX_MODEL_PARENT_CONTEXT_TOKENS | `c9dc1f036（组合/行来源）` / `c9dc1f036` | 函数调用/声明参数；宿主可钳位 |
| 87 / I | `backend/app/kb_worker.py:524`<br>max_jobs | 2 | `be36d8828` / `be36d8828` | 无独立技能/模型覆盖；代码/宿主定义 |
| 88 / E | `backend/app/kb_worker.py:525`<br>job_timeout | 1800 | `be36d8828` / `be36d8828` | 无独立技能/模型覆盖；代码/宿主定义 |
| 89 / H | `backend/app/llm/chat_stream.py:218`<br>stream_chat_completion_to_target.max_tokens | 2000 | `16a42f7a5（组合/行来源）` / `16a42f7a5` | 函数调用/声明参数；宿主可钳位 |
| 90 / H | `backend/app/llm/chat_stream.py:554`<br>stream_chat_completion_exact.max_tokens | 2000 | `16a42f7a5（组合/行来源）` / `16a42f7a5` | 函数调用/声明参数；宿主可钳位 |
| 91 / H | `backend/app/llm/chat_stream.py:575`<br>stream_chat_completion.max_tokens | 2000 | `16a42f7a5（组合/行来源）` / `16a42f7a5` | 函数调用/声明参数；宿主可钳位 |
| 92 / I | `backend/app/llm/client.py:240`<br>inline | explicit_budgets = { | `5bf0d6f15（组合/行来源）` / `5bf0d6f15` | 无独立技能/模型覆盖；代码/宿主定义 |
| 93 / I | `backend/app/llm/client.py:263`<br>inline | "extract_patient_facts": 1200, | `4b0817495（组合/行来源）` / `4b0817495` | 无独立技能/模型覆盖；代码/宿主定义 |
| 94 / I | `backend/app/llm/client.py:1581`<br>_compact_text.max_len | 120 | `7fc4435ce（组合/行来源）` / `7fc4435ce` | 函数调用/声明参数；宿主可钳位 |
| 95 / M | `backend/app/llm/provider_quota.py:21`<br>COOLDOWN_SECONDS | 60 | `d321fd8b8` / `d321fd8b8` | 无独立技能/模型覆盖；代码/宿主定义 |
| 96 / M | `backend/app/llm/provider_quota.py:107`<br>__init__.probe_seconds | 600 | `d321fd8b8（组合/行来源）` / `d321fd8b8` | 函数调用/声明参数；宿主可钳位 |
| 97 / I | `backend/app/llm/registry_runtime.py:48`<br>_CHART_QC_INPATIENT_V2 | 'chart_qc_inpatient_v2' | `b77bf7794` / `b77bf7794` | 无独立技能/模型覆盖；代码/宿主定义 |
| 98 / H | `backend/app/llm/registry_runtime.py:56`<br>_VISIBLE_OUTPUT_RECOVERY_FLOOR | 256 | `1882ec10a` / `1882ec10a` | 无独立技能/模型覆盖；代码/宿主定义 |
| 99 / H | `backend/app/llm/registry_runtime.py:57`<br>_VISIBLE_OUTPUT_RECOVERY_CAP | 8192 | `1882ec10a` / `1882ec10a` | 无独立技能/模型覆盖；代码/宿主定义 |
| 100 / I | `backend/app/patient_record_worker.py:28`<br>max_jobs | 1 | `b33a9516b` / `b33a9516b` | 无独立技能/模型覆盖；代码/宿主定义 |
| 101 / E | `backend/app/patient_record_worker.py:29`<br>job_timeout | JOB_SECONDS | `b33a9516b` / `b33a9516b` | 无独立技能/模型覆盖；代码/宿主定义 |
| 102 / I | `backend/app/patient_record_worker.py:44`<br>max_jobs | get_settings().patient_record_fact_max_jobs | `b33a9516b` / `b33a9516b` | 无独立技能/模型覆盖；代码/宿主定义 |
| 103 / E | `backend/app/patient_record_worker.py:45`<br>job_timeout | JOB_SECONDS | `b33a9516b` / `b33a9516b` | 无独立技能/模型覆盖；代码/宿主定义 |
| 104 / I | `backend/app/scheduled_worker.py:344`<br>max_jobs | 2 | `566480e21` / `566480e21` | 无独立技能/模型覆盖；代码/宿主定义 |
| 105 / E | `backend/app/scheduled_worker.py:345`<br>job_timeout | 1800 | `566480e21` / `566480e21` | 无独立技能/模型覆盖；代码/宿主定义 |
| 106 / I | `backend/app/schemas/general_authoring.py:174`<br>inline | if not 200 <= max_tokens <= 4096: | `415e98905（组合/行来源）` / `415e98905` | 无独立技能/模型覆盖；代码/宿主定义 |
| 107 / I | `backend/app/schemas/general_authoring.py:241`<br>inline | bundle_files: list[BundleFile] = Field(default_factory=list, max_length=32) | `415e98905（组合/行来源）` / `415e98905` | 无独立技能/模型覆盖；代码/宿主定义 |
| 108 / C | `backend/app/services/agent_controlled_excerpt_contract_service.py:54`<br>LEGACY_MAX_MODEL_ROUNDS | 4 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 109 / I | `backend/app/services/agent_controlled_excerpt_contract_service.py:55`<br>LEGACY_MAX_TOOL_ACTIONS | 4 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 110 / C | `backend/app/services/agent_controlled_excerpt_contract_service.py:56`<br>MAX_MODEL_ROUNDS | 8 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 111 / I | `backend/app/services/agent_controlled_excerpt_contract_service.py:57`<br>MAX_TOOL_ACTIONS | 8 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 112 / I | `backend/app/services/agent_controlled_excerpt_contract_service.py:58`<br>MAX_READING_ACTIONS | 7 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 113 / I | `backend/app/services/agent_controlled_excerpt_contract_service.py:59`<br>MAX_SOURCE_TEXT_BYTES | 24000 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 114 / B | `backend/app/services/agent_controlled_excerpt_contract_service.py:60`<br>MAX_CUMULATIVE_MODEL_INPUT_BYTES | 96000 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 115 / C | `backend/app/services/agent_controlled_excerpt_contract_service.py:61`<br>DOCTOR_MAX_MODEL_ROUNDS | 16 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 116 / I | `backend/app/services/agent_controlled_excerpt_contract_service.py:62`<br>DOCTOR_MAX_TOOL_ACTIONS | 16 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 117 / I | `backend/app/services/agent_controlled_excerpt_contract_service.py:63`<br>DOCTOR_MAX_READING_ACTIONS | 12 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 118 / I | `backend/app/services/agent_controlled_excerpt_contract_service.py:64`<br>DOCTOR_MAX_SOURCE_TEXT_BYTES | 48000 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 119 / A | `backend/app/services/agent_controlled_excerpt_contract_service.py:68`<br>DOCTOR_MAX_SINGLE_MODEL_INPUT_BYTES | 192000 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 120 / L | `backend/app/services/agent_default_tool_executor_service.py:199`<br>claim_agent_runtime_tool_job.lease_seconds | 60 | `5f467372b（组合/行来源）` / `5f467372b` | 函数调用/声明参数；宿主可钳位 |
| 121 / E | `backend/app/services/agent_default_tool_spec_service.py:415`<br>_timeout_ms | run_skill=1800000ms; sandbox tools=clamp(SANDBOX_TIMEOUT_SECONDS*1000,1000,1800000); all others=30000ms | `5f467372b` / `5f467372b` | 仅sandbox随ENV；quote/run_skill硬上限 |
| 122 / E | `backend/app/services/agent_input_measurement_client.py:27`<br>__init__.timeout_seconds | 3.0 | `d5b800cd3（组合/行来源）` / `d5b800cd3` | 函数调用/声明参数；宿主可钳位 |
| 123 / H | `backend/app/services/agent_model_gateway_service.py:52`<br>DEFAULT_AGENT_MAX_TOKENS | 16384 | `da89d6fc1` / `da89d6fc1` | 无独立技能/模型覆盖；代码/宿主定义 |
| 124 / E | `backend/app/services/agent_runtime_async_tool_service.py:24`<br>_DEADLINE_CLOCK_SKEW_TOLERANCE | timedelta(seconds=1) | `9399d9a49` / `9399d9a49` | 无独立技能/模型覆盖；代码/宿主定义 |
| 125 / L | `backend/app/services/agent_runtime_async_tool_service.py:33`<br>_HOST_TERMINAL_INPUT_BUDGET_KEY | '_host_terminal_input_budget' | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 126 / L | `backend/app/services/agent_runtime_async_tool_service.py:308`<br>reconcile_async_tool_jobs.limit | 100 | `5f467372b（组合/行来源）` / `5f467372b` | 函数调用/声明参数；宿主可钳位 |
| 127 / E | `backend/app/services/agent_runtime_node_client.py:28`<br>__init__.timeout_seconds | 10.0 | `16a42f7a5（组合/行来源）` / `16a42f7a5` | 函数调用/声明参数；宿主可钳位 |
| 128 / L | `backend/app/services/agent_runtime_node_client.py:149`<br>committed_messages.limit | 100 | `5f467372b（组合/行来源）` / `5f467372b` | 函数调用/声明参数；宿主可钳位 |
| 129 / I | `backend/app/services/agent_runtime_phase6_host_service.py:20`<br>CAPABILITY_STATE_KEYS | frozenset({'schema_version', 'enabled', 'phase', 'current_round', 'pending_round', 'delivered_round', 'pending_candidates', 'delivered_candidates', 'frozen_target', 'terminal', 'terminal_reason', 'decision_path_committed', 'capability_executed', 'capability_outcome', 'first_child_skill_id', 'capability_retryable', 'capability_failure_code', 'unavailable_matches_seen'}) | `5f467372b` / `5f467372b` | 无独立技能/模型覆盖；代码/宿主定义 |
| 130 / C | `backend/app/services/agent_runtime_phase6_host_service.py:47`<br>COMPOSABLE_PARENT_MAX_MODEL_ATTEMPTS | 48 | `a1c7dfaf7` / `a1c7dfaf7` | 无独立技能/模型覆盖；代码/宿主定义 |
| 131 / A | `backend/app/services/agent_runtime_phase6_host_service.py:48`<br>COMPOSABLE_PARENT_MAX_SINGLE_MODEL_INPUT_BYTES | 192000 | `a1c7dfaf7` / `a1c7dfaf7` | 无独立技能/模型覆盖；代码/宿主定义 |
| 132 / I | `backend/app/services/agent_runtime_phase6_host_service.py:153`<br>default_orchestration_state.max_child_runs | 2 | `5f467372b（组合/行来源）` / `5f467372b` | 函数调用/声明参数；宿主可钳位 |
| 133 / K | `backend/app/services/batch_check_service.py:20`<br>CHILD_SECONDS | 300 | `9911d9ac6` / `9911d9ac6` | 无独立技能/模型覆盖；代码/宿主定义 |
| 134 / K | `backend/app/services/batch_check_service.py:21`<br>CONTROL_SECONDS | 600 | `9911d9ac6` / `9911d9ac6` | 无独立技能/模型覆盖；代码/宿主定义 |
| 135 / K | `backend/app/services/batch_check_service.py:22`<br>CANCEL_GRACE_SECONDS | 5 | `9911d9ac6` / `9911d9ac6` | 无独立技能/模型覆盖；代码/宿主定义 |
| 136 / L | `backend/app/services/batch_check_service.py:23`<br>HEARTBEAT_SECONDS | 15 | `9911d9ac6` / `9911d9ac6` | 无独立技能/模型覆盖；代码/宿主定义 |
| 137 / L | `backend/app/services/batch_check_service.py:24`<br>STALE_SECONDS | 60 | `9911d9ac6` / `9911d9ac6` | 无独立技能/模型覆盖；代码/宿主定义 |
| 138 / K | `backend/app/services/batch_check_service.py:25`<br>CHILD_TIMEOUT_CODE | 'workflow_batch_child_still_running' | `0a17e2e1f` / `0a17e2e1f` | 无独立技能/模型覆盖；代码/宿主定义 |
| 139 / I | `backend/app/services/deep_agent_tool_runtime_service.py:156`<br>_WRITE_FILE_MAX_CHARS | 256 * 1024 | `1c6aed676` / `1c6aed676` | 无独立技能/模型覆盖；代码/宿主定义 |
| 140 / I | `backend/app/services/deep_agent_tool_runtime_service.py:157`<br>_READ_FILE_MAX_CHARS | 12000 | `1c6aed676` / `1c6aed676` | 无独立技能/模型覆盖；代码/宿主定义 |
| 141 / I | `backend/app/services/deep_agent_tool_runtime_service.py:158`<br>_MAX_LIST_ENTRIES | 200 | `1c6aed676` / `1c6aed676` | 无独立技能/模型覆盖；代码/宿主定义 |
| 142 / I | `backend/app/services/deep_agent_tool_runtime_service.py:159`<br>_MAX_PROTOCOL_ERRORS | 2 | `1c6aed676` / `1c6aed676` | 无独立技能/模型覆盖；代码/宿主定义 |
| 143 / H | `backend/app/services/deep_agent_tool_runtime_service.py:160`<br>_MAX_RECOVERY_CONTINUATION_RETRIES | 2 | `7a8a6298e` / `7a8a6298e` | 无独立技能/模型覆盖；代码/宿主定义 |
| 144 / I | `backend/app/services/deep_agent_tool_runtime_service.py:164`<br>_MAX_FINAL_GATE_RETRIES | 2 | `06304ece7` / `06304ece7` | 无独立技能/模型覆盖；代码/宿主定义 |
| 145 / I | `backend/app/services/deep_agent_tool_runtime_service.py:165`<br>CAPABILITY_DISCOVERY_REQUIRED_CODE | 'capability_discovery_required' | `8fb706bfe` / `8fb706bfe` | 无独立技能/模型覆盖；代码/宿主定义 |
| 146 / I | `backend/app/services/deep_agent_tool_runtime_service.py:169`<br>CAPABILITY_DISCOVERY_REFINABLE_CODES | frozenset({'capability_discovery_truncated', 'capability_discovery_empty', 'capability_discovery_unavailable'}) | `8fb706bfe` / `8fb706bfe` | 无独立技能/模型覆盖；代码/宿主定义 |
| 147 / I | `backend/app/services/deep_agent_tool_runtime_service.py:176`<br>CAPABILITY_DISCOVERY_REFINEMENT_EVENT | 'capability_discovery_refinement' | `8fb706bfe` / `8fb706bfe` | 无独立技能/模型覆盖；代码/宿主定义 |
| 148 / H | `backend/app/services/deep_agent_tool_runtime_service.py:194`<br>_TOOL_RUNTIME_DEFAULT_MAX_TOKENS | 4000 | `1c6aed676` / `1c6aed676` | 无独立技能/模型覆盖；代码/宿主定义 |
| 149 / H | `backend/app/services/deep_agent_tool_runtime_service.py:195`<br>_CONSTRAINED_HTML_MAX_TOKENS | 3000 | `1c6aed676` / `1c6aed676` | 无独立技能/模型覆盖；代码/宿主定义 |
| 150 / H | `backend/app/services/deep_agent_tool_runtime_service.py:198`<br>_PATIENT_RECORD_REPORT_MAX_TOKENS | 16384 | `c5b27bbd2` / `f3a0044cf` | 无独立技能/模型覆盖；代码/宿主定义 |
| 151 / C | `backend/app/services/deep_agent_tool_runtime_service.py:199`<br>_MAX_CONSTRAINED_STALL_ROUNDS | 3 | `1c6aed676` / `1c6aed676` | 无独立技能/模型覆盖；代码/宿主定义 |
| 152 / C | `backend/app/services/deep_agent_tool_runtime_service.py:201`<br>_MAX_CONSTRAINED_PREWRITE_ROUNDS | 3 | `1c6aed676` / `1c6aed676` | 无独立技能/模型覆盖；代码/宿主定义 |
| 153 / D | `backend/app/services/deep_agent_tool_runtime_service.py:202`<br>_EXECUTE_COMMAND_MAX_SECONDS | 30 | `076686988` / `076686988` | 无独立技能/模型覆盖；代码/宿主定义 |
| 154 / I | `backend/app/services/deep_agent_tool_runtime_service.py:3382`<br>_read_yibao_runtime_json.max_chars | 512 * 1024 | `c761920f3（组合/行来源）` / `c761920f3` | 函数调用/声明参数；宿主可钳位 |
| 155 / I | `backend/app/services/deep_agent_tool_runtime_service.py:3436`<br>_read_ecl_runtime_json.max_chars | 6 * 1024 * 1024 | `fc6bb241a（组合/行来源）` / `fc6bb241a` | 函数调用/声明参数；宿主可钳位 |
| 156 / C | `backend/app/services/deep_agent_tool_runtime_service.py:3732`<br>max_steps | _resolve_tool_runtime_max_steps(agent_policy) | `1c6aed676` / `0705b06d9` | 技能配置；仍受父预算/硬上限 |
| 157 / C | `backend/app/services/deep_agent_tool_runtime_service.py:4156`<br>max_steps | min(max_steps, record_input.plan['limits']['max_outer_model_attempts']) | `1c6aed676` / `cf8eec08f` | 无独立技能/模型覆盖；代码/宿主定义 |
| 158 / C | `backend/app/services/deep_agent_tool_runtime_service.py:4250`<br>loop_budget.max_attempts | 5 | `3dd29b8bc（组合/行来源）` / `3dd29b8bc` | 无独立技能/模型覆盖；代码/宿主定义 |
| 159 / C | `backend/app/services/deep_agent_tool_runtime_service.py:5279`<br>_MAX_REPEATED_CALLS | 5 | `0fa55194a` / `0fa55194a` | 无独立技能/模型覆盖；代码/宿主定义 |
| 160 / J | `backend/app/services/document_distillation_pipeline.py:69`<br>MAX_TABLE_SCOPE_CALLS | 12 | `9c3bf9da4` / `9c3bf9da4` | 无独立技能/模型覆盖；代码/宿主定义 |
| 161 / J | `backend/app/services/document_distillation_pipeline.py:70`<br>MAX_SCOPE_VALIDATION_REPAIR_CALLS | 3 | `7598b72cc` / `4ae54bdce` | 无独立技能/模型覆盖；代码/宿主定义 |
| 162 / J | `backend/app/services/document_distillation_pipeline.py:1379`<br>_scope_unit_user_content.max_calls | 4 | `9c3bf9da4（组合/行来源）` / `9c3bf9da4` | 函数调用/声明参数；宿主可钳位 |
| 163 / I | `backend/app/services/document_rag_answerability_runtime.py:31`<br>ANSWERABILITY_NETWORK_BUDGET_RESERVE_SECONDS | 0.5 | `4026d3323` / `4026d3323` | 无独立技能/模型覆盖；代码/宿主定义 |
| 164 / F | `backend/app/services/document_retrieval_gateway.py:59`<br>MAX_CANDIDATE_BUDGET | 36 | `c9dc1f036` / `c9dc1f036` | 无独立技能/模型覆盖；代码/宿主定义 |
| 165 / F | `backend/app/services/document_retrieval_gateway.py:60`<br>MAX_PROVIDER_RECALL_BUDGET | 90 | `5a450314c` / `5a450314c` | 无独立技能/模型覆盖；代码/宿主定义 |
| 166 / F | `backend/app/services/document_retrieval_gateway.py:61`<br>MAX_CONTEXT_TOKEN_BUDGET | 3200 | `c9dc1f036` / `c9dc1f036` | 无独立技能/模型覆盖；代码/宿主定义 |
| 167 / E | `backend/app/services/document_retrieval_gateway.py:62`<br>DEFAULT_RETRIEVAL_DEADLINE_SECONDS | 3.5 | `1c0d63c9a` / `1c0d63c9a` | 无独立技能/模型覆盖；代码/宿主定义 |
| 168 / E | `backend/app/services/document_retrieval_gateway.py:63`<br>MAX_RETRIEVAL_DEADLINE_SECONDS | 8.0 | `c9dc1f036` / `1c0d63c9a` | 无独立技能/模型覆盖；代码/宿主定义 |
| 169 / F | `backend/app/services/document_retrieval_gateway.py:68`<br>MIN_PROVIDER_START_BUDGET_SECONDS | 1.9 | `c9dc1f036` / `c9dc1f036` | 无独立技能/模型覆盖；代码/宿主定义 |
| 170 / F | `backend/app/services/document_retrieval_gateway.py:73`<br>MIN_LEXICAL_PROVIDER_START_BUDGET_SECONDS | 0.1 | `f86a07614` / `f86a07614` | 无独立技能/模型覆盖；代码/宿主定义 |
| 171 / E | `backend/app/services/document_retrieval_gateway.py:172`<br>_PG_TIMEOUT_RE | re.compile('^\\s*(\\d+(?:\\.\\d+)?)\\s*(ms\|s\|min\|h\|d)?\\s*$', re.I) | `c9dc1f036` / `c9dc1f036` | 无独立技能/模型覆盖；代码/宿主定义 |
| 172 / F | `backend/app/services/document_retrieval_gateway.py:189`<br>STRUCTURAL_HYDRATION_RESERVE_SECONDS | 2.0 | `f84a3a07b` / `f84a3a07b` | 无独立技能/模型覆盖；代码/宿主定义 |
| 173 / F | `backend/app/services/document_retrieval_gateway.py:2014`<br>_expand_parent_contexts.max_expanded_parents | 4 | `c9dc1f036（组合/行来源）` / `c9dc1f036` | 函数调用/声明参数；宿主可钳位 |
| 174 / F | `backend/app/services/document_retrieval_gateway.py:2690`<br>search.candidate_budget | 36 | `c9dc1f036（组合/行来源）` / `c9dc1f036` | 函数调用/声明参数；宿主可钳位 |
| 175 / F | `backend/app/services/document_retrieval_gateway.py:2691`<br>search.context_token_budget | 3200 | `c9dc1f036（组合/行来源）` / `c9dc1f036` | 函数调用/声明参数；宿主可钳位 |
| 176 / F | `backend/app/services/document_retrieval_gateway.py:3196`<br>fetch_evidence.literal_limit | 0 | `2fc5cc3d0（组合/行来源）` / `2fc5cc3d0` | 函数调用/声明参数；宿主可钳位 |
| 177 / H | `backend/app/services/document_source_limited_explanation_service.py:51`<br>REVIEW_MAX_OUTPUT_TOKENS | 16384 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 178 / C | `backend/app/services/document_source_limited_explanation_service.py:56`<br>REVIEW_MAX_ATTEMPTS | 1 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 179 / I | `backend/app/services/document_source_limited_explanation_service.py:57`<br>MAX_SEGMENTS | 6 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 180 / I | `backend/app/services/document_source_limited_explanation_service.py:58`<br>MAX_EVIDENCE_REFS_PER_SEGMENT | 4 | `58bc2a436` / `58bc2a436` | 无独立技能/模型覆盖；代码/宿主定义 |
| 181 / I | `backend/app/services/document_source_limited_explanation_service.py:70`<br>MAX_SEGMENT_CHARS | 1200 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 182 / I | `backend/app/services/document_source_limited_explanation_service.py:71`<br>MAX_TOTAL_CHARS | 4000 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 183 / I | `backend/app/services/document_source_quote_publication_service.py:38`<br>MAX_MODEL_VISIBLE_UNITS | 5 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 184 / I | `backend/app/services/document_source_quote_publication_service.py:39`<br>MAX_SELECTED_UNITS | 4 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 185 / C | `backend/app/services/document_source_quote_publication_service.py:40`<br>MAX_MODEL_CALLS | 3 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 186 / I | `backend/app/services/document_source_quote_publication_service.py:41`<br>MAX_MODEL_INPUT_TOKENS | 16000 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 187 / C | `backend/app/services/document_source_quote_publication_service.py:42`<br>NATIVE_MAX_MODEL_CALLS | 4 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 188 / C | `backend/app/services/document_source_quote_publication_service.py:43`<br>NATIVE_BOUNDED_MAX_MODEL_CALLS | 8 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 189 / C | `backend/app/services/document_source_quote_publication_service.py:45`<br>DOCTOR_TEST_MAX_MODEL_CALLS | 16 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 190 / I | `backend/app/services/document_source_quote_publication_service.py:56`<br>STATUS_BUDGET_EXHAUSTED | 'budget_exhausted' | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 191 / G | `backend/app/services/document_source_reading_service.py:25`<br>MAX_QUERY_UNITS | 5 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 192 / G | `backend/app/services/document_source_reading_service.py:26`<br>MAX_FIND_UNITS | 8 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 193 / G | `backend/app/services/document_source_reading_service.py:27`<br>MAX_OPEN_UNITS | 4 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 194 / G | `backend/app/services/document_source_reading_service.py:28`<br>MAX_FIND_KEYWORD_BYTES | 256 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 195 / G | `backend/app/services/document_source_reading_service.py:29`<br>MAX_QUERY_BYTES | 12000 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 196 / L | `backend/app/services/document_source_reading_service.py:30`<br>MAX_FIND_PREVIEW_BYTES | 4000 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 197 / G | `backend/app/services/document_source_reading_service.py:31`<br>MAX_OPEN_BYTES | 12000 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 198 / G | `backend/app/services/document_source_reading_service.py:32`<br>MAX_BROWSE_UNITS | 8 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 199 / G | `backend/app/services/document_source_reading_service.py:33`<br>MAX_BROWSE_BYTES | 12000 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 200 / G | `backend/app/services/document_source_reading_service.py:34`<br>MAX_SMALL_DOCUMENT_UNITS | 8 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 201 / G | `backend/app/services/document_source_reading_service.py:35`<br>MAX_SMALL_DOCUMENT_BYTES | 24000 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 202 / G | `backend/app/services/document_source_reading_service.py:36`<br>MAX_TURN_BYTES | 24000 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 203 / G | `backend/app/services/document_source_reading_service.py:37`<br>MAX_READING_ACTIONS | 3 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 204 / L | `backend/app/services/document_source_reading_service.py:38`<br>PER_FIND_PREVIEW_BYTES | 768 | `2fc5cc3d0` / `2fc5cc3d0` | 无独立技能/模型覆盖；代码/宿主定义 |
| 205 / G | `backend/app/services/document_source_reading_service.py:459`<br>prepare_query_read.max_units | MAX_QUERY_UNITS | `c068e334d（组合/行来源）` / `c068e334d` | 函数调用/声明参数；宿主可钳位 |
| 206 / G | `backend/app/services/document_source_reading_service.py:773`<br>find_bound_units.max_units | MAX_FIND_UNITS | `58bc2a436（组合/行来源）` / `58bc2a436` | 函数调用/声明参数；宿主可钳位 |
| 207 / G | `backend/app/services/document_source_reading_service.py:1005`<br>read_bound_parent_siblings.reserve_actions | 0 | `94a64d575（组合/行来源）` / `94a64d575` | 函数调用/声明参数；宿主可钳位 |
| 208 / G | `backend/app/services/document_source_reading_service.py:1006`<br>read_bound_parent_siblings.reserve_bytes | 0 | `94a64d575（组合/行来源）` / `94a64d575` | 函数调用/声明参数；宿主可钳位 |
| 209 / G | `backend/app/services/document_source_reading_service.py:1148`<br>__init__.max_bytes | MAX_BROWSE_BYTES | `b5fad94dd（组合/行来源）` / `b5fad94dd` | 函数调用/声明参数；宿主可钳位 |
| 210 / G | `backend/app/services/document_source_reading_service.py:1148`<br>__init__.max_members | MAX_BROWSE_UNITS | `b5fad94dd（组合/行来源）` / `b5fad94dd` | 函数调用/声明参数；宿主可钳位 |
| 211 / I | `backend/app/services/general_agent_runtime_service.py:35`<br>_EXECUTION_STDERR_EXCERPT_CHARS | 2000 | `c675af9c1` / `c675af9c1` | 无独立技能/模型覆盖；代码/宿主定义 |
| 212 / H | `backend/app/services/general_agent_runtime_service.py:36`<br>_EXECUTION_RECOVERY_MAX_TOKENS | 4096 | `c675af9c1` / `c675af9c1` | 无独立技能/模型覆盖；代码/宿主定义 |
| 213 / H | `backend/app/services/general_agent_runtime_service.py:37`<br>_ENVELOPE_RECOVERY_MAX_TOKENS | 8192 | `1882ec10a` / `1882ec10a` | 无独立技能/模型覆盖；代码/宿主定义 |
| 214 / I | `backend/app/services/general_agent_runtime_service.py:40`<br>_EMPTY_ENVELOPE_BUDGET_RECOVERABLE | frozenset({'truncated', 'reasoning_only'}) | `e1f58d9fb` / `e1f58d9fb` | 无独立技能/模型覆盖；代码/宿主定义 |
| 215 / I | `backend/app/services/general_agent_runtime_service.py:399`<br>_CONTEXT_CHAR_LIMIT | 48000 | `8207c6c8a` / `8207c6c8a` | 无独立技能/模型覆盖；代码/宿主定义 |
| 216 / L | `backend/app/services/general_agent_runtime_service.py:695`<br>janitor_cleanup_stale.max_age_hours | 2 | `6d034558c（组合/行来源）` / `6d034558c` | 函数调用/声明参数；宿主可钳位 |
| 217 / C | `backend/app/services/general_agent_runtime_service.py:782`<br>max_steps | agent_policy.get('max_steps', 60) | `6d034558c` / `c5d95309c` | 技能配置；仍受父预算/硬上限 |
| 218 / H | `backend/app/services/general_agent_runtime_service.py:817`<br>default_llm_max_tokens | 2048 | `062209027` / `062209027` | 无独立技能/模型覆盖；代码/宿主定义 |
| 219 / I | `backend/app/services/general_agent_runtime_service.py:1066`<br>SAFETY_CAP | max_steps * 2 + 10 | `8207c6c8a` / `8207c6c8a` | 无独立技能/模型覆盖；代码/宿主定义 |
| 220 / I | `backend/app/services/general_agent_runtime_service.py:1972`<br>_bounded_stderr_excerpt.max_chars | _EXECUTION_STDERR_EXCERPT_CHARS | `c675af9c1（组合/行来源）` / `c675af9c1` | 函数调用/声明参数；宿主可钳位 |
| 221 / I | `backend/app/services/general_authoring_agent_service.py:376`<br>inline | return MAX_TOP_LEVEL_NODES + MAX_TOP_LEVEL_EDGES + _V2_TURN_OVERHEAD_CALLS | `11ce5d409（组合/行来源）` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 222 / C | `backend/app/services/general_authoring_agent_service.py:380`<br>_V2_TURN_OVERHEAD_CALLS | 4 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 223 / I | `backend/app/services/general_authoring_agent_service.py:404`<br>inline | _V2_TOOL_DESCRIPTIONS = { | `11ce5d409（组合/行来源）` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 224 / I | `backend/app/services/general_authoring_agent_service.py:498`<br>inline | budget_seconds: float \| None = None, | `508519405（组合/行来源）` / `508519405` | 无独立技能/模型覆盖；代码/宿主定义 |
| 225 / L | `backend/app/services/general_authoring_draft_store.py:13`<br>AUTHORING_DRAFT_TTL_SECONDS | 24 * 60 * 60 | `415e98905` / `415e98905` | 无独立技能/模型覆盖；代码/宿主定义 |
| 226 / L | `backend/app/services/general_authoring_draft_store.py:14`<br>AUTHORING_APPLY_LEASE_SECONDS | 120 | `415e98905` / `415e98905` | 无独立技能/模型覆盖；代码/宿主定义 |
| 227 / L | `backend/app/services/general_authoring_draft_store.py:15`<br>AUTHORING_SESSION_TTL_SECONDS | 24 * 60 * 60 | `415e98905` / `415e98905` | 无独立技能/模型覆盖；代码/宿主定义 |
| 228 / L | `backend/app/services/general_authoring_draft_store.py:16`<br>AUTHORING_MAX_TURNS | 20 | `415e98905` / `415e98905` | 无独立技能/模型覆盖；代码/宿主定义 |
| 229 / I | `backend/app/services/general_authoring_session_service.py:1199`<br>AUTHORING_HISTORY_TOKEN_BUDGET | 40000 | `f7c8fc075` / `f7c8fc075` | 无独立技能/模型覆盖；代码/宿主定义 |
| 230 / I | `backend/app/services/general_task_service.py:192`<br>_MAX_LIMIT | 200 | `cc580cf87` / `cc580cf87` | 无独立技能/模型覆盖；代码/宿主定义 |
| 231 / L | `backend/app/services/general_task_service.py:500`<br>janitor_cleanup_stale_general_runs.max_age_hours | 2 | `1c6aed676（组合/行来源）` / `1c6aed676` | 函数调用/声明参数；宿主可钳位 |
| 232 / I | `backend/app/services/general_task_service.py:599`<br>list_general_skills.limit | _DEFAULT_LIMIT | `6d034558c（组合/行来源）` / `6d034558c` | 函数调用/声明参数；宿主可钳位 |
| 233 / E | `backend/app/services/general_task_service.py:3296`<br>_SKILL_EMBED_TIMEOUT | 1.5 | `befa4363d` / `befa4363d` | 无独立技能/模型覆盖；代码/宿主定义 |
| 234 / C | `backend/app/services/general_task_service.py:3428`<br>_DEFAULT_MAX_TOOL_ROUNDS | 30 | `c335e6a2f` / `f88bee206` | 无独立技能/模型覆盖；代码/宿主定义 |
| 235 / I | `backend/app/services/general_task_service.py:3429`<br>_MAX_TOOL_CALL_PROTOCOL_ERRORS | 2 | `7a8a6298e` / `7a8a6298e` | 无独立技能/模型覆盖；代码/宿主定义 |
| 236 / I | `backend/app/services/general_task_service.py:4491`<br>inline | request_timeout = max(settings.llm_timeout_seconds, 360) if patient_record_run_id else settings.llm_timeout_seconds | `f3a0044cf（组合/行来源）` / `f3a0044cf` | 引用Settings；是否ENV见对应定义 |
| 237 / D | `backend/app/services/general_workflow_runtime.py:25`<br>WORKFLOW_TIMEOUT_SECONDS | 600 | `415e98905` / `415e98905` | 无独立技能/模型覆盖；代码/宿主定义 |
| 238 / I | `backend/app/services/general_workflow_v2_executors.py:67`<br>MAX_RETRIEVAL_TEXT_CHARS | 60000 | `11ce5d409` / `f3a0044cf` | 无独立技能/模型覆盖；代码/宿主定义 |
| 239 / I | `backend/app/services/general_workflow_v2_executors.py:69`<br>MAX_HIT_EXCERPT_CHARS | MAX_KB_CHUNK_CHARS | `11ce5d409` / `f3a0044cf` | 无独立技能/模型覆盖；代码/宿主定义 |
| 240 / I | `backend/app/services/general_workflow_v2_executors.py:70`<br>MAX_DOCUMENT_TEXT_CHARS | 16000 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 241 / L | `backend/app/services/general_workflow_v2_executors.py:71`<br>MAX_TRACE_TEXT_CHARS | 400 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 242 / L | `backend/app/services/general_workflow_v2_executors.py:72`<br>MAX_TRACE_HITS | 10 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 243 / L | `backend/app/services/general_workflow_v2_executors.py:73`<br>MAX_TRACE_ITEMS | 20 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 244 / I | `backend/app/services/general_workflow_v2_executors.py:74`<br>MAX_DOCUMENT_LIST_FILES | 50 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 245 / I | `backend/app/services/general_workflow_v2_executors.py:334`<br>_summary_text.limit | MAX_TRACE_TEXT_CHARS | `11ce5d409（组合/行来源）` / `11ce5d409` | 函数调用/声明参数；宿主可钳位 |
| 246 / I | `backend/app/services/general_workflow_v2_executors.py:1827`<br>CHILD_CANCEL_POLL_SECONDS | 1.0 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 247 / I | `backend/app/services/general_workflow_v2_registry.py:106`<br>MAX_TOP_LEVEL_NODES | 20 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 248 / I | `backend/app/services/general_workflow_v2_registry.py:107`<br>MAX_TOP_LEVEL_EDGES | 40 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 249 / I | `backend/app/services/general_workflow_v2_registry.py:108`<br>MAX_ITERATION_BODY_NODES | 10 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 250 / I | `backend/app/services/general_workflow_v2_registry.py:109`<br>MAX_ITERATION_ITEMS | 50 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 251 / I | `backend/app/services/general_workflow_v2_registry.py:110`<br>MAX_ITERATION_CONCURRENCY | 4 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 252 / C | `backend/app/services/general_workflow_v2_registry.py:111`<br>MAX_NODE_EXECUTIONS | 500 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 253 / I | `backend/app/services/general_workflow_v2_registry.py:112`<br>MAX_VALUE_PATH_DEPTH | 8 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 254 / D | `backend/app/services/general_workflow_v2_registry.py:113`<br>MAX_RUN_SECONDS | 600 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 255 / I | `backend/app/services/general_workflow_v2_registry.py:432`<br>inline | "max_tokens": {"kind": "integer", "required": True, "minimum": 200, "maximum": 16384}, | `42e282850（组合/行来源）` / `42e282850` | 无独立技能/模型覆盖；代码/宿主定义 |
| 256 / I | `backend/app/services/general_workflow_v2_runtime.py:63`<br>MAX_PARALLEL_NODES | 4 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 257 / I | `backend/app/services/general_workflow_v2_runtime.py:66`<br>_POLL_SECONDS | 0.05 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 258 / I | `backend/app/services/general_workflow_v2_runtime.py:71`<br>CANCEL_PROBE_INTERVAL_SECONDS | 1.0 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 259 / D | `backend/app/services/general_workflow_v2_runtime.py:76`<br>NODE_TIMEOUT_SECONDS | {'start_input': 30, 'document_extract': 120, 'grounded_structure_extract': 180, 'knowledge_retrieval': 120, 'llm': 360, 'template_transform': 30, 'list_operator': 30, 'skill': 300, 'condition': 30, 'merge': 30, 'iteration': MAX_RUN_SECONDS, 'external_action': 60, 'output': 30} | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 260 / L | `backend/app/services/general_workflow_v2_runtime.py:107`<br>MAX_RESUME_OUTPUT_BYTES | 32 * 1024 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 261 / D | `backend/app/services/general_workflow_v2_runtime.py:144`<br>CODE_NODE_TIMEOUT | 'workflow_node_timeout' | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 262 / I | `backend/app/services/general_workflow_v2_runtime.py:145`<br>CODE_BUDGET_EXCEEDED | 'workflow_run_budget_exceeded' | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 263 / I | `backend/app/services/kb_fast_answer_service.py:82`<br>MAX_QUESTION_BYTES | 128 * 1024 | `8561722e6` / `8561722e6` | 无独立技能/模型覆盖；代码/宿主定义 |
| 264 / I | `backend/app/services/kb_fast_answer_service.py:83`<br>MAX_RECENT_CONTEXT_CHARS | 4000 | `8561722e6` / `8561722e6` | 无独立技能/模型覆盖；代码/宿主定义 |
| 265 / I | `backend/app/services/kb_fast_answer_service.py:84`<br>MAX_CANDIDATES | 8 | `8561722e6` / `8561722e6` | 无独立技能/模型覆盖；代码/宿主定义 |
| 266 / I | `backend/app/services/kb_fast_answer_service.py:85`<br>RETRIEVAL_CANDIDATE_BUDGET | 18 | `8561722e6` / `8561722e6` | 无独立技能/模型覆盖；代码/宿主定义 |
| 267 / I | `backend/app/services/kb_fast_answer_service.py:86`<br>SERVED_EXCERPT_CHARS | 600 | `92c07f8da` / `92c07f8da` | 无独立技能/模型覆盖；代码/宿主定义 |
| 268 / E | `backend/app/services/managed_external_connection_service.py:50`<br>CONNECT_TIMEOUT_SECONDS | 5.0 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 269 / E | `backend/app/services/managed_external_connection_service.py:51`<br>TOTAL_TIMEOUT_SECONDS | 30.0 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 270 / I | `backend/app/services/managed_external_connection_service.py:52`<br>MAX_RESPONSE_BYTES | 2 * 1024 * 1024 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 271 / I | `backend/app/services/managed_external_connection_service.py:58`<br>MAX_OPERATIONS_PER_CONNECTION | 50 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 272 / I | `backend/app/services/managed_external_connection_service.py:59`<br>MAX_REQUEST_FIELDS | 30 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 273 / I | `backend/app/services/managed_external_connection_service.py:60`<br>MAX_RESPONSE_FIELDS | 30 | `11ce5d409` / `11ce5d409` | 无独立技能/模型覆盖；代码/宿主定义 |
| 274 / I | `backend/app/services/material_blocks/contracts.py:65`<br>inline | if type(v) is not int or not 0 <= v <= LIMITS[k]: fail('over_budget:' + k) | `0e53a440f（组合/行来源）` / `0e53a440f` | material_plan可收紧；≤平台默认 |
| 275 / I | `backend/app/services/material_blocks/registry.py:57`<br>record.medications.max_chars | 24000 | `0e53a440f（组合/行来源）` / `0e53a440f` | material_plan可收紧；≤平台默认 |
| 276 / I | `backend/app/services/material_blocks/registry.py:65`<br>record.basics.max_chars | 6000 | `c5b27bbd2（组合/行来源）` / `c5b27bbd2` | material_plan可收紧；≤平台默认 |
| 277 / I | `backend/app/services/material_blocks/registry.py:68`<br>record.diagnoses.max_chars | 6000 | `0e53a440f（组合/行来源）` / `0e53a440f` | material_plan可收紧；≤平台默认 |
| 278 / I | `backend/app/services/material_blocks/registry.py:71`<br>record.procedures.max_chars | 6000 | `0e53a440f（组合/行来源）` / `0e53a440f` | material_plan可收紧；≤平台默认 |
| 279 / I | `backend/app/services/material_blocks/registry.py:74`<br>record.key_labs.max_chars | 10000 | `0e53a440f（组合/行来源）` / `0e53a440f` | material_plan可收紧；≤平台默认 |
| 280 / I | `backend/app/services/material_blocks/registry.py:80`<br>record.original_pages.max_chars | 16000 | `0e53a440f（组合/行来源）` / `0e53a440f` | material_plan可收紧；≤平台默认 |
| 281 / I | `backend/app/services/material_blocks/registry.py:87`<br>knowledge.topic_search.max_chars | 42000 | `f3a0044cf（组合/行来源）` / `f3a0044cf` | material_plan可收紧；≤平台默认 |
| 282 / I | `backend/app/services/material_blocks/registry.py:94`<br>compute.medication_math.max_chars | 2000 | `fded68785（组合/行来源）` / `fded68785` | material_plan可收紧；≤平台默认 |
| 283 / I | `backend/app/services/material_blocks/run_budget.py:8`<br>LIMITS | dict(max_supplement_rounds=2, max_supplement_calls=4, max_calls_per_round=2, max_qa_calls=1, max_kb_queries_total=3, max_prompt_tokens=48000, max_total_prompt_tokens=360000, max_outer_model_attempts=5, max_model_attempts_total=12, max_qa_model_attempts=6, max_run_seconds=900, stop_supplement_seconds=720, max_prefetch_seconds=45, max_prefetch_responses=128, max_prepared_chars=1000000) | `0e53a440f` / `0e53a440f` | material_plan可收紧；≤平台默认 |
| 284 / I | `backend/app/services/material_blocks/run_budget.py:53`<br>prefetch.chars | 0 | `0e53a440f（组合/行来源）` / `0e53a440f` | material_plan可收紧；≤平台默认 |
| 285 / C | `backend/app/services/material_blocks/skill_input.py:113`<br>loop_budget.max_attempts | min(self.budget.limits['max_model_attempts_total'], max(8, self.budget.limits['max_outer_model_attempts'])) | `178b707e6（组合/行来源）` / `562e9911d` | material_plan可收紧；≤平台默认 |
| 286 / G | `backend/app/services/patient_record_output_budget.py:10`<br>BUDGETS | {'patient_record_overview': 4000, 'prepare_record_materials': 8000, **{name: 8000 for name in ('patient_record_list_records', 'patient_record_medication_list', 'patient_record_search', 'patient_record_read_original', 'patient_record_qa')}} | `e2509e8ca` / `562e9911d` | 无独立技能/模型覆盖；代码/宿主定义 |
| 287 / G | `backend/app/services/patient_record_output_budget.py:14`<br>OUTPUT_LIMITS | ContextVar('patient_record_output_limits', default={}) | `562e9911d` / `562e9911d` | 无独立技能/模型覆盖；代码/宿主定义 |
| 288 / L | `backend/app/services/patient_record_processing.py:28`<br>LEASE_SECONDS | 960 | `b33a9516b` / `b33a9516b` | 无独立技能/模型覆盖；代码/宿主定义 |
| 289 / I | `backend/app/services/patient_record_processing.py:29`<br>JOB_SECONDS | 900 | `b33a9516b` / `b33a9516b` | 无独立技能/模型覆盖；代码/宿主定义 |
| 290 / I | `backend/app/services/patient_record_processing.py:30`<br>MAX_RETRIES | 2 | `b33a9516b` / `b33a9516b` | 无独立技能/模型覆盖；代码/宿主定义 |
| 291 / I | `backend/app/services/patient_record_processing.py:88`<br>backfill_missing_parse_runs.limit | 5 | `b33a9516b（组合/行来源）` / `b33a9516b` | 函数调用/声明参数；宿主可钳位 |
| 292 / I | `backend/app/services/patient_record_qa_service.py:19`<br>GLOBAL_BUDGET | (17, 192000, 66000, 300) | `b33a9516b` / `b33a9516b` | 无独立技能/模型覆盖；代码/宿主定义 |
| 293 / I | `backend/app/services/patient_record_qa_service.py:20`<br>LIMITS | {'expand': (1, 4000, 2000), 'select': (2, 13000, 4000), 'extract': (4, 11500, 4000), 'compose': (1, 16000, 6000), 'followup': (2, 6000, 2000), 'follow_extract': (2, 12000, 4000), 'verify': (4, 24000, 4000)} | `b33a9516b` / `b33a9516b` | 无独立技能/模型覆盖；代码/宿主定义 |
| 294 / G | `backend/app/services/patient_record_sourceqa_reading.py:51`<br>inline | raise ValueError('PATIENT_RECORD_SOURCEQA_DEADLINE_SECONDS_INVALID') | `b33a9516b（组合/行来源）` / `b33a9516b` | 无独立技能/模型覆盖；代码/宿主定义 |
| 295 / G | `backend/app/services/patient_record_sourceqa_reading.py:126`<br>inline | if limit:kwargs['deadline_monotonic']=min(deadline,time.monotonic()+float(limit)) | `b33a9516b（组合/行来源）` / `b33a9516b` | 无独立技能/模型覆盖；代码/宿主定义 |
| 296 / I | `backend/app/services/ppi_review_workflow.py:10`<br>MAX_ITEMS | 60 | `316f4313a` / `316f4313a` | 无独立技能/模型覆盖；代码/宿主定义 |
| 297 / K | `backend/app/services/record_per_object_fanout.py:19`<br>MAX_OBJECTS | 50 | `cf8eec08f` / `cf8eec08f` | 无独立技能/模型覆盖；代码/宿主定义 |
| 298 / I | `backend/app/services/skill_normalizer/llm_budget.py:9`<br>_BUDGET_VERSION | 1 | `121dd6bce` / `121dd6bce` | 无独立技能/模型覆盖；代码/宿主定义 |
| 299 / I | `backend/app/services/skill_normalizer/llm_budget.py:25`<br>_BUDGET_CATEGORIES | (BudgetCategory(category='preprocessing', label='预处理', counted_tasks=('extract_patient_facts', 'extract_segment_facts')), BudgetCategory(category='reasoning', label='推理', counted_tasks=('skill_reasoning', 'run_reasoning_units', 'assess_medication_finding', 'rerank_evidence', 'strategy_review'), max_logical_calls=20, max_attempts=30), BudgetCategory(category='reporting', label='报告', counted_tasks=('generate_report',), max_logical_calls=3, max_attempts=5), BudgetCategory(category='uncategorized', label='未归类', counted_tasks=())) | `121dd6bce` / `121dd6bce` | 无独立技能/模型覆盖；代码/宿主定义 |
| 300 / I | `backend/app/services/source_qa_contract.py:24`<br>CAPTION_NAVIGATION_POLICY | 'source-qa-caption-navigation/v1' | `0ee2b4946` / `0ee2b4946` | 无独立技能/模型覆盖；代码/宿主定义 |
| 301 / C | `backend/app/services/source_qa_contract.py:37`<br>MAX_CALLS | 3 | `8cb2d3e3a` / `8cb2d3e3a` | 无独立技能/模型覆盖；代码/宿主定义 |
| 302 / I | `backend/app/services/source_qa_contract.py:38`<br>MAX_BYTES | 24000 | `8cb2d3e3a` / `8cb2d3e3a` | 无独立技能/模型覆盖；代码/宿主定义 |
| 303 / E | `backend/app/services/source_qa_contract.py:39`<br>DEADLINE_SECONDS | 360 | `8cb2d3e3a` / `2ac73619e` | 无独立技能/模型覆盖；代码/宿主定义 |
| 304 / I | `backend/app/services/source_qa_contract.py:95`<br>inline | from app.core.config import get_settings | `0466f5f84（组合/行来源）` / `0466f5f84` | 无独立技能/模型覆盖；代码/宿主定义 |
| 305 / F | `backend/app/services/source_qa_retrieval_policy.py:142`<br>admit_objects.limit | 5 | `35903f10f（组合/行来源）` / `35903f10f` | 函数调用/声明参数；宿主可钳位 |
| 306 / I | `backend/app/services/source_qa_service.py:178`<br>prepare_tables.reserve_read_actions | 0 | `8c2cb9a44（组合/行来源）` / `8c2cb9a44` | 函数调用/声明参数；宿主可钳位 |
| 307 / I | `backend/app/services/source_qa_service.py:761`<br>inline | budget = ReadingBudget(max_total_bytes=frozen["max_read_bytes"], max_actions=3) | `8cb2d3e3a（组合/行来源）` / `8cb2d3e3a` | 见读取链；不等于模型能力覆盖 |
| 308 / I | `backend/app/services/source_qa_service.py:829`<br>inline | tools=None, temperature=0.1, max_tokens=4096, | `8cb2d3e3a（组合/行来源）` / `8cb2d3e3a` | 无独立技能/模型覆盖；代码/宿主定义 |
| 309 / I | `backend/app/services/table_prescription_material.py:21`<br>MAX_ROWS | 5000 | `37905b3bd` / `37905b3bd` | 无独立技能/模型覆盖；代码/宿主定义 |
| 310 / I | `backend/app/services/table_prescription_material.py:22`<br>MAX_COLUMNS | 256 | `37905b3bd` / `37905b3bd` | 无独立技能/模型覆盖；代码/宿主定义 |
| 311 / I | `backend/app/services/table_prescription_material.py:23`<br>MAX_MEDICATIONS | 100 | `37905b3bd` / `37905b3bd` | 无独立技能/模型覆盖；代码/宿主定义 |
| 312 / I | `backend/app/services/table_review_result_contract.py:36`<br>TEXT_RUNAWAY_GUARD_CHARS | 2000 | `42e282850` / `42e282850` | 无独立技能/模型覆盖；代码/宿主定义 |
| 313 / I | `backend/app/services/table_review_service.py:18`<br>TABLE_ITEM_SECONDS | 480 | `42e282850` / `42e282850` | 无独立技能/模型覆盖；代码/宿主定义 |
| 314 / I | `backend/app/services/tool_loop_budget.py:13`<br>ACTIVE_TOOL_LOOP_BUDGET | ContextVar('native_tool_loop_budget', default=None) | `2f90fd9ce` / `2f90fd9ce` | 无独立技能/模型覆盖；代码/宿主定义 |
| 315 / I | `backend/app/services/tool_loop_budget.py:39`<br>inline | class ToolLoopBudget: | `2f90fd9ce（组合/行来源）` / `2f90fd9ce` | 无独立技能/模型覆盖；代码/宿主定义 |
| 316 / I | `backend/app/services/tool_loop_budget.py:42`<br>inline | self.started = self.clock() if started is None else started | `2f90fd9ce（组合/行来源）` / `2f90fd9ce` | 无独立技能/模型覆盖；代码/宿主定义 |
| 317 / A | `backend/app/services/tool_loop_budget.py:43`<br>self.max_input | int(_positive(getattr(settings, 'skill_tool_loop_max_input_tokens', None), 60000)) | `2f90fd9ce` / `2f90fd9ce` | 引用Settings；是否ENV见对应定义 |
| 318 / D | `backend/app/services/tool_loop_budget.py:44`<br>self.max_seconds | _positive(getattr(settings, 'skill_tool_loop_max_seconds', None), 900) | `2f90fd9ce` / `2f90fd9ce` | 引用Settings；是否ENV见对应定义 |
| 319 / B | `backend/app/services/tool_loop_budget.py:51`<br>self.max_total_input,self.max_attempts | None | `178b707e6` / `178b707e6` | 无独立技能/模型覆盖；代码/宿主定义 |
| 320 / I | `backend/app/services/tool_runtime/assets/tool_runtime_helper.py:43`<br>MAX_REQUEST_BYTES | 2 * 1024 * 1024 | `140af99be` / `140af99be` | 无独立技能/模型覆盖；代码/宿主定义 |
| 321 / I | `backend/app/services/tool_runtime/assets/tool_runtime_helper.py:44`<br>MAX_JSON_FILE_BYTES | 4 * 1024 * 1024 | `140af99be` / `140af99be` | 无独立技能/模型覆盖；代码/宿主定义 |
| 322 / I | `backend/app/services/tool_runtime/assets/tool_runtime_helper.py:45`<br>MAX_ROWS_HARD | 100 | `140af99be` / `140af99be` | 无独立技能/模型覆盖；代码/宿主定义 |
| 323 / I | `backend/app/services/tool_runtime/assets/tool_runtime_helper.py:46`<br>MAX_FIELD_CHARS_HARD | 1000 | `140af99be` / `140af99be` | 无独立技能/模型覆盖；代码/宿主定义 |
| 324 / I | `backend/app/services/tool_runtime/assets/tool_runtime_helper.py:47`<br>MAX_ERRORS_HARD | 50 | `140af99be` / `140af99be` | 无独立技能/模型覆盖；代码/宿主定义 |
| 325 / I | `backend/app/services/tool_runtime/assets/tool_runtime_helper.py:48`<br>MAX_RESPONSE_CHARS | 220000 | `140af99be` / `140af99be` | 无独立技能/模型覆盖；代码/宿主定义 |
| 326 / I | `backend/app/services/tool_runtime/assets/tool_runtime_helper.py:83`<br>_read_json.max_bytes | MAX_REQUEST_BYTES | `140af99be（组合/行来源）` / `140af99be` | 函数调用/声明参数；宿主可钳位 |
| 327 / I | `backend/app/services/tool_runtime/bound_document_input.py:39`<br>inline | loop_budget.max_input = min(loop_budget.max_input, limits['max_prompt_tokens']) | `a7055e253（组合/行来源）` / `a7055e253` | 技能plan可收紧；取min |
| 328 / I | `backend/app/services/tool_runtime/bound_document_input.py:40`<br>inline | loop_budget.max_seconds = min(loop_budget.max_seconds, limits['max_run_seconds']) | `a7055e253（组合/行来源）` / `a7055e253` | 技能plan可收紧；取min |
| 329 / I | `backend/app/services/tool_runtime/bound_document_input.py:41`<br>inline | loop_budget.max_total_input = min(loop_budget.max_total_input or limits['max_total_prompt_tokens'], | `a7055e253（组合/行来源）` / `a7055e253` | 技能plan可收紧；取min |
| 330 / I | `backend/app/services/tool_runtime/bound_document_input.py:45`<br>inline | loop_budget.max_attempts = limits['max_model_attempts_total'] | `cf8eec08f（组合/行来源）` / `cf8eec08f` | 技能plan可收紧；取min |
| 331 / I | `backend/app/services/tool_runtime/file_tools.py:23`<br>_HELPER_RESPONSE_MAX_CHARS | 256 * 1024 | `140af99be` / `140af99be` | 无独立技能/模型覆盖；代码/宿主定义 |
| 332 / E | `backend/app/services/tool_runtime/file_tools.py:24`<br>_HELPER_EXECUTE_TIMEOUT_SECONDS | 30 | `140af99be` / `140af99be` | 无独立技能/模型覆盖；代码/宿主定义 |
| 333 / I | `backend/app/services/tool_runtime/kb_delivery.py:2`<br>MAX_KB_CHUNK_CHARS | 4000 | `f3a0044cf` / `f3a0044cf` | 无独立技能/模型覆盖；代码/宿主定义 |
| 334 / I | `backend/app/services/tool_runtime/kb_delivery.py:6`<br>render_chunk.max_chars | MAX_KB_CHUNK_CHARS | `d98a0ec2c（组合/行来源）` / `d98a0ec2c` | 函数调用/声明参数；宿主可钳位 |
| 335 / E | `backend/app/services/tool_runtime/network_safety.py:14`<br>CONNECT_TIMEOUT_SECONDS | 5 | `50c9ec10e` / `50c9ec10e` | 无独立技能/模型覆盖；代码/宿主定义 |
| 336 / E | `backend/app/services/tool_runtime/network_safety.py:15`<br>READ_TIMEOUT_SECONDS | 15 | `50c9ec10e` / `50c9ec10e` | 无独立技能/模型覆盖；代码/宿主定义 |
| 337 / M | `backend/app/services/tool_runtime/network_safety.py:16`<br>MAX_REDIRECTS | 3 | `50c9ec10e` / `50c9ec10e` | 无独立技能/模型覆盖；代码/宿主定义 |
| 338 / M | `backend/app/services/tool_runtime/network_safety.py:17`<br>MAX_RESPONSE_BYTES | 1024 * 1024 | `50c9ec10e` / `50c9ec10e` | 无独立技能/模型覆盖；代码/宿主定义 |
| 339 / M | `backend/app/services/tool_runtime/network_safety.py:18`<br>MAX_EXTRACTED_TEXT | 20000 | `50c9ec10e` / `50c9ec10e` | 无独立技能/模型覆盖；代码/宿主定义 |
| 340 / M | `backend/app/services/tool_runtime/network_safety.py:19`<br>MAX_TITLE_CHARS | 200 | `50c9ec10e` / `50c9ec10e` | 无独立技能/模型覆盖；代码/宿主定义 |
| 341 / M | `backend/app/services/tool_runtime/network_safety.py:238`<br>fetch_public_url.max_redirects | MAX_REDIRECTS | `50c9ec10e（组合/行来源）` / `50c9ec10e` | 函数调用/声明参数；宿主可钳位 |
| 342 / M | `backend/app/services/tool_runtime/network_safety.py:239`<br>fetch_public_url.max_response_bytes | MAX_RESPONSE_BYTES | `50c9ec10e（组合/行来源）` / `50c9ec10e` | 函数调用/声明参数；宿主可钳位 |
| 343 / I | `backend/app/services/tool_runtime/orchestration_tools.py:21`<br>CAPABILITY_SELECTION_OUTPUT | '请选择一个能力继续。' | `37c42cdcb` / `37c42cdcb` | 无独立技能/模型覆盖；代码/宿主定义 |
| 344 / I | `backend/app/services/tool_runtime/orchestration_tools.py:29`<br>_MAX_LIST_LIMIT | 50 | `89b104cb3` / `89b104cb3` | 无独立技能/模型覆盖；代码/宿主定义 |
| 345 / A | `backend/app/services/tool_runtime/orchestration_tools.py:30`<br>_MAX_INPUT_CHARS | 24000 | `89b104cb3` / `89b104cb3` | 无独立技能/模型覆盖；代码/宿主定义 |
| 346 / I | `backend/app/services/tool_runtime/orchestration_tools.py:31`<br>_MAX_CHILD_ERROR_CHARS | 500 | `c675af9c1` / `c675af9c1` | 无独立技能/模型覆盖；代码/宿主定义 |
| 347 / I | `backend/app/services/tool_runtime/orchestration_tools.py:46`<br>CAPABILITY_DISCOVERY_MAX_CANDIDATES | 20 | `e1f58d9fb` / `e1f58d9fb` | 无独立技能/模型覆盖；代码/宿主定义 |
| 348 / I | `backend/app/services/tool_runtime/orchestration_tools.py:52`<br>_CAPABILITY_DISCOVERY_FETCH_PAGE_SIZE | 10000 | `2ab0007e1` / `2ab0007e1` | 无独立技能/模型覆盖；代码/宿主定义 |
| 349 / I | `backend/app/services/tool_runtime/orchestration_tools.py:54`<br>CAPABILITY_CHANGE_CODE | 'capability_change_requires_user_selection' | `06304ece7` / `06304ece7` | 无独立技能/模型覆盖；代码/宿主定义 |
| 350 / I | `backend/app/services/tool_runtime/orchestration_tools.py:55`<br>CAPABILITY_ALREADY_EXECUTED_CODE | 'capability_already_executed_successfully' | `06304ece7` / `06304ece7` | 无独立技能/模型覆盖；代码/宿主定义 |
| 351 / I | `backend/app/services/tool_runtime/orchestration_tools.py:56`<br>CAPABILITY_RETRY_NOT_ALLOWED_CODE | 'capability_retry_not_allowed_config_failure' | `3a76b7ac9` / `3a76b7ac9` | 无独立技能/模型覆盖；代码/宿主定义 |
| 352 / I | `backend/app/services/tool_runtime/orchestration_tools.py:61`<br>CAPABILITY_SELECTION_TERMINAL_REASONS | frozenset({'selection_required', 'entry_shell_required', HOST_PRE_DISPATCH_SELECTION_TERMINAL_REASON}) | `81301865a` / `81301865a` | 无独立技能/模型覆盖；代码/宿主定义 |
| 353 / G | `backend/app/services/tool_runtime/read_skill_kb_section_tool.py:26`<br>MAX_CHARS | 12000 | `705028441` / `705028441` | 无独立技能/模型覆盖；代码/宿主定义 |
| 354 / F | `backend/app/services/tool_runtime/search_skill_kb_tool.py:40`<br>_DEFAULT_AGENT_PROVIDER_RECALL_BUDGET | 90 | `5a450314c` / `5a450314c` | 无独立技能/模型覆盖；代码/宿主定义 |
| 355 / F | `backend/app/services/tool_runtime/search_skill_kb_tool.py:44`<br>_MAX_MODEL_VISIBLE_EVIDENCE | 12 | `c9dc1f036` / `c9dc1f036` | 无独立技能/模型覆盖；代码/宿主定义 |
| 356 / F | `backend/app/services/tool_runtime/search_skill_kb_tool.py:45`<br>_MAX_MODEL_VISIBLE_PARENT_CONTEXT_CHARS | 800 | `6b85d0921` / `6b85d0921` | 无独立技能/模型覆盖；代码/宿主定义 |
| 357 / I | `backend/app/services/user_table_review.py:24`<br>MAX_ITEMS | 60 | `46e0806bb` / `46e0806bb` | 无独立技能/模型覆盖；代码/宿主定义 |
| 358 / I | `backend/app/services/user_table_review.py:158`<br>inline | 'item_count':len(material['objects']), 'budget_seconds':len(material['objects'])*480+600, | `46e0806bb（组合/行来源）` / `46e0806bb` | 无独立技能/模型覆盖；代码/宿主定义 |
| 359 / I | `backend/app/services/user_table_review.py:547`<br>inline | item_ctx.table_item_deadline=time.monotonic()+480 | `46e0806bb（组合/行来源）` / `46e0806bb` | 无独立技能/模型覆盖；代码/宿主定义 |
| 360 / D | `backend/app/services/user_table_review.py:547`<br>item_ctx.table_item_deadline | time.monotonic() + 480 | `46e0806bb（组合/行来源）` / `46e0806bb` | 无独立技能/模型覆盖；代码/宿主定义 |
| 361 / I | `backend/app/services/user_table_review.py:661`<br>inline | check=check, tick=tick, timeout_seconds=480) | `258bd3e98（组合/行来源）` / `258bd3e98` | 无独立技能/模型覆盖；代码/宿主定义 |
| 362 / I | `backend/app/services/workflow_item_dispatch.py:22`<br>dispatch_items.grace_seconds | 10 | `258bd3e98（组合/行来源）` / `258bd3e98` | 函数调用/声明参数；宿主可钳位 |
| 363 / I | `backend/app/services/workflow_item_dispatch.py:23`<br>dispatch_items.poll_seconds | 0.05 | `30684c6fd（组合/行来源）` / `30684c6fd` | 函数调用/声明参数；宿主可钳位 |
| 364 / I | `backend/app/services/workflow_v2_iteration_store.py:8`<br>MAX_TABLE_MODEL_RESPONSE_CHARS | 65536 | `d019bd651` / `d019bd651` | 无独立技能/模型覆盖；代码/宿主定义 |
| 365 / I | `backend/app/worker.py:966`<br>max_jobs | 4 | `4b0817495` / `4b0817495` | 无独立技能/模型覆盖；代码/宿主定义 |
| 366 / E | `backend/app/worker.py:970`<br>job_timeout | 1800 | `4b0817495` / `5dc2527d6` | 无独立技能/模型覆盖；代码/宿主定义 |
| 367 / I | `frontend/src/lib/api.ts:5825`<br>inline | const timeoutMs = options.timeoutMs ?? 120_000; | `ae1a19832（组合/行来源）` / `ae1a19832` | 无独立技能/模型覆盖；代码/宿主定义 |

共 367 条定义/读取/重复实施点。正文另列task输出映射、旧QAstage tuple、材料块max_chars及最新main粗筛，避免集合定义仅给一条而隐藏内部子限额。

## 附录D. 历史commit与当时记录的目的

每行是Git提交原始标题（必要时正文目的已在第4节展开），不是本轮重新认证。没有任务实测/数字推导的标题只提供变更目的，不能据此宣称阈值合理。禁用模型的历史名字不在此目录引用或推荐。

| commit | 日期 | 原始提交目的 |
|---|---|---|
| `ae26431d7` | 2026-02-19 | feat: integrate controlled LLM layer with structured prompts and audit metadata |
| `7fc4435ce` | 2026-02-21 | feat(review): add plain-language conflict explanations from case-vs-guideline evidence |
| `4b0817495` | 2026-02-21 | feat: Add initial PostgreSQL and Qdrant data files and update the review service. |
| `9d920fa68` | 2026-02-21 | feat: advance phase1 pipeline, retrieval stack, and admin/reviewer UI flows |
| `5fc53c1ad` | 2026-02-23 | feat: add all uncommitted work — new graph nodes, guardrails, NLP, reranker, frontend components and styles |
| `59987573e` | 2026-02-24 | feat: P0-P3 architecture evolution — connection pool, Redis progress, httpx, batch reviews |
| `d9b9e905e` | 2026-02-26 | fix: Phase D/E — finding_id backfill, evidence PK namespace, coverage recovery |
| `cc580cf87` | 2026-03-04 | feat(mcp): add dynamic skill discovery tool and tests |
| `03c1bb824` | 2026-03-04 | feat: add chat feature with tailwind UI and data stream backend |
| `8abfa4e97` | 2026-03-05 | feat(auth): harden chat user isolation and propagate user context |
| `6d034558c` | 2026-03-07 | feat(skill-studio): ship deep-agent runtime flow |
| `c335e6a2f` | 2026-03-13 | feat(skill-studio): complete staged skill-creator runtime flow |
| `18d8f14fb` | 2026-03-15 | feat(skill-studio): add enhanced file picker flow |
| `8207c6c8a` | 2026-03-19 | feat: deep agent enhancement — ReAct loop, planning, chat orchestration, context compression (#17) |
| `65058357f` | 2026-03-20 | feat(kb): Step 1 — schema, system settings, and parse status migration for PDF engine upgrade |
| `566480e21` | 2026-03-20 | feat: scheduled tasks — cron/interval scheduling, CRUD API, frontend UI (#20) |
| `be36d8828` | 2026-03-20 | feat(kb): Step 3 — kb-worker isolation, async state flow, repair mechanism |
| `cc345bef7` | 2026-03-22 | feat: GLM-OCR layout_parsing integration (#41) |
| `befa4363d` | 2026-03-22 | feat: skill semantic matching + artifact slide runtime & external resource guard |
| `1c6aed676` | 2026-03-24 | Add isolated tool runtime backend for deep-agent bundle skills |
| `062209027` | 2026-03-25 | fix: sanitize leaked tool markup and harden deep agent runtime |
| `076686988` | 2026-03-25 | fix: harden tool runtime review issues |
| `f88bee206` | 2026-03-26 | fix: default skill tool 轮次上限从 5 提升到 30 |
| `0fa55194a` | 2026-04-04 | fix: chat stop button, cross-env path resolution, and sandbox loop detection (#113) |
| `f7be8b04e` | 2026-04-16 | feat: unify skill runs cutover |
| `5dc2527d6` | 2026-04-16 | fix(worker): increase arq job timeout to 30 minutes |
| `c5d95309c` | 2026-04-24 | fix(deep-agent): raise default max_steps from 12 to 60 |
| `03af888c5` | 2026-04-28 | feat(nl-authoring): V2 clinical method authoring |
| `121dd6bce` | 2026-05-02 | feat: add Phase 4 LLM budget audit aggregation |
| `b77bf7794` | 2026-05-04 | fix: apply deterministic controls to registry chat runtime |
| `ad307c4bd` | 2026-05-16 | feat: enable general file external skill adapter [skip ci] |
| `3893a678b` | 2026-05-31 | feat: add skill asset export foundation |
| `c761920f3` | 2026-05-31 | fix: harden yibao appeal external results [skip ci] |
| `5bf0d6f15` | 2026-06-04 | feat: improve chart qc 0603 map facts [skip ci] |
| `c28305bc8` | 2026-06-06 | feat: add MinerU OCR adapter |
| `fc6bb241a` | 2026-06-14 | feat(ecl): A4a deterministic G1-G6 gate + finalize hook + ref_id contract |
| `d5356b827` | 2026-06-18 | feat(harness): add tool runtime evidence tokens |
| `89b104cb3` | 2026-06-25 | feat: add default agent skill orchestration |
| `190d7c539` | 2026-06-26 | feat: add providerless web search tool |
| `50c9ec10e` | 2026-06-26 | feat: add gated web fetch tool |
| `140af99be` | 2026-06-28 | feat: add opt-in sandbox sqlite file tools |
| `880b755d1` | 2026-07-10 | feat: complete document distillation pipeline |
| `4e9e14137` | 2026-07-11 | feat(runtime): add execution budget shadow governance |
| `8f093931b` | 2026-07-11 | feat: add scope-driven document distillation |
| `0705b06d9` | 2026-07-11 | fix(runtime): raise default agent step limit (#380) |
| `7598b72cc` | 2026-07-17 | fix: reserve retries for invalid distillation output (#401) |
| `4ae54bdce` | 2026-07-17 | fix: budget table footnote extraction (#402) |
| `9c3bf9da4` | 2026-07-17 | fix: scale distillation calls for wide tables (#400) |
| `7a8a6298e` | 2026-07-22 | fix: recover malformed tool-call arguments |
| `c675af9c1` | 2026-07-23 | fix: converge imported skill runtime failures |
| `dc1815382` | 2026-07-25 | fix: harden Default Agent KB grounding (#441) |
| `e1f58d9fb` | 2026-07-26 | fix: gate capability selection and truncated responses |
| `8fb706bfe` | 2026-07-27 | fix: gate default agent capability progress |
| `3a76b7ac9` | 2026-07-31 | feat: verify child skill completion contracts |
| `06304ece7` | 2026-07-31 | feat: add continuous default agent orchestration |
| `415e98905` | 2026-08-06 | feat: add conversational skill and workflow authoring |
| `11ce5d409` | 2026-08-09 | feat: add workflow v2 and shared external operations |
| `1882ec10a` | 2026-08-10 | fix: recover visible model output |
| `2ab0007e1` | 2026-08-13 | fix: close default agent capability outcomes |
| `5a6492219` | 2026-08-13 | feat: add grounded document extraction capabilities |
| `16a42f7a5` | 2026-08-15 | feat: integrate Pi model gateway runtime phase 3 |
| `a964c182a` | 2026-08-15 | feat: add phase 5 authoring revision runtime |
| `c9dc1f036` | 2026-08-16 | feat: upgrade document RAG retrieval |
| `5f467372b` | 2026-08-16 | feat: integrate Pi agent runtime phase 6 |
| `1de669931` | 2026-08-17 | fix: allow batched OCR for long clinical PDFs |
| `f86a07614` | 2026-08-18 | fix: restore multi-channel document QA (#499) |
| `9399d9a49` | 2026-08-18 | merge: integrate latest main into Pi runtime |
| `6b85d0921` | 2026-08-18 | fix: preserve parent context in document qa (#501) |
| `da89d6fc1` | 2026-08-19 | fix: prevent truncated Pi agent completions (#513) |
| `1c0d63c9a` | 2026-08-19 | fix: harden default agent retrieval and pi status [skip ci] |
| `02e6b0a16` | 2026-08-24 | feat: show conservative evidence preview for unanswered document RAG |
| `4026d3323` | 2026-08-25 | feat: harden document RAG answerability runtime |
| `5a450314c` | 2026-08-28 | fix: improve default agent kb recall coverage |
| `8561722e6` | 2026-08-30 | feat: add direct KB fast answer service |
| `92c07f8da` | 2026-08-30 | fix: refine fast answer source eligibility and conflicts |
| `009199643` | 2026-08-31 | fix: stabilize fast answer terminal release |
| `2ec8b8f7a` | 2026-09-01 | feat: replay release-validated KB fast answers |
| `37c42cdcb` | 2026-09-03 | fix: derive inline and dedicated capability actions |
| `81301865a` | 2026-09-04 | fix: preserve capability selection controls through finalization |
| `2fc5cc3d0` | 2026-09-09 | feat: integrate controlled medical knowledge answers |
| `a1c7dfaf7` | 2026-09-10 | fix: bound composable completion finalization |
| `c068e334d` | 2026-09-13 | fix: preserve verified cross-page reading and host-bound review identities [skip ci] |
| `d5b800cd3` | 2026-09-15 | fix: route worker input measurement through backend [skip ci] |
| `58bc2a436` | 2026-09-16 | fix: preserve evidence through JSON review and reading recovery [skip ci] |
| `b5fad94dd` | 2026-09-20 | feat(chat): integrate scoped source delivery and host-owned notices |
| `8cb2d3e3a` | 2026-09-22 | feat(chat): add bounded read-only source QA candidate |
| `0466f5f84` | 2026-09-22 | fix: freeze common source QA reserves with scoped probe reuse |
| `8c2cb9a44` | 2026-09-22 | fix: bound source QA retrieval degradation and internal access |
| `6f6f18c6d` | 2026-09-24 | feat: configure local and remote reranking from admin settings |
| `35903f10f` | 2026-09-25 | fix: preserve top reranked source QA evidence at admission |
| `94a64d575` | 2026-09-25 | fix: keep source QA names and sibling reads bound to evidence |
| `f84a3a07b` | 2026-09-29 | fix: reduce lexical scoring and enforce nested retrieval deadlines (NOT READY) (#579) |
| `0ee2b4946` | 2026-09-29 | fix: preserve source QA table reads across verified captions |
| `b33a9516b` | 2026-09-29 | feat: patient record platform phases 1-2 (records center + record Q&A) |
| `508519405` | 2026-09-30 | fix: make capability authoring work on qwen3.8-27b and drop Workflow V1 authoring |
| `e2509e8ca` | 2026-10-02 | feat: patient-record tool output budget and page-level original reading (phase 3) |
| `c5b27bbd2` | 2026-10-03 | fix: distinct-first materials, per-round re-fit, longer report output, draft-check trace (L7 findings) |
| `0e53a440f` | 2026-10-03 | feat: material blocks, prefetch-then-judge and bounded run budget for encounter skills (line 1 L1-L4) |
| `fded68785` | 2026-10-04 | refactor: medication arithmetic becomes a declared catalog block; domain hints travel with their blocks |
| `316f4313a` | 2026-10-04 | feat: PPI review S3+S4 — V2 wiring, table profile ledger, save/continue/cost; supply-days qn and single-use vials |
| `37905b3bd` | 2026-10-04 | feat: PPI review S1+S2 — table prescription material, supply days, per-prescription result contract and checklist content |
| `9911d9ac6` | 2026-10-04 | feat: batch item ledger, failure isolation, formal continue/cancel and long-batch budget (batch S3+S4) |
| `42e282850` | 2026-10-05 | fix: PPI run-3 regression — drop per-verdict char limits (2000-char soft guard), host applicability for oral diluent/adult pediatric, clopidogrel-only DDI coverage; 16384 output budget with measured 360s/480s timeouts |
| `f3a0044cf` | 2026-10-05 | fix: L7 budgets from measured limits (48k input, 360k cumulative, 900s, 16384 report) with required facts kept ahead of optional material; KB hits delivered whole with a 4000-char marked guard; skill 0.3.5 |
| `d321fd8b8` | 2026-10-05 | fix: stop batches on provider quota/arrearage instead of retrying; 60s shared circuit; Chinese resume prompt; audit keeps provider error code |
| `d019bd651` | 2026-10-05 | fix: PPI guideline receipts carry origin run; numbered [G] citations; grouped retrieval; full item response kept in ledger |
| `f7c8fc075` | 2026-10-05 | fix: authoring assistant keeps full requirements — no silent 2000-char/16-message/20-blocker cuts; token-budgeted history with omission marker; 32000-char message guard |
| `0a17e2e1f` | 2026-10-06 | fix: batch child wait budget derives from the frozen child's own runtime budget; a timed-out record is marked not completed while the batch saves the rest |
| `af8642a9e` | 2026-10-07 | fix: general runs cancellable; heartbeat-based orphan reaper; KB worker health checks real queue; English label identity; MinerU header/footer misroles no longer drop body pages |
| `562e9911d` | 2026-10-07 | fix(S3): reserve re-read budget in default pack, page record search, compress delivered history, 7 loop rounds; tolerant single-JSON report and needs-manual fallback on format failure |
| `178b707e6` | 2026-10-07 | feat(converge S3): record checks use a default material pack plus on-demand reading in the same skill tool loop, shared budget and common exit; old published versions unchanged |
| `705028441` | 2026-10-07 | feat: organize bound documents into a table with host Excel export (no runtime upload, no sandbox xlsx); read_skill_kb_section continues reading a section in document order; per-row evidence check, fake/undelivered → 需人工 |
| `258bd3e98` | 2026-10-07 | feat(converge S4): workflow reduced to generic steps (input, call skill, group/per-item, summarize, output); shared per-item scheduler for record and table batches; shared readable Chinese export |
| `d98a0ec2c` | 2026-10-07 | fix: record skills no longer drop every guideline hit (label identity gate read the wrong id); KB text trimmed to budget with an explicit note instead of emptied |
| `46e0806bb` | 2026-10-07 | feat: user-authored table review route — generic mapping/grouping, per-object execution of the user's skill instructions with bound KB tools, citation check (unsupported problem → manual), dynamic Excel export; fixed PPI flow unchanged |
| `2f90fd9ce` | 2026-10-07 | fix: skill tool loops keep input within budget and always finalize — no-tool final answer on input/round/time limits, compact older tool results keeping sources and cited text, explicit failure instead of empty success |
| `30684c6fd` | 2026-10-08 | fix(per-object): isolate object failures in the parent scheduler; siblings continue; correctable tool-argument errors return to the model |
| `a7055e253` | 2026-10-08 | feat(record merge step2): shared document delivery observer/compactor and host receipt windows for bound_document_v1; record-specific delivery set and attempt envelope retired on the new path; old versions unchanged |
| `3dd29b8bc` | 2026-10-08 | fix(document sections): main range delivered once before the first turn, slim per-section prompt, ≤4 model calls per section; frozen columns enforced; saved rows kept with real completion states; preview cancel cascades to children; work estimate before first child call |
| `cf8eec08f` | 2026-10-08 | feat: record checks per medication object (bound_document_items_per_object_v1) — each object runs the same exact skill version in an isolated child, default concurrency 3, failure isolation/retry, aggregated and sealed as check_items/v1; older contracts unchanged |
| `ae1a19832` | 2026-10-09 | feat(content-release): general skill release page wiring and PPI end-to-end acceptance kit (PR5) |
| `2ac73619e` | 2026-10-09 | fix(source-qa): 360s deadline and plain-language failure messages |
