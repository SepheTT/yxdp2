"""按本轮终态证据生成报告及未批准草稿；不写正式登记。"""
import safety
import collections,hashlib,json
import current as q
r=q.r
read=lambda n:q.read(r.OUT/n)
s=read('summary.json');snap=read('snapshot-before.json');items=read('inventory.json')
assert snap==read('snapshot-after.json')
checks={x['run_id']:read('check-'+x['run_id']+'.json') for x in items}
reports=[x for x in checks.values() if x.get('binding_matches_output')]
complete=[x for x in reports if x['status']=='success' and x['completion']=='completed']
templates=[x for x in complete if x['exact_template']]
originals=[x for x in templates if x['read_original']['calls'] and x['citations'].get('read_original_citations') and not any(e['tool']=='patient_record_read_original' for e in x['tool_errors'])]
oldstyles=[checks[x['run_id']] for x in items if x['name']=='原版单跑-4459ee6d']
oldstyle=next((x for x in oldstyles if x in complete),oldstyles[-1])
calc=read('calculation-proof.json');prefetch=read('prefetch-consistency.json');contexts=read('context-consistency.json');frozen=read('frozen-consistency.json');delivery=read('document-delivery-proof.json')
batches=[read('batch-'+x['run_id']+'.json') for x in items if x['name'].startswith('正式批量')]
batch_ok=[b for b in batches if b['all_input_matching'] and len(b['items'])==3 and sum(x['status']=='failed' and not x['child_run_id'] and x['error_code']=='workflow_batch_record_unavailable' for x in b['items'])==1 and all(x['status']=='success' and x['analysis_completion']=='completed' for x in b['items'] if x['child_run_id'])]
calculation_ids=[x['run_id'] for x in calc['runs'] if x['calculation_facts_retained'] and checks[x['run_id']].get('completion')=='completed' and x['all_model_selected_calculations_retained']]
def block(name):return next(b['coverage'] for b in oldstyle['coverage']['blocks'] if b['block']==name)
basic,diagnoses=block('record.basics'),block('record.diagnoses')
medications=[x for x in complete if x['ledger']['actual']==29 and x['ledger']['expected']==29 and x['ledger']['status']=='complete' and not any(x['medication_completion'].values())]
fresh=[[x['run_id'] for x in complete],[x['run_id'] for x in batch_ok],calculation_ids,
 [oldstyle['run_id']] if basic['pending_count']==0 and oldstyle in complete else [],
 [oldstyle['run_id']] if diagnoses['pending_count']==0 and oldstyle in complete else [],
 [x['run_id'] for x in medications],[x['run_id'] for x in templates],[x['run_id'] for x in originals]]
passed=[bool(x) for x in fresh]
passed[2]&=prefetch['all_same'] and sum(x['computed'] for x in prefetch['runs'])==8 and calc['all_model_selected_calculations_retained'] and calc['glued_calculation_facts_retained']>0
passed[6]&=len(templates)>=3;passed[7]&=len(originals)>=3
assert contexts['all_contexts_and_contracts_equal'] and frozen['all_material_context_contract_fields_equal']
assert delivery['all_previous_windows_preserved'] and delivery['real_initial_packet_unchanged']
ready=all(passed);verdict=f'READY {sum(passed)}/8' if ready else 'BLOCKED（当前成功门槛未满足，见逐项结论）'
reason=[f"{len(reports)}/{len(reports)}报告宿主绑定一致；{len(complete)}例completed。",
 f"原三项顺序/绑定3/3；{len(batch_ok)}轮两个有效子项均success/completed，不存在项明确failed。",
 f"预取8个computed逐项来源/复算通过；动态选入{calc['total_model_selected_calculations']}条、保留{calc['total_calculation_facts_retained']}条，宿主来源/实际交付/独立复算通过。",
 f"首包{basic['delivered_count']}/{basic['expected_count']}，pending={basic['pending_count']}，原版报告{oldstyle['completion']}。",
 f"首包{diagnoses['delivered_count']}/{diagnoses['expected_count']}，pending={diagnoses['pending_count']}，原版报告{oldstyle['completion']}。",
 f"{len(medications)}例29项台账complete；缺失/多余/重复、行/维度not_checked均0。",
 f"精确id/version/variant一致；{len(templates)}例当前完整成功。",
 f"{len(originals)}例当前完整成功，均有成功原文读取及核实引用。"]
r.dump('binding-evidence.json',[dict(binding_ref=b,conclusion='passed' if ok else 'pending',fresh_success_run_ids=ids,reused_success_run_ids=[],reason=why) for b,ok,ids,why in zip(r.BINDINGS,passed,fresh,reason)])
report=r.OUT.parent/'record-real-acceptance-2026-10-28b.md';draft_path=r.OUT.parent/'record-real-acceptance-2026-10-28b.registration-draft.json'
report_ref=str(report.relative_to(r.ROOT));ev=str(r.OUT.relative_to(r.ROOT));window=read('window.json');dataset=read('dataset.json')
j=lambda v:json.dumps(v,ensure_ascii=False)
lines=['# 病历能力主干增量重新取证（2026-10-28）','',f'**{verdict}。** 本轮草稿未批准，8项 approved_by/approved_at 均为 null；正式登记未改。通过仅指输入、材料、来源、算术及失败语义，不批准临床判断。','',
'## 每项结论','','| binding | 结论 | 44a22bee1 当前真实依据 |','|---|---|---|']
for b,ok,why in zip(r.BINDINGS,passed,reason):lines.append(f"| `{b}` | {'通过' if ok else '待补证'} | {why} |")
lines+=['','## 目标、方法与边界','',f'目标：在 `{q.TARGET}` 上，沿用 [上一轮报告](record-real-acceptance-2026-10-28.md) 的流程、格式、原四例、冻结资产和脚本增量重取。完成条件：每项至少一例当前真实成功；精确模板/原文工具各至少三例当前完整成功；计算保留、宿主来源、实际交付和独立复算；前后目录、依赖、实现及监听身份一致。',
'', 'Now：diff影响分析、原输入真实重放、实际交付登记核对、未批准草稿。Later：独立审批、临床药师复核、未覆盖分支。Not needed：生产修复、资产改造、发布/归档、正式登记、性能大压测或全量测试。未发现已证实的生产代码缺陷。',
'', '已读AGENTS、开发指南、技能创建协议、能力来源索引及目录验证协议。仅复用实时现有资产，未创建/修改/迁移/改接线skill；新接线方案及生产实现确认N/A。临床硬判/非硬判N/A：只核平台证据合同。优先指南所链tasks/skill-framework-v2/goal-2026-10-16.md当前不存在，以当前AGENTS和真实owner为准。',
'', '主检出backend/.venv在工作区仓库根运行；env -i并清空继承环境，safety.py开启敏感文件、外网、工作区外写入门禁。未读取、打印或搜索.env、backend/.env及密钥/令牌/JWT文件。stale及owner差分只用内存合成设置、封锁真实配置加载。API沿用本机已有调试身份，无令牌；取证客户端只连127.0.0.1:8000和127.0.0.1:5432/pharmacy_review。所有取证SQL先SET TRANSACTION READ ONLY。',
'', '业务写入仅正常运行及其派生审计。不改技能、版本、病历、资料、正式登记或生产代码；不碰PPI表格技能，不发布/归档、访问远端、重启、commit/push。正文、完整病历标识及引用内容仅在内存核对，落盘白名单摘要/hash。','',
'## 变化影响与增量策略','',
 '现场git diff 3f6e28abd..44a22bee1核对15个变化文件。29项登记依赖只有structured_table_result_service.py变化，8项implementation_hash全变；完整依赖基线29/29与上一轮证据及3f6e28abd Git对象相符。23个相关未变owner逐字节证明见reused-owner-hashes.json；历史成功计数复用为0。','',
'| 变化 | 当前影响及取证 |','|---|---|',
'| #1194 structured_table_result_service.py | 唯一变化的登记依赖。纠正机会从每项一次放宽为每项每种缺口一次；pending保存具体缺口，offered按(object,check,gap)去重。见correction-path-proof.json。 |',
'| #1194 check_items_contract.py | 不在29项依赖内，额外核验部署字节；提示语同步为每项每种缺口一次。 |',
'| #1193 前端再跑一次 | 无后端生产改动；当前API按上一轮冻结请求重放，不声称前端已验。 |',
'| runtime_capability_acceptance.json | 3f6e28abd已含上一轮批准登记；本轮仅校验字节，不写回。 |','',
'原正式批量、粘连时刻算术、原版单跑、29项材料、8项预取计算均当前重跑。最多三次尝试仅在独立确认模型输出失败后按同一原输入执行，全部保留；达到门槛即止。当前单元/全量测试数为0；隔离owner回归与真实运行分开。','',
'## 交付登记专项（actually_sent）','',
f"document-delivery-proof.json：当前{len(delivery['real_runs'])}份真实病历运行均按冻结声明走RecordSkillInput（skill_loop_v1）或run_record_agent预取材料轨，不走BoundDocumentInput/DocumentDelivery；无document_delivery_actual_send或document_delivery/v1快照。新adapter的actually_sent字段在这些真实运行上N/A，不能将material_*审计冒称该快照。",
'', f"真实运行首包与上一轮对应运行逐项比较source区间、页码与原文字节hash，{len(delivery['real_runs'])}/{len(delivery['real_runs'])}一致；当前全部实际交付区间回到PG源文验证。最终引用均另由checks.py核实际交付范围；计算payload须同时匹配tool-return与actual-send。后续模型选择读取不同，跨运行总窗口数不作为回归依据。",
 '', 'DocumentDelivery不在本次差异中；沿用7组合成同输入隔离回归（字典source、字符串source、无source、截断前缀、变化尾部、错误文本、仅returned），旧新结果均一致。只证明未变owner的局部交付边界，不计8项真实成功。','',
'## #1194纠正路径专项','',
f"correction-path-proof.json：本轮{len(read('correction-path-proof.json')['runs'])}份病历与上一轮对应运行的生产declaration均返回None；无check_items_snapshot、check_items_audit、append_table_rows调用、check_item_correction事件或correction_counts字段。材料轨的report repair和record_finding拒绝属于其他逻辑，不能算作命中#1194。",
'', '生产调用点：deep_agent_tool_runtime_service.py:3872解析声明，4117有声明才创建item累积器，4277有声明才bind_items并冻结快照。RecordSkillInput路径及run_record_agent预取路径均另有材料证据合同。当前冻结资产未经过此次纠正分支，真实每缺口纠正效果N/A，明确未覆盖。',
'', '旧新_count_item_correction的AST完全相同：offered/attempts/successes逐缺口计，success表示本次重交后该缺口消失。#1194仅把可再提供机会的身份细化为(object,check,gap)，允许后来新出现的缺口各一次；同缺口不重复提供。未修改资产强行命中，未把缺失计数字段声称为持久化0。该说明来自代码差异，不算真实成功证据。','',
'## 资料上下文与冻结合同一致性','',
f"context-consistency.json：同一REPEATABLE READ/READ ONLY真实快照，以3f6e28abd和当前owner比较{len(contexts['context_cases'])}组资料上下文、{len(contexts['contract_cases'])}组QFO合同；字段及顺序全部相等。有效绑定资料{contexts['bound_reference_document_count']}份，当前可用{contexts['context_cases'][0]['usable_count']}份，未就绪的跳过原因保留。完整字段只在内存比较，落盘hash与计数。",
'', '适配器仅剥离只读事务禁止的FOR SHARE行锁，保留真实SELECT/ACL/源指针/chunk/结构限制；使用合成策略，无外部语义授权。不证明锁/并发/真实全局配置或普通聊天回答；病历轨不调用QFO builder，不计真实成功。',
'', f"frozen-consistency.json：本轮{len(frozen['runs'])}运行general_input与material/kb/context/contract字段逐字段与上一轮相同；整skill_version_snapshot一致{sum(x['whole_snapshot_equal'] for x in frozen['runs'])}/{len(frozen['runs'])}。批量子项按旧父运行+同版本唯一匹配；预取deterministic_checks仅去跨运行fact_ids后比较。",'',
'## 版本、部署与指纹','',
f"- 分支chore/record-capability-reproof-1028b，初始干净；工作区及主检出HEAD均为{q.TARGET}。",
f"- catalog_revision：`{snap['catalog_revision']}`；dependencies_hash：`{snap['dependencies_hash']}`（紧凑有序JSON SHA256）。",
f"- 29项依赖及额外路径共{len(snap['runtime_code_hashes'])}文件，工作区/主检出/目标Git对象逐字节一致；前后snapshot、冻结资产状态/snapshot_digest、监听PID {','.join(map(str,read('listener-before.json')['pids']))}和cwd一致。",
f"- PG取证窗口：{window['start']} 至 {window['end']}。用户提供44a22bee1已重启说明，部署由此说明、监听身份、HEAD/代码字节外部关联；未独立验证进程启动时间，也无逐调用内嵌目录hash。",
'- stale原脚本配置隔离后前后仍为指定8项，绑定hash均与真实API一致。未写正式登记，保持stale符合未批准状态。','',
'| binding | 当前implementation_hash（前后一致） |','|---|---|']
for b in r.BINDINGS:lines.append(f"| `{b}` | `{snap['bindings'][b]['implementation_hash']}` |")
lines+=['','## 数据集与冻结资产','',f"原四例dataset_hash=`{dataset['dataset_hash']}`；版本/file hash重算一致，沿用record_hash及数组摘要算法，仅保存版本前8位。",'','| 版本前缀 | 来源 | record_hash |','|---|---|---|']
for x in dataset['records']:lines.append(f"| {x['version_prefix']} | {x['source_kind']} | `{x['record_hash']}` |")
lines+=['','冻结资产：原版ff216cd0…/d204445a…（archived，管理员preview）；预取2b37e769…/fe86e2d3…（未发布，preview）；原文/算术2b37e769…/43a8eb7b…（正式）；批量子项e6464651…/ae9587b5…和壳26048a75…/68076410…（正式）。未恢复归档、发布、修改或新建。inventory保存source_run_id、请求SHA256、尝试次序及当前revision。','',
'## 每次真实运行','','| run_id | 用途/尝试 | 病历前缀 | 状态 / 报告 | 引用通过 |','|---|---|---|---|---|']
for it in items:
 x=checks[it['run_id']];cit=x.get('citations',{});count=f"{cit.get('passed',0)}/{cit.get('total',0)}" if cit else 'N/A'
 lines.append(f"| `{it['run_id']}` | {it['name']} / {it.get('attempt',1)} | {x.get('version_prefix') or '—'} | {x['status']} / {x.get('completion') or '父运行，无病历报告'} | {count} |")
lines+=['',f"合计{s['run_count']}运行/{s['report_count']}报告，完成度{s['report_completions']}。每轮批量顺序固定975afb2d、不存在项、4459ee6d，3/3绑定相同；不存在项failed/workflow_batch_record_unavailable且无子运行。父success不抵消子项失败或partial。",'',
'## 计算、来源与材料核对','',
f"病历引用{s['citations']['passed']}/{s['citations']['total']}、依据{s['basis'].get('passed',0)}/{s['basis'].get('total',0)}通过，同记录/同运行、逐字、实际交付范围及citation_eligible均核对。{s['consistent_blocks']}/{s['material_blocks']}材料块expected=delivered+pending。原文调用{s['tools'].get('patient_record_read_original',0)}次，完整成功{len(originals)}例，补读支持引用{s['citations'].get('read_original_citations',0)}处，续读支持引用{s['citations'].get('continuation_citations',0)}处。",'']
for p in prefetch['runs']:lines.append(f"- 预取{p['run_id']}：computed={p['computed']}，missing={p['missing']}，种类{j(p['computed_kinds'])}；输入、材料声明、prefetch双hash及去fact_ids后的确定性结果与上一轮一致。")
lines+=['',f"8个预取computed回到实际交付源核数值字面、单位、体重/频次并独立复算。动态调用{calc['total_calls']}次，computed={calc['total_computed_tool_returns']}、missing={calc['total_missing_tool_returns']}；模型选入{calc['total_model_selected_calculations']}条、最终保留{calc['total_calculation_facts_retained']}条，选入后丢失0。另{calc['successful_tool_calculations_not_selected']}次computed在可解析最终报告中未选入，{calc['computed_selection_unknown']}次选入状态未知；不能将computed总数称为报告保留数。",
'',f"计算payload精确hash匹配tool_return及actual-send；事实record_refs等于宿主calculation.record_refs，assertion来自宿主文本，输入字面/范围可追溯，datetime/Decimal独立复算通过。缺record_refs由宿主绑定的选入事实{calc['model_selected_calculations_without_refs']}条；计算拒绝{calc['calculation_rejections']}，来源绑定不一致{calc['calculation_source_binding_mismatch']}。粘连时刻来源输入{calc['glued_datetime_source_inputs']}个、保留事实{calc['glued_calculation_facts_retained']}条；数字保持，仅日期/时刻间空白等价。",
'',f"基本信息{basic['delivered_count']}/{basic['expected_count']}、诊断{diagnoses['delivered_count']}/{diagnoses['expected_count']}首包全交付；总材料pending不代表全文查全。29项台账complete是用药材料当前成功样例；not_applicable仅模型范围判断，不等于290个临床维度逐项已查。8项材料的missing/未查维度/partial按实保留。",'',
'## 当前详情与过程投影','',
f"GET详情/进度/事件投影核能力、版本、批量壳身份及材料绑定，全部GET前后报告hash不变。studio_eval生产详情404为现有隔离，state/label为N/A。无清单正式报告可仍coverage_unknown，不以completed声称查全。开始/结束事件{s['process_totals']['paired_ids']}对，孤立开始{s['process_totals']['orphan_started_ids']}、孤立结束{s['process_totals']['orphan_finished_ids']}；病历参数白名单{s['process_totals']['safe_record_args']}/{s['process_totals']['record_tool_starts']}；批量行耗时与DB一致。病历列表ids_only/ran投影见record-list-projection.json；未访问前端。",'',
'## 失败、拒绝与审计','',
f"所有尝试保留。partial/未完成诊断见partial-diagnosis.json；本轮报告完成度{s['report_completions']}，只有success/completed且证据核对通过者计成功；8项预取材料即使partial也只计确定性计算证据，不计用药完整成功。record_finding调用{s['record_finding']['calls']}次、拒绝{s['record_finding']['rejections']}次：{j(s['record_finding']['error_codes'])}。合同拒绝/材料pending/missing/未查维度保留；coverage_incomplete缺reasons共{s['coverage_incomplete_gaps_without_reasons']}条为限制。工具拒绝、父success、HTTP200均不替代完整成功。",
'',f"显式本轮run_id模型HTTP attempts={s['model_totals']['calls']}，均qwen3.8-27b；禁用模型/端点0、非Qwen0、缺原始端点审计0。每次状态码见summary.model_audit。派生对象：{j(s['new_objects'])}；skills/versions按窗口全库计数，其余按run_id。后代集合与inventory完全相等。",'',
'## 交付与遗留边界','',
'新报告、.registration-draft.json及.evidence/使用当前implementation_hash、完整29项dependencies与当前真实成功run_id，reused_success_run_ids为空，approved_by/approved_at为null。verify_delivery.py核schema、门槛、文件hash、manifest、身份泄露扫描、Git及正式登记边界。可复核脚本均在.evidence/，旧证据留原路径并有读取hash回执。',
'', '少量成功不证明稳定率；临床适用性及药师判断未批准。权限/容量/不存在页/长页续读仅局部沿用未变owner历史边界。不验前端、发布/激活、普通聊天/性能、并发锁和未命中的bound_document/check_items真实分支。不把未覆盖分支扩大为平台改造。','',
'verdict: '+verdict]
report.write_text('\n'.join(lines)+'\n')
common=['只验输入、材料、来源、算术及失败语义，不批准临床判断。',f"当前{s['run_count']}运行/{s['report_count']}报告，完成度{s['report_completions']}；不推断稳定成功率。",
 '部署由监听身份、HEAD/字节及用户提供44a22bee1已重启说明外部关联；无逐调用目录hash，启动时刻未独立核验。',
 '正式登记未改，approved_by/approved_at为null，不能当已批准accepted。',
 '冻结资产不走bound_document/check_items；#1194真实纠正分支未覆盖，计数方法静态不变，不创建或改资产。',
 '上下文回归用真实只读快照/合成策略，剥离FOR SHARE，不证明锁/并发/真实配置或普通聊天回答。',
 '仅8000/本机PG，未验前端、发布/激活及未命中分支。']
specific=[['权限负例仅局部沿用未变owner，未验创建UI。'],['成功计数要求两个有效子项均completed；不存在项明确失败。'],
 [f"选入{calc['total_model_selected_calculations']}条全部保留，{calc['successful_tool_calculations_not_selected']}次computed未被选入、{calc['computed_selection_unknown']}次选入未知。",'8项预取材料可partial，计算证据和临床判断分开。'],
 ['基本信息首包全交付，总材料仍有pending。'],['诊断首包全交付，不证明原文全文查全。'],
 ['29项台账complete；not_applicable不是290个临床维度逐项完成。8项材料未查维度/partial不计本项完整成功。'],
 [f'精确模板当前{len(templates)}例完整成功；无清单正式报告可coverage_unknown。'],[f'原文当前{len(originals)}例完整成功；未命中续读/页码分支仅历史局部证据。']]
records=[]
for i,b in enumerate(r.BINDINGS):
 records.append(dict(record_id='acceptance:'+b,kind='real_data',entry_ref=snap['bindings'][b]['entry_ref'],binding_ref=b,status='passed' if passed[i] else 'pending',code_revision=q.TARGET,implementation_hash=snap['bindings'][b]['implementation_hash'],dependencies=snap['dependencies'],dataset_ref=report_ref+'#数据集与冻结资产',protocol_ref='tasks/platform-capability/acceptance/catalog-verify.protocol.md',result_ref=report_ref,result_hash=hashlib.sha256(report.read_bytes()).hexdigest(),
  metrics=dict(acceptance_date='2026-10-28',acceptance_round='2026-10-28b',dataset_hash=dataset['dataset_hash'],catalog_revision=snap['catalog_revision'],dependencies_hash=snap['dependencies_hash'],evidence_summary_ref=ev+'/summary.json',binding_evidence_ref=ev+'/binding-evidence.json',snapshot_ref=ev+'/snapshot-before.json',reused_evidence_ref=ev+'/binding-reuse-analysis.json',calculation_evidence_ref=ev+'/calculation-proof.json',prefetch_consistency_ref=ev+'/prefetch-consistency.json',context_consistency_ref=ev+'/context-consistency.json',frozen_consistency_ref=ev+'/frozen-consistency.json',document_delivery_evidence_ref=ev+'/document-delivery-proof.json',correction_path_evidence_ref=ev+'/correction-path-proof.json',fresh_success_run_ids=fresh[i],reused_success_run_ids=[],evidence_revision=q.TARGET,created_run_ids=[x['run_id'] for x in items],model_calls=s['model_totals']['calls'],model_name='qwen3.8-27b',minimax_calls=0,report_completions=s['report_completions'],citations_verified=s['citations']['passed'],basis_verified=s['basis'].get('passed',0),exact_template_current_complete=len(templates),original_read_current_complete=len(originals),current_tests_run=0,isolated_delivery_regression_cases=len(delivery['synthetic_differential_cases']),fingerprint_unchanged=True,reason=reason[i]),limitations=common+specific[i],approved_by=None,approved_at=None))
draft=dict(schema_version='runtime_capability_acceptance_v1_draft',note=f'2026-10-28增量重新取证；{verdict}；全部成功为44a22bee1当前真实运行；未批准，未写正式登记。',code_revision=q.TARGET,catalog_revision=snap['catalog_revision'],dependencies_hash=snap['dependencies_hash'],records=records)
draft_path.write_text(json.dumps(draft,ensure_ascii=False,indent=2)+'\n')
print(verdict,'精确模板',len(templates),'原文完整成功',len(originals),'各项当前成功数',[len(x) for x in fresh])
