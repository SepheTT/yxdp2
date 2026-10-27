"""取证后指纹和按显式run_id的只读审计汇总。"""
import safety
import collections
import hashlib
import current as q
r=q.r
items=q.read(r.OUT/'inventory.json');ids=[x['run_id'] for x in items]
assert len(ids)==len(set(ids))
checks=[q.read(r.OUT/('check-'+rid+'.json')) for rid in ids]
assert all(x['status'] not in ('running','queued') for x in checks)
before=q.read(r.OUT/'snapshot-before.json');after=q.snapshot('after')
assert before==after
q.assets('after');q.listener('after');r.route_check()
r.dump('routes-after.json',q.read(r.OUT/'routes-before.json'))
assert q.read(r.OUT/'assets-before.json')==q.read(r.OUT/'assets-after.json')
assert q.read(r.OUT/'listener-before.json')==q.read(r.OUT/'listener-after.json')
with r.db() as c:
    window=q.read(r.OUT/'window.json');end=c.execute('SELECT now() t').fetchone()['t'];window['end']=end;r.dump('window.json',window)
    audit=c.execute('SELECT run_id,task_name,model_name,status_code,count(*) calls FROM llm_call_audit WHERE run_id=any(%s) GROUP BY 1,2,3,4 ORDER BY 1,2,3,4',(ids,)).fetchall()
    totals=c.execute('''SELECT count(*) calls,
      count(*) FILTER (WHERE lower(a.model_name) LIKE '%%minimax%%' OR lower(coalesce(a.api_base_raw,p.api_base,'')) LIKE '%%minimax%%') minimax_calls,
      count(*) FILTER (WHERE a.model_name<>'qwen3.8-27b') non_qwen_calls,
      count(*) FILTER (WHERE a.api_base_raw IS NULL) missing_raw_endpoint
      FROM llm_call_audit a LEFT JOIN llm_provider p USING(provider_id) WHERE a.run_id=any(%s)''',(ids,)).fetchone()
    assert totals['calls'] and all(totals[k]==0 for k in ('minimax_calls','non_qwen_calls','missing_raw_endpoint'))
    objects=c.execute('''SELECT
      (SELECT count(*) FROM skills WHERE created_at::timestamptz>=%s::timestamptz AND created_at::timestamptz<=%s) skills_in_window,
      (SELECT count(*) FROM skill_versions WHERE created_at::timestamptz>=%s::timestamptz AND created_at::timestamptz<=%s) skill_versions_in_window,
      (SELECT count(*) FROM encounter_run_bindings WHERE run_id=any(%s)) encounter_run_bindings,
      (SELECT count(*) FROM patient_record_qa_runs WHERE general_run_id=any(%s)) qa_contexts,
      (SELECT count(*) FROM patient_record_returned_sources WHERE payload_json::jsonb->>'general_run_id'=any(%s)) returned_sources,
      (SELECT count(*) FROM general_runs WHERE run_id=any(%s) AND output_file_id IS NOT NULL) output_files''',(window['start'],end,window['start'],end,ids,ids,ids,ids)).fetchone()
    descendants=c.execute('''WITH RECURSIVE family AS (
      SELECT run_id FROM general_runs WHERE run_id=ANY(%s)
      UNION SELECT g.run_id FROM general_runs g JOIN family f ON g.parent_run_id=f.run_id)
      SELECT run_id FROM family ORDER BY run_id''',(ids,)).fetchall()
    assert {x['run_id'] for x in descendants}==set(ids),'存在未纳入清单的派生运行'
reports=[x for x in checks if x.get('binding_matches_output')]
assert all(not x['citation_failures'] and x['basis'].get('total',0)==x['basis'].get('passed',0) for x in reports)
assert all(x['limits']['formula_matches'] and x['limits']['independent_bound_parse_chars_match'] for x in reports)
assert all(all(b['consistent'] for b in x['coverage']['blocks']) for x in reports)
counter=lambda key:dict(sum((collections.Counter(x.get(key,{})) for x in reports),collections.Counter()))
projection=q.read(r.OUT/'current-projections.json')
processes=[x['process'] for x in projection if 'process' in x]
summary=dict(code_revision=q.TARGET,run_count=len(ids),report_count=len(reports),report_completions=dict(collections.Counter(x['completion'] for x in reports)),
    bindings_ok=len(reports),citations=counter('citations'),basis=counter('basis'),tools=counter('tools'),model_audit=audit,model_totals=totals,new_objects=objects,runs=items,
    material_blocks=sum(len(x['coverage']['blocks']) for x in reports),consistent_blocks=sum(b['consistent'] for x in reports for b in x['coverage']['blocks']),
    result_completion_http=dict(collections.Counter(str(x['result_completion_http']) for x in checks)),result_completion_states=dict(collections.Counter(x['result_completion']['state'] for x in checks if x.get('result_completion'))),
    record_finding=dict(calls=sum(x['record_finding']['calls'] for x in reports),rejections=sum(x['record_finding']['rejections'] for x in reports),error_codes=dict(sum((collections.Counter(x['record_finding']['error_codes']) for x in reports),collections.Counter()))),
    rejection_reasons=counter('rejection_reasons'),coverage_incomplete_reasons=counter('coverage_incomplete_reasons'),coverage_incomplete_gaps_without_reasons=sum(not g['has_reasons'] for x in reports for g in x['coverage_incomplete_gaps']),
    stop_reasons=dict(collections.Counter(s for x in reports for s in x['stop_reasons'])),
    get_report_unchanged=all(x['get_report_unchanged'] for x in checks),fingerprint_unchanged=True,assets_unchanged=True,listener_unchanged=True,
    process_totals={k:sum(x.get(k,0) for x in processes) for k in ('started_ids','finished_ids','paired_ids','orphan_started_ids','orphan_finished_ids','record_tool_starts','safe_record_args','page_number_events','keyword_events','unsafe_arg_events','end_events_with_nonnegative_duration','progress_fields_match_raw_events')})
r.dump('summary.json',summary)
files=[r.OUT.parent/'record-real-acceptance-2026-10-25f.md',r.OUT.parent/'record-real-acceptance-2026-10-25f.registration-draft.json',r.OUT.parent/'record-real-acceptance-2026-10-24.md']
files += [q.BASE/p for p in ('inventory.json','snapshot-before.json','snapshot-after.json','binding-evidence.json','calculation-proof.json','prefetch-consistency.json','reused-evidence.json','reused-owner-hashes.json','supplement-788d05f03/snapshot-after.json','supplement-788d05f03/summary.json','supplement-788d05f03/original-25f-delivery/record-real-acceptance-2026-10-25f.md','supplement-788d05f03/original-25f-delivery/record-real-acceptance-2026-10-25f.registration-draft.json')]
r.dump('previous-evidence-read-receipt.json',[dict(path=str(p.relative_to(r.ROOT)),sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=len(p.read_bytes()),parsed=bool(q.read(p)) if p.suffix=='.json' else bool(p.read_text())) for p in files])
print(q.digest(summary),'运行',len(ids),'报告',len(reports),'完成度',summary['report_completions'],'模型审计',totals)
