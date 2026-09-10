# 普通 Chat 同题补证—修订—重审闭环：实施计划

状态：R2，2026-09-10 18:54 CST 上下文隔离 reviewer 限定复审 READY，进入开发。R1 的 NOT READY 原因单独保留。READY 仅指计划可开发，不代表代码/真实任务已通过。

## 1. 唯一目标和起点

在现有普通 Chat 的同一原生父 turn/run 中，让被审核判为不完整的资料候选具有合法、有限的补读和重新提交路径；保留已经真实送达模型的完整证据，不通过结束局部任务、重复 Query 重置工作集来修同一个回答。最终仍由原审核、finalizer、Chat DB/SSE/history 发布受审版本。

实际工作树：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-medical-kb-main-integration-20260909`。
起点 HEAD：`7f9d4cf764d7aa72f790a0fc24423e04858252f0`，分支 `codex/medical-kb-main-integration-20260909`。
已有 tracked 差异为 agent-runtime/dist 生成物，另有大量历史未跟踪证据。全部保留，不 reset/clean、不回退、不整包提交。当前医生服务来自该工作树；更新前再次核对实际 PID、工作目录和活动 run。

完成判定分开记录：

- 工程：同题审核拒绝 → 合法 Find/Read（按需）→ 基于同工作集修订 → 全文重审 → 原 finalizer 发布的真实路径成立；负例不能绕过来源或审核。
- 原问题：按原始输入逐项核对十个药品及剂型，明确依据文件版本、原文位置和未核实项；不能把三项/五项当十项完成。不预定所有项目都应回答“是”。真实运行不通过必须保留原因，不能用固定测试替代。
- 交付：普通 Chat / Skill / 下一用户 turn 不被 QFO 锁定；本机服务更新后可用并保持运行，源码与远端状态分开报告。

## 2. 已观测因果链，不把推测写成事实

证据：现有主报告第 15 节，`tasks/evidence/chat-review-truncation-20260910/verified/live-records.json`、`live-runtime-tail.json`、`model-captures/`。

原问题新 run `agent_run_3da7ac968bf2ec98f2dc6e65963a7076ebd746b9a54e9e17`，958.261 秒，48 主模型调用、46 工具动作；两次 review 正常完成但 task_completeness=partial，候选分别只核实三项和五项，没有正式答案。保存的失败不能重算。

静态与运行证据一致：

1. `agent_controlled_excerpt_tool_service._allowed_actions_for_state` 和 review 拒绝分支只给 revise/stop。
2. `_apply_structured_revision` 只允许 replace/delete 非 supported 段落。全部段落 supported 但整题 partial 时无法追加缺项；六段都占用时也无法合并重排。
3. 实际第 16 个工具为审核后的 Read，被拦截并局部结束；工具动作已接近 16 上限，读取 12 上限也已用完。仅开放一个 action 不会解决这个实际预算事实。
4. 公共 `execute_controlled_excerpt_tool` 内联局部终态适配又给 Query；`_prior_results` 丢弃 last local_completion 以前的状态。实际发生 5 次 Query，模型没得到一份跨这些局部任务的完整回答。不是已有资料不存在。
5. `_recoverable_protocol_result` / no-tool recovery 把父 host_current_round 与局部 16 上限混用；第二局部任务中的非法动作可能被立即终结。需要区分计量身份，不提高上限。

上一轮已修的审核截断一次恢复和终态显示保留；本轮不再把它们当回答成功。

## 3. 最小合同变更

### 3.1 新 run 明确版本化，旧绑定不改

增加普通组合 Chat 专用的 completion-loop 合同 v15（继承 v14 的来源、类型、容量与发布规则）。仅 `build_composable_qfo_contract` 为新原生 run 冻结此版本；独占资料绑定及 document_source_qa 继续原版本。旧 v14 修订规则及历史 hash 不改。具体接线选择共同启动 schema，不新增会话全局版本替代 run 身份：

| 边界 | 唯一版本来源和动作 |
| --- | --- |
| 尚无本 run QFO 回执 | 保留现有共享 Query 起始投影；v14/v15 此步字段完全相同，不提前暴露任何 revise 字段。Node 的启动参数只代表共同 Query 形状，不代表新 run 升版。 |
| 执行 Query | Python 从本次 Host `frozen_target_json.composable_qfo_contract` 及其 hash 选择 v14/v15，非组合入口不得执行 v15。 |
| 后续生成、重启恢复 | 当前 run/attempt 的持久工具回执明确携带 tool v14/v15，Node active state 依此投影字段；不能由会话开关或最新全局常量替换。 |
| executor ToolSpecs | 复用现有冻结 superset（已含 explanation_segments、base_candidate_hash、segment_revisions），不改旧 frozen schema。v15 模型只看 full candidate 字段，v14 仍只看 patch；Python 分别精确校验。 |
| 独立审核与截断恢复 | Python/Node 同时显式接受工具 v15 的既有 review execution v2；身份和内容 hash 规则、单次容量不变。v14/v13 及更早分支不改写。 |

v15 的专用操作指令随 Host 当前公开回执提供，不改变旧 run 冻结 prompt。增加首轮共同 Query、v15 后续/恢复、v14 恢复三个实际投影测试；未绑定/独占入口不接受该新状态。

### 3.2 同一活动局部任务继续，不跨任务偷渡证据

在现有 receipt `_host_state` 保存原局部 question、rejected candidate/review、revision index 和已读工作集，读取沿原 `read_units`、cursor、去重、授权和版本链追加。

- pending candidate 仍只能 review/stop，禁止边审核边改原对象。
- review 失败且仍有完成空间时，清除 pending 发布资格，保留拒绝对象作为修订基线；允许按真实状态 Find/Read 或 revise/stop。
- Find/Read 后仍带同一修订基线、审核诊断和完整已读工作集。引用不得退回 Find preview/parent，也不从其他 run 或已完成局部任务直接提升为本题证据。
- 在拒绝态不能以 select 或另一个 explain 绕过整题审核；必须 revise 后全量重审。
- 活动任务不增加 Query。成功局部完成后仍允许其他合法资料子任务、Skill 和普通回答。
- v15 的 Stop、预算/协议/读取失败、修订后审核拒绝统一在原局部终态适配中写入有 hash 的 `qfo_closed_for_parent_turn=true`。同一父 run 此后不再公开或接纳任何 QFO Query，`_prior_results` 不清除该关闭回执；不按问题字符串猜测是否另一个任务。Node 空动作集合移除本次生成请求的 QFO 工具，不回退 Query；其他工具不移除。no-tool recovery 和重启按同一关闭事实处理。下一用户 turn/new run 正常开始。这是有意限定失败影响范围，不锁定整个 Chat、不抹掉此前成功资料或 Skill 产物。
- 成功只以既有 publication 的实际已发布状态判定；有固定失败 publication 对象不等于成功。失败不被描述为“资料证明不存在”。关闭后误调 Query 记录非法动作，不产生新阅读/新预算，不写第二套终结机制。

### 3.3 修订真正能补全：受控全候选替换

v15 的 revise 使用 `base_candidate_hash + explanation_segments`，提交完整的有界结构化候选；不用模型补丁拼接原文。Host 必须核对当前拒绝基线 hash，并对每段所有 refs 做现有已读成员校验。允许合并旧 supported 段、增补缺项、删除无关说明，但没有任何旧段自动继承发布权：整个新候选获得新 hash，全部重新审核。

这避免在六段都占满时再增设 append 特例；仍保持最多六段、每段最多四 refs、现有文字上限。十个项目可以在六段内按相关项分组，不能省略项目以满足段数，也不修改用户问题/评分答案。v14 的 preserve-supported patch 回归保持原预期。

### 3.4 真正计量与有限进展

保持父最多 48 模型、局部 16 工具/模型与 12 读取、48,000 source bytes、192,000 单次输入及真实输出容量，不提高它们制造通过。

计数合同：第一条真实 Query 的 `host_current_round - 1` 写入回执 `_host_state.local_start_parent_round`，后续状态原样继承并校验；Query 自身计一轮。局部已用模型 = 当前 Host 持久 round - 起点。没有 QFO 回执时尚未开始局部计数，但前面的父调用仍消耗 48 总额。局部活动期间无工具响应、截断恢复和其他父模型调用同样计数，不能跳过；成功局部终结后的其他任务不再消耗该局部额度。回执重放不修改起点，不重置实际 Host round，也不重复采用结果。

每次外发前，在现有 `prepare_agent_host_round` 路径读取本 run/attempt 因果有序的最后活动 QFO 状态：下一 round - 起点 >16 时通过既有 Host budget failure 终止，不能外发后才补算。局部已结束不应用该局部模型门禁。相同已预留 round 的正常重放沿现有账本处理，不再次收费计数。工具执行、公开回执和 no-tool 恢复使用同一局部起点及当前 Host round 计算器；真实缺少该字段时明确状态错误，不填默认值。固定测试可以显式构造它但不得冒充真实账本。

剩余工具=16-本局部因果回执数，读取=12-ReadingBudget.action_count，局部模型=16-(当前父round-起点)，父模型=48-当前父round。局部完成另保留父最后响应和完成检查两次模型空间；这是现有父出口的保守上界，不新增调用。候选审核的至多一次 length 恢复计入预留模型而非预留工具（截断不执行工具）。

| 当前准备公布的动作 | 最少后续工具 | 最少后续模型（含审核恢复预留） | 读取余额 |
| --- | --- | --- | --- |
| Find，随后补读并提交审核 | 4：Find/Read/draft或revise/review | 5 | 2 |
| Read，随后提交审核 | 3：Read/draft或revise/review | 4 | 1 |
| Explain / Revise | 2 | 3 | 0 |
| pending Review | 1 | 2 | 0 |
| Select / Stop | 1 | 1 | 0 |

这些成本同时满足工具、局部模型与父模型余额（父模型须额外留上述两次）。初始 Query 至少还需为一次 Stop 和父结束留空间；其结果再按实际工作集派生后续动作。无剩余模型时不虚假公布 Stop，而是现有 Host 明确预算不足终态。未到模型上限但无可行继续链时，只保留实际能执行的终结，不据此判断资料无答案。

生成/审核的序列化大小继续经过既有 `_budgeted_result` / completion-chain 上界和 Host 外发钩子，当前最终公开对象新增的候选/诊断/预算字段也计入，不能先计量后追加正文。动作披露与接纳由同一 Host 状态推导，并以经过实际序列化门禁的集合为最终约束。

已有同 ref/请求去重保持；最多一次受控修订，修订后审核仍拒绝则保留原因，通过原局部出口写上述父 turn QFO 关闭状态，不无限循环。原问题第一轮耗尽读取说明仍可能存在模型读取质量问题；本轮先证明合法路径，真实测试若仍不能在现有容量内覆盖，不伪造补全或增加预算，保留具体未达部分。

## 4. 实际模型输入和消息出口

复用 `compactActiveControlledToolHistory`：历史原始回执仍持久化，当前公开回执携带唯一完整 read_units、当前拒绝候选、审核诊断和精确基线 hash；删除的只能是已被当前对象完整取代的模型视图重复，不删除必要原文。Python 计量与 Node 实际可见对象需对照。

Node 的状态依赖单动作 schema 必须与 Host 接纳集合来自同一当前状态，v15 revise 与旧 v14 patch 不混用。隔离审核仍看到原用户任务、完整新候选、已读完整工作集和受审 hash；不能从主模型自报 complete 获得发布权。

不改 finalizer/消息数据库架构。候选不提前 SSE 外发；最终正文、来源、artifact 与 DB/history 使用既有原子发布对象。失败后普通父 Chat 仍可说明失败和继续其他任务，不能发布拒绝候选或伪装已完成。

## 5. 实施顺序与验收

1. 上下文隔离 reviewer 仅读本计划、上述真实证据和必要代码，按 review-development-plan 评审。解决阻塞项并 closure review 到 READY。计划不是完成证据。
2. 实现 v15 冻结/动作/修订/计量/Node 适配，局部测试逐项覆盖，不改 Skill 包、检索策略/Top-K 或题目。
3. F：all-supported + partial 可以重组补全；六段满位可替换；拒绝后 Find/Read 保留旧 refs 和拒绝基线；最终 refs 必须已真实送达；旧 hash/错 run/来源版本/权限变化拒绝；非法动作不能重置预算；临界第 13–16 动作、父 round>16 的第二合法局部任务、无工具/恢复计数；不能通过 select/explain 跳过重审；v14/普通 Chat/Skill 合同回归。
   明确组合反例：剩三工具步不得 Find、剩两步不得 Read；无工具消耗最后模型额度时下次外发被拒；父仅余局部审核但没有父出口空间时提前收口；关闭回执经过 Node/Python 恢复后仍不能 Query，成功后的新局部任务和下一用户 turn 不受关闭影响。
4. 本地受控原生路径：复用现有隔离 runner/正常 TXT 入库与工具 gateway，构造 Query→Explain→partial Review→Find/Read→Revise→complete Review→父 finalizer 的真实 DB/SSE/history 对照。控制 provider 只证明技术链，不是模型质量。至少一个无需补读的短成功路径保持。
5. 代码和 runner 冻结后，按现有授权路由及 KB 原样复测十药原问题一次；再补一条证据已足够的短对照/同 Chat 普通话题，必要时用该轮资料追问核对连续性。不重跑历史题集、不注入目标页码/正确动作、不边跑边改代码。比较 958.261 秒失败基线与新运行实际调用、动作、用时和逐项覆盖；严格区分局部支持、整题完成和失败收口。
6. 读实际正文/来源、DB/artifact/finalizer/SSE/history、页面，不能只报测试计数。若同一修复连续三项行动未改善目标，停止追加试跑、复查根因，不反复改 prompt 碰运气。
7. 审查本批 diff，必要本地检查点，不 push/merge。空闲期用既有脚本更新本机服务，保留原运行版本/数据和可回退提交，健康核验后保持运行。更新现有主报告，不打包全部历史。

## 6. 边界

- Now：上述同题闭环的代码、局部验证、一次原问题真实验证、来源页面与本机交付。
- Later：若真实资料在当前阅读路径不可达或模型仍错选，明确根因与未完成，不冒充医学语义/D 验证；不得无依据扩大本批检索或框架。
- Not needed：医学词典、充分性分类器、另建 Reviewer/NLI/Agent/证据库、提高预算上限、重做 Skill、历史刷分、生产/远端改动。

## 7. 实施记录（不替代真实质量验收）

2026-09-10：R1 三个 P1 经 R2 上下文隔离复核得到 READY，已实现 v15。F 105 项和 Node 定向 30 项通过，另执行现有 Python→Node→Pi executor 边界测试。v14 专用会话仍绑定旧合同；v15 只从普通 Chat 原有组合开关下的新 run 产生。

本地 E-controlled `tasks/evidence/chat-evidence-completion-loop-20260910/e-controlled-r4/` 两条原生链通过：Query→Explain→Review；Query→Explain→partial Review→Find→Read→完整 Revise→complete Review。后者首次 Query 公开单元确实不含第二目标；补读全文进入下一次受控 provider 请求，原 refs 保留，修订 hash 对应完整重审。最终 DB/原 finalizer/artifact/SSE/history 对应同一正文和 publication。没有向模型提前外发候选正文供用户展示；确定性审核只证明技术流程，不算语义或 E-real。

开发失败保留：F 初期新 child 身份 fixture 未同步、Host round fixture 不一致、两次测试模块名称错误；Node 初期 fixture 缺 executor 的 action enum。E-r1 隔离启动继承了无关视觉路由开关，改为隔离配置关闭（不改本机）；E-r2 揭示新 before-model 查询将空调用 id 传给 UUID 列，已使用既有 nullable 排除参数并补回归；E-r3 的背景段重复 Query 关键词，目标不在真实 Query，改用中性背景作为短路径 fixture，不改排序/Top-K/返回。上述失败均不计通过，原始目录保留。

真实十药原题、短对照、同 Chat 普通追问及页面检查，在实现冻结与本机版本更新后执行；尚未以 F/E-controlled 推定完成。另说明：首个非法 QFO 动作同样启动局部计量，不能以“尚未成功 Query”为由免费消耗模型调用。

源身份/权限必须放宽、原文必须截断才能成功、候选提前泄漏或实际消息版本不一致时停止相关发布并留证。普通编程/测试错误批内修正，不逐点请示。

### 7.1 实测结果，不回写计划为成功

实现检查点 `be921e88e40d8a44dd3c1a5261acd1d3812f9d34` 已于本机更新后冻结。原十药问题自然复测 292.857 秒、21 次模型调用，Query 只发生一次，未重新启动同题局部任务；但只取得四项对应的目录行，12 次读取余额耗尽。六段候选自报其余六项未核实，审核为 supported/partial，未发布。审核后剩两次局部模型调用，不满足本计划的 Revise/全审/一次审核恢复预留三次，合法动作仅 Stop。最终是固定未取得合格片段提示，不是完整答案。

缺失六项未进入本 run 的完整已读工作集，所以单独放开末尾 Revise 也没有新增事实依据。该失败在计划第 6 节已明确为需要保留的阅读质量/容量边界；没有临时加预算、注入药名词典或反复重跑直到成功。原十药端到端仍为 **NOT READY**，不能把工程闭环的 F/E-controlled 成立写成原问题解决。

短对照 44.912 秒、7 次模型调用，交付维生素 B12 注射液两种规格及文件第 46 页、原表行来源；同原会话普通追问 4.826 秒、2 次模型调用，正确回答 156。三轮 DB/finalizer/artifact/SSE/history 对照均成立；原题成立的是固定失败提示同版。实际页面已只读重载成功、失败两种消息，来源 hash 对应正确 Chat 消息，未重新发题或提交医生评分。详见主报告第 16 节。
