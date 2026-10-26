"""从本轮冻结摘要生成增量报告和未批准登记草稿。"""
import safety
import collections
import hashlib
import json
import reproof as r

def read(name):
    return json.loads((r.OUT/name).read_text())

prior=r.OUT.parent/'record-real-acceptance-2026-10-25.evidence'
summary=read('summary.json'); before=read('snapshot-before.json')
assert before==read('snapshot-after.json')
assert before['code_revision']=='383e1e6bef14746603fd09b8b2531d0165f8d210'
inventory=read('inventory.json')
checks={it['run_id']:read('check-'+it['run_id']+'.json') for it in inventory if it.get('run_id')}
byname={it['name']:checks[it['run_id']] for it in inventory if it.get('run_id')}
reports=[d for d in checks.values() if d.get('binding_matches_output')]
declarations={d['run_id']:d for d in read('frozen-declarations.json')}
template=dict(id='check_one_record',version=1,variant='general_record_check')
general=[d for d in reports if declarations[d['run_id']]['template']==template]
completed=[d for d in general if d['status']=='success' and d['completion']=='completed']
original_success=[d for d in completed if d['read_original']['calls']>0 and d['citations'].get('read_original_citations',0)>0
                  and not any(e['tool']=='patient_record_read_original' for e in d['tool_errors'])]
assert len(completed)>=3 and len(original_success)>=3
assert all(d['status']=='success' and not d['citation_failures'] and d['basis'].get('total',0)==d['basis'].get('passed',0) for d in reports)
assert all(all(b['consistent'] for b in d['coverage']['blocks']) for d in reports)
assert all(d['limits']['formula_matches'] and d['limits']['independent_bound_parse_chars_match'] and d['limits']['model_name']=='qwen3.8-27b' for d in reports)
material=[byname['材料计算-7e68b798'],byname['材料计算-ddacf3e9']]
computed=[c for d in material for c in d['computations'] if c['status']=='computed']
assert len(computed)==8 and all(c['verified'] for c in computed)
assert all(d['ledger']['actual']==d['ledger']['expected'] and not any(d['ledger'][k] for k in ('missing','extra','duplicates')) for d in material)
original=byname['原版单跑-4459ee6d']
long=byname['长页续读-ddacf3e9']
assert long['completion']=='completed' and long['read_original']['continuation_calls']>=1 and long['citations'].get('continuation_citations',0)>=1
batch=read('batch.json'); gaps=read('gaps-tests.json')
assert gaps['passed'] and gaps['tests_run']==8
assert batch['all_input_matching'] and len(batch['items'])==3 and len(batch['children'])==2
assert batch['items'][1]['status']=='failed' and batch['items'][1]['error_code']=='workflow_batch_record_unavailable'
assert all(x['status']=='success' for x in batch['children'])
assert summary['model_totals']['calls']>0 and all(summary['model_totals'][k]==0 for k in ('minimax_calls','non_qwen_calls','missing_raw_endpoint'))

def block(d,name):
    return next(x['coverage'] for x in d['coverage']['blocks'] if x['block']==name)

basic=block(original,'record.basics'); diagnosis=block(original,'record.diagnoses')
assert basic['expected_count']>0 and basic['pending_count']==0
assert diagnosis['expected_count']>0 and diagnosis['pending_count']==0
assert original['completion']=='completed'
totals=summary['model_totals']; cit=summary['citations']; basis=summary['basis']
call_counts=collections.Counter()
for row in summary['model_audit']: call_counts[row['run_id']]+=row['calls']
fresh=[
 [d['run_id'] for d in reports if d['completion']=='completed'],
 [batch['run_id']],
 [material[1]['run_id']],
 [original['run_id']],
 [original['run_id']],
 [material[0]['run_id']],
 [d['run_id'] for d in completed],
 [d['run_id'] for d in original_success],
]
assert all(fresh)
reasons=[
 f"{len(reports)}/{len(reports)} 份报告与冻结绑定一致；至少 {len(fresh[0])} 份完整成功。",
 f"三项顺序保留；两子运行 status=success，条目计数 {batch['counts']['success']} success / {batch['counts']['partial']} partial / {batch['counts']['failed']} failed。",
 '8 项 computed 均回到已交付来源并独立复算；缺输入仍显式 missing。',
 f"原版首包 {basic['delivered_count']}/{basic['expected_count']} 完整交付，报告 completed。",
 f"原版首包 {diagnosis['delivered_count']}/{diagnosis['expected_count']} 完整交付，报告 completed。",
 '两份预取台账与全部预期条目一致，缺失/多余/重复均为 0；有完整成功。',
 f"精确模板 {len(completed)}/{len(general)} 次 completed；partial 单列，不计完整成功。",
 f"至少 {len(original_success)} 个 completed 运行真实读取成功且引用通过；另有长页续读引用。",
]
binding_evidence=[]
for binding,ids,reason in zip(r.BINDINGS,fresh,reasons):
    binding_evidence.append(dict(binding_ref=binding,conclusion='passed',fresh_success_run_ids=ids,reason=reason))
r.dump('binding-evidence.json',binding_evidence)

# 不把历史局部证据的成功报告、调用数或完成度移到当前 revision。
old_negative=json.loads((prior/'negatives.json').read_text())
reuse=[]
for case in old_negative:
    owner=('batch_check_service.py / api/v1/skill_runs.py' if '批量' in case['case'] or 'readiness' in case['case'] or '101' in case['case']
           else 'patient_record_access.py' if '成员读' in case['case']
           else 'general_task_service.py / skill_runtime_policy.py' if '发布' in case['case'] or '安装' in case['case']
           else 'patient_record_skill_input.py / patient_record_run_context.py')
    reuse.append(dict(case=case['case'],source='record-real-acceptance-2026-10-25.evidence/negatives.json',
        source_run_id=case.get('run_id'),run_id_note='拒绝或只读查询未创建运行，run_id 不适用' if not case.get('run_id') else None,
        observed=case,reason='该入参/权限/容量边界在报告校验之前执行，相关 owner 自上午未变：'+owner))
reuse.extend([
 dict(case='运行中取消',source='record-real-acceptance-2026-10-25.evidence/cancel.json',source_run_id='e9d22739-2627-4254-9c70-0eaf4fda6ab0',
      observed='running → cancelled；无 output_object',reason='取消入口与运行生命周期未变；只复用取消局部事实，不复用报告结果'),
 dict(case='不存在页',source='record-real-acceptance-2026-10-25.evidence/read-errors.json',source_run_id='cf04ea1f-b78d-4da2-9659-86498a1d0280',
      observed='record_tool_arguments_invalid / PATIENT_RECORD_PAGE_ARGUMENT_INVALID',reason='原文工具参数校验及派发未变；只复用错误码，不复用最终报告'),
 dict(case='空检索诱导',source='record-real-acceptance-2026-10-25.evidence/check-cf04ea1f-b78d-4da2-9659-86498a1d0280.json',source_run_id='cf04ea1f-b78d-4da2-9659-86498a1d0280',
      observed='未验证精确空查询实际执行',reason='保持上午未验证结论；不因代码未变而升级为通过'),
 dict(case='第 7 次读取前守卫及三次拦截收尾',source='record-real-acceptance-2026-10-25.evidence/guard-tests.json',source_run_id=None,
      observed='上午合成单测 7/7；真实模型调用 0',reason='测试源、读取前派发守卫和覆盖计算未变；只复用该局部断言，不声称本轮真实模型触发守卫'),
 dict(case='纯文本收尾重试',source='record-real-acceptance-2026-10-25.evidence/check-4de58396-a5e0-4085-a867-83533e81509a.json',source_run_id='4de58396-a5e0-4085-a867-83533e81509a',
      observed='上午 text_only 重试成功；异常调用 failure 未观察到',reason='收尾重试代码未变；当前报告合法性和续读成功另外重跑'),
])
r.dump('reused-evidence.json',reuse)

report_path=r.OUT.parent/'record-real-acceptance-2026-10-25b.md'
draft_path=r.OUT.parent/'record-real-acceptance-2026-10-25b.registration-draft.json'
report_ref=report_path.relative_to(r.ROOT).as_posix(); ev=r.OUT.relative_to(r.ROOT).as_posix()
window=read('window.json'); dataset=read('dataset.json')
warning_count=sum(d['host_fill_warnings']['gaps_filled_by_host'] for d in reports)
lines=['# 病历能力主干增量重新取证（2026-10-25b）','','## 结论','',
 '**8 项通过本轮登记取证，READY，等待独立审阅及批准。** 正式登记未修改；草稿 approved_by / approved_at 均为 null。通过仅指精确绑定、材料交付、来源、算术及明确失败语义；不批准临床判断。','',
 '| binding | 结论 | 本轮真实依据 |','|---|---|---|']
for b,reason in zip(r.BINDINGS,reasons):lines.append(f'| `{b}` | 通过 | {reason} |')
lines+=['','## 目标与边界','',
 '目标：在 383e1e6be 对上午失效的 8 项登记增量重取证。完成条件：每项至少一例当前真实成功；精确 general_record_check 模板与原文工具各至少三例当前成功；补缺 gaps 容错证据；前后指纹一致；交付未批准草稿。Now 为本次取证；Later 为临床复核及未覆盖分支；Not needed 为后端修改、扩展评测、改资产、正式登记或发布。','',
 '已先读 AGENTS.md 的 Decision and Execution Standard，再读开发指南、技能创建协议、能力来源索引、现有验收协议及上午报告/草稿/证据。当前任务不创建、改造或接线 skill，复用既有资产；生产文件实现阶段及新接线审批 N/A。开发指南指向的 tasks/skill-framework-v2/goal-2026-10-16.md 在本检出缺失，未据此推断能力。','',
 '客户端仅访问 http://127.0.0.1:8000 和本机 pharmacy_review；全部 SQL 事务先设 SET TRANSACTION READ ONLY。无认证令牌、无 SSH/SCP。未读取敏感配置或密钥、未打印环境变量；执行器阻止敏感文件读取、外网连接和工作区外文件写入。服务端沿用用户已重启的既有模型路由。未改 backend/，未修改已有技能/版本/病历/资料/用户数据，不动 PPI 表格技能 963721a2 / b28d80d2；只新建下列试跑及正常派生证据。','',
 'stale_acceptance.py 先执行后取证：8 项均 stale。使用上午相同的内存 CatalogOnlySettings 替换 get_settings，敏感路径门禁开启；不加载实际配置；8 个实现 hash 与本机实时目录 API 全部匹配。来源及原脚本 sha256 见 stale-before.json。','',
 '## 变化影响分析与缩减依据','',
 '上午运行代码为 9a4858d8fd594e459258886a5be5cd6e97fe03c6。之后 #1141 合入上午报告和正式登记，#1142 合入本次容错。backend 的增量只有结果合同、对应单测及登记 JSON；29 项指纹依赖中只有 patient_record_result_contract.py 改变。','',
 'validate_report 的 report_like 在判断报告形状时为缺失的 gaps 提供 []，随后显式补字段并记 gaps_filled_by_host；未改变 facts/issues 必填、错误绑定拒绝、引用核对、宿主覆盖缺口计算。报告完成度、问题保留可能受影响，所以当前真实报告、每个 binding 的成功及来源必须重核。输入/权限/容量拒绝、原文非法页、取消、读取前守卫只依赖未变路径，因此复用上午对应局部证据。','',
 'change-impact.json 记录 17 个相关文件对上午、当前 HEAD、服务主检出字节的核对；assets-observed.json 确认 5 个复用版本的发布/归档状态与 snapshot_digest 一致。previous-evidence-read-receipt.json 记录上午 44 个证据文件的读取 hash，reused-evidence.json 逐条记录复用理由和 run_id。复用旧报告不替代本轮真实成功；原 b854875c 的形状错误不能追认就是缺 gaps，其旧 not_completed 也不作为当前缺陷。','',
 '## 版本与指纹','',
 '| 项目 | 值 |','|---|---|',
 '| 分支 | chore/record-capability-reproof-1025b；起始工作区干净 |',
 f"| code_revision | `{before['code_revision']}`；服务主检出相同 |",
 '| 监听身份 | 取证前 PID 16731 / 16737，8000，cwd=/Users/ryan/Documents/dev/vscodeprjs/yxdp2；用户已在此主干重启 |',
 f"| catalog_revision | `{before['catalog_revision']}` |",
 f"| 依赖映射 sha256 | `{before['dependencies_hash']}`，29 项 |",
 "| 序列化 | sha256(json.dumps(dependencies, sort_keys=True, separators=(',', ':')).encode()) |",
 f"| 取证窗口 | {window['start']} 至 {window['end']} |",'',
 'snapshot-before.json 与 snapshot-after.json 完全一致；8 个 implementation_hash、目录 revision、完整依赖映射 hash 均前后一致；服务主检出依赖字节与工作区一致。监听 cwd、同 revision、字节 hash 及用户重启说明构成部署外部关联；运行本身未内嵌逐次目录指纹，不声称进程内逐调用代码证明。','',
 '| binding | implementation_hash | 前后 |','|---|---|---|']
for b in r.BINDINGS:lines.append(f"| `{b}` | `{before['bindings'][b]['implementation_hash']}` | 一致 |")
lines+=['','## 数据集','',
 f"与上午同一四份病历，重新核对 version/file hash；dataset_hash=`{dataset['dataset_hash']}`。完整病历标识、正文和摘录只在内存核对，落盘保留版本前八位和脱敏 hash。",
 "record_hash=sha256('yxdp2-record-acceptance-20261021|' + version_id + '|' + file_sha256)，按历史顺序对四个 record_hash 的紧凑 JSON 数组再 sha256。",'',
 '| 版本前八位 | 来源 | record_hash |','|---|---|---|']
for d in dataset['records']:lines.append(f"| {d['version_prefix']} | {d['source_kind']} | `{d['record_hash']}` |")
lines+=['','## 本轮运行清单','',
 '沿用当前单跑 e6464651 / ae9587b5、批量 wrapper 26048a75 / 68076410、材料 2b37e769 / fe86e2d3、长页 2b37e769 / 43a8eb7b；归档原版 ff216cd0 / d204445a 仅管理员 preview-stream，不恢复归档。两份材料亦使用既有管理员试跑。普通详情不暴露 studio_eval 时，以同机 DB 的 output_object、agent_trace 和冻结输入核对。','',
 '| run_id | 用途 | 技能版本前八位 | 病历版本前八位 | 状态 / 完成度 | 引用通过 | 模型调用 |','|---|---|---|---|---|---|---|']
for it in inventory:
    if not it.get('run_id'):continue
    d=checks[it['run_id']]; c=d.get('citations',{})
    lines.append(f"| `{d['run_id']}` | {it['name']} | {d['skill_version_id'][:8]} | {d.get('version_prefix') or '—'} | {d['status']} / {d.get('completion') or '—'} | {str(c.get('passed',0))+'/'+str(c.get('total',0)) if c else '—'} | {call_counts[d['run_id']]} |")
lines+=['','每 binding 的当前成功 run_id 见 binding-evidence.json 及草稿 metrics.fresh_success_run_ids。单跑结束后再批量，未主动制造同病历并发争锁。','',
 '## 本轮正向核对及缺 gaps 证据','',
 '| 核对项 | 当前结果 |','|---|---|',
 f"| 报告绑定 | {len(reports)}/{len(reports)} 一致；完成度 {summary['report_completions']} |",
 f"| 精确模板 | {len(general)} 次冻结为 check_one_record / v1 / general_record_check，{len(completed)} 次 completed |",
 f"| 病历引用 | {cit.get('passed',0)}/{cit.get('total',0)} 同病历、同运行、逐字、已交付且可引用 |",
 f"| 依据 | {basis.get('passed',0)}/{basis.get('total',0)} 同运行、真实交付、文档/切片身份及摘录核对通过 |",
 f"| 材料覆盖 | {summary['consistent_blocks']}/{summary['material_blocks']} 块 expected=delivered+pending；pending 明示 |",
 f"| 原版基本/诊断首包 | {basic['delivered_count']}/{basic['expected_count']}、{diagnosis['delivered_count']}/{diagnosis['expected_count']}；pending=0 |",
 f"| 用药台账 | {[d['ledger']['actual'] for d in material]} / {[d['ledger']['expected'] for d in material]}；缺失、多余、重复均 0 |",
 f"| 预取算术 | 8/8 独立复算：{dict(collections.Counter(c['kind'] for c in computed))}；未将循环工具摘要当额外算术证明 |",
 f"| 缺计算输入 | 两次材料试跑分别 {sum(c['status']=='missing' for c in material[0]['computations'])}、{sum(c['status']=='missing' for c in material[1]['computations'])} 个 missing；不当作 computed |",
 f"| 冻结预算 | {len(reports)}/{len(reports)} 模型、C 公式及绑定 parse 全文字符量一致 |",
 f"| 原文读取 | {summary['tools'].get('patient_record_read_original',0)} 次；补读引用 {cit.get('read_original_citations',0)} 处；{len(original_success)} 个 completed 运行读取成功且被引用 |",
 f"| 长页续读 | `{long['run_id']}` continuation {long['read_original']['continuation_calls']} 次，续读引用 {long['citations'].get('continuation_citations',0)} 处通过；不声称 has_more=false |",
 f"| 批量 | 原顺序 3/3；concurrency={batch['configured_concurrency']}；子运行 status=success 2 个；条目 {batch['counts']['success']} success / {batch['counts']['partial']} partial / {batch['counts']['failed']} failed |",
 f"| 缺 gaps | 当前定向合成单测 8/8；真实轨迹 gaps_filled_by_host warning 计数 {warning_count} |",'',
 '引用逐条对 patient_record_returned_sources 核查绑定身份、逐字正文、宿主交付区间和 citation_eligible；依据对本轮交付列表及 retrieval_chunks 核对。算术重新核对已交付的起止时间、时间差、剂量/体重与 bid ×2。每份报告冻结模型、C 预算公式及绑定 parse 全文字符量也独立复核。台账齐全、运行 success、报告 completed 分别证明不同事实；不等于临床判断通过。','',
 '缺 gaps 的主证据来自当前 backend/tests/unit/test_patient_record_result_contract.py:74 的现有测试：删除 gaps 后 status=success、原问题保留且 audit.warning 含 gaps_filled_by_host；继续删除 issues 仍拒绝。另在本轮执行器用相同 fixture 补测缺 facts 拒绝、缺 gaps 与显式 gaps=[] 的 output_object 完全一致。相邻 encounter_ref、坏报告数组/结构和非法来源边界一起通过。gaps-tests.json 记录 6 个现有测试及 2 个补充测试、测试源 sha256；来源为合成单测，非真实病历故障注入。执行器只隔离统一引导、合成配置、网络和临时目录，不改后端逻辑或原测试。单测模型/DB 调用均 0。','']
for d in reports:
    if d['completion']!='completed' or d['contract_rejections']:
        lines.append(f"- `{d['run_id']}`：{d['completion']}，gap 计数 {d['gaps']}，合同拒绝原因 {d['rejection_reasons']}；不计入完整成功。")
lines+=['','## 负例清单：复用边界逐项登记','',
 '下表均引用上午局部证据，本轮不冒称已重跑。代码未变依据见 change-impact.json；完整来源、理由及 run_id 见 reused-evidence.json。预持久化拒绝、成员只读查询和合成测试本来没有 general_run_id，明确记 N/A。','',
 '| 用例 | 上午结果 | 来源 / run_id | 复用理由 |','|---|---|---|']
for x in reuse:
    obs=x['observed']
    if isinstance(obs,dict):
        reason=obs.get('error_code') or ','.join(obs.get('validation_types',[])) or ('ready='+str(obs['ready']) if 'ready' in obs else '正常返回')
        obs=f"HTTP {obs['http']} / {reason}；新运行 {obs['run_count_delta']}"
    lines.append(f"| {x['case']} | {obs} | {x['source'].split('/')[-1]}；{x.get('source_run_id') or 'N/A'} | {x['reason']} |")
lines+=['','上表不复用旧报告的 completed 结论。当前负例还包含：三项批量的不存在项、材料缺计算输入和 partial 显式降级，以及本轮缺 facts/issues、坏结构、非法来源的合成拒绝。当前运行的合同拒绝和完成度如上，保留所有失败/降级样本，不静默重试替换。','',
 '## 模型统计与新建对象','',
 f"按本轮 {len(checks)} 个显式 run_id 关联 llm_call_audit，逐 HTTP attempt 共 **{totals['calls']} 次**；模型均 **qwen3.8-27b**，非 qwen={totals['non_qwen_calls']}，**MiniMax 模型或端点调用={totals['minimax_calls']}**，缺原始端点审计={totals['missing_raw_endpoint']}。端点只在 DB 内计算禁用匹配布尔/计数，不输出原值。上午全量 87 次调用仅作历史统计，不并入当前调用数；本轮定向单测为 8/8，无真实模型调用。",
 '每 run 调用数见运行清单；按 task/model/status_code 汇总见 summary.json。所有调用 task 均为 patient_record_skill_run、HTTP status 均为 200。本轮每次真实启动前核验病历路由为 qwen3.8-27b，供应商与模型启用且非禁用端点；结束再核验一次。','',
 f"- 新建 general_runs：{len(checks)} 个，全部 ID 见上述运行清单及 inventory.json；父子关系见 batch.json / summary.json。",
 f"- 正常派生对象计数：{summary['new_objects']}；llm_call_audit {totals['calls']} 条。",
 '- 新技能 0、新版本 0、新发布 0；没有删除、归档、恢复、修改已有资产或用户数据。',
 '- 文件仅本报告、同名 registration-draft.json 及本轮 .evidence/（执行器、脱敏摘要、合成测试目录）；文件清单及 hash 见 manifest.json。无 commit/push。','',
 '## 与上午版差异','',
 '| 项目 | 上午 | 本轮增量 |','|---|---|---|',
 '| revision | 9a4858d8f | 383e1e6be；只增加缺 gaps 容错的生产改动 |',
 '| 指纹 | 8 项在上午 revision 通过 | 8 项先确认 stale，重算新指纹且前后一致 |',
 f"| 真实运行 | 13 个，87 次模型调用 | {len(checks)} 个，{totals['calls']} 次；覆盖清单不同，不作性能比较 |",
 f"| 精确一般模板 | 7 次常规检查 6 次 completed，另有长页 | 本轮精确模板含长页 {len(general)} 次，{len(completed)} 次 completed；逐条而非混同比例 |",
 f"| 引用 / 依据 | 58/58、22/22 | {cit.get('passed',0)}/{cit.get('total',0)}、{basis.get('passed',0)}/{basis.get('total',0)} |",
 '| 算术 / 台账 | 8/8、29/29+8/8 | 原数据集及版本重跑，重新逐项核对 |',
 '| 负例 | 全清单重跑及守卫单测 | 未变局部路径引用上午证据；当前报告不复用 |',
 '| 缺 gaps | 未定向证明 | 当前新增容错单测及相邻边界 8/8 |','',
 '## 未验证点与结论边界','',
 '临床判断、not_applicable 分类、剂量临床适用性和源 PDF 图像未复核；空检索精确执行、未知/过期 cursor、院内快照 unit 定位、供应商 4xx 降级、未观察到的异常收尾、#1139 漏 basis 声明专项注入、指定 pending_reads 字段补读、300 份真实容量、普通工作流 50 项、同病历并发争锁、四步创建 UI、成员安装后运行越权均未验证。本轮未重复权限/容量/取消等未变路径，复用不等于新 revision 全量回归。','',
 '长页证明续读成功及被引用，未证明全部读完。第 7 次守卫复用上午合成证据，不冒充本轮真实轨迹。缺 gaps 的确定性证明来自单测；warning 计数单列，不能倒推上午形状错误根因。报告 partial 和宿主 pending 按实际结果保留。','',
 '**READY**：满足本次增量重新取证条件；只交付草稿，等待独立审阅和批准，正式登记仍 stale。','']
report_path.write_text('\n'.join(lines))

old_draft=json.loads((r.OUT.parent/'record-real-acceptance-2026-10-25.registration-draft.json').read_text())
common=dict(acceptance_date='2026-10-25',acceptance_round='2026-10-25b',dataset_hash=dataset['dataset_hash'],
 catalog_revision=before['catalog_revision'],dependencies_hash=before['dependencies_hash'],
 evidence_summary_ref=ev+'/summary.json',model_calls=totals['calls'],model_name='qwen3.8-27b',minimax_calls=0,
 reused_evidence_ref=ev+'/reused-evidence.json',gaps_test_evidence_ref=ev+'/gaps-tests.json',gaps_tests_passed=8,
 gaps_filled_by_host_trace_warnings=warning_count,prior_model_calls=87)
specific=[
 dict(run_ids=[d['run_id'] for d in reports],reports=len(reports),binding_matches_output=len(reports)),
 dict(run_ids=[batch['run_id']]+[d['run_id'] for d in batch['children']],parent_run_id=batch['run_id'],child_run_ids=[d['run_id'] for d in batch['children']],ordered_items_matching=3,unavailable_items_failed=1,configured_concurrency=batch['configured_concurrency'],batch_evidence_ref=ev+'/batch.json'),
 dict(run_ids=[d['run_id'] for d in material],computed=8,computed_verified=8,kinds=dict(collections.Counter(c['kind'] for c in computed))),
 dict(run_ids=[original['run_id']]+[d['run_id'] for d in material],original_coverage=basic),
 dict(run_ids=[original['run_id']]+[d['run_id'] for d in material],original_coverage=diagnosis),
 dict(run_ids=[d['run_id'] for d in material],ledger_expected=sum(d['ledger']['expected'] for d in material),ledger_actual=sum(d['ledger']['actual'] for d in material),per_run=[d['ledger']['actual'] for d in material],missing=0,extra=0,duplicates=0),
 dict(run_ids=[d['run_id'] for d in general],check_runs=len(general),completed=len(completed),clinical_review='待药师'),
 dict(run_ids=[d['run_id'] for d in reports if d['read_original']['calls']],successful_completed_runs=len(original_success),calls=summary['tools'].get('patient_record_read_original',0),citations_verified=cit.get('read_original_citations',0),continuation_run_id=long['run_id'],continuation_calls=long['read_original']['continuation_calls'],continuation_citations_verified=long['citations'].get('continuation_citations',0)),
]
records=[]
for binding,success,metrics in zip(r.BINDINGS,fresh,specific):
    old=next(x for x in old_draft['records'] if x['binding_ref']==binding)
    records.append(dict(record_id=old['record_id'],kind='real_data',entry_ref=old['entry_ref'],binding_ref=binding,status='passed',
      code_revision=before['code_revision'],implementation_hash=before['bindings'][binding]['implementation_hash'],dependencies=before['dependencies'],
      dataset_ref=report_ref+'#数据集',protocol_ref=old['protocol_ref'],result_ref=report_ref,
      result_hash=hashlib.sha256(report_path.read_bytes()).hexdigest(),metrics={**common,**metrics,'fresh_success_run_ids':success},
      limitations=old['limitations']+['本轮为增量取证：未变局部负例引用上午证据；不是全部分支在新 revision 重跑。','缺 gaps 主证明为合成单测，不倒推历史报告形状错误根因。'],approved_by=None,approved_at=None))
draft=dict(schema_version=old_draft['schema_version'],note='2026-10-25b 本机增量重新取证草稿；8 项通过，尚未独立批准，未更新正式登记。',
 code_revision=before['code_revision'],catalog_revision=before['catalog_revision'],dependencies_hash=before['dependencies_hash'],records=records)
draft_path.write_text(json.dumps(draft,ensure_ascii=False,indent=2)+'\n')
import sys
sys.path.insert(0,str(r.ROOT/'backend'))
from app.schemas.runtime_capability_catalog import AcceptanceIndex
AcceptanceIndex.model_validate(dict(schema_version='runtime_capability_acceptance_v1',records=records))
print('8 项报告与未批准草稿已生成；当前真实运行',len(checks),'模型调用',totals['calls'],'模板完整成功',len(completed),'原文完整成功',len(original_success))
