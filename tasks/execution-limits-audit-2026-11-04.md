# 全平台执行限额只读审计（2026-11-04）

## 先说结论

**CHANGES REQUIRED。按独立风险条目归组：已知 P0 1 条、P1 8 条、P2 8 条、OK 12 条。** 这些是风险组的数量，不是数字常量的数量。没有修改代码、技能、数据库或运行状态。本次唯一仓库写入是本报告。

最需要处理的不是把所有数字调大，而是三件事：**按“材料已准备好”设置的预算仍在旧路径上生效；有些限制缩掉了检查范围，覆盖分母也跟着缩小；运行成功和检查完整还没有在所有入口用同一口径统计。** 当前检查结果页已经有完成情况投影，因此不能把每条 `success + partial` 都称为隐蔽 P0。

- 已知的“病历 `ledger_mode=medication_entries` 模型调用上限 8 次”按要求直接列为 P0，由 `../yxdp2-wt-ledgerbudget` 的另一个任务处理。本次不重做根因调查，也不把所有 `model_attempt_cap` 记录都归给它。
- 两端都有真实执行触发额度停止。本机近 30 天 4,946 条运行，中间机 1,506 条；累计输入额度分别命中 445 / 125 条，其中内部明确不完整 346 / 94 条。**命中不一定失败**：另有 99 / 30 条已经交齐结果后才进入预算收尾。
- 新发现的高风险点包括：病历累计预算仍按正文长度估算；历史版本固定 10/12 等步数不会随默认 300 自动升级；流程读文件静默只取前 16,000 字；兼容检查器拆条最多 30 条后用拆出的集合当分母。
- #1265 一类的批量额度池在当前代码已按对象数扩展，并给对象分配额度；不能把历史表格额度停止统统说成当前实现仍未修。旧运行冻结值不回填，保留原运行时也不会迁移其协议/声明。

## 范围与证据边界

- 已先读 `AGENTS.md` 的 Decision and Execution Standard、`CLAUDE.md` 的 Runtimes、`00_READ_FIRST_FOR_CODER_CLAUDE.md`。
- 审计工作树 HEAD：`1c46b88a084bdac26921fd64edef013a8d977952`。中间机 backend、agent-runtime 镜像标签为 `1c46b88a0-20261104b`；这是部署标签对应的证据，不把标签当作逐文件哈希验证。
- 起止查看 Git：既有改动为 `AGENTS.md`、`tasks/lessons.md`、`tasks/roadmap-2026-10.md` 及两个既有 skill-framework-v2 文档；另有既有未跟踪文件，均未改动。没有提交、部署、重启、调用模型、试跑技能或写库。
- 未读取任何 `.env`、生产环境文件、密钥、令牌或密码。SSH 私钥仅作为 `-i` 参数使用。中间机仅通过 postgres 容器的 psql 查询；没有在 backend 容器执行 Python。
- 两端先查字段结构，再在 `BEGIN READ ONLY … ROLLBACK` 内 SELECT。`general_runs` 的 JSON 字段实际上是 text；查询显式转 jsonb。统计只提取代码、状态、计数及运行编号，不导出病历原文。
- 本机第一次连接 5432 被拒绝；稍后复查已可连接，取得完整统计，期间没有启动服务。中间机已取到。大范围递归 JSON 扫描超时后改用已确认的字段路径查询，未据失败查询报数。
- 本机统计窗口：北京时间 **2026-10-05 08:40:58 至 2026-11-04 08:40:58**；中间机：**2026-10-05 08:41:01 至 2026-11-04 08:41:01**。按创建时间归窗，不是按结束时间。
- “真实运行”指数据库内已持久化的执行，包含正式运行和试跑；不是本次新做的在线复现。本机 `production_review=2691、studio_eval=2250、pinned_skill_chat=5`；中间机分别 `1239、137、35`，另有 `scheduled_task=95`。父子运行各占一条，不能当作用户操作次数。
- 环境变量只记源码默认值，**没有声称读取了部署覆盖值**。registry 的容量及运行冻结值则是本次 SELECT 取得的实值。没有进行浏览器验收；关于用户可见性的结论来自当前 API 投影和组件接线。

## P0 / P1：需要优先处理的全部条目

### P0-01　已知：病历逐药台账模型调用上限 8 次

- 位置：`backend/app/services/material_blocks/skill_input.py:378`、`material_blocks/run_budget.py`、`tool_loop_budget.py:180`。值/范围：任务已确认的 `medication_entries` 8 次模型调用上限；按技能材料声明及运行绑定生效。
- 失效前提：预期平台已备齐逐药清单；分类抽取暂停后清单常为空，需要模型自行查目录、翻页补读。
- 证据：用户明确给出的已知 P0；本次中间机 `91a8434d-2fb2-4511-8fdb-defaa0b16d9f` 保存 `model_attempt_cap`、`analysis_completion=partial`，覆盖预期 42、待补 15；`0acca001-cd2e-4d88-a150-c6c4d657e24e` 为 `not_completed`。两端 `model_attempt_cap` 共 55 / 8 条只是该原因总量，不能据此断言全部是这个 8 次问题。
- 可见性：当前结果页能显示未完成，但未必解释“清单未预备却仍沿用低调用额度”的因果。按任务约定保留 P0，不重复评审另一个任务。
- 最短方向：由既有任务修正“预算与真实材料交付状态”的绑定；本报告不另开实现。性质：**平台**，不是技能业务规则。

### P1-01　单份病历累计额度只按正文长度估算

- 位置：`backend/app/services/runtime_limits.py:246`、`:260`，`tool_loop_budget.py:184`、`:196`。值：`C=min(1080000,max(C_base,4*record_text_chars))`，常见基线 360,000；请求还要预留下一次收尾的输入。来源：运行冻结；计量含重试/实际非缓存输入。
- 失效前提：正文字符数足以代表整次检查成本。长病历之外，还需要说明书/指南、反复定位、引用纠正及收尾；抽取暂停后也更依赖原文补读。**这不是单次模型上下文容量问题。**
- 证据：本机 `C_source=record_text_formula` 的正式病历运行有 **88 条**因 `cumulative_input_cap` 停止，全部 `partial/not_completed`，时间在 11 月 1–2 日；例 `f13aee54-63ba-48de-b092-65a643f0fb0e`，冻结 C=480,788，停止前累计估算 356,956、收尾输入约 43,263。当前预留逻辑可能在账面尚未到 C 时提前收尾，这本身符合代码，不能把差额误报为计费错误。
- 可见性：检查报告可显示“累计输入额度已用完”；统计端只看 success 会漏掉。证据证明这套预算曾不足，不证明全部 88 条在当前版本重跑都会再次失败。
- 最短方向：复用已有冻结预算、正文按需读和历史压缩机制，把必要依据/补读工作纳入额度测算；先用这些已失败样本验证，避免仅调大单次 S。已有冻结运行保留旧 C，新运行重新冻结。性质：**平台**；置信度高。

### P1-02　默认步数放宽，旧版本和“保留原运行时”仍带低步数

- 位置：`backend/app/services/deep_agent_tool_runtime_service.py:1855`；`execution_budget.py:11`；`general_authoring_service.py:1435`。值：原生工具默认 300，但显式 `agent_policy.max_steps` 优先；保留原运行时复制原 policy/config/contracts。
- 失效前提：创建新版本或编辑提示词，就会继承新预算。实际上 `_revise_preserved_skill` 明确保留基线运行方式和声明。
- 证据：本机 60 条 `max_steps`，56 条内部不完整；例 `b57b3b36-d073-4ca8-8548-f6dae0bb5b84` 的版本固定 **10** 步，4 项全部需人工、结果 `not_completed`。这 10 步的 9 个版本目前都未发布，不能说都是线上版本。中间机仍有**未归档技能的已发布版本显式 12 步**；另有 1 条正式运行 `215494da-6e32-4f2a-84f0-3a46f490f1fa` 命中 max_steps，但其版本未显式设值，不能把它归给 12 步版本。
- 可见性：运行可显示步数用尽；编辑/保留流程缺少“旧额度继续生效”的明确对照。
- 最短方向：利用现有版本声明与试跑预览展示实际生效额度；对命名的旧版本做有证据的迁移，不默改历史版本。性质：**平台的预算继承/提示问题，由历史技能声明触发**；置信度高。

### P1-03　流程读取文件只交付前 16,000 字，没标截断

- 位置：`backend/app/services/general_workflow_v2_executors.py:69`、`:531`、`:550`、`:556`、`:563`。值：`MAX_DOCUMENT_TEXT_CHARS=16000`；每个 document_extract 文件。来源：平台常量。
- 失效前提：一个文件的前 16,000 字足以代表全文。长指南、说明书、病历合并文件很容易超出。
- 证据：KB chunks 合并后直接 `text[:MAX_DOCUMENT_TEXT_CHARS]`；inline 文本也直接切片。返回 metadata 没补 `original_chars/truncated/continuation`，节点 trace 只记交付 text_length。**这是明确的静态静默截断证据；未取得某条真实流程已经因此漏结论的因果证据，因此列 P1 而非 P0。**
- 可见性：后续节点可能只看到一段貌似完整的 text，成功结束也无法证明读过后半部。
- 最短方向：复用已有章节/分页读取；暂不接续读时至少显式交付截断与未读范围，禁止拿片段宣称全文完成。旧流程定义新跑仍用此执行器，所以平台修复可惠及它；已存输出不变。性质：**平台**；置信度高。

### P1-04　兼容检查器拆条最多 30 条，遗漏条目会掉出分母

- 位置：`backend/app/services/check_runner/items.py:14`、`:51`、`:110`、`:143`。值：`MAX_ITEMS=30`，提示词和提交 schema 同样最多 30；接受超过 30 的结果时直接计 discarded。
- 失效前提：一个分组/单元格中的条目不超过 30，或者模型交出的条目就是全部条目。长住院用药、合并单元格里的长清单不满足。
- 证据：非空 accepted 集合会直接变成新的 group.unit_ids；没有为“尚未枚举的原文条目”建立完整分母。模型遵从 schema 只交 30 条时，宿主甚至不知道还有第 31 条。未取得真实 >30 的 checker 拆条运行，故不列 P0。
- 可见性：可能显示拆出来的条目都已检查，用户看不出未枚举条目；只看 discarded=0 也证明不了完整。
- 最短方向：遵守不再扩展 checker 的方向，优先迁到已有 check_items 逐项枚举；保留期间超容量明确阻断/待人工，不能把部分枚举当完整范围。保留 checker 标记的旧版本不会自动迁到新运行时。性质：**平台兼容路径**；置信度高。

### P1-05　病历按对象并行检查另有 50 对象硬上限

- 位置：`backend/app/services/record_per_object_fanout.py:19`、`:372`。值：`MAX_OBJECTS=50`，超过抛 `record_object_capacity_exceeded`；来源：平台常量。
- 失效前提：一份病历最多 50 个需独立检查的对象。已查到某份病历台账预期 51（`0acca001-cd2e-4d88-a150-c6c4d657e24e`）；这证明对象规模可以超过 50，**不证明该运行走了此 fanout，也不把它已有的 model_attempt_cap 归到这里**。
- 可见性：直接失败；没有自动按既有波次执行剩余对象。本次两端 general_runs.error_text 精确查询该代码均 0 条，不能排除预览/启动前阻断。
- 最短方向：复用现有 dispatch_items、并发与父预算按波次计算，在枚举阶段完成容量预检；不要新增一套批量运行器。只影响选择 per-object 的路径，旧声明未迁移则路径不变。性质：**平台**；置信度中高。

### P1-06　文档分段整理固定 4 次模型响应，与实际提交量脱节

- 位置：`backend/app/services/deep_agent_tool_runtime_service.py:4506`、`:4555`、`:4884`、`:6305`；`document_section_organize.py:139`。值：section_active 最多 4 轮；内部 max_attempts=5 是预留口径，不是额外可用 5 轮。边界补读另限 3 chunks、每块 2,000 字。
- 失效前提：主范围虽已一次交付，模型一定能在 4 次内完成识别、按栏目提交、补边界、纠错。提示词建议每批 1–10 行；复杂段落不保证四轮够用。
- 证据：主范围确实有预取完整性检查，这消除了“再读主范围”的必要；但固定轮数并不随结果行数/纠正次数变动。未取得该 4 轮硬上限的独立真实反例，不把所有 model_attempt_cap 统计归给它。
- 可见性：停止保存 partial/未覆盖部分，但“已完整读入”和“已完整整理提交”可能被混淆。
- 最短方向：复用既有 ToolLoopBudget 和增量 append_table_rows，按实际提交进度给受总预算约束的收尾机会；保留有限上限。section 旧版本新跑仍调用该代码；旧冻结输入/边界政策不自动改。性质：**平台**；置信度中。

### P1-07　长表格单次输出触顶后直接退出，剩余项没有继续提交机会

- 位置：`backend/app/services/deep_agent_tool_runtime_service.py:199`、`:202`、`:4235`、`:5160`；`runtime_limits.py:13`。值：普通工具回合默认 4,000，表格/台账提升至少 8,000；仍受 registry O 限制；无工具调用的表格回答 `finish_reason=length` 时记录 `output_truncated` 后 break。
- 失效前提：本次完整表格/依据能塞入一次输出。长行、多检查项和引用原文会突破；问题也可能由模型未按要求增量提交造成，不能都归咎模型容量。
- 证据：中间机 2 条 `output_truncated`，均 partial；`0be16e4d-b499-4061-8ae3-b7c9c6c7b9e3` 的 8 项仅解决 3、宿主补缺 5。均为 studio_eval。**未取到这两次请求的 max_tokens 审计值，所以不声称它们恰好撞到当前 8,000。** 当前代码仍保留这条遇 length 即退出的分支。
- 可见性：缺项可见；`STOP_LABELS` 缺少 `output_truncated` 的专门中文原因，会落到泛化的未完成说明，难知道是输出长度。
- 最短方向：优先使用已有增量提交与仅提交收尾，保存成功批次后继续剩余项；补齐现有原因标签。需要同时验证技能是否遵从增量提交，但无需把业务判断搬到平台。性质：**平台为主，可能有技能输出约定配合问题**；置信度中。

### P1-08　旧材料准备路径还有限 45 秒 / 128 个预取响应

- 位置：`backend/app/services/material_blocks/run_budget.py:15`；`material_blocks/runtime.py:382`；`deep_agent_tool_runtime_service.py:4343`、`:4363`；`tool_runtime/bound_record_reader.py:20`。
- 值/来源：预取 45 秒、128 响应、prepared 1,000,000 字；旧材料计划/平台默认。冻结的 S/C/T 放宽并不等于这些预取字段都放宽。
- 失效前提：准备材料是短而有限的一次动作。大病历分页、目录碎片、院内快照与 PDF 的不同材料形态，会增加响应数或准备时间。
- 证据：本机 `prefetch_time_cap` 6 条、`prefetch_response_cap` 2 条，均 `not_completed`；例分别 `9d45a38f-f5d6-466d-a2d6-baba73249bfe`（正式运行）、`8b1f3d45-e997-42c8-8c9e-e44b7660e383`（试跑）。新 BoundDocumentInput 路径不再安装旧的整套 material-plan 执行预算，但是否选新 reader 由版本 `record_reading_contract` 决定。
- 可见性：这些 prefetch 原因不在通用 STOP_LABELS 的专用中文映射里，未完成原因可能泛化；保留原运行时继续保留相应旧声明。
- 最短方向：优先复用已有目录/continuation 按需读，不再要求启动时预取全量；需要保留的预取只冻结导航和覆盖范围。明确旧版本迁移边界。性质：**平台旧路径**；置信度高。

## P2：保留观察，不据此立即改代码（8 组）

|编号|限额、位置|依赖前提/证据及用户可见性|最短方向与性质|
|---|---|---|---|
|P2-01|OCR 240 页、总 1740 秒；MinerU poll 100 秒/zip 80 MB，见下表|长扫描 PDF 可能越界；KB 超页失败，review 可 truncate 并记 skipped。两端未从 general_runs 精确代码命中取到证据，入库 parse_failed 也不能反推页数原因|先展示待 OCR 页数/预计耗时，再复用已有分批；已入库文档需显式刷新。平台|
|P2-02|通用流程 600 秒、单节点 30–360 秒、500 次节点执行、普通 iteration 50 项|完整长图可能超过；新冻结工作流 T 会按图/子技能估算，历史无冻结仍走旧规则。现查到的 child_still_running 不证明命中哪一个时间上限|按现有冻结/调度机制校准；明确旧运行未获放宽。平台|
|P2-03|定时任务配置可到 3600 秒，scheduled worker 总 job_timeout=1800|层级上存在不一致，且任务 timeout_override 注入的是 sandbox policy，不能当成所有内层工具/流程统一时限。中间机唯一任务配置为 600 秒，暂无命中证据|复用父 deadline，让配置与 worker 可兑现时间一致。平台|
|P2-04|Source QA 3 次生成、1 次补检、1 次纠正、360 秒、3 次读动作；普通读 24 KB|适合窄问答，不保证多文档穷举。整篇仅限最多 2 文档/120 KB；会拒答/失败。中间机有 4 timeout、1 queue_expired、2 worker_expired，不能全部归到 360 秒|先按问题范围做容量预检；复用已有 insufficient/读取预算说明。平台|
|P2-05|普通对话父 48 次、旧局部 4/8/16 轮、附件 5 个/每个 8k/总 16k 字|旧合同和附件快照大小仍可能影响长任务；Node 不另有统一的“默认无限轮数”。中间机局部 model_budget_exhausted 1 条；附件的文件列表切片需要与实际入口校验一起看，不能据切片认定整源丢失|实际预算与材料未读范围投影到同一记录；不强行让旧合同变新合同。平台|
|P2-06|相同调用 5 次、连续 6 次原文读取需记录发现、3 次阻挡、3 次未变发现转提交|可能中止“暂时没发现但仍需阅读”的任务；也能阻止真实死循环。findings_complete 本机 858/中间机61，其中内部不完整78/5，标签本身不证明读全。findings_required 本机12条|用已有覆盖账本判断剩余范围，先区分正常收尾和误停；不能只凭计数扩大预算。平台|
|P2-07|模型缺容量时 S=60k；默认单次90秒、流内容空闲20秒/工具参数空闲120秒、最多3次传输尝试|大输入/慢首字可能受限。两端启用模型6个，仅1个有 model_capacity。input_cap 本机54/中间机11，包含旧快照，不是所有模型一律应放大|按确切模型资格填现有 registry 容量，保留运行冻结；对超时记录真实阶段。平台|
|P2-08|作者结果整理8k输出、300秒、最多2次；shape最多20字段/20节|大结果可能整理不下；已有人工态与原始结果保留，未证明判断结果因此丢失。父 deadline 还能进一步缩短300秒|用已有分区/原始结果，先测实际过长样本；不扩大主执行范围。平台|

## OK：目前有明确保护或正确退化（12 组）

|编号|判断|边界|
|---|---|---|
|OK-01|病历目录/工具返回 4k/8k 字有分页、分片、has_more/next_cursor|不是病历全文 8k；模型若没继续翻页仍可能受总预算限制|
|OK-02|读知识章节 12k 字、每次8单元/容器200单元有 continuation；检索片段4k有截断标记|一次工具返回的大小不等于全文丢弃；引用按实际交付区间计|
|OK-03|检索 recall90、候选36、上下文3200 tokens、总15秒有 limitations/降级诊断|是检索召回窗口，不等于承诺穷举；缺说明书数据是数据缺口，不能仅靠调 top_k 修|
|OK-04|当前 #1265 类批量额度：按对象数计算 C、按整波计算 T、每对象公平分额|当前无固定1200万批量总顶；旧 frozen C 不回填。原子池和子额度同时有效，不可只看父 C|
|OK-05|批量300、普通迭代50、表格5000行/256列、对象文本60k等有入口校验/阻断|300是审核对象数，不是总行数，也不是一份病历里的药物数；通用流程50不可套到专门300入口|
|OK-06|蒸馏32普通单元/256结构单元/180k输入等越界报错；canonical ingest 有覆盖/激活门禁|不是把前32个当完整文档；旧解析/投影不会因源码更新自动重做|
|OK-07|创建助手字数/轮次/工具数越界会拒绝或整轮取消，不把半成品应用|32k需求、20轮、240秒等仍是容量边界，但有明确反馈；未在本次修改技能或接线|
|OK-08|作者整理失败保留本轮原始结果并标“没能整理”，不抹掉已核对结论|不能因此声称作者格式已经成功|
|OK-09|前端验证120秒和资料自动刷新30分钟是等待上限，保留run id并提示继续查|不等于后端停止；3次刷新错误会显示暂停原因|
|OK-10|沙箱命令30秒有超时错误/隔离容器处置；文件读12k可按偏移读；写256k越界拒绝|任务需要拆步；不要把 sandbox_timeout=120 当成每条命令120秒|
|OK-11|Excel单元格32767字符截断带明确文案，完整内容仍在运行详情|导出有损但已说明，不等于运行结果被截断|
|OK-12|ToolLoopBudget预留120秒收尾、关闭读取、保存已交付结果；check_result_completion按分母投影|检查页已接CheckCompletion；全表台账已完整时允许正常预算收尾。execution_budget.py 的 shadow hard300/40/3只是影子观测，不能误报为都在执行的硬限|

## 限额目录：值、来源、触发行为、旧版本边界

约定：`S/` 表示 `backend/app/services/`，`C/` 表示 `backend/app/core/`，`R/` 表示 `backend/app/retrieval/`；字符、UTF-8 字节和 token 是不同单位。**下面合并同一机制的一组常量，避免同一上限在 schema/提示词/执行器里重复计数。** P 编号见上文；“旧”指旧版本/保留运行时，“冻”指已开始的运行快照。

|路径/位置|名称和值|来源/作用范围|触发行为与前提|旧版本/保留运行时是否受新规则影响|
|---|---|---|---|---|
|S/deep_agent_tool_runtime_service.py:1855、:4884|工具 max_steps 默认300；普通外循环 max_steps+6|平台默认+版本agent_policy；工具运行时|停止工具后收尾；假设有限步骤够用（P1-02）|旧显式值优先；保留policy；没有显式值的新跑取当前默认|
|S/execution_budget.py:8、:68|影子 frame300/code40/child3；legacy默认60|平台影子配置|只记录shadow，不是三个实际硬门禁（OK-12）|不据此认定运行已升级|
|S/general_task_service.py:3769、:5215|旧prompt工具循环最多30轮；read_uploaded_file默认16000字|平台兼容路径/版本runtime_mode|达到轮数进入ToolLoopBudget收尾；文件截断返回truncated，不能称全文已读（P2-05、OK-12）|这是旧prompt运行，不是当前普通Chat的Node默认轮数；保留原运行时仍可能走它|
|S/tool_loop_budget.py:104、:180|S默认60000 tokens；T900秒；收尾预留120秒；final8192 tokens|环境默认/运行冻结|input_cap/time_cap；关闭工具后收尾，过长/空输出失败（P2-07、OK-12）|有冻值按冻值；无冻值保留原门禁|
|S/runtime_limits.py:188|单对象时间clamp(120+checks×calls×p95×1.25, route_floor,7200)|平台公式/声明checks/运行冻结|通用与病历floor900秒，表格480秒；检查项数不是材料规模（P1-01）|新版新跑冻结；旧冻值不变|
|S/runtime_limits.py:188、:260|C基线360000；按objects×work推导；单病历正文公式上限1080000|运行冻结；非缓存输入|cumulative_input_cap，预留收尾可提前停（P1-01）|冻C不回填；一般general路径不启用累计C门禁，不能套用病历规则|
|S/runtime_limits.py:206|T=min(432600,ceil(objects/concurrency)×item_seconds+600)|运行冻结；批量父|父时间额度；整波计算避免最后一波少分时间（OK-04）|新跑当前公式，历史照冻值|
|S/tool_loop_budget.py:220、:307|仅提交收尾最多2轮；decision补交1轮；普通关闭工具重试1次|平台常量；最终提交阶段|不再读资料，失败保留人工态/报错；前提已获得足够证据（OK-12）|当前执行代码适用；不得改历史审计|
|S/deep_agent_tool_runtime_service.py:164、:169、:5670|协议错误2、文件续写恢复2、最终门禁重试2、相同调用5|平台常量|超过错误阈值失败或转收尾；防循环（P2-06）|当前宿主代码可惠及旧版本，但运行时协议仍决定分支|
|S/deep_agent_tool_runtime_service.py:5929、:5938、:6176|未变发现3、读原文6次提示记录、记录被挡3次停|平台常量；旧record findings模式|findings_complete/findings_required；不等于全范围已检查（P2-06）|新bound reader分支不安装相同旧模式；保留旧声明继续走旧分支|
|S/deep_agent_tool_runtime_service.py:199、:202、:206、:4016|普通4000、台账至少8000、病历报告至少16384、受限HTML最多3000 tokens|调用方/版本llm_config/registry O|length会截断/收尾/补缺，分支不同（P1-07）|保留llm_config；registry容量按运行冻结；不是一个全平台固定值|
|S/material_blocks/run_budget.py:10|补读2轮、共4调用、每轮2；QA1；KB总3次|材料计划声明+平台默认|转最终报告，不保证依据读齐（P1-08）|保留计划继续生效；新bound路径无这套整包执行预算|
|S/material_blocks/run_budget.py:11|单次48000、累计360000 tokens；900秒；720秒停止补读|材料默认/运行冻结|输入/总额/时间停；有冻结时S/C/T可覆盖（P1-01、08）|其它材料预算未必同步放宽|
|S/material_blocks/run_budget.py:12|默认outer5、总model12、QA model6；unledgered60；已知ledger有效8|平台默认+技能计划/适配分支|attempt_cap；数字代表不同层级，不应相加（P0-01）|只有选中对应适配器才生效；已知8另案修|
|S/material_blocks/run_budget.py:15|预取45秒/128响应/prepared1000000字|材料计划/默认|prefetch_*_cap，准备不全（P1-08）|旧保留路径不会自动变按需读|
|S/material_blocks/contracts.py:59、:65|材料块max_chars≥1000且不超过块上限；声明S≤2m、C≤12m、T≤432600|平台验证上界+技能声明|非法声明阻断；不是所有运行实际能用2m/12m（P1-08）|老声明值保留；新registry/实际transport仍可更紧|
|S/material_blocks/registry.py:57–94|medications24000、basics/diagnoses/procedures6000、labs10000、original16000、topic_search42000、compute2000字|块定义/声明max_chars|按交付/覆盖裁剪，未交付记gap；块边界不等于全文（P1-08）|保留原块版本/声明；只改提示词不迁移|
|S/material_blocks/record_index.py:5、supplements.py:15|索引每页200；补充页8000字；assembly.original每次最多2包|平台/单次读取|页与包需继续读；总预算另算（OK-01）|当前实现提供分页；冻导航范围保持|
|S/patient_record_output_budget.py:10、:39|overview4000、其它主要返回8000字；信封预留700；每页最多200项|平台返回预算/上下文覆盖|碎片化+has_more/next_cursor，不截断丢尾（OK-01）|旧调用也用现行工具，前提版本开放该工具|
|S/patient_record_tools.py:170|原文8000字节、每次8项|平台/原文工具|continuation；不是整个病历上限（OK-01）|当前工具适用；旧caller必须翻页|
|S/record_per_object_fanout.py:19、:372|单病历50对象；对象等待用冻结item_seconds|平台常量/运行冻结|超量直接record_object_capacity_exceeded（P1-05）|per-object声明保留则仍触发|
|C/config.py:684–698|技能资产单文件50MiB/总500MiB/2000文件；病历上传默认1GiB；external active runs默认50；facts worker并发默认2、合法1–64|环境默认/schema容量|超量校验/排队或拒绝；不等于静默仅处理前50份（OK-05）|实际覆盖未读，旧任务数据不自动裁剪|
|S/patient_record_processing.py:27、:31；patient_record_worker.py:30|页批job900秒、lease960秒、重试2；OCR worker并发1，facts默认2|平台+配置；分批处理|页面/批次失败有状态；不是整份病历最多900秒（OK-01）|服务代码对旧任务继续处理；已失败需明确重试|
|S/patient_record_structure_storage.py:22、patient_record_his_supplement.py:11|结构step120秒；HIS补充128次/840秒/3尝试，重试等待300秒阶梯；prerun刷新600秒|平台/生命周期回执|partial/补充预算耗尽；院内snapshot与PDF不同（P2-07）|旧回执尝试次数不重置，不能无限重试|
|S/patient_record_qa_service.py:19|全局17调用/192000输入/66000输出/300秒；阶段分别expand1/select2/extract4/compose1/followup2/follow_extract2/verify4|平台分阶段预算|未读/未验证保留partial/insufficient；不是普通Source QA的3次生成（P2-04）|保留QA工具分支才用它|
|S/check_items_contract.py:886、structured_table_result_service.py:946|覆盖分母冻结；未提交项宿主补not_checked；引用纠正与收尾有限|平台账本/声明|补缺、partial，不静默少项（OK-12）；枚举阶段本身仍需完整|新旧check_items报告均可做只读完成投影，不改封存结果|
|S/table_prescription_material.py:14、user_table_review.py:131|5000数据行/256列；单审核对象60000字|平台入口边界|超量预检/执行阻断（OK-05）|旧表格定义新跑仍受校验|
|backend/app/schemas/skill_runs.py:9、:88|BATCH_OBJECT_MAX=300；附件补充最多3|平台schema/表格和病历专门批量|请求校验拒绝；不能静默只跑前300（OK-05）|新旧专门入口共用；通用iteration仍50|
|S/user_table_review.py:29、:178、:629|每对象最多3尝试；旧对象480秒；旧父N×480+600，新父整波×冻结item+600|平台/冻结批量marker|失败对象重试、已成功保留；预算到期停止等待（OK-04）|续跑只为未完成项预算，不隐式重跑已成功项|
|S/check_runner/items.py:14、:110|拆条30|平台常量/schema|超量discard；模型只交30时不知道遗漏（P1-04）|checker旧标记不会自动变check_items|
|S/check_runner/basis.py:12–19；llm.py:67|依据20000字、补充8000、跟引4000/6行；单模型调用预算300秒|平台checker兼容路径|有限交付、缺依据需人工；模型只对交付内容负责（P2-07）|保留checker继续这些边界|
|S/general_workflow_v2_registry.py:108–114|顶层20节点/40边，循环体10节点，普通50项，500次执行，路径深8|平台图协议|编译/执行显式拒绝（OK-05、P2-02）|旧图仍受当前验证；专门批量例外300|
|S/general_workflow_v2_runtime.py:63、:76、:107|并行节点4；节点start30/extract120/grounded180/retrieval120/llm360/skill300/transform等30/external60秒；恢复输出32KiB|平台/剩余父预算|超时报稳定代码；恢复输出放不下标不可复用，不伪造截断checkpoint（P2-02）|新技能/批量可用冻预算覆盖部分默认，历史无冻值保留旧默认|
|S/general_workflow_v2_executors.py:66–73|文档16000字/最多50文件；检索聚合60000字；trace400字/10hits/20items|平台节点|文档无截断提示（P1-03）；trace截短主要为诊断，不能反推模型只读400字|执行器修复可惠及旧图新跑；旧节点输出不回填|
|S/general_workflow_v2_registry.py:367、:433、:453|grounded提取1文件/80000字/20调用；LLM200–16384输出、prompt8000字/30输入；template16000字|平台+节点声明|超量校验/抽取预算报错；非静默接受全文（OK-06）|图中冻结generation/模板约束保留|
|S/runtime_limits.py:310、:323、:440|新workflow T≥600且按图/重试计算；工具调用workflow最多7200秒|运行冻结/Node grant政策|父deadline约束整图，不给每节点重复一份全图额度（P2-02）|无冻值历史运行保留原默认；旧版本新启动可重新冻结|
|S/batch_check_service.py:22、:53、:74|旧child300秒+grace5；control600；heartbeat15/stale60；父ceil(N/concurrency)×child+600|平台/子版本冻结|child still running要记未完成/未知，不能当成功（OK-04）|新冻值优先；历史marker兼容旧计算|
|C/execution_settings.py:6、:13、:24|batch并发默认6、1–8；general executor4；连接池floor=4×(batch+1)+10|环境默认/进程资源|排队/容量校验；不是漏跑阈值（OK-04）|进程当前设置；没有读取部署env|
|S/document_section_organize.py:125、:139、:236|最多50段；边界补读3×2000字|平台分段/冻结对象|不能合并到≤50时document_section_object_limit；未静默只取50（P1-06）|旧段范围冻住；重新组织需明确动作|
|S/deep_agent_tool_runtime_service.py:4555、:4884|section4模型轮，内部max_attempts5；输出至少8192|平台section分支|model_attempt_cap并保留未覆盖；不走额外通用收尾（P1-06）|旧section新跑仍4轮|
|S/tool_runtime/search_skill_kb_tool.py:41、:211、:714|Default Agent单轮1次search；recall90/candidate18/rerank10；技能可见最多12段/parent800字|平台工具/dual-layer scope|第二次普通search返search_limit_reached；技能不受这1次限制（P2-05、OK-03）|要按caller/host_lookup分支判断，不能全平台称“只能搜一次”|
|S/tool_runtime/read_skill_kb_section_tool.py:28、:100、:332|每次12000字，普通8单元、容器200；目录页50默认/最大200|平台读取|continuation与实际交付范围；不足不当全文（OK-02）|旧版本仅在开放工具/同源范围内获益|
|S/tool_runtime/kb_delivery.py:2；general_skill_payload.py:6|检索片段4000字；模型结果信封32000字|平台模型视图|截断/续读/容量检查；引用不能越过真实交付区间（OK-02）|当前工具生效，历史已交付回执不改|
|S/document_retrieval_gateway.py:61–67；R/pg_qdrant_stack.py:393|候选≤36、recall≤90、上下文≤3200tokens、总deadline15秒；底层search默认top40|平台/调用参数|deadline/degraded limitations；检索窗口不是覆盖分母（OK-03）|当前搜索新请求生效；旧结果不会自动重检索|
|C/config.py:735、:740、:746、:846；R/reranker.py:36|PG默认5秒、Qdrant10秒、embedding30秒、reranker15秒，剩余deadline可更小|环境默认/每请求期限|语义/重排超时可降级，原路径记诊断（OK-03）|实际env未读；各调用仍受总deadline限制|
|S/source_qa_service.py:55、:90、:103|问答历史最后4条/每条2000字；reconcile每批20轮；入队等待达到冻结deadline（默认360秒）即过期|冻结问答合同/平台调度|queue_expired或worker_expired_consumption_unknown；不是生成已成功，后者不能猜是否已消耗（P2-04）|每轮合同冻结，历史问答内容仍在库里但不全送入模型|
|S/source_qa_contract.py:44–63、:112；source_qa_service.py:1062、:1146|生成3次/补检1/纠正1、360秒、普通读24000字节/输入96000字节；动作3；输出4096tokens|冻结问答合同/平台|call_limit/supplement_limit/deadline/insufficient（P2-04）|问答开始冻结，旧合同不追溯升级|
|S/source_qa_contract.py:44、:49；source_qa_service.py:308|整篇最多2目标/120000读字节/220000输入字节；600单元/85000tokens辅助约束|平台+冻结合同|不符合就回查询式读；不是把600单元静默当全文（P2-04）|只有冻结允许whole_document时生效|
|backend/app/api/v1/chat.py:863、:1132、:1239|附件最多5、每个8000字、总16000字|平台附件快照|片段含截断提示，数量/总额度也会限制快照；源文件另有读取入口（P2-05）|普通对话当前入口；不能套用到技能病历全文工具|
|S/agent_runtime_phase6_host_service.py:48、:61、:762|可组合父48次模型；单次192000字节，已知容量时S×8；不启用累计输入限额|宿主冻结运行合同/registry容量|attempts/input budget拒绝；不是Node自主调模型政策（P2-05）|旧活动无合同补有限父界；已有合同需精确兼容|
|S/agent_controlled_excerpt_contract_service.py:56–70|局部旧4/现常规8/doctor16轮及工具动作；读3/7/12动作；源24/48KB；旧累计96KB或单次192KB|版本化合同|局部预算耗尽/受限答复；不可当现48父上限（P2-05）|版本明确决定保留值，旧合同不自动升级|
|S/tool_runtime/sandbox_dispatch_context.py:83；orchestration_tools.py:29–32|子技能默认2/硬3；list默认20/max50；子输入24000字；tasks默认20|平台编排状态+版本声明|拒绝超过子运行数/任务数，防无限扩张（P2-05）|选旧编排政策保留；不能用shadow值代替真实配置|
|agent-runtime/src/runtime/agent-runtime.ts:934、:1101、:1206|实时事件内存1000；host探测5秒；tool spec run_skill≤7320000ms，其它≤1800000ms|Node常量/宿主spec|内存窗口有持久PG事件；tool超时/错误有回执，不是静默成功（P2-05）|宿主选择的skill timeout随冻结值；Node校验上界继续有效|
|agent-runtime/src/runtime/json-review.ts:8、:98；providers/yxdp-python-gateway.ts:514|review JSON≤65536字节；截断恢复按合同1或2尝试|Node协议/宿主版本合同|json_size_limit/agent_review_output_truncated，拒绝发布不完整review（P2-05）|旧合同可不允许重试，不能凭当前支持恢复推断旧任务受益|
|agent-runtime/src/config.ts:145、:164|PG池默认10、合法2–20；writer lease默认30000ms/heartbeat10000ms；TTL范围5000–300000ms，heartbeat≥1000且小于TTL/2|Node环境默认/配置校验|非法配置拒启动，租约过期是所有权问题，不是模型轮数已用尽（P2-07）|当前服务配置，重启/接管须遵守持久化身份；本次未操作|
|C/config.py:989–994|旧chat_history20、tool_rounds5、stream120秒配置|环境默认/历史caller|不能因为有配置项就认定新Node普通对话仍受5轮或120秒总时限（P2-05）|必须验证caller；当前普通对话没有回退旧controller|
|S/agent_runtime_node_client.py:98；C/config.py:1009–1013|Node client默认10秒/connect≤3；provision/start默认30000ms，prepare3次|平台/环境默认|启动/就绪报错；不是整次聊天只允30秒（P2-07）|当前进程设置；不改已持久化运行身份|
|S/canonical_ingest_service.py:191、:699；document_ingest_contract.py:48–50|检索投影child384/parent1800tokens；覆盖/结构警告|平台入库合同|切块是重建投影，不意味着只保留384tokens全文；警告投影到状态（OK-06）|旧parse/projection不自动重建|
|scripts/ops/refresh_stale_documents.py:1、:95、:180|向量检查每批256；scan/execute二选一；needs_ocr只报告|运维显式动作/版本规则|旧规则产物需replay/reparse/projection；不能自动重OCR（OK-06）|正是旧数据不自动受益的边界；本次没有执行此脚本|
|C/config.py:911–918；S/document_distillation_pipeline.py:644、:1001、:2829|普通单元目标12000/硬20000字、最多32；结构256；总输入180000tokens；节点4调用/quote1600字；worker3600秒|环境默认+计划冻结|budget_limit_exceeded等明确失败，未静默前32当全篇（OK-06）|旧计划/产物须显式重新生成|
|C/config.py:891–907；S/general_workflow_v2_executors.py:668|grounded interactive20调用/80000字/180秒；batch125/500000字/900秒；buffer4000字|环境默认+运行模式|budget_exceeded、覆盖不足可见（OK-06）|老已完成抽取不回填；非全局模型容量|
|C/config.py:1087；backend/app/parsing/vlm_ocr_parser.py:38、:49、:475、:1428|OCR默认240页；batch24页/8MB，单上传50MiB；HTTP180秒；总1740秒|环境默认+平台常量|KB fail；review truncate并记skipped；forceOCR失败页容忍1（P2-01）|只影响新解析；已入库缺页不会自动补齐|
|ocr-adapter/app/config.py:135、:153–159|vLLM单次最多4页；MinerU apply15/upload25/poll100/download20秒；zip压缩/解压均80MB|adapter环境默认|backend_timeout/超限拒绝；不把第三方服务自身页数限制冒充已知值（P2-01）|adapter镜像独立；实际env覆盖未取|
|backend/app/kb_worker.py:530；document_distillation_worker.py:146|KB并发2/job1800秒；蒸馏并发1/job默认3600秒|worker配置|超时任务失败；OCR总1740给1800留控制余量（P2-01）|进程现行配置；并发不是自动丢队列尾部|
|S/general_authoring_agent_service.py:109、:369、:583；C/config.py:947|Skill工具/模型轮=5+32files+4=41；workflow=20nodes+40edges+4=64次工具/模型轮；turn240秒|平台推导+环境默认|authoring_turn_budget_exceeded，整轮取消（OK-07）|保留runtime发生于已确认修订；作者生成预算是当前服务规则|
|S/general_authoring_draft_store.py:13、:15、:846|草稿/会话TTL均24小时；分析超过自身deadline标analysis_timeout|Redis持久化/生命周期|会话或分析过期不应冒称Skill执行失败；本次未查询Redis会话，不能给出真实命中数（OK-07）|过期不被保留原runtime自动续期；需按现有会话操作恢复|
|S/general_authoring_draft_store.py:16；general_authoring_session_service.py:1211、:2439|会话20用户轮；历史选择40000tokens约80000字；单条32000字|平台/会话状态|超轮拒绝；历史选择保留核心上下文，不应假定所有旧对话都在模型里（OK-07）|既有会话累计不重置；原稿持久化不等于全部送模型|
|C/config.py:975–977；backend/app/schemas/general_authoring.py:301、:340|Studio限文件开关默认false/max8；bundle32文件、每文件262144字；工具32、checks100|环境默认/schema|请求/草稿校验，不静默应用一半（OK-07）|实际开关未读；保留原runtime的资产/合同不自动变新模板|
|S/authoring_form_describe_service.py:31；backend/app/schemas/author_shape.py:64|describe262144字节/name20字；shape20字段/20节/requirement262144字|平台schema|拒绝或显示名缩短，结构生成有界（OK-07、P2-08）|旧形状保留历史默认，不能推定任意结构均能输出|
|S/general_task_service.py:1666、:1684；author_result_service.py:28、:494|整理300秒、开调用至少余10秒、8000输出、2次|平台+父deadline|整理失败留原始结果、标人工（OK-08/P2-08）|旧版本未声明shape就不进入；保留shape按旧合同|
|S/general_task_service.py:158、:561、:723；C/config.py:951|进程executor4；自动恢复最多3；旧清扫2小时；心跳默认600秒|平台/环境默认|中断/过期标失败/有限恢复；不应把业务not_completed当worker死了（P2-07）|旧活跃运行身份/成功结果不覆盖|
|S/scheduled_task_service.py:94、:109；backend/app/api/v1/scheduled_tasks.py:31|每用户任务默认10；task timeout默认600/max3600；重试默认0/max5|环境默认/任务声明|创建拒绝或执行重试；overlap policy另控跳过（P2-03）|旧任务保留配置，改默认不回填|
|backend/app/scheduled_worker.py:223、:344|并发2/job1800秒；task timeout只注入policy.timeout_override|worker常量/任务声明|外层超时与内层预算可能不一致（P2-03）|旧定时任务不会自动匹配新内层T|
|S/deep_agent_tool_runtime_service.py:161–163、:210、:3190|命令30秒；read_file12000字、write_file256Ki字、list200条|平台工具常量|越界拒绝/分页读/超时错误；写可分批append（OK-10）|旧技能新调用受当前工具限制；提示词不能放宽硬顶|
|S/sandbox_backend_adapter.py:344、:662；sandbox_build_service.py:37；sandbox_build_worker.py:53|命令实际min(requested,session_timeout)，session默认120秒；build1500/worker1800秒|环境默认+容器后端|Docker命令超时可封闭/移除会话；nsjail返回timeout；build失败记录（OK-10）|容器后端语义不同，不宣称全部同一取消效果|
|S/tool_runtime/rich_document_draft_tools.py:22；rich_artifact_tools.py:26|单次draft增量8Ki字符、draft总256Ki字符；artifact单次写256Ki字符|平台富文档工具|增量/总大小校验失败，需拆分；不能靠一次长工具参数写无限文件（OK-10）|旧技能调用当前工具同样受限，已保存文档不重裁|
|S/tool_runtime/network_safety.py:14–18；file_tools.py:23|网络connect5/read15秒、redirect3、响应1MiB、正文20000字；文件helper256Ki字/30秒|平台工具|截短/报错受限内容，不可宣称网站全文已读（P2-05、OK-10）|当前工具规则；旧模型仍需识别返回标记|
|S/tool_runtime/reference_data_tools.py:21、:56；skill_rules_tool.py:13|说明书最多10节/每节4000字、不可用最多3次；规则节4000字|平台工具/本地资料|资料缺失/不可用回执，结论降人工；不等于模型可补造缺资料（OK-03）|工具可共享；旧技能未开放/未迁移不会自动获得新能力|
|S/tool_runtime/evidence_contract.py:16|结构结果JSON≤8Mi字符；case snapshot64KiB|平台验证边界|超量拒绝，防不可核对的巨大结果（OK-12）|现行宿主验证；冻结回执不改|
|S/batch_export_presentation.py:33|Excel cell32767字符|导出格式/平台渲染|明确“内容过长已截断，完整内容见运行详情”（OK-11）|旧结果新导出也按此渲染；原始记录不改|
|frontend/src/lib/api.ts:5062；document-distillation-workbench.ts:732；FileDetailPanel.tsx:350|验证等待120000ms/poll500ms；资料poll5秒/总30分钟/连续错误3次|前端等待/调用选项|停止等待并保留编号/提示手动刷新，不重新试跑（OK-09）|当前前端可展示旧运行；不修改后端状态|
|backend/app/llm/provider_quota.py:19、:169|账号额度熔断冷却60秒；探测窗口至少600秒或request timeout+30秒|平台provider熔断|明确账号欠额码才暂停批量，提示充值后继续；普通限流不混作欠费（OK-12）|当前传输门禁适用；不改变业务预算，不调用任何禁用模型|
|C/config.py:719–722；backend/app/llm/registry_runtime.py:680、:723|全局默认max_tokens2000/timeout90秒/retry2即总3尝试；调用方覆盖|环境默认+调用generation参数|HTTP/length/parse失败或有限重试（P2-07）；不是registry每模型统一2000|版本显式generation、运行冻结O优先于泛用默认|
|S/llm_registry_service.py:118；S/runtime_limits.py:48、:71|已启用6模型中仅qwen3.6-27b有accepted191239/effective100000/output16384；另5容量NULL|本次两端registry SELECT实值|已知O夹紧max_tokens；未知S回60000/O未定；路由与请求超时分层（P2-07）|只改registry不改旧冻值；保留原runtime不保证改路由/容量|
|C/execution_settings.py:41–46；S/general_task_service.py:4870、:4908|流content idle20秒、tool args idle120秒；病历单次request timeout至少360秒再受剩余预算夹紧|环境默认/调用路径|timeout与总T不是同一限制；reasoning/参数阶段需分开诊断（P2-07）|当前传输实现适用；未取部署env不声称实际就是默认|

说明：目录中同组内有风险和正确保护并存，例如“有分页”是 OK，“总预算不够翻完”仍是 P1。没有把未启用影子预算、前端等待、审计预览截短，当成已强制的业务执行上限。

## 两端近 30 天运行停止原因统计

口径：从 `output_object_json.completion.stop_reason`、`material_coverage.stop_reason`、trace顶层和 `agent_trace_json.steps` 中已知停止码读取；同一 run 同一原因去重。**同一 run 可有多个原因，行数不能相加当失败运行数。** 完整/不完整是保存结果中的 completion.status 或 analysis_completion；没有这些字段的记录不强猜。失败列是外层状态，可与内部不完整重叠。`findings_complete`、cancelled、protocol_error、execution_interrupted 都列出，但不一概算额度故障。

### 本机

|原因|运行数|内部不完整|内部完整|外层failed|典型run id|
|---|---:|---:|---:|---:|---|
|findings_complete|858|78|780|0|`6d3e0b2e-adaf-4ac1-85b7-94c693e6d768`|
|cumulative_input_cap|445|346|99|1|`f13aee54-63ba-48de-b092-65a643f0fb0e`|
|tool_call_repeated|113|101|11|1|`08bbb1f4-126c-4d93-b082-3cba20dbda24`|
|max_steps|60|56|4|0|`b57b3b36-d073-4ca8-8548-f6dae0bb5b84`|
|item_submission_correction|56|56|0|0|`3fe93dcc-1b3a-48ea-a3ca-9f720a559c33`|
|model_attempt_cap|55|55|0|1|`c157e4bc-caa9-462d-9b23-42d8e2f021e8`|
|input_cap|54|50|0|2|`60251817-542c-4383-b482-bd52e8eb1f0c`|
|findings_required|12|12|0|0|`6ee064f8-39a2-47c3-9324-707f164a9292`|
|execution_interrupted|7|7|0|0|`6e8799f6-0b8c-49e5-bcbe-483298189d51`|
|prefetch_time_cap|6|6|0|0|`9d45a38f-f5d6-466d-a2d6-baba73249bfe`|
|time_cap|6|6|0|0|`49c48afe-0da9-4f82-afc2-2e0a1d1ecef7`|
|cancelled|4|4|0|0|`9d78ce99-0c3e-4fd8-a65d-742a08c06eba`|
|prefetch_response_cap|2|2|0|0|`8b1f3d45-e997-42c8-8c9e-e44b7660e383`|
|protocol_error|2|2|0|0|`1ff6b890-842b-4fb5-9ff8-dc064b44ed95`|

外层状态/运行路径：deep_agent/failed=136；deep_agent/success=4631；workflow/failed=6；deep_agent/cancelled=21；default/success=1；workflow/cancelled=3；workflow/success=148。

### 中间机

|原因|运行数|内部不完整|内部完整|外层failed|典型run id|
|---|---:|---:|---:|---:|---|
|cumulative_input_cap|125|94|30|1|`19809110-f9ab-4314-b341-647224803774`|
|findings_complete|61|5|56|0|`c95a6cc4-4328-42ff-ab36-3b7a7a7cee9b`|
|tool_call_repeated|15|11|4|0|`48a69d29-ea33-4c23-ae26-73df9c9ef13d`|
|input_cap|11|4|0|1|`44b3a607-3e85-4ba3-a22d-725432b7115e`|
|model_attempt_cap|8|8|0|0|`91a8434d-2fb2-4511-8fdb-defaa0b16d9f`|
|time_cap|5|4|0|0|`29cd658f-7cea-4995-be2a-22c7706dadad`|
|execution_interrupted|3|3|0|0|`69ab8dcc-9a8a-4ee4-af3b-28750c0f25df`|
|item_submission_correction|3|3|0|0|`af9da6a2-613b-4a4a-b684-2664f3bcb90d`|
|decision_batch_input_cap|2|0|0|0|`5c2b73bb-0d24-4576-92d9-b103f807df60`|
|output_truncated|2|2|0|0|`0be16e4d-b499-4061-8ae3-b7c9c6c7b9e3`|
|max_steps|1|0|0|0|`215494da-6e32-4f2a-84f0-3a46f490f1fa`|
|decision_collection_stalled|1|0|0|0|`5a55b4fd-0d53-450e-83e3-c701750e6216`|

外层状态/运行路径：deep_agent/failed=75；deep_agent/success=1376；workflow/failed=1；default/success=2；workflow/success=52。

### 普通对话 / Source QA 补充

普通对话不是全部写进 general_runs，另查了 `chat_agent_turns` 与 `agent_host_runs`。下表仅列与预算、超时、队列过期相关的持久化错误，不把其它模型/权限/证据故障混入额度统计。`chat_turn_` 是问答轮编号，`agent_run_` 是 Node 运行编号。TimeoutError 本身不能证明命中了哪层数值。

|位置|原因|次数|典型编号|
|---|---|---:|---|
|本机|上述类别未命中|0|—|
|中间机|TimeoutError:|4|`chat_turn_4afebf9512d4192600a3c42536061c705f7982d742362676`|
|中间机|ValueError:source_qa_cancelled_or_expired|1|`chat_turn_b97e98f31a26714e81f4259dfe27831a92e5fe078bec03e2`|
|中间机|agent_controlled_local_model_budget_exhausted|1|`agent_run_6085be89562553291f859122ab2deb9324ccd2a89d564159`|
|中间机|source_qa_queue_expired|1|`chat_turn_68d95911a89831c790a89eea975ded1daf7d10d5cf9936ac`|
|中间机|source_qa_worker_expired_consumption_unknown|2|`chat_turn_00869310db7dc27383337cef3f0b4c48f82dedae96925ae2`|

中间机 agent_host_runs 近30天：terminal314条、active2条，已持久化最大 current_round=30；不是48次父上限已经触发的证据。没有用 agent_events 的回放窗口大小推断消息丢失。

### 对统计的必要解释

1. **部分历史问题已有后续修正。** 表格累计额度旧样本中有冻结 C=12,000,000；新样本已见 C=119,640,600。当前 `derive_budget` 不再统一封顶12m，按300对象推导；`apply_budget` 仍有每对象公平份额。历史 stopped 不能证明现在的同一入口还在用旧父池。单病历正文公式的88条正式不完整记录则单独列在P1-01，未与此混淆。
2. **冻结与版本不是同一回事。** 本机有4709条含 `_runtime_limits`、237条没有；中间机1464/42。通常旧版本新跑会获得当前平台冻结预算，但版本内显式 policy/material/协议、以及保留原runtime的字段不会被抹去；已开始运行的冻结值不会回填。
3. **错误表不完整不等于没有故障。** 入库请求里见 `parse_failed/index_failed` 等通用码，无法据此确定是240页、1740秒或provider超时；本次没有把它们塞进精确额度计数。`record_object_capacity_exceeded` 等在general_runs.error_text为0，也不涵盖创建run前的预检阻断。
4. **当前已有完成情况展示。** `backend/app/services/check_result_completion.py:55` 从旧/新保存结果推导；`:70` 汇总停止原因；`:85` 允许全表台账完整后正常预算收尾。前端 `RunResultRenderer.tsx:67`、`CheckItemsReport.tsx:91`、`PatientRecordReport.tsx:125`、`SkillRunsBoardPage.tsx:193`、`BatchCheckSummary.tsx:78` 已接线。没有据外层success断言用户被完全蒙蔽，也没有声称本次实际打开浏览器确认每个页面。
5. **现有额度统计确实有漏报口径。** `execution_budget_audit_service.py:338` 仍用 `status='failed'` 且错误文字含 `exceeded max_steps` 识别 max_steps failure，会漏掉这次大量 `success + not_completed/partial + stop_reason`。这支持下面的统一建议，不是新增一条业务执行上限。

## 最短的通用建议（只建议，不实施）

**复用已有 runtime_limits、trace 与 check_result_completion，在终态生成一个统一“命中限额”摘要，并让运行记录、结果页、批量汇总和离线统计读同一份摘要。** 至少包含：实际限额名/值/单位、来源与冻结版本、已用量、命中的阶段、剩余未读/未提交范围、最终完整性，以及可执行的下一步。已完整提交后正常收尾与确实漏项要分开统计。

Now：先把现有 stop_reason、material coverage、completion 和 workflow error 接到这一个只读统计口径，补齐 `output_truncated/prefetch_*` 中文原因；把本次反例做成容量回归输入，明确“清单为空、正文+依据、大于30/50对象、长文件后半部”这几个预算前提。复用现有测试/样本与结果组件，不新建服务。

Later：再用离线按日统计看“某版本/某路径因何上限未完成”，按真实失败率校准预算。不要先造一个大监控系统。

Not needed：全平台无差别放宽、移除所有硬顶、重写运行器、改全局模型、自动迁移所有旧技能，或把缺失说明书数据当成token上限修。

## 可复核的只读查询口径

字段先通过 `information_schema.columns` 确认。核心去重逻辑如下；实际查询还取了各行状态、完整性与示例编号。

```sql
BEGIN READ ONLY;
WITH b AS MATERIALIZED (
  SELECT run_id,
    COALESCE(NULLIF(output_object_json,''),'{}')::jsonb AS o,
    COALESCE(NULLIF(agent_trace_json,''),'{}')::jsonb AS t
  FROM general_runs
  WHERE created_at::timestamptz >= now() - interval '30 days'
), reasons AS (
  SELECT run_id, v AS reason FROM b CROSS JOIN LATERAL
    (VALUES (o#>>'{completion,stop_reason}'),
            (o#>>'{material_coverage,stop_reason}'),
            (t->>'stop_reason')) r(v)
  UNION
  SELECT run_id, v FROM b
  CROSS JOIN LATERAL jsonb_array_elements(t->'steps') s
  CROSS JOIN LATERAL (VALUES (s->>'reason'),(s->>'stop_reason'),
                             (s#>>'{audit,failure}')) r(v)
  WHERE v ~ '(cap$|limit$|^max_steps$|^max_rounds$|truncated|^findings_complete$|^tool_call_repeated$|^item_submission_correction$|^execution_interrupted$|^decision_collection_stalled$|^findings_required$|^provider_error$)'
)
SELECT reason, count(DISTINCT run_id)
FROM reasons WHERE reason IS NOT NULL GROUP BY reason;
ROLLBACK;
```

审计结论：**报告已完成；执行完整性现状 CHANGES REQUIRED。** 优先处理P0现有任务以及P1中的预算前提、枚举分母和静默截断；其余保留有边界的保护机制。本报告没有授权或实施修复。
