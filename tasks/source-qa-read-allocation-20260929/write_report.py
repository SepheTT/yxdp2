import hashlib
import json
import statistics
import subprocess
from collections import Counter
from pathlib import Path
p=Path(__file__).parent
load=lambda name:json.loads((p/name).read_text())
lines=lambda name:[json.loads(s) for s in (p/name).read_text().splitlines()]
lookups=[r for r in lines('live-results.jsonl') if r['type']=='lookup']
rows={r['number']:r for r in lines('remaining-results.jsonl') if r['type']=='initial'}
extras={(r['number'],r['variant']):r for r in lines('unattempted-results.jsonl') if r['type']=='unattempted_read_arm'}
paired=[r for r in rows.values() if 'old' in r and 'new' in r]
base=load('baseline-tests.json');final=load('final-tests.json');history=load('history-bytes.json')
common=set(base['tests'])&set(final['tests'])
diff={k:[base['tests'][k],final['tests'][k]] for k in common if base['tests'][k]!=final['tests'][k]}
assert not diff
assert not set(base['tests'])-set(final['tests'])
added={k:v for k,v in final['tests'].items() if k not in base['tests']}
assert set(added.values())=={'passed'}
comparison={'common':len(common),'changed':diff,'missing':[], 'added':added,
    'baseline_counts':dict(Counter(base['tests'].values())), 'final_counts':dict(Counter(final['tests'].values()))}
(p/'test-comparison.json').write_text(json.dumps(comparison,ensure_ascii=False,indent=2))
med=lambda values:statistics.median(list(values))
oldmed=med(r['old']['total_seconds'] for r in paired);newmed=med(r['new']['total_seconds']for r in paired)
read_events=[e for r in paired for e in r['new']['read_events']]
summary={'paired_questions':len(paired),'old_median_total_seconds':oldmed,'new_median_total_seconds':newmed,
    'median_total_delta_seconds':newmed-oldmed,'median_paired_delta_seconds':med(r['new']['total_seconds']-r['old']['total_seconds'] for r in paired),
    'new_max_input_bytes':max(r['new']['input_bytes']for r in paired),
    'db_per_read_median_ms':med(e['db_ms']for e in read_events),
    'db_per_read_max_ms':max(e['db_ms']for e in read_events),
    'db_per_read_sql_count_median':med(e['sql_count']for e in read_events),
    'read_per_action_median_ms':med(e['elapsed_ms']for e in read_events),
    'read_per_action_max_ms':max(e['elapsed_ms']for e in read_events),
    'new_failed_questions':[16,17,19,20],'old_failed_questions':[16,17],
    'initial_missing_question':1,'embedding_actual':23,'reranker_actual_lower':19,'reranker_actual_upper':20,
    'outbound_repeat_blocked_before_send':1,'generation_actual':0}
(p/'measurement-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
# Preserve the already-committed preregistration, including the unchanged thresholds.
(p/'preregistered-report.md').write_text(subprocess.check_output(['git','show','b1ee395ad:tasks/source-qa-read-allocation-20260929/report.md'],text=True))
text='''# 资料问答：让更多相关证据真正交给模型

**结论：三件代码改动已完成，离线共同测试无新增失败；L1、L2、L3均读到并交付图1，原有16条来源（含表15）不变。但本轮 NOT READY：20题验收不完整，且扩大读取后暴露历史冻结版本不匹配，不能判为无错误通过。未推送、开PR、合并或部署；未生成答案、未写线上数据。**

首轮输入精简的80请求离线统计：最大值88,918→47,580字节，中位数15,559→11,413字节。完整成功配对的15题，检索加读取中位数 %.3f→%.3f秒（%+.3f秒），这不是完整20题的门槛结论。

## 预设条件与范围

以下条件已在测量前写入本report，提交 `ee1b5d9ff` / `b1ee395ad` 可核对，原版另存 `preregistered-report.md`；没有事后修改阈值：

1. L1、L2至少一条交付图1，且表15及原有来源不丢失。
2. 同一20题无首轮输入超过96,000字节，无新策略错误。
3. 首轮检索加读取耗时中位数增加不超过1秒；超出如实报告原因，不放宽。
4. Source QA全部测试及相关回归与3e6a8d126逐名比较，无新增失败；旧冻结输入及hash不变。

固定12/36/180、8秒检索预算、24,000原文字节、96,000输入字节。业务生成/思考调用为0；未使用禁用模型/provider，未改全局配置，未新增服务。测试用指定主仓库venv和工作目录PYTHONPATH，先import backend.tests；不读、不链接.env。线上进程仅使用容器既有环境，关闭.env加载。

## 根因与代码位置

- 基线 `source_qa_retrieval_policy.py:142 admit_objects(limit=5)`：最终12名之后再次压成5个对象，L1图1第9被排除。
- 基线 `source_qa_service.py:324` 起按文档首个准入对象排列，`:342`逐文档读取；剩余一次动作被其他文档花掉，L2图1虽已准入仍未读。
- 基线 `source_qa_service.py:448 model_sources` → `agent_controlled_excerpt_tool_service._public_units` → `document_source_limited_explanation_service.py:172 model_evidence_unit_view`：完整审计身份和重复识别规则进入每条模型来源。当前入口为 `source_qa_service.py:520` 与 `:574 generation_messages`。
- 基线 `source_qa_service.py:514 admit_supplement`：while仅在存在新来源时计量；零新增时，本次reading_scope和反馈仍可能导致下一轮超限。

## 三件改动

### 1. 精简模型来源（ee1b5d9ff）

新冻结 `model_view_policy=source-qa-model-view/v1`（`source_qa_contract.py:91`）；新Source QA投影在 `source_qa_model_view.py:9,19,35`。共用 `model_evidence_unit_view` 不改，其他运行时不改。

recognition_policy原文已在system时仅保留system，否则移到payload顶层。移除parse/projection/table/row/cell等独立身份字段、hash及只用于审计的版本包；保留unit_ref、S编号、文档标题、页码、locator、完整原文、表格标题/表头/单元格/条件/表注/关系语义，以及human_review、识别状态和限制。locator按要求保留，可能仍含定位ID。空单元格保留数量及表格显示值，不以内部ID占用输入。reading_scope也仅在模型视图中去除内部身份。审计sources、reads及签发/校验身份完整保留。

### 2. 按相关度读取（b1ee395ad）

新冻结 `read_allocation_policy=source-qa-read-allocation/v1`（`source_qa_contract.py:92`）。`source_qa_service.py:254 read_ranked_candidates`只处理最终12名候选，完整重排按分数稳定排序，降级保留最终选择顺序，跨文档读取；同表不同已选行不再因对象去重丢失。

`source_qa_service.py:217 retrieve`保留24,000总原文字节、截止时间和首轮4,096字节补查预留，取消把“3动作/额外保留1动作”当稀缺资源。动作仍逐次计数，循环最多处理本轮12个已选anchor；不新增12名之外的检索候选。关闭该路径的可选全文、邻接、同级、自动整表扩读，避免它们先花掉已选候选预算。规范阅读组/同节点窗口的必要完整性处理仍由原阅读器负责；每次身份重读、结构校验、S签发与提交前重读均保留。

每条读后在临时来源映射中计量完整下一轮消息（包含旧来源、历史、reading_scope和补查反馈）；整条放不下则不签发，继续尝试后续较小条目。实际读取的动作/字节仍计费，不撤销成本，不截断原文、不删除旧来源。

### 3. 零新增容量兜底（本报告所在第三次提交）

新冻结 `source-qa-supplement-input-capacity/v2`，v1和无字段的旧请求行为保留。`source_qa_service.py:591 admit_supplement`在零新增时也复核；若超限，给本次trace标记 `model_reading_scope_omitted`，仅省略这条模型scope投影，完整读取记录照常持久化。

若仅新增反馈就超出最后容量，则将该反馈保留到trace审计，在模型输入中省略冗余反馈；`can_lookup=false`及既有system继续约束补查结束。来源、引用、规则均不删除。再次计量仍不适配则保持原容量错误，不发送超限消息。

## 输入字节的真实历史离线重算

输入文件：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/source-qa-lookup-diagnosis-20260929/live-history.json`，SHA-256 `99dc07e7163281e57f816a1f791fa5c661e9e107cbd2f3991883b6b24f0ee2d2`。94请求中80条存在首轮messages，其余14条不虚构输入。

|指标|样本数|精简前中位数|精简后中位数|精简前最大值|精简后最大值|
|---|---:|---:|---:|---:|---:|
|首轮完整messages字节|80|15,559|11,413|88,918|47,580|
|每请求平均每来源JSON字节|80|1,369.250|971.469|4,645.125|2,273.438|

逐请求数值保存在 `history-bytes.json`；计算方法为现有 `json.dumps(..., ensure_ascii=False).encode()`，单条来源平均不包含顶层共享规则，完整messages包含共享规则。`replay_history.py`不调用任何模型。

80条旧冻结请求分别由当前代码与git中3e6a8d126源码重建，完整messages字节逐项相同，同时核对持久化payload语义值一致。JSONB会重新排序嵌套字典，因此不把重建字典顺序与原始messages字符串顺序混为一谈；这里的逐字节保证是相同冻结输入在基线和当前代码之间的比较。原有私有fixture测试仍跳过；另有不依赖私有文件的旧格式单测。

## 离线测试与基线逐名对比

命令：`PYTHONPATH=<本工作目录>/backend:<本工作目录> /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/source-qa-read-allocation-20260929/run_tests.py <结果JSON>`。runner先import backend.tests；基线在修改生产代码前、HEAD=3e6a8d126时运行。测试清单保存在JSON，不只比较总数。

'''%(oldmed,newmed,newmed-oldmed)
text+='|范围|3e6a8d126|最终代码|\n|---|---|---|\n'
for name,selector in [('Source QA单元',lambda k:'.unit.test_source_qa' in k),('Source QA集成',lambda k:'.integration.test_source_qa' in k),('6个相关回归模块',lambda k:'test_source_qa' not in k)]:
 vals=[]
 for data in (base,final):
  counts=Counter(v.split(':')[0] for k,v in data['tests'].items() if selector(k))
  vals.append('/'.join(f'{counts.get(k,0)}{v}' for k,v in [('passed','通过'),('failed','失败'),('error','错误'),('skipped','跳过')]))
 text+=f'|{name}|{vals[0]}|{vals[1]}|\n'
text+=f'''
共同{len(common)}项状态逐名一致；新增{len(added)}项全部通过，无缺失、无新增失败（`test-comparison.json`）。原有失败：静态SQL owner白名单缺`discover_canonical_documents_literal`和`read_bound_parent_siblings`。原有错误：limited-explanation回归导入脚本时缺`default_agent_controlled_excerpt_e_probe`顶层模块。没有把它们修入本任务。原有跳过：私有历史fixture缺失。

新测试覆盖规则仅出现一次、语义/原文保留、旧格式字节、12候选跨文档顺序、超过3动作、4096预留、输入容量、身份异常拒绝、零新增scope/反馈边界及worker继续完成。历史动作/扩读测试显式固定旧策略字段，原断言保持。`git diff --check`通过。

## L1/L2/L3线上只读结果

Q1会话`86221da5-fd9e-4d6a-92d1-30d8a7b9db0f`。独立复制相同原有16来源，初始2动作、5,735字节，恢复原剩余163.900秒；不重新检索原题。冻结对象与原快照逐项一致。只在诊断副本启用新冻结策略，重算副本hash，不修改持久化请求或旧S编号。

|补查（逐字）|图1读取/模型视图交付|新来源数|原S1–S16|下一轮输入字节|累计原文字节|本次读取动作|全流程秒|
|---|---|---:|---|---:|---:|---:|---:|
'''
for r in lookups:
 target=next(k for k,u in r['new_sources'].items() if u['chunk_id']=='kbc_9ca5ce76cb57679ae835842d38e92a6e16734ee6')
 text+=f"|{r['id']}：{r['query']}|是，{target}|{r['delivered']}|16/16原样保留|{r['input_bytes']:,}|{r['budget']['consumed_bytes']:,}|{r['budget']['action_count']-2}|{r['elapsed_seconds']:.3f}|\n"
text+='''
图1和所有新来源都经过最终身份重读校验，出现在实际构造的模型sources中；没有向生成模型发送messages。表15原S1原文与身份未改变。新来源清单见下表（完整身份与原文保存在live-results.jsonl）：

|补查/编号|文档|PDF页|类型|chunk_id|
|---|---|---:|---|---|
'''
for r in lookups:
 for sid,u in r['new_sources'].items():text+=f"|{r['id']} {sid}|{u.get('doc_title','')}|{u['page_no']}|{u['source_type']}|`{u['chunk_id']}`|\n"
text+='''
## 20题新旧对比与测量中断

问题/turn_id与既有20题表完全相同。为控制每题最多一次embedding及一次重排，新旧策略共享同次检索的最终候选与receipt；保持各题历史冻结文档/parse/projection范围，策略基线为3e6a8d126。比较组交替先后读取。计时为同一次embedding+检索/重排耗时，加各自读取/准入耗时；末尾提交前身份重读另执行，但不计入“检索加读取”。没有把两组重复计为两次检索。

**诊断脚本错误：**第1题检索完成后，基线读取分支又进入前置embedding；重复出站在发送前被限额保护拦截。该题排序和计数未及时持久化，不能补造对照。保留原脚本、stderr和唯一启动标记，没有重跑第1题。修正缓存位置后，仅运行未开始的第2–20题；中途异常阻断另一比较组的第16旧、第17新、第20旧，最后仅用已保存排序补做此前未执行的读取组，所有模型/向量HTTP均硬禁止。这不是重新检索或重排。

表中“拒绝”指 `query_receipt_coverage_invalid`，不会交付部分来源作为成功答案。`—`为未取得该项，绝非零耗时。第20旧读取组成功，但没有单独保存“读取、不含末尾重读”的秒数，故该列不填。

|题号/真实问题|来源数旧→新|输入字节旧→新|读取动作旧→新|共同检索秒|读取秒旧→新|检索+读取秒旧→新|结果|
|---|---:|---:|---:|---:|---:|---:|---|
'''
hist={r['turn_id']:r['frozen']for r in json.loads(Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/tasks/source-qa-lookup-diagnosis-20260929/live-history.json').read_text())['rows']}
ids=load('live-started.json')['turn_ids']
def arm(i,v):
 r=rows.get(i,{})
 if v in r:return r[v]
 if (i,v) in extras:
  e=extras[i,v]
  if 'error' not in e:return {**e,'read_actions':e['budget']['action_count']}
  return {'error':e['error']}
 if i in (16,17,19,20):return {'error':'query_receipt_coverage_invalid'}
 return {}
def field(a,key,dec=False):
 if a.get('error'):return '拒绝'
 x=a.get(key)
 return '—' if x is None else (f'{x:.3f}' if dec else str(x))
for i,tid in enumerate(ids,1):
 r=rows.get(i,{});a=arm(i,'old');b=arm(i,'new')
 q=hist[tid]['question'].replace('\n',' ').replace('|','\\|')
 pairs=[field(a,k,dec)+' → '+field(b,k,dec) for k,dec in [('source_count',False),('input_bytes',False),('read_actions',False),('read_seconds',True),('total_seconds',True)]]
 retrieval=f"{r['retrieval_seconds']:.3f}" if 'retrieval_seconds'in r else '—'
 status='脚本中断，未保存' if i==1 else '身份拒绝' if i in(16,17,19,20) else '两组完成'
 text+=f'|{i}. {q}|{pairs[0]}|{pairs[1]}|{pairs[2]}|{retrieval}|{pairs[3]}|{pairs[4]}|{status}|\n'
text+=f'''
15个完整配对样本：总耗时中位数{oldmed:.3f}→{newmed:.3f}秒，差值{newmed-oldmed:+.3f}秒；逐题差值中位数{summary['median_paired_delta_seconds']:+.3f}秒。来源总数中位数12→12；部分题减少可选扩读而增加选中候选的覆盖，不声称每题总来源数增加。成功新策略输入最大{summary['new_max_input_bytes']:,}字节。

**耗时分解：**15题新策略共180次读取动作，单动作SQL执行耗时中位数{summary['db_per_read_median_ms']:.3f}ms、最大{summary['db_per_read_max_ms']:.3f}ms，SQL条数中位数{summary['db_per_read_sql_count_median']:.0f}；含身份/结构材料化的单动作墙钟中位数{summary['read_per_action_median_ms']:.3f}ms、最大{summary['read_per_action_max_ms']:.3f}ms。SQL计时含deadline/savepoint开销，不是纯服务端执行时间，也不把Python结构装载算成数据库耗时。第2题新读取2.726秒、旧1.250秒，增加1.476秒；该题SQL合计仅0.156秒，主要新增开销在结构材料化及模型投影/容量计量等非SQL路径。单题不是中位数门槛，但如实保留长尾。

### 版本拒绝的实证

第16/17/19/20题的当前候选包含《胆道外科抗菌药物规范化应用专家共识(2019版)》；历史冻结为`prun_192b26a7599f4dd20caf6613defc7dcc / drp_de22ac2c64748e684d128c884b5bfc1d`，当前gateway返回`prun_25bc612edeb0f15c83809c229002380b / drp_88053efa2bb9cca7d161b02d38887ee0`。`document_source_reading_service.py:355–366`的exact scope比较按原规则拒绝。

第16/17题新旧均拒绝；第19/20题旧策略没有走到不匹配来源，新策略覆盖更后面的候选而拒绝。未更换冻结版本、未忽略校验异常、未把不匹配来源交给模型。这个历史范围回放不能等同于使用当前文档指针重新受理的真实新请求；后者本轮未测。匹配证据由保存的19次检索候选与live-history中的冻结scope离线对照取得，无额外模型调用。

## 预设条件逐项判定

|条件|判定|依据|
|---|---|---|
|L1/L2至少一条交付图1且表15/旧来源不丢|通过|L1、L2均通过，L3也通过，三次16/16原样保留|
|20题无首轮输入超限且无新策略错误|未通过|第1题缺失；新策略4题因冻结版本不匹配拒绝，其余15题成功输入均在上限内|
|20题检索加读取中位数增加≤1秒|未完成|仅15完整配对，增加{newmed-oldmed:.3f}秒；不能用成功子集代替完整20题|
|离线共同测试无新增失败、旧冻结不变|通过|{len(common)}共同状态一致，新增{len(added)}项通过；80历史请求基线/当前字节相同|

## 实际调用次数与证据边界

|操作|实际次数 / 上限|
|---|---|
|三条补查embedding|3 / 3|
|三条补查重排|3 / 3|
|20题embedding|20 / 20（第1题1次，后19题19次）|
|20题重排|16–17 / 20（后19题逐次落盘为16次；第1题进程中断前可能0或1次，未保存计数，不能冒称精确值）|
|合计embedding|23 / 23|
|合计重排|19–20 / 23|
|被发送前阻止的重复embedding|1，不计实际调用；没有实际超额|
|未执行比较组的读取补全|3组；0 embedding、0重排、0向量调用|
|生成模型、真实问答、线上数据/审计写入|0|

新代码只通过stdin装入诊断进程内存；数据库所有连接设`default_transaction_read_only=on`并逐事务检查READ ONLY，Qdrant仅搜索。部署共享检索/阅读模块hash与3e6a8d126一致（runtime-file-hashes.json）；线上Source QA service/contract仍为原部署文件，本地新源码只存在诊断内存。无部署、重启、模型配置变更或索引写入。

## 文件、提交与未验证事项

- 输入精简：`replay_history.py`、`history-bytes.json`；逐名测试：`baseline-tests.json`、`final-tests.json`、`test-comparison.json`及日志。
- 首次测量：`live_measure_initial.py`、`launch_live_initial.py`、`live-started.json`、`live-results.jsonl/.stderr`；保留中断证据。
- 仅余下19题：`live_measure.py`、`launch_live.py`、`remaining-started.json`、`remaining-results.jsonl/.stderr`；单次出站前计数逐行落盘。
- 未执行读取组：`read_unattempted.py`、`launch_unattempted.py`、`unattempted-results.jsonl/.stderr`，全部模型HTTP禁止。
- 汇总：`write_report.py`、`measurement-summary.json`、`runtime-file-hashes.json`、预设报告。两个launcher的本地exclusive启动标记避免误重跑。
- 三次本地提交：第1件`ee1b5d9ff`，第2件`b1ee395ad`，第3件为本报告所在提交。每次只stage本任务文件，未推送。

**Now：**保留三件改动与失败测量证据，交审查；不把未完成门槛写成通过。**Later：**需要另行安排有效冻结范围的完整验收，并修正测量持久化，才可重新判定20题；本轮不增加调用或补跑。**Not needed：**本轮无需服务、全局模型/预算扩大、发布或版本迁移。

特别说明：**模型输入格式变化后答案质量需要真实问答验收，本轮未做。** 来源交付不证明模型正确理解表格、完整回答或正确引用。离线mock测试、线上只读读取、实际生成答案分别证明不同事实。指定页读取仍保留既有专用路径，本轮未测；不把最终候选分配的结果外推到该路径。还有原有两项回归问题；无并发负载/统计稳定性测试，15题耗时子集有选择偏差。

NOT READY（20题第1题测量缺失；新策略4题触发历史冻结版本不匹配；完整20题无错误及耗时门槛未验收）
'''
(p/'report.md').write_text(text)
print(json.dumps(summary,ensure_ascii=False,indent=2))
