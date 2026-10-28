"""独立结构核对partial，保留失败及全部尝试；不输出问题文本。"""
import safety
import collections
import hashlib
import json
import re
import current as q
r=q.r
proof=[]
with r.db() as c:
    for item in q.read(r.OUT/'inventory.json'):
        row=c.execute('SELECT output_object_json,agent_trace_json FROM general_runs WHERE run_id=%s',(item['run_id'],)).fetchone()
        output=r.obj(row['output_object_json'])
        if output.get('analysis_completion')!='partial':continue
        before=q.digest(output);steps=r.obj(row['agent_trace_json']).get('steps',[])
        audits=[s for s in steps if s.get('step')=='patient_record_result_contract']
        rejects=collections.Counter(x.get('reason',x.get('code','unknown')) for s in audits for x in s.get('rejections',[]) if isinstance(x,dict))
        removed=[]
        for gap in output.get('gaps',[]):
            issue=gap.get('removed_issue')
            if not isinstance(issue,dict):continue
            allowed={'fact':set(issue.get('fact_ids',[])),'basis':{v.get('source_ref') for v in issue.get('basis_refs',[]) if isinstance(v,dict)}}
            fields=[]
            for field in ('problem','trigger','reasoning','recommendation'):
                text=issue.get(field);flags=[]
                if not isinstance(text,str) or not text.strip():flags.append('empty_or_nonstring')
                else:
                    for token in re.findall(r'\{[^{}]*\}|[{}]',text):
                        inside=token[1:-1] if token.startswith('{') and token.endswith('}') else ''
                        kind,sep,ref=inside.partition(':')
                        if not sep or kind not in allowed or not ref or any(x.isspace() for x in ref):flags.append('malformed_placeholder')
                        elif ref not in allowed[kind]:flags.append('undeclared_placeholder')
                if flags:fields.append(dict(field=field,flags=sorted(set(flags))))
            removed.append(dict(invalid_fields=fields))
        if rejects['issue_invalid_placeholder_or_text']:
            assert len(removed)>=rejects['issue_invalid_placeholder_or_text'] and sum(bool(x['invalid_fields']) for x in removed)>=rejects['issue_invalid_placeholder_or_text']
        assert before==q.digest(r.obj(c.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s',(item['run_id'],)).fetchone()['output_object_json']))
        diagnosis=dict(gap_codes=dict(collections.Counter(g.get('code') for g in output.get('gaps',[]))), issue_partial_count=sum(x.get('record_evidence_status')=='partial' for x in output.get('issues',[])), ledger_status=output.get('ledger_status'), deterministic_missing=sum(x.get('status')=='missing' for x in output.get('deterministic_checks',[])), contract_rejection_count=sum(rejects.values()))
        assert diagnosis['ledger_status']=='partial' or diagnosis['issue_partial_count'] or diagnosis['contract_rejection_count']
        proof.append(dict(cause=diagnosis,owner='backend/app/services/patient_record_result_contract.py:1351',run_id=item['run_id'],completion='partial',contract_rejections=dict(rejects),removed_issue_count=len(removed),independent_structure_checks=removed,report_unchanged=True,
            ledger_not_checked_rows=sum(x.get('verdict')=='not_checked' for x in output.get('ledger',[])),ledger_not_checked_dimensions=sum(v.get('verdict')=='not_checked' for x in output.get('ledger',[]) for v in x.get('dimensions',{}).values()),
            conclusion='按宿主合同，台账未查维度或问题证据partial会使报告partial；具体计数与gap另列；不计完整成功，缺口保留。当前未证实生产代码缺陷。'))
r.dump('partial-diagnosis.json',proof)
print('partial独立核对',len(proof),'份；问题文本未落盘')
