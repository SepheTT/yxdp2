import json, statistics, hashlib
from pathlib import Path
p=Path(__file__).resolve().parent
root=p.parents[1]
rows=[json.loads(x)for x in (p/'21-equivalence-final.jsonl').read_text().splitlines()]
semantic=[json.loads(x)for x in (p/'22-semantic-gateway.jsonl').read_text().splitlines()]
assert len(rows)==20
reg=json.loads((p/'regressions.json').read_text());base=json.loads((p/'baseline-regressions.json').read_text())
new_fail=set(a for a,_ in reg['failures']+reg['errors'])-set(a for a,_ in base['failures']+base['errors'])
q1=semantic[0];target=q1.get('target_ranks',{});counts=semantic[-1]['counts']
for value in target.values():
 if value: value['hydration']=(value.get('candidate',{}).get('structural_ref') or {}).get('structure_hydration_status')
slow=[r for r in rows if r['new']['ms']>=6000]
fail=[r for r in rows if not r['equal']]
gateway_ok=q1.get('mode')=='hybrid' and all(v and v.get('hydration')=='exact' for v in target.values()) and len(target)==2
tail_probe=json.loads((p/'20-narrow-probe.jsonl').read_text().splitlines()[0])['new']['ms']
ready=tail_probe<8000 and not fail and not new_fail and gateway_ok and not any(r['new']['ms']>=8000 for r in rows)
verdict='READY FOR REVIEW' if ready else 'NOT READY'
reasons=[]
if fail:reasons.append('候选等价性未通过')
if new_fail:reasons.append('新增回归失败')
if not gateway_ok:reasons.append('原题图文字未完成校验并保留')
if tail_probe>=8000 or any(r['new']['ms']>=8000 for r in rows):reasons.append('仍有真实问题字面 SQL 超过 8 秒')
old=[r['old']['ms']for r in rows];new=[r['new']['ms']for r in rows]
s='''# 资料问答字面检索与截止时间修复（2026-09-29）

## 结论

'''
s+=f'**{verdict}'+('：'+'；'.join(reasons) if reasons else '')+'。**\n\n'
s+=f'已实现等价 SQL 减负与嵌套截止时间修正，两项位于同一分支。20 个去重真实问题中，旧/新 SQL 前 180 条的 ID、分数、顺序 **{20-len(fail)}/20 完全一致**（直接浮点值相等，不用容差）。原题 SQL **{old[0]/1000:.3f} → {new[0]/1000:.3f} 秒**。\n\n'
s+=f'完整 gateway 走查：mode=`{q1.get("mode")}`，status=`{q1.get("trace",{}).get("retrieval_status")}`，总计 {q1.get("gateway_ms",0):.1f} ms。目标图/表排名与校验见第 5 节。\n\n'
s+=f'本次 **零生成模型、零重排序模型调用；query embedding {counts["embedding"]} 次，Qdrant 只读查询 {counts["qdrant"]} 次**。未调用 OCR，未开启思考模式；未使用禁用 provider。零线上业务数据/配置改动、零部署、零合并、零真实问答。所有线上数据库连接显式只读；代码仅装入临时诊断 Python 进程内存，未替换服务文件。数据库执行 SELECT 的临时排序文件不属于业务写入。\n\n'
s+='''## 1. 范围与改动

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

'''
s+=f'|范围|执行|通过|failure|error|跳过|\n|---|---:|---:|---:|---:|---:|\n|新增定向（大回归子集）|20|20|0|0|0|\n|全部 Source QA（大回归子集）|161|160|0|0|1|\n|本分支 {len(reg["modules"])} 模块|{reg["tests_run"]}|{reg["passed"]}|{len(reg["failures"])}|{len(reg["errors"])}|{len(reg["skipped"])}|\n|main 独立快照|{base["tests_run"]}|{base["passed"]}|{len(base["failures"])}|{len(base["errors"])}|{len(base["skipped"])}|\n\n'
s+='两边失败/错误逐个测试名比较，新增失败 **'+str(len(new_fail))+'**。既有问题：\n\n'
for name,_ in base['failures']+base['errors']:s+='- `'+name+'`\n'
s+='\n其中原有 3 项为 SQL owner 白名单与两个 agent_host_frozen_target_invalid；扩展检索回归另有旧 LinearRAG 调用次数断言和已删除函数的旧 integration 导入错误。均在 main 原样复现，未修旧测试、未新增跳过。唯一跳过为源码仓库不含私有历史证据。基线最初缺少测试所读的已提交 tasks 夹具，补入相同 main 文件后重跑，最终数字以上表为准。\n\n'
s+='''## 3. 20 题线上只读等价性与耗时

从线上 `chat_agent_turns` 近 14 天的 Source QA frozen question 选取；先包含原题，再按最近时间，按空白规范化后去重，最多 20 个。问题本身仍用保存的原文。请求范围取冻结 document IDs，再沿现有 gateway 权限/文件生命周期解析当前有效版本。原题 57 个冻结 ID 中 1 个已删除，实际为 56 份；没有越过该排除。

每个问题在同一 REPEATABLE READ READ ONLY 快照中分别执行线上旧 SQL 与内存中新 SQL。旧/新执行顺序交替；表中是实际 SELECT 的 wall time（包含 fetch），不是 EXPLAIN 时间。最终结果文件 `21-equivalence-final.jsonl` 保留 SQL、参数、180 条 ID/浮点分数与执行计划。相同旧 SQL/参数的 ANALYZE 计划复用此前本轮实测，其外层 SELECT 仍在最终对照中重新执行；复用在 JSON 内明确标记。新 SQL 每题实际执行 EXPLAIN ANALYZE/BUFFERS。

|#|真实问题|冻结/当前份数|条数（旧/新）|ID/分数/顺序|旧 ms|新 ms|
|---|---|---:|---:|---|---:|---:|
'''
for r in rows:
 q=' '.join(r['question'].split()).replace('|','\\|')
 s+=f'|{r["number"]}|{q}|{r["frozen_document_count"]}/{r["effective_document_count"]}|{len(r["old"]["rows"])}/{len(r["new"]["rows"])}|'+('完全一致'if r['equal']else'不一致')+f'|{r["old"]["ms"]:.1f}|{r["new"]["ms"]:.1f}|\n'
s+=f'\n旧/新中位数：**{statistics.median(old):.1f}/{statistics.median(new):.1f} ms**；最大值：**{max(old):.1f}/{max(new):.1f} ms**。'
s+=' **不能宣称所有问题已远低于 8 秒**。' if slow else ''
s+=f' 同一窄字段方案对降压药问题的另一只读实测为 {tail_probe:.1f} ms（20-narrow-probe.jsonl），该超预算记录同样保留，不能只选较快一次。'
s+='\n\n'
for r in slow:s+=f'- Q{r["number"]}：{r["new"]["ms"]:.1f} ms，剩余预算仅约 {max(0,8000-r["new"]["ms"]):.1f} ms，尚未计入 embedding/语义/结构校验。\n'
s+='''
### 执行计划与尝试

原始诊断重点是重复规范化/facet，本轮进一步单独测量确认 `ts_rank_cd` 也是主要成本：原题范围全量聚合该表达式约 19.66 秒，单纯 lower 文本聚合约 0.17–0.18 秒（两者工作不同，不作严格减法）。只 MATERIALIZED 仍约 11.5 秒；共享 lower 后约 10.3 秒；只在 FTS 命中时评分约 8.2 秒；这些试验均未达标，未把它们当验收通过。

保守上界剪枝与命中 OR 项评分显著减少昂贵评分次数；窄字段排序避免在窗口中搬运完整正文/hash/source_ref，最终按主键读取 180 条完整证据。长问题仍可能保留大量评分行，评分边界较松时收益有限。曾试过先给 180 个 seed 精确评分来提高 cutoff，没有稳定收益，最终代码未采用。未采用前缀包含关系简化，也没有换评分公式。

'''
def walk(obj):
 if isinstance(obj,dict):
  yield obj
  for v in obj.values():yield from walk(v)
 elif isinstance(obj,list):
  for v in obj:yield from walk(v)
for r in [rows[0],max(rows,key=lambda r:r['new']['ms'])]:
 nodes=list(walk(r['new']['plans']))
 ctes=[x for x in nodes if x.get('Subplan Name') in ['CTE scored','CTE bounds','CTE evaluated']]
 s+=f'- Q{r["number"]} 新计划：'+ '；'.join(f'{x["Subplan Name"]}={x.get("Actual Rows")} 行 / {x.get("Actual Total Time")} ms' for x in ctes)+'。\n'
s+='\n## 4. 正常 top-300 Qdrant 测量\n\n与上次全量近 3 万条排名查询不同，本次保持生产 payload `limit=300`，上层取 180；保留 exact 版本和排除规则。每题一个新 embedding、一个 Qdrant search HTTP attempt，诊断 wrapper 禁止重试及 collection ensure。Q1 在 8 秒总预算内直接走 gateway；其余仅独立语义测速，调用级 deadline=60 秒，未改配置或产品预算。没有 reranker。\n\n|#|embedding ms|Qdrant wall ms|HTTP|语义结果|\n|---|---:|---:|---:|---|\n'
for item in semantic:
 req=(item.get('qdrant_requests')or [{}])[-1]
 s+=f'|{item["number"]}|{item.get("embedding_ms",0):.1f}|{req.get("ms",0):.1f}|{req.get("http_status","—")}|{item.get("semantic_count",item.get("mode",item.get("error","—")))}|\n'
s+='\n## 5. 原题完整 gateway（不生成答案）\n\n'
s+=f'- 原会话 `{rows[0]["session_id"]}` 的问题和冻结文档 ID；新代码仅在诊断进程内存运行。query embedding 实际 {q1.get("embedding_ms",0):.1f} ms 包含在 8 秒预算内；外层 SQL 代理为 180 秒，gateway 使用较早的内层截止点。\n'
s+=f'- `retrieval_mode={q1.get("mode")}`；trace：`{json.dumps(q1.get("trace",{}),ensure_ascii=False)}`。\n'
s+='\n|目标|最终 gateway 排名（本次35条）|结构校验|按 gateway 顺序前12|\n|---|---:|---|---|\n'
for k,v in target.items():s+=f'|`{k}`|{v["rank"] if v else "缺失"}|{v.get("hydration") if v else "未完成"}|'+('是'if v and v['rank']<=12 else '否')+'|\n'
s+='\n“前12”仅说明未 rerank 的 gateway 顺序。真实最终12要经过现有选择/重排序，本次禁止调用重排序模型，未冒充已验证最终交付或回答质量。完整候选、来源身份、hash、exact 状态与 receipt 存于 `22-semantic-gateway.jsonl`；exact 从 candidate.structural_ref.structure_hydration_status 读取。原采集脚本 target_ranks.hydration 误读顶层，原始结果保留，报告使用嵌套的实际字段。\n\n本次 provider 返回36条，最终保留35条。仅凭条数不能推定图的中间排名；本次未保存 provider 原始36条名单，图只能报告最终未保留。进程日志记录冷启动 jieba 0.843秒，计入本次耗时；不冒充已有线上 worker 的历史耗时，也不扣除它来宣称验收通过。\n\n'
s+='''## 6. 未完成与风险

- 尚有长问题的尾部耗时风险；保守剪枝在大量行具有相似分数上界时不能消除全部全文评分。不能仅因原题 SQL 变快就宣称系统性降级已完全关闭。
- MATERIALIZED 有临时存储成本，窄字段已减少负担，但本轮仅测单请求只读样本，没有并发容量验收。不新增服务、不改 work_mem/索引，不把延长 8 秒当修复。
- 线上诊断是临时进程内存代码执行，未部署；实测只证明当前范围和快照。未跑真实问答，未验证生成答案。
- PR 供评审；本次未合并、未部署。未达标时保持草稿，不自动扩大名额、预算、模型、提示词或核验轮次。

'''
s+=verdict+('（'+'；'.join(reasons)+'）'if reasons else '（20 题等价、无新增回归失败，原题 hybrid/结构校验通过；尾部风险如上）')+'\n'
(p/'report.md').write_text(s)
print(verdict, reasons)
