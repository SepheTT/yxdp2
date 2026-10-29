"""按 21f 口径复核落库结果。原文、摘录、完整病历 ID 不输出、不落盘。"""
import safety
import collections
from datetime import datetime
import hashlib
import json
import re
import reproof as r

def independent_rule_sections(text):
    # 按当前技能规则工具的标题/4000字符边界独立重建，仅用于校验既有规则依据。
    parts=[];current=[]
    for line in (text or '').splitlines(keepends=True):
        if re.match(r'#{1,6}\s',line) and ''.join(current).strip():
            parts.append(''.join(current));current=[]
        current.append(line)
    if ''.join(current).strip():parts.append(''.join(current))
    sections=[]
    for part in parts:
        while part.strip():
            cut=len(part) if len(part)<=4000 else part.rfind('\n\n',0,4000)
            if cut<=0:cut=4000
            piece,part=part[:cut],part[cut:]
            if piece.strip():sections.append(piece.strip())
    return sections

def check(run_id):
    with r.db() as c:
        row=c.execute('SELECT status,skill_id,skill_version_id,started_at,ended_at,duration_ms,run_purpose,agent_trace_json,output_object_json,skill_version_snapshot_json,parent_run_id FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
        o=r.obj(row['output_object_json']);tr=r.obj(row['agent_trace_json']);steps=tr.get('steps',[])
        bind=c.execute('SELECT encounter_id,version_id FROM encounter_run_bindings WHERE run_id=%s',(run_id,)).fetchone()
        result={k:row[k] for k in ('status','skill_id','skill_version_id','parent_run_id','started_at','ended_at','duration_ms')}
        result.update(run_id=run_id,report_present=bool(o),version_prefix=bind['version_id'][:8] if bind else None,
            completion=o.get('analysis_completion'),binding_matches_output=bool(bind) and o.get('encounter_ref')==dict(bind))
        def machine(value):
            return value if isinstance(value,str) and re.fullmatch('[A-Za-z0-9_.:-]{1,120}',value) else None
        finding_calls=[]
        numeric=[s for s in steps if isinstance(s.get('step'),int) and s.get('tool')=='record_finding']
        for s in numeric:
            try: payload=json.loads(s.get('result_preview',''))
            except (ValueError,TypeError): payload={}
            finding_calls.append(dict(ok=payload.get('ok'),error_code=machine(payload.get('error_code')),
                repeated_rejection=payload.get('repeated_rejection') is True))
        dispatched=[s for s in steps if s.get('step')=='record_finding']
        result['record_finding']=dict(calls=len(numeric),rejections=sum(x['ok'] is False for x in finding_calls),
            error_codes=dict(collections.Counter(x['error_code'] or 'not_recorded' for x in finding_calls if x['ok'] is False)),
            repeated_rejection_count=sum(x['repeated_rejection'] for x in finding_calls),
            repeated_rejection=any(x['repeated_rejection'] for x in finding_calls),
            unknown_result_count=sum(x['ok'] is None for x in finding_calls),
            dispatch_rejections=sum(s.get('ok') is False for s in dispatched))
        assert result['record_finding']['unknown_result_count']==0
        assert result['record_finding']['rejections']==result['record_finding']['dispatch_rejections']
        stops=[machine(tr.get('stop_reason'))]
        stops += [machine(s.get('stop_reason') or s.get('reason')) for s in steps
            if s.get('step') in ('findings_complete_submit','tool_loop_stop','material_run_budget') or s.get('tool')=='tool_loop_finalize']
        stops += [machine(g.get('budget_reason')) for g in o.get('gaps',[])]
        result['stop_reasons']=list(dict.fromkeys(x for x in stops if x))
        gap_rows=[g for g in o.get('gaps',[]) if g.get('code')=='coverage_incomplete']
        allowed={'interrupted','degraded_to_manual','material_incomplete','items_not_checked','class_confirmation','material_gap'}
        result['coverage_incomplete_gaps']=[dict(reasons=[x for x in g.get('reasons',[]) if x in allowed],
            has_reasons='reasons' in g,manual_only_text_matches=g.get('detail','').startswith('部分结论依据不足，已逐条降为需人工核对')) for g in gap_rows]
        result['coverage_incomplete_reasons']=dict(collections.Counter(x for g in result['coverage_incomplete_gaps'] for x in g['reasons']))
        result['issue_evidence_floors']=dict(collections.Counter(i.get('evidence_floor_verdict','not_recorded') for i in o.get('issues',[])))
        result['issue_partial_count']=sum(i.get('record_evidence_status')=='partial' for i in o.get('issues',[]))
        result['sourceless_fact_removed_issue_kept']=sum('issue_kept_without_sourceless_fact' in s.get('warnings',[]) for s in steps if s.get('step')=='patient_record_result_contract')
        before_hash=hashlib.sha256(json.dumps(o,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        http,wrapped=r.api('/api/v1/skill-runs/'+run_id)
        assert http==200 or (http==404 and row['run_purpose']=='studio_eval')
        data=wrapped.get('data') or {};projection=data.get('result_completion')
        result['result_completion']=dict(state=projection.get('state'),label=projection.get('label')) if isinstance(projection,dict) else None
        result['result_completion_http']=http
        result['result_completion_unavailable_reason']='studio_eval_excluded_from_production_detail' if http==404 else None
        result['result_completion_not_persisted']='result_completion' not in o
        reread=c.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
        result['get_report_unchanged']=before_hash==hashlib.sha256(json.dumps(r.obj(reread['output_object_json']),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        assert result['get_report_unchanged'] and result['result_completion_not_persisted']
        if not o or not bind:
            r.dump('check-'+run_id+'.json',result);return result
        ranges=collections.defaultdict(list);fact_bindings={};delivered_basis=set();read_ranges=collections.defaultdict(list);continuation_ranges=collections.defaultdict(list);last_read_continued=False
        for s in steps:
            if s.get('step')=='material_tool_return' and s.get('tool')=='patient_record_read_original':
                args=s.get('args') or {}
                last_read_continued='continuation' in args or 'continuation' in args.get('parameter_names',[])
            if s.get('step') in ('material_model_delivery','material_supplement_delivery'):
                for rr in s.get('record_ranges',[]):
                    ranges[rr['source_ref']].append((rr['start'],rr['end']))
                    if s.get('tool')=='patient_record_read_original':read_ranges[rr['source_ref']].append((rr['start'],rr['end']))
                    if s.get('tool')=='patient_record_read_original' and last_read_continued:continuation_ranges[rr['source_ref']].append((rr['start'],rr['end']))
                for b in s.get('fact_bindings',[]):fact_bindings[b['fact_id']]=b['record_refs']
                for b in s.get('basis_refs',[]):delivered_basis.add(b if isinstance(b,str) else b.get('source_ref'))
        cache={}
        def source(ref):
            if ref not in cache:
                data=c.execute('SELECT payload_json FROM patient_record_returned_sources WHERE source_ref=%s',(ref,)).fetchone()
                cache[ref]=r.obj(data['payload_json']) if data else {}
            return cache[ref]
        def text_for(ref,start,end):
            src=source(ref);base=src.get('start',0)
            return src.get('excerpt','')[start-base:end-base]
        counts=collections.Counter();failures=[]
        for f in o.get('facts',[]):
            for rr in f.get('record_refs',[]):
                counts['total']+=1;src=source(rr['source_ref'])
                same=all(rr.get(k)==v and src.get(k)==v for k,v in {**dict(bind),'general_run_id':run_id}.items())
                exact=bool(src) and text_for(rr['source_ref'],rr['start'],rr['end'])==rr.get('excerpt')
                delivered=any(a<=rr['start'] and rr['end']<=b for a,b in ranges[rr['source_ref']])
                eligible=rr.get('citation_eligible') is True and src.get('citation_eligible') is True
                flags=dict(same_record=same,verbatim=exact,delivered=delivered,eligible=eligible)
                for k,v in flags.items():counts[k+('_ok' if v else '_fail')]+=1
                if all(flags.values()):counts['passed']+=1
                else:failures.append(dict(fact_index=o['facts'].index(f),checks=flags))
                if any(a<=rr['start'] and rr['end']<=b for a,b in read_ranges[rr['source_ref']]):counts['read_original_citations']+=1
                if any(a<=rr['start'] and rr['end']<=b for a,b in continuation_ranges[rr['source_ref']]):counts['continuation_citations']+=1
        result['citations']=dict(counts);result['citation_failures']=failures
        coverage=o.get('material_coverage',{})
        result['coverage']={k:coverage.get(k) for k in ('expected_count','delivered_count','pending_count','expected_complete','question_scoped')}
        blocks=[]
        for b in coverage.get('blocks',[]):
            cv=b.get('coverage',{});blocks.append(dict(block=b['block_id'],coverage=cv,
                consistent=cv.get('expected_count')==cv.get('delivered_count',0)+cv.get('pending_count',0),
                gap_codes=sorted({g.get('code') for g in b.get('gaps',[])})))
        # 覆盖对象里的 ID 不是报告内容；仅保留计数，禁止将任意新字段自动透传。
        for b in blocks:b['coverage']={k:v for k,v in b['coverage'].items() if k in ('expected_count','delivered_count','pending_count','expected_complete','truncated','has_more')}
        result['coverage']['blocks']=blocks
        prefetch=next((s for s in steps if s.get('step')=='material_prefetch'),{})
        expected=prefetch.get('expected_entry_ids',[]);ledger=[e['entry_id'] for e in o.get('ledger',[])]
        result['ledger']=dict(expected=len(expected),actual=len(ledger),missing=len(set(expected)-set(ledger)),extra=len(set(ledger)-set(expected)),duplicates=len(ledger)-len(set(ledger)),verdicts=dict(collections.Counter(e['verdict'] for e in o.get('ledger',[]))),status=o.get('ledger_status'))
        def excerpts(fid):
            out=[]
            for ref in fact_bindings.get(fid,[]):
                interval=ref.get('subrange',ref)
                out.append(text_for(ref['source_ref'],interval['start'],interval['end']))
            return '\n'.join(out)
        delivered_text='\n'.join(text_for(ref,a,b) for ref,rs in ranges.items() for a,b in rs)
        computations=[];dates={};weights={}
        for check_item in o.get('deterministic_checks',[]):
            ci=check_item;kind=ci['kind'];status=ci['status'];entry=dict(kind=kind,status=status)
            if status=='computed':
                fid=ci['fact_ids'][0];src=excerpts(fid);txt=ci.get('text','');value=ci.get('value');entry['source_count']=len(fact_bindings.get(fid,[]))
                if kind=='order_start_stop':
                    values=re.findall(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}',txt);dates[fid]=values
                    def contains(dt):
                        y,m,d,h,mi=re.match(r'(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2})',dt).groups()
                        return any(x in src for x in [dt,f'{y}-{m}-{d}T{h}:{mi}',f'{y}/{m}/{d} {h}:{mi}',f'{y}年{m}月{d}日 {h}:{mi}',f'{y}{m}{d}{h}{mi}',f'{y}-{int(m)}-{int(d)} {h}:{mi}',f'{y}-{m}-{d}{h}:{mi}']) or (f'{m}-{d}' in src and f'{h}:{mi}' in src)
                    entry['verified']=len(values)==2 and all(contains(v) for v in values)
                elif kind=='order_duration':
                    values=dates.get(fid,[])
                    entry['verified']=len(values)==2 and abs((datetime.strptime(values[1],'%Y-%m-%d %H:%M')-datetime.strptime(values[0],'%Y-%m-%d %H:%M')).total_seconds()/3600-float(value))<.06
                elif kind in ('single_dose_per_kg','daily_dose_per_kg'):
                    match=re.search(r'体重 (\d+(?:\.\d+)?) kg',txt)
                    if match:weights[fid]=match
                    match=match or weights.get(fid);weight=float(match.group(1)) if match else None
                    weight_ok=bool(weight) and bool(re.search(r'(?<![\d.])'+re.escape(match.group(1))+r'(?:\.0+)?\s*(kg|KG|公斤|Kg)',delivered_text))
                    mass=re.findall(r'(\d+(?:\.\d+)?)\s*(mg|g|ug|μg|MG|G)(?![a-zA-Z/])',src)
                    conv={'mg':1,'MG':1,'g':1000,'G':1000,'ug':.001,'μg':.001}
                    multiplier=2 if kind=='daily_dose_per_kg' and re.search(r'\bbid\b|每日两次|每日2次',src,re.I) else 1
                    dose_ok=bool(weight) and any(abs(float(v)*conv[u]*multiplier/weight-float(value))<.02*max(abs(float(value)),1) for v,u in mass)
                    entry.update(weight_in_delivered_source=weight_ok,frequency_multiplier=multiplier,verified=weight_ok and dose_ok)
                else:entry['verified']=False
            else:entry['missing_codes']=ci.get('missing',[])
            computations.append(entry)
        result['computations']=computations
        basis=collections.Counter();dual_antiplatelet=0
        for issue in o.get('issues',[]):
            for b in issue.get('basis_refs',[]):
                basis['total']+=1
                origin=b.get('origin_run_id')==run_id
                delivered=b.get('source_ref') in delivered_basis
                excerpt=b.get('excerpt','')
                if str(b.get('document_id','')).startswith('skill_rule:'):
                    vr=c.execute('SELECT logic_notes FROM skill_versions WHERE skill_version_id=%s',(row['skill_version_id'],)).fetchone()
                    sections=independent_rule_sections(vr['logic_notes'] if vr else '')
                    match=re.fullmatch(r'section-(\d+)',str(b.get('chunk_id','')))
                    idx=int(match[1]) if match else -1
                    identity=b['document_id']=='skill_rule:'+row['skill_version_id'] and 0<=idx<len(sections)
                    txt=sections[idx] if identity else ''
                    verbatim=bool(excerpt) and ' '.join(excerpt.split())==' '.join(txt.split()) and b.get('evidence_text_hash')==hashlib.sha256(txt.encode()).hexdigest()
                    if verbatim and excerpt!=txt:basis['skill_rule_whitespace_normalized']+=1
                    basis['skill_rule_total']+=1
                    if origin and identity and verbatim and delivered:basis['skill_rule_passed']+=1
                else:
                    chunk=c.execute('SELECT evidence_text,chunk_text,evidence_text_hash,doc_id,page_no FROM retrieval_chunks WHERE chunk_id=%s',(b.get('chunk_id'),)).fetchone()
                    identity=bool(chunk) and b.get('document_id')==chunk['doc_id']
                    txt=(chunk.get('evidence_text') or chunk.get('chunk_text') or '') if chunk else ''
                    verbatim=bool(excerpt) and all(' '.join(piece.split()) in ' '.join(txt.split()) for piece in excerpt.split('\n') if piece.strip())
                if origin and identity and verbatim and delivered:basis['passed']+=1
                else:
                    for key,flag in dict(origin=origin,identity=identity,verbatim=verbatim,delivered=delivered).items():
                        if not flag:basis[key+'_fail']+=1
                if b.get('page_no')==6 and '⑦' in excerpt and re.search('双联|双重|抗血小板',excerpt):dual_antiplatelet+=1
        result['basis']=dict(basis);result['dual_antiplatelet_clause_kept']=dual_antiplatelet
        result['issues']=dict(total=len(o.get('issues',[])),statuses=dict(collections.Counter(i.get('record_evidence_status') for i in o.get('issues',[]))),missing_fact_ids=sum(not i.get('fact_ids') for i in o.get('issues',[])))
        result['gaps']=dict(collections.Counter(g['code'] for g in o.get('gaps',[])))
        result['tools']=dict(collections.Counter(s['tool'] for s in steps if isinstance(s.get('step'),int) and s.get('tool')))
        result['read_original']=dict(calls=result['tools'].get('patient_record_read_original',0),has_more=sum(s.get('step')=='material_tool_return' and s.get('tool')=='patient_record_read_original' and s.get('has_more') is True for s in steps),continuation_calls=sum(s.get('step')=='material_tool_return' and s.get('tool')=='patient_record_read_original' and ('continuation' in (s.get('args') or {}) or 'continuation' in (s.get('args') or {}).get('parameter_names',[])) for s in steps))
        errors=[]
        for s in steps:
            if s.get('tool') and isinstance(s.get('step'),int):
                preview=s.get('result_preview','')
                if isinstance(preview,str):
                    try: payload=json.loads(preview)
                    except ValueError:continue
                    if isinstance(payload,dict) and (payload.get('error') or payload.get('status')=='error'):
                        # 只保留确定的错误代码；真实原因仅在内存判定是否存在。
                        code=payload.get('error');code=code.get('code') if isinstance(code,dict) else code
                        reason=payload.get('reason')
                        errors.append(dict(tool=s['tool'],code=code if isinstance(code,str) and re.fullmatch('[A-Za-z0-9_]+',code) else None,has_reason=bool(reason or payload.get('message') or payload.get('detail')),reason_code=reason if isinstance(reason,str) and re.fullmatch('[A-Za-z0-9_.:-]{1,120}',reason) else None,retryable=payload.get('retryable'),citation_eligible=payload.get('citation_eligible')))
        result['tool_errors']=errors
        audits=[s for s in steps if s.get('step')=='patient_record_result_contract']
        result['contract_rejections']=sum(len(s.get('rejections',[])) for s in audits)
        result['host_fill_warnings']={code:sum(s.get('warnings',[]).count(code) for s in audits) for code in ('gaps_filled_by_host','encounter_ref_filled_by_host','wrapped_output_unwrapped')}
        result['reference_normalizations']=sum(len(s.get('reference_normalizations',[])) for s in audits)
        result['report_degradation_reason']=(o.get('report_degradation') or {}).get('reason')
        result['contract_exception_types']=dict(collections.Counter(s['report_exception_type'] for s in audits if s.get('report_exception_type')))
        result['preserved_manual_findings']=sum(s.get('preserved_manual_findings',0) for s in audits)
        result['finding_guard']=dict(
            blocked_reads=sum(s.get('tool')=='patient_record_read_original' and s.get('phase')=='record_finding_required' for s in steps),
            finalized=sum(s.get('tool')=='record_finding_required_stop' for s in steps),
            reminders=sum(s.get('step')=='record_finding_reminder' for s in steps))
        result['indication_absence_phrases']=sum(any(word in str(i.get(k,'')) for k in ('problem','trigger','reasoning','recommendation') for word in ('未见适应证','无适应证','缺乏适应证')) for i in o.get('issues',[]))
        result['rejection_reasons']=dict(collections.Counter(x.get('reason',x.get('code','unknown')) for s in audits for x in s.get('rejections',[]) if isinstance(x,dict)))
        result['closing']=[{k:s[k] for k in ('step','phase','finish_reason','raw_output_chars','empty_output') if k in s} for s in steps if s.get('step') in ('patient_record_final_model_output','record_closing_plain_text_retry','record_closing_failed_keep_findings')]
        result['finalize_audits']=[{k:s[k] for k in ('reason','failure','tool_call_retry','retry_history_mode') if k in s} for s in steps if s.get('tool')=='tool_loop_finalize']
        limits=r.obj(row['skill_version_snapshot_json']).get('_runtime_limits',{})
        result['limits']={k:limits.get(k) for k in ('model_name','C','C_base','C_source','record_text_chars')}
        result['limits']['formula_matches']=limits.get('C')==min(1080000,max(limits.get('C_base',0),4*limits.get('record_text_chars',0))) if isinstance(limits.get('record_text_chars'),int) else None
    r.dump('check-'+run_id+'.json',result)
    return result

if __name__=='__main__':
    import sys
    inventory=json.loads((r.OUT/'inventory.json').read_text())
    for item in inventory:
        if not item.get('run_id'):continue
        data=check(item['run_id'])
        print(item['name'],data['status'],data.get('completion'),'引用',data.get('citations'),'计算',dict(collections.Counter(x['status'] for x in data.get('computations',[]))),'计算核对通过',sum(x.get('verified') is True for x in data.get('computations',[])))
