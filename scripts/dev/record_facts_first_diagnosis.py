"""Read-only audit of existing encounter Studio runs; never prints clinical text.

Run with the canonical backend Python/config and PYTHONPATH. Database access is
only through get_conn; each transaction is READ ONLY. This script does not
launch, publish, repair, or invoke models. Input measurements, if provided, must
contain only lengths/hashes/provider usage, never messages or credentials.
"""
import argparse
import json
import logging
from collections import Counter
from pathlib import Path

logging.disable(logging.CRITICAL)
from app.core.database import get_conn, loads_json
from app.services.patient_record_qa_evidence import valid_subset


def decoded(value):
    return loads_json(value, {})


def inspect(conn, run_id):
    row = conn.execute("SELECT run_id,status,duration_ms,skill_version_id,"
        "agent_trace_json,output_object_json FROM general_runs WHERE run_id=%s", (run_id,)).fetchone()
    if not row:
        raise ValueError('RUN_NOT_FOUND')
    trace, report = decoded(row['agent_trace_json']), decoded(row['output_object_json'])
    bound = conn.execute('SELECT context_json FROM encounter_run_bindings WHERE run_id=%s', (run_id,)).fetchone()
    context = decoded(bound['context_json'])
    steps = trace.get('steps', [])
    ranges = {}
    delivered_basis = set()
    for step in steps:
        delivered_basis.update(step.get('basis_refs', []))
        for source in step.get('record_ranges', []):
            ranges.setdefault(source['source_ref'], []).append((source['start'], source['end']))
    receipts = {r['source_ref']: decoded(r['payload_json']) for r in conn.execute(
        'SELECT s.source_ref,s.payload_json FROM patient_record_returned_sources s '
        'JOIN patient_record_qa_runs q ON q.qa_run_id=s.qa_run_id WHERE q.general_run_id=%s', (run_id,))}
    identity_bad = sum(any(r.get(k) != context.get(k) for k in
        ('general_run_id','encounter_id','version_id','parse_run_id','user_id') if k != 'user_id')
        or r.get('returned_to') != context.get('user_id') for r in receipts.values())
    checks = []
    for fact in report.get('facts', []):
        for ref in fact.get('record_refs', []):
            receipt = receipts.get(ref['source_ref'])
            literal = bool(receipt and valid_subset(receipt, ref, qa_run_id=receipt['qa_run_id'],
                user_id=context['user_id'], general_run_id=run_id))
            cursor = ref['start']
            for a,b in sorted(set(ranges.get(ref['source_ref'], []))):
                if a <= cursor < b:
                    cursor = max(cursor, b)
            checks.append(dict(fact_id=fact['fact_id'],source_ref=ref['source_ref'],
                literal_and_identity=literal, actually_sent=cursor >= ref['end']))
    basis = [b for issue in report.get('issues', []) for b in issue.get('basis_refs', [])]
    from app.services.knowledge_source_projection_service import verify_persisted_source_receipt_seal
    basis_checks = [dict(source_ref=b.get('source_ref'),
        actual_delivery=b.get('source_ref') in delivered_basis,
        same_run=b.get('origin_run_id') == run_id,
        seal_valid=verify_persisted_source_receipt_seal(b)) for b in basis]
    events = conn.execute('SELECT seq,event_type,created_at,payload_json FROM general_run_events '
        'WHERE run_id=%s ORDER BY seq', (run_id,)).fetchall()
    calls = conn.execute('SELECT audit_call_id,logical_call_id,retry_index,model_name,task_name,'
        'prompt_tokens,completion_tokens,cached_prompt_tokens,elapsed_ms,status_code '
        'FROM llm_call_audit WHERE run_id=%s ORDER BY created_at,audit_call_id', (run_id,)).fetchall()
    safe_steps = []
    for i,step in enumerate(steps):
        safe = dict(index=i,step=step.get('step'),tool=step.get('tool'))
        for key in ('duration_ms','reason','input_tokens_before','input_tokens_after',
            'runtime_limits','cumulative_input_estimated','material_blocks','catalogue_chars',
            'prompt_chars','user_input_chars','tool_schema_chars','model_message_chars',
            'max_input','max_attempts','max_total_input','expected_complete',
            'raw_output_chars','trace_truncated','finish_reason','usage','phase',
            'rejections','ledger_shape_diagnostics','ledger_errors','degraded_items_to_manual',
            'expected_count','delivered_count','pending_count','resource_snapshot'):
            if key in step:
                safe[key] = step[key]
        if step.get('step') in ('material_prefetch','material_model_delivery'):
            safe['blocks'] = [{k:b[k] for k in ('block_id','coverage') if k in b} for b in step.get('blocks', [])]
            safe['expected_entry_ids'] = step.get('expected_entry_ids', [])
            safe['fact_ids'] = step.get('fact_ids', [])
            safe['record_ranges'] = step.get('record_ranges', [])
        if step.get('step') == 'patient_record_final_model_output':
            raw = step.get('raw_output', '')
            try:
                from app.services.material_blocks.skill_loop_report_json import parse
                draft = parse(raw, dict, [])
                safe['draft'] = dict(fact_ids=[f.get('fact_id') for f in draft.get('facts', [])],
                    issue_count=len(draft.get('issues', [])),
                    ledger=[dict(entry_id=r.get('entry_id'),verdict=r.get('verdict'),
                        dimensions={k:v.get('verdict') for k,v in r.get('dimensions',{}).items()})
                        for r in draft.get('ledger', [])])
            except (ValueError,TypeError):
                safe['draft_parseable'] = False
        safe_steps.append(safe)
    return dict(run_id=run_id,status=row['status'],duration_ms=row['duration_ms'],
        skill_version_id=row['skill_version_id'],
        binding={k:context.get(k) for k in ('encounter_id','version_id','parse_run_id','generation_id','structure_id')},
        totals=dict(calls=len(calls),prompt_tokens=sum(r['prompt_tokens'] or 0 for r in calls),
            completion_tokens=sum(r['completion_tokens'] or 0 for r in calls),
            cached_prompt_tokens=sum(r['cached_prompt_tokens'] or 0 for r in calls),
            model_ms=sum(r['elapsed_ms'] or 0 for r in calls)),calls=calls,
        report={k:report.get(k) for k in ('analysis_completion','ledger_status','record_evidence_status','basis_status')},
        ledger_count=len(report.get('ledger', [])),
        ledger_verdicts=dict(Counter(r.get('verdict') for r in report.get('ledger', []))),
        issues=[dict(issue_id=i.get('issue_id'),fact_ids=i.get('fact_ids'),
            record_evidence_status=i.get('record_evidence_status'),basis_status=i.get('basis_status'),
            evidence_floor_verdict=i.get('evidence_floor_verdict')) for i in report.get('issues', [])],
        engineering=dict(receipts=len(receipts),cross_identity_count=identity_bad,
            accepted_record_refs=checks,
            accepted_basis_checks=basis_checks,
            accepted_basis_refs=[{k:b.get(k) for k in ('source_ref','origin_run_id','source_kind','channel','runtime_owner','sent_ranges')} for b in basis],
            record_refs_in_basis=sum(b.get('source_ref') in receipts for b in basis)),
        steps=safe_steps,
        event_times=[dict(seq=e['seq'],event_type=e['event_type'],created_at=e['created_at']) for e in events])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-ids', nargs='+', required=True)
    parser.add_argument('--measurements', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with get_conn() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        data = dict(runs=[inspect(conn, r) for r in args.run_ids])
    if args.measurements:
        data['input_measurements'] = json.loads(args.measurements.read_text())
    args.output.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str) + '\n')
    print(json.dumps(dict(output=str(args.output),runs=[dict(run_id=r['run_id'],status=r['status'],
        seconds=r['duration_ms']/1000 if r['duration_ms'] is not None else None,
        **r['totals'],ledger_verdicts=r['ledger_verdicts']) for r in data['runs']]),ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(json.dumps(dict(error_class=type(exc).__name__)))
        raise SystemExit(1) from None
