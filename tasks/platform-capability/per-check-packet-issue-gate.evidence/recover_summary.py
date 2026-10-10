"""Read-only recovery after the already completed unique s4; no model/service operations."""
import logging,json,sys
from pathlib import Path
logging.disable(logging.CRITICAL)
HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE.parents[2]/'backend'),str(HERE.parents[2])]
import hashlib
from run_real_s4 import obj,capture

def recover():
    identity=json.loads((HERE/'real-identity.json').read_text())
    run_id=identity['run_id'];version_id=identity['version_id'];label='s4';errors=[]
    evidence=capture(run_id)
    parent=next(r for r in evidence['runs'] if r['run_id']==run_id)
    report=obj(parent['output_object_json']);trace=obj(parent['agent_trace_json'])
    from app.services.check_items_contract import validate_saved
    from app.services.common_result_exit_service import verify_submission
    from app.services.table_review_export_service import check_items_workbook_bytes
    validate_saved(report)
    if not verify_submission(dict(output=parent['output'],output_object=report,trace=trace),run_id=run_id,
        version_id=version_id,original_input=obj(parent['inputs_json']),check_input=True):raise RuntimeError('parent_seal_invalid')
    if report.get('execution_mode')!='per_check_packet/v1':raise RuntimeError('packet_not_executed')
    audits=evidence['audits']
    from app.core.forbidden_models import is_forbidden_model
    baseline=capture('79f4c88f-6623-4c02-b733-f20563870776')['audits']
    model_names={a['model_name'] for a in audits};baseline_names={a['model_name'] for a in baseline}
    forbidden=any(is_forbidden_model(n) for n in model_names)
    if forbidden:raise RuntimeError('forbidden_model_conflict')
    unknown=sum(a['prompt_tokens'] is None for a in audits)
    objects=report['coverage_snapshot']['objects'];excluded={d['object_id'] for d in report.get('object_scope',{}).get('decisions',[]) if d['decision']=='out_of_scope'}
    summary=dict(models_match_plain_query=model_names==baseline_names,forbidden_model_used=forbidden,status=parent['status'],wall_seconds=None,http_attempts=len(audits),
        logical_calls=len({a['logical_call_id'] for a in audits}),prompt_tokens=None if unknown else sum(a['prompt_tokens'] for a in audits),
        unknown_usage_attempts=unknown,child_runs=len(evidence['runs'])-1,expected_pairs=report['completion']['expected_pairs'],
        resolved_pairs=report['completion']['resolved_pairs'],model_submitted_pairs=report['completion']['model_submitted_pairs'],
        host_scope_pairs=report['completion'].get('host_scope_pairs',0),artifact_count=len(obj(parent['output_artifacts_json'])),seal_verified=True,stream_errors=errors)
    if label=='s4':
        summary['scope_reference_source']='user 2026-10-10 prompt'
        summary['excluded_object_nos']=[n for n,o in enumerate(objects,1) if o['object_id'] in excluded]
        summary['scope_reference_matches']=summary['excluded_object_nos']==[3,4,5,8]
        target=[]
        for no in (2,7):
            oid=objects[no-1]['object_id'];packets=[r for r in evidence['ledger'] if r['profile']=='per_check_packet/v1' and obj(r['frozen_input_json'])['object']['object_id']==oid]
            target.append(dict(object_no=no,packets=len(packets),actual_windows=sum(sum(w['actually_sent'] for w in obj(r['result_json']).get('delivery',{}).get('windows',[])) for r in packets),
                sealed_packets=sum(r['status']=='success' for r in packets),
                technically_complete_packets=sum(obj(r['result_json']).get('execution_state')=='technical_complete' for r in packets),
                manual_required_packets=sum(obj(r['result_json']).get('execution_state')=='manual_required' for r in packets),
                conclusion_codes=[i['conclusion_code'] for i in report['items'] if i['object_id']==oid]))
        summary['required_objects']=target
        summary['baseline']=dict(pr3b_seconds=151.357,pr3b_calls=35,pr3b_prompt_tokens=129150,pr3_seconds=102.041,pr3_calls=24,pr3_prompt_tokens=75421,pr2_fix_seconds=76.873,pr2_fix_calls=28,pr2_fix_prompt_tokens=30097)
        # Public completion/enum counts are mechanism evidence; citation support,
        # clause applicability and medical quality need the private human review.
    from collections import Counter
    packets=[r for r in evidence['ledger'] if r['profile']=='per_check_packet/v1']
    summary['format_failures']=sum(r['error_code']=='packet_submission_shape' for r in packets)
    summary['not_for_object_items']=sum('object_original_not_for_object' in i['gap_reasons'] for i in report['items'])
    summary['conclusion_codes']=dict(Counter(i['conclusion_code'] for i in report['items']))
    summary['supported_conclusions']=[dict(object_no=n,check_id=i['check_id'],conclusion_code=i['conclusion_code'],basis=[dict(role=b.get('role'),page_no=b.get('page_no'),quote_hash=hashlib.sha256((b.get('quote') or '').encode()).hexdigest()) for b in i.get('basis',[])]) for n,o in enumerate(objects,1) for i in report['items'] if i['object_id']==o['object_id'] and i['conclusion_code'] not in ('manual_required','out_of_scope','not_checked')]
    summary['per_object_codes']=[dict(object_no=n,codes=dict(Counter(i['conclusion_code'] for i in report['items'] if i['object_id']==o['object_id']))) for n,o in enumerate(objects,1)]
    summary['persistent_seconds']=parent['duration_ms']/1000
    summary['completion_tokens']=sum(a['completion_tokens'] or 0 for a in audits)
    summary['completion_usage_unknown']=sum(a['completion_tokens'] is None for a in audits)
    summary['cached_prompt_tokens']=sum(a['cached_prompt_tokens'] or 0 for a in audits)
    summary['cached_usage_unknown']=sum(a['cached_prompt_tokens'] is None for a in audits)
    summary['citation_rejected_items']=sum('citation_rejected' in i['gap_reasons'] for i in report['items'])
    rejected=[b for r in packets for i in obj(r['result_json']).get('submission',{}).get('output_object',{}).get('items',[]) for b in i.get('rejected_citations',[])]
    summary['source_page_mismatch_count']=sum(b.get('code')=='source_page_mismatch' for b in rejected)
    from analyze_context import project_context
    summary['context_delivery']=project_context(evidence,report)
    summary['gap_codes']=dict(Counter(code for i in report['items'] for code in i['gap_reasons']))
    reference_delivery=[]
    for no in (2,7):
        oid=objects[no-1]['object_id']
        for check_id in ('selection','duration'):
            packet=next((r for r in packets if obj(r['frozen_input_json'])['object']['object_id']==oid and obj(r['frozen_input_json'])['check']['check_id']==check_id),None)
            if packet is None:
                reference_delivery.append(dict(object_no=no,check_id=check_id,packet_present=False));continue
            frozen=obj(packet['frozen_input_json']);saved=obj(packet['result_json'])
            prepared=frozen['input'].get('reference_preparation',{})
            windows=saved.get('delivery',{}).get('windows',[])
            original_rows=frozen['input'].get('originals',[])
            units=[]
            for w in windows:
                source=w['source']
                if source.get('source_role')!='reference' or source.get('document_id')!='3c5ba92b-8d35-4fab-a53c-bfec1e42d687':continue
                row=next((r for r in original_rows if r['source']['source_ref']==w['source_ref']),{})
                units.append(dict(document_id=source['document_id'],
                    page_no=source.get('page_no'),
                    actually_sent=w['actually_sent'],sent_chars=sum(b-a for a,b in w['sent_ranges']),
                    text_hash=hashlib.sha256(w['text'].encode()).hexdigest(),
                    term_counts={term:w['text'].count(term) for term in ('手术','围手术期','预防','头孢','切口','24小时','疗程')}))
            item=next((i for i in report['items'] if i['object_id']==oid and i['check_id']==check_id),{})
            reference_delivery.append(dict(object_no=no,check_id=check_id,packet_present=True,
                conclusion_code=item.get('conclusion_code'),gap_codes=item.get('gap_reasons',[]),units=units,
                preparation={k:prepared.get(k) for k in ('logical_preparations','searches','reads','seconds','delivered_chars','incomplete_section','stop_reason')},
                input_gap_codes=frozen['input']['gaps']))
    summary['reference_delivery']=reference_delivery
    from diagnose import project
    summary['packets']=project(evidence,report)
    summary['elapsed_to_capture_failure_seconds']=(HERE/'real-failure.json').stat().st_mtime-json.loads((HERE/'submission-started.json').read_text())['at']
    summary['wall_metric_unavailable_reason']='post_run_analysis_import_failed'
    summary['parent_input_hash']=hashlib.sha256(json.dumps(obj(parent['inputs_json']),sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    from app.core.database import get_conn,fetch_one
    with get_conn() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        v=fetch_one(conn,'SELECT input_schema_json FROM skill_versions WHERE skill_version_id=%s',(version_id,))
    keys={f['key'] for f in obj(v['input_schema_json'])['fields']}
    def find(value,depth=0):
        if not isinstance(value,dict) or depth>5:return []
        found=[{k:value[k] for k in keys}] if keys<=set(value) else []
        for child in value.values():
            if isinstance(child,dict):found.extend(find(child,depth+1))
        return found
    now=find(obj(parent['inputs_json']))
    prior=capture('bf056927-2634-4250-ac5a-04317f838196')
    prior_parent=next(r for r in prior['runs'] if r['run_id']=='bf056927-2634-4250-ac5a-04317f838196')
    before=find(obj(prior_parent['inputs_json']))
    if len(now)!=1 or len(before)!=1:raise RuntimeError('ambiguous_form_input')
    summary['form_hash']=hashlib.sha256(json.dumps(now[0],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    summary['form_inputs_same_as_pr4a']=now[0]==before[0]
    summary['redis_db']=9
    (HERE/'real-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))

if __name__=='__main__':
    recover()
