"""25f 限次补证；复用原输入，仅保存无身份信息摘要。"""
import safety
import collections
import hashlib
import json
import subprocess
import sys
import reproof as r
from checks import check
from prepare import assets, listener

BASE = r.OUT
OUT = BASE / 'supplement-788d05f03'
OUT.mkdir(exist_ok=True)
r.OUT = OUT
TARGET = '788d05f030f0ca04b936171abf13d058ad04bb8b'

def read(path):
    return json.loads(path.read_text())

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()

def snapshot(phase):
    current = r.snapshot('snapshot-' + phase + '.json')
    current['checkout_revision'] = current['code_revision']
    current['code_revision'] = TARGET
    assert current['service_revision'] == TARGET
    previous = read(BASE / 'snapshot-after.json')
    assert current['dependencies'] == previous['dependencies']
    assert current['catalog_revision'] == previous['catalog_revision']
    assert current['service_dependency_bytes_match']
    assert all(current['bindings'][b]['implementation_hash'] == previous['bindings'][b]['implementation_hash'] for b in r.BINDINGS)
    changes = subprocess.check_output(['git', 'diff', '--name-only', previous['code_revision'], TARGET], cwd=r.ROOT, text=True).splitlines()
    assert changes == ['backend/app/services/tool_loop_budget.py']
    runtime = {}
    active = r.Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
    for path, old_hash in read(BASE / 'runtime-code-hashes.json').items():
        relative = 'backend/app/services/' + path
        raw = (active / relative).read_bytes()
        target = subprocess.check_output(['git', 'show', TARGET + ':' + relative], cwd=r.ROOT)
        assert raw == target
        runtime[path] = dict(previous_sha256=old_hash, current_sha256=hashlib.sha256(raw).hexdigest(), changed=hashlib.sha256(raw).hexdigest() != old_hash)
    assert [p for p, x in runtime.items() if x['changed']] == ['tool_loop_budget.py']
    current['runtime_code_hashes'] = runtime
    current['changed_files_since_original_25f'] = changes
    r.dump('snapshot-' + phase + '.json', current)
    return current

def request_for(count):
    previous = next(x for x in read(BASE / 'inventory.json') if x['name'] == ('材料计算-7e68b798' if count == 29 else '材料计算-ddacf3e9'))
    with r.db() as c:
        row = c.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s', (previous['run_id'],)).fetchone()
    inputs = r.obj(row['inputs_json'])
    request = dict(skill_id=previous['skill_id'], skill_version_id=previous['skill_version_id'], general_input=inputs['general_input'])
    assert not request['skill_id'].startswith(('963721a2', 'b28d80d2'))
    return previous, request

def init():
    assert not (OUT / 'window.json').exists(), '已初始化，禁止覆盖'
    snapshot('before')
    r.route_check()
    r.dataset()
    assets('assets-before.json')
    assert read(OUT / 'assets-before.json') == read(BASE / 'assets-after.json')
    listener('listener-before.json')
    r.dump('inventory.json', [])
    with r.db() as c:
        r.dump('window.json', dict(start=c.execute('SELECT now() t').fetchone()['t']))
    r.dump('request-provenance.json', [dict(material_count=n, source_run_id=request_for(n)[0]['run_id'], request_sha256=digest(request_for(n)[1])) for n in (29, 8)])
    print('前检通过：8项指纹不变，服务版本及运行路径字节匹配，冻结资产一致。')

def detail(rid, count):
    result = check(rid)
    with r.db() as c:
        row = c.execute('SELECT inputs_json,output_object_json,agent_trace_json,skill_version_snapshot_json FROM general_runs WHERE run_id=%s', (rid,)).fetchone()
        output = r.obj(row['output_object_json'])
        steps = r.obj(row['agent_trace_json']).get('steps', [])
        limits = r.obj(row['skill_version_snapshot_json']).get('_runtime_limits', {})
        chars = c.execute('SELECT sum(char_length(full_text)) chars FROM document_content_units WHERE parse_run_id=%s', (limits.get('record_text_parse_run_id'),)).fetchone()['chars']
    inputs = r.obj(row['inputs_json'])
    old, request = request_for(count)
    assert inputs['general_input'] == request['general_input']
    result['input_matches_original'] = True
    result['source_run_id'] = old['run_id']
    result['request_sha256'] = digest(request)
    result['limits']['independent_bound_parse_chars_match'] = chars == limits.get('record_text_chars')
    ledger = output.get('ledger', [])
    dims = collections.Counter(k for entry in ledger for k, d in entry.get('dimensions', {}).items() if d.get('verdict') == 'not_checked')
    result['medication_completion'] = dict(material_count=count, not_checked_rows=sum(x.get('verdict') == 'not_checked' for x in ledger), unchecked_dimensions=dict(dims), not_checked_dimension_count=sum(dims.values()), dimension_verdicts=dict(collections.Counter(d.get('verdict') for x in ledger for d in x.get('dimensions', {}).values())))
    result['kb_omission_reasons'] = dict(collections.Counter(o.get('reason', 'not_recorded') for s in steps if s.get('step') == 'material_medication_kb_delivery' for o in s.get('omitted', [])))
    result['json_parse_errors'] = sum(s.get('step') == 'material_json_parse_error' for s in steps)
    result['strict_success'] = result['status'] == 'success' and result['completion'] == 'completed' and result['ledger']['expected'] == result['ledger']['actual'] == count and not any(result['ledger'][k] for k in ('missing', 'extra', 'duplicates')) and not result['medication_completion']['not_checked_rows'] and not dims
    assert result['binding_matches_output'] and not result['citation_failures']
    assert result['basis'].get('total', 0) == result['basis'].get('passed', 0)
    assert all(x['consistent'] for x in result['coverage']['blocks'])
    assert all(x.get('verified') is True for x in result['computations'] if x['status'] == 'computed')
    assert result['limits']['formula_matches'] and result['limits']['independent_bound_parse_chars_match']
    assert not any(result['ledger'][k] for k in ('missing', 'extra', 'duplicates'))
    r.dump('check-' + rid + '.json', result)
    return result

def run(count):
    assert count in (29, 8)
    items = read(OUT / 'inventory.json')
    attempts = [x for x in items if x['material_count'] == count]
    assert len(attempts) < 3, '已达3次上限'
    assert not any(x.get('strict_success') for x in attempts), '已成功，不再补跑'
    assert all('strict_success' in x for x in items), '先核对未完成尝试'
    old, request = request_for(count)
    name = '用药材料补证-' + str(count) + '项'
    r.preview(name, request)
    items = read(OUT / 'inventory.json')
    item = items[-1]
    item.update(material_count=count, attempt=len(attempts) + 1, source_run_id=old['run_id'], request_sha256=digest(request), code_revision=TARGET)
    r.dump('inventory.json', items)
    result = detail(item['run_id'], count)
    item.update(status=result['status'], analysis_completion=result['completion'], strict_success=result['strict_success'])
    r.dump('inventory.json', items)
    print(json.dumps(dict(run_id=item['run_id'], attempt=item['attempt'], **result['medication_completion'], status=result['status'], analysis_completion=result['completion'], ledger=result['ledger'], strict_success=result['strict_success'], kb_omission_reasons=result['kb_omission_reasons']), ensure_ascii=False), flush=True)

def close():
    items = read(OUT / 'inventory.json')
    assert items and all('strict_success' in x for x in items)
    before = read(OUT / 'snapshot-before.json')
    assert snapshot('after') == before
    assets('assets-after.json')
    listener('listener-after.json')
    assert read(OUT / 'assets-before.json') == read(OUT / 'assets-after.json')
    assert read(OUT / 'listener-before.json') == read(OUT / 'listener-after.json')
    r.route_check()
    r.dump('routes-after.json', read(OUT / 'routes-before.json'))
    checks = [read(OUT / ('check-' + x['run_id'] + '.json')) for x in items]
    ids = [x['run_id'] for x in items]
    proof = []
    with r.db() as c:
        end = c.execute('SELECT now() t').fetchone()['t']
        window = read(OUT / 'window.json')
        window['end'] = end
        r.dump('window.json', window)
        audit = c.execute('''SELECT run_id,task_name,model_name,status_code,count(*) calls
          FROM llm_call_audit WHERE run_id=any(%s) GROUP BY 1,2,3,4 ORDER BY 1,2,3,4''', (ids,)).fetchall()
        totals = c.execute('''SELECT count(*) calls,
          count(*) FILTER (WHERE lower(a.model_name) LIKE '%%minimax%%' OR lower(coalesce(a.api_base_raw,p.api_base,'')) LIKE '%%minimax%%') minimax_calls,
          count(*) FILTER (WHERE a.model_name<>'qwen3.8-27b') non_qwen_calls,
          count(*) FILTER (WHERE a.api_base_raw IS NULL) missing_raw_endpoint
          FROM llm_call_audit a LEFT JOIN llm_provider p USING(provider_id) WHERE a.run_id=any(%s)''', (ids,)).fetchone()
        assert totals['calls'] and all(totals[k] == 0 for k in ('minimax_calls', 'non_qwen_calls', 'missing_raw_endpoint'))
        objects = c.execute('''SELECT
          (SELECT count(*) FROM skills WHERE created_at::timestamptz>=%s::timestamptz AND created_at::timestamptz<=%s) skills,
          (SELECT count(*) FROM skill_versions WHERE created_at::timestamptz>=%s::timestamptz AND created_at::timestamptz<=%s) skill_versions,
          (SELECT count(*) FROM encounter_run_bindings WHERE run_id=any(%s)) encounter_run_bindings,
          (SELECT count(*) FROM patient_record_qa_runs WHERE general_run_id=any(%s)) qa_contexts,
          (SELECT count(*) FROM patient_record_returned_sources WHERE payload_json::jsonb->>'general_run_id'=any(%s)) returned_sources,
          (SELECT count(*) FROM general_runs WHERE run_id=any(%s) AND output_file_id IS NOT NULL) output_files''',
          (window['start'],end,window['start'],end,ids,ids,ids,ids)).fetchone()
        assert objects['skills'] == objects['skill_versions'] == 0
        for item in items:
            rows = [c.execute('SELECT inputs_json,skill_version_snapshot_json,agent_trace_json,output_object_json FROM general_runs WHERE run_id=%s', (rid,)).fetchone() for rid in (item['source_run_id'], item['run_id'])]
            ia, ib = [r.obj(x['inputs_json'])['general_input'] for x in rows]
            sa, sb = [r.obj(x['skill_version_snapshot_json']).get('_material_plan_snapshot') for x in rows]
            pa, pb = [next(s for s in r.obj(x['agent_trace_json']).get('steps', []) if s.get('step') == 'material_prefetch') for x in rows]
            ca, cb = [sorted([{k:v for k,v in x.items() if k != 'fact_ids'} for x in r.obj(row['output_object_json']).get('deterministic_checks', [])], key=lambda v:json.dumps(v, sort_keys=True)) for row in rows]
            same = dict(same_general_input=ia == ib, same_material_declaration=sa == sb,
              same_prefetch_input_hash=pa.get('input_hash') == pb.get('input_hash'), same_prefetch_declaration_hash=pa.get('declaration_hash') == pb.get('declaration_hash'), same_deterministic_results=ca == cb)
            assert all(same.values())
            proof.append(dict(run_id=item['run_id'], source_run_id=item['source_run_id'], material_count=item['material_count'], **same, normalized_results_sha256=digest(cb), computed=sum(x['status'] == 'computed' for x in cb), missing=sum(x['status'] == 'missing' for x in cb)))
    r.dump('prefetch-consistency.json', dict(method='仅去跨运行fact_ids；相同冻结输入、材料声明、prefetch双hash与确定性结果逐字段比较；不保存原文或数值。', all_same=True, runs=proof))
    counters = lambda key: dict(sum((collections.Counter(x.get(key, {})) for x in checks), collections.Counter()))
    summary = dict(code_revision=TARGET, run_count=len(items), report_count=len(checks), bindings_ok=sum(x['binding_matches_output'] for x in checks),
      report_completions=dict(collections.Counter(x['completion'] for x in checks)), citations=counters('citations'), basis=counters('basis'), tools=counters('tools'),
      model_audit=audit, model_totals=totals, new_objects=objects, runs=items, strict_success_run_ids=[x['run_id'] for x in items if x['strict_success']],
      material_blocks=sum(len(x['coverage']['blocks']) for x in checks), consistent_blocks=sum(b['consistent'] for x in checks for b in x['coverage']['blocks']),
      result_completion_http=dict(collections.Counter(str(x['result_completion_http']) for x in checks)), result_completion_states={},
      coverage_incomplete_gap_count=sum(len(x['coverage_incomplete_gaps']) for x in checks), coverage_incomplete_gaps_without_reasons=sum(not g['has_reasons'] for x in checks for g in x['coverage_incomplete_gaps']),
      coverage_incomplete_reasons=counters('coverage_incomplete_reasons'), stop_reasons=dict(collections.Counter(y for x in checks for y in x['stop_reasons'])),
      get_report_unchanged=all(x['get_report_unchanged'] for x in checks), fingerprint_unchanged=True, assets_unchanged=True)
    r.dump('summary.json', summary)
    print(json.dumps(dict(runs=len(items), report_completions=summary['report_completions'], strict_success_run_ids=summary['strict_success_run_ids'], model_totals=totals), ensure_ascii=False))

if __name__ == '__main__':
    if sys.argv[1] == 'init': init()
    elif sys.argv[1] == 'run': run(int(sys.argv[2]))
    elif sys.argv[1] == 'close': close()
