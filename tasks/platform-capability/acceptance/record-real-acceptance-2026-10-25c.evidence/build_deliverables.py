"""从当前脱敏证据生成与上一轮同结构的中文报告和未批准草稿。"""
import safety
import collections,hashlib,json,subprocess
import reproof as r

def read(n):return json.loads((r.OUT/n).read_text())
summary=read('summary.json');before=read('snapshot-before.json');after=read('snapshot-after.json')
assert before==after and before['code_revision']=='779a3f2e3a2635be4af210d1ba811d8304cc62b6'
items=read('inventory.json');checks={it['run_id']:read('check-'+it['run_id']+'.json') for it in items}
for it in items:
 if 'origin' in it and 'status_at_adoption' not in it:it['status_at_adoption']=it.get('status')
 it['status']=checks[it['run_id']]['status'];it['analysis_completion']=checks[it['run_id']].get('completion')
r.dump('inventory.json',items)
reports=[d for d in checks.values() if d.get('binding_matches_output')]
byname={it['name']:checks[it['run_id']] for it in items};decs={d['run_id']:d for d in read('frozen-declarations.json')}
template=dict(id='check_one_record',version=1,variant='general_record_check')
general=[d for d in reports if decs[d['run_id']]['template']==template]
completed=[d for d in general if d['status']=='success' and d['completion']=='completed']
original_success=[d for d in completed if d['read_original']['calls']>0 and d['citations'].get('read_original_citations',0)>0 and not any(e['tool']=='patient_record_read_original' for e in d['tool_errors'])]
assert len(completed)>=3 and len(original_success)>=3
assert all(d['status']=='success' and not d['citation_failures'] and d['basis'].get('total',0)==d['basis'].get('passed',0) for d in reports)
assert all(all(b['consistent'] for b in d['coverage']['blocks']) for d in reports)
assert all(d['limits']['formula_matches'] and d['limits']['independent_bound_parse_chars_match'] for d in reports)
material=[byname['材料计算-7e68b798'],byname['材料计算-ddacf3e9']]
computed=[x for d in material for x in d['computations'] if x['status']=='computed'];assert len(computed)==8 and all(x['verified'] for x in computed)
assert all(not any(d['ledger'][k] for k in ('missing','extra','duplicates')) and d['ledger']['actual']==d['ledger']['expected'] for d in material)
original=byname['原版单跑-4459ee6d'];assert original['completion']=='completed'
def block(name):return next(b['coverage'] for b in original['coverage']['blocks'] if b['block']==name)
basic=block('record.basics');diagnosis=block('record.diagnoses')
assert basic['pending_count']==diagnosis['pending_count']==0
batch=read('batch.json');calc=read('calculation-proof.json');tests=read('calculation-tests.json');gaps=read('gaps-tests.json')
assert tests['passed'] and tests['tests_run']==16 and gaps['passed'] and gaps['tests_run']==8
assert batch['all_input_matching'] and len(batch['items'])==3 and len(batch['children'])==2
assert batch['items'][1]['status']=='failed' and batch['items'][1]['error_code']=='workflow_batch_record_unavailable'
assert all(x['status']=='success' for x in batch['children'])
assert calc['total_model_selected_calculations']==3 and calc['all_model_selected_calculations_retained']
assert calc['calculation_rejections']==0 and calc['calculation_refs_from_host']==0
assert summary['model_totals']['calls']>0 and all(summary['model_totals'][k]==0 for k in ('minimax_calls','non_qwen_calls','missing_raw_endpoint'))
assert read('assets-observed.json')==read('assets-after.json')
assert read('stale-before.json')['stale_bindings']==read('stale-after.json')['stale_bindings']==sorted(r.BINDINGS)
fresh=[
 [d['run_id'] for d in reports if d['completion']=='completed'],[batch['run_id']],
 [material[1]['run_id']],[original['run_id']],[original['run_id']],[material[0]['run_id']],
 [d['run_id'] for d in completed],[d['run_id'] for d in original_success]]
reasons=[
 f"{len(reports)}/{len(reports)} 份报告与冻结病历绑定一致；{sum(d['completion']=='completed' for d in reports)} 份 completed。",
 f"三项顺序和输入 3/3 一致；条目 {batch['counts']['success']} success / {batch['counts']['partial']} partial / {batch['counts']['failed']} failed；两子报告 completed。",
 '精确材料声明的 8/8 项 computed 保留并独立复算；补充真实 calc_ 3/3 模型选入事实保留、宿主绑定及实际交付通过。',
 f"原版首包 {basic['delivered_count']}/{basic['expected_count']} 完整交付，报告 completed。",
 f"原版首包 {diagnosis['delivered_count']}/{diagnosis['expected_count']} 完整交付，报告 completed。",
 f"台账 {[d['ledger']['actual'] for d in material]} 与预期一致，缺失/多余/重复均 0；首例 completed。",
 f"冻结精确模板 {len(general)} 例，{len(completed)} 例 success / completed。",
 f"{len(original_success)} 个 completed 运行真实读取成功且引用通过，另核到长页续读引用。"]
r.dump('binding-evidence.json',[dict(binding_ref=b,conclusion='passed',fresh_success_run_ids=ids,reason=reason) for b,ids,reason in zip(r.BINDINGS,fresh,reasons)])
report=r.OUT.parent/'record-real-acceptance-2026-10-25c.md';draft_path=r.OUT.parent/'record-real-acceptance-2026-10-25c.registration-draft.json'
ev=r.OUT.relative_to(r.ROOT).as_posix();ref=report.relative_to(r.ROOT).as_posix();window=read('window.json');dataset=read('observed-dataset.json')
call_counts=collections.Counter()
for x in summary['model_audit']:call_counts[x['run_id']]+=x['calls']
adopted=[x['run_id'] for x in items if x.get('origin')];created=[x['run_id'] for x in items if not x.get('origin')]
lines=['# 病历能力主干增量重新取证（2026-10-25c）','','## 结论','',
 '**8 项通过本轮限定范围登记取证，READY，等待独立审阅与批准。** 正式登记未修改；草稿 approved_by / approved_at 均为 null。通过指绑定、材料、来源、算术和失败语义，不批准临床判断。','',
 '**计算保留口径：** 8/8 项预取 computed 在 deterministic_checks 中保留并独立复算；模型实际选入的 3/3 条 calc_ 事实在最终 facts 中保留，来源等于宿主绑定，计算 payload hash 同时匹配工具返回与 actual-send，独立复算通过。全轮动态工具成功返回 6 次，其中 3 次未被模型选入最终报告，因此不能称“所有生成的计算都进入 facts”。两份批量子报告的完整原始模型输出未选择 calc_，合同无拒绝，不能归因为计算事实被合同删除。','',
 '| binding | 结论 | 本轮真实依据 |','|---|---|---|']
for b,reason in zip(r.BINDINGS,reasons):lines.append(f'| `{b}` | 通过 | {reason} |')
lines+=['','## 目标与边界','',
 '目标：在主干 779a3f2e3（#1144）按 2026-10-25b 的流程与格式，对失效的 8 项登记重新取证。完成条件：每项至少一例当前真实成功；精确模板及原文工具各至少三例当前成功；计算事实保留、宿主来源绑定及独立复算；前后指纹一致；只交付未批准草稿。Now 为本次增量取证；Later 为临床复核和未覆盖分支；Not needed 为后端修复、资产修改、新技能、正式登记、发布或扩大评测。','',
 '已读 AGENTS.md、开发指南、技能创建协议、能力来源索引、catalog-verify.protocol.md 以及上一轮报告/草稿/全部直接证据文件。当前不创建、修改或接线技能，沿用既有冻结资产；新接线设计与生产文件实现审批 N/A。指南指向的 tasks/skill-framework-v2/goal-2026-10-16.md 在本检出缺失，未据此推断能力。','',
 '仅访问本机 127.0.0.1:8000 和指定 pharmacy_review；所有 SQL 事务首先 SET TRANSACTION READ ONLY。未读取任何 .env、凭据/token/key 文件或真实环境变量，未运行 env/printenv，无 SSH/SCP。取证 Python 有敏感文件、外网和工作区外写入门禁；stale_acceptance.py 用 backend/.venv/bin/python，以纯内存 CatalogOnlySettings 替换配置加载后执行，未调用实际 get_settings。合成测试禁止全部网络、使用合成配置，不启动数据库或 Redis。','',
 '未改 backend/、正式登记、已有技能/版本/病历/资料/用户数据，未触碰 PPI 表格技能 963721a2 / b28d80d2。新启动仅正常试跑及其派生审计对象；4 个用户既有复跑只观察取证，未取消。无 commit/push。','',
 '## 变化影响分析与缩减依据','',
 '上一轮取证 revision 为 383e1e6be；#1143（020b84001）登记上一轮结果，#1144 相对其修改结果合同、material_blocks/skill_input.py、创作提示及对应单测。目录 29 项依赖中只有 patient_record_result_contract.py 改变。change-impact.json 记录当前 HEAD、服务主检出及上一轮逐文件字节对照；另记录相对 020b84001 的完整 backend 文件变动清单。','',
 '计算事实的 record_refs 取宿主绑定；模型显式不同来源只记 calculation_refs_from_host，仍通过原回执、范围和 actual-send 闸门。calculation_source_binding_mismatch 已移除；占位改为 <source_ref>，notes/gaps 明示已查无记载的去处。因此当前真实报告、引用、计算和每 binding 的成功均重新核验。输入/权限/容量拒绝、取消、原文非法页与读取前守卫的局部 owner 未变，仅复用对应旧局部证据，不复用旧 completed 或旧模型调用证明。','',
 f"previous-evidence-read-receipt.json 记录上一轮 {len(read('previous-evidence-read-receipt.json'))} 个直接证据文件的读取 hash；reused-evidence.json 逐项列来源、run_id、复用理由与边界。缺 gaps 相邻边界本轮合成测试 8/8；计算绑定定向测试 16/16，包含错误 ref/区间使用宿主绑定、未实际交付仍拒绝、跨运行/版本拒绝。测试不替代真实成功。",'',
 '## 版本与指纹','',
 '| 项目 | 值 |','|---|---|',
 '| 分支 | chore/record-capability-reproof-1025c；起始工作区干净 |',
 f"| code_revision | `{before['code_revision']}`；服务主检出相同 |",
 '| 监听身份 | 8000，PID 69985 / 69991，cwd=/Users/ryan/Documents/dev/vscodeprjs/yxdp2；取证前后 lsof 一致 |',
 f"| catalog_revision | `{before['catalog_revision']}` |",
 f"| dependencies_hash | `{before['dependencies_hash']}`，29 项 |",
 "| 序列化 | sha256(json.dumps(dependencies, sort_keys=True, separators=(',', ':')).encode()) |",
 f"| 当前运行窗口 | {window['start']} 至 {window['end']} |",
 f"| 本代理观察起点 | {window['observation_start']}；4 个用户复跑早于首张快照 |",'',
 'snapshot-before.json 与 snapshot-after.json 完全相等；8 个实现 hash、目录 revision 和完整依赖映射前后一致，工作区与实际服务主检出依赖字节相同。用户已用当前主干重启、监听 cwd/revision/字节核对提供部署外部关联。用户复跑开始早于本代理快照，不能追溯声称其开始前本代理已冻结指纹；运行没有内嵌逐调用代码 hash。','',
 '| binding | implementation_hash | 前后 |','|---|---|---|']
for b in r.BINDINGS:lines.append(f"| `{b}` | `{before['bindings'][b]['implementation_hash']}` | 一致 |")
lines+=['','## 数据集','',
 f"原四例版本/file hash 重新核对；base_dataset_hash=`{dataset['base_dataset_hash']}`。用户复跑额外一份记录，合并数据集共 5 例，dataset_hash=`{dataset['dataset_hash']}`。完整病历标识、正文、数值、原始报告只在内存核对，不输出或落盘；仅保留版本前八位、来源和脱敏 hash。",
 "record_hash=sha256('yxdp2-record-acceptance-20261021|' + version_id + '|' + file_sha256)；按原四例顺序追加用户复跑附加记录，对 record_hash 紧凑 JSON 数组再 sha256。dataset.json 为原四例，observed-dataset.json 为五例合并摘要。",'',
 '| 版本前八位 | 来源 | record_hash |','|---|---|---|']
for d in dataset['records']:lines.append(f"| {d['version_prefix']} | {d['source_kind']} | `{d['record_hash']}` |")
lines+=['','## 本轮运行清单','',
 '复用既有材料、原版及批量资产，不改版本与发布/归档状态。材料和归档原版仅管理员 preview-stream，不恢复归档；普通详情不暴露 studio_eval 时以同机 DB 冻结输入、output_object、agent_trace 核对。5 个既有技能版本前后 status/is_published/snapshot_digest 完全一致。','',
 '| run_id | 用途 | 技能版本前八位 | 病历版本前八位 | 状态 / 完成度 | 引用通过 | 模型调用 |','|---|---|---|---|---|---|---|']
for it in items:
 d=checks[it['run_id']];c=d.get('citations',{});citation=f"{c.get('passed',0)}/{c.get('total',0)}" if c else '—'
 lines.append(f"| `{d['run_id']}` | {it['name']} | {d['skill_version_id'][:8]} | {d.get('version_prefix') or '—'} | {d['status']} / {d.get('completion') or '—'} | {citation} | {call_counts[d['run_id']]} |")
lines+=['',f"本代理新增 6 个运行（含父运行与两个子运行），复用用户当前复跑 4 个，共 10 个；全部已终态 success。9 份病历报告为 7 completed / 2 partial。用户既有复跑模型调用 {sum(call_counts[x] for x in adopted)} 次，本代理新增运行 {sum(call_counts[x] for x in created)} 次；合计 120 次，不混入历史轮次。",'',
 '## 本轮正向核对与计算事实','',
 '| 核对项 | 当前结果 |','|---|---|',
 '| 绑定 / 模板 | 9/9 绑定一致；精确 check_one_record / v1 / general_record_check 7 例，6 例 completed |',
 f"| 病历引用 / 依据 | {summary['citations']['passed']}/{summary['citations']['total']}；{summary['basis']['passed']}/{summary['basis']['total']} |",
 f"| 材料覆盖 | {summary['consistent_blocks']}/{summary['material_blocks']} 块 expected=delivered+pending；未读部分不声称覆盖 |",
 '| 原版基本/诊断 | 首包 4/4、7/7；pending=0；报告 completed |',
 f"| 用药台账 | {[d['ledger']['actual'] for d in material]} / {[d['ledger']['expected'] for d in material]}，缺失/多余/重复均 0 |",
 f"| 预取计算 | 8/8 保留并独立复算；{dict(collections.Counter(x['kind'] for x in computed))} |",
 f"| 缺计算输入 | 两份材料分别 {sum(x['status']=='missing' for x in material[0]['computations'])}、{sum(x['status']=='missing' for x in material[1]['computations'])} 项 missing，未当作成功计算 |",
 '| 动态计算返回 / 模型选入 / 最终保留 | 6 / 3 / 3；选入的 3 条全部保留，另 3 次未选入最终模型报告 |',
 '| calculation_refs_from_host | 0 次；3 条选入计算均未显式提供 record_refs，由宿主补绑定 |',
 '| calculation 相关拒绝 | 0 次；calculation_source_binding_mismatch=0；全部拒绝原因另保留 |',
 f"| 原文工具 | 39 次调用、49 处补读引用，6 个 completed 成功样例；续读引用 {summary['citations'].get('continuation_citations',0)} 处 |",
 '| 冻结预算 | 9/9 C 公式、模型及绑定 parse 全文字符量独立核对一致 |',
 f"| 批量 | 顺序 3/3，concurrency={batch['configured_concurrency']}；{batch['counts']}；不存在项显式失败 |",
 '| 定向合成测试 | 计算绑定 16/16；缺 gaps 相邻边界 8/8；真实模型/数据库调用均 0 |','',
 '引用逐条对 patient_record_returned_sources 检查同记录/同运行、逐字、宿主交付区间及 citation_eligible；依据与实际交付列表和 retrieval_chunks 核对文档/切片身份及摘录。预取算术检查原文时间、时间差、剂量/体重及 bid ×2。动态计算对每个输入逐字及区间核对，datetime/Decimal 独立复算，不调用生产算术函数；计算对象精确 hash 同时匹配 material_tool_return 和 material_supplement_delivery。3/3 calculation.record_refs 与最终事实范围完全一致。详见 calculation-proof.json。','',
 '计算审计统计取根 patient_record_result_contract 的逐项 warnings/rejections；calculation 相关拒绝指 reason/code 含 calculation，未把全部非计算拒绝算入。最终原始模型报告在内存解析，检查未截断且 hash 一致，再对比模型引用的 calc_ ID 与最终 facts；批量子项均未引用 calc_，故不是合同丢失。真实轨迹未触发“显式写错来源”warning 分支，分支行为由定向合成测试证明。','',
 'partial 不计完整成功；两份 partial 的实际缺口/拒绝如下：']
for d in reports:
 if d['completion']!='completed':lines.append(f"- `{d['run_id']}`：{d['completion']}；gaps={d['gaps']}；合同拒绝={d['rejection_reasons']}。")
lines+=['','## 负例清单与复用边界','',
 '下表旧局部证据来自上一轮指向的原 2026-10-25 证据；均未冒称在当前 revision 重跑。reused-evidence.json 保留逐项原 run_id、来源和理由；拒绝在持久化前完成者 run_id 为 N/A。','',
 '| 用例 | 已观察结果 | 来源 / 复用范围 |','|---|---|']
for x in read('reused-evidence.json'):
 observed=x.get('observed')
 if isinstance(observed,dict):v=f"HTTP {observed.get('http')} / {observed.get('error_code') or ','.join(observed.get('validation_types',[])) or '正常响应/readiness'}"
 else:v=observed or '本轮合成 8/8'
 lines.append(f"| {x['case']} | {v} | {x['source']}；{x.get('source_run_id') or 'N/A'}；局部证据 |")
lines+=['',
 '本轮当前负例另有不存在的批量项、材料缺计算输入、两份 partial 显式降级及当前合成测试的错误来源/范围、未实际交付、跨运行/版本拒绝。空检索精确执行、异常调用收尾等旧未观察分支仍未验证，不因代码未变升级为通过。','',
 '## 模型统计与新建对象','',
 f"按本轮显式 10 个 run_id 关联 llm_call_audit，共 **{summary['model_totals']['calls']}** 个 HTTP attempt，模型均 **qwen3.8-27b**，task 均 patient_record_skill_run，status_code 均 200。MiniMax 模型/端点调用 **0**，非 qwen 调用 **0**，缺原始端点审计 **0**。端点仅在 DB 计算禁用布尔/计数，不输出原值；启动前及结束核验病历路由启用且非禁用端点。逐运行明细见 summary.json。",
 f"正常派生对象计数：{summary['new_objects']}；无新技能、新版本、新发布。skills/skill_versions 的 0 是整个取证时间窗口计数，其余按显式 run_id。全部新运行 ID 见 inventory.json，父子关系见 batch.json。",'',
 '## stale 前后与交付','',
 'stale_acceptance.py 前后均为同 8 项 stale，离线指纹与现场 API 匹配。正式登记没有写回，草稿没有批准字段，所以 stale 保持不变是预期结果，不是取证未完成。stale-before.json、stale-after.json 记录原脚本 sha256 与隔离执行方式。','',
 '交付：本报告、record-real-acceptance-2026-10-25c.evidence/、record-real-acceptance-2026-10-25c.registration-draft.json。草稿沿用 real_data / passed 记录结构，精确 entry/binding、revision、implementation_hash、完整 dependencies、数据集/协议/结果指针及报告 sha256；approved_by/approved_at 全为 null。delivery-check.json 和 manifest.json 为最终边界、隐私标识、hash 及清单核验。','',
 '## 与上一轮差异及遗留风险','',
 '| 项目 | 上一轮 | 本轮 |','|---|---|---|',
 '| revision | 383e1e6be | 779a3f2e3（#1144） |',
 '| 真实运行 / 模型调用 | 9 / 80 | 10 / 120（含用户已启动 4 例）；覆盖不同，不作性能比较 |',
 '| 数据集 | 四例 | 原四例 + 用户复跑附加一例 |',
 '| 精确模板完整成功 | 4/6 | 6/7 |',
 '| 病历引用 / 依据 | 43/43、14/14 | 57/57、22/22 |',
 '| 计算 | 8 项预取复算 | 8 项预取 + 3 条模型选入 calc_ 的保留/宿主绑定/复算 |','',
 '- 临床判断、缺适应证等业务结论及 not_applicable 分类未做药师复核。台账齐全与 completed 不等于临床正确或全文已读。',
 '- 计算的选入事实 3/3 保留；全部工具生成 6 次中 3 次未选入最终模型报告，不能把“所有计算自动进入报告”登记为能力。当前真实模型未显式写错计算来源，warning 替换分支仅有合成证据。',
 '- 两份 partial 与未读材料均保留；预取计算样本本身报告 partial，计算能力成功仅指 8 项算术和来源，不抹去其报告缺口。',
 '- 用户复跑早于本代理首张指纹快照；部署关联依据用户重启说明及前后监听/revision/字节，不是逐调用代码指纹。',
 '- 原文未知/过期 cursor、院内 unit 定位、精确空检索与部分异常收尾未专项实测；长页有续读引用，不宣称已读到 has_more=false。',
 '- 增量负例按未变局部路径复用；不等于所有分支均在新 revision 重跑。正式登记仍需用户独立审阅及批准。','',
 '**READY：当前 8 项取证完成，未批准草稿已交付；不实施正式登记、提交或发布。**','']
report.write_text('\n'.join(lines))
old=json.loads((r.OUT.parent/'record-real-acceptance-2026-10-25b.registration-draft.json').read_text())
common=dict(acceptance_date='2026-10-25',acceptance_round='2026-10-25c',dataset_hash=dataset['dataset_hash'],base_dataset_hash=dataset['base_dataset_hash'],catalog_revision=before['catalog_revision'],dependencies_hash=before['dependencies_hash'],evidence_summary_ref=ev+'/summary.json',model_calls=120,model_name='qwen3.8-27b',minimax_calls=0,reused_evidence_ref=ev+'/reused-evidence.json',calculation_evidence_ref=ev+'/calculation-proof.json',calculation_tests_passed=16,gaps_tests_passed=8,adopted_current_run_ids=adopted,created_run_ids=created)
specific=[
 dict(run_ids=[d['run_id'] for d in reports],reports=9,binding_matches_output=9),
 dict(run_ids=[batch['run_id']]+[x['run_id'] for x in batch['children']],parent_run_id=batch['run_id'],child_run_ids=[x['run_id'] for x in batch['children']],ordered_items_matching=3,unavailable_items_failed=1,configured_concurrency=batch['configured_concurrency'],batch_evidence_ref=ev+'/batch.json'),
 dict(run_ids=[d['run_id'] for d in material]+[d['run_id'] for d in calc['runs'] if d['calculation_facts_retained']],computed=8,computed_verified=8,model_selected_calculations=3,calculation_facts_retained=3,all_model_selected_calculations_retained=True,computed_tool_returns=6,all_tool_calculations_in_final_facts=False,successful_tool_calculations_not_selected=3,calculation_refs_from_host=0,calculation_rejections=0,calculation_source_binding_mismatch=0),
 dict(run_ids=[original['run_id']],original_coverage=basic),dict(run_ids=[original['run_id']],original_coverage=diagnosis),
 dict(run_ids=[d['run_id'] for d in material],ledger_expected=37,ledger_actual=37,per_run=[29,8],missing=0,extra=0,duplicates=0),
 dict(run_ids=[d['run_id'] for d in general],check_runs=len(general),completed=len(completed),clinical_review='待药师'),
 dict(run_ids=[d['run_id'] for d in reports if d['read_original']['calls']],successful_completed_runs=len(original_success),calls=39,citations_verified=49,continuation_citations_verified=summary['citations'].get('continuation_citations',0))]
limits=[
 ['硬判范围只含冻结 encounter 输入身份，不批准临床判断。'],
 ['父运行 success 不代表每项成功；不存在项按预期 failed。'],
 ['预取计算所在报告 partial，能力成功仅指算术和来源。','6 次成功动态计算中 3 次未被模型选入最终报告；模型选入的 3/3 条保留。','真实模型没有显式不同来源，calculation_refs_from_host=0；替换分支以定向合成测试补证。'],
 ['完整交付只证明基本信息首包，不代表全文覆盖。'],['完整交付只证明诊断首包，不批准临床判断。'],
 ['台账齐全不等于各检查维度完成或 not_applicable 分类正确。'],
 ['completed 按问题范围完成，不等于全文已读或临床认可；partial 单列。'],
 ['未知/过期 cursor、院内 unit 定位及部分异常收尾未专项端到端验证。','长页有续读引用，不宣称最终 has_more=false。']]
records=[]
for i,b in enumerate(r.BINDINGS):
 prev=next(x for x in old['records'] if x['binding_ref']==b)
 records.append(dict(record_id=prev['record_id'],kind='real_data',entry_ref=prev['entry_ref'],binding_ref=b,status='passed',code_revision=before['code_revision'],implementation_hash=before['bindings'][b]['implementation_hash'],dependencies=before['dependencies'],dataset_ref=ref+'#数据集',protocol_ref=prev['protocol_ref'],result_ref=ref,result_hash=hashlib.sha256(report.read_bytes()).hexdigest(),metrics={**common,**specific[i],'fresh_success_run_ids':fresh[i]},limitations=limits[i]+['本轮为增量取证；未变局部负例复用旧证据，不视为所有分支新 revision 重跑。','用户既有复跑先于首张指纹快照；部署代码为外部关联，非逐调用内嵌指纹。'],approved_by=None,approved_at=None))
draft=dict(schema_version=old['schema_version'],note='2026-10-25c 本机增量重新取证草稿；8 项限定范围通过，尚未独立批准，正式登记未修改。',code_revision=before['code_revision'],catalog_revision=before['catalog_revision'],dependencies_hash=before['dependencies_hash'],records=records)
draft_path.write_text(json.dumps(draft,ensure_ascii=False,indent=2)+'\n')
import sys
sys.path.insert(0,str(r.ROOT/'backend'))
from app.schemas.runtime_capability_catalog import AcceptanceIndex
AcceptanceIndex.model_validate(dict(schema_version='runtime_capability_acceptance_v1',records=records))
print('8 项报告和未批准草稿已生成；真实运行',len(items),'模板完整成功',len(completed),'原文完整成功',len(original_success))
