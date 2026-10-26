"""核对交付文件、登记字段、隐私标识及写入边界。"""
import safety
import hashlib
import json
import subprocess
import reproof as r

report=r.OUT.parent/'record-real-acceptance-2026-10-25f.md'
draft_path=r.OUT.parent/'record-real-acceptance-2026-10-25f.registration-draft.json'
draft=json.loads(draft_path.read_text())
records=draft['records']; snapshot=json.loads((r.OUT/'snapshot-before.json').read_text())
summary=json.loads((r.OUT/'summary.json').read_text())
assert len(records)==8 and {d['binding_ref'] for d in records}==set(r.BINDINGS)
assert snapshot==json.loads((r.OUT/'snapshot-after.json').read_text())
assert all(d['approved_by'] is None and d['approved_at'] is None for d in records)
assert all(d['code_revision']==snapshot['code_revision'] and d['dependencies']==snapshot['dependencies']
    and d['implementation_hash']==snapshot['bindings'][d['binding_ref']]['implementation_hash']
    and d['result_hash']==hashlib.sha256(report.read_bytes()).hexdigest()
    and ((d['status']=='passed' and d['metrics']['fresh_success_run_ids']) or (d['status']=='pending' and not d['metrics']['fresh_success_run_ids'])) for d in records)
assert draft['code_revision']==snapshot['code_revision']

identifiers=set()
ids=[x['run_id'] for x in json.loads((r.OUT/'inventory.json').read_text())]
with r.db() as conn:
    rows=conn.execute('SELECT DISTINCT v.encounter_id,v.version_id,v.document_id,v.file_id,v.parse_run_id FROM encounter_versions v JOIN encounter_run_bindings b USING(version_id) WHERE b.run_id=any(%s)',(ids,)).fetchall()
    for row in rows:identifiers.update(v for v in row.values() if isinstance(v,str) and v)
text_files=[report,draft_path]+[p for p in r.OUT.rglob('*') if p.is_file()]
assert all(not any(value in p.read_text() for value in identifiers) for p in text_files)
# 正文、病人姓名等自由文本从未进入落盘白名单；此扫描另防完整内部病历标识泄露。
formal='backend/app/services/runtime_capability_acceptance.json'
formal_bytes=(r.ROOT/formal).read_bytes()
assert formal_bytes==subprocess.check_output(['git','show',snapshot['code_revision']+':'+formal],cwd=r.ROOT)
assert subprocess.check_output(['git','diff','--name-only'],cwd=r.ROOT,text=True)==''
untracked=subprocess.check_output(['git','ls-files','--others','--exclude-standard'],cwd=r.ROOT,text=True).splitlines()
allowed=[str(p.relative_to(r.ROOT)) for p in (report,draft_path)]
assert all(name in allowed or name.startswith(str(r.OUT.relative_to(r.ROOT))+'/') for name in untracked)
result=dict(report_sha256=hashlib.sha256(report.read_bytes()).hexdigest(),draft_records=8,
 passed_records=sum(d['status']=='passed' for d in records),pending_records=sum(d['status']=='pending' for d in records),
 approved_by_empty=True,approved_at_empty=True,result_hashes_match=True,front_back_snapshot_equal=True,
 all_binding_implementation_hashes_match=True,full_record_identifier_scan_passed=True,
 formal_acceptance_unchanged=True,formal_acceptance_sha256=hashlib.sha256(formal_bytes).hexdigest(),
 tracked_diff_empty=True,untracked_files_confined_to_task=True,model_calls=summary['model_totals']['calls'],
 minimax_calls=summary['model_totals']['minimax_calls'])
r.dump('delivery-check.json',result)
files=[]
for path in sorted([report,draft_path]+[p for p in r.OUT.rglob('*') if p.is_file() and p.name!='manifest.json']):
    files.append(dict(path=path.relative_to(r.ROOT).as_posix(),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),bytes=path.stat().st_size))
r.dump('manifest.json',dict(method='不包含 manifest 自身；报告/草稿/所有证据文件的最终字节',files=files))
print(json.dumps(result,ensure_ascii=False))
