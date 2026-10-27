"""只由本轮终态证据生成新报告和未批准草稿，不写正式登记。"""
import safety
import collections
import hashlib
import json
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
calc=read('calculation-proof.json');prefetch=read('prefetch-consistency.json');contexts=read('context-consistency.json');frozen=read('frozen-consistency.json')
batches=[read('batch-'+x['run_id']+'.json') for x in items if x['name'].startswith('正式批量')]
batch_ok=[b for b in batches if b['all_input_matching'] and len(b['items'])==3 and sum(x['status']=='failed' and not x['child_run_id'] for x in b['items'])==1 and all(x['status']=='success' and x['analysis_completion']=='completed' for x in b['items'] if x['child_run_id'])]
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
ready=all(passed);verdict=f'READY {sum(passed)}/8' if ready else 'BLOCKED（当前成功门槛未满足，见逐项结论）'
reason=[f"{len(reports)}/{len(reports)}报告宿主绑定一致；{len(complete)}例completed。",
 f"原三项顺序/绑定3/3；{len(batch_ok)}轮两个有效子项均success/completed，不存在项明确failed。",
 f"预取8个computed逐项来源/复算通过；动态选入{calc['total_model_selected_calculations']}条、保留{calc['total_calculation_facts_retained']}条，宿主来源/实际交付/独立复算通过。",
 f"首包{basic['delivered_count']}/{basic['expected_count']}，pending=0，原版报告completed。",
 f"首包{diagnoses['delivered_count']}/{diagnoses['expected_count']}，pending=0，原版报告completed。",
 f"{len(medications)}例29项台账complete；缺失/多余/重复、行/维度not_checked均0。",
 f"精确id/version/variant一致；{len(templates)}例当前完整成功。",
 f"{len(originals)}例当前完整成功，均有成功原文读取及核实引用。"]
r.dump('binding-evidence.json',[dict(binding_ref=b,conclusion='passed' if ok else 'pending',fresh_success_run_ids=ids,reused_success_run_ids=[],reason=why) for b,ok,ids,why in zip(r.BINDINGS,passed,fresh,reason)])
report=r.OUT.parent/'record-real-acceptance-2026-10-27b.md';draft_path=r.OUT.parent/'record-real-acceptance-2026-10-27b.registration-draft.json'
report_ref=str(report.relative_to(r.ROOT));ev=str(r.OUT.relative_to(r.ROOT));window=read('window.json');dataset=read('dataset.json')
def j(v):return json.dumps(v,ensure_ascii=False)
lines=['# 病历能力主干增量重新取证（2026-10-27b）','',f'**{verdict}。** 本轮草稿未批准，8项 approved_by/approved_at 均为 null；正式登记未改。通过仅指输入、材料、来源、算术及失败语义，不批准临床判断。','',
'## 每项结论','','| binding | 结论 | 257d19a82 当前真实依据 |','|---|---|---|']
for b,ok,why in zip(r.BINDINGS,passed,reason):lines.append(f"| `{b}` | {'通过' if ok else '待补证'} | {why} |")
lines+=['','## 目标、方法与边界','',
f'目标：在 `{q.TARGET}`（#1175）上，沿用 [上一轮报告](record-real-acceptance-2026-10-27.md) 及其脚本、原四例、冻结资产重新取证。每项至少一例当前真实成功；精确模板/原文工具各至少三例当前完整成功；计算保留、宿主来源、实际交付和独立复算；前后目录、依赖、实现及监听身份一致。',
'', 'Now：本次diff影响分析、冻结输入真实重放、受影响上下文/合同逐字段对照、未批准草稿。Later：独立审批、药师复核、未覆盖分支。Not needed：生产修复、资产改造、发布/归档、正式登记、无关全量测试。未发现已证实的生产代码缺陷。',
'', '已读AGENTS、开发指南、技能创建协议、能力来源索引和目录验证协议。复用实时库存，无创建/修改/迁移/改接线skill，生产实现及新接线确认N/A。临床硬判/非硬判N/A：只核平台证据合同。',
'', '主检出venv在工作区仓库根执行取证脚本，env -i并清空继承环境；开启敏感文件、外网及工作区外写入审计门禁。未读取、打印或搜索.env、backend/.env及密钥/令牌/JWT文件；隔离stale检查/上下文回归仅用内存合成设置，并封锁真实配置加载。API沿用本机已有调试身份，无令牌；只访问127.0.0.1:8000与127.0.0.1:5432/pharmacy_review。全部取证SQL先SET TRANSACTION READ ONLY。',
'', '业务写入仅正常运行及其派生审计。未改技能、版本、病历、资料、正式登记或生产代码，未碰PPI表格技能，未发布/归档、重启、访问远端、commit/push。正文、完整病历标识及引用内容仅在内存核对，交付为白名单摘要/hash。','',
'## 变化影响与增量策略','',
'现场git diff e90302afd..257d19a82只有3个生产文件及5个测试文件变化。29项登记依赖中唯一变化为agent_controlled_excerpt_contract_service.py，故8项implementation_hash全变；其余病历输入、材料、算术、模板、读取、结果合同及批量owner本次均未变。21个相关owner逐字节证明及17个历史局部边界见reused-owner-hashes.json、reused-evidence.json。历史成功计数复用为0。','',
'| 变化 | 当前影响及取证 |','|---|---|',
'| chat.py将accept_message事务移入asyncio.to_thread | 属普通聊天接受路径。本轮现有病历技能走skill-runs/preview/batch-check，不走api_send_message；不宣称聊天延迟或线程池验收。 |',
'| build_composable_qfo_contract逐份改批量解析 | owner调用点在source_qa_service.py与agent_runtime_phase6_host_service.py；本次病历tool_runtime不调用该QFO builder。以同一真实KB快照执行旧Git对象与当前owner，逐字段比较上下文、顺序及整个冻结合同；病历实际冻结材料另与上一轮逐字段比较。 |',
'| library_document_chat_service.py新增批量并抽取共享字段构造 | 不在登记29项依赖内，已额外纳入部署字节核验；旧单份/当前批量对未就绪、缺失、重复/逆序输入和空输入直接回归。 |','',
'当前重跑原正式批量、粘连时刻算术、原版单跑、29项材料和8项预取计算。对已诊断的模型占位符/JSON输出错误按原批量输入最多三次尝试，全部保留，不改资产。没有把旧单测/历史成功写成当前通过；本轮单元/全量测试数为0，真实运行与只读数据回归分开记录。','',
'## 资料上下文与冻结合同一致性','',
f"context-consistency.json：冻结技能4份有效reference绑定中，旧/新均纳入3份、同一份DOCUMENT_SOURCE_QA_NOT_READY被跳过。3组上下文对照（原集合、逆序/重复/不存在、空集合）字段与顺序一致；有效集合75个叶子字段一致。2组冻结合同（真实绑定scope、无可读请求scope）整体一致；非空合同122个叶子字段及document_identity_hash一致。上下文hash `{contexts['context_cases'][0]['current_sha256']}`；非空合同hash `{contexts['contract_cases'][0]['current_sha256']}`。",
'', '此回归使用同一REPEATABLE READ/READ ONLY快照、真实SELECT/ACL/源指针/chunk/结构限制及旧Git函数。PostgreSQL只读事务禁止FOR SHARE，适配器仅剥离行锁子句；未模拟查询结果。设置为内存合成开关/lexical_only，无外部语义授权。它不证明行锁并发、真实全局配置、普通聊天回答，也不计为8项真实成功。未人工制造坏指针/重复doc。',
'', f"frozen-consistency.json：本轮{len(frozen['runs'])}个运行的general_input及material/kb/context/contract字段与上一轮对应运行逐字段一致；完整skill_version_snapshot一致{sum(x['whole_snapshot_equal'] for x in frozen['runs'])}/{len(frozen['runs'])}。批量子项由原父运行+同版本唯一匹配。实际病历快照没有QFO合同，不能将这两种证据混称一条运行链。预取输入/声明hash及确定性结果另见prefetch-consistency.json。",'',
'## 版本、部署与指纹','',
f"- 分支chore/record-capability-reproof-1027b，初始干净；工作区和主检出HEAD均为{q.TARGET}。",
f"- catalog_revision：`{snap['catalog_revision']}`；dependencies_hash：`{snap['dependencies_hash']}`（紧凑有序JSON SHA256）。",
f"- {len(snap['dependencies'])}项依赖及额外运行路径共{len(snap['runtime_code_hashes'])}个文件，工作区/主检出/目标Git对象逐字节相同；前后snapshot、冻结资产状态/snapshot_digest、监听PID {','.join(map(str,read('listener-before.json')['pids']))}及cwd一致。",
f"- PG取证窗口：{window['start']} 至 {window['end']}。stale隔离原脚本前后均8项，hash与真实目录API相同。未写正式登记，stale保持8项符合未批准状态。",
'- 部署关联使用用户11:42重启说明、监听身份、HEAD及代码字节；不是逐调用内嵌目录hash。ps进程启动时间查询被系统权限拒绝，未提权；不虚构独立启动时间证明。','',
'| binding | 当前implementation_hash（前后一致） |','|---|---|']
for b in r.BINDINGS:lines.append(f"| `{b}` | `{snap['bindings'][b]['implementation_hash']}` |")
lines+=['','## 数据集与冻结资产','',f"原四例dataset_hash=`{dataset['dataset_hash']}`；版本/file hash重新计算一致。record_hash及数组摘要算法沿用旧轮，仅保存版本前8位。",'',
'| 版本前缀 | 来源 | record_hash |','|---|---|---|']
for x in dataset['records']:lines.append(f"| {x['version_prefix']} | {x['source_kind']} | `{x['record_hash']}` |")
lines+=['', '冻结资产：原版ff216cd0…/d204445a…（archived，管理员preview）；预取2b37e769…/fe86e2d3…（未发布，preview）；原文/算术2b37e769…/43a8eb7b…（正式）；批量子项e6464651…/ae9587b5…和壳26048a75…/68076410…（正式）。未恢复归档、发布、修改或新建资产。inventory保存source_run_id、请求SHA256及当前revision。','',
'## 每次真实运行','', '| run_id | 用途/尝试 | 病历前缀 | 状态 / 报告 | 引用通过 |','|---|---|---|---|---|']
for it in items:
    x=checks[it['run_id']];cit=x.get('citations',{});count=f"{cit.get('passed',0)}/{cit.get('total',0)}" if cit else 'N/A'
    lines.append(f"| `{it['run_id']}` | {it['name']} / {it.get('attempt',1)} | {x.get('version_prefix') or '—'} | {x['status']} / {x.get('completion') or '父运行，无病历报告'} | {count} |")
lines+=['',f"合计{s['run_count']}运行/{s['report_count']}报告，完成度{s['report_completions']}。批量每轮均为975afb2d、不存在项、4459ee6d，顺序/绑定3/3；不存在项failed/workflow_batch_record_unavailable，无子运行。父success不抵消子项partial或失败。当前完整成功批量父ID见binding-evidence。",'',
'## 计算、来源与材料核对','',
f"病历引用{s['citations']['passed']}/{s['citations']['total']}、依据{s['basis'].get('passed',0)}/{s['basis'].get('total',0)}通过；核同病历/同运行、逐字、实际交付范围及citation_eligible。{s['consistent_blocks']}/{s['material_blocks']}材料块expected=delivered+pending。原文调用{s['tools'].get('patient_record_read_original',0)}次，完整成功{len(originals)}例，实际补读支持引用{s['citations'].get('read_original_citations',0)}处，续读支持引用{s['citations'].get('continuation_citations',0)}处。",'']
for p in prefetch['runs']:lines.append(f"- 预取{p['run_id']}：computed={p['computed']}，missing={p['missing']}，种类{j(p['computed_kinds'])}；输入、材料声明、prefetch双hash和deterministic_checks仅去跨运行fact_ids后逐字段一致。")
lines+=['',f"预取8个computed逐条回到实际交付源核字面、单位、体重/频次并独立复算。动态计算{calc['total_calls']}次：computed={calc['total_computed_tool_returns']}、missing={calc['total_missing_tool_returns']}；模型最终选入{calc['total_model_selected_calculations']}条、保留{calc['total_calculation_facts_retained']}条，选入后丢失0；另{calc['successful_tool_calculations_not_selected']}次成功结果在可解析最终报告中未选入；{calc['computed_selection_unknown']}次因最终报告不可解析而选入状态未知（对应run_id见calculation-proof.selection_unavailable_run_ids）。未知不算未选入或成功保留；不能把工具computed总数说成最终报告保留数。",
'',f"计算payload精确hash同时匹配tool_return及actual-send；事实record_refs与宿主calculation.record_refs相等，assertion来自宿主文本，输入字面/范围有来源，datetime/Decimal独立复算通过。模型草稿缺record_refs但由宿主绑定的选入事实{calc['model_selected_calculations_without_refs']}条；calculation_source_binding_mismatch={calc['calculation_source_binding_mismatch']}、计算拒绝={calc['calculation_rejections']}。粘连日期来源输入{calc['glued_datetime_source_inputs']}个，数字保持、仅日期/时刻间空白等价，保留事实{calc['glued_calculation_facts_retained']}条。",
'',f"基本信息{basic['delivered_count']}/{basic['expected_count']}、诊断{diagnoses['delivered_count']}/{diagnoses['expected_count']}首包全交付；总材料仍有pending，不证明全文查全。29项台账complete是本轮用药材料成功样例；全not_applicable只表示模型范围分类，不等于290个临床维度逐项检查。8项材料的未查维度/partial原样保留，不能当完整用药成功。",'',
'## 当前详情与过程投影','',
f"GET详情/进度/事件投影核能力、版本、壳身份、材料绑定；全部GET前后报告hash不变。studio_eval生产详情404是现有隔离；state/label记N/A。普通正式无清单报告仍可为coverage_unknown，不能以analysis_completion=completed声称产品覆盖已查全。事件开始/结束{s['process_totals']['paired_ids']}对，孤立开始{s['process_totals']['orphan_started_ids']}、孤立结束{s['process_totals']['orphan_finished_ids']}；病历参数白名单{s['process_totals']['safe_record_args']}/{s['process_totals']['record_tool_starts']}。批量行耗时与DB一致。病历列表的现有ids_only/ran投影另见record-list-projection.json。未访问前端。",'',
'## 失败、拒绝与审计','',
'首轮975afb2d partial：两条模型问题的problem/reasoning使用未声明占位符，独立结构核对与两次合同拒绝一致。第二轮同子项not_completed：完整未截断的最终输出缺少逗号（独立JSON错误位置1:1504），宿主malformed_json_wrapper拒绝并保留5条人工核对事实，产品显示未完成。两次均不计成功；全部尝试保留。详见partial-diagnosis.json及second-batch-not-completed-diagnosis.json。当前未证实生产代码缺陷，不修改代码绕过合同。',
'',f"record_finding调用{s['record_finding']['calls']}次、拒绝{s['record_finding']['rejections']}次：{j(s['record_finding']['error_codes'])}。合同拒绝/材料pending/missing/未查维度完整保留；coverage_incomplete缺reasons共{s['coverage_incomplete_gaps_without_reasons']}条仍记限制。工具拒绝、父success、HTTP200或partial均不替代完整业务成功。",
'',f"显式本轮run_id模型HTTP attempts={s['model_totals']['calls']}，均qwen3.8-27b；禁用模型/端点0、非Qwen0、缺原始端点审计0。状态码详见summary.model_audit。派生对象：{j(s['new_objects'])}；skills/versions为窗口全库计数，其余按run_id。父子后代集合与inventory完全相等。",'',
'## 交付与遗留边界','',
'本报告、registration-draft.json及.evidence/均为新文件。草稿使用当前implementation_hash、29项dependencies、当前真实成功run_id；reused_success_run_ids为空，approved_by/approved_at均为null。schema、报告hash、manifest、内部标识/身份泄露扫描及Git/正式登记边界由verify_delivery.py核对。',
'', '少量成功不证明稳定率。临床分类、适用性及药师结论未批准；权限/容量/不存在页/长页续读只局部沿用未变owner的历史证据。未验聊天线程池性能、行锁并发、前端视觉、发布/激活、author-result提醒或未命中的页码分支。发现已证实代码缺陷应停止，不把这些未覆盖分支自动扩成平台改造。','',
'verdict: '+verdict]
report.write_text('\n'.join(lines)+'\n')
common=['本次只验输入、材料、来源、算术及失败语义，不批准临床判断。',
 f"当前{s['run_count']}运行/{s['report_count']}报告；{s['report_completions']}，partial保留，不能推断稳定成功率。",
 '部署由监听身份、HEAD/字节和用户11:42重启说明外部关联，无逐调用目录hash；ps启动时间查询被系统拒绝。',
 '正式登记未改；approved_by/approved_at为null，不能当作已批准accepted。',
 '上下文/合同对照使用只读真实数据和内存合成策略，去除FOR SHARE；不证明锁/并发/真实配置或普通聊天回答。',
 '只访问8000/本机PG，未验前端、发布/激活及未命中分支。']
specific=[['输入/权限历史负例只局部复用未变owner，未验创建UI。'],['首轮partial、第二轮not_completed，所有尝试保留；成功计数仅两个有效子项均completed的当前父运行。'],
 [f"动态选入{calc['total_model_selected_calculations']}条全部保留；{calc['successful_tool_calculations_not_selected']}次computed未被模型选入。",f"另{calc['computed_selection_unknown']}次computed因最终报告不可解析，模型选入未知，未计成功。",'8项材料可仍partial；预取计算、missing和临床判断分开。'],
 ['基本信息首包全交付；总材料仍有pending。'],['诊断首包全交付；不证明原文全文查全。'],
 ['29项台账complete；not_applicable是模型范围判断，不等于290个临床维度逐项完成。','8项材料未查维度/partial保留，不计本项完整成功。'],
 [f'精确模板当前{len(templates)}例完整成功；无清单正式结果仍可为coverage_unknown。'],
 [f'原文当前{len(originals)}例完整成功；续读未命中部分仅历史局部佐证。']]
records=[]
for i,b in enumerate(r.BINDINGS):
    records.append(dict(record_id='acceptance:'+b,kind='real_data',entry_ref=snap['bindings'][b]['entry_ref'],binding_ref=b,status='passed' if passed[i] else 'pending',code_revision=q.TARGET,implementation_hash=snap['bindings'][b]['implementation_hash'],dependencies=snap['dependencies'],dataset_ref=report_ref+'#数据集与冻结资产',protocol_ref='tasks/platform-capability/acceptance/catalog-verify.protocol.md',result_ref=report_ref,result_hash=hashlib.sha256(report.read_bytes()).hexdigest(),
        metrics=dict(acceptance_date='2026-10-27',acceptance_round='2026-10-27b',dataset_hash=dataset['dataset_hash'],catalog_revision=snap['catalog_revision'],dependencies_hash=snap['dependencies_hash'],evidence_summary_ref=ev+'/summary.json',binding_evidence_ref=ev+'/binding-evidence.json',snapshot_ref=ev+'/snapshot-before.json',reused_evidence_ref=ev+'/binding-reuse-analysis.json',calculation_evidence_ref=ev+'/calculation-proof.json',prefetch_consistency_ref=ev+'/prefetch-consistency.json',context_consistency_ref=ev+'/context-consistency.json',frozen_consistency_ref=ev+'/frozen-consistency.json',fresh_success_run_ids=fresh[i],reused_success_run_ids=[],evidence_revision=q.TARGET,created_run_ids=[x['run_id'] for x in items],model_calls=s['model_totals']['calls'],model_name='qwen3.8-27b',minimax_calls=0,report_completions=s['report_completions'],citations_verified=s['citations']['passed'],basis_verified=s['basis'].get('passed',0),exact_template_current_complete=len(templates),original_read_current_complete=len(originals),current_tests_run=0,fingerprint_unchanged=True,reason=reason[i]),limitations=common+specific[i],approved_by=None,approved_at=None))
draft=dict(schema_version='runtime_capability_acceptance_v1_draft',note=f'2026-10-27b增量重新取证；{verdict}；全部成功为257d19a82当前真实运行；未批准，未写正式登记。',code_revision=q.TARGET,catalog_revision=snap['catalog_revision'],dependencies_hash=snap['dependencies_hash'],records=records)
draft_path.write_text(json.dumps(draft,ensure_ascii=False,indent=2)+'\n')
print(verdict,'精确模板',len(templates),'原文完整成功',len(originals),'各项当前成功数',[len(x) for x in fresh])
