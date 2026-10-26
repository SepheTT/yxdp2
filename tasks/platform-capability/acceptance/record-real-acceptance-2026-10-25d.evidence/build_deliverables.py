"""根据本轮白名单证据生成中文报告与未批准登记草稿。"""
import safety
import collections
import hashlib
import json
import reproof as r

def read(name):
    return json.loads((r.OUT/name).read_text())

s=read('summary.json');before=read('snapshot-before.json');after=read('snapshot-after.json')
assert before==after and before['code_revision']=='a6b2125237bb48de04596c50fa67473ebb97a2f3'
items=read('inventory.json');checks={x['run_id']:read('check-'+x['run_id']+'.json') for x in items}
for x in items:
    x['status']=checks[x['run_id']]['status']
    x['analysis_completion']=checks[x['run_id']].get('completion')
r.dump('inventory.json',items)
reports=[x for x in checks.values() if x.get('binding_matches_output')]
decs={x['run_id']:x for x in read('frozen-declarations.json')}
general=[x for x in reports if decs[x['run_id']]['template']==dict(id='check_one_record',version=1,variant='general_record_check')]
completed=[x for x in general if x['status']=='success' and x['completion']=='completed']
original_success=[x for x in completed if x['read_original']['calls'] and x['citations'].get('read_original_citations') and not any(e['tool']=='patient_record_read_original' for e in x['tool_errors'])]
assert len(completed)>=3 and len(original_success)>=3
assert all(x['status']=='success' and not x['citation_failures'] and x['basis'].get('passed',0)==x['basis'].get('total',0) for x in reports)
assert all(x['limits']['formula_matches'] and x['limits']['independent_bound_parse_chars_match'] for x in reports)
assert all(all(b['consistent'] for b in x['coverage']['blocks']) for x in reports)
byname={x['name']:checks[x['run_id']] for x in items}
material=[byname['材料计算-7e68b798'],byname['材料计算-ddacf3e9']]
computed=[x for d in material for x in d['computations'] if x['status']=='computed']
assert len(computed)==8 and all(x['verified'] for x in computed)
assert all(not any(x['ledger'][k] for k in ('missing','extra','duplicates')) for x in material)
original=byname['原版单跑-4459ee6d'];assert original['completion']=='completed'
def block(name):
    return next(x['coverage'] for x in original['coverage']['blocks'] if x['block']==name)
basic=block('record.basics');diagnosis=block('record.diagnoses')
assert basic['pending_count']==diagnosis['pending_count']==0
batch=read('batch.json');calc=read('calculation-proof.json');prefetch=read('prefetch-consistency.json')
assert batch['counts']['success']==2 and batch['counts']['failed']==1 and batch['all_input_matching']
assert all(x['status']=='success' for x in batch['children'])
assert prefetch['all_same'] and prefetch['computed']==8
assert calc['total_calls']==8 and calc['total_computed_tool_returns']==4 and calc['total_missing_tool_returns']==4
assert calc['total_model_selected_calculations']==calc['total_calculation_facts_retained']==2
assert calc['all_model_selected_calculations_retained'] and calc['calculation_rejections']==0
yearless=next(x for x in calc['runs'] if x['run_id']==byname['无年份日期差-范围修正-ddacf3e9']['run_id'])
assert yearless['computed_tool_returns']==yearless['calculation_facts_retained']==1
assert any(c['status']=='computed' and c['operation']=='days_between' and 'MM-DD' in c['input_format_labels'] for c in yearless['calculation_calls'])
assert read('calculation-tests.json')['passed'] and read('calculation-tests.json')['tests_run']==29
assert read('assets-before.json')==read('assets-after.json')
assert read('stale-before.json')['stale_bindings']==read('stale-after.json')['stale_bindings']==sorted(r.BINDINGS)
assert all(s['model_totals'][k]==0 for k in ('minimax_calls','non_qwen_calls','missing_raw_endpoint'))
fresh=[
    [x['run_id'] for x in reports if x['completion']=='completed'],[batch['run_id']],
    [material[1]['run_id'],original['run_id'],yearless['run_id']],
    [original['run_id']],[original['run_id']],[material[0]['run_id']],
    [x['run_id'] for x in completed],[x['run_id'] for x in original_success]]
reasons=[
    f"{len(reports)}/{len(reports)} 份报告绑定一致，{s['report_completions']['completed']} 份 completed。",
    '第二轮三项输入/顺序 3/3 一致；两个有效子项均 success/completed，不存在项显式 failed。',
    '8/8 预取 computed 与上一轮一致并独立复算；4 次动态日期差 computed，选入报告的 2/2 条保留且宿主绑定，含真实无年份 MM-DD。',
    f"原版首包 {basic['delivered_count']}/{basic['expected_count']}，pending=0，报告 completed。",
    f"原版首包 {diagnosis['delivered_count']}/{diagnosis['expected_count']}，pending=0，报告 completed。",
    '两份用药台账 29/29、8/8，无缺失、多余、重复；首例 completed。',
    f"精确 check_one_record/v1/general_record_check {len(general)} 例，{len(completed)} 例完整成功。",
    f"{len(original_success)} 个 completed 运行真实原文读取成功且引用通过。"]
r.dump('binding-evidence.json',[dict(binding_ref=b,conclusion='passed',fresh_success_run_ids=ids,reason=reason) for b,ids,reason in zip(r.BINDINGS,fresh,reasons)])
report=r.OUT.parent/'record-real-acceptance-2026-10-25d.md'
draft_path=r.OUT.parent/'record-real-acceptance-2026-10-25d.registration-draft.json'
ev=r.OUT.relative_to(r.ROOT).as_posix();ref=report.relative_to(r.ROOT).as_posix()
window=read('window.json');dataset=read('observed-dataset.json');calls=collections.Counter()
for x in s['model_audit']:calls[x['run_id']]+=x['calls']
lines=['# 病历能力主干增量重新取证（2026-10-25d）','','## 结论','',
    '**8 项通过本轮限定范围取证，READY，等待独立审阅与批准。** 正式登记未修改；草稿 approved_by / approved_at 全为 null。通过指输入绑定、材料、原文来源、算术与失败语义，不批准临床判断。','',
    '预取 8/8 项 computed 与上一轮同输入同结果；动态计算 8 次，4 computed / 4 missing。模型选入的 2/2 条计算事实进入最终报告、完整保留且来源由宿主绑定，其中一条来自真实原文无年份 MM-DD。另 2 次 computed 未被模型选入最终报告，不冒称全部工具计算均进入 facts。','',
    '| binding | 结论 | 本轮真实依据 |','|---|---|---|']
for b,reason in zip(r.BINDINGS,reasons):lines.append(f'| `{b}` | 通过 | {reason} |')
lines+=['','## 目标与边界','',
    '目标：在主干 a6b212523（#1146），按 2026-10-25c 报告、证据与草稿的流程和格式，对指定 8 项做增量重新取证。完成条件：每项至少一例当前真实成功；精确模板与原文工具各至少三例当前成功；计算事实保留、宿主来源与独立复算；前后指纹一致；交付未批准草稿。Now 是本次取证；Later 为临床复核、未覆盖分支及可观察性限制；Not needed 为生产修复、资产改写、正式登记、发布或扩大评测。','',
    '已读 AGENTS.md、开发指南、技能创建协议、能力来源索引、catalog-verify.protocol.md、上一轮报告/草稿及 50 个直接证据文件。复用既有冻结技能与病历，不创建、修改或接线 skill；接线设计及生产实现审批 N/A。开发指南指向的 tasks/skill-framework-v2/goal-2026-10-16.md 在本检出缺失，未据此推断能力。','',
    '只访问本机后端 127.0.0.1:8000 和指定 pharmacy_review；所有 SQL 事务首先 SET TRANSACTION READ ONLY。取证进程启用敏感文件、外网、工作区外写入门禁。未读取 .env、secrets/token/key 文件或真实环境变量，未运行 env/printenv，无 SSH/SCP。stale 原脚本用 backend/.venv/bin/python 在工作区根通过隔离包装执行：get_settings 替换为纯内存目录设置，未实际加载配置，并与真实 API 指纹核对。合成测试隔离配置并禁止全部网络，不启动数据库或 Redis。','',
    '未改 backend/ 生产代码、已有技能/版本/病历/资料/用户数据、正式登记，未操作 PPI 表格技能 963721a2 / b28d80d2。新增仅普通运行/管理员 preview 及正常派生审计对象；无新技能、新版本，无 commit/push。归档原版只做 preview，不恢复归档。','',
    '## 变化影响分析与缩减依据','',
    '用户指定变更基线 e98ff56c7。#1146 的 compute.py 增加原文日期格式与无年份歧义拒绝；skill_input.py 要求照原文字面、不补年份，并新增脱值 input_formats 与缺口指引。相对上一轮取证 revision 779a3f2e3，29 项目录依赖中仅 material_blocks/compute.py 改变；skill_input.py 另有运行代码 hash。change-impact.json、runtime-code-hashes.json 和前后快照记录现场对应关系。','',
    '输入/权限/容量、取消、原文读取守卫及结果合同的局部 owner 相对上一轮字节未变（11 文件核对见 reused-owner-hashes.json），因此只复用旧局部负例，不复用旧 completed 或旧模型调用。reused-evidence.json 逐项保留来源、原 run_id、复用理由与未验证边界。当前重新执行计算绑定 16 项及日期新增 13 项合成测试，29/29 通过；包括无年份跨年、跨 2 月底、有年/无年混用、精度错配、补年份字面闸门与预取拒绝无年份。合成测试不替代真实成功。','',
    '## 版本与指纹','',
    '| 项目 | 值 |','|---|---|',
    '| 分支 | chore/record-capability-reproof-1025d；起始工作区干净 |',
    f"| code_revision | `{before['code_revision']}`；实际服务主检出相同 |",
    '| 监听身份 | 8000，PID 12149 / 12155，cwd=/Users/ryan/Documents/dev/vscodeprjs/yxdp2；前后 lsof 一致 |',
    f"| catalog_revision | `{before['catalog_revision']}` |",
    f"| dependencies_hash | `{before['dependencies_hash']}`，29 项 |",
    "| 序列化 | sha256(json.dumps(dependencies, sort_keys=True, separators=(',', ':')).encode()) |",
    f"| 本轮观察窗口 | {window['start']} 至 {window['end']} |",'',
    '全部新增运行在首张快照后启动；snapshot-before.json 与 snapshot-after.json 完全相等。8 项 implementation_hash、目录 revision、完整依赖映射前后一致，工作区与服务主检出依赖字节一致；实际 runtime 文件也与主检出逐字节核对。用户重启说明、监听 cwd、revision 与文件字节构成部署外部关联，运行未内嵌逐调用代码 hash。','',
    '| binding | implementation_hash | 前后 |','|---|---|---|']
for b in r.BINDINGS:lines.append(f"| `{b}` | `{before['bindings'][b]['implementation_hash']}` | 一致 |")
lines+=['','## 数据集','',
    f"沿用原四例，无新增病历；dataset_hash=`{dataset['dataset_hash']}`。版本/file hash 已重新核对。完整病历标识、正文、数值与原始报告只在内存核对；落盘仅版本前八位、来源和脱敏 hash，不报告患者身份。",
    "record_hash=sha256('yxdp2-record-acceptance-20261021|' + version_id + '|' + file_sha256)；按原四例顺序对 record_hash 紧凑 JSON 数组再 sha256。",'',
    '| 版本前八位 | 来源 | record_hash |','|---|---|---|']
for x in dataset['records']:lines.append(f"| {x['version_prefix']} | {x['source_kind']} | `{x['record_hash']}` |")
lines+=['',
    'yearless-source-scan.json / yearless-page-candidates.json 只保存原文日期正则候选计数与页号，不把正则命中直接当成日期区间证据。ddacf3e9 的第 3 页用于本轮无年份聚焦运行；真正成功以工具 computed、来源逐字范围、actual-send 与最终计算事实核验为准。','',
    '## 本轮运行清单','',
    '全部 11 个均为本轮新运行（含两个批量父运行、四个子运行）；10 success / 1 failed。8 份病历报告为 7 completed / 1 partial。父运行 success 与子项成功分别核对。5 个既有技能版本的 status/is_published/snapshot_digest 前后完全一致。','',
    '| run_id | 用途 | 技能版本前八位 | 病历版本前八位 | 状态 / 完成度 | 引用通过 | 模型调用 |','|---|---|---|---|---|---|---|']
for x in items:
    d=checks[x['run_id']];ct=d.get('citations',{});label=x['name']
    if label.startswith('正式批量'):label+='（第二轮）' if x.get('attempt')==2 else '（首轮）'
    if label.startswith('批量子项'):label+='（第二轮）' if d.get('parent_run_id')==batch['run_id'] else '（首轮）'
    lines.append(f"| `{x['run_id']}` | {label} | {d['skill_version_id'][:8]} | {d.get('version_prefix') or '—'} | {d['status']} / {d.get('completion') or '—'} | {str(ct.get('passed',0))+'/'+str(ct.get('total',0)) if ct else '—'} | {calls[x['run_id']]} |")
lines+=['','## 本轮正向核对与计算事实','',
    '| 核对项 | 当前结果 |','|---|---|',
    f"| 冻结绑定 / 精确模板 | {len(reports)}/{len(reports)} 绑定一致；精确模板 {len(completed)}/{len(general)} success/completed |",
    f"| 病历引用 / 依据 | {s['citations']['passed']}/{s['citations']['total']}；{s['basis']['passed']}/{s['basis']['total']} |",
    f"| 材料覆盖 | {s['consistent_blocks']}/{s['material_blocks']} 块 expected=delivered+pending；不将 pending 算成已读 |",
    f"| 原版基本 / 诊断 | {basic['delivered_count']}/{basic['expected_count']}、{diagnosis['delivered_count']}/{diagnosis['expected_count']}；pending 均 0 |",
    '| 用药台账 | [29,8] 与 expected 一致；缺失/多余/重复均 0 |',
    '| 预取计算 | 8/8 computed 保留、来源复核与独立复算；同输入与上一轮全部结果相同 |',
    '| 预取缺口 | 132 + 50 = 182 项 missing，未当作成功计算 |',
    f"| 原文工具 | {s['tools']['patient_record_read_original']} 次；{len(original_success)} 个 completed 成功样例，补读引用 {s['citations']['read_original_citations']} 处，其中续读引用 {s['citations']['continuation_citations']} 处 |",
    f"| 冻结预算 | {len(reports)}/{len(reports)} C 公式、模型及绑定 parse 全文字符数独立核对一致 |",
    '| 第二轮批量 | 顺序/输入 3/3，concurrency=3；2 success/completed、0 partial、1 不存在项 failed |',
    '| 定向合成测试 | 29/29；真实模型与数据库调用均 0 |','',
    '病历引用逐条核对 patient_record_returned_sources 的同记录/同运行、逐字内容、已实际交付范围与 citation_eligible。14 条 KB 依据核对 retrieval_chunks 的身份和摘录（允许空白规范化）；另 1 条 read_skill_rules 依据核对绑定技能版本 logic_notes 的独立切片、原文 hash、空白规范化后的全文、本运行 origin 与实际交付，不错误要求其存在于 retrieval_chunks。旧取证脚本最初将这条规则误报为失败，已仅修正本轮 checks.py 并重新汇总；生产代码未改。','',
    '预取对原文时间、时差、剂量/体重及每日频次独立复算。动态计算对每个输入与宿主引用范围复核，并以独立 strptime/datetime/Decimal 复算，不调用生产算术函数；无年份计算只用内部非闰年坐标核对允许区间，不将坐标写作病历年份。计算 payload 精确 hash 同时匹配 material_tool_return 与 material_supplement_delivery。最终原始模型输出未截断且 hash 匹配后，比较模型选择的 calc_ 与合同后 facts，2/2 完整保留。','',
    '### 计算调用统计','',
    '| operation | 调用 | computed | missing | input_formats 中已观察格式标签 |','|---|---:|---:|---:|---|']
all_calc_calls=[x for d in calc['runs'] for x in d['calculation_calls']]
for op in sorted({x['operation'] for x in all_calc_calls}):
    group=[x for x in all_calc_calls if x['operation']==op]
    labels=sorted({v for x in group for v in x['input_format_labels']})
    lines.append(f"| {op} | {len(group)} | {sum(x['status']=='computed' for x in group)} | {sum(x['status']=='missing' for x in group)} | {', '.join(labels)} |")
lines+=['| 合计 | 8 | 4 | 4 | MM-DD、YYYY-MM-DD、other |','',
    '4 次 missing 均为 input_value_or_unit_not_in_original，每次两个输入均报缺口，共 8 个原因项；其中 days_between 2 次、multiply 2 次。hours_between 本轮真实调用 0，成功时间差由 days_between 证明；hours_between 与其余新增格式/歧义分支由定向合成测试覆盖，不声称均有真实样本。','',
    '| 计算结果层级 | 数量 / 核验 |','|---|---|',
    '| 工具成功返回 | 4 |',
    '| 模型选择进入最终报告 | 2 |',
    '| 最终 facts 中保留 | 2/2；platform_calculation / verified；assertion 等于宿主计算 text |',
    '| 宿主来源 | 2/2；calculation.record_refs 与最终 fact.record_refs 完全相同，输入原文范围及实际交付通过 |',
    '| 未选择进入报告 | 2；完整原始模型输出未选 calc_，不是合同删除 |',
    '| calculation 相关拒绝 / calculation_refs_from_host | 0 / 0；两条选入事实均省略显式 record_refs，由宿主补绑定 |','',
    f"无年份成功运行 `{yearless['run_id']}`：真实原文 MM-DD → days_between computed → 模型选入 1 条 → 最终保留 1 条，两个输入来源、工具返回和 actual-send hash、独立复算全部通过。不把此前 `{byname['无年份日期差-ddacf3e9']['run_id']}` 的两次 missing 升级为成功；前次已持久化首输入子范围不含数字，补跑强调使用工具给出的已交付绝对 start/end。",'',
    'input_formats 在实际通用轨迹中被转为字符串并截到 200 字符，因此以上是可见的格式标签集合，不能声称每个输入定位都完整持久化。真实保留计算另从最终 calculation.inputs 核对两个完整定位与值；缺口调用的第二定位不从截断轨迹推断。格式元数据未见 value 字段。','',
    '### 预取计算前后一致性','',
    '| 样例 | 上一轮 run_id | 本轮 run_id | computed / missing | 同输入同结果 |','|---|---|---|---|']
for d in prefetch['runs']:lines.append(f"| {d['name']} | `{d['previous_run_id']}` | `{d['current_run_id']}` | {d['computed']} / {d['missing']} | 是 |")
lines+=['',
    'prefetch-consistency.json 证明技能版本、general_input、材料声明、prefetch declaration/input hash 均相同；deterministic_checks 仅去掉跨运行 fact_ids 后排序，所有 kind/time_basis/status/missing/value/unit/text/scope/entry_count 等实际字段逐项相同。比较 132+58=190 项（8 computed / 182 missing），保存前后结果 hash，不落数值。computed 种类为 order_start_stop×2、order_duration×2、single_dose_per_kg×3、daily_dose_per_kg×1。预取 _time 未放行无年份，由当前合成测试补证。','',
    '## 负例清单与复用边界','',
    '下表均为旧局部证据，未冒称在当前 revision 重跑；来源、原 run_id、复用理由和边界详见 reused-evidence.json。拒绝发生在持久化前或合成用例时 run_id 为 N/A。','',
    '| 用例 | 来源 / run_id | 复用范围 |','|---|---|---|']
for d in read('reused-evidence.json'):lines.append(f"| {d['case']} | {d['source']}；{d.get('source_run_id') or 'N/A'} | {d['scope']} |")
lines+=['',
    '本轮新增负向事实：两个批量父运行中不存在项均显式 failed；一次材料锁超时；4 次计算 missing；材料报告 partial 与缺口保留；当前 29 项合成中的有年/无年混用、跨年/跨二月底、补年份、未交付、跨运行/版本边界。旧未观察的精确空查询、异常收尾等继续标未验证。','',
    '## 异常、模型统计与新建对象','',
    '首轮批量子项 `2509e30e-baea-4a63-910e-fb47767f032d` 为 failed / execution / PATIENT_RECORD_MATERIAL_LOCK_TIMEOUT，模型调用 0；它与本代理启动的同病历原版 preview 窗口重叠。未抓实时锁持有者，不能证明具体持有进程；消除同病历运行重叠后第二轮同输入两个有效子项都 completed。失败保留且不计成功，不把父 success 覆盖掉子失败；未改基础设施或加代码补丁。见 runtime-exceptions.json。','',
    '材料计算-ddacf3e9 报告为 partial，不计模板完整成功；计算能力通过仅指确定性结果、来源与保留，不抹去报告缺口。其当前 gaps / 合同拒绝为：',
    f"`{material[1]['run_id']}`：gaps={material[1]['gaps']}；rejections={material[1]['rejection_reasons']}。",'',
    f"按显式 11 个 run_id 关联 llm_call_audit，共 **{s['model_totals']['calls']}** 个 HTTP attempt；均为 qwen3.8-27b、task=patient_record_skill_run、status_code=200。MiniMax 模型/端点调用 0，非 qwen 调用 0，缺原始端点审计 0。路由前后启用且端点禁用检查通过，端点仅在 SQL 计算布尔/计数，不输出原值。不查询无关模型活动。",
    f"派生对象计数：{s['new_objects']}。skills/skill_versions 的 0 是全取证窗口计数，其余按本轮 run_id；无新技能、新版本、新发布。",'',
    '## stale 前后与交付','',
    'stale_acceptance.py 前后均为同 8 项 stale，与现场 API 实现 hash 一致。正式登记未写回且草稿没有批准字段，因此 stale 保持不变符合预期，不是取证未完成。stale-before.json / stale-after.json 保存原脚本 hash 与隔离执行方式。','',
    '交付本报告、record-real-acceptance-2026-10-25d.evidence/、record-real-acceptance-2026-10-25d.registration-draft.json。草稿沿用 real_data / passed 结构，包含精确 entry/binding、当前 revision、implementation_hash、完整 dependencies、数据集/协议/结果指针及报告 sha256；approved_by / approved_at 全为 null。delivery-check.json / manifest.json 保存最终边界、完整内部病历标识扫描与字节 hash。','',
    '## 与上一轮差异及遗留风险','',
    '| 项目 | 上一轮 10-25c | 本轮 10-25d |','|---|---|---|',
    '| revision | 779a3f2e3（#1144） | a6b212523（#1146） |',
    '| 运行 / 模型调用 | 10 / 120，含既有复跑 | 11 / 82，全部新增；样本不同不作性能比较 |',
    '| 数据集 | 原四例+附加一例 | 原四例 |',
    f"| 精确模板完整成功 | 6/7 | {len(completed)}/{len(general)} |",
    '| 病历引用 / 依据 | 57/57、22/22 | 39/39、15/15（含技能规则1条） |',
    '| 计算 | 预取8项；动态6 computed，选入3/3保留 | 预取8项同输入同结果；动态4 computed/4 missing，选入2/2保留，含无年份原文 |','',
    '- 临床判断、适应证、not_applicable 分类待药师复核；completed 和台账齐全不等于临床正确或全文已读。',
    '- 动态计算 2 次 computed 未选入报告；只证明选入的 2/2 保留，不保证模型主动采用全部计算。真实显式错来源替换 warning 分支未触发，靠定向合成测试补证。',
    '- 本轮无年份真实成功只覆盖 MM-DD 日期差；hours_between、斜线/点/中文日期以及无年份歧义拒绝没有逐格式真实运行，合成分支覆盖另列。',
    '- 通用轨迹把 input_formats 字符串截至200字符，无法据此完整恢复全部输入定位；本轮不改生产代码。',
    '- 同病历并发窗口出现材料锁超时，隔离后成功；具体锁持有者未捕获，不宣称并发稳定性已专项验收。',
    '- 未知/过期 cursor、院内 unit 定位、精确空检索、部分异常收尾未专项端到端实测；续读引用不等于证明最终 has_more=false。',
    '- 增量复用仅覆盖未变局部边界；正式登记由用户独立审阅并写回。本轮不做生产修复、提交或发布。','',
    '**READY：8 项限定范围取证完成，未批准草稿交付。**','']
report.write_text('\n'.join(lines))
old=json.loads((r.OUT.parent/'record-real-acceptance-2026-10-25c.registration-draft.json').read_text())
common=dict(acceptance_date='2026-10-25',acceptance_round='2026-10-25d',dataset_hash=dataset['dataset_hash'],base_dataset_hash=dataset['base_dataset_hash'],catalog_revision=before['catalog_revision'],dependencies_hash=before['dependencies_hash'],evidence_summary_ref=ev+'/summary.json',model_calls=s['model_totals']['calls'],model_name='qwen3.8-27b',minimax_calls=0,reused_evidence_ref=ev+'/reused-evidence.json',calculation_evidence_ref=ev+'/calculation-proof.json',prefetch_consistency_ref=ev+'/prefetch-consistency.json',calculation_tests_passed=29,adopted_current_run_ids=[],created_run_ids=[x['run_id'] for x in items])
specific=[
    dict(run_ids=[x['run_id'] for x in reports],reports=len(reports),binding_matches_output=len(reports)),
    dict(run_ids=[batch['run_id']]+[x['run_id'] for x in batch['children']],parent_run_id=batch['run_id'],child_run_ids=[x['run_id'] for x in batch['children']],ordered_items_matching=3,unavailable_items_failed=1,configured_concurrency=3,batch_evidence_ref=ev+'/batch.json'),
    dict(run_ids=[d['run_id'] for d in material]+[x['run_id'] for x in calc['runs'] if x['calculation_facts_retained']],computed=8,computed_verified=8,prefetch_same_input_same_result=True,dynamic_calls=8,computed_tool_returns=4,missing_tool_returns=4,missing_reason_occurrences=calc['missing_reasons'],input_format_labels=calc['input_format_labels'],time_difference_computed=4,yearless_computed=1,yearless_success_run_id=yearless['run_id'],model_selected_calculations=2,calculation_facts_retained=2,all_model_selected_calculations_retained=True,all_tool_calculations_in_final_facts=False,successful_tool_calculations_not_selected=2,calculation_refs_from_host=0,calculation_rejections=0,calculation_source_binding_mismatch=0),
    dict(run_ids=[original['run_id']],original_coverage=basic),dict(run_ids=[original['run_id']],original_coverage=diagnosis),
    dict(run_ids=[x['run_id'] for x in material],ledger_expected=37,ledger_actual=37,per_run=[29,8],missing=0,extra=0,duplicates=0),
    dict(run_ids=[x['run_id'] for x in general],check_runs=len(general),completed=len(completed),clinical_review='待药师'),
    dict(run_ids=[x['run_id'] for x in reports if x['read_original']['calls']],successful_completed_runs=len(original_success),calls=s['tools']['patient_record_read_original'],citations_verified=s['citations']['read_original_citations'],continuation_citations_verified=s['citations']['continuation_citations'])]
limits=[
    ['仅验冻结 encounter 输入身份，不批准临床判断。'],
    ['首轮一子项材料锁超时，保留失败；消除同病历并发重叠后第二轮两个有效子项完整成功。','父 success 不代表各项成功；不存在项按预期 failed。'],
    ['预取计算所在报告 partial；算术和来源成功不抹去报告缺口。','4次 computed 中2次未选入报告；只保证模型选入的2/2保留。','真实无年份成功仅覆盖MM-DD的days_between；其它新格式及歧义分支由定向合成测试补证。','input_formats被通用轨迹转字符串截至200字符，未完整持久化全部输入定位。'],
    ['首包完整交付不代表全文覆盖。'],['首包完整交付不批准临床判断。'],
    ['台账齐全不证明各维度完成或not_applicable分类正确。'],
    ['completed按问题范围完成，不等于全文已读或临床认可；partial和failed单列。'],
    ['未知/过期cursor、院内unit定位及部分异常收尾未专项实测。','有续读引用，不宣称最终has_more=false。']]
records=[]
for i,b in enumerate(r.BINDINGS):
    previous=next(x for x in old['records'] if x['binding_ref']==b)
    records.append(dict(record_id=previous['record_id'],kind='real_data',entry_ref=previous['entry_ref'],binding_ref=b,status='passed',code_revision=before['code_revision'],implementation_hash=before['bindings'][b]['implementation_hash'],dependencies=before['dependencies'],dataset_ref=ref+'#数据集',protocol_ref=previous['protocol_ref'],result_ref=ref,result_hash=hashlib.sha256(report.read_bytes()).hexdigest(),metrics={**common,**specific[i],'fresh_success_run_ids':fresh[i]},limitations=limits[i]+['本轮增量取证；旧局部证据不等于所有分支当前revision重跑。','部署代码以重启说明、监听、revision和字节外部关联，非逐调用内嵌代码hash。'],approved_by=None,approved_at=None))
draft=dict(schema_version=old['schema_version'],note='2026-10-25d 本机增量重新取证草稿；8项限定范围通过，尚未独立批准，正式登记未修改。',code_revision=before['code_revision'],catalog_revision=before['catalog_revision'],dependencies_hash=before['dependencies_hash'],records=records)
draft_path.write_text(json.dumps(draft,ensure_ascii=False,indent=2)+'\n')
import sys
sys.path.insert(0,str(r.ROOT/'backend'))
from app.schemas.runtime_capability_catalog import AcceptanceIndex
AcceptanceIndex.model_validate(dict(schema_version='runtime_capability_acceptance_v1',records=records))
print('报告与8项未批准草稿已生成；精确模板完整成功',len(completed),'原文工具完整成功',len(original_success))
