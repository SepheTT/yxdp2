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
