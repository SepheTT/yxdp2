"""冻结末次指纹及白名单统计。仅统计本轮已记录 run_id，避免时间字符串误计。"""
import safety
import collections
import hashlib
import json
import reproof as r
from checks import check

inventory=json.loads((r.OUT/'inventory.json').read_text())
ids=[it['run_id'] for it in inventory if it.get('run_id')]
assert not any(rid.startswith(('a5dec031','b60704db','9e0f61b1')) for rid in ids)
checks=[check(rid) for rid in ids]
assert all(d['status'] not in ('running','queued') for d in checks)
reports=[d for d in checks if d.get('binding_matches_output')]
before=json.loads((r.OUT/'snapshot-before.json').read_text());after=r.snapshot('snapshot-after.json')
assert before==after
r.route_check()
runtime_files=['deep_agent_tool_runtime_service.py','material_blocks/skill_input.py','material_blocks/runtime.py','tool_loop_budget.py','runtime_limits.py','tool_runtime/bound_document_input.py','encounter_skill_run_launch.py','patient_record_result_contract.py','check_result_completion.py','skill_run_router_service.py','skill_result_view_service.py','batch_check_service.py']
runtime={p:hashlib.sha256((r.ROOT/'backend/app/services'/p).read_bytes()).hexdigest() for p in runtime_files}
active=r.Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/app/services')
assert all(hashlib.sha256((active/p).read_bytes()).hexdigest()==v for p,v in runtime.items())
r.dump('runtime-code-hashes.json',runtime)
with r.db() as c:
    window=json.loads((r.OUT/'window.json').read_text())
    end=c.execute('SELECT now() t').fetchone()['t']
    window['end']=end;r.dump('window.json',window)
    audit=c.execute('''SELECT run_id,task_name,model_name,status_code,count(*) calls,
      sum(prompt_tokens) prompt_tokens,sum(completion_tokens) completion_tokens
      FROM llm_call_audit WHERE run_id=any(%s) GROUP BY 1,2,3,4 ORDER BY 1,2,3,4''',(ids,)).fetchall()
    forbidden=c.execute('''SELECT count(*) FILTER (WHERE lower(a.model_name) LIKE '%%minimax%%'
       OR lower(coalesce(a.api_base_raw,p.api_base,'')) LIKE '%%minimax%%') minimax_calls,
       count(*) FILTER (WHERE a.model_name<>'qwen3.8-27b') non_qwen_calls,
       count(*) FILTER (WHERE a.api_base_raw IS NULL) missing_raw_endpoint,
       count(*) calls FROM llm_call_audit a LEFT JOIN llm_provider p USING(provider_id)
       WHERE a.run_id=any(%s)''',(ids,)).fetchone()
    assert forbidden['minimax_calls']==0 and forbidden['non_qwen_calls']==0
    assert forbidden['missing_raw_endpoint']==0
    all_window=[]  # 本轮只统计显式运行，不读无关模型活动。
    new_rows=c.execute('''SELECT run_id,parent_run_id,status FROM general_runs
       WHERE created_at::timestamptz>=%s::timestamptz AND created_at::timestamptz<=%s ORDER BY created_at''',(window['start'],end)).fetchall()
    new_rows=[x for x in new_rows if x['run_id'] in ids]
    assert {x['run_id'] for x in new_rows}==set(ids)
    objects=c.execute('''SELECT
      (SELECT count(*) FROM skills WHERE created_at::timestamptz>=%s::timestamptz AND created_at::timestamptz<=%s) skills,
      (SELECT count(*) FROM skill_versions WHERE created_at::timestamptz>=%s::timestamptz AND created_at::timestamptz<=%s) skill_versions,
      (SELECT count(*) FROM encounter_run_bindings WHERE run_id=any(%s)) encounter_run_bindings,
      (SELECT count(*) FROM patient_record_qa_runs WHERE general_run_id=any(%s)) qa_contexts,
      (SELECT count(*) FROM patient_record_returned_sources WHERE payload_json::jsonb->>'general_run_id'=any(%s)) returned_sources,
      (SELECT count(*) FROM general_runs WHERE run_id=any(%s) AND output_file_id IS NOT NULL) output_files''',
      (window['start'],end,window['start'],end,ids,ids,ids,ids)).fetchone()
    for data in reports:
        row=c.execute('SELECT skill_version_snapshot_json FROM general_runs WHERE run_id=%s',(data['run_id'],)).fetchone()
        limits=r.obj(row['skill_version_snapshot_json']).get('_runtime_limits',{})
        chars=c.execute('SELECT sum(char_length(full_text)) chars FROM document_content_units WHERE parse_run_id=%s',(limits.get('record_text_parse_run_id'),)).fetchone()['chars']
        data['limits']['independent_bound_parse_chars_match']=chars==limits.get('record_text_chars')
        assert data['limits']['model_name']=='qwen3.8-27b'
        r.dump('check-'+data['run_id']+'.json',data)
citations=collections.Counter();basis=collections.Counter();tools=collections.Counter();blocks=0;consistent=0
for d in reports:
    citations.update(d['citations']);basis.update(d['basis']);tools.update(d['tools'])
    for b in d['coverage']['blocks']:blocks+=1;consistent+=b['consistent']
summary=dict(date='2026-10-25',run_count=len(ids),report_count=len(reports),bindings_ok=sum(d['binding_matches_output'] for d in reports),
   report_completions=dict(collections.Counter(d['completion'] for d in reports)),citations=dict(citations),basis=dict(basis),tools=dict(tools),
   material_blocks=blocks,consistent_blocks=consistent,model_audit=audit,model_totals=forbidden,window_audit=all_window,
   new_runs=new_rows,new_objects=objects,closing_retries=sum(bool(x.get('tool_call_retry')) for d in reports for x in d.get('finalize_audits',[])),
   closing_failures=sum(bool(x.get('failure')) for d in reports for x in d.get('finalize_audits',[])))
summary['window_audit_note']='本轮未查询无关窗口模型活动，window_audit 留空；model_audit/model_totals/new_runs 仅按本轮显式 run_id 关联。'
summary['record_finding']=dict(calls=sum(d['record_finding']['calls'] for d in checks),rejections=sum(d['record_finding']['rejections'] for d in checks),error_codes=dict(sum((collections.Counter(d['record_finding']['error_codes']) for d in checks),collections.Counter())),repeated_rejection_count=sum(d['record_finding']['repeated_rejection_count'] for d in checks),runs_with_repeated_rejection=sum(d['record_finding']['repeated_rejection'] for d in checks))
summary['stop_reasons']=dict(collections.Counter(x for d in checks for x in d['stop_reasons']))
summary['coverage_incomplete_reasons']=dict(sum((collections.Counter(d['coverage_incomplete_reasons']) for d in checks),collections.Counter()))
summary['coverage_incomplete_gap_count']=sum(len(d['coverage_incomplete_gaps']) for d in checks)
summary['coverage_incomplete_gaps_without_reasons']=sum(not g['has_reasons'] for d in checks for g in d['coverage_incomplete_gaps'])
summary['result_completion_states']=dict(collections.Counter(d['result_completion']['state'] for d in checks if d['result_completion']))
summary['result_completion_http']=dict(collections.Counter(str(d['result_completion_http']) for d in checks))
summary['get_report_unchanged']=all(d['get_report_unchanged'] for d in checks)
summary['sourceless_fact_removed_issue_kept']=sum(d.get('sourceless_fact_removed_issue_kept',0) for d in checks)
r.dump('summary.json',summary)
print(json.dumps({k:v for k,v in summary.items() if k not in ('model_audit','new_runs')},ensure_ascii=False,default=str))
