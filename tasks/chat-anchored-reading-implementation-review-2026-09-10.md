# v16 命中位置窗口：独立复核记录

本轮承接 be921e88。独立 agent `anchored_plan_review` 使用无上下文 fork，从计划、当前源码和旧 run 重新核对；不改文件、不调用真实模型。

## 计划

R1 CHANGES REQUIRED：必须先保证完整锚点再分配邻居字节；前后各自连续停止，不得以预取边界推进 cursor。R2 补清后 READY。不是原题已经完成。

## 实现审阅

初审发现两个 P1，现已修复并复核：

1. 新 builder 返回 v16，但 `_contract` 未接纳，Host 局部预算/终结仍仅比较 v15。现在接纳 v16，预算/关闭按继承 policy 执行；v15 保留。发布终态分支无局部 policy 的瞬时编辑问题也已纠正。
2. 前后续窗原先只核数据库声明 hash；现所有方向都通过 `_candidate_from_row` 和结构校验，篡改锚点实际正文但保留旧 hash 拒绝。锚点重核不冒充已送达；只有窗口返回才能进已读集合。坏结构邻居只阻断该侧，另一侧合法单元可返回，不能越过结构障碍。

独立复核结论 READY：可进入 Node/E-controlled 验收，不代替实际原题与页面验证。其独立 v15/v16 关闭/恢复/局部预算四项检查通过；主测试已新增 v16 入口/审核终态、失败关闭、Host 预算、续窗篡改和结构障碍回归。

计数更正：around 最多内部10项（锚点1+前5+后4）；单向续窗最多11项（锚点重核1+方向候选9+对向探测1）。实际交付仍至多8完整单元/12,000 bytes。内部存在探测不等于模型已读。

## 开发失败保留

- 首次新增坏结构测试使用了错误 fixture key（chunk_id/id 而非 kb_chunk_id/source_unit_type），先 KeyError 后误把所有单元改成 table；已改为 fixture 正式 source_unit_type 字段，不修改生产规则。
- 首次 Node 独立输出目录多嵌套一层，触发 contract_root_invalid；改用保持现有相对合同根布局的编译位置，不改应用路径机制。
- Node typed-ref fixture 缺少现有 executor 的 action enum/review，投影按合同未生效；补全真实形状，不改投影来接纳无效 schema。
- E-controlled r1：三条真实本地链都发布并同版，新增断言“首次 Query 三项全部缺失”失败。保存原始 Query 可见夜班签字锚点，钥匙/故障设备两项缺失；检查应证明需要的前/后资料不在 Query，而非强求锚点本身缺失。r2 保留相同资料、问题、排序与返回逻辑，只收紧到两个必要缺项的实证；不冒充自然模型能力。r1 原始记录不删除。

原始证据目录 `tasks/evidence/chat-anchored-reading-20260910/`。旧所有评分和失败不改写。

## 真实读齐后的审核 schema 定点收口

3dfbe50f 原题与短对照都实际得到所需原文/形成候选，但真实review把其他段落或只读上下文ref加入supported当前段，触发既有Host的 limited_explanation_review_invalid。两个原始响应均能通过旧模型可见schema，却被Host拒绝；不是来源不存在，也不是窗口没读齐。普通追问仍回答156。原始失败在 real-frozen，不追认为成功。

第5节计划独立READY。修复只为新v16生成 `segment-bound-review-tool/v1`：supported只允许本段候选所引refs，diagnostic允许已读工作集，仍保留Host顺序/完整性校验，不改候选/verdict、没有隐式补引用。上下文hash绑定新schema。

独立实现评审指出旧v16 pending恢复会因新schema漂移，已补内部segment_bound_refs选择：新Explain默认新shape；提交前重建从已持久Host标记恢复旧/新形状。整对象比较仍在，删标记/未知标记不能迁移新形状。真实旧两条context/hash的完整精确重建及旧schema/new schema/Host差异由 `scripts/chat_review_segment_schema_probe.py` 只读验证；绝不提交重建对象。

截至此修复：226项定向F通过；E-controlled三条路径均通过，四个实际review请求从Node送到本地provider时schema与对应持久对象完全相同。原始对照 `review-schema-offline-final.json`。新增marker测试最初预期抛异常，但原出口将错误封装为source_invalid固定终态；改为检查真实 failure_kind=review_context_drift、空excerpt、未发布，不改业务来满足错误测试预期。

最终独立 closure-only：READY，旧v16恢复兼容P1关闭；reviewer自行复核两条真实旧对象的重建脚本/结果、四个实际provider schema及标记反例。未调用真实模型，不代表自然原题完成。

## 生成引用合同 v17

0425689b短对照已发布（57.288秒、7模型），原题168.126秒、14模型再次读齐，但生成器提交未发ref而未进入Review。初始将该值推定为某个已发ref笔误的归因不成立：独立复核发现其混合不同来源ID字符，现纠正为“未发ref，不推断意图”。没有自动映射或补引用，原始失败保留在 real-review-shape-frozen。

§6独立计划READY后实施。新v17继承v16读取/审核和全部预算，旧v16不升级。生成schema仅枚举实际已读refs；原build_explanation_candidate先检查所有段形状/类型/去重/长度，再仅分类未发字符串ref。该错误由原protocol回执返回，错误动作计数，候选不冻结，模型自行纠正后仍完整审核。源hash/ACL/结构失败不变。

定向F 232通过、Node 47通过。E-controlled-reference四条本地原生链通过：直接解释；支持但不完整后Find/Read及完整修订；命中窗口后反向补读；未发引用→原协议错误→模型自行改正→审核发布。新增链实际HTTP请求中的Explain schema枚举与实际交付units相同，错误调用计数为2且不形成publication，最终DB/artifact/finalizer/SSE/history同版。所有原记录保留，受控provider不代表真实模型能力。实现closure及原题E-real另记，不将这些测试当成原题完成。

最终独立closure READY：实际provider nested Explain enum与交付units一致；错误调用local_model_calls=2、remaining_tools=14，无candidate/reviewer/publication；更正后候选hash与审核hash相同，实际DB/SSE/history同文。后补第7个F在第14模型轮仅公开select/stop，完整233项最终日志为 `f-reference-final.log`，之前232日志仍保留。未新增P1，可冻结并进行原题一次E-real；尚未发生的真实验证不计通过。

## Review 返回预算 v18

§7独立计划READY：不能只减去Explain重复体，也不能在已窄化为Stop的schema上计量Revise。已采用仅v18 frozen review使用raw parent基底，经实际compactor/projector构造动作超集上界；旧合同和非Review不变。

实施closure独立复算长TXT实际记录：prefix21111+suffix19887+实际公开结果双层JSON31345=72343，等于第7轮正式Host payload；当前payloadhash仍绑定第6轮39999字节隔离Review。实际provider下一Revise schema的actions、base candidate const、20个refs enum与真实退回回执一致，没有预算占位符外发。原fact仍核验run/attempt及两个payload hash；源/候选/审核合同未放宽。

234项Python与51项Node通过；补全8种含Stop动作子集后的4项预算Node再次通过。正常TXT长上下文Review(partial)→Revise→完整重审发布通过，同message DB/artifact/finalizer/SSE/history一致。另4条原生E-controlled回归全部通过：直接成功、缺项后补读修订、锚点前序窗口、未发ref纠错。新旧原始失败保留，不把受控provider算E-real。

本段只审§7责任范围，不宣称十药原题已完成。原题须检查点与服务重建后单次验收。

## §8 仅观测的 closure

348cfb87新原题在两个隔离Review均length16384而失败，未到预算返回；不能追认为原题通过。独立诊断确认现有schema可满足，system/参数与此前成功审核相同；输入增大只构成相关差异。现有stream日志不含reasoning_content统计，无法据此证明推理循环或原始零输出。

独立计划和实现均READY，仅限无正文response-shape观测。默认关闭，仅既有opt-in capture启用；不加入公开model-stream、业务判断或消息，不改变usage/路由/额度/解析/重试/审核/拒绝。非字符串reasoning和孤立surrogate仅标测量不完整；取消原样重抛，没有制造terminal或零值报告。18项F通过并独立核验。reviewer另指出id/name-only工具块不应计arguments chunk，已改为只计实际存在字段并增专门反例；最终19项通过见 `f-response-shape-final.log`。没有再次外部模型调用，没有拿观测通过宣称截断原因或原题已经解决。
