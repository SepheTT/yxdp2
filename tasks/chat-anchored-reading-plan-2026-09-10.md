# 命中位置有界阅读：现有闭环增补计划

状态：R2 READY，已完成无上下文独立计划复核及实现范围 closure review；实际答题验收另列。承接 be921e88，不重写上一轮结论。

## 1. 目标、事实与范围

工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-medical-kb-main-integration-20260909`。保留现有未提交报告、生成物及历史证据。原题 session `5bf74707-5e81-4183-a943-f7cdbce7d868` 实际 292.857 秒、21 模型；12 读取仅取得四项，不是回答成功。

直接证据在 `tasks/evidence/chat-evidence-completion-loop-20260910/real-frozen/original-records.json`：Find 命中目录第46页，却把文档续读 ref 与命中 ref 同时以同文件名的无类型 handle 展示。模型一次选择了说明页续读。`_public_read_descriptor` 在 unified_read_ref 分支丢了 page/locator/kind/preview。精确 `open_bound_units` 只读命中行，无 next_cursor；`browse_bound_units` 已能沿权威 chunk_order 连续读，但只从文档起点/已有续读 cursor 开始。

唯一目标：模型能明确选择命中或浏览，并从已授权命中处查看有限完整原文窗口和前后邻近窗口；在现有普通 Chat 同题补证/修订/重审/发布链中实际完成原十药问答。不改检索/Top-K，不新增词典或充分性分类器，不增预算/调用上限，不替换模型，不改 Skill/消息架构。

## 2. 最小版本化改造

仅新普通组合 run 采用 v16（继承 v15），旧 v15/v14/独占资料/document_source_qa 不改读取合同。Node 启动 Query 共用已有 schema；后续、恢复从本 run 持久回执识别 v16，并保留 v15 的修订/关闭/预算规则。

### A. 描述而非制造发布权

v16 的 read_refs 明确 Host 生成的 kind：document_start、next_window、previous_window、anchor_window、exact_unit。保持单一 `read_ref` 参数，不让模型输入页码、起止位置、scope、原文。命中描述保留 authoritative page/locator、原 Find preview；预览一直是 navigation_only，完整已读集合只有实际 Query/Read 返回的 canonical units。

新 Find 每个精确命中可同时发一个 anchor_window cursor（不预取/不增加已读）。模型在 matches 中看到窗口 ref、原 exact ref 和范围说明；当前 read_refs 保留尚未使用的全部入口，类型/定位不会被 compact 丢掉。引导有多项邻近条目时按窗口读，证据已够则直接 Explain，不强制 Find。

### B. 复用授权投影窗口，从命中附近开始

新 cursor 的 Host hash 绑定：同 run/attempt 授权 binding、document/file/parse/projection/IR/hash、原 Find 的完整身份、方向/正式顺序位置。模型不能改这些字段，未发放、跨 run/版本/ACL 变化仍拒绝。

读取时先按现有 exact Open 方式重读并核对锚点身份/hash，使用已有 gateway/fetch_evidence 恢复合法单元，不能以预览或 parent 定位制造证据。提炼最小共用身份核验函数避免另建旁路。读取序来自 projection chunk_order，不按哈希排序。

复用 `browse_canonical_children` 的边界/封印/恢复能力，只增受限反向参数（before_chunk_order），旧 forward 行为不变。around 固定最多四个前序单元、锚点和三个后序（合计最多8）；两侧各至多一条 lookahead，内部最多10条，仅判 continued 状态，不计已读。返回所有单元按正式原文顺序。分别提供 Host 的 previous/next cursor，前者可用同 gateway 反向选最近8个后恢复正序，后者继续已有 forward 窗口。必须可读取锚点之前的范围，否则第284行无法覆盖前面条目。

锚点优先实际预算：先完整重核和核算锚点，它超12k/剩余累计容量、类型未知或身份异常时明确失败，不返回一堆邻居冒充命中已读。锚点可完整放入才消耗其字节，再分别从紧邻向外加入前最多4、后最多3项；每一侧遇到类型/结构障碍或字节不足就在该侧停止，不越过它。另一侧可以读取，但必须公开 blocked_directions 和 anchor_delivered。交付列表最终恢复原文正序，不能以“按正序拼装”让前文抢完锚点预算。

previous/next 仅按实际交付的最小/最大 chunk_order 生成，不用预取的 lookahead 推进。窗口字节不足可保留停在未交付项之前的续读，类型/超大单元障碍的该侧无可越过障碍的 cursor；has_more/blocked/可继续分别报告，不宣称穷尽。单向后续窗口最多9条用于8交付及该方向lookahead，另一侧至多1条仅判断有无边界，另加每次锚点全文重核1条，故内部最多11（实现复核时补正先前漏算的重核，不改变8条交付预算）；反向先近后远核算字节、最终返回正序。只要实际未送达就不加入 read_units。F 必含多字节锚点+大前邻居、锚点超限、反向部分窗口与前后游标边界。

所有窗口最多8个完整单元、12,000 UTF-8 bytes，累计 source 和真实模型输入沿 v15 硬门禁。超大/未知/不支持单元/剩余 bytes 不足明确返回；不截单元、不悄悄越过障碍并称完整，不把未发给模型的 lookahead 计入已读。原表头/合并单元/脚注继续现有结构物化与发布前重核，每个单元分别保留身份。窗口只是原文邻近，不表示相邻项医学等价。

以原持久 browse_cursors/used_cursor_refs/read_units/open_descriptors 保存新 cursor 和已读；重放不重复采用，前后读到旧单元仍复用原 ref。anchor 是新明确版本读取，不悄悄改变旧 exact Open。没有第二套数据库/工具/执行器。

### C. 原出口与预算不变

Python/Node 公开与接纳都来自当前 v16 receipt，新增导航字段在最终公开结果序列化前加入，计入已有 payload 门禁。引用未实际送达不能 Explain/Select；完整候选仍经隔离审核和原 finalizer。最多16局部模型/工具、12读取、48父模型；保留修订和最终化空间，不仅改变文字。

## 3. 验证和交付顺序

1. 独立 reviewer 读取本计划、相关当前代码与上述旧 run，限定在这两个接点；阻塞修正到 READY 后开发。
2. F：两个同文档 handle 可区分；已发 anchor 的窗口包含前后合法单元；正序不依赖 id，前/后继续可达；Query已够无需补读；unknown/table身份/oversize/ACL/版本/错scope或run/篡改/ref重放/字节边界拒绝或显式未完成；所有已采用 unit 必须真实已读；v14/v15 与独占入口回归；最终公开对象/Node实际输入不丢描述或多计已读。
3. E-controlled：复用现有 isolated runner 与正常 TXT parser/IR/projection/index，不手插 receipt/改排名。保留短成功和审核后补读修订两条；新构造长文档，首次 Query 未含目标，Find 在靠后命中，选择窗口后反向补读早于锚点的必要条目，再完整 Explain/Review。验证真实 Node/Python、传给模型的全文、DB/finalizer/artifact/SSE/history同版。控制 provider 只证明技术流程。
4. 冻结实现、runner 与原十药输入，沿现有获准 Registry36 deepseek-v4-flash/aiapi.chocwell.com 路由和本机测试 KB 原样一次验证；另一次现成短对照及同 Chat 普通追问。绝不将参考答案/目标页码/动作注入模型。原问题逐项、依据、遗漏、实际工具/模型/时延单列，失败留存不追认。发生新失败先离线定位，非盲目重复改提示词刷分。
5. 原问题实际读齐仍有生成/审核失败时沿当前责任模块做证据支持的最小修复；若需增预算、扩检索/框架、越权/改资料，停止该扩展并具体报告。只修源码与必要回归，不因一个测试绿就完成任务。
6. 更新服务前确认无正在执行的新 run，保留 be921e88 和数据。因为当前 backend --reload，修改生产 py 前检查活动执行；有用户运行时先做工作树外隔离副本/patch，待空闲应用，不中断用户测试。用本工作树 canonical start/stop 脚本更新本机，不停 infra/不清数据；最终保持运行。允许本地检查点、不推送/合并。更新主报告和实际页面；无重新打包所有历史。

## 4. Now / Later / Not needed

Now：这两个读取接点、已有全候选闭环集成、针对性实际答题与页面交付。Later：资料不可达或原阅读能力之外的新缺口据实列出；不以失败收口代替解决。Not needed：新 Agent/数据库/检索、医学词典、产物 Skill 优化、全部历史重跑、远端发布。

## 5. 实测后的同范围增补：审核逐段引用 schema

3dfbe50f 自然原题 run `agent_run_7e262338607fad15ebcfe79022e8016631f2597db724976c` 已经经 anchor/previous 实际读齐十项，Explain四段覆盖十药。审核返回 complete，但 segment-4 supported 的refs追加了候选该段未引用的分类行 `unit:24704f7c4484e978d0892e21cae79433`。现有 `_validated_segment_reviews` 正确拒绝为 limited_explanation_review_invalid；没有发生错误发布。旧模型可见review_tool只约束ref为任意非空字符串，而“supported只能引用本段已引用refs”仅写在system prompt，缺少同源schema约束。

这是第3节第5项授权的已读齐后发布阻塞，不再改阅读或预算。拟在新v16 review context添加版本化 `segment-bound-review-tool/v1` 形状：按实际冻结candidate各段生成 items.oneOf；supported分支的segment_id固定、refs enum仅该段候选所引refs（至少1）；unsupported/conflict/unknown分支仅整个已读workset refs（可空），供诊断而非新支持。条数精确为候选段数；保持Host顺序/身份/hash/来源和完整审核校验不变，不自动删除多余引用、不更改verdict、不恢复自由正文或新增审核重试。旧v15及旧已发review对象不重写。

F应证明真实失败response旧schema可容纳、Host拒绝、新schema也拒绝；合法supported、跨段误引用、未读引用、diagnostic refs、stop均测试，Node实际投影保留该schema。本地受控仍走现有三条链，不为通过造审核回执。若schema扩展被现有资格/供应商拒绝明确保留，不换路由。

当前已冻结3条真实运行先完整结束，不边跑边改。修复冻结为单独检查点、保存改前/改后；只针对本次具体阻塞再一次原题与短对照/普通追问，不重跑历史题集。原3dfbe50f失败永久保留，不能计成功或覆盖日志。实际答案与引用仍离线逐项核对，不把schema合法等同医学支持。需独立closure review后进入此小修复。

## 6. 生成端同一引用合同遗漏

0425689b真实短对照已通过新schema审核并发布；原题又已读齐十项，但Explain第四段给出未发 `unit:15fc6942c48148e2514f11ccb06e16d`，build_explanation_candidate正确拒绝。独立复核纠正初始归因：它混合了目录罗沙司他ref前缀与PPI兰索拉唑相互作用ref后缀，不能断定意图引用哪一条，更不能自动替换。不是源文变化/权限错误。原记录 `real-review-shape-frozen/original-records.json` 保留。生成端Node只对Select绑定refs enum，Explain/Revise的refs仍为任意字符串；该候选格式错误还直接映成source_invalid终结。

同范围最小收口：新普通run用v17继承v16阅读/审核/所有预算，旧v16和历史结果不改。Node对Explain/Revise每段evidence_refs enum约束为当前实际已读集合；不改ref命名、不匹配/替换错误ID、不删正文。Host在冻结candidate前仅检测字符串ref不在本run已读集合的明确协议错误，通过原 `_recoverable_protocol_result` 返回真实invalid_refs和当前工作集、动作，模型自己纠正；错误调用照常计入现有16模型/工具上限，不加重试次数或模型额度，不将源hash/ACL/type/结构错误变可恢复。修正后candidate仍全量审核；若refs已合法但语义错误，不能称通过。

F覆盖合法Explain、未发/跨run错ref拒绝且没有候选/发布、纠正后审核、预算尽头不再承诺Explain、v16保留原拒绝行为。受控链补一个错ref→同集合纠正→全量审核的技术例，不外发新资料、不改排序。无上下文review后修复，先冻当前已结束批次，保留其失败，不拿多次重跑概率当因果证据。最终针对原题再一次；不继续扩建检索或新增审核Agent。

## 7. 真实拒绝审核返回修订时的预算基底

dc8ddb50原题已结束，172.335秒/11模型、19完整units（4453原文字节），refs全部合法。首轮审核正确拒绝只凭表头确认十药及额外未引用条目，但尚有局部轮数时被 `agent_controlled_terminal_input_budget_exhausted` 关闭。真实review invocation `01a08bab-e5ab-7131-b342-ab113185c22d` 的私有Host projection：隔离review input=69909，parent continuation prefix=149927、suffix=19887。公开Explain自身117173字节，其中reviewer_context66048、units43020、candidate2811。预算在保留该Explain完整副本后又加下一完整工作集，正式下一轮却会compact旧Explain；另原基底已project为stop工具，不能简单减字节后冒充未来Revise工具预算。

新v18仅继承v17并收口review→generator测量：qfoModelBoundary仅在v18已冻结review实际dispatch这一轮，在原持久预算fact的continuation_payload保存strip后、compact/project前的activePayload（仍与run/attempt及hash绑定）；非review Query/Find/Read等轮次、旧v17及completion preflight继续保存原projected基底，不能把raw历史带入其旧预算。实际外发仍走原compact→project→isolate。Node仅对v18已冻结review返回边界，使用同一原生compact/project函数和原完整工具schema制作预算模板：当前真实已读units/ref/cursor与候选hash不变，下一允许动作取review后可能生成动作的超集，schema保留对应字段/enum。附加的Host预算占位对象仅用于计算，不写工具回执、不交模型、不增加已读或调用次数；投影完成后整段占位文字由Python实际公开result字节替换。旧历史原文只按正式下一轮相同compactor成为hash回执，最新完整工作集保留。模型/工具字段超集是可验证保守上界，不冒称实际下一请求字节严格相等；真正外发仍有现有Host输入硬门禁。旧v17和completion preflight预算不变，不提高192k/16轮/48k。

F覆盖真实117kExplain+新完整工作集的旧假超限、下一Revise工具schema枚举/上下文开销、原文/拒绝候选/全部已读refs不丢、预算上界大于等于正式compact→project的实际请求、未知/旧合同不激活新测量。实际E-controlled以多条较长但总原文未超限的普通TXT和既有partial→修订链制造同边界，保存Node真实输入字节与测量上界及同版消息；沿正常parser/IR/index不改检索排序。若真实实际请求仍超过上限则如实停止，不摘要原文或改额度。独立计划READY后做必要修改，保留前轮失败；F/E通过及冻结后原题仅再一次验收。目标仍为原题真正发布，不是把预算错误文案修好。

## 8. 最新真实截断：先观测，不凭相关性改业务

348cfb87原题已结束，245.025秒/9模型，29完整已读units、4段候选；两次Review都output_tokens=16384且stop_reason=length，未进入Review工具，因此并未再次命中§7预算边界。独立复核：与此前v17正常Review相比，system逐字相同，参数相同，schema仅多161字节（8697 vs8536），输入31849 vs25646tokens；当前schema完整Unknown和Stop均可满足，不能认定schema不兼容或输入增长就是原因。旧capture只有model-stream事件，chat_stream不计reasoning_content；本机当前reasoning_split/enable_thinking均false，但上游默认未知。没有原始字段统计，不能编造推理循环或认定上游零输出。

暂不新增业务行为、调整模型/schema/额度/重试，也不再次原题抽样。只在现有stream transport累加无正文计数：已解析SSE块、delta.content/reasoning_content/tool arguments的UTF8字节/块数、非字符串reasoning形状数、终止原因。沿既有内部terminal_receipt和opt-in evaluation capture保存；不加入公开model-stream、用户SSE或消息正文，不存推理文本/secret，不改解析、输出、审核、拒绝或重试行为。异常/取消计数仅是已观测前缀，不冒称完整响应。F需证明reasoning-only length、普通正文、工具片段、未知形状、错误/取消原行为不变；未开启捕获不新增文件。独立closure后才能考虑现有原生链上一次最小有观测诊断；当前尚未授权新的入口/绕过执行器，不为取得观测伪造run或receipt。这个步骤只证明观测可用，不是修好了十药原题。
