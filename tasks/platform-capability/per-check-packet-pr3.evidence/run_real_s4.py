"""One local PACK-PR3 acceptance via the main run-with-local-env.sh.

The unpublished draft changes only selection/duration references. PHI lives
only in the temporary private capture root, removed on exit. A public run
identity prevents automatic replay; --existing-draft is for pre-submit recovery.
"""
import argparse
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
    private_dump(label+'-request.json',dict(skill_id=skill_id,version_id=version_id,inputs=inputs))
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
        evidence=capture(run_id)
        parent=next(r for r in evidence['runs'] if r['run_id']==run_id)
        if parent['status'] not in ('running','queued'):break
        time.sleep(1)
    reader.join(timeout=5)
    private_dump(label+'-evidence.json',evidence)
    private_dump(label+'-api-result.json',api('/api/v1/skill-editor/previews/'+run_id,auth=auth))
    report=obj(parent['output_object_json']);trace=obj(parent['agent_trace_json'])
    from app.services.check_items_contract import validate_saved
    from app.services.common_result_exit_service import verify_submission
    from app.services.table_review_export_service import check_items_workbook_bytes
    validate_saved(report)
    if not verify_submission(dict(output=parent['output'],output_object=report,trace=trace),run_id=run_id,
        version_id=version_id,original_input=obj(parent['inputs_json']),check_input=True):raise RuntimeError('parent_seal_invalid')
    if report.get('execution_mode')!='per_check_packet/v1':raise RuntimeError('packet_not_executed')
    with open((PRIVATE/(label+'.xlsx')),'wb',opener=lambda p,f:os.open(p,f,0o600)) as out:out.write(check_items_workbook_bytes(report))
    audits=evidence['audits'];unknown=sum(a['prompt_tokens'] is None for a in audits)
    objects=report['coverage_snapshot']['objects'];excluded={d['object_id'] for d in report.get('object_scope',{}).get('decisions',[]) if d['decision']=='out_of_scope'}
    summary=dict(status=parent['status'],wall_seconds=time.monotonic()-started,http_attempts=len(audits),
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
        summary['baseline']=dict(http_attempts=29,wall_seconds=188,origin='user supplied #862 s4 baseline; frozen route/generation comparison still required')
        # Public completion/enum counts are mechanism evidence; citation support,
        # clause applicability and medical quality need the private human review.
    from collections import Counter
    packets=[r for r in evidence['ledger'] if r['profile']=='per_check_packet/v1']
    summary['format_failures']=sum(r['error_code']=='packet_submission_shape' for r in packets)
    summary['not_for_object_items']=sum('object_original_not_for_object' in i['gap_reasons'] for i in report['items'])
    summary['per_object_codes']=[dict(object_no=n,codes=dict(Counter(i['conclusion_code'] for i in report['items'] if i['object_id']==o['object_id']))) for n,o in enumerate(objects,1)]
    summary['persistent_seconds']=parent['duration_ms']/1000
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
                units.append(dict(document_id=source['document_id'],document_name=source.get('document_name'),
                    page_no=source.get('page_no'),section_path=row.get('section_path',[]),
                    actually_sent=w['actually_sent'],sent_chars=sum(b-a for a,b in w['sent_ranges']),
                    text_hash=hashlib.sha256(w['text'].encode()).hexdigest()))
            item=next((i for i in report['items'] if i['object_id']==oid and i['check_id']==check_id),{})
            reference_delivery.append(dict(object_no=no,check_id=check_id,packet_present=True,
                conclusion_code=item.get('conclusion_code'),gap_codes=item.get('gap_reasons',[]),units=units,
                preparation={k:prepared.get(k) for k in ('logical_preparations','searches','reads','seconds','delivered_chars','incomplete_section','stop_reason')},
                input_gap_codes=frozen['input']['gaps']))
    summary['reference_delivery']=reference_delivery
    private_dump(label+'-summary.json',summary)
    return summary


def create_test_draft(auth):
    from copy import deepcopy
    from app.schemas.skills import CreateSkillVersionRequest
    base=version(MEDICATION_SKILL,'98ba2c3f-2f8b-4675-affc-cd0fd7359442',auth)
    payload={}
    for field in CreateSkillVersionRequest.model_fields:
        if field in base:payload[field]=deepcopy(base[field])
        elif field+'_json' in base:payload[field]=obj(base[field+'_json'])
    payload['version_label']='PACK-PR3 测试资料 Claude 代确认'
    checks=payload['output_schema']['result_contract']['checks']
    for c in checks:
        if c['check_id'] in ('selection','duration'):
            c['references']=[dict(doc_id='3c5ba92b-8d35-4fab-a53c-bfec1e42d687')]
    draft_id=api('/api/v1/skills/'+MEDICATION_SKILL+'/versions',payload,auth)['version_id']
    (HERE/'draft-identity.json').write_text(json.dumps(dict(draft_version_id=draft_id,verification='pending')))
    saved=version(MEDICATION_SKILL,draft_id,auth)
    for field,value in payload.items():
        if field in ('version_label',):continue
        current=saved.get(field,obj(saved.get(field+'_json')))
        if current!=value:raise RuntimeError('draft_copy_drift')
    if saved.get('is_published'):raise RuntimeError('draft_must_be_unpublished')
    (HERE/'draft-identity.json').write_text(json.dumps(dict(base_version_id='98ba2c3f-2f8b-4675-affc-cd0fd7359442',
        draft_version_id=draft_id,is_published=False,changed_checks=['selection','duration'],
        document_id='3c5ba92b-8d35-4fab-a53c-bfec1e42d687',content_hash=hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()),indent=2))
    return draft_id

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--existing-draft', action='store_true')
    parser.add_argument('--record-base-version',default=BASE_VERSION)
    args=parser.parse_args()
    # Permission check is first. No fallback to the repo or /tmp for PHI.
    if (HERE/'real-identity.json').exists() or ((HERE/'draft-identity.json').exists() and not args.existing_draft):raise RuntimeError('existing_submission_no_automatic_replay')
    PRIVATE.mkdir(mode=0o700,parents=True,exist_ok=True)
    probe=PRIVATE/'.write-check';probe.write_text('');probe.unlink()
    if (PRIVATE/'submission-started.json').exists():raise RuntimeError('existing_submission_no_automatic_replay')
    with socket.socket() as check:
        if check.connect_ex(('127.0.0.1',8017))==0:raise RuntimeError('temporary_port_in_use')
    runtime_schema='packpr3_eval_'+uuid.uuid4().hex[:12]
    capture_dir=PRIVATE/'captures';capture_dir.mkdir(exist_ok=True)
    env=dict(os.environ,AGENT_RUNTIME_PG_SCHEMA=runtime_schema,AGENT_RUNTIME_ENABLED='false',
        STORAGE_ROOT=str(PRIVATE/'storage'),ALLOW_UNSAFE_REPO_STORAGE='true',
        SANDBOX_STAGED_DIR=str(PRIVATE/'staged'),EXTERNAL_ARTIFACT_ROOT=str(PRIVATE/'artifacts'),
        LLM_EVALUATION_CAPTURE_DIR=str(capture_dir),PYTHONPATH=str(ROOT/'backend')+':'+str(ROOT),PYTHONPYCACHEPREFIX='/tmp/packpr3-real-pycache')
    redis=urlsplit(env['REDIS_URL']);env['REDIS_URL']=urlunsplit(redis._replace(path='/11'))
    # Stop if the isolated Redis DB has existing data; never flush it.
    import redis as redis_client
    client=redis_client.Redis.from_url(env['REDIS_URL'])
    if client.dbsize():raise RuntimeError('isolated_redis_db_not_empty')
    client.close()
    log=open(PRIVATE/'backend.log','wb',opener=lambda p,f:os.open(p,f,0o600))
    process=subprocess.Popen([sys.executable,str(HERE/'serve_isolated.py')],cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
    try:
        for _ in range(120):
            if process.poll() is not None:
                log.flush()
                import re
                body=(PRIVATE/'backend.log').read_text(errors='replace')
                types=re.findall(r'^([A-Za-z_][A-Za-z0-9_]*(?:Error|Exception)):',body,re.MULTILINE)
                allowed=('patient_artifact_storage_must_be_private','runtime_schema_not_isolated','real_model_required')
                (HERE/'startup-diagnosis.json').write_text(json.dumps(dict(exit_code=process.returncode,
                    error_types=types,log_chars=len(body),log_hash=hashlib.sha256(body.encode()).hexdigest(),
                    guard_codes=[code for code in allowed if code in body],
                    bind_permission_denied=('error while attempting to bind' in body and 'operation not permitted' in body.lower()))))
                raise RuntimeError('isolated_backend_startup_failed')
            try:
                with urllib.request.urlopen(API+'/health',timeout=1):break
            except Exception:time.sleep(1)
        else:raise RuntimeError('isolated_backend_not_ready')
        login=api('/api/v1/auth/login',dict(username=os.environ['STUDIO_USER'],password=os.environ['STUDIO_PASS']))
        auth=login.get('token') or login.get('access_token')
        record_version=json.loads((HERE/'draft-identity.json').read_text())['draft_version_id'] if args.existing_draft else create_test_draft(auth)
        previous_run=next(r for r in capture('4de5b178-263a-4f8d-9beb-a7181208b330')['runs'] if r['run_id']=='4de5b178-263a-4f8d-9beb-a7181208b330')
        stored=obj(previous_run['inputs_json'])
        schema=obj(version(MEDICATION_SKILL,record_version,auth)['input_schema'])
        field_keys={f['key'] for f in schema['fields']}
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
        summary['baseline']=dict(seconds=76.873,http_attempts=28,prompt_tokens=30097)
        summary['runtime_schema']=runtime_schema
        summary['redis_db']=11
        (HERE/'real-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
        (HERE/'startup-diagnosis.json').write_text(json.dumps(dict(started=True,isolated_port=8017)))
        print('real_acceptance_finished',flush=True)
        ok_done=True
    finally:
        process.terminate()
        try:process.wait(timeout=20)
        except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
        log.close()
        # The random runtime schema belongs only to this isolated instance.
        from app.core.database import get_conn
        from psycopg import sql
        with get_conn() as conn:
            conn.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(runtime_schema)))
            conn.commit()
        client=redis_client.Redis.from_url(env['REDIS_URL'])
        keys=list(client.scan_iter())
        if keys:client.delete(*keys)
        remaining=client.dbsize();client.close()
        (HERE/'real-cleanup.json').write_text(json.dumps(dict(process_stopped=True,runtime_schema_removed=True,
            redis_db=11,owned_keys_removed=len(keys),remaining_keys=remaining)))
        # Remove every private body/log/artifact after the code-only summary.
        import shutil
        shutil.rmtree(PRIVATE)



if __name__=='__main__':
    try:main()
    except Exception as exc:
        import urllib.error
        if isinstance(exc,urllib.error.HTTPError):
            body=exc.read()
            failure=dict(status=exc.code,body_chars=len(body),body_hash=hashlib.sha256(body).hexdigest())
            try:
                parsed=json.loads(body);detail=parsed.get('detail',parsed.get('error',{}))
                if isinstance(detail,dict):
                    code=detail.get('code',detail.get('error'))
                    if isinstance(code,str) and code.isascii() and len(code)<120 and all(c.isalnum() or c=='_' for c in code):failure['code']=code
                elif isinstance(detail,list):failure['validation_error_count']=len(detail)
                elif isinstance(detail,str) and detail.isascii() and len(detail)<120 and all(c.isalnum() or c=='_' for c in detail):failure['code']=detail
            except Exception:pass
            (HERE/'http-failure.json').write_text(json.dumps(failure))
        # Never echo provider bodies, credential-bearing errors or record text.
        code=str(exc) if isinstance(exc,RuntimeError) and str(exc) in {
            'temporary_port_in_use','isolated_backend_startup_failed','isolated_backend_not_ready',
            'isolated_redis_db_not_empty','existing_submission_no_automatic_replay',
            'packet_not_executed','parent_seal_invalid','real_model_required'} else type(exc).__name__
        print('real_runner_stopped:'+code,flush=True)
        raise SystemExit(1)
