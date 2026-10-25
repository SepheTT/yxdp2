"""保留25f原交付，合并限次补证，校验未批准草稿与文件边界。"""
import safety
import collections
import copy
import hashlib
import json
import subprocess
import sys
import continue_medications as m

r = m.r
BASE, OUT = m.BASE, m.OUT
REPORT = BASE.parent / 'record-real-acceptance-2026-10-25f.md'
DRAFT = BASE.parent / 'record-real-acceptance-2026-10-25f.registration-draft.json'
ARCHIVE = OUT / 'original-25f-delivery'
ARCHIVE.mkdir(exist_ok=True)
def read(path): return json.loads(path.read_text())
def write(path, value): path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + '\n')
def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def merge(a, b): return dict(collections.Counter(a) + collections.Counter(b))

for path in [REPORT, DRAFT] + [BASE / n for n in ('summary.json', 'inventory.json', 'binding-evidence.json', 'delivery-check.json', 'manifest.json')]:
    saved = ARCHIVE / path.name
    if not saved.exists(): saved.write_bytes(path.read_bytes())

old = read(ARCHIVE / 'summary.json')
new = read(OUT / 'summary.json')
before, after = [read(OUT / ('snapshot-' + p + '.json')) for p in ('before', 'after')]
assert before == after
assert before['code_revision'] == before['service_revision'] == m.TARGET
stale_a, stale_b = [read(OUT / ('stale-' + p + '.json')) for p in ('before', 'after')]
assert stale_a['stale_bindings'] == stale_b['stale_bindings'] == sorted(r.BINDINGS)
assert stale_a['all_binding_hashes_match_live_api'] and stale_b['all_binding_hashes_match_live_api']
assert new['strict_success_run_ids']
added = read(OUT / 'inventory.json')
assert sum(x['material_count'] == 29 for x in added) <= 3
assert sum(x['material_count'] == 8 for x in added) <= 3
current = {x['run_id']: read(OUT / ('check-' + x['run_id'] + '.json')) for x in added}
success = new['strict_success_run_ids']
assert all(current[x]['strict_success'] for x in success)

summary = copy.deepcopy(old)
for key in ('run_count', 'report_count', 'bindings_ok', 'material_blocks', 'consistent_blocks', 'coverage_incomplete_gap_count', 'coverage_incomplete_gaps_without_reasons'):
    summary[key] = old[key] + new[key]
for key in ('report_completions', 'citations', 'basis', 'tools', 'model_totals', 'new_objects', 'stop_reasons', 'coverage_incomplete_reasons', 'result_completion_http', 'result_completion_states'):
    # 保留原有零值字段，避免把零次禁用调用误写成缺字段。
    summary[key] = {k: old[key].get(k, 0) + new[key].get(k, 0) for k in old[key].keys() | new[key].keys()}
summary['model_audit'] += new['model_audit']
summary['new_runs'] += [dict(run_id=x['run_id'], parent_run_id=None, status=x['status']) for x in added]
summary.update(code_revision=m.TARGET, original_evidence_revision=before['checkout_revision'], supplemental_evidence_ref=str(OUT.relative_to(r.ROOT)) + '/summary.json', supplemental_run_ids=[x['run_id'] for x in added], current_revision_success_run_ids=success,
  original_window=old.get('window'), supplemental_window=read(OUT / 'window.json'), get_report_unchanged=old['get_report_unchanged'] and new['get_report_unchanged'])
write(BASE / 'summary.json', summary)
original_items = read(ARCHIVE / 'inventory.json')
for item in original_items: item['code_revision'] = before['checkout_revision']
write(BASE / 'inventory.json', original_items + added)

binding = read(ARCHIVE / 'binding-evidence.json')
for row in binding:
    previous_success = row.pop('fresh_success_run_ids')
    is_med = row['binding_ref'] == 'material.record.medications:material_plan'
    row.update(conclusion='passed', fresh_success_run_ids=success if is_med else [], reused_success_run_ids=[] if is_med else previous_success,
      evidence_revision=m.TARGET if is_med else before['checkout_revision'], baseline_revision=m.TARGET, fingerprints_unchanged=True)
    if is_med: row['reason'] = '当前29项首轮success/completed；台账29/29 complete，无缺失/多余/重复，行级与维度级not_checked均0；29项均not_applicable。'
write(BASE / 'binding-evidence.json', binding)

window = read(OUT / 'window.json')
ev = BASE.relative_to(r.ROOT).as_posix()
sup = OUT.relative_to(r.ROOT).as_posix()
lines = ['# 病历能力主干增量重新取证（2026-10-25f，补证更新）', '',
 '**READY：8/8 项通过限定范围取证；等待独立审阅，草稿未批准。** 正式登记未改，全部 approved_by/approved_at 为 null。通过仅覆盖冻结输入、材料、来源、算术及失败语义，不批准临床判断。', '',
 '## 每项结论', '', '| binding | 结论 | 证据与复用范围 |', '|---|---|---|']
for row in binding:
    lines.append(f"| `{row['binding_ref']}` | 通过 | {'当前补跑' if row['fresh_success_run_ids'] else '沿用25f原证据（1a473bae3），指纹一致'}；{row['reason']} |")
lines += ['', '## 目标与边界', '',
 '在基线 `788d05f03` 上补齐 `material.record.medications` 的同一29项输入。完成条件：运行 success、报告 completed、台账条目完整且行级/维度均无 not_checked；每种输入最多3次，成功即停。首轮达到门槛，29项1/3次、8项0/3次，8项旧partial保留。其余7项按用户明确授权，在8项依赖及implementation指纹一致后沿用25f原证据，不冒称在新revision全部重跑。', '',
 'Now：真实补跑、核对、更新报告/证据/未批准草稿。Later：药师复核、独立审批及原未覆盖分支。Not needed：生产修复、修改资产、正式登记、发布或扩大评测。已重读AGENTS、开发指南、技能创建协议、能力来源索引与原验收协议；不创建、改造或接线skill，生产实现/接线审批N/A。', '',
 '取证脚本先丢弃继承环境映射，并启用敏感文件/写入/网络审计门禁；不读取或打印 .env、凭据文件或真实环境变量。SQL一律先 SET TRANSACTION READ ONLY，仅访问127.0.0.1:8000及指定本机PG；原文/完整病历标识仅内存核对，落盘为白名单摘要。不改backend生产代码、既有技能/版本/病历/资料/用户数据、963721a2/b28d80d2或正式登记；未commit/push、未SSH。只新增preview运行及正常派生审计数据和25f交付文件。', '',
 '## 版本、部署与指纹', '',
 f"- 当前基线/服务主检出：`{m.TARGET}`；工作树HEAD保持 `{before['checkout_revision']}`，没有切分支或改生产文件。",
 '- `git diff 1a473bae3 788d05f03`仅 `backend/app/services/tool_loop_budget.py` 两处收尾提示文本变化。目录29项依赖无变化；12个单独核对的运行/显示文件中仅该文件hash变化，服务主检出字节逐个等于788d05f03 Git对象。',
 f"- catalog_revision：`{before['catalog_revision']}`。",
 f"- dependencies_hash：`{before['dependencies_hash']}`（紧凑有序JSON的SHA256）。",
 '- 8项implementation_hash与原25f完全一致，补证前后snapshot完全一致；冻结技能版本/发布状态/snapshot_digest及监听PID/cwd前后相同。监听cwd为主检出，部署关联依赖用户已重启说明、监听身份和版本字节；非逐调用内嵌代码hash。',
 f"- 补证窗口：{window['start']} 至 {window['end']}。详见 `{sup}/snapshot-before.json`、`snapshot-after.json`、`listener-before/after.json`、`assets-before/after.json`。", '',
 '| binding | implementation_hash | 与原25f/补证前后 |', '|---|---|---|']
for b in r.BINDINGS: lines.append(f"| `{b}` | `{before['bindings'][b]['implementation_hash']}` | 一致 / 一致 |")
lines += ['', '## 数据集', '',
 f"沿用原四例，dataset_hash=`{read(BASE / 'dataset.json')['dataset_hash']}`。版本/file hash已现场重核；摘要见dataset.json，不输出患者身份。补跑从原run读取同一skill_id、skill_version_id与general_input，仅内存重放；请求SHA256、原run关联及材料声明/prefetch双hash逐字段一致证据见补证request-provenance.json和prefetch-consistency.json。确定性结果仅去除跨运行fact_ids后比较，完全一致（本29项输入0 computed/132 missing，未抹去缺口）。", '',
 '## 补跑逐次记录', '', '| run_id | 输入/本次尝试 | 运行/报告 | 台账 | 行/维度not_checked | KB交付遗漏 | GET完成状态 |', '|---|---|---|---|---|---|---|']
for item in added:
    d = current[item['run_id']]
    lines.append(f"| `{item['run_id']}` | {item['material_count']}项 / {item['attempt']} | {d['status']} / {d['completion']} | {d['ledger']['actual']}/{d['ledger']['expected']}，{d['ledger']['status']}；29项not_applicable | {d['medication_completion']['not_checked_rows']} / {d['medication_completion']['not_checked_dimension_count']} | {sum(d['kb_omission_reasons'].values())} | HTTP {d['result_completion_http']}；N/A（studio_eval） |")
lines += ['',
 f"新增1次模型HTTP attempt，qwen3.8-27b，HTTP 200；MiniMax模型/端点调用0，非Qwen调用0，缺原始端点审计0。运行耗时{current[success[0]]['duration_ms']/1000:.3f}秒；started_at为空，如实保留，不虚构开始时间。病历引用2/2通过同病历同运行、逐字、实际交付范围及可引用性核对；合同拒绝0、JSON解析错误0、coverage_incomplete 0，GET前后报告hash不变。无record_finding调用、无停止原因记录，不能推断不存在的停止码。",
 f"新增派生对象：{json.dumps(new['new_objects'], ensure_ascii=False, sort_keys=True)}。技能/版本为本补证窗口计数，其他按显式run_id计。", '',
 '## 失败记录保留与累计统计', '',
 '补证首轮即成功，本次没有失败尝试。原25f的失败/partial未覆盖或改写，原始9次运行及逐次拒绝/停止/GET标签、源核对、计算保留、负例边界、157项定向合成测试记录完整保留。原报告、草稿和汇总原字节另存补证目录original-25f-delivery；这些合成测试是1a473bae3时已执行记录，本次未重新运行，不称为788d05f03新测试。', '',
 '| 原run_id | 材料/次数 | 报告与已查结果 | 原失败证据 |', '|---|---|---|---|',
 '| `d029f1e3-40ef-49aa-9406-23f0985b1b6d` | 29项 / 原第1次 | partial；29/29，28项not_applicable、1项not_checked | 10个维度not_checked；KB遗漏retrieval_deadline_exceeded（本次重新核对）；同期构建负载为用户提供背景，未在本次独立重现。 |',
 '| `06d62e32-63e0-4228-a358-5b96c3975bfa` | 29项 / 原第2次 | partial；29/29，28项not_applicable、1项not_checked | 首轮JSON解析错误1次；第二轮scope_decision修复后保留not_checked（原trace本次重新核对）。 |',
 '| `8bdf8e90-6360-45be-8539-8b82e1fddf2b` | 8项 / 原第1次 | partial；8/8，仍有未查维度 | 原partial完整保留；本次29项已满足binding门槛，8项不重跑。 |', '',
 f"累计10个运行、9份病历报告，完成度{json.dumps(summary['report_completions'], ensure_ascii=False, sort_keys=True)}；模型调用82次（原81+补1），禁用模型/端点0。引用51/51、依据13/13、材料块27/27覆盖计数自洽。原计算证据动态选入/保留6/6、原文工具4例完整成功、精确模板4例完整成功均沿用；补跑不增加这些原runtime的成功计数。", '',
 '## stale前后与交付', '',
 '补证stale前8项、后8项，集合相同；目录API的8项hash与隔离执行原stale_acceptance.py结果一致。隔离仅替换内存功能开关，未调用真实配置加载；工作树相关目录依赖与服务字节已逐个核对一致。正式登记未写回且草稿未批准，stale不减少符合现状，不能将8/8取证写成正式accepted。', '',
 '当前草稿以788d05f03为基线。7项分别记录reused_success_run_ids和原证据revision，fresh_success_run_ids为空；用药材料记录本次fresh_success_run_ids。报告/草稿引用当前补证snapshot；根snapshot-before/after、runtime-code-hashes及原脚本仍是原阶段历史材料，禁止把它们当成当前revision。根summary/inventory/binding-evidence已合并，原始版本有归档；当前manifest与delivery-check重新核对最终字节、schema、审批空值、隐私标识和工作树边界。', '',
 '## 遗留风险', '',
 '- 当前29项均判not_applicable，无需维度对象；“维度not_checked为0”不表示逐一做了290个临床检查，类别/适用范围仍须药师复核。材料record.medications仍有projection_partial/undetermined_medications提示；completed按本次冻结任务范围解释。',
 '- 报告仍保留record_evidence_missing 1条、basis_not_found 16条及132项确定性计算missing；基本信息/诊断子块仍有pending。它们没有变成已查，也不因目标药品台账complete而消失。',
 '- 既有8项输入仍partial；本次证明29项当前成功，不证明所有输入稳定成功，单次成功不构成稳定性统计。',
 '- studio_eval正式GET为404，显示state/label为N/A；原正式报告completed与incomplete/coverage_unknown的独立状态、局部coverage_incomplete缺reasons仍保留。',
 '- 原版首跑1次computed因最终JSON不可解析，模型选择状态未知；真实粘连日期成功只含完整年份。分页/续读/异常收尾等原未覆盖分支与部署非逐调用hash关联限制不变。',
 '- 正式登记、药师结论、独立审批与发布均未执行。', '',
 '**READY：8/8项限定范围取证完成；未批准草稿交付。**', '']
REPORT.write_text('\n'.join(lines))

draft = read(ARCHIVE / DRAFT.name)
for record in draft['records']:
    row = next(x for x in binding if x['binding_ref'] == record['binding_ref'])
    record.update(status='passed', code_revision=m.TARGET, result_hash=sha(REPORT), approved_by=None, approved_at=None)
    metrics = record['metrics']
    metrics.update(model_calls=summary['model_totals']['calls'], created_run_ids=[x['run_id'] for x in original_items + added], report_completions=summary['report_completions'],
      result_completion_http=summary['result_completion_http'], supplemental_evidence_ref=sup + '/summary.json', supplemental_snapshot_ref=sup + '/snapshot-before.json',
      evidence_revision=row['evidence_revision'], evidence_reused_from_revision=None if row['fresh_success_run_ids'] else before['checkout_revision'],
      reused_success_run_ids=row['reused_success_run_ids'], fresh_success_run_ids=row['fresh_success_run_ids'], fingerprint_unchanged=True)
    if row['fresh_success_run_ids']:
        materials = [read(BASE / ('check-' + x['run_id'] + '.json')) for x in original_items if x['name'].startswith('材料计算-')] + list(current.values())
        metrics.update(run_ids=[x['run_id'] for x in materials], ledger_expected=sum(x['ledger']['expected'] for x in materials), ledger_actual=sum(x['ledger']['actual'] for x in materials),
          per_run=[x['ledger']['actual'] for x in materials], not_checked_rows_current=0, not_checked_dimensions_current=0, current_completed=1,
          supplemental_attempts_29=1, supplemental_attempts_8=0, strict_current_success=True, current_ledger_verdicts={'not_applicable':29})
        record['limitations'] = ['当前29项首轮完整成功；原3份材料partial全部保留，8项输入本次未重跑。', '29项均not_applicable，不等于290个临床维度逐项已查；类别/范围须药师复核。', 'record_evidence_missing、basis_not_found、预取missing及其他材料pending保留；不扩大为所有输入稳定成功。', 'studio_eval正式GET为404，state/label N/A；部署为外部版本关联。', '正式登记未改，未独立批准。']
    else:
        record['limitations'].append('当前基线788d05f03；本项沿用1a473bae3的25f成功证据，8项依赖/实现指纹一致；本次未重跑。')
draft.update(note='2026-10-25f补证更新：基线788d05f03；8/8项限定范围通过，7项沿用指纹一致的原25f证据、用药材料当前29项成功；未独立批准，正式登记未改。', code_revision=m.TARGET)
DRAFT.write_text(json.dumps(draft, ensure_ascii=False, indent=2) + '\n')

sys.path.insert(0, str(r.ROOT / 'backend'))
from app.schemas.runtime_capability_catalog import AcceptanceIndex
AcceptanceIndex.model_validate(dict(schema_version='runtime_capability_acceptance_v1', records=draft['records']))
assert len(draft['records']) == 8
assert all(x['status'] == 'passed' and x['approved_by'] is None and x['approved_at'] is None and x['result_hash'] == sha(REPORT)
  and x['dependencies'] == before['dependencies'] and x['implementation_hash'] == before['bindings'][x['binding_ref']]['implementation_hash'] for x in draft['records'])

identifiers = set()
with r.db() as c:
    ids = [x['run_id'] for x in original_items + added]
    rows = c.execute('SELECT DISTINCT v.encounter_id,v.version_id,v.document_id,v.file_id,v.parse_run_id FROM encounter_versions v JOIN encounter_run_bindings b USING(version_id) WHERE b.run_id=any(%s)', (ids,)).fetchall()
    for row in rows: identifiers.update(x for x in row.values() if isinstance(x, str) and x)
paths = [REPORT, DRAFT] + [p for p in BASE.rglob('*') if p.is_file()]
assert all(not any(x in p.read_text() for x in identifiers) for p in paths)
formal = 'backend/app/services/runtime_capability_acceptance.json'
assert (r.ROOT / formal).read_bytes() == subprocess.check_output(['git', 'show', m.TARGET + ':' + formal], cwd=r.ROOT)
assert subprocess.check_output(['git', 'diff', '--name-only'], cwd=r.ROOT, text=True) == ''
assert subprocess.check_output(['git', 'diff', '--cached', '--name-only'], cwd=r.ROOT, text=True) == ''
untracked = subprocess.check_output(['git', 'ls-files', '--others', '--exclude-standard'], cwd=r.ROOT, text=True).splitlines()
assert all(x in (str(REPORT.relative_to(r.ROOT)), str(DRAFT.relative_to(r.ROOT))) or x.startswith(str(BASE.relative_to(r.ROOT)) + '/') for x in untracked)
result = dict(report_sha256=sha(REPORT), draft_records=8, passed_records=8, pending_records=0, schema_valid=True, approved_by_empty=True, approved_at_empty=True,
  result_hashes_match=True, supplemental_snapshot_equal=True, all_binding_implementation_hashes_match=True, dependencies_unchanged=True, full_record_identifier_scan_passed=True,
  formal_acceptance_unchanged=True, formal_acceptance_sha256=sha(r.ROOT / formal), tracked_diff_empty=True, staged_diff_empty=True, untracked_files_confined_to_task=True,
  model_calls=summary['model_totals']['calls'], minimax_calls=0, supplemental_model_calls=new['model_totals']['calls'], stale_before=8, stale_after=8,
  reused_binding_count=7, fresh_binding_count=1, original_delivery_preserved=True)
write(BASE / 'delivery-check.json', result)
files = [dict(path=p.relative_to(r.ROOT).as_posix(), sha256=sha(p), bytes=p.stat().st_size) for p in sorted([REPORT, DRAFT] + [p for p in BASE.rglob('*') if p.is_file() and p != BASE / 'manifest.json'])]
write(BASE / 'manifest.json', dict(method='最终全部交付字节，不包含当前manifest自身；original-25f-delivery保存原始交付字节。', files=files))
print(json.dumps(result, ensure_ascii=False))
