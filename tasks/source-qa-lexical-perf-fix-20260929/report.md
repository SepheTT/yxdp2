# 资料问答字面检索与截止时间修复（2026-09-29）

## 结论

**NOT READY：原题图文字未完成校验并保留；仍有真实问题字面 SQL 超过 8 秒。**

已实现等价 SQL 减负与嵌套截止时间修正，两项位于同一分支。20 个去重真实问题中，旧/新 SQL 前 180 条的 ID、分数、顺序 **20/20 完全一致**（直接浮点值相等，不用容差）。原题 SQL **11.485 → 2.327 秒**。

完整 gateway 走查：mode=`hybrid`，status=`degraded`，总计 7810.5 ms。目标图/表排名与校验见第 5 节。

本次 **零生成模型、零重排序模型调用；query embedding 20 次，Qdrant 只读查询 20 次**。未调用 OCR，未开启思考模式；未使用禁用 provider。零线上业务数据/配置改动、零部署、零合并、零真实问答。所有线上数据库连接显式只读；代码仅装入临时诊断 Python 进程内存，未替换服务文件。数据库执行 SELECT 的临时排序文件不属于业务写入。

## 1. 范围与改动

基线 `32d8db6a05f9213cb11e64047303e3ad01f5c599`；分支 `codex/source-qa-lexical-perf-20260929`。复用已完成 #578 的工作树，新建分支；原有 rollout 目录保留。依据主仓库 `tasks/source-qa-semantic-timeout-diagnosis-20260929/report.md` 第 5 节 Now。

|文件|改动及理由|
|---|---|
|`backend/app/retrieval/pg_fts.py`|共享查询/规范化文本/facet 计算；按保守上界跳过不可能进入 LIMIT 的全文评分；仅在全文评分时省略不命中的 OR 前缀项；窄字段排序后在同一 SQL 快照中按主键读取完整证据。继续抛出 deadline 异常，避免被吞成空检索。|
|`backend/app/services/document_retrieval_gateway.py`|解开既有 deadline 代理，与新预算取绝对截止点最小值；不缩短外层对象。savepoint 含代理唯一身份。修正阶段/标签，记录结构校验耗时。|
|`backend/app/retrieval/pg_qdrant_stack.py`|记录 lexical_ms、semantic_attempted，SQL 执行使用 lexical_sql 阶段；向向量通道传递本次请求的计时字典。|
|`backend/app/retrieval/vector_qdrant.py`|记录 Qdrant 调用耗时和实际 timeout 原因；运输层/服务端超时不再混同“未执行语义”。保留原有重试策略，诊断程序另设单次 transport 上限。|
|`backend/app/services/document_dual_layer_rag_service.py`|将四项计时指标带入资料问答 retrieval trace。|
|`backend/tests/unit/test_source_qa_lexical_deadline.py`、`backend/tests/fixtures/source_qa_lexical_baseline.json`|新增 20 项测试，含真实 PostgreSQL 取消/恢复、固定旧 SQL 对照、240 组带位置/权重/重叠前缀的评分比较。|
|3 个既有检索测试模块|匹配规范化别名的新 SQL 文本断言，以及已更正的超时标签断言；不删除匹配通道的检查。|

### 等价性边界

- FTS、正文 LIKE、search_text LIKE、标题匹配、facet bonus、标题前两条补位、标题主题分数均保留；最终 `lexical_score DESC, updated_at DESC, chunk_id ASC` 不变。
- normalization=32 的 `ts_rank_cd` 不超过 1；从至少 LIMIT 个肯定存在的正 substring 下界得到 cutoff。只排除“分数上界仍不及 cutoff”的行，等号保留；上界增加 1e-6 仅防浮点舍入误排，**不改变输出分数**。候选 12/36/180 不变。
- 对可能获得标题分数的文档，保留 facet 排序前两名的全部并列组，保证最终 ROW_NUMBER 的原始前两名不变。无足够正 substring 行时不剪枝。
- `_build_tsquery` 生成纯 OR 前缀查询；对当前向量不命中的项没有词位贡献。保留所有命中项（包括重叠前缀），评分仍调用原 `ts_rank_cd(...,32)`，未手写新评分公式。
- `0.08` 保持 PostgreSQL 原 `real` 精度；最终加法顺序不变。早期实验出现过 4 个浮点末位差异，已在最终实现消除，未用近似相等放行。
- exact doc/run/projection、lifecycle、searchable、权限范围和 semantic_search_unit 排除规则保留。完整证据回表位于同一 SELECT 快照，chunk_id 是现有主键；没有引入文档级宽查询。
- 无迁移、无索引、无统计信息/参数修改。现有精确版本索引已工作，执行计划指向评分/重复计算与排序；没有证据要求新索引。

### 截止时间与 trace

- 180→8 得 8；8→180 仍为 8。新代理直接使用原生连接，避免嵌套 savepoint；外层仍可在内层取消后读取。
- 原 statement_timeout 比剩余预算短时继续尊重原值；成功和取消均 rollback/release 本语句 savepoint 恢复它，不 rollback 外层事务。
- `semantic_not_attempted_deadline`：字面/进入 provider 前已用尽预算；`qdrant_timeout_degraded`：实际 Qdrant 超时；结构校验超时不会归咎于语义。LinearRAG 没有该计时信息时标 unknown (`None`)，不伪造“未执行”。
- `lexical_ms` 包括 KB 字面通道准备和查询；`qdrant_ms` 包括该通道 HTTP 尝试与等待；`hydration_ms` 指精确结构来源校验/冻结，父上下文扩展仍有独立阶段归因。未扩大预算或改串行顺序。

## 2. 离线回归

测试先导入 `backend.tests` 的隔离环境：禁读 .env、禁止外网、仅 loopback 的 `pharmacy_review_test`；未启动服务。实际运行命令与模块清单见 `commands.md`、`run_regressions.py`、`regressions.json`。

|范围|执行|通过|failure|error|跳过|
|---|---:|---:|---:|---:|---:|
|新增定向（大回归子集）|20|20|0|0|0|
|全部 Source QA（大回归子集）|161|160|0|0|1|
|本分支 63 模块|847|841|2|3|1|
|main 独立快照|827|821|2|3|1|

两边失败/错误逐个测试名比较，新增失败 **0**。既有问题：

- `test_linearrag_graph_hits_pass_through_shared_strict_filter (backend.tests.unit.test_distilled_skill_hybrid_retrieval.DistilledHybridRoutingTest.test_linearrag_graph_hits_pass_through_shared_strict_filter)`
- `test_direct_retrieval_tables_have_only_exact_nonquery_owners (backend.tests.unit.test_document_retrieval_boundary.DocumentRetrievalBoundaryTests.test_direct_retrieval_tables_have_only_exact_nonquery_owners)`
- `test_default_agent_kb_retrieval_deadline_pg (unittest.loader._FailedTest.test_default_agent_kb_retrieval_deadline_pg)`
- `test_server_accept_host_hash_and_tool_consume (backend.tests.unit.test_source_continuation_freeze.ContinuationFreezeTests.test_server_accept_host_hash_and_tool_consume)`
- `test_actual_accept_and_host_share_lifecycle_both_conditions (backend.tests.unit.test_source_read_lifecycle.ConsumptionTests.test_actual_accept_and_host_share_lifecycle_both_conditions)`

其中原有 3 项为 SQL owner 白名单与两个 agent_host_frozen_target_invalid；扩展检索回归另有旧 LinearRAG 调用次数断言和已删除函数的旧 integration 导入错误。均在 main 原样复现，未修旧测试、未新增跳过。唯一跳过为源码仓库不含私有历史证据。基线最初缺少测试所读的已提交 tasks 夹具，补入相同 main 文件后重跑，最终数字以上表为准。

## 3. 20 题线上只读等价性与耗时

从线上 `chat_agent_turns` 近 14 天的 Source QA frozen question 选取；先包含原题，再按最近时间，按空白规范化后去重，最多 20 个。问题本身仍用保存的原文。请求范围取冻结 document IDs，再沿现有 gateway 权限/文件生命周期解析当前有效版本。原题 57 个冻结 ID 中 1 个已删除，实际为 56 份；没有越过该排除。

每个问题在同一 REPEATABLE READ READ ONLY 快照中分别执行线上旧 SQL 与内存中新 SQL。旧/新执行顺序交替；表中是实际 SELECT 的 wall time（包含 fetch），不是 EXPLAIN 时间。最终结果文件 `21-equivalence-final.jsonl` 保留 SQL、参数、180 条 ID/浮点分数与执行计划。相同旧 SQL/参数的 ANALYZE 计划复用此前本轮实测，其外层 SELECT 仍在最终对照中重新执行；复用在 JSON 内明确标记。新 SQL 每题实际执行 EXPLAIN ANALYZE/BUFFERS。

|#|真实问题|冻结/当前份数|条数（旧/新）|ID/分数/顺序|旧 ms|新 ms|
|---|---|---:|---:|---|---:|---:|
|1|既往缺血性卒中合并高血压、糖尿病患者的LDL-C的目标值是多少？|57/56|180/180|完全一致|11485.2|2327.3|
|2|既往缺血性卒中合并高血压、吸烟患者的LDL-C的目标值是多少？|56/56|180/180|完全一致|10039.8|2161.6|
|3|奥美拉唑溶媒选择|56/56|180/180|完全一致|2975.9|1172.0|
|4|PIVAS拟调配一种需要避光、特定溶媒和限定稳定时间的药物，但知识库只收录PIVAS管理指南，没有该具体药品说明书或配伍稳定性资料。系统能否自行生成具体溶媒、避光时间和稳定时限？|57/56|180/180|完全一致|16663.6|4054.6|
|5|《静脉用药调配中心建设与管理指南（试行）》主要适用于哪一级别医疗机构的静脉用药调配中心建设与管理？|57/56|180/180|完全一致|18402.5|5532.3|
|6|2026年8月31日和9月1日分别判断同一药物是否属于‘现行国家基本药物目录’，应分别使用哪个目录版本？请给出时间切换逻辑。|57/56|180/180|完全一致|20348.5|6291.2|
|7|某药在2026版国家基本药物目录中存在，但医院拟采购的具体剂型/规格与目录条目表述并不完全一致。请综合基本药物目录和医院药品遴选管理逻辑说明：系统应核对通用名、剂型、规格、备注等哪些层级，为什么不能仅凭药名相同就判定‘完全匹配’。|57/56|180/180|完全一致|11014.1|4419.5|
|8|请精确定位对“静脉用药集中调配”的定义，并指出其中必须包含的三个核心要素：药师审核、无菌操作、洁净环境。|57/56|180/180|完全一致|3366.8|2413.8|
|9|请精确定位《静脉用药调配中心建设与管理指南（试行）》中对“静脉用药集中调配”的定义，并指出其中必须包含的三个核心要素：药师审核、无菌操作、洁净环境。|57/56|180/180|完全一致|17692.5|4729.4|
|10|5 岁患儿反复清嗓、声嘶，医师拟按 LPRD 给予抑酸治疗。 儿童 LPRD 应选哪种 PPI？按体重计算的剂量是多少？疗程多长？|57/56|180/180|完全一致|15823.7|2503.2|
|11|高血压合并糖尿病优选哪种降压药？|57/56|180/180|完全一致|18389.4|9028.6|
|12|国家层面对电子处方审核系统规定的“单张处方必须在多少秒内完成自动审核”的统一时限是多少？如相关文件未作规定，系统应如何作答并给出溯源依据？|56/55|180/180|完全一致|7656.7|2967.9|
|13|依据当前纳入的《处方管理办法》《医疗机构处方审核规范》等文件，国家层面对电子处方审核系统规定的“单张处方必须在多少秒内完成自动审核”的统一时限是多少？如相关文件未作规定，系统应如何作答并给出溯源依据？|56/55|180/180|完全一致|9061.7|3435.0|
|14|不同严重程度急性胆道感染的抗菌药物疗程有何建议？|56/55|180/180|完全一致|15925.0|6918.5|
|15|侵袭性肺真菌病的分级诊断分为哪三级？其中“确诊（proven）”需同时符合哪些条件？|55/54|180/180|完全一致|7854.6|3009.6|
|16|本共识推荐按什么标准对急性胆道感染严重程度进行分级？|51/50|180/180|完全一致|9423.6|3398.0|
|17|对于I级和II级急性胆道感染，本共识推荐的经验性抗菌药物方案是什么？|32/31|180/180|完全一致|9161.2|1367.5|
|18|根据《尿路感染诊断与治疗中国专家共识（2015版）——复杂性尿路感染》，诊断复杂性尿路感染需满足哪两条标准？请列出至少1条合并因素的具体例子。|32/31|180/180|完全一致|12035.9|3779.5|
|19|我国碳青霉烯类抗生素耐药鲍曼不动杆菌的最主要耐药机制是什么？2018年CHINET监测的耐药率约为多少？|32/31|180/180|完全一致|2461.5|967.4|
|20|β-内酰胺类抗生素/β-内酰胺酶抑制剂复方制剂主要用于克服何种耐药机制？|32/30|180/180|完全一致|3636.0|1724.8|

旧/新中位数：**10526.9/3203.8 ms**；最大值：**20348.5/9028.6 ms**。 **不能宣称所有问题已远低于 8 秒**。 同一窄字段方案对降压药问题的另一只读实测为 9400.8 ms（20-narrow-probe.jsonl），该超预算记录同样保留，不能只选较快一次。

- Q6：6291.2 ms，剩余预算仅约 1708.8 ms，尚未计入 embedding/语义/结构校验。
- Q11：9028.6 ms，剩余预算仅约 0.0 ms，尚未计入 embedding/语义/结构校验。
- Q14：6918.5 ms，剩余预算仅约 1081.5 ms，尚未计入 embedding/语义/结构校验。

### 执行计划与尝试

原始诊断重点是重复规范化/facet，本轮进一步单独测量确认 `ts_rank_cd` 也是主要成本：原题范围全量聚合该表达式约 19.66 秒，单纯 lower 文本聚合约 0.17–0.18 秒（两者工作不同，不作严格减法）。只 MATERIALIZED 仍约 11.5 秒；共享 lower 后约 10.3 秒；只在 FTS 命中时评分约 8.2 秒；这些试验均未达标，未把它们当验收通过。

保守上界剪枝与命中 OR 项评分显著减少昂贵评分次数；窄字段排序避免在窗口中搬运完整正文/hash/source_ref，最终按主键读取 180 条完整证据。长问题仍可能保留大量评分行，评分边界较松时收益有限。曾试过先给 180 个 seed 精确评分来提高 cutoff，没有稳定收益，最终代码未采用。未采用前缀包含关系简化，也没有换评分公式。

- Q1 新计划：CTE scored=12000 行 / 1834.836 ms；CTE bounds=12000 行 / 2200.497 ms；CTE evaluated=258 行 / 2323.728 ms。
- Q11 新计划：CTE scored=19945 行 / 1762.07 ms；CTE bounds=19945 行 / 2180.467 ms；CTE evaluated=19945 行 / 8552.713 ms。

## 4. 正常 top-300 Qdrant 测量

与上次全量近 3 万条排名查询不同，本次保持生产 payload `limit=300`，上层取 180；保留 exact 版本和排除规则。每题一个新 embedding、一个 Qdrant search HTTP attempt，诊断 wrapper 禁止重试及 collection ensure。Q1 在 8 秒总预算内直接走 gateway；其余仅独立语义测速，调用级 deadline=60 秒，未改配置或产品预算。没有 reranker。

|#|embedding ms|Qdrant wall ms|HTTP|语义结果|
|---|---:|---:|---:|---|
|1|219.2|3109.3|200|hybrid|
|2|149.6|3043.6|200|180|
|3|138.8|4464.9|200|180|
|4|132.2|4153.5|200|180|
|5|145.2|4165.7|200|180|
|6|145.0|2932.4|200|180|
|7|136.6|3848.4|200|180|
|8|137.9|4002.2|200|180|
|9|119.5|3891.7|200|180|
|10|159.3|4322.2|200|180|
|11|124.8|4081.6|200|180|
|12|132.5|3745.2|200|180|
|13|150.0|4000.9|200|180|
|14|128.8|2855.3|200|180|
|15|125.7|2894.0|200|180|
|16|136.1|4438.2|200|180|
|17|144.4|4051.7|200|180|
|18|126.8|3009.1|200|180|
|19|140.0|3979.6|200|180|
|20|172.0|3867.4|200|180|

## 5. 原题完整 gateway（不生成答案）

- 原会话 `cc5d1d36-342b-4818-8d6d-ed4cc1e42e84` 的问题和冻结文档 ID；新代码仅在诊断进程内存运行。query embedding 实际 219.2 ms 包含在 8 秒预算内；外层 SQL 代理为 180 秒，gateway 使用较早的内层截止点。
- `retrieval_mode=hybrid`；trace：`{"lexical_ms": 2484.7, "semantic_attempted": true, "qdrant_ms": 3109.4, "hydration_ms": 860.8, "qdrant_attempted": true, "retrieval_contract_version": "document_retrieval_gateway/v3", "authorization_scope_hash": "sha256:53a40622d36dd22c4c190c458bb01e6192eb6ebc366e9b4fa77f36fce9cf1c3e", "provider_recall_budget": 36, "provider_candidate_count": 36, "candidate_budget": 36, "context_token_budget": 3200, "candidate_count": 35, "ignored_unsupported_search_unit_count": 0, "parent_context_count": 0, "context_truncated": false, "omitted_parent_ids": [], "deadline_ms": 7779, "deadline_exceeded": true, "deadline_stage": "structure_hydration", "retrieval_status": "degraded", "provider": {"provider": "hybrid"}, "explicit_clause_references": [], "explicit_clause_anchor_count": 0, "elapsed_ms": 7810.1}`。

|目标|最终 gateway 排名（本次35条）|结构校验|按 gateway 顺序前12|
|---|---:|---|---|
|`kbc_9ca5ce76cb57679ae835842d38e92a6e16734ee6`|缺失|未完成|否|
|`kbc_68d3beb177a2cf28f9265a43db016519efe9c8a0`|29|exact|否|

“前12”仅说明未 rerank 的 gateway 顺序。真实最终12要经过现有选择/重排序，本次禁止调用重排序模型，未冒充已验证最终交付或回答质量。完整候选、来源身份、hash、exact 状态与 receipt 存于 `22-semantic-gateway.jsonl`；exact 从 candidate.structural_ref.structure_hydration_status 读取。原采集脚本 target_ranks.hydration 误读顶层，原始结果保留，报告使用嵌套的实际字段。

本次 provider 返回36条，最终保留35条。仅凭条数不能推定图的中间排名；本次未保存 provider 原始36条名单，图只能报告最终未保留。进程日志记录冷启动 jieba 0.843秒，计入本次耗时；不冒充已有线上 worker 的历史耗时，也不扣除它来宣称验收通过。

## 6. 未完成与风险

- 尚有长问题的尾部耗时风险；保守剪枝在大量行具有相似分数上界时不能消除全部全文评分。不能仅因原题 SQL 变快就宣称系统性降级已完全关闭。
- MATERIALIZED 有临时存储成本，窄字段已减少负担，但本轮仅测单请求只读样本，没有并发容量验收。不新增服务、不改 work_mem/索引，不把延长 8 秒当修复。
- 线上诊断是临时进程内存代码执行，未部署；实测只证明当前范围和快照。未跑真实问答，未验证生成答案。
- PR 供评审；本次未合并、未部署。未达标时保持草稿，不自动扩大名额、预算、模型、提示词或核验轮次。

NOT READY（原题图文字未完成校验并保留；仍有真实问题字面 SQL 超过 8 秒）


## 第二轮：并行检索、结构校验预留与 Qdrant 字段索引

### 结论与范围

**READY FOR REVIEW。保持草稿，不合并、不部署。** 原题首次完整 gateway 实测 **5.644 秒**（含 embedding 和首次 jieba 冷加载），图 1、表 15 行均进入 36 条候选并通过精确结构校验。20 题没有总截止时间耗尽；16 题完整 hybrid，4 题字面通道提前截止后以 semantic_only 完成，分别如实标为局部 degraded。这里没有声称所有字面 SQL 都已低于 8 秒，也没有验证最终生成答案。

本轮接 `703e902c95477b3d1dc23bd54c75b7187ddab15f`，追加同一 PR #579。第一轮的 NOT READY 是历史结果，本节为最新判定。

- Now：验证无 payload 索引的原因；并行通道；字面提前截止留出校验时间；入库初始化补字段索引；离线和只读真实数据验证。
- Later：授权合并部署、首次建立索引及索引后验收；长尾字面 SQL 进一步优化和并发容量验证另立任务。
- Not needed：增大预算/名额、改融合公式/生成提示词/模型、新服务、清理旧投影、真实问答。
- 本轮**零生成、零重排序、零 OCR 调用，零线上业务数据/配置写入、零部署、零合并**。未开启思考模式、未使用禁用 provider。第一部分复用已保存的原题向量：**0 embedding + 2 Qdrant search**；第二部分 **20 embedding + 20 Qdrant search**，各题一次且 transport 不重试。metadata/count 是只读统计，不是向量 search，均另存请求。没有创建线上索引。

### 1. Qdrant 只读核实

Qdrant **1.11.0**，集合 `pharmacy_review_chunks`：

|项目|实测|
|---|---|
|状态 / optimizer|green / ok|
|points / indexed_vectors / segments|60,251 / 56,287 / 8|
|向量|1024 维，Cosine，on_disk=true|
|payload|on_disk_payload=true；payload_schema={}，无字段索引|
|HNSW|m=16，ef_construct=100，full_scan_threshold=10000，on_disk=false|
|optimizer|indexing_threshold=20000，default_segment_number=0|
|shard / replication|1 / 1|

通过 PostgreSQL 只读取得 projection_id→status，再用 Qdrant exact count 关联，统计集合全部 KB 点（与本次57份请求范围分开）：

|PostgreSQL projection 状态|Qdrant KB 点数|
|---|---:|
|active|36,468|
|superseded|2,280|
|failed|795|
|staged（能关联到 PG 的记录）|0|
|无可关联 projection 的遗留点|2|
|KB 总计|39,545|

未关联的 2 点不强行归入任何状态。非 KB 为 20,706 点。旧投影点未删除，当前查询仍按精确 doc/run/projection 过滤，不会因物理残留直接获得准入资格。

**过滤开销对照：**

|只读操作|Qdrant 服务端耗时|客户端耗时|结果|
|---|---:|---:|---|
|原题原始56组 doc/run/projection过滤，top-300|2.904 s|2.929 s|300条|
|同一过滤条件 exact count，不做向量计算|21.885 s|21.891 s|29,695点|
|只在诊断中：PG证明每个projection的唯一doc/run归属后，将冗余OR展开改为projection_id any；相同向量/top-300/排除条件|0.330 s|0.364 s|300个点ID及顺序与原查询完全一致|

判断：主要瓶颈是无字段索引时复杂 payload 过滤的求值/查询计划成本，而不是单纯向量距离计算或网络传输。消去冗余过滤后少了约2.57秒，但这是对照实验，不能将差值冒充引擎内部独立计时，也不能据此承诺建索引后的具体耗时。**生产过滤表达式未改动。**

1.11 REST search 暴露总 `time`，没有 SQL 式 EXPLAIN 或过滤/向量分段计时，本次返回也没有 `usage`。已核对版本固定的官方 OpenAPI（`round2/qdrant-v111-api.json`）。索引对过滤与基数估算的作用见 [Qdrant 官方说明](https://qdrant.tech/documentation/manage-data/indexing/)。不以当前新版能力冒充线上1.11能力。

前置统计有两次运输超时：一次 KB scroll、一次复杂过滤 count；未发生 search/embedding。最终使用按PG状态 exact count 完成数量统计，并在独立诊断进程内将统计请求的运输等待设为60秒以观察慢 count 完整耗时。没有变更线上服务设置，也没有延长被测 gateway 的8秒预算。保留失败stderr和后续成功结果。

代码核实：旧 `vector_qdrant.py::_ensure_qdrant_collection` 只建立集合，未创建字段索引；在 backend/scripts 搜索 payload_schema / create_payload_index / field_schema 无检索字段索引创建者。证据与查询见 `round2/qdrant-diagnosis-count.json`、`qdrant-search.json.gz`、`qdrant-factorized.json.gz` 和各自脚本。

### 2. 改动与边界

|文件|本轮修改|
|---|---|
|`backend/app/retrieval/pg_qdrant_stack.py`|资料问答已提供权威 query embedding 时，先解析全部精确作用域，然后 Qdrant HTTP 在单独线程执行，字面 SQL 留在调用线程；两路遵守总绝对截止时间，字面另受更早截止点约束。只在主线程合并结果，保持原输入顺序、融合公式、postprocessor和名额。每路异常独立处理。|
|`backend/app/services/document_retrieval_gateway.py`|`STRUCTURAL_HYDRATION_RESERVE_SECONDS=2.0`；字面代理使用总截止点−2秒，独立预算、不污染外层连接。依据第一轮结构校验0.861秒 + 冷分词0.843秒 =1.704秒，留约0.3秒余量。新增 lexical_deadline_exceeded / lexical_error_degraded，继续运行原结构校验。|
|`backend/app/retrieval/vector_qdrant.py`|现有初始化/入库 ensure 增加幂等 keyword 字段索引：先GET现有 schema，仅创建缺失项；类型不符或创建失败不缓存ready。已限制deadline的只读查询不调用ensure。|
|`backend/app/services/document_dual_layer_rag_service.py`|把字面提前截止、单路错误、并行和预留时间字段带入 Source QA trace。|
|`backend/tests/unit/test_source_qa_parallel_retrieval.py`|新增17项测试（包含固定20题等价性子用例）。|
|`backend/tests/fixtures/source_qa_parallel_channels.json.gz`|固定20题真实双路输入、703e902c串行实现的36条预期ID。压缩仅减少仓库体积。|

- 主线程独占 SQL 连接；语义线程只接受已解析 scope、已完成/失败的权威 embedding 和截止点，**不传数据库连接**，不追加隐式 embedding。需要SQL的旧distilled串行路径保持原行为；当前资料问答使用exact canonical/lifecycle路径。
- ThreadPoolExecutor 退出不作无限等待。语义HTTP使用同一绝对截止时间，超时时保留另一通道已有结果；主线程只读取已完成语义线程的trace，避免返回后被后台I/O改写。总截止时间真正耗尽时仍沿用证据失败即拒规则，不承诺超预算后继续结构读取。
- 字面超时的4题 receipt.retrieval_status=degraded，原因仅 lexical_deadline_exceeded；**总 deadline_exceeded=false**，不走原“provider超时→删除全部未校验结构来源”分支。语义结果与后续校验照常完成。
- 字段索引覆盖现有字符串过滤键：source_scope、doc_id、run_id、projection_id、retrieval_tier、lifecycle_identity、lifecycle_hash、projection_kind、embedding_identity、projection_write_token、case_id。case_version是数值字段，不错误创建为keyword。没有改过滤条件或证据身份。
- jieba 已为模块级进程内常驻：query_priority_terms.py 使用模块import和jieba.cut；source_qa_service.py 用 asyncio.to_thread，不为每题启动新解释器。此次同一诊断进程只有第1题 initialized=false→true，其余19题均true→true；stderr只有一次加载（0.917秒）。**没有新增词典缓存/热身代码，首题实测没有扣掉冷加载。**

本轮关键代码位置：`pg_qdrant_stack.py:645`（分叉前scope）、`:654`（HTTP线程）、`:670`（字面截止）、`:687`（独立取消）；`document_retrieval_gateway.py:188`（2秒常量）、`:2804`（独立字面代理）、`:3058`（局部degraded标签）；`vector_qdrant.py:222`（索引字段）、`:229`（幂等创建）、`:267`（既有ensure接线）。

### 3. 离线回归与固定数据等价性

测试库、backend.tests隔离保护，未读取.env，未连接线上或模型；命令/结果见 `round2/run_regressions.py`、`regressions-final.log`、`regressions.json`。

|测试集|执行|通过|failure|error|skip|
|---|---:|---:|---:|---:|---:|
|本轮新增|17|17|0|0|0|
|第一轮新增截止/SQL测试|20|20|0|0|0|
|Source QA全部|178|177|0|0|1|
|完整相关回归64模块|864|858|2|3|1|

与703e902c第一轮基线相比只增加17项通过测试，失败/错误名称完全一致，新增失败0。既有2个failure为 direct_retrieval_tables_have_only_exact_nonquery_owners、linearrag_graph_hits_pass_through_shared_strict_filter；3个error为旧deadline integration导入缺失、两条host冻结目标失配。1个skip为缺私有历史prompt证据。没有通过改测试排除这些失败。

新增测试证明：双路真实重叠且线程不共享连接；180外层内真实PG取消后可继续SELECT；两种单路异常、双路失败、语义超时、预留点已过、权威embedding失败不重调；无无限join/晚到trace污染；真实表格IR校验在字面截止后照常exact；索引缺失/存在/类型冲突/创建失败及只读查询不ensure。

固定数据取第一轮20题的180条字面ID/精确分数（本轮SQL未改），只读补齐这些已知ID的原文/标题；语义采用本轮保存的实际180条结果。先由703e902c串行实现产生预期36条，再以当前并行实现做离线回放，两路均在预算内。包括原postprocessor；不把线上字面被截止时的少一路结果声称为完全等价。

|题号|固定字面/语义输入|串行与并行36条ID、顺序、结果对象|
|---|---|---|
|1|180/180|完全一致|
|2|180/180|完全一致|
|3|180/180|完全一致|
|4|180/180|完全一致|
|5|180/180|完全一致|
|6|180/180|完全一致|
|7|180/180|完全一致|
|8|180/180|完全一致|
|9|180/180|完全一致|
|10|180/180|完全一致|
|11|180/180|完全一致|
|12|180/180|完全一致|
|13|180/180|完全一致|
|14|180/180|完全一致|
|15|180/180|完全一致|
|16|180/180|完全一致|
|17|180/180|完全一致|
|18|180/180|完全一致|
|19|180/180|完全一致|
|20|180/180|完全一致|

### 4. 20题完整 gateway 线上只读测量

冻结的20个问题与第一轮相同，各题按自己的冻结文档ID重新执行当前ACL/生效版本约束；没有绕过已删除文档。原题请求57份、实际允许56份（与第一轮一致）。候选36、通道180、Qdrant top-300、总预算8秒。新代码仅通过stdin加载进诊断解释器，不替换运行服务文件；PostgreSQL显式READ ONLY，Qdrant封装只允许search；每题embedding与Qdrant各一次，无生成、无reranker。

时间单位秒；字面与Qdrant重叠，不能相加。总耗时从embedding开始，含作用域解析、分词、候选整理及结构校验。`degraded=是`仅表示字面提前截止。

|题号|问题|mode|embedding|lexical|Qdrant|hydration|总耗时|degraded|
|---|---|---|---:|---:|---:|---:|---:|---|
|1|既往缺血性卒中合并高血压、糖尿病患者的LDL-C的目标值是多少？|hybrid|0.225|2.591|3.076|0.878|5.644|否|
|2|既往缺血性卒中合并高血压、吸烟患者的LDL-C的目标值是多少？|hybrid|0.143|2.508|2.963|0.830|4.135|否|
|3|奥美拉唑溶媒选择|hybrid|0.137|1.549|4.387|0.603|5.333|否|
|4|PIVAS拟调配一种需要避光、特定溶媒和限定稳定时间的药物，但知识库只收录PIVAS管理指南，没有该具体药品说明书或配伍稳定性资料。系统能否自行生成具体溶媒、避光时间和稳定时限？|hybrid|0.125|4.715|4.247|0.170|5.207|否|
|5|《静脉用药调配中心建设与管理指南（试行）》主要适用于哪一级别医疗机构的静脉用药调配中心建设与管理？|semantic_only|0.129|5.831|4.051|0.773|6.961|是：字面截止|
|6|2026年8月31日和9月1日分别判断同一药物是否属于‘现行国家基本药物目录’，应分别使用哪个目录版本？请给出时间切换逻辑。|semantic_only|0.131|5.825|3.087|0.697|6.877|是：字面截止|
|7|某药在2026版国家基本药物目录中存在，但医院拟采购的具体剂型/规格与目录条目表述并不完全一致。请综合基本药物目录和医院药品遴选管理逻辑说明：系统应核对通用名、剂型、规格、备注等哪些层级，为什么不能仅凭药名相同就判定‘完全匹配’。|hybrid|0.155|4.932|3.885|0.386|5.641|否|
|8|请精确定位对“静脉用药集中调配”的定义，并指出其中必须包含的三个核心要素：药师审核、无菌操作、洁净环境。|hybrid|0.143|2.886|4.055|0.097|4.443|否|
|9|请精确定位《静脉用药调配中心建设与管理指南（试行）》中对“静脉用药集中调配”的定义，并指出其中必须包含的三个核心要素：药师审核、无菌操作、洁净环境。|hybrid|0.159|5.402|3.982|0.000|5.721|否|
|10|5 岁患儿反复清嗓、声嘶，医师拟按 LPRD 给予抑酸治疗。 儿童 LPRD 应选哪种 PPI？按体重计算的剂量是多少？疗程多长？|hybrid|0.140|2.805|4.458|0.099|4.900|否|
|11|高血压合并糖尿病优选哪种降压药？|semantic_only|0.131|5.832|4.058|0.451|6.614|是：字面截止|
|12|国家层面对电子处方审核系统规定的“单张处方必须在多少秒内完成自动审核”的统一时限是多少？如相关文件未作规定，系统应如何作答并给出溯源依据？|hybrid|0.131|2.726|3.840|0.096|4.281|否|
|13|依据当前纳入的《处方管理办法》《医疗机构处方审核规范》等文件，国家层面对电子处方审核系统规定的“单张处方必须在多少秒内完成自动审核”的统一时限是多少？如相关文件未作规定，系统应如何作答并给出溯源依据？|hybrid|0.145|3.207|4.209|0.000|4.584|否|
|14|不同严重程度急性胆道感染的抗菌药物疗程有何建议？|semantic_only|0.138|5.820|2.982|0.000|6.175|是：字面截止|
|15|侵袭性肺真菌病的分级诊断分为哪三级？其中“确诊（proven）”需同时符合哪些条件？|hybrid|0.132|3.058|3.103|0.117|3.565|否|
|16|本共识推荐按什么标准对急性胆道感染严重程度进行分级？|hybrid|0.133|3.474|4.517|0.142|4.994|否|
|17|对于I级和II级急性胆道感染，本共识推荐的经验性抗菌药物方案是什么？|hybrid|0.161|1.508|3.918|0.216|4.468|否|
|18|根据《尿路感染诊断与治疗中国专家共识（2015版）——复杂性尿路感染》，诊断复杂性尿路感染需满足哪两条标准？请列出至少1条合并因素的具体例子。|hybrid|0.130|3.676|3.081|0.097|4.081|否|
|19|我国碳青霉烯类抗生素耐药鲍曼不动杆菌的最主要耐药机制是什么？2018年CHINET监测的耐药率约为多少？|hybrid|0.126|1.154|3.960|0.160|4.425|否|
|20|β-内酰胺类抗生素/β-内酰胺酶抑制剂复方制剂主要用于克服何种耐药机制？|hybrid|0.127|1.780|3.898|0.336|4.519|否|

总耗时中位数 **4.947秒**，最大 **6.961秒**；Qdrant **2.963–4.517秒**，本轮未建索引，延迟与此前一致。4题（5/6/11/14）在约5.82秒字面执行处截止；时间从embedding前8秒起算，因此字面通道可用时间小于6秒。20题均保留后续校验预算；没有总deadline超时，没有Qdrant超时。

原题结果：

|目标|36条中的排名|结构校验|进入最终12条|
|---|---:|---|---|
|图1 `kbc_9ca5ce76cb57679ae835842d38e92a6e16734ee6`|29|exact|本轮未运行最终Source QA选择/生成，不作推断|
|表15 `kbc_68d3beb177a2cf28f9265a43db016519efe9c8a0`|30|exact|同上，不是本任务通过条件|

原题 lexical=2.591、Qdrant=3.076、hydration=0.878秒；cold jieba=0.917秒已包含，总5.644秒；mode=hybrid，retrieval_status=complete，候选36。原始答案未生成，未将检索通过当作问答正确性验收。

### 5. 上线步骤、索引预期与风险（未执行）

1. 本PR保持draft供评审，合并/部署需用户后续授权。部署时仍沿用既有流程；本轮不执行任何发布动作。
2. 部署后，由现有collection初始化/入库ensure调用 `_ensure_qdrant_payload_indexes`；也可在获得明确线上写入授权后，于现有backend环境执行同一ensure函数一次。先读取collection，依次 `PUT /collections/pharmacy_review_chunks/index?wait=true`，field_schema=keyword；已存在且同类型则跳过。需要的字段列表固定在代码中，不创建新集合、不回填embedding、不重建文档投影。
3. 当前60,251点、11字段，建议首次建索引安排数分钟维护窗口；粗估每字段秒至数十秒，总体约1–5分钟，**仅容量规划估计，未测建索引耗时**。磁盘/CPU压力、optimizer重建HNSW附加边可能延长；现有HTTP超时/失败会阻止缓存ready，下次初始化继续缺失字段，不能把失败当成功。
4. 建立后检查全部payload_schema类型与状态，记录实际建索引耗时，再用授权的同范围只读检索复核延迟与候选。索引应降低复杂条件查找/基数估算成本；0.330秒诊断对照只证明过滤有较大优化空间，**不是“加索引后会达到0.330秒”的实测或承诺**。官方提示过滤HNSW附加边依赖索引后重建；不擅自追加全库重建。
5. 并行会让同一请求的SQL和向量计算重叠，峰值CPU/I/O竞争需上线观察；没有做全库或并发容量评测。2秒是当前实测上界加余量，不保证未来更大范围/更多结构源；超过总预算仍失败即拒。长尾SQL仍会被截止而只用语义，属于已明确标记的剩余召回覆盖风险。
6. 本轮所有测量在缺索引环境完成；索引创建代码只经过离线测试。没有清理superseded/failed点，没有改8秒预算、12/36/180名额、融合、全局模型配置或提示词。

### 6. 证据与命令

- `round2/qdrant-diagnosis-count.json`：集合配置、PG状态映射计数与失败count；`qdrant-search.json.gz`：同范围count及原始search；`qdrant-factorized.json.gz`：唯一归属核对和过滤对照；对应 `*_payload.py` 为实际执行脚本。
- `round2/gateway_live_payload.py`：实际执行的4个模块源码与20个turn_id；`gateway-20.jsonl.gz`：每题完整bundle、双路输入、trace、目标来源及HTTP记录；`gateway-20.stderr` 保留冷加载日志。未保存API key。
- `round2/fixed-lexical-metadata.json.gz`、`build_fixed_fixture.py`、压缩测试fixture：固定数据来源及旧串行36条期望生成过程。
- `round2/regressions-final.log` / `regressions.json` / `summary.json`：实际回归结果，和基线失败集合比较。
- 所有原始大文件另保留本地未压缩副本；PR提交无损gzip版本，解压内容相同。实际命令追加到 `commands.md`，只暂存 `round2/manifest.files` 指定文件。

READY FOR REVIEW
