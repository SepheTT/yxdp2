**结论：第一轮的优先级需要修正。现有全文机制确实会尝试，但“库内原文大小、读取时展开大小、最终模型输入”使用了不同口径。塔奎妥本机两题首先被展开后的读取字节数挡住；即使越过此门，当前模型视图仍超限。不是 30 多轮历史挤占造成。**

**切片方向也有问题。小文档先修全文交付。长指南应验证并接通“语义段作为检索入口、原子片作为引用证据”；现有“小子片命中后展开父段”不足以承担完整召回。不能据此直接全库合并成固定 600–800 字片。**

基线：2026-11-04，HEAD `1c46b88a084bdac26921fd64edef013a8d977952`。已读第一轮报告。PG 全程只读；没有读取 `.env`、继承的环境变量值或 registry 凭据，没有调用禁用模型，没有改生产代码、提交、部署或修改资料。只新增本报告与 [诊断脚本](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/kb-chunking-direction-2026-11-04/scratch/probe_round2.py)。

**1. 两题已走实际 Source QA 入口至生成前；真实模型答案未取得。**

执行链是 `accept_context → execute_source_qa → retrieve → 准入/核验 → canonical Browse → 全文试读 → 普通读取回退 → generation_messages`。checkpoint、finish 改为内存回调。没有伪造候选、检索回执或原文。

复现边界必须说清：为遵守禁止读取凭据/环境的约束，脚本使用显式安全配置：`lexical_only`，无远程 embedding，reranker 不可用而降级。它证明真实读取分支的故障，**不等于中间机原排序或完整模型端到端复现**。`accept_context` 的 `SELECT … FOR SHARE` 在只读事务中被拒绝，诊断适配器仅移除了该行锁；权限、版本及原文校验保留。接受上下文后，在内存中显式绑定目标 ID 并重新计算请求 hash。

真实生成停在 registry resolver 前。现有 resolver 会读取并解密凭据；正常调用还经 `record_chat_completion_attempt` 写模型审计。虽然审计也可另做内存适配，凭据解密仍超出本轮严格的“不读取密钥”边界；本轮没有找到可同时保留现有路由、隔离凭据且不写库的现成入口，未继续生成。依据：[resolver](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/llm_registry_service.py:1237)、[审计写入](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/llm/registry_runtime.py:449)。因此下面的原文金标准不是模型实答，也不能记为已救回。

两题原文：

- Q1：“塔奎妥单抗两种给药方案治疗期剂量分别是多少？递增剂量期所有剂量给药后患者应留在医疗机构附近多久？”
- Q2：“塔奎妥单抗两个规格的装量、浓度、批准文号、执行标准分别是什么？”

共同冻结身份：`target_document_ids=[74061a80-cf2d-4395-8c3d-9b2671c0b5eb]`；parse `prun_7e47307b60969ea459b2bfef7df742d5`；projection `drp_f7382452a59ff3782fb006b477f6f1f0`。策略为 whole-target-document/v1、model-view/v3，全文 120000 字节、输入 220000 字节；`whole_document_scope=True`。

| 阶段 | Q1 | Q2 |
|---|---|---|
| 检索返回候选 | 9 个；p23–24 药代正文、p12–13 注射体积表、p17 CRS 正文 | 12 个；p23 药代表、p29 两条包装正文、p4–5 CRS 表等 |
| 准入并通过读取前核验 | 5 个：4 条 p23–24 正文、1 个 p13 表格锚点 | 5 个：p23 表格锚点、两条 p29 包装正文、p4 CRS 表格锚点、p23 正文 |
| 全文尝试 | 是，Browse 得到全部 552 行 | 是，同左 |
| 全文返回 | `None`，读取服务第 810 行 | `None`，同一分支 |
| 回退后的实际交付 | 25 单元，6164 字节；没有 p2 的 order 45 | 18 单元，6696 字节；没有 order 536、538、539 |
| 回退模型输入测量 | 22999 字节，估算 8451 token | 27977 字节，估算 9465 token |
| 最终模型答案 | 未生成，停在 registry 边界 | 未生成，同左 |

Q1 的 9 个候选顺序，以 chunk_id 的唯一前缀表示：`6c72e4b7 / 4449dd20 / d1f940bf / 0c3fef5c / 10176d5a / 8f481043 / 148a09c9 / 11bfedad / 0c73abda`；前 5 个准入。Q2：`3ea4517c / ba4c4930 / dd35411e / 35ff6a19 / cdbb180a / 867026ac / df153b0c / 098883fd / 72377643 / 8853bac3 / 0c3fef5c / 476bd2ac`；前 5 个准入。完整 ID 可由脚本重放输出。

Q2 第五个准入项未交付，trace 原因仅为 `not_delivered_within_reading_budget_or_structure`。最终 18 单元包含同表补读；不能把它等同于只读 5 片，也不能用它冒充中间机“只读 329 字节”的原始复现。

**2. 确切根因：先撞读取容量，再有第二道输入容量障碍。**

| 全文条件 | 实际值 | 判定 |
|---|---:|---|
| 目标数量 | 1，允许最多 2 | 通过 |
| 原始单元数 | 552，允许最多 600 | 通过 |
| 库内 `evidence_text` 合计 | 101076 字节 | 低于 120000 |
| 首阶段实际读取额度 | `120000−4096=115904` 字节，最多 2 个动作 | 全文实际使用此额度 |
| 支持类型 | paragraph、heading、table_row，另允许 figure_text | 本文有 520 个支持单元 |
| 表格行文本 | 库内 59405 → 展开后 96932 字节 | 增加 37527 字节 |
| 全部支持单元展开文本 | 132815 字节 | 超过 115904，也超过 120000 |
| 扫描至 order 437 | 已累计 116662 字节；此前收集 411 个支持单元、跳过 26 个 | 第 810 行返回 `None` |
| 模型输入 `fits` 回调 | 原路径未执行 | 已在前一道门返回 |

另外 32 个单元是 19 个 table_caption、13 个 table_footnote，共 5788 字节，在此 reader 中归为 unsupported。部分内容会附着在表格上下文中，但这不等于逐项覆盖已经核实；必须记录覆盖，不能把“支持单元读完”升级为全文穷尽。

因果链：首阶段预留 4096 字节 → `_candidate_from_row` 将表格原行转为带表头、继承关系的渲染文本 → 对渲染文本逐片计费 → 第 810 行拒绝整个全文 → 调用方只见 `None`，转入 Top-K 普通读取。

位置：[首阶段预留](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/source_qa_service.py:281)、[表格文本替换](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/document_source_reading_service.py:1615)、[确切拒绝分支](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/document_source_reading_service.py:808)、[静默回退](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/source_qa_service.py:480)。仅取消 4096 预留救不了此例。

为测第二道门，脚本在内存中继续物化全部支持单元，执行原有 reading-group 展开，仍为 520 个；随后调用原 `generation_messages/whole_document_fits`。这是容量对照，**不是原路径已经执行了 `fits`**。

| 当前完整模型视图 | Q1 | Q2 |
|---|---:|---:|
| 实际序列化 messages 字节 | 360948 | 360897 |
| transport 使用的 token 估算 | 126774 | 126766 |
| 全文接纳门限 | 208000 字节、85000 token | 同左 |
| 系统提示原文 | 6294 字节 | 6294 字节 |
| 冻结历史 | 2 条，JSON 657 字节 | 同左 |
| 清空历史后的输入 | 360271 字节、126613 token | 360220 字节、126604 token |

208000 来自 `220000−12000` 预留。token 是现有估算器的结果，不是供应商实测 usage。依据：[全文输入门](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/source_qa_service.py:317)、[估算器](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/material_blocks/run_budget.py:27)。

两题的 sources JSON 均为 328528 字节。其中各字段值的序列化合计：`text` 134318 字节，`table_semantics` 131120 字节；还没有计字段名和外围 messages 再转义的开销。表格既有完整渲染文本，又有结构 display。v3 已做相邻行公共上下文复用，但没有消除此重复。依据：[双份表格视图](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/document_source_limited_explanation_service.py:192)、[v3 压缩条件](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/source_qa_model_view.py:61)。

诊断性地删掉全部 `table_semantics`，Q1 仍有 209381 字节，超过 208000，读取文本本身也仍是 132815 字节。这个对照仅用于定位体积，**不能作为修复**：直接删除会丢表注、合并关系和不确定性说明。

**运行可追溯缺口成立。** 成功全文读取会返回 `small_document_full_read/status/unsupported_unit_count`；失败直接返回 `None`，没有携带尝试结果或拒绝原因。Source QA 只保存回退后的 `read`，因此 trace 的 `text_budget_exhausted=False` 也完全可能与一次全文超限拒绝同时出现。冻结请求有策略参数，不能证明它执行成功。本次内存 checkpoint trace 同样没有全文拒绝字段；中间机八条记录未独立访问，但当前代码已经足以证实这个缺口。[返回与记录位置](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/source_qa_service.py:486)

**3. 历史、达格与依折麦布要分别判断。**

Source QA 的生成历史只取最近 **4 条消息**，每条最多 **2000 字符**；不是全部 30 多轮。容量判定通过 `generation_messages` 包含这部分历史和系统提示，超限后目前没有“先裁历史再试全文”。更早完整历史另用于指代/目标解析，不直接全部进入生成输入。[历史冻结](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/source_qa_service.py:51)

所以，**不能用“达格 102KB + 30 多轮”解释失败**。以当前 6294 字节系统提示、8000 个普通汉字历史估算，三者约 133KB；还必须量表格展开和模型视图。达格的原故障投影、冻结 model-view 版本、实际历史字节、展开与序列化大小在本机不可得，确切拒绝门仍为**未核实**。裁历史应优先于丢掉明确目标证据，但本机塔奎妥清空历史仅省 677 字节，解决不了本例。

修正后的根因顺序：

1. **已锁定小文档的交付容量口径与表示膨胀。** 本机塔奎妥两题已证实；不能再排成“先新增一个全文机制”。
2. **全文失败无结果记录，且退回局部命中。** 它掩盖第一项，让用户把“未读到”理解为“原文未包含”。
3. **未锁定目标的名称解析。** 依折麦布应单独查；全文修复不会自动覆盖它。
4. **长文档的检索语义不足、结构错挂与跨子问覆盖。** 属于另一条问题链；不是上述容量故障的替代解释。

对依折麦布，当前函数名为 `_mentioned_products`。#1277 已合入本地，其厂商匹配条件是 `q in title`，并非厂名全字相等。使用用户给出的标题，在原函数中实测：

| 内存问法 | target 结果 |
|---|---|
| `依折麦布片（湖南方盛制药）…` | 锁定 |
| `依折麦布片（湖南方盛制药，简化版）…` | 锁定，#1277 回退生效 |
| `依折麦布（湖南方盛制药）…` | 空；缺少标题产品名末尾的“片” |
| `湖南方盛制药的依折麦布片…`，只有一家 | 锁定 |
| 同上一问，但范围中有两家依折麦布片 | 两家都进入 target；前置厂商没有成为括号限定词 |

因此，“湖南方盛制药”是完整厂名的子串，**本身不是反证中的失败原因**。当前逻辑以完整产品名为入口，只尝试移除名字前缀，不会补齐缺失的剂型后缀；厂商限定也主要来自药名后紧接的括号。依据：[产品匹配](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/agent_composable_delivery_service.py:299)、[厂商子串条件](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/agent_composable_delivery_service.py:231)。

但本机没有依折麦布文档，也没有 session `56434466` 的完整原题、当时授权标题/别名集合。**原故障是否缺“片”、前置厂商、或根本没有该可读标题，均未核实。** 第一轮暗示“#1277 后仍是厂家简称问题”证据不足，撤回。

救回预期：若完整目标证据真正交付，本机两题所需内容都存在。Q1 的 order 37/43/45 是治疗期 **0.4 mg/kg 每周一次、0.8 mg/kg 每两周一次，以及递增剂量期所有剂量给药后 48 小时内留在医疗机构附近**。Q2 的 order 528/529、536、538/539 给出：

| 规格 | 装量 | 浓度 | 批准文号 | 执行标准 |
|---|---|---|---|---|
| 3 mg/瓶 | 1.5 mL | 2 mg/mL | 国药准字 SJ20250003 | 药品注册标准 JS20250002 |
| 40 mg/瓶 | 1.0 mL | 40 mg/mL | 国药准字 SJ20250004 | 同上 |

这是活动原文金标准。修通交付应消除塔奎两题的证据缺口；达格同理有望恢复，但原版本尚未回放。**预期可救回这三例，不等于已经验证三例答对。**

**4. 切片方向：小文档与长文档不能用同一个结论。**

**(a) 说明书等可容纳的小文档：** 原子片很小不是本轮首要故障。应使已锁定目标的有界全文真实交付，避免多项问答取决于几个 Top-K 锚点。现有代码还要求先有该文档准入 group 才试全文；本次两题都已通过此门，故它不是本次确切断点，但也不应被当成完整全文兜底。

**(b) 指南/共识长文档：方向性问题成立。** 引用定位需要小原子，召回需要足够完整的语义。标题、条件、推荐结论、证据等级各自成为很短检索项时，查询可能根本没有命中那个正确父段。父段展开发生在召回之后，救不了召回前丢失的信息；而且普通技能检索的父级 context 预算为 0，不能把 Source QA 的展开能力视为所有入口已有。

当前投影对未超过 token 上限的单个源单元原样保留，parent 在后续才组合；parent 不是独立语义检索入口。[单元切分](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/document_retrieval_projection_service.py:1162)、[父段展开](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/document_retrieval_gateway.py:2086)、[技能检索预算](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/tool_runtime/search_skill_kb_tool.py:695)

你提供的 10-17“每张约 30 次检索、换词重搜，7 份资料中位 38–146 字、<60 字占 42–69%”是历史证据，本轮没有逐 run 重放。本机当前七份相关活动投影另测为中位 **54.5–178 字**、<60 字占 **18.3–52.3%**，不能与历史口径混用。碎度支持检索表示不足的判断；30 次调用还可能包含规划、资料范围和重复策略问题，不能全归因于切片。

建议方向是：**按完整语义段/推荐项建立不可引用的检索单元，命中后沿明确成员关系取回原子证据；父段继续辅助阅读。** 表格保留表头、条件、表注关系。段长应由语义边界和容量确定，本轮没有证据支持全库统一 600–800 字。

`document_semantic_search_unit_members` 的历史已核实：

- 本机该表 0 行，`retrieval_chunks.retrieval_tier='semantic_search_unit'` 也为 0 行。
- 2026-08-22 提交 `9c5b140fc` 的实验分支有完整 builder（v4、最多 640 token/8 成员）、projection 接线、成员写入及 PG/Qdrant parity。**不是只有表结构的空想。**
- 该提交不在当前 HEAD 的祖先链上；存在于 `codex/medical-rag-conservative-evidence-preview-20260824`。当前 HEAD 无该 builder、成员 writer 或建表代码，不能说它已在当前主干启用。
- 当前主干含 `1de075e3b` / PR #523，明确忽略 unsupported search units；FTS、向量 filter 排除该 tier，网关还防止其泄漏为引用。[FTS 排除](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/retrieval/pg_fts.py:819)、[向量排除](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/retrieval/vector_qdrant.py:919)、[网关隔离](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/document_retrieval_gateway.py:1610)

所以准确结论是：**历史实验实现没有进入当前主线，当前检索主动不支持它，空表属于遗留 schema。** 这张本机表当初由谁、何时创建，以及实验未合入的最终产品决策，**未核实**。旧设计见 [master plan](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/document-semantic-search-workspace-master-plan-2026-08-21.md:176)，不能据其存在宣称现成功能已经覆盖。

**5. 修正后的阶段方案。以下是建议，没有实施授权或生产改动。**

| 阶段 | 改动点 | 验证方法 | 重入库 / 向量 |
|---|---|---|---|
| **Now 1：小文档全文容量与交付** | 仅限 Source QA。源文资格、结构展开、模型输入分账；表头/表注/关系只表达一次，保持可还原和每个引用 ID 的原文绑定。源文按唯一源内容计量，展开开销纳入真实输入检查；冻结新口径，保留 220000 字节总上限及 208000 字节/85000 估算 token 接纳门。已锁定目标优先 canonical 全文试读。历史占用导致超限时先裁非必要历史；仍装不下则明确按目标章节回退。 | 先做无损视图原型，必须证明表格关系/表注不丢、原文 hash/引用映射不变。再跑本机两题及中间机三例；记录真实读取、完整输入、答案和逐项引用。不能只提高读取上限，因为后面还有约 361KB 输入障碍。 | 不重入库，不重算向量；需要读取/冻结策略与模型视图的新版本。 |
| **Now 2：记录全文决策** | 每份文档记录 attempted、单元数、唯一源字节、展开字节、输入字节/token 估算、历史/系统占用、拒绝原因、回退路径、实际交付及未覆盖项；成功和拒绝都进现有 trace。 | 本例应明确显示 `expanded_read_bytes_exceeded`；另测 input/token 超限、未尝试、成功及 unsupported 覆盖。回退 trace 不能掩盖全文拒绝。 | 不需要。 |
| **Now 3：核实并最小修复依折锁定** | 先取得原题与冻结标题/别名集合。若确认为省略剂型或前置厂商，修有证据的名称解析；不能简单把厂家简称全局替换成全称。 | 原题正例；两家同药、两种剂型、厂商冲突、未知品牌负例；歧义时不静默选一家。 | 名称路由修改不需要。若证实 identity/alias 缺失，再单独评估。 |
| **Now 4：长文档小范围对照** | 在既有七份资料上做离线“语义入口 → 原子成员”原型，与当前子片+父段比较。不写生产索引，不直接移植旧实验分支。 | 冻结推荐项/条件 gold；比较首次召回与实际交付覆盖、完整答题率、每对象检索次数、累计输入/时延、错误引用。阈值先冻结；正确性不下降才进入接线阶段。 | 原型复用 IR，无须 OCR；若测向量收益，需要隔离样本语义单元向量，不动现有索引。 |
| **Later：长文档正式接线** | 对照证明收益后，单独批准 builder/membership、FTS/向量双层召回、原子 hydration、版本/激活及各消费入口接线；保留非证据单元隔离。 | 指南、共识、表格各选代表；核对 ACL、成员 hash、可重放引用、切换回退；再做有界技能实跑。 | 需重建受影响检索投影/索引，计算新语义单元向量；通常不需重新 OCR。原子向量能否复用取决于身份/写入路径，尚未核实。 |
| **Later：结构边界修复** | 第一轮的缺括号标题、旧编号栈污染仍有效；先小范围修，不阻塞本次容量根因闭合。 | 原错挂样本、缺括号正例、正文引用标题负例；逐项核对 section/parent。 | 需重建受影响结构与投影；search_text 改变的部分需重索引/向量，通常不需 OCR。 |
| **Not needed** | 全库固定长度重切、全库重新 OCR、全局加 Top-K、取消章节边界、改模型、把旧实验直接合入主线、先大规模 benchmark。 | 当前没有证据说明这些是闭合已知故障的必要条件。 | 当前不启动全库重算。 |

复核命令：`backend/.venv/bin/python -B tasks/kb-chunking-direction-2026-11-04/scratch/probe_round2.py replay --compact-control --concise --summary`；另有 `names / truth / counts` 模式。输出在内存/终端，不另写结果文件。未运行完整测试套件，也没有把容量对照当成真实生成成功。

**CHANGES REQUIRED：第一轮方案应改为先闭合已存在全文机制的容量、交付和 trace；长文档检索表示应立项验证。完整端到端验收 NOT READY，缺真实模型答案与中间机冻结版本回放。**

报告：[codex-verify-round2.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/kb-chunking-direction-2026-11-04/codex-verify-round2.md)。

<oai-mem-citation>
<citation_entries>
MEMORY.md:760-768|note=[prior chunking investigation located current source unit and parent code]
</citation_entries>
<rollout_ids>
01a09ecb-4d5f-7a43-a843-2d2b61c68972
</rollout_ids>
</oai-mem-citation>
