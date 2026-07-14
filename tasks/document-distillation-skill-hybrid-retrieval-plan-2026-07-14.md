# 蒸馏知识 Skill 混合检索计划

**日期：** 2026-07-14
**状态：** revised after first review; ready for closure review
**交付方式：** 一个分支、一个开发周期、一次性完成

## 0. 目标与决策

目标只有一个：

> 让已经审核并发布到 Skill KB 的蒸馏知识，同时具备精确词法召回和换一种说法时的语义召回，并继续返回可核验原文证据。

采用最短路径：

1. PostgreSQL 中的蒸馏版本、知识条目和证据胶囊仍是唯一权威数据。
2. 现有 `kb_documents / kb_chunks / retrieval_chunks` 继续作为 Skill 的文本检索投影。
3. 同一批确定性蒸馏 chunks 额外写入现有 Qdrant，作为可重建语义索引。
4. 查询继续走现有 `search_kb_hybrid(...)`，不引入 LlamaIndex、GraphRAG、新向量库或第二套 Skill 工具。
5. 语义检索只扩大候选召回，不改变 approved/evidence/version 权限，也不能单独授权临床结论。

本期只解决 **Skill 使用蒸馏 KB 时的改写召回**。单文档验收 Chat 和临时多文档 Chat 仍使用当前 approved-only 词法检索，不在本期偷偷改成另一条检索实现。

## 1. 已核实现状

### 1.1 已具备

- `project_current_version_to_skill_kb(...)` 已把 current 版本中 approved、support-only、非 stale、证据完整的知识投影成确定性 KB chunks。
- 每个投影文档由 `version_id` 派生确定性 `doc_id`；每个 chunk 由 `version_id + item_id + source_ref` 派生确定性 `chunk_id`。
- Skill 已通过现有绑定、`search_skill_kb`、`pre_retrieve_kb` 和 evidence-token 链路消费这些 chunks。
- `search_kb_hybrid(...)` 已实现 PostgreSQL FTS + Qdrant semantic + RRF 合并。
- 本机 `bge-m3` 已通过项目 embedding client 的真实开发 preflight，返回 `remote_ok`、1024 维向量；这不等于医院运行或生产就绪。

### 1.2 当前缺口

- 蒸馏投影调用 `_replace_kb_chunk_rows(..., skip_remote_index=True)`，所以只写 PostgreSQL FTS，不写 Qdrant。
- `search_kb_hybrid(...)` 虽会调用 semantic 分支，但蒸馏 `doc_id` 没有对应向量点，实际主要依赖词法召回。
- 现有 `vector_qdrant.py` 使用的 `embed_texts(...) / embed_single(...)` 会在服务不可用时退回 hash 占位向量。此行为不能用于本期蒸馏语义索引或查询。
- `search_semantic_remote(..., require_searchable=True)` 当前没有真正增加 Qdrant `is_searchable` 过滤；生命周期安全依赖上游调用者先解析 readable doc IDs。本期不能让保留的 superseded 向量继续依赖这一口头约定。
- 当前投影 hash 和 Qdrant count 不包含 embedding 模型身份；同维度换模型后，旧向量可能被错误标成 `hybrid / already_applied`。
- 纯语义相似可能召回同一动作但不同疾病、药物或人群的内容，必须保留确定性硬语境门。

## 2. 数据与运行契约

### 2.1 不是两份知识

- 权威知识只存在于蒸馏 collection/items/capsules/version 中。
- PostgreSQL FTS 和 Qdrant 都是由权威知识生成的可重建投影，不能独立编辑。
- 修订只发生在蒸馏审核流程；修订激活后重新投影。

### 2.2 两种诚实运行状态

每次投影和检索都必须明确区分：

- `hybrid`：PG chunk 数量完整，且当前 embedding identity 下的 Qdrant point 数量等于预期；查询 embedding 为同一 identity 的真实 `remote_ok`。
- `lexical_only`：PG FTS 可用，但真实 embedding 服务不可用、向量缺失或语义查询失败。

`lexical_only` 仍可服务现有 Skill，但不得显示或记录为“语义检索就绪”。禁止把 placeholder/hash 向量包装成 hybrid。

`embedding_identity` 使用现有 settings/env 路径定义为以下字段的 canonical hash：

- `embedding_model_name`；
- 显式、稳定的 `embedding_model_revision`（本机 `bge-m3` 使用已记录的模型 revision 或权重 SHA-256 标识，不得只写可复用别名）；
- `embedding_dim`。

缺少 revision、identity 不匹配或同维度换模型时，一律视为 `lexical_only` 并要求重建向量。它不新增配置系统、数据库列或 UI 设置页；只在现有 settings/env 中增加一个稳定 revision 字段。该字段是运维声明，不声称能发现服务端在相同 revision 下偷偷换权重；此限制写入 closeout。

### 2.3 不变量

1. 只有 current 版本可新增或重建 Skill 投影。
2. 只有现有 approved source-grounding consumer 返回的知识可进入 PG/Qdrant。
3. raw、pending、rejected、stale、坏 quote hash 和未批准 capsule 不得进入任何检索索引。
4. FTS 与 Qdrant 使用完全相同的确定性 chunk ID、版本 ID、item ID 和 source-ref 身份；Qdrant point 额外记录 `projection_kind=distilled_skill_v1` 和 `embedding_identity`。
5. 向量只负责候选召回；最终证据仍来自 PostgreSQL 中的原始投影 chunk 和 evidence token。
6. 查询或索引 embedding 不是 `remote_ok`、维度不符、数量不符或含非有限数时，语义分支 fail closed。
7. 语义候选中的药物、疾病、操作等硬实体必须与查询兼容；未识别的高特异性疾病语境不得被语义相似度绕过。
8. 蒸馏语义入口必须在函数内部从 PostgreSQL 重新解析 `source_channel='distillation' AND is_searchable=TRUE` 的 doc IDs，再调用 Qdrant；不得信任调用者直接传入的 bound doc IDs。superseded/archived 版本即使仍保留向量，也不能被语义分支召回；Skill 绑定不得自动迁移到新版本。
9. 语义服务失败不得让既有可用 FTS 投影消失，也不得产生无证据 finding。
10. `hybrid` 状态必须由当前 PG count、当前 embedding identity 下的实时 Qdrant count 派生，不能缓存或只信任上次发布结果。

## 3. 实现任务

### T0. 增加严格 embedding/Qdrant 写入能力

修改 `backend/app/retrieval/vector_qdrant.py`：

1. 为蒸馏投影增加严格批量写入路径，复用 `embed_texts_with_status(...)`。
2. 只接受 `status == "remote_ok"`。
3. 校验向量数量、配置维度和所有数值有限。
4. 允许 Qdrant upsert 使用调用方已校验的 vectors，避免内部再次调用会 fallback 的 `embed_texts(...)`。
5. 保留现有普通 KB 调用兼容性；本期不得全局删除旧 fallback 行为。
6. 返回有界状态和写入数量，不返回 provider URL、密钥或文本内容。
7. 严格蒸馏 point payload 写入 `projection_kind=distilled_skill_v1`、`embedding_identity`、`doc_id`、`chunk_id` 和现有 locator 字段。
8. 增加按 `doc_id + source_scope + projection_kind + embedding_identity` 统计 point 的严格健康 helper；旧 identity 的点不计入当前健康度。

查询侧新增蒸馏专用严格 semantic helper，而不是改变共享默认行为：

- helper 接收 DB connection 和请求 doc IDs，先在 PostgreSQL 内重新筛选仍为 `distillation + is_searchable` 的 doc IDs；
- Qdrant 查询同时过滤 `projection_kind=distilled_skill_v1` 和当前 `embedding_identity`；
- 真实 query embedding 失败时返回空 semantic hits，并让 hybrid 调用方继续使用 lexical hits；
- 禁止用 hash query vector 搜索真实 Qdrant vectors；
- 普通 KB、case retrieval 和现有非蒸馏调用继续走原路径，避免本期全局改变 fallback 语义。

### T1. 将蒸馏投影升级为可重试 hybrid 投影

修改 `document_distillation_skill_projection_service.py`：

1. 继续复用现有 `_build_projection_chunks(...)`，不重读或重解析 PDF。
2. PG FTS 仍按现有事务和确定性 ID 写入。
3. 对同一批 chunks 执行严格 Qdrant upsert，并用 T0 新增的 identity-aware 健康 helper 验证当前 `embedding_identity` 的 point 数量等于 chunk 数量；不得用现有无 identity 过滤的总 count 冒充当前模型健康度。
4. 幂等判断从“PG hash/count 相同”升级为：
   - PG hash/count 相同且当前 `embedding_identity` 的 Qdrant count 相同 -> `hybrid / already_applied`；
   - PG 完整但 Qdrant 缺失 -> 只补向量，不重复创建 KB/FTS 行；
   - PG 完整但 identity 不同 -> 用相同确定性 point ID 重算并覆盖向量，完成前保持 `lexical_only`；
   - PG 内容漂移 -> 维持现有 fail-closed；
   - Qdrant 部分写入 -> 下次用确定性 point ID 清理/覆盖后重试。
5. 新投影或 backfill 的 semantic 失败不得破坏现有 PG FTS 可用性；返回 `lexical_only` 和稳定错误码。
6. 报告增加 `retrieval_mode`、`semantic_ready`、`embedding_identity_hash`、`expected_vector_count`、`actual_vector_count`，不提交模型路径、源文或向量。

不得简单把 `skip_remote_index=False`：现有高层函数会同时重写 PG 并使用可 fallback 的 embedding，无法满足严格真实向量和现有事务边界。

### T2. 在现有 hybrid 查询中加入安全语义候选

修改 `pg_qdrant_stack.py` 和最小必要的 Skill KB 调用层：

1. lexical 分支保持不变，继续负责药名、剂量、数值和原词命中。
2. 只有蒸馏 doc IDs 进入新的严格 semantic 分支；普通 KB 与 case retrieval 的现有行为不在本期全局改写。
3. 严格分支内部重新读取 PostgreSQL 的蒸馏投影可检索状态，取交集后再调用 Qdrant；任何直接传入 superseded doc ID 的调用都得到零语义结果。
4. semantic 分支只接受严格真实 query embedding，并只搜索当前 `embedding_identity` 的蒸馏 points。
5. 复用已有 medical NER / hard-context 逻辑，对 semantic-only 候选检查药物、疾病、操作和高特异性语境兼容性。
6. 未通过 hard-context 的 semantic hit 在进入 `search_skill_kb` 前过滤；不能指望 LLM 自行判断。
7. 不修改现有 hybrid 权重、RRF 公式或 reranker 参数；本期不做调参周期。hard-context 不是 relevance floor，同实体但弱相关的 semantic 候选仍是已知限制，必须写入 closeout，不得声称生产准确率已证。
8. Skill tool 响应或 retrieval trace 增加 `retrieval_mode=hybrid|lexical_only`，并保留 `_lexical_score / _semantic_score / _rrf_score` 的 source-safe 归因信息，但不增加新的医生操作。
9. evidence token 仍由最终返回的 PG chunk 文本、页码和来源信息生成；Qdrant payload 不是引用真相来源。

### T3. 版本生命周期与恢复

1. Qdrant point 使用版本派生的 `doc_id`，不同版本物理隔离。
2. PostgreSQL `kb_documents.is_searchable` 是生命周期权威；新的蒸馏严格 semantic helper 自己重解析该状态，不能依赖每个 caller 记得先解析。
3. 不自动把旧 Skill binding 改绑到新版本。
4. 不因 supersede 立即删除向量，以保留安全 rollback 能力；rollback 前重新核验 PG chunk 数量与当前 `embedding_identity` 的 Qdrant point 数量。
5. archived 或显式删除投影时才调用现有 `delete_qdrant_by_doc(...)` 回收向量。
6. Qdrant payload 中的 `is_searchable` 仅作纵深信息，不作为生命周期权威，避免外部非事务状态反向阻塞版本切换。
7. 测试直接调用蒸馏严格 semantic helper 并传入仍有 Qdrant points 的 superseded doc ID，必须返回零结果；同时覆盖标准 Skill 解析与显式 bound-doc runtime 路径。

### T4. 最小 UI 与状态呈现

只修改现有文档版本面板：

- `混合检索`：FTS 与真实向量均完整；
- `关键词检索`：FTS 可用，但 semantic 未就绪；
- `索引失败`：PG 投影本身不可用。

保留现有一个发布/重新校验动作，不增加新页面、设置中心或按钮组。embedding 服务配置继续走现有 settings/env，不在本期新建模型配置系统。

状态每次从 PG chunk count 与当前 `embedding_identity` 下的实时 Qdrant point count 派生；Qdrant 不可达、point 丢失或 identity 不匹配时立即显示 `关键词检索`，不能继续显示缓存的 `混合检索`。

### T5. 真实开发验收

使用现有抗癫痫 current 版本和测试 Skill：

1. 记录 PG chunk、Qdrant point 和 rule 表基线。
2. 在真实 `bge-m3` endpoint 下重新发布或 backfill 当前投影。
3. 证明 PG chunk count == Qdrant point count == expected count。
4. 原词问题继续由 lexical 命中正确 item。
5. 一条已知改写问题在 lexical 不足时由 semantic 命中同一正确 item；receipt 必须显示该 item 的 lexical score 为零或不足、semantic score 大于零，证明不是 lexical 偶然命中，并返回相同文档版本、页码和 evidence token。
6. 一条跨疾病/药物反例不得因语义相似返回该 item。
7. 停掉 embedding endpoint 后，查询明确降级为 `lexical_only`，不得使用 placeholder，也不得中断现有 Skill。
8. 更换同维度 embedding revision 后，旧 points 不得计为当前 hybrid；完成重投影前必须为 `lexical_only`。
9. supersede 测试证明向量仍物理存在，但蒸馏严格 semantic helper 和两条 Skill runtime 路径均不可检索旧版本；rollback 后只有完整的精确版本恢复。
10. 确认普通 KB、case retrieval、knowledge items、capsules、rule assets、rule collections 和蒸馏原始制品未被修改。

验收报告只提交 ID、数量、hash、状态和 source-safe 改写问题，不提交版权原文、向量或本机路径。

## 4. 测试门

### 后端

- strict embedding 拒绝 placeholder、timeout、error、错维度、错数量和 NaN/Inf。
- semantic query 失败时返回 lexical 结果，不用 hash 向量搜索。
- 投影只包含 approved/evidence-complete 内容。
- Qdrant point ID、doc ID、chunk ID 确定且重复发布不增行。
- 当前 embedding identity 纳入 point payload、count、幂等和健康判断；同维度换模型不会静默显示 hybrid。
- 删除或隐藏部分当前 identity 的 Qdrant points 后，实时状态立即降为 `lexical_only`，不得继续显示缓存的 hybrid。
- 已有 FTS 投影可被安全 backfill；失败时仍是诚实 `lexical_only`。
- semantic-only 候选必须通过 hard-context；跨疾病反例为零结果。
- 语义归因测试证明改写命中来自 semantic score，而不是 lexical 偶然命中。
- evidence token、页码和版本仍来自 PG 最终 chunk。
- superseded points 保留时，严格 semantic helper 仍在自身内部按 PG 状态返回零结果；supersede/archive/rollback 与现有 Skill binding 行为无回归。
- 普通 KB、case retrieval 的既有 embedding/fallback 行为有回归测试，本期严格模式不得全局扩散。
- direct document Chat、多文档 Chat、feedback/remediation 和 Phase C 投影测试保持通过。

### 前端

- 版本面板只显示一个紧凑 retrieval-mode 状态。
- 不增加第二个主按钮。
- 普通 Chat、Skill Chat 和文档问答界面无布局或行为回归。
- TypeScript 与 production build 通过。

## 5. 明确不做

- 不引入 LlamaIndex、Haystack、GraphRAG、Neo4j 或新向量数据库。
- 不新建第二套知识表、第二套 Skill 工具或第二份可编辑蒸馏数据。
- 不重做 PDF/OCR、chunking、蒸馏、审核或引用模型。
- 不修改 direct document Chat 的检索方式。
- 不做多文档自动综合、冲突裁决或临床结论晋升。
- 不部署医院 embedding 服务，不承诺 SLA、吞吐或生产可用性。
- 不启动 blind holdout、多人评测协议或精度调参周期；正式精准度评测仍需用户另行明确批准。

## 6. Hard Stops

出现以下任一情况立即停止并标记未完成：

- placeholder/hash embedding 被写入 Qdrant 或用于查询；
- pending/raw/stale 内容进入向量索引；
- semantic hit 绕过 hard-context 或 approved evidence gate；
- 向量失败导致既有 FTS 投影不可用；
- 旧版本仍能通过 Skill 绑定被检索；
- Qdrant 内容被当作引用真相而不回到 PG evidence；
- 蒸馏 semantic helper 信任调用者传入 doc IDs、未自行重查 PG `is_searchable`；
- superseded 蒸馏 points 仍能被严格 semantic helper 召回；
- embedding identity 缺失或不匹配时仍报告 `hybrid / already_applied`；
- UI 使用缓存状态，在向量丢失后仍显示“混合检索”；
- 为本期蒸馏严格模式而全局改变普通 KB 或 case retrieval 的 fallback 行为；
- 为通过少量问句而修改权重、阈值或添加文档专属同义词；
- 实现扩张成新框架、GraphRAG、PDF 工程或评测治理项目。

## 7. Exit

本期完成需同时满足：

1. 当前 approved 蒸馏版本在 PG 和当前 embedding identity 的 Qdrant points 中具有数量一致、ID 一致的检索投影。
2. Skill 的精确术语问题继续走 lexical，合理改写问题可走 semantic 找到同一知识。
3. 跨疾病/药物反例被 hard-context 拒绝。
4. 所有正式回答仍带同一版本的页码、原文证据和 evidence token。
5. embedding 不可用时诚实降级为 lexical-only，不使用 placeholder、不编造答案。
6. 蒸馏严格 semantic helper 自身按 PG 生命周期 fail closed；版本失效、rollback、repair 和现有 Chat/Skill 主路径无回归。
7. closeout 明确区分：`hybrid_skill_retrieval_ready`、`hospital_embedding_ready=false`、`production_accuracy_proven=false`。

达到这些条件后，蒸馏知识在 Skill 中具备真实 hybrid 检索能力；是否开展更正式的精准度评测，再由用户单独决定。
