#!/usr/bin/env python3
"""Read two persisted runs (single or batch), emit metadata only; no app/env/model.

Severity absent from historical reports is UNKNOWN, never zero. Use explicitly
chosen --serious-keyword conditions for a focused acceptance comparison.
"""
import argparse
import hashlib
import json
import re


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()


def summarize(row, keywords=()):
    report=json.loads(row.get('output_object_json') or '{}')
    trace=json.loads(row.get('agent_trace_json') or '{}')
    steps=trace.get('steps',[])
    deliveries=[s for s in steps if s.get('step')=='material_model_delivery']
    prefetch=next((s for s in steps if s.get('step')=='material_prefetch'),{})
    issues=[]
    for issue in report.get('issues',[]):
        text=' '.join(issue.get(f) or '' for f in ('problem','trigger','reasoning','recommendation'))
        severity=issue.get('severity') or issue.get('risk_level')
        serious=severity in ('high','critical','severe','严重','高风险') if severity else None
        if keywords: serious=any(word in text for word in keywords)
        # Match across ephemeral source IDs without leaking text to stdout.
        text=re.sub(r'\{(?:fact|basis):[^{}]+\}|\[(?:m_|basics_|procedures_)[^\]]+\]','',text)
        issues.append(dict(fingerprint=digest([text, sorted(issue.get('fact_ids',[]))]),serious=serious,
            matched_conditions=[word for word in keywords if word in text],
            blocked=issue.get('record_evidence_status')=='blocked'))
    ledger={i['entry_id']:{k:i.get(k) for k in ('verdict','category_code','dimensions')} for i in report.get('ledger',[])}
    return dict(run_id=row['run_id'],encounter_ref=report.get('encounter_ref'),status=row['status'],
        serious_conditions=sorted({word for i in issues if not i['blocked'] for word in i['matched_conditions']}),
        issue_count=sum(not i['blocked'] for i in issues),blocked_issue_count=sum(i['blocked'] for i in issues),
        serious_count=None if any(i['serious'] is None for i in issues) or (not issues and not keywords) else sum(i['serious'] and not i['blocked'] for i in issues),
        severity_rule='explicit keywords' if keywords else 'persisted severity (missing = unknown)',issues=issues,
        ledger=ledger,coverage=report.get('material_coverage'),
        preparation={k:prefetch.get(k) for k in ('input_hash','declaration_hash')},
        delivered_fact_ids=sorted({f for s in deliveries for f in s.get('fact_ids',[])}),
        delivered_blocks=[s.get('round_blocks',[]) for s in deliveries],
        input_hash=digest(row.get('inputs_json')),version_hash=digest(row.get('skill_version_snapshot_json')))


def read_runs(conn, run_id, keywords):
    rows=conn.execute('SELECT child_run_id FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY item_index',(run_id,)).fetchall()
    ids=[r['child_run_id'] for r in rows if r['child_run_id']] if rows else [run_id]
    result={}
    for identity in ids:
        row=conn.execute('''SELECT run_id,status,output_object_json,agent_trace_json,inputs_json,skill_version_snapshot_json
            FROM general_runs WHERE run_id=%s''',(identity,)).fetchone()
        if not row:raise ValueError('run not found')
        value=summarize(row,keywords)
        hashes={}
        trace=json.loads(row.get('agent_trace_json') or '{}')
        for step in trace.get('steps',[]):
            if step.get('step')!='material_model_delivery':continue
            for fact in step.get('fact_bindings',[]):
                parts=[]
                for claim in fact.get('record_refs',[]):
                    source=conn.execute('SELECT payload_json FROM patient_record_returned_sources WHERE source_ref=%s',(claim['source_ref'],)).fetchone()
                    if not source: parts.append('missing_receipt');continue
                    payload=json.loads(source['payload_json']);text=payload.get('excerpt') or '';base=payload.get('start',0)
                    span=claim.get('subrange') or dict(start=base,end=base+len(text))
                    parts.append(digest(text[max(0,span['start']-base):max(0,span['end']-base)]))
                hashes[fact['fact_id']]=sorted(parts)
        value['delivered_fact_hashes']=hashes
        ref=value['encounter_ref'] or {}
        key=(ref.get('encounter_id'),ref.get('version_id'))
        if key in result:raise ValueError('duplicate encounter/version in batch')
        result[key]=value
    return result


def compare(left,right):
    rows=[]
    for ref in sorted(set(left)|set(right),key=str):
        a,b=left.get(ref),right.get(ref)
        differences={}
        if a and b:
            for k in ('issue_count','blocked_issue_count','serious_count','serious_conditions','issues','coverage','delivered_fact_ids','delivered_blocks','input_hash','version_hash','preparation'):
                if a[k]!=b[k]: differences[k]=dict(left=a[k],right=b[k])
            if a.get('delivered_fact_hashes') != b.get('delivered_fact_hashes'):
                differences['delivered_fact_hashes']=dict(left=a.get('delivered_fact_hashes'),right=b.get('delivered_fact_hashes'))
            changed={k:dict(left=a['ledger'].get(k),right=b['ledger'].get(k)) for k in sorted(set(a['ledger'])|set(b['ledger'])) if a['ledger'].get(k)!=b['ledger'].get(k)}
            if changed:differences['ledger']=changed
        else:differences['missing_run']=True
        rows.append(dict(encounter_id=ref[0],version_id=ref[1],left=a,right=b,differences=differences))
    return dict(kind='material_run_comparison_v1',same=all(not r['differences'] for r in rows),records=rows)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('left');p.add_argument('right');p.add_argument('--dsn',required=True,help='Explicit PostgreSQL DSN; never loads .env')
    p.add_argument('--serious-keyword',action='append',default=[]);p.add_argument('--allow-differences',action='store_true')
    args=p.parse_args()
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(args.dsn,options='-c default_transaction_read_only=on',row_factory=dict_row) as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        result=compare(read_runs(conn,args.left,args.serious_keyword),read_runs(conn,args.right,args.serious_keyword))
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result['same'] or args.allow_differences else 2


if __name__=='__main__':raise SystemExit(main())
