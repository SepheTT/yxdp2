"""Local-host-only PACK-PR2 acceptance; never automatically replays a submission.

Run via the main checkout's run-with-local-env.sh. This session cannot execute
this script because its private output root is outside the allowed write roots.
The baseline medication draft needs confirmed PR1 metadata before a packet
version can be created. No missing source quote/input scope is synthesized.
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
PRIVATE=Path.home()/'.yxdp2/record-packpr2-20261010'
API='http://127.0.0.1:8017'
MEDICATION_SKILL='2b37e769-dfcf-42e3-8e2c-32dddb510e1c'
BASE_VERSION='b4407a2e-1636-4a59-b1a9-a47032c681d7'


def obj(value):return json.loads(value) if isinstance(value,str) else value or {}


def private_dump(name,value):
    path=PRIVATE/name
    with path.open('w',opener=lambda p,f:os.open(p,f,0o600)) as out:
        json.dump(value,out,ensure_ascii=False,indent=2,default=str)


def request(path,payload=None,auth=None,timeout=120):
    headers={'Content-Type':'application/json'}
    if auth:headers['Authorization']='Bearer '+auth
    body=None if payload is None else json.dumps(payload,ensure_ascii=False).encode()
    return urllib.request.urlopen(urllib.request.Request(API+path,data=body,headers=headers),timeout=timeout)


def api(path,payload=None,auth=None):
    with request(path,payload,auth) as response:return json.load(response)['data']


def rows(query,args=()):
    from app.core.database import get_conn,fetch_all
    with get_conn() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        return fetch_all(conn,query,args)


def version(skill_id,version_id,auth):
    versions=api('/api/v1/skills/'+skill_id+'/versions',auth=auth)
    if isinstance(versions,dict):versions=versions.get('items',versions.get('versions',[]))
    return next(v for v in versions if (v.get('skill_version_id') or v.get('version_id'))==version_id)


def new_medication_version(base_version,auth):
    original=version(MEDICATION_SKILL,base_version,auth)
    if original.get('is_published'):raise RuntimeError('unpublished_base_required')
    from app.schemas.skills import CreateSkillVersionRequest
    payload={}
    for field in CreateSkillVersionRequest.model_fields:
        if field in original:payload[field]=original[field]
        elif field+'_json' in original:payload[field]=obj(original[field+'_json'])
    cfg=obj(payload.get('skill_config'))
    if 'packet_execution' in cfg:raise RuntimeError('base_must_not_already_declare_packet')
    payload['skill_config']={**cfg,'packet_execution':dict(mode='per_check_packet/v1',packet_spec_version=1)}
    payload['version_label']='PACK-PR2 测试资料 Claude 代确认'
    candidate={**original,**payload}
    # Existing DTO/owner validates all required PR1 fields. A source_quote or
    # input_scope gap stops here, before POST or any paid request.
    from app.services.per_check_packet_contract import validate_packet_declaration
    validate_packet_declaration(candidate)
    before=hashlib.sha256(json.dumps(original,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()
    private_dump('medication-draft-request.json',payload)
    reply=api('/api/v1/skills/'+MEDICATION_SKILL+'/versions',payload,auth)
    vid=reply['version_id'];created=version(MEDICATION_SKILL,vid,auth)
    if created.get('is_published'):raise RuntimeError('unexpected_published_version')
    current=version(MEDICATION_SKILL,base_version,auth)
    after=hashlib.sha256(json.dumps(current,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()
    if before!=after:raise RuntimeError('base_version_changed')
    # Content assertion: apart from the new strategy marker and version metadata,
    # the executable declaration has not acquired invented rules or field needs.
    cfg_after=obj(created.get('skill_config_json',created.get('skill_config')))
    if {k:v for k,v in cfg_after.items() if k!='packet_execution'}!=cfg:raise RuntimeError('draft_config_changed_beyond_packet_marker')
    private_dump('draft.json',dict(skill_id=MEDICATION_SKILL,base_version_id=base_version,draft_version_id=vid,is_published=False,base_unchanged=True))
    return vid


def capture(run_id):
    return dict(runs=rows('SELECT * FROM general_runs WHERE run_id=%s OR parent_run_id=%s',(run_id,run_id)),
        ledger=rows('SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY profile,item_index',(run_id,)),
        audits=rows('''SELECT audit_call_id,logical_call_id,retry_index,source_kind,source_id,run_id,task_name,model_name,
            request_hash,generation_params_json,status_code,elapsed_ms,prompt_tokens,completion_tokens,total_tokens,error_kind,created_at
            FROM llm_call_audit WHERE run_id=%s ORDER BY created_at''',(run_id,)))


def evaluate(label,skill_id,version_id,inputs,auth):
    if (PRIVATE/(label+'-request.json')).exists():raise RuntimeError('existing_submission_no_automatic_replay')
    private_dump(label+'-request.json',dict(skill_id=skill_id,version_id=version_id,inputs=inputs))
    started=time.monotonic()
    stream=request(f'/api/v1/skill-editor/{skill_id}/versions/{version_id}/preview-stream',dict(inputs=inputs),auth)
    run_id=stream.headers.get('X-Run-Id')
    if not run_id:raise RuntimeError('missing_run_id')
    private_dump(label+'-identity.json',dict(run_id=run_id))
    errors=[]
    def drain():
        try:
            with stream,(PRIVATE/(label+'.stream')).open('wb',opener=lambda p,f:os.open(p,f,0o600)) as out:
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
    with (PRIVATE/(label+'.xlsx')).open('wb',opener=lambda p,f:os.open(p,f,0o600)) as out:out.write(check_items_workbook_bytes(report))
    audits=evidence['audits'];unknown=sum(a['prompt_tokens'] is None for a in audits)
    objects=report['coverage_snapshot']['objects'];excluded={d['object_id'] for d in report.get('object_scope',{}).get('decisions',[]) if d['decision']=='out_of_scope'}
    summary=dict(status=parent['status'],wall_seconds=time.monotonic()-started,http_attempts=len(audits),
        logical_calls=len({a['logical_call_id'] for a in audits}),prompt_tokens=None if unknown else sum(a['prompt_tokens'] for a in audits),
        unknown_usage_attempts=unknown,child_runs=len(evidence['runs'])-1,expected_pairs=report['completion']['expected_pairs'],
        resolved_pairs=report['completion']['resolved_pairs'],model_submitted_pairs=report['completion']['model_submitted_pairs'],
        host_scope_pairs=report['completion'].get('host_scope_pairs',0),artifact_count=len(obj(parent['output_artifacts_json'])),seal_verified=True,stream_errors=errors)
    if label=='s4':
        reference=json.loads((HERE/'manual-reference.json').read_text())['s4']
        summary['object_reference_matches']=len(objects)==len(reference) and all(hashlib.sha256(o['object_id'].encode()).hexdigest()==ref['object_id_hash'] for o,ref in zip(objects,reference))
        summary['wrongly_excluded_object_nos']=[i+1 for i,(o,ref) in enumerate(zip(objects,reference)) if ref['reference']!='outside' and o['object_id'] in excluded]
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
    private_dump(label+'-summary.json',summary)
    return summary


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--table-skill-id',required=True);parser.add_argument('--table-version-id',required=True)
    parser.add_argument('--record-base-version',default=BASE_VERSION)
    args=parser.parse_args()
    # Permission check is first. No fallback to the repo or /tmp for PHI.
    PRIVATE.mkdir(mode=0o700,parents=True,exist_ok=True)
    probe=PRIVATE/'.write-check';probe.write_text('');probe.unlink()
    if (PRIVATE/'submission-started.json').exists():raise RuntimeError('existing_submission_no_automatic_replay')
    with socket.socket() as check:
        if check.connect_ex(('127.0.0.1',8017))==0:raise RuntimeError('temporary_port_in_use')
    runtime_schema='packpr2_eval_'+uuid.uuid4().hex[:12]
    capture_dir=HERE/'real-captures';capture_dir.mkdir(exist_ok=True)
    env=dict(os.environ,AGENT_RUNTIME_PG_SCHEMA=runtime_schema,AGENT_RUNTIME_ENABLED='false',
        SANDBOX_STAGED_DIR=str(PRIVATE/'staged'),EXTERNAL_ARTIFACT_ROOT=str(PRIVATE/'artifacts'),
        LLM_EVALUATION_CAPTURE_DIR=str(capture_dir),PYTHONPATH=str(ROOT/'backend')+':'+str(ROOT),PYTHONPYCACHEPREFIX='/tmp/packpr2-real-pycache')
    redis=urlsplit(env['REDIS_URL']);env['REDIS_URL']=urlunsplit(redis._replace(path='/13'))
    # Use a dedicated session DB without flushing/deleting any other Redis DB.
    log=(PRIVATE/'backend.log').open('wb',opener=lambda p,f:os.open(p,f,0o600))
    process=subprocess.Popen([sys.executable,str(HERE/'serve_isolated.py')],cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT)
    try:
        for _ in range(120):
            if process.poll() is not None:raise RuntimeError('isolated_backend_startup_failed')
            try:
                with urllib.request.urlopen(API+'/health',timeout=1):break
            except Exception:time.sleep(1)
        else:raise RuntimeError('isolated_backend_not_ready')
        login=api('/api/v1/auth/login',dict(username=os.environ['STUDIO_USER'],password=os.environ['STUDIO_PASS']))
        auth=login.get('token') or login.get('access_token')
        table=version(args.table_skill_id,args.table_version_id,auth)
        from app.services.per_check_packet_contract import packet_enabled,validate_packet_declaration
        if not packet_enabled(table):raise RuntimeError('approved_table_packet_version_required')
        validate_packet_declaration(table)
        if obj(table.get('output_schema_json',table.get('output_schema')))['result_contract']['object_collection']!='table_objects':raise RuntimeError('table_adapter_required')
        record_version=new_medication_version(args.record_base_version,auth)
        # Source record identity stays private. Read the same persisted s4 input
        # as the #862 baseline; do not select the newest record by patient name.
        baseline=Path.home()/'.yxdp2/record-scope2a-20261010'
        manifest=json.loads((baseline/'manifest.json').read_text())
        previous=json.loads((baseline/'s4-evidence.json').read_text())
        previous_run=next(r for r in previous['runs'] if r['run_id']==manifest['s4']['run_id'])
        encounter=obj(previous_run['inputs_json'])['general_input']['encounter']
        schema=obj(table.get('input_schema_json',table.get('input_schema')))
        fields=schema.get('fields',[])
        key=next(f['key'] for f in fields if f.get('type')=='text' and f.get('required'))
        private_dump('submission-started.json',dict(runtime_schema=runtime_schema,redis_db=13,temporary_port=8017,record_version_id=record_version))
        summaries={}
        summaries['table']=evaluate('table',args.table_skill_id,args.table_version_id,{key:'合成表格对象：设备 DEMO-01；状态：已登记。'},auth)
        summaries['s4']=evaluate('s4',MEDICATION_SKILL,record_version,dict(encounter=encounter,focus_scope='围手术期抗菌药物预防用药检查'),auth)
        (HERE/'real-summary.json').write_text(json.dumps(summaries,ensure_ascii=False,indent=2))
        print('real_acceptance_finished',flush=True)
    finally:
        process.terminate()
        try:process.wait(timeout=20)
        except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
        log.close()


if __name__=='__main__':
    try:main()
    except Exception as exc:
        # Never echo provider bodies, credential-bearing errors or record text.
        print('real_runner_stopped:'+type(exc).__name__,flush=True)
        raise SystemExit(1)
