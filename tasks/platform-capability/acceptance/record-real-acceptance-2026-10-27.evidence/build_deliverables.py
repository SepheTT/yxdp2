"""根据本轮终态证据生成中文报告及未批准草稿，不写正式登记。"""
import safety
import collections
import hashlib
import json
import current as q
r=q.r
read=lambda name:q.read(r.OUT/name)
s=read('summary.json');snapshot=read('snapshot-before.json');items=read('inventory.json')
assert snapshot==read('snapshot-after.json')
checks={it['run_id']:read('check-'+it['run_id']+'.json') for it in items}
reports=[x for x in checks.values() if x.get('binding_matches_output')]
complete=[x for x in reports if x['status']=='success' and x['completion']=='completed']
template=[x for x in complete if x['exact_template']]
original=[x for x in template if x['read_original']['calls'] and x['citations'].get('read_original_citations') and not any(e['tool']=='patient_record_read_original' for e in x['tool_errors'])]
oldstyle=next(checks[x['run_id']] for x in items if x['name']=='原版单跑-4459ee6d')
calc=read('calculation-proof.json');prefetch=read('prefetch-consistency.json')
batch=[read('batch-'+x['run_id']+'.json') for x in items if x['name'].startswith('正式批量')]
batch_ok=[x for x in batch if x['all_input_matching'] and len(x['items'])==3 and sum(it['status']=='failed' and not it['child_run_id'] for it in x['items'])==1 and all(it['status']=='success' and it['analysis_completion']=='completed' for it in x['items'] if it['child_run_id'])]
calculation_ids=[x['run_id'] for x in calc['runs'] if x['calculation_facts_retained'] and checks[x['run_id']].get('completion')=='completed' and x['all_model_selected_calculations_retained']]
def block(name):return next(b['coverage'] for b in oldstyle['coverage']['blocks'] if b['block']==name)
basic,diagnoses=block('record.basics'),block('record.diagnoses')
medication=[x for x in complete if x['ledger']['actual']==29 and x['ledger']['expected']==29 and x['ledger']['status']=='complete' and not any(x['medication_completion'].values())]
fresh=[[x['run_id'] for x in complete],[x['run_id'] for x in batch_ok],calculation_ids,[oldstyle['run_id']] if basic['pending_count']==0 and oldstyle in complete else [],[oldstyle['run_id']] if diagnoses['pending_count']==0 and oldstyle in complete else [],[x['run_id'] for x in medication],[x['run_id'] for x in template],[x['run_id'] for x in original]]
passed=[bool(x) for x in fresh]
passed[2]&=prefetch['all_same'] and sum(x['computed'] for x in prefetch['runs'])==8 and calc['all_model_selected_calculations_retained'] and calc['glued_calculation_facts_retained']>0
passed[6]&=len(template)>=3;passed[7]&=len(original)>=3
ready=all(passed);verdict='READY' if ready else 'NOT READY'
reason=[f"{len(reports)}/{len(reports)}报告宿主绑定一致，{len(complete)}例completed。",f"第二轮三项顺序/绑定3/3；2个有效子项success/completed，不存在项failed。",f"预取8个computed逐项来源与复算通过；动态模型选入{calc['total_model_selected_calculations']}条，保留{calc['total_calculation_facts_retained']}条，宿主来源及独立复算通过。",f"原版单跑基本信息首包{basic['delivered_count']}/{basic['expected_count']}，pending=0，报告completed。",f"原版单跑诊断首包{diagnoses['delivered_count']}/{diagnoses['expected_count']}，pending=0，报告completed。",'29项首轮success/completed；台账29/29 complete；缺失/多余/重复、行/维度not_checked均0。',f"精确id/version/variant一致；{len(template)}例当前完整成功。",f"{len(original)}例当前完整成功，均有成功原文读取及核实引用。"]
r.dump('binding-evidence.json',[dict(binding_ref=b,conclusion='passed' if ok else 'pending',fresh_success_run_ids=ids,reused_success_run_ids=[],reason=why) for b,ok,ids,why in zip(r.BINDINGS,passed,fresh,reason)])
ev=r.OUT.relative_to(r.ROOT).as_posix();report=r.OUT.parent/'record-real-acceptance-2026-10-27.md';draft_path=r.OUT.parent/'record-real-acceptance-2026-10-27.registration-draft.json'
report_ref=report.relative_to(r.ROOT).as_posix();dataset=read('dataset.json');window=read('window.json');impact=read('change-impact.json')
lines=['# 病历能力主干增量重新取证（2026-10-27）','',f'**{verdict}：{sum(passed)}/8 项满足本轮限定范围完成条件，等待独立审阅。** 草稿未批准，approved_by/approved_at 全部为 null；正式登记未改。通过只指输入、材料、来源、算术和失败语义，不批准临床判断。','',
'## 每项结论','','| binding | 结论 | 当前真实依据 |','|---|---|---|']
for b,ok,why in zip(r.BINDINGS,passed,reason):lines.append(f"| `{b}` | {'通过' if ok else '待补证'} | {why} |")
lines+=['','## 目标、方法与边界','',
'目标：在 `106732c3a46cfc7412399104c3e676b01da45182` 上，沿用25f及supplement-788d05f03的流程、格式、原四例和冻结资产，为8项失效登记补当前证据。完成条件：每项至少一例当前真实成功；精确模板及原文工具各至少三例当前完整成功；计算事实保留、宿主来源和独立复算；前后目录/依赖/实现/监听身份一致；只交付未批准草稿。',
'', 'Now：变化分析、真实重放、只读核对及本轮三类交付。Later：独立审批、药师复核及未覆盖分支。Not needed：生产修复、资产修改、发布/归档/目标机激活、正式登记、重复无关单元或全量测试。没有发现需要停止并修生产代码的已证实代码缺陷。',
'', '已读AGENTS、开发指南、技能创建协议、能力来源索引、目录验证协议、25f现行报告/草稿、补证及原25f归档、10-24报告。复用现有库存，不创建、改造、迁移或接线skill，生产实现/接线确认步骤N/A。临床硬判/非硬判N/A：仅核平台证据合同。当前API、落库结果、trace、源回执及Git对象为事实源；文档和旧结论不替代现场核验。',
'', '取证使用主检出venv执行本工作区脚本，进程以 `env -i` 启动并立即替换为空白内存环境；敏感文件/外网/工作区外写入审计门禁开启。不读取、打印或搜索真实配置、密钥、令牌、JWT文件。隔离stale检查仅提供内存开关数据类，并封锁配置文件加载、提供惰性的合成JWT值；没有签发或使用真实JWT。API沿用本机已有调试身份入口，无认证令牌；不加载真实配置来获得身份。仅连接127.0.0.1:8000及127.0.0.1:5432/pharmacy_review，所有取证SQL先SET TRANSACTION READ ONLY。',
'', '没有修改生产代码、既有技能/版本/病历/资料/用户或两项禁碰PPI表格技能；没有发布、归档、切分支、commit/push或访问远端。业务写入仅本轮运行及正常派生审计。原文和完整病历标识仅在内存校验，交付使用白名单摘要；引用逐条核同病历同运行、逐字、实际模型交付范围、可引用性；依据核实际交付及来源切片。','',
'## 变化影响与增量策略','',
'现场比较 `git diff 788d05f03..106732c3a`。29项目录依赖中5项变化：`tool_runtime/patient_record_tool_catalog.py`、`tool_runtime/search_skill_kb_tool.py`、`general_workflow_v2_service.py`、`agent_controlled_excerpt_contract_service.py`、`user_table_review.py`；8项implementation_hash全部变化，不能沿用上一轮“指纹一致”的整项成功结论。目录外的运行owner另逐字节核对，见snapshot及change-impact.json。','',
'| 变化 | 对本任务的影响与本轮处理 |','|---|---|',
'| #1169 第1批 | safe_record_args、共享tool_call_id、详情投影和批量行耗时改变观测/结果入口；正式批量、原文及计算均真实重跑，核参数白名单、开始/结束配对、版本/材料绑定及行耗时。 |',
'| #1170 第2批 | 前端统一运行页/病历弹窗和删除pinned-sessions/resolve；本轮走当前正式运行API，核运行详情及病历列表投影；按仅8000/PG限制未访问前端，不能声称UI验收。冻结资产无需旧pinned入口。 |',
'| #1171 第3批 | 结果提醒分组、详情身份及页码规范化；GET核冻结子版本身份、材料绑定、页码观测及报告不变。冻结资产返回legacy结果，未产生author result的attention，提醒分组真实UI路径未验；字符串页码分支无真实命中，不冒称覆盖。 |',
'| #1172 资料问答 | Source QA发布/补充资料合同改变；本任务使用病历tool_runtime和冻结KB材料，不执行资料问答会话。当前KB引用仍逐条核实际交付及原始切片；不以本轮证明资料问答修复。 |',
'| #1173 发布与派生壳 | 内容发布排除壳、目标激活后派生、锁顺序及可见范围属于发布生命周期；不发布/激活、不新建壳。实际运行两次均复用原已发布wrapper及原钉住子版本，核身份与冻结资产未变；不宣称验证了目标激活。 |',
'| diff另见参考资料/词表变化 | label_catalog/label_sections章节补齐、药品名称限定词、skill_input引用纠错提示及参考资料缺口守卫也已变化；故29/8项材料、原版单跑和当前引用均重取；旧药品台账成功不直接复用。 |','',
'8项逐项复用说明见binding-reuse-analysis.json：本轮所有成功计数均来自106732c3a。输入/授权、算术compute、模板/assembly及结果合同等owner字节未变，旧权限、缺输入、容量等证据只作局部边界佐证。batch_check_service只有project_item/summary的AST变化，创建/冻结/容量/执行函数未变；BatchCheckCreateRequest未变。general_task_service仅作者结果整理时限60→300秒，取消函数未变。reused-evidence.json逐项列出17个历史边界及复用理由，不复用旧显示状态、当前耗时或整项成功。',
'', '旧157项合成测试只作为历史记录，执行revision为1a473bae3，本轮未重跑、不计为当前测试。新增改造已有单元/全量测试为用户提供背景，本轮不重复或冒称已重新验证；真实运行证明的范围以下逐项列明。','',
'## 版本、部署与指纹','',
f"- 工作区分支 `chore/record-capability-reproof-1027`，初始干净；HEAD和服务主检出HEAD均为 `{q.TARGET}`。",
f"- catalog_revision：`{snapshot['catalog_revision']}`；dependencies_hash：`{snapshot['dependencies_hash']}`。依赖hash为紧凑有序JSON的SHA256，与上一轮口径一致。",
f"- 29项依赖及额外运行路径共{len(snapshot['runtime_code_hashes'])}个文件，工作区、主检出字节和目标Git对象逐一相同。前后snapshot完全一致；冻结技能的发布状态/snapshot_digest一致；监听PID `{','.join(map(str,read('listener-before.json')['pids']))}`、cwd主检出前后一致。",
f"- 取证窗口：{window['start']} 至 {window['end']}。stale原脚本隔离执行前后均8项，且各实现hash与真实目录API一致；未批准、未写正式登记，stale不减少符合现状。",
'- 部署关联依据用户09:49重启说明、监听身份、HEAD和代码字节；不是每次模型调用内嵌目录hash的证明。','',
'| binding | 当前implementation_hash | 前后 |','|---|---|---|']
for b in r.BINDINGS:lines.append(f"| `{b}` | `{snapshot['bindings'][b]['implementation_hash']}` | 一致 |")
lines+=['','## 数据集与冻结资产','',f"原四例dataset_hash=`{dataset['dataset_hash']}`，版本/file hash现场重新计算一致。record_hash及数组摘要算法沿用25f。仅用版本前8位标识病历；不存在项为原虚构输入，不算新增病历。",'',
'| 版本前缀 | 来源 | record_hash |','|---|---|---|']
for x in dataset['records']:lines.append(f"| {x['version_prefix']} | {x['source_kind']} | `{x['record_hash']}` |")
lines+=['', '冻结资产仍为：原版单跑 `ff216cd0…/d204445a…`（技能archived，管理员preview）；预取材料 `2b37e769…/fe86e2d3…`（版本未发布，preview）；原文/算术 `2b37e769…/43a8eb7b…`（正式运行）；批量子项 `e6464651…/ae9587b5…` 和壳 `26048a75…/68076410…`（正式运行）。未恢复归档或发布资产。新旧general_input逐字段一致，新增运行请求SHA256、原run关联及材料声明/prefetch双hash见inventory和prefetch-consistency.json。','',
'## 每次真实运行','', '| run_id | 用途/尝试 | 病历前缀 | 状态 / 报告 | 引用通过 |','|---|---|---|---|---|---|']
for it in items:
    c=checks[it['run_id']];cit=c.get('citations',{});count=f"{cit.get('passed',0)}/{cit.get('total',0)}" if cit else 'N/A'
    lines.append(f"| `{it['run_id']}` | {it['name']} / {it.get('attempt',1)} | {c.get('version_prefix') or '—'} | {c['status']} / {c.get('completion') or '父运行，无病历报告'} | {count} |")
lines+=['', '批量输入完全相同：975afb2d、不存在项、4459ee6d，顺序/绑定3/3。首轮有一个子项partial；第二轮两个有效子项均success/completed，不存在项failed/workflow_batch_record_unavailable，无子运行、无模型调用。原壳/子版本均匹配，2个子运行独立并发；原父输入、冻结依赖和本轮子项身份相符。父success不抵消失败/partial。','',
'## 计算、来源与材料核对','',
f"病历引用{s['citations']['passed']}/{s['citations']['total']}、依据{s['basis']['passed']}/{s['basis']['total']}通过；{s['material_blocks']}/{s['material_blocks']}材料块expected=delivered+pending。原文工具共{s['tools']['patient_record_read_original']}次，当前完整成功{len(original)}例、补读引用共{s['citations']['read_original_citations']}处。无当前续读命中；长页续读仍只局部复用历史证据。",'',
'预取29项结果：0 computed、132 missing；8项结果：8 computed、50 missing。两输入的材料声明、prefetch输入/声明hash及deterministic_checks（仅去跨运行fact_ids）均与旧运行逐字段一致。8个computed包括起止时间2、时长2、单次每公斤3、每日每公斤1，均回到实际交付源核字面/质量单位/体重/频次并独立复算。missing保留，不当作成功计算。','',
f"动态计算{calc['total_calls']}次computed，模型最终选入{calc['total_model_selected_calculations']}条，保留{calc['total_calculation_facts_retained']}条，选入后丢失0；另{calc['successful_tool_calculations_not_selected']}次成功工具结果未被模型选入，不能写成全部工具结果都进入报告。保留事实的calculation payload精确hash同时匹配tool_return与actual-send；宿主record_refs相等、原始输入可回溯、实际已交付，datetime/Decimal独立复算逐条通过。3条模型草稿未自带record_refs，最终宿主绑定完整；calculation_source_binding_mismatch=0、calculation拒绝=0。旧warning名calculation_refs_from_host计数为0，不能用该字段替代上述直接核对。",'',
'定向粘连日期运行只核原冻结单元两项完整年份时刻：hours_between、days_between两事实均保留；4个输入数字保持，只允许日期/时刻间空白等价，原文范围及实际交付都通过。此例不判断临床适当性。','',
'基本信息首包4/4、诊断7/7、pending均0；总材料覆盖仍有2项pending，不称整份病历全文查全。29项药品全部not_applicable、台账complete；不等于290个临床维度已逐一检查，类别和任务范围仍须药师复核。8项材料台账8/8无缺失/多余/重复，0行not_checked但11个维度not_checked，因此保留partial，不能作为用药材料完整成功样例；本项成功依据是当前29项。','',
'## 变化后的详情与过程投影','',
f"7个可读正式运行GET详情均核能力/冻结版本、壳身份和材料绑定；所有GET前后报告hash不变。3个studio_eval正常GET=404，state/label记N/A。当前完成的无逐项清单正式报告仍投影coverage_unknown；analysis_completion=completed与产品覆盖状态是两项独立事实。",'',
f"正式运行事件共{s['process_totals']['started_ids']}个开始/结束tool_call_id配对，孤立开始/结束均0；{s['process_totals']['end_events_with_nonnegative_duration']}个结束事件有非负耗时，进度投影{s['process_totals']['progress_fields_match_raw_events']}条字段与原事件一致。病历工具参数观测{s['process_totals']['safe_record_args']}/{s['process_totals']['record_tool_starts']}符合白名单；页码8次、关键词6次，仅在内存核有界值，不保存词或患者内容。批量6个行投影（含两次不存在项）的started_at/ended_at/duration_ms字段均存在且与DB相等，不存在项为null；preview.started_at仍为空，不虚构时间。",'',
'病历列表ready_only/ids_only返回12项、ran=yes为10、ran=no为2，身份投影字段和返回计数自洽；原四例在可选集合及ran=yes中，ran=no不含它们。这里只证明本机现有数据的列表投影，不推断全部筛选/权限组合正确。日期/院区/分页字符串等未命中的新增分支不扩大验收。','',
'冻结资产均为legacy结果，未生成author result attention，故提醒分组真实路径记未覆盖；不为补测它而修改冻结资产。前端视觉/弹窗、发布/激活/派生壳写入及新页码字符串分支未验，均不属于这8项登记的当前完成门槛。','',
'## 失败、拒绝与审计','',
'首轮4459ee6d partial：problem和reasoning含未在该问题声明的引用占位符；独立结构检查与issue_invalid_placeholder_or_text一致。合同移除该条并保留已核对条目，显式降级为partial/待人工。第二轮完整成功，不覆盖首轮。8项预取partial保留全部11个未查维度及原缺口；成功后不继续重跑。',
'',f"record_finding共{s['record_finding']['calls']}次、拒绝{s['record_finding']['rejections']}次：{json.dumps(s['record_finding']['error_codes'],ensure_ascii=False)}；未查询/非逐字/未交付拒绝均保留，后续纠正后成功。合同拒绝1次；coverage_incomplete缺reasons共{s['coverage_incomplete_gaps_without_reasons']}条，仍按旧限制如实保留。findings_complete停止审计6份，其他未记录停止码不作推断。",'',
f"本轮模型HTTP attempt共{s['model_totals']['calls']}次，均qwen3.8-27b；禁用模型/端点0、非Qwen0、缺原始端点审计0，实际状态码分布见summary.model_audit。新增派生对象：{json.dumps(s['new_objects'],ensure_ascii=False)}。技能/版本为窗口全库计数，其余按显式run_id统计；父子后代集合等于inventory，无未收录派生运行。",'',
'取证采集器曾在两个独立运行期间错误按inventory末项关联8项preview，输入一致性断言阻止了错误登记；已改为按显式run_id唯一关联，并重查原8项终态和请求，无新增重跑。另一次终态前预取读取未得到尚未持久化的trace，终态后完成核对。属于采集器问题，生产运行和数据未改；见collector-corrections.json。','',
'## 交付与遗留边界','',
'报告、registration-draft及证据目录构成本轮交付；草稿8项均使用当前revision、当前29项dependencies及implementation_hash、当前真实成功run_id，reused_success_run_ids为空；批准字段全部null。schema、报告hash、最终manifest、完整内部病历标识泄露扫描、正式登记字节及Git写入边界另由verify_delivery.py核验。','',
'单次/少量成功不证明稳定率；两例partial不被抹去。clinical_review_status、分类适用性、药师结论未审批；资料缺口、未查维度、材料pending及既有空检索/分页/异常收尾等未覆盖限制不因READY消失。目录外代码hash是外部部署关联，未建立新的逐调用证明协议。正式登记写回、独立批准及发布留待用户审阅。','',
f'STATUS: {verdict}']
report.write_text('\n'.join(lines)+'\n')
common=['本次只验输入、来源、材料、算术和失败语义，不批准临床判断。','当前10运行/8报告，6 completed、2 partial；partial全部保留，不证明所有输入稳定成功。','部署由监听身份、HEAD/字节及用户重启说明外部关联，无逐调用目录hash。','正式登记未改；本草稿approved_by/approved_at为null，不能当作已批准accepted。','只访问8000/本机PG，未验前端视觉、发布/激活、author-result提醒真实路径或字符串页码新增分支。']
specific=[['输入/权限历史负例只局部复用未变owner；没有验收四步创建UI。'],['首轮一个有效子项partial；第二轮原三项输入2 completed+1明确failed。'],['8项材料仍partial，但8个computed逐项复算通过；动态4条选入全部保留，另2次computed未被选入。','缺输入明确missing，预取29/8项分别132/50缺口保留。'],['基本信息4/4首包全交付；总材料仍有2项pending。'],['诊断7/7首包全交付；不证明原文全文查全。'],['完整成功为29项台账complete；8项仍11个维度not_checked/partial。','29项全not_applicable是模型范围判断，不等于逐项完成290个临床维度。'],[f'精确模板当前{len(template)}例完整成功，其中算术定向例不判断临床适当性。','无逐项清单的正式结果仍coverage_unknown。'],[f'当前{len(original)}例完整成功；无当前续读命中，历史续读仅局部佐证。']]
records=[]
for index,b in enumerate(r.BINDINGS):
    records.append(dict(record_id='acceptance:'+b,kind='real_data',entry_ref=snapshot['bindings'][b]['entry_ref'],binding_ref=b,status='passed' if passed[index] else 'pending',code_revision=q.TARGET,implementation_hash=snapshot['bindings'][b]['implementation_hash'],dependencies=snapshot['dependencies'],dataset_ref=report_ref+'#数据集与冻结资产',protocol_ref='tasks/platform-capability/acceptance/catalog-verify.protocol.md',result_ref=report_ref,result_hash=hashlib.sha256(report.read_bytes()).hexdigest(),
        metrics=dict(acceptance_date='2026-10-27',acceptance_round='2026-10-27',dataset_hash=dataset['dataset_hash'],catalog_revision=snapshot['catalog_revision'],dependencies_hash=snapshot['dependencies_hash'],evidence_summary_ref=ev+'/summary.json',binding_evidence_ref=ev+'/binding-evidence.json',snapshot_ref=ev+'/snapshot-before.json',reused_evidence_ref=ev+'/binding-reuse-analysis.json',calculation_evidence_ref=ev+'/calculation-proof.json',prefetch_consistency_ref=ev+'/prefetch-consistency.json',fresh_success_run_ids=fresh[index],reused_success_run_ids=[],evidence_revision=q.TARGET,created_run_ids=[x['run_id'] for x in items],model_calls=s['model_totals']['calls'],model_name='qwen3.8-27b',minimax_calls=0,report_completions=s['report_completions'],citations_verified=s['citations']['passed'],basis_verified=s['basis']['passed'],exact_template_current_complete=len(template),original_read_current_complete=len(original),current_tests_run=0,fingerprint_unchanged=True,reason=reason[index]),limitations=common+specific[index],approved_by=None,approved_at=None))
draft=dict(schema_version='runtime_capability_acceptance_v1_draft',note=f'2026-10-27增量取证；{sum(passed)}/8项限定范围通过，{verdict}；所有成功均为106732c3a当前真实运行，未批准、未写正式登记。',code_revision=q.TARGET,catalog_revision=snapshot['catalog_revision'],dependencies_hash=snapshot['dependencies_hash'],records=records)
draft_path.write_text(json.dumps(draft,ensure_ascii=False,indent=2)+'\n')
print(verdict,'精确模板',len(template),'原文完整成功',len(original),'各项成功数',[len(x) for x in fresh])
