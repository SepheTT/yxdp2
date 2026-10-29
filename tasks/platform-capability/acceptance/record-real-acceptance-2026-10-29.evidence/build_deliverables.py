"""Build evidence-based dispositions. A proven regression prevents registration."""
import safety
import collections,hashlib,json,subprocess
import current as q
r=q.r
read=lambda name:q.read(r.OUT/name)
s=read('summary.json');snap=read('snapshot-before.json');items=read('inventory.json')
assert snap==read('snapshot-after.json')
checks={x['run_id']:read('check-'+x['run_id']+'.json') for x in items}
reports=[x for x in checks.values() if x.get('binding_matches_output')]
complete=[x for x in reports if x['status']=='success' and x['completion']=='completed']
templates=[x for x in complete if x['exact_template']]
originals=[x for x in templates if x['read_original']['calls'] and x['citations'].get('read_original_citations') and not any(e['tool']=='patient_record_read_original' for e in x['tool_errors'])]
old_ids={x['run_id'] for x in items if x['name']=='原版单跑-4459ee6d'}
oldstyle=next(x for x in complete if x['run_id'] in old_ids)
calc=read('calculation-proof.json');prefetch=read('prefetch-consistency.json')
frozen=read('frozen-consistency.json');delivery=read('document-delivery-proof.json')
runtime=read('runtime-path-proof.json');tests=read('unit-tests.json')
contract=read('section-basis-contract-proof.json');diagnosis=read('section-basis-diagnosis.json')
assert contract['only_channel_changed'] and contract['cases'][1]['error_code']=='basis_not_returned_this_run'
batches=[read('batch-'+x['run_id']+'.json') for x in items if x['name'].startswith('正式批量')]
batch_ok=[b for b in batches if b['all_input_matching'] and len(b['items'])==3 and sum(x['status']=='failed' and not x['child_run_id'] and x['error_code']=='workflow_batch_record_unavailable' for x in b['items'])==1 and all(x['status']=='success' and x['analysis_completion']=='completed' for x in b['items'] if x['child_run_id'])]
calculation_ids=[x['run_id'] for x in calc['runs'] if x['calculation_facts_retained'] and checks[x['run_id']].get('completion')=='completed' and x['all_model_selected_calculations_retained']]
def block(name):return next(b['coverage'] for b in oldstyle['coverage']['blocks'] if b['block']==name)
basic,diagnoses=block('record.basics'),block('record.diagnoses')
medications=[x for x in complete if x['ledger']['actual']==29 and x['ledger']['expected']==29 and x['ledger']['status']=='complete' and not any(x['medication_completion'].values())]
fresh=[[x['run_id'] for x in complete],[x['run_id'] for x in batch_ok],calculation_ids,[oldstyle['run_id']] if basic['pending_count']==0 else [],[oldstyle['run_id']] if diagnoses['pending_count']==0 else [],[x['run_id'] for x in medications],[x['run_id'] for x in templates],[x['run_id'] for x in originals]]
passed=[bool(ids) for ids in fresh]
passed[2] &= prefetch['all_same'] and sum(x['computed'] for x in prefetch['runs'])>=8
passed[6]=False
passed[7] &= len(originals)>=3
assert not passed[1] and not passed[6]
assert calc['all_model_selected_calculations_retained']
assert frozen['all_general_inputs_equal'] and frozen['all_material_context_contract_fields_equal']
assert delivery['all_previous_windows_preserved'] and delivery['real_initial_packet_unchanged']
assert read('context-consistency.json')['all_contexts_and_contracts_equal']
assert tests['successful'] and tests['failures']==tests['errors']==0
reasons=[f"{s['bindings_ok']}/{s['report_count']}份报告宿主绑定一致，{len(complete)}份success/completed。",
 '两轮各一例partial；均出现已交付整节依据误拒绝，没有同轮两个有效子项均completed的成功。',
 f"预取{sum(x['computed'] for x in prefetch['runs'])}项computed回源/独立复算通过；动态选入{calc['total_model_selected_calculations']}条、最终保留{calc['total_calculation_facts_retained']}条，payload匹配实际交付。",
 f"首包{basic['delivered_count']}/{basic['expected_count']}，pending=0，原版报告completed。",
 f"首包{diagnoses['delivered_count']}/{diagnoses['expected_count']}，pending=0，原版报告completed。",
 f"{len(medications)}份29项台账complete，缺失/多余/重复及行/维度not_checked均0。" if medications else '本轮29项台账均无漏项，但没有完整成功样例，未查条目/维度按实保留。',
 f"精确模板{len(templates)}例完整成功；但同模板两次误拒绝已交付整节依据，存在已证实正确性回归，不能续签。",
 f"{len(originals)}例完整成功，均有成功原文读取和核实引用。"]
verdict=f"NOT READY；READY {sum(passed)}/8，NOT READY {8-sum(passed)}/8"
r.dump('binding-evidence.json',[dict(binding_ref=b,conclusion='READY' if ok else 'NOT READY',fresh_success_run_ids=ids,reused_success_run_ids=[],reason=why,code_revision=q.TARGET) for b,ok,ids,why in zip(r.BINDINGS,passed,fresh,reasons)])
formal=r.ROOT/'backend/app/services/runtime_capability_acceptance.json'
expected=subprocess.check_output(['git','show',q.TARGET+':'+str(formal.relative_to(r.ROOT))],cwd=r.ROOT)
assert formal.read_bytes()==expected
r.dump('registration-disposition.json',dict(written=False,reason='已证实运行回归，续签前提不成立，不能声称stale为0。',code_revision=q.TARGET,formal_sha256=hashlib.sha256(expected).hexdigest(),formal_unchanged=True,ready_count=sum(passed),not_ready_count=8-sum(passed),approved_by_not_reassigned=True))
report=r.OUT.with_suffix('.md');window=read('window.json');dataset=read('dataset.json')
lines=['# 病历能力增量重新取证（2026-10-29）','',f'**{verdict}。** 当前SHA `{q.TARGET}`。真实重放发现回归，不满足无实质影响的续签前提；正式登记保持原字节，stale不能归零。各项READY仅指该能力已核的平台输入、材料、来源、算术或原文合同，不批准临床判断。','','## 每项结论','','| binding | 结论 | 依据 |','|---|---|---|']
for b,ok,why in zip(r.BINDINGS,passed,reasons):lines.append(f"| `{b}` | {'READY' if ok else 'NOT READY'} | {why} |")
lines+=['','## 阻断回归与因果链','',
'P1，直接阻断本次续签。#1223（76021775c）在deep_agent_tool_runtime_service.py:2505给search-only版本扩展read_skill_kb_section；:2659按该通道生成宿主receipt。旧RecordSkillInput/skill_loop_v1的HostReceiptRegistry.windowed_delivery=False，而patient_record_result_contract.py:287的_REFERENCE_CHANNELS未包含该通道，:309-312即使receipt存在、同run、同registry也会拒绝。',
'真实运行4bcc109c-ae37-40a5-a6e6-4c64e966d604与27b98fa4-ecdc-47d7-a724-5b2e3f1c4110均有basis_not_returned_this_run；被拒问题的依据已在material_supplement_delivery出现。第二轮被拒问题唯一依据的首次实际交付工具就是read_skill_kb_section。source_ref仅落hash，最终原始模型引用、拒绝路径和交付来源在内存交叉核对，见section-basis-diagnosis.json。',
'section-basis-contract-proof.py使用生产HostReceiptRegistry与_basis_ref做同输入合成对照，仅更换channel：search_skill_kb通过，read_skill_kb_section被拒。该对照无模型/配置文件/数据库写入，证明通道拒绝原因；不冒充真实验收。第一轮另有未声明占位符，第二轮的唯一依据误拒绝独立复现，不能全归因于模型。',
'已确认确定性通道不一致，停止第三轮批量重试。最小后续方向：在另行授权的修复中，使旧病历轨整节来源登记、实际交付与依据校验使用一致的通道合同，并保留未交付/跨run引用拒绝；修复后原输入重放。本轮禁止修改生产逻辑，因此只保存阻断证据。',
'现有单测通过没有覆盖这个旧病历轨组合；真实失败和生产校验器对照优先于单测通过结论。','','## 差异与增量方法','',
 f"对照上次验收代码 `{q.PREVIOUS}` 至 `{q.TARGET}`：完整29项指纹依赖中3项变化，分别为tool_runtime/registry.py、document_section_organize.py、user_table_review.py。#1207首父到61420beaa1bfc95d3bd2af370c539441371b921c已修改registry和user_table_review，首次触发8项共同指纹失效；后续文档蒸馏表格状态检查又改变指纹。change-impact.json保存逐依赖Git对象和hash对照。",
 '#1207确实修改共享运行路径，但当前冻结资产经生产declaration验证均无decision声明，评分分支未激活，未调用submit_decision_inputs、未产出decision。user_table_review属于表格批量，document_section_organize属于文档蒸馏输入，本次病历路径不走。核心病历材料/计算/引用owner未变，owner-hashes.json分列变化与未变owner。',
 f"#1223是当前真实可达的变化，本轮实际调用read_skill_kb_section共{sum(x['read_skill_kb_section_calls'] for x in runtime['runs'])}次；普通技能重复收尾分支要求无record_input且非病历绑定，不适用于这些运行。不能只按无影响刷新hash。",
 '沿用[上轮报告](record-real-acceptance-2026-10-28b.md)及.evidence脚本，原四例、冻结资产和请求不变：三项正式批量、粘连时刻算术、原版预览、29项用药材料和8项预取计算。至少一个当前完整成功；精确模板/原文工具各至少三个success/completed且证据通过。当前成功不复用历史计数；所有尝试保留，partial不计完整成功。',
 'Now：当前证据、回归定位、单测和原脚本复检。Later：另行授权修复后复验及续签；临床药师复核和未命中分支。Not needed：本轮生产修复、资产变更、部署或大规模基准。已读AGENTS、开发指南、技能创建协议、能力来源索引和目录验收协议；本次不创建/迁移/改接线skill，新增接线确认N/A。开发指南所链goal-2026-10-16.md不存在，以现行AGENTS及实际owner为准。','','## 代码、服务与模型归属','',
 f"分支chore/capability-reproof-c666，初始干净；工作区和主检出HEAD均为{q.TARGET}。{len(snap['runtime_code_hashes'])}个依赖/额外运行文件的工作区、主检出、目标Git对象字节一致；前后目录、依赖、冻结资产状态/snapshot_digest和监听PID/cwd一致。进程启动时间查询被环境拒绝，无法独立确认所有已载入模块版本；目录hash与当前实际行为另作外部关联，无逐调用目录hash。未重启或部署。",
 f"catalog_revision=`{snap['catalog_revision']}`；dependencies_hash=`{snap['dependencies_hash']}`。PG取证窗口：{window['start']} 至 {window['end']}。",
 f"显式run_id模型HTTP尝试共{s['model_totals']['calls']}次，全部平台路由qwen3.8-27b。禁用模型/端点、非Qwen、缺原始端点审计均0，未改路由。",
 '取证进程env -i并清空继承环境；敏感文件、外网、工作区外写入门禁开启。仅访问127.0.0.1:8000及指定PG，所有取证SQL先SET TRANSACTION READ ONLY；API复用已有本机调试身份，不读取令牌。只正常运行及派生审计写库，不修改病历/资料/技能/版本。原文、真实病历ID、引用内容只在内存核验，落盘白名单摘要/hash。','','## 数据集与冻结资产','',
 f"dataset_hash=`{dataset['dataset_hash']}`，原四例版本/file hash和摘要重算一致。完整身份从原仓库外数据集在内存读取，仅落版本前8位。",'','| 版本前缀 | 来源 | record_hash |','|---|---|---|']
for x in dataset['records']:lines.append(f"| {x['version_prefix']} | {x['source_kind']} | `{x['record_hash']}` |")
lines+=['','沿用原版ff216cd0…/d204445a…（archived，管理员preview）、预取2b37e769…/fe86e2d3…（未发布preview）、原文/算术2b37e769…/43a8eb7b…（正式）、批量子项e6464651…/ae9587b5…和壳26048a75…/68076410…（正式）。状态和snapshot_digest前后及上轮一致，不恢复归档、不发布或新增资产。inventory保存source_run_id、请求SHA256、尝试序号和当前SHA。','','## 每次真实运行','','| run_id | 用途/尝试 | 版本前缀 | 状态/完成度 | 引用通过 |','|---|---|---|---|---|']
for it in items:
 x=checks[it['run_id']];cit=x.get('citations',{});ratio=f"{cit.get('passed',0)}/{cit.get('total',0)}" if cit else 'N/A'
 lines.append(f"| `{it['run_id']}` | {it['name']} / {it.get('attempt',1)} | {x.get('version_prefix') or '—'} | {x['status']}/{x.get('completion') or '父运行'} | {ratio} |")
lines+=['',f"合计{s['run_count']}运行/{s['report_count']}报告，完成度{json.dumps(s['report_completions'],ensure_ascii=False)}。父success不抵消子项partial/failed。批量原三项顺序/绑定均3/3，不存在项failed/workflow_batch_record_unavailable且无子运行。",'','## 计算、来源、材料和失败语义','',
 f"病历引用{s['citations']['passed']}/{s['citations']['total']}、保留依据{s['basis'].get('passed',0)}/{s['basis'].get('total',0)}核验通过：同记录/同run、逐字、实际交付范围及citation_eligible。此处只统计最终保留依据，不能掩盖前述被误拒绝的引用。{s['consistent_blocks']}/{s['material_blocks']}材料块expected=delivered+pending，所有GET前后报告hash不变。",
 f"预取computed={sum(x['computed'] for x in prefetch['runs'])}，回源核字面、单位、体重/频次并独立复算。动态computed={calc['total_computed_tool_returns']}，missing={calc['total_missing_tool_returns']}；模型选入{calc['total_model_selected_calculations']}，最终保留{calc['total_calculation_facts_retained']}，未选入{calc['successful_tool_calculations_not_selected']}，选入状态未知{calc['computed_selection_unknown']}。payload同时匹配tool_return与actual-send；来源范围来自宿主，datetime/Decimal独立复算。computed不等于模型选入或报告保留。",
 f"general_input及material/kb/context/contract字段{len(frozen['runs'])}/{len(frozen['runs'])}与上次相等，整快照一致{sum(x['whole_snapshot_equal'] for x in frozen['runs'])}/{len(frozen['runs'])}。预取双hash和去跨run fact_ids的确定性结果相同；真实首包区间/页码/原文hash{len(delivery['real_runs'])}/{len(delivery['real_runs'])}一致，全部当前实际交付区间回源有效。",
 '冻结路径为RecordSkillInput/skill_loop_v1或run_record_agent预取轨，未走bound_document/DocumentDelivery，其actually_sent快照N/A；不能冒用material事件。未变DocumentDelivery owner的7组合成交付差分均一致，不计真实成功。上下文3组/QFO合同2组在同一真实只读快照比较一致，只剥离FOR SHARE，不证明锁、并发、真实全局策略或普通聊天回答。',
 f"record_finding调用{s['record_finding']['calls']}，拒绝{s['record_finding']['rejections']}：{json.dumps(s['record_finding']['error_codes'],ensure_ascii=False)}。coverage_incomplete缺reasons共{s['coverage_incomplete_gaps_without_reasons']}条，按实保留为限制；29项台账complete不等于290个临床维度全部判断通过，not_applicable仍是模型范围判断。partial及not_checked原因见partial-diagnosis.json。",'','## 单测与登记复检','',
 '单测与真实运行分开。12模块原样输出见unit-tests.log，跳过项为历史病历录制包缺失，不计通过。首次测试驱动在套件加载前被敏感文件门禁拒绝，0项执行；随后只在测试进程设置合成JWT值，未读取真实密钥，未改生产配置。最终结果：','','```text']
lines+=(r.OUT/'unit-tests.log').read_text().splitlines()[-5:]
lines+=['```','',f"用户指定stale_acceptance.py在工作区配置隔离后原样执行，exit=0；前后stale均为{len(read('stale-after.json')['stale_bindings'])}项，与指定8项一致，绑定hash均匹配真实API。检查器正常执行，但未达到stale=0；不能将exit=0表述为验收通过。原输出见stale-after.json.raw_stdout。",'', 'runtime_capability_acceptance.json保持与c666ecbc8 Git对象字节一致。真实回归未解决，不将旧审批迁移到当前SHA；用户指定approved_by标签须在通过后沿用，本轮不填写新审批。','', '只新增本报告/.evidence；正式登记、生产逻辑、主检出和frontend/node_modules未改。不提交、不推送、不部署。少量成功不证明稳定成功率；未验前端、发布/激活、临床适用性、性能、锁并发及未命中分支。','','verdict: '+verdict]
report.write_text('\n'.join(lines)+'\n')
print(verdict,'；正式登记保持原字节。')
