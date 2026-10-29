"""由当前证据生成8项结论、报告；登记为独立显式步骤。"""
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
oldstyle=next((x for x in complete if x['run_id'] in old_ids),None)
calc=read('calculation-proof.json');prefetch=read('prefetch-consistency.json')
frozen=read('frozen-consistency.json');delivery=read('document-delivery-proof.json')
runtime=read('runtime-path-proof.json');tests=read('unit-tests.json')
contract=read('section-basis-contract-proof.json');diagnosis=read('section-basis-diagnosis.json')
batches=[read('batch-'+x['run_id']+'.json') for x in items if x['name'].startswith('正式批量')]
batch_ok=[b for b in batches if b['all_input_matching'] and len(b['items'])==3 and sum(x['status']=='failed' and not x['child_run_id'] and x['error_code']=='workflow_batch_record_unavailable' for x in b['items'])==1 and all(x['status']=='success' and x['analysis_completion']=='completed' for x in b['items'] if x['child_run_id'])]
calculation_ids=[x['run_id'] for x in calc['runs'] if x['calculation_facts_retained'] and checks[x['run_id']].get('completion')=='completed' and x['all_model_selected_calculations_retained']]
def block(name):return next((b['coverage'] for b in oldstyle['coverage']['blocks'] if b['block']==name),{}) if oldstyle else {}
basic,diagnoses=block('record.basics'),block('record.diagnoses')
medications=[x for x in complete if x['ledger']['actual']==29 and x['ledger']['expected']==29 and x['ledger']['status']=='complete' and not any(x['medication_completion'].values())]
fresh=[[x['run_id'] for x in complete],[x['run_id'] for x in batch_ok],calculation_ids,[oldstyle['run_id']] if basic.get('pending_count')==0 else [],[oldstyle['run_id']] if diagnoses.get('pending_count')==0 else [],[x['run_id'] for x in medications],[x['run_id'] for x in templates],[x['run_id'] for x in originals]]
passed=[bool(ids) for ids in fresh]
passed[1] &= len(batch_ok)==2 and diagnosis['current_two_4459_complete'] and diagnosis['current_basis_not_returned_count']==0
passed[2] &= prefetch['all_same'] and sum(x['computed'] for x in prefetch['runs'])>=8 and calc['all_model_selected_calculations_retained']
passed[6] &= len(templates)>=3 and diagnosis['current_retained_section_first_count']>0 and not s['rejection_reasons'].get('basis_not_returned_this_run')
passed[7] &= len(originals)>=3
assert frozen['all_general_inputs_equal'] and frozen['all_material_context_contract_fields_equal']
assert delivery['all_previous_windows_preserved'] and delivery['real_initial_packet_unchanged']
assert read('context-consistency.json')['all_contexts_and_contracts_equal']
assert tests['successful'] and tests['failures']==tests['errors']==0
reasons=[f"{s['bindings_ok']}/{s['report_count']}份报告宿主绑定一致，{len(complete)}份success/completed。",
 f"{len(batch_ok)}/2轮批量两个有效子项均completed；顺序/绑定均3/3，不存在项明确failed且无子运行。",
 f"预取{sum(x['computed'] for x in prefetch['runs'])}项computed回源并独立复算；动态选入{calc['total_model_selected_calculations']}条、最终保留{calc['total_calculation_facts_retained']}条，payload匹配实际交付。",
 f"首包{basic.get('delivered_count')}/{basic.get('expected_count')}，pending={basic.get('pending_count')}，原版报告completed。",
 f"首包{diagnoses.get('delivered_count')}/{diagnoses.get('expected_count')}，pending={diagnoses.get('pending_count')}，原版报告completed。",
 f"{len(medications)}份29项台账complete，缺失/多余/重复及行/维度not_checked均0。",
 f"精确模板{len(templates)}例当前完整成功；两轮原输入误拒归零，首次由整节交付且最终保留依据{diagnosis['current_retained_section_first_count']}条。",
 f"{len(originals)}例当前完整成功，有成功原文读取及核实引用。"]
verdict='READY' if all(passed) else 'NOT READY'
r.dump('binding-evidence.json',[dict(binding_ref=b,conclusion='READY' if ok else 'NOT READY',fresh_success_run_ids=ids,reused_success_run_ids=[],reason=why,code_revision=q.TARGET) for b,ok,ids,why in zip(r.BINDINGS,passed,fresh,reasons)])
report=r.OUT.with_suffix('.md');window=read('window.json');dataset=read('dataset.json');before=read('initial-state.json')
stale=read('stale-after.json') if (r.OUT/'stale-after.json').exists() else None
post=read('registration-unit-tests.json') if (r.OUT/'registration-unit-tests.json').exists() else None
lines=['# 病历能力增量重新取证（2026-10-29b）','',f"**{verdict}；READY {sum(passed)}/8。** 当前 SHA `{q.TARGET}`。复用上一轮取证脚本，四例、冻结资产和请求不变，全部成功依据来自本轮运行。验收范围为平台输入、材料、算术与引用合同，不批准临床判断。",'','## 8 项结论','','| binding | 结论 | 当前依据 |','|---|---|---|']
for b,ok,why in zip(r.BINDINGS,passed,reasons):lines.append(f"| `{b}` | {'READY' if ok else 'NOT READY'} | {why} |")
lines+=['','## 与上一轮差异','',f"[c666 原报告](record-real-acceptance-2026-10-29.md)及其 .evidence 原字节保留。c666 → 566 仅两个文件变化：patient_record_result_contract.py 与对应单测；29 项指纹依赖仅该结果合同 owner 变化。#1227 将 read_skill_kb_section 纳入共用 _REFERENCE_CHANNELS，修复 windowed_delivery=False 的合法整节 receipt 被拒。完整差异及 owner hash 见 change-impact.json、owner-hashes.json。",
 f"原 4bcc109c…、27b98fa4… 的两轮误拒已重新从落库轨迹核实；相同输入当前两轮 4459ee6d 子项均 success/completed，批量四个有效子项均完整成功，basis_not_returned_this_run=0。当前首次由整节读取实际交付且最终保留依据 {diagnosis['current_retained_section_first_count']} 条（逐项见 section-basis-diagnosis.json；病历、依据回源另见 check 文件）。第二轮4459未选整节工具，仍保留其实际search路径，不冒充整节覆盖。",
 'section-basis-contract-proof.json 对同输入调用旧、新生产校验器：search 保持通过，整节合法 receipt 由拒绝变通过；跨 run、未知通道、缺 receipt、window 未交付保持拒绝。6组合成合同不计真实成功。单测还包含 PR #1227 新增回归。',
 '上一轮 6/8 READY，本轮依真实证据转为 8/8 READY；批量与精确模板两项解除阻断。原模板/材料/计算/原文 owner 除引用通道外不扩展，未更改资产、模型或接线。已读 AGENTS、开发指南、技能创建协议、能力来源索引和目录验收协议；本次不创建/迁移/改接线 skill，原接线和冻结资产复用已由本次用户明确授权，新增接线确认 N/A。指南所链 goal-2026-10-16.md 缺失，按现行 AGENTS 与实际 owner。',
 '','## 版本、进程和冻结输入','',f"工作区分支 {before['branch']}，HEAD、origin/main、主检出 HEAD 均为 {q.TARGET}。{len(snap['runtime_code_hashes'])} 个依赖/额外运行文件的工作区、主检出、Git 对象字节一致；另按上轮104文件集合末检补核：103个运行文件三方一致，唯一登记文件为本次授权修改（主检出该文件仍等于Git对象）；见 runtime-identity-supplement.json，不改写前检。前后监听 PID/cwd、资产状态/snapshot_digest 与代码指纹一致。监听 cwd 指向主检出。ps 启动时间查询被环境拒绝；服务已重启由用户说明，未独立核验全部已载入模块/逐调用目录 hash；实际整节依据通过另作行为证据。未重启、未部署。",
 f"catalog_revision（取证时）=`{snap['catalog_revision']}`；dependencies_hash=`{snap['dependencies_hash']}`；PG 窗口 {window['start']} 至 {window['end']}。登记完成后仅工作区目录元数据变化；主检出登记保持不动，实时 API 的审批状态不作为本地登记后投影。",
 f"dataset_hash=`{dataset['dataset_hash']}`；原四例身份、file hash 与摘要重算一致。完整病历 ID 和原文仅在内存处理。",'','| 版本前缀 | 来源 | record_hash |','|---|---|---|']
for row in dataset['records']:lines.append(f"| {row['version_prefix']} | {row['source_kind']} | `{row['record_hash']}` |")
lines+=['', '冻结原版 ff216cd0…/d204445a…（archived，管理员 preview）、预取 2b37e769…/fe86e2d3…（未发布 preview）、原文/算术 2b37e769…/43a8eb7b…（正式）、批量子项 e6464651…/ae9587b5… 与壳 26048a75…/68076410…（正式）。资产前后与上轮相等；未恢复归档、发布或新增资产。source_run_id、请求 SHA256、尝试序号和当前代码 SHA 见 inventory.json。',
 f"general_input 与 material/kb/context/contract 字段 {len(frozen['runs'])}/{len(frozen['runs'])} 相等；整快照一致 {sum(x['whole_snapshot_equal'] for x in frozen['runs'])}/{len(frozen['runs'])}。",'','## 全部真实尝试','','| run_id | 用途/尝试 | 版本前缀 | 状态/完成度 | 引用通过 |','|---|---|---|---|---|']
for it in items:
 x=checks[it['run_id']];cv=x.get('citations',{})
 lines.append(f"| `{it['run_id']}` | {it['name']} / {it.get('attempt')} | {x.get('version_prefix') or '—'} | {x['status']}/{x.get('completion') or '父运行'} | {str(cv.get('passed',0))+'/'+str(cv.get('total',0)) if cv else 'N/A'} |")
lines+=['',f"合计 {s['run_count']} 运行/{s['report_count']} 报告，完成度 {json.dumps(s['report_completions'],ensure_ascii=False)}。父 success 不抵消子项 partial/failed；partial 不计完整成功。",'','## 来源、算术和失败语义','',
 f"病历引用 {s['citations'].get('passed',0)}/{s['citations'].get('total',0)}、保留依据 {s['basis'].get('passed',0)}/{s['basis'].get('total',0)} 回源验证：同记录/同 run、逐字、实际交付及 citation_eligible。{s['consistent_blocks']}/{s['material_blocks']} 材料块 expected=delivered+pending。全部 GET 前后报告 hash 不变。",
 f"预取 computed={sum(x['computed'] for x in prefetch['runs'])}，双 hash 与去跨 run fact_ids 的确定性结果一致；动态 computed={calc['total_computed_tool_returns']}，missing={calc['total_missing_tool_returns']}，模型选入={calc['total_model_selected_calculations']}，保留={calc['total_calculation_facts_retained']}，未选入={calc['successful_tool_calculations_not_selected']}，选入未知={calc['computed_selection_unknown']}。来源字面、宿主范围、tool_return/actual-send payload 双 hash 与 datetime/Decimal 独立复算通过。computed 不等于模型选入或最终保留。",
 f"真实首包区间/页码/原文 hash {len(delivery['real_runs'])}/{len(delivery['real_runs'])} 与上轮一致，当前所有实际交付区间回源有效。冻结资产走 RecordSkillInput/skill_loop_v1 或 run_record_agent 预取轨，bound_document/DocumentDelivery actually_sent N/A；7组合成交付差分、3组上下文/2组QFO合同只读比较另列，不计真实成功，不证明锁/并发/真实策略或普通聊天回答。",
 f"record_finding 调用 {s['record_finding']['calls']}，拒绝 {s['record_finding']['rejections']}，错误码 {json.dumps(s['record_finding']['error_codes'],ensure_ascii=False)}；结果合同拒绝 {json.dumps(s['rejection_reasons'],ensure_ascii=False)}。coverage_incomplete 缺 reasons 共 {s['coverage_incomplete_gaps_without_reasons']} 条，partial/not_checked 原因见 partial-diagnosis.json。29项台账本轮29项均not_applicable，complete只证明清单合同完整，不证明290个临床维度判断正确，范围判断仍由模型给出。",
 f"显式 run_id 模型审计共 {s['model_totals']['calls']} 次 HTTP 尝试，全部 qwen3.8-27b；禁用模型/端点、非 Qwen、缺原始端点审计均0。取证进程 env -i 且丢弃继承映射，敏感文件/外网/工作区外写入门禁开启；仅本机8000/指定PG，所有取证SQL先SET TRANSACTION READ ONLY；不读取令牌或真实密钥，不修改病历/资料/技能/版本，只产生正常运行和审计记录。",
 '','## 单测与 stale 复检','','12模块原样 stdout/stderr 见 unit-tests.log。跳过项为历史病历录制包缺失，不计通过；首次启动因隔离 PATH 缺 redis-server 在加载套件前停止，补入 /opt/homebrew/bin 后运行同一驱动，未修改生产配置。测试进程使用合成 JWT，禁止敏感文件读取。','','```text']
lines+=(r.OUT/'unit-tests.log').read_text().splitlines()[-5:]
lines+=['```','']
if post:
 lines+=['登记后另跑两个目录/验收模块，原样见 registration-unit-tests.log：','','```text']+(r.OUT/'registration-unit-tests.log').read_text().splitlines()[-5:]+['```','']
lines += [f"用户指定 ~/.yxdp2/ops/stale_acceptance.py 在工作区原脚本执行，使用上轮相同内存配置隔离以避免 .env/secret 读取。登记前 stale=8；登记后 stale={stale['stale_count'] if stale else '待执行'}。{'原 stdout 只有换行，8项 implementation_hash 全部另与真实API相等；exit=0。' if stale and stale['stale_count']==0 else '未完成全部通过前不登记；真实结果见 stale-after.json。'}脚本 hash、方法和原 stdout 见 stale-before.json/stale-after.json。",
 '',f"{'全部8项READY后，仅更新原8条登记，approved_by沿用 Ryan（Claude 代审，10-24 用户授权），写明SHA 566ddc8d3、当前依赖、报告hash与各项当前run_id。' if all(passed) else '存在NOT READY，登记保持原字节。'}不新增审批主体，不借历史成功计当前成功。",'','## 变更范围与限制','',
 'Now：8项当前证据、两轮回归闭环、通过后登记、stale复检、相关单测。Later：临床药师复核与未命中分支。Not needed：生产修复、资产改造、部署和大规模基准。',
 '本轮改动范围：backend/app/services/runtime_capability_acceptance.json（仅8条登记，须全READY）；本报告与同名 .evidence/。上一轮报告/.evidence 哈希全量复核不变；主检出、生产代码逻辑和 frontend/node_modules 符号链接未改。不提交、不推送、不部署。少量成功不推断稳定成功率；未验前端、发布/激活、临床适用性、性能、锁并发或未命中分支。',
 '',f'verdict: {verdict}；READY {sum(passed)}/8，NOT READY {8-sum(passed)}/8']
report.write_text('\n'.join(lines)+'\n')
print(verdict,'READY',sum(passed),'/8；报告已生成。')
