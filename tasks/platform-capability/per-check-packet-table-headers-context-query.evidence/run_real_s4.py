"""One s4 of the existing unpublished draft, via the main environment loader.

PHI stays in the owned temporary private root and is removed on exit.
Public submission/identity markers prevent automatic replay.
"""
import argparse
import fcntl
import logging
logging.disable(logging.CRITICAL)
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from urllib.parse import urlsplit, urlunsplit
import uuid

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
sys.path[:0]=[str(ROOT/'backend'),str(ROOT)]
PRIVATE=ROOT/'.private-run'
API='http://127.0.0.1:8017'
MEDICATION_SKILL='2b37e769-dfcf-42e3-8e2c-32dddb510e1c'


def obj(value):return json.loads(value) if isinstance(value,str) else value or {}


def private_dump(name,value):
    path=PRIVATE/name
    with open(path,'w',opener=lambda p,f:os.open(p,f,0o600)) as out:
        json.dump(value,out,ensure_ascii=False,indent=2,default=str)


def request(path,payload=None,auth=None,timeout=120):
    headers={'Content-Type':'application/json'}
    if auth:headers['Authorization']='Bearer '+auth
    body=None if payload is None else json.dumps(payload,ensure_ascii=False).encode()
    return urllib.request.urlopen(urllib.request.Request(API+path,data=body,headers=headers),timeout=timeout)


def api(path,payload=None,auth=None):
    with request(path,payload,auth) as response:
        body=json.load(response)
        return body.get('data',body)


def rows(query,args=()):
    from app.core.database import get_conn,fetch_all
    with get_conn() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        return fetch_all(conn,query,args)


def version(skill_id,version_id,auth):
    versions=api('/api/v1/skills/'+skill_id+'/versions',auth=auth)
    if isinstance(versions,dict):versions=versions.get('items',versions.get('versions',[]))
    return next(v for v in versions if (v.get('skill_version_id') or v.get('version_id'))==version_id)



def capture(run_id):
    return dict(runs=rows('SELECT * FROM general_runs WHERE run_id=%s OR parent_run_id=%s',(run_id,run_id)),
        ledger=rows('SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY profile,item_index',(run_id,)),
        audits=rows('''SELECT audit_call_id,logical_call_id,retry_index,source_kind,source_id,run_id,task_name,model_name,
            request_hash,generation_params_json,status_code,elapsed_ms,prompt_tokens,completion_tokens,cached_prompt_tokens,error_kind,created_at
            FROM llm_call_audit WHERE run_id=%s ORDER BY created_at''',(run_id,)))


def evaluate(label,skill_id,version_id,inputs,auth):
    if (PRIVATE/(label+'-request.json')).exists():raise RuntimeError('existing_submission_no_automatic_replay')
    (HERE/'submission-started.json').write_text(json.dumps(dict(version_id=version_id,at=time.time())))
    started=time.monotonic()
    stream=request(f'/api/v1/skill-editor/{skill_id}/versions/{version_id}/preview-stream',dict(inputs=inputs),auth)
    run_id=stream.headers.get('X-Run-Id')
    if not run_id:raise RuntimeError('missing_run_id')
    private_dump(label+'-identity.json',dict(run_id=run_id))
    (PRIVATE/'real-identity.json').write_text(json.dumps(dict(run_id=run_id)))
    (HERE/'real-identity.json').write_text(json.dumps(dict(run_id=run_id,version_id=version_id)))
    errors=[]
    def drain():
        try:
            with stream,open(PRIVATE/(label+'.stream'),'wb',opener=lambda p,f:os.open(p,f,0o600)) as out:
                while True:
                    block=stream.read(4096)
                    if not block:break
                    out.write(block);out.flush()
        except Exception as exc:errors.append(type(exc).__name__)
    reader=threading.Thread(target=drain,daemon=True);reader.start()
    while True:
        if time.monotonic()-started>600:raise RuntimeError('run_monitor_timeout')
        evidence=capture(run_id)
        parent=next(r for r in evidence['runs'] if r['run_id']==run_id)
        if parent['status'] not in ('running','queued'):break
        time.sleep(1)
    reader.join(timeout=5)
    # Raw records remain in memory and are never printed or delivered.
    report=obj(parent['output_object_json']);trace=obj(parent['agent_trace_json'])
    from app.services.check_items_contract import validate_saved
    from app.services.common_result_exit_service import verify_submission
    from app.services.table_review_export_service import check_items_workbook_bytes
    validate_saved(report)
    if not verify_submission(dict(output=parent['output'],output_object=report,trace=trace),run_id=run_id,
        version_id=version_id,original_input=obj(parent['inputs_json']),check_input=True):raise RuntimeError('parent_seal_invalid')
    if report.get('execution_mode')!='per_check_packet/v1':raise RuntimeError('packet_not_executed')
    with open((PRIVATE/(label+'.xlsx')),'wb',opener=lambda p,f:os.open(p,f,0o600)) as out:out.write(check_items_workbook_bytes(report))
    audits=evidence['audits']
    from app.core.forbidden_models import is_forbidden_model
    baseline=capture('0695866a-0103-4442-a3c4-e903da33b424')['audits']
    model_names={a['model_name'] for a in audits};baseline_names={a['model_name'] for a in baseline}
    forbidden=any(is_forbidden_model(n) for n in model_names)
    if forbidden:raise RuntimeError('forbidden_model_conflict')
    unknown=sum(a['prompt_tokens'] is None for a in audits)
    objects=report['coverage_snapshot']['objects'];excluded={d['object_id'] for d in report.get('object_scope',{}).get('decisions',[]) if d['decision']=='out_of_scope'}
    summary=dict(models_match_issue_gate=model_names==baseline_names,forbidden_model_used=forbidden,status=parent['status'],wall_seconds=time.monotonic()-started,http_attempts=len(audits),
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
    from analyze_delivery import project_delivery
    summary['table_headers']=project_delivery(evidence)
    summary['issue_support']=[dict(object_no=p['object_no'],check_id=p['check_id'],basis=p['basis'],clause_category='unverified',support_status='requires_clause_applicability_review') for p in summary['packets'] if p['final']=='issue']
    private_dump(label+'-summary.json',summary)
    return summary


def main():
    if (HERE/'real-identity.json').exists() or (HERE/'submission-started.json').exists():
        raise RuntimeError('existing_submission_no_automatic_replay')
    if PRIVATE.exists():raise RuntimeError('private_capture_already_exists')
    # Fail before any service/DB change if the sandbox cannot bind a local instance.
    with socket.socket() as check:
        check.bind(('127.0.0.1',8017))
    from app.core.database import get_conn
    while True:
        with get_conn() as conn:load=conn.execute('SELECT count(*) AS n FROM pg_stat_activity').fetchone()['n']
        print('pg_stat_activity',load,flush=True)
        if load<45:break
        time.sleep(60)
    runtime_schema='packheaders_eval_'+uuid.uuid4().hex[:12]
    env=dict(os.environ,AGENT_RUNTIME_PG_SCHEMA=runtime_schema,AGENT_RUNTIME_ENABLED='false',
        STORAGE_ROOT=str(PRIVATE/'storage'),ALLOW_UNSAFE_REPO_STORAGE='true',
        SANDBOX_STAGED_DIR=str(PRIVATE/'staged'),EXTERNAL_ARTIFACT_ROOT=str(PRIVATE/'artifacts'),
        LLM_EVALUATION_CAPTURE_DIR=str(PRIVATE/'captures'),PYTHONPATH=str(ROOT/'backend')+':'+str(ROOT),PYTHONPYCACHEPREFIX='/tmp/packheaders-real-pycache')
    redis_url=urlsplit(env['REDIS_URL']);env['REDIS_URL']=urlunsplit(redis_url._replace(path='/9'))
    import redis as redis_client
    client=redis_client.Redis.from_url(env['REDIS_URL'])
    if client.dbsize():client.close();raise RuntimeError('isolated_redis_db_not_empty')
    client.close()
    PRIVATE.mkdir(mode=0o700)
    (PRIVATE/'captures').mkdir(mode=0o700)
    log=open(PRIVATE/'backend.log','wb',opener=lambda p,f:os.open(p,f,0o600))
    process=None
    owned_redis_keys=set()
    try:
        process=subprocess.Popen([sys.executable,str(HERE/'serve_isolated.py')],cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
        for _ in range(120):
            if process.poll() is not None:raise RuntimeError('isolated_backend_startup_failed')
            try:
                with urllib.request.urlopen(API+'/health',timeout=1):break
            except Exception:time.sleep(1)
        else:raise RuntimeError('isolated_backend_not_ready')
        login=api('/api/v1/auth/login',dict(username=os.environ['STUDIO_USER'],password=os.environ['STUDIO_PASS']))
        auth=login.get('token') or login.get('access_token')
        record_version='48a93a9a-a6d1-49ad-8640-da8209224c5c'
        saved=version(MEDICATION_SKILL,record_version,auth)
        if saved.get('is_published'):raise RuntimeError('draft_must_be_unpublished')
        from app.services.patient_record_run_context import start_run_context
        from app.services.tool_runtime.bound_record_reader import BoundRecordReader
        with get_conn() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            context,_,_=start_run_context(conn,'0695866a-0103-4442-a3c4-e903da33b424')
            execution_types=[d['document_type'] for d in BoundRecordReader.sections(context)]
        from draft_context import clone_draft
        record_version=clone_draft(saved,auth,api,HERE,rows,execution_types)
        previous_run=next(r for r in capture('0695866a-0103-4442-a3c4-e903da33b424')['runs'] if r['run_id']=='0695866a-0103-4442-a3c4-e903da33b424')
        stored=obj(previous_run['inputs_json'])
        field_keys={f['key'] for f in obj(saved['input_schema'])['fields']}
        def find_inputs(value,depth=0):
            if not isinstance(value,dict) or depth>5:return []
            found=[value] if field_keys<=set(value) else []
            for item in value.values():
                if isinstance(item,dict):found.extend(find_inputs(item,depth+1))
            return found
        candidates=find_inputs(stored)
        if len(candidates)!=1:raise RuntimeError('baseline_form_inputs_unavailable')
        inputs={k:candidates[0][k] for k in field_keys}
        summary=evaluate('s4',MEDICATION_SKILL,record_version,inputs,auth)
        client=redis_client.Redis.from_url(env['REDIS_URL'])
        owned_redis_keys=set(client.scan_iter());client.close()
        summary['issue_gate_baseline']=dict(run_id='0695866a-0103-4442-a3c4-e903da33b424',seconds=115.241,calls=26,prompt_tokens=145540,cached_prompt_tokens=38656,completion_tokens=15845,packets=16,issue=0,no_concern=0,citation_rejected=1,format_failures=0)
        summary['form_hash']=hashlib.sha256(json.dumps(inputs,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        summary['runtime_schema']=runtime_schema;summary['redis_db']=9
        (HERE/'real-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
        print('real_acceptance_finished',flush=True)
    finally:
        if process is not None:
            process.terminate()
            try:process.wait(timeout=20)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
        log.close()
        from app.core.database import get_conn
        from psycopg import sql
        with get_conn() as conn:
            conn.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(runtime_schema)));conn.commit()
        client=redis_client.Redis.from_url(env['REDIS_URL'])
        keys=list(client.scan_iter())
        if keys:client.delete(*keys)
        remaining=client.dbsize();client.close()
        (HERE/'real-cleanup.json').write_text(json.dumps(dict(process_stopped=True,runtime_schema_removed=True,private_body_removed=True,redis_db=9,owned_keys_removed=len(keys),remaining_keys=remaining)))
        import shutil
        shutil.rmtree(PRIVATE)

if __name__=='__main__':
    try:
        with open('/tmp/yxdp2-test-all.lock','a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            main()
    except Exception as exc:
        # Explicit codes, status, sizes and hashes only; no exception messages/bodies.
        import urllib.error
        failure=dict(error_type=type(exc).__name__)
        allowed={'existing_submission_no_automatic_replay','private_capture_already_exists','isolated_redis_db_not_empty','isolated_backend_startup_failed','isolated_backend_not_ready','draft_must_be_unpublished','baseline_form_inputs_unavailable','run_monitor_timeout','packet_not_executed','parent_seal_invalid','draft_base_changed','draft_failed_verification','draft_check_identity_changed','draft_creation_identity_missing','draft_unrelated_content_changed','draft_bundle_not_durable','forbidden_model_conflict'}
        if isinstance(exc,RuntimeError) and str(exc) in allowed:failure['code']=str(exc)
        if isinstance(exc,OSError):failure['errno']=exc.errno
        if isinstance(exc,urllib.error.HTTPError):
            body=exc.read();failure.update(status=exc.code,body_chars=len(body),body_hash=hashlib.sha256(body).hexdigest())
        (HERE/'real-failure.json').write_text(json.dumps(failure))
        print('real_runner_stopped',failure['error_type'],failure.get('code',''),flush=True)
        sys.exit(1)
