**结论：H1 基本成立，H2 不宜直接全库实施，H3 已部分实现且应优先打通，H4 适合作为剩余缺口的补救。根因是“文档锁定、结构识别、候选选择、实际读取”叠加，不能只归因于片太小。**

推荐先保留现有引用子片。锁定目标小文档后有界读取全文；超限时读正确章节或父段。先验证这条链路，再决定是否重切。

核实基线：2026-11-04，本地 HEAD `1c46b88a0`。PG 使用指定连接，事务只读。未读取 `.env`、密钥或敏感环境变量。未调用模型、外部向量服务，未改生产代码、提交或部署。唯一写入是本报告。中间机事实来自用户，未独立复验。

**1. 本机同样碎，但不能认定与中间机完全同因。**

只统计每份文档的活动 v3 投影，排除历史版本；PG `kb_chunks` 的计数、长度与对应投影产物交叉核对。长度为 `length(evidence_text)`，含空格和标点。resolved 取活动投影逐片字段。

“独立标题”口径：`chunk_kind=heading`，或整片只有一个闭合 `【…】` 标记。分母都是该文档全部片数。

| 本机说明书 | 页数 / 片数 | 中位长度 | <30 字 | 独立标题片 | resolved | 有 semantic_parent_id |
|---|---:|---:|---:|---:|---:|---:|
| 银杏叶片，江苏龙凤堂，12mg | 1 / 50 | 19 | 39，78.00% | 14，28.00% | 45，90.00% | 45，90.00% |
| 地塞米松磷酸钠，新华 | 7 / 119 | 26 | 63，52.94% | 23，19.33% | 114，95.80% | 114，95.80% |
| 塔奎妥单抗注射液 | 30 / 552 | 81 | 140，25.36% | 73，13.22% | 260，47.10% | 260，47.10% |

三份均为 `document_structure_rules/v16`，都有“执行标准”“批准文号”。父片分别 13、23、78 个。银杏只有 13 片被标为 heading，另一片是正文型 `【上市许可持有人及生产企业】`，故独立标题口径为 14。

文档 ID：

- 银杏：`f835fa2a-0444-46a6-ba27-c9fa769fa9a3`
- 地塞米松：`459126cb-fc83-4c22-b02d-843bc7159537`
- 塔奎妥：`74061a80-cf2d-4395-8c3d-9b2671c0b5eb`

地塞米松末尾切片原文如下。每行就是一片；前缀为 chunk_order 和物理页码：

```text
100 p6 | 【贮藏】
101 p6 | 遮光，密闭保存。
102 p6 | 【包装】
103 p6 | 1ml 安瓿，10 支/盒。
104 p6 | 【有效期】
105 p6 | 24个月。
106 p6 | 【执行标准】
107 p6 | 中国药典 2015 年版二部
108 p6 | 【批准文号】
109 p6 | (1)1ml：1mg 国药准字 H37020291；
110 p6 | (2)1ml: 2mg 国药准字 H37020290;
111 p6 | (3)1ml: 5mg 国药准字 H37020289。
112 p6 | 【生产企业】
113 p6 | 企业名称：山东新华制药股份有限公司
114 p6 | 生产地址：山东省淄博市高新区鲁泰大道1号
115 p7 | 邮政编码：255005
116 p7 | 电话号码：0533-2166666
117 p7 | 传真号码：0533-2184991
118 p7 | 网址：www.xhzy.com
```

这些标题和值虽分片，但章节与父片在这份文档中对应正确。相比用户提供的达格列净 531 片、中位 74 字、155/531=29.19% 的短片，本机既有相近碎度，也有更碎样本。**碎片化已证实；“碎就一定漏答”未证实。**

塔奎妥的低 resolved 比例主要来自表格：255 行、19 表题、13 表注共 287 片 unresolved，另有 5 片正文 unresolved。不能把 47.10% 解释成一半正文章节错误。但确有错挂：第 29 页执行标准、批准文号被标成 `["8. 对驾驶及操作机器能力的影响","执行标准/批准文号"]`，且仍为 resolved。

**2. parent/语义组存在，却有四个能力边界。**

第一，子片仍按源单元生成。当前还会主动把同一 block 中的 `【标题】正文` 拆为标题跨度和正文跨度。没有把相邻短 block 合成检索子片。

证据：[document_retrieval_projection_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/document_retrieval_projection_service.py:1565)，1565–1680、1688–1704、1735–1764；`source_unit_token_windows` 在 1162–1192 对不超过 384 token 的单元原样返回。1800 token 的 parent 在 2131–2165 才按连续组装配。因此“一个版面单元一片”基本仍成立，但现版本还可能把一个单元拆得更细。

第二，只有 resolved 才继承章节并分配语义组；没有组就没有 parent。parent 是已命中子片的展开关系，不是独立的全文召回兜底。标题识别错，parent 也可能被错边界切开或混组。

证据：同文件 1589–1617、2140–2165。resolved 表示结构规则已给出归属，不保证归属语义正确；本机塔奎妥的错挂就是反例。

第三，检索父级上下文不等于读到可引用证据。网关默认 3200 token，全局最多展开 4 个父片；返回明确标 `context_is_evidence=False`。dual-layer 还将每个附带父级文本限为 1600 字符，仅给同父最高位候选附一次。

证据：[document_retrieval_gateway.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/document_retrieval_gateway.py:2086)，2086–2182；[document_dual_layer_rag_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/document_dual_layer_rag_service.py:703)，703–735、1056–1059。实际兄弟片须经过读取核验，不能把导航文本直接当引用。

第四，父片无法补回另一个完全没命中的组。本机塔奎妥“给药后 48 小时内留在医疗机构附近”原文确在第 2 页、order 45；它的父片只含 order 45、46，属于正文 semantic_group。剂量表格命中不等于命中这个父片；本机表格又没有 semantic_parent_id。这直接解释了“展开剂量表仍漏另一半”为什么可能发生。

另外，本机 `document_semantic_search_unit_members` 全表为 0。不能把数据库中已有 semantic search unit 的字段、表结构，当成这里已启用的成段检索。

**3. 标题机制已做过专门处理，但漏左括号仍是缺口。**

[document_label_heading_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/document_label_heading_service.py:8) 第 8–9 行白名单已包含执行标准、批准文号、有效期等；正则只接收闭合 `【…】`。v13 加结构跨度，v14 加引用标题修复，v15/v16 使用更严格上下文；v16 再保留说明书章节内的小标题归属。相关接线见投影文件 1688–1694、[document_structure_annotation_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/document_structure_annotation_service.py:420) 420–422、536–547。

本轮只执行纯结构函数，六个探针得到：

| 输入 | 当前输出 |
|---|---|
| `【执行标准】` | 标题 |
| `执行标准】` | 普通正文 |
| `批准文号】` | 普通正文 |
| `[贮藏]` | 普通正文 |
| `【执行标准】YBH18502023` | 标题、值两个跨度 |
| `参见【注意事项】` | 普通正文，未误切 |

因此“丢左括号导致专用识别失效”成立。但中间机原 block 是否另被 parser 标为 heading、活动 ruleset 是什么，**未核实**；不能断言其最终角色只由这一条正则决定。

还有独立缺陷：结构标注 536–547 的条件中，`numbered_stack` 非空时仍可能把新的 `【…】` 当作旧编号章节的 semantic_group。v16 防止普通小标题跑出说明书章节，却未完全隔断旧编号栈对新标准标题的影响。本机第 29 页错误路径与此分支吻合。

**4. 各路径的预算、候选和读节行为不同。**

| 路径 | 父级 context_token_budget | 候选与交付边界 |
|---|---:|---|
| Source QA 资料问答 | 默认 3200 | 网关池默认 36，dual-layer 默认取 12；准入默认 5 个不同对象 |
| 默认助手受控 `document_source_quote` | 默认 3200 | 复用 controlled retrieval → dual-layer；后续按读取工具预算交付 |
| 默认助手保留的 `search_skill_kb` 分支 | 默认 3200 | provider 90、池 18、rerank 10，模型最多 5 |
| 普通技能 tool runtime 的 `search_skill_kb` | **0** | top_k 默认 5、参数最高 20，模型最多 12 |
| `llm/chat_tools.py`、MCP 检索入口 | **0** | 各自 top_k；不能套用 Source QA 的全文策略 |

依据：dual-layer 文件 44、747、817–889；[search_skill_kb_tool.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/tool_runtime/search_skill_kb_tool.py:41) 41–46、549、582–601、687–715；[chat_tools.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/llm/chat_tools.py:313)、[MCP tools.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/mcp/tools.py:290)。本轮没读配置，默认助手实际选哪条分支、故障请求实际预算，**未核实**。

“读 5”有两层：[source_qa_retrieval_policy.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/source_qa_retrieval_policy.py:155) 155–176 按表格对象去重后准入 5；[document_source_reading_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/document_source_reading_service.py:489) 的 `prepare_query_read` 默认最多 5 单元。它们不是所有情况下最终只有 5 片：全文、后续补读、同表及兄弟片可以增加交付。

Source QA 现有兄弟片补读只从已准入、已实际交付的正文/标题锚点出发。当前策略每父最多再交付 6 片、6000 字节。表格行不能借此展开相邻正文。见 [source_qa_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/source_qa_service.py:511) 511–535，以及读取服务 1110–1137。

读节也不是单一逻辑：

- `read_skill_kb_section_tool.container_read`：先整表/整图；正文所在节不超过 12000 字时读节，否则读 parent，再否则读当页。显式 section_path 从章节开头读取，首次路径不再属于该节就停。见 [read_skill_kb_section_tool.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/tool_runtime/read_skill_kb_section_tool.py:51) 51–69、215–222、261–273。
- Source QA 的 following-context 会用 `_within_section` 判断，遇边界返回 `section_boundary` 并停止。见读取服务 473–482、623–627。

停止本身是在保护章节边界。问题是错误边界成了读取依据。直接取消停止会把下一节、另一条件下的表格或正文混进来。

**5. H1–H4 判断、改动面与重入库影响。**

| 假设 | 判断 | 如实施，主要改动点 | 是否需重入库 |
|---|---|---|---|
| H1：版面子片导致标题、值分离 | **基本成立，绝对表述不成立。** 值片常靠章节补语义；但还有向量、标题锚点、相邻读取，不能说章节一错就必然完全搜不到 | 投影 `_emit_windows/source_unit_token_windows`；结构服务 `structural_blocks/build_document_structure_annotation` | 只诊断不需要；修结构需重建受影响 annotation/projection/index，可复用 IR |
| H2：标题+正文合成约600–800字语义片 | **可行，但不宜直接替换全部引用子片。** 600–800字尚无本轮实验依据，也不等于现有 token 上限 | 投影构建、`rebuild_v3_evidence_text/validate_document_retrieval_projection_v3`、源映射、读取及引用展示 | 受影响文档需新投影并重索引；跨 block 合并还要扩展重放验证 |
| H3：锁定小文档后读全文/整节 | **优先。当前已部分实现。** 关键是锁定、触发顺序和容量回退 | `agent_composable_delivery_service._product_mentions`；`source_qa_service._retrieve/whole_document_scope`；`prepare_small_document_query_read` | 仅路由/读取调整不需要 |
| H4：多问拆查，或否定前补查 | **有价值，须有界。** 当前并无强制逐子问补查 | `retrieve_dual_layer_candidates`、`select_ranking/admit_objects`、`source_qa_service.stream_turn` 的 lookup 分支 | 不需要；可能增加检索、模型调用和时延 |

H3 已有的具体条件：新冻结请求带 whole-document policy；目标或范围为 1–2 份文档；每份最多 600 单元；总读取上限 120000 字节；模型输入上限 220000 字节，另核对 token 估算。超限回退普通读取。见 [source_qa_contract.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/source_qa_contract.py:40) 40–50、107–123；Source QA 317–355、478–490。

但目前仍**先检索、再准入、有该文档 group 才尝试全文**，见 Source QA 393–435、452–458。所以目标未锁定、没有候选，或没准入该文档时，全文能力不会兜底。旧冻结请求也不会自动获得新策略。

本机塔奎妥为 552 单元、原文合计 101076 UTF-8 字节，符合单元数和原文大小初筛；完整模型输入是否装得下、原故障请求是否冻结了该策略，**未核实**。不能据此宣称全文已读或答案已修好。

#1277 确实在本地 main：`_product_mentions` 337–345 已对标题未知的非厂家限定词退回药名及已知限定词匹配。它不保证所有药名、厂家、规格问法都能锁定；依折麦布原题为何未锁定仍需原请求证据。本机没有该文档，未复现。

H4 现状是模型可返回 `kind=lookup` 请求一次补查；宿主核对容量、重复 query 和调用次数。不是每个子问题各有召回配额，也不是“说未包含前必查”。见 Source QA 1185–1224。已有文字/结构预留和同表去重不能恢复候选池之外的句子。

引用与成本风险必须分开：

- **片变大不必牺牲文本核验，但句级定位并非自动成立。** `kb_citation_audit` 核对已交付片段，`evidence_tokens` 绑定交付文本、hash 和 chunk_id，不要求每片很短。见 [kb_citation_audit.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/tool_runtime/kb_citation_audit.py:41) 41–63、[evidence_tokens.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/tool_runtime/evidence_tokens.py:147) 147–185。
- **现有 char 范围是某个源 block/序列化表格单元内的范围。** 投影重放先找该源，再切 char_start/end。正文默认没有多 block 的 evidence_segments。把若干 block 拼成大字符串，不能只修改两个偏移。跨 block/页须保存逐源映射并接入重放、核验和展示。见投影 1625–1674、1745–1764、2220–2328。当前所有运行时是否已支持这种新片的句级高亮，**未核实**。
- 表格行须保留表头、单元格、合并单元格和表注关系。不能按相邻短文本一律拼正文。指南长文仍需节/父段读取与续读，不能套用整本全文。
- 结构修复或 H2 通常可复用现有 IR，无需重新 OCR。走 `projection_repair` 重建，而非重新上传全库。搜索文本或分片变更会重算向量；当前 staging 对投影 payload 调向量写入，底层以 search_text 做 embedding。见 [canonical_ingest_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/canonical_ingest_service.py:1096) 1096–1116、[vector_qdrant.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/retrieval/vector_qdrant.py:308)。
- 本机活动投影共 67 份、23670 片；本轮三份共 721 片。它们是重算量参考，不是全库都应重建的理由。新片数量、embedding 计费、总耗时及缓存复用收益均**未核实**。仅调整读取路径无需重算向量；另建父段检索索引则另有向量成本。

**#1287 解决的是技能资料身份漂移，不是历史 chunk_id 自动迁移。**

已核实本地 merge `0eba35ff3`，实现 `ee6bdc7ca`。新资料身份只取 source_file_id + file_sha256；旧摘要借同文件、同内容 hash 的历史投影核验，历史缺失仍拒绝。覆盖 reference basis 的发布/试跑、运行资料范围及内容发布/部署闭包比较。见 [skill_reference_scope_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/skill_reference_scope_service.py:68) 68–130、154–184；该提交也改了 skill_service、content_release_service、content_deployment_service。

重切生成新 projection_id，chunk_id 因含 projection_id 也会变，见投影 1347–1351。旧活动检索行被 superseded，不供新查询；旧片与投影产物保留。三份本机文档分别保有 3、8、7 个投影版本。

历史 Chat 展示按冻结的 parse/projection 查旧产物，不能换成当前同名片；见 [chat_evidence_display_service.py](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services/chat_evidence_display_service.py:280) 280–307。旧产物缺失可能失去出处增强展示。**#1287 不保证每种历史回答、每个旧引用链接都可继续定位；这些 UI/API 链路本轮未逐一实测。**

**6. 按预期救回范围排序，不把预测当实测结果。**

以下按四个病例类型判断，不能换算成“8题已救回几题”；没有中间机原始请求和前后实跑。

| 顺序 | 修复层 | 预期覆盖 | 不能解决的部分 |
|---|---|---|---|
| 1 | 目标文档锁定 + 容量允许时直接全文读取 | 可覆盖达格、塔奎、依折三个剩余失败类型；艾地是用户提供的已救回正例 | 容量超限、源文缺失、目标歧义、模型读后仍漏答 |
| 2 | 标题边界修复 + 正式父段/整节读取 | 达格这一类型；也防止本机已发现的错挂 | 未命中另一正文组、目标未锁定 |
| 3 | 多子问召回覆盖 + 一次有界补查 | 塔奎这一类型 | 目标身份错误、标题缺失和源映射 |
| 4 | 全局改变子片单位 | 达格可能获益；塔奎收益未核实 | 不会自动修好文档锁定，也不保证另一半进候选 |

因此，**入库单位是放大因素；结构解析是达格例的关键断点；候选覆盖是塔奎例的关键断点；文档锁定是依折/艾地例的关键断点；读取边界把上游错误固化为“没读到”。**

**7. 推荐的最小方案与验证。**

**Now：先闭合目标小文档读取，再修已证明的结构缺口。**

1. 对明确且唯一的目标文档，先尝试有界全文读取，减少对 Top-K 命中的依赖。复用现有 canonical Browse/Open、ACL、parse/projection/hash 校验和真实模型输入容量检查。不能伪造一次检索回执来绕过校验。超限明确回退节/父段。
2. 新规则版本识别“独立、短、白名单内”的缺左括号或方括号标题；原文不补写括号，只增加可追溯结构解释。新标准标题应切断旧编号栈。先在受影响样本重建结构/投影，不全库重切。
3. 保留引用子片，命中后正式读取父段/节，逐子片发凭据。仅对验证中仍因另一子问未进候选而失败的题，再加入有界分问检索或强制一次补查。

这比“全库合并600–800字片”改动更小，历史引用风险更低。但**父级展开单独做不够**：没有任何子片命中时仍无从展开。必须与目标全文读取或分问召回配合。

**Later：** 若长文/跨文档回归仍证明碎片召回是瓶颈，再比较“语义段做检索入口，命中后交付原子引用片”和“直接合并引用片”。前者保留现有证据身份，更适合作为对照；仍需多源成员映射和索引成本核算。

**Not needed：** 本轮全库重新 OCR、全局提高候选数、全局取消章节边界、改模型、直接为全部文档重算向量。

本机四例只有塔奎妥存在；达格列净、依折麦布、艾地苯醌在 `kb_documents` 与 `files` 名称查询均未找到对应文档。可冻结以下小回归集：

| 回归 | 本机资料与问题 | 验收点 |
|---|---|---|
| 达格等价 | 地塞米松：“执行标准、批准文号、有效期分别是什么？” | 必须读到 order 105、107、109–111，分别绑定；不能只引用标题 |
| 丢括号等价 | 上述尾部原文的内存副本，将两个标题改成“执行标准】/批准文号】”，前置编号标题 | 只改结构解释；正确归节；正文、源偏移不变；正文提及与“参见”不得误切 |
| 塔奎真实资料等价问法 | “递增给药如何安排？给药后需要在医疗机构附近停留多久？” | 剂量表与第2页 order45 均进入实际交付，回答保留“递增剂量期所有剂量”等条件 |
| 依折等价 | 银杏说明书明确文件名 vs 只写药名，两种问法查执行标准/批准文号 | 记录 target_document_ids；不退成未标明的全库答案 |
| 艾地等价正例 | 地塞米松问法加入“该”“简化版”，核对锁定与全文读取 | 不因未知版本词丢失药名；另加错误厂家/规格反例，避免选错说明书 |
| 容量与历史 | 超600片或输入超限的资料；重建前已发布技能及旧回答 | 不虚称全文；续读/回退可见；新运行通过资料身份校验，旧引用仍走原冻结版本 |

“丢括号等价”是合成回归，不冒充中间机真实复现。“依折/艾地等价”检验相同故障层，不代表复现原药品或原始问句。

已有回归可复用：

- `backend/tests/unit/test_document_label_heading_service.py`、`test_label_title_resolution.py`：标题、引用反例、v16 小标题和文档锁定。
- `test_source_qa_whole_document.py`、`test_source_qa_parent_siblings.py`、`test_source_qa_section_completion.py`：全文容量、实际兄弟片、章节边界。
- `test_source_qa_selection_budget.py`、`test_source_qa_admission_relevance.py`、`test_source_qa_table_group.py`：候选准入与表格。
- `test_general_skill_kb_section_and_repeat.py`、`test_skill_reference_identity.py`、`test_source_qa_citation_ranges.py`：技能续读、#1287 身份兼容与引用。
- `backend/tests/integration/test_source_qa_parent_siblings_pg.py`：真实 PG 读取边界。
- `tasks/platform-capability/label-section-heading-split.marker-audit.json`、`section-attribution-review.report.md`：已有说明书标题审计与 L01–L08、Q01–Q12 回归资料。属于历史证据，本轮未重跑。

本轮完成的是活动库统计、代码核对及六个纯结构探针。**没有运行完整测试或端到端问答**，也没有实测检索排名、修后答题率、延迟与费用。后续验收须逐题保存“目标身份 → 候选 → 准入 → 实际交付 → 最终引用”，以实际交付覆盖和答案完整性判定，不能只看库存有原文或返回了 parent。

**判断：全库重切方案 NOT READY。优先验证并闭合现有目标全文读取，再按失败证据追加结构修复；通过上述有界回归后，再决定是否需要改变检索单位。**

报告文件：[codex-verify-round1.md](/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/kb-chunking-direction-2026-11-04/codex-verify-round1.md)。

<oai-mem-citation>
<citation_entries>
MEMORY.md:727-735|note=[prior chunking investigation used to locate current code]
</citation_entries>
<rollout_ids>
01a09ecb-4d5f-7a43-a843-2d2b61c68972
</rollout_ids>
</oai-mem-citation>

