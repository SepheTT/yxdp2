from pathlib import Path
import json,statistics,re,gzip,hashlib,subprocess
root=Path(__file__).resolve().parents[3];p=root/'tasks/source-qa-lexical-perf-fix-20260929';r=p/'round2'
live=[json.loads(x)for x in (r/'gateway-20.jsonl').read_text().splitlines()]
tests=json.loads((r/'regressions.json').read_text());old=json.loads((p/'regressions.json').read_text())
assert [x[0]for x in tests['failures']]==[x[0]for x in old['failures']]
assert [x[0]for x in tests['errors']]==[x[0]for x in old['errors']]
assert len(live)==20 and live[-1]['counts']=={'embedding':20,'qdrant':20}
assert all(not x.get('error') and not x['trace'].get('deadline_exceeded')for x in live)
assert all(x['hydration']=='exact'for x in live[0]['target_ranks'].values())
fixture=json.loads(gzip.decompress((root/'backend/tests/fixtures/source_qa_parallel_channels.json.gz').read_bytes()))
summary={'part1':{'embedding_calls':0,'qdrant_search_calls':2},'part2':live[-1]['counts'], 'tests':{k:tests[k]for k in ('tests_run','passed','modules')},'failed_tests_unchanged':True,'fixture_questions':len(fixture),'total_ms_median':statistics.median(x['total_ms']for x in live),'total_ms_max':max(x['total_ms']for x in live),'modes':{mode:sum(x['mode']==mode for x in live)for mode in ('hybrid','semantic_only','lexical_only')},'target_ranks':{k:{'rank':v['rank'],'hydration':v['hydration']}for k,v in live[0]['target_ranks'].items()}}
(r/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
s='''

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
'''
for x in fixture:s+=f"|{x['number']}|{len(x['lexical'])}/{len(x['semantic'])}|完全一致|\n"
s+='''
### 4. 20题完整 gateway 线上只读测量

冻结的20个问题与第一轮相同，各题按自己的冻结文档ID重新执行当前ACL/生效版本约束；没有绕过已删除文档。原题请求57份、实际允许56份（与第一轮一致）。候选36、通道180、Qdrant top-300、总预算8秒。新代码仅通过stdin加载进诊断解释器，不替换运行服务文件；PostgreSQL显式READ ONLY，Qdrant封装只允许search；每题embedding与Qdrant各一次，无生成、无reranker。

时间单位秒；字面与Qdrant重叠，不能相加。总耗时从embedding开始，含作用域解析、分词、候选整理及结构校验。`degraded=是`仅表示字面提前截止。

|题号|问题|mode|embedding|lexical|Qdrant|hydration|总耗时|degraded|
|---|---|---|---:|---:|---:|---:|---:|---|
'''
for x in live:
 t=x['trace'];q=x['question'].strip().replace('\n',' / ').replace('|','／')
 s+=f"|{x['number']}|{q}|{x['mode']}|{x['embedding_ms']/1000:.3f}|{t['lexical_ms']/1000:.3f}|{t['qdrant_ms']/1000:.3f}|{t['hydration_ms']/1000:.3f}|{x['total_ms']/1000:.3f}|{'是：字面截止' if t['retrieval_status']=='degraded' else '否'}|\n"
s+='''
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
'''
report=p/'report.md';existing=report.read_text();existing=existing.split('\n\n## 第二轮：')[0];report.write_text(existing+s)
