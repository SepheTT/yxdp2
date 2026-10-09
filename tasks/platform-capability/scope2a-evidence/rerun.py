"""8015 preview-stream acceptance; raw evidence stays exclusively in ~/.yxdp2.

Adapted from record-rerun-20261010b/rerun.py. This script does not start a
backend, create another version, publish or retry a submitted run. Its manual
gate must be completed against current frozen originals before paid execution.
"""
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
import time
import urllib.request
import psycopg
from psycopg.rows import dict_row

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE.parents[2]/'backend'),str(HERE.parents[2])]
PRIVATE=Path.home()/'.yxdp2/record-scope2a-20261010'
API='http://127.0.0.1:8015'

def asdict(value):
    return json.loads(value) if isinstance(value,str) else value or {}

def dump(name,value):
    path=PRIVATE/name
    with path.open('w',opener=lambda p,f:os.open(p,f,0o600)) as out:
        json.dump(value,out,ensure_ascii=False,indent=2,default=str)
    path.chmod(0o600)

def fetch(query,args=()):
    with psycopg.connect(dbname='pharmacy_review',user='postgres',
            options='-c default_transaction_read_only=on -c statement_timeout=15000',row_factory=dict_row) as conn:
        return conn.execute(query,args).fetchall()

def request(path,payload=None,auth=None):
    headers={'Content-Type':'application/json'}
    if auth:headers['Authorization']='Bearer '+auth
    body=None if payload is None else json.dumps(payload).encode()
    return urllib.request.urlopen(urllib.request.Request(API+path,data=body,headers=headers),timeout=120)

def capture(parent):
    runs=fetch('''WITH RECURSIVE tree AS (SELECT run_id FROM general_runs WHERE run_id=%s
        UNION ALL SELECT g.run_id FROM general_runs g JOIN tree t ON g.parent_run_id=t.run_id)
        SELECT g.* FROM general_runs g JOIN tree t ON g.run_id=t.run_id ORDER BY created_at''',(parent,))
    ids=[r['run_id'] for r in runs]
    return dict(runs=runs,audits=fetch('''SELECT audit_call_id,logical_call_id,retry_index,source_kind,source_id,run_id,
            task_name,model_name,request_hash,generation_params_json,status_code,elapsed_ms,prompt_tokens,completion_tokens,
            total_tokens,error_kind,created_at FROM llm_call_audit WHERE run_id=ANY(%s) ORDER BY created_at''',(ids,)),
        ledger=fetch('SELECT * FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY profile,item_index',(parent,)),
        bindings=fetch('SELECT * FROM encounter_run_bindings WHERE run_id=ANY(%s)',(ids,)))

def main():
    # Permission is checked before authentication, any DB write or model request.
    PRIVATE.mkdir(mode=0o700,parents=True,exist_ok=True)
    probe=PRIVATE/'.write-check';probe.write_text('');probe.unlink()
    if (PRIVATE/'manifest.json').exists() or any((PRIVATE/(s+'-request.json')).exists() for s in ('s1','s4')):
        raise RuntimeError('existing_submission_no_automatic_replay')
    reference=json.loads((HERE/'manual-reference.json').read_text())
    if reference['status']!='current-frozen-originals-verified':
        raise RuntimeError('current_manual_freeze_reference_required')
    draft=json.loads((HERE/'draft.json').read_text())
    baseline=json.loads((Path.home()/'.yxdp2/record-rerun-20261010/manifest.json').read_text())
    samples={}
    for sample in ('s1','s4'):
        original=next(r for r in json.loads((Path.home()/f'.yxdp2/record-rerun-20261010/{sample}-evidence.json').read_text())['runs']
            if r['run_id']==baseline[sample]['run_id'])
        samples[sample]=asdict(original['inputs_json'])['general_input']['encounter']
    with request('/api/v1/auth/login',dict(username=os.environ['STUDIO_USER'],password=os.environ['STUDIO_PASS'])) as r:
        auth=json.load(r)['data']['token']
    manifest={};summary={}
    for sample,encounter in samples.items():
        payload=dict(inputs=dict(encounter=encounter,focus_scope='围手术期抗菌药物预防用药检查'))
        dump(sample+'-request.json',payload)
        started=time.monotonic()
        stream=request(f"/api/v1/skill-editor/{draft['skill_id']}/versions/{draft['draft_version_id']}/preview-stream",payload,auth)
        parent=stream.headers.get('X-Run-Id')
        if not parent:raise RuntimeError('missing_run_id')
        manifest[sample]=dict(run_id=parent);dump('manifest.json',manifest)
        failures=[]
        def drain():
            try:
                with stream,(PRIVATE/(sample+'.stream')).open('wb',opener=lambda p,f:os.open(p,f,0o600)) as out:
                    while True:
                        block=stream.read(4096)
                        if not block:break
                        out.write(block);out.flush()
            except Exception as exc:failures.append(type(exc).__name__)
        reader=threading.Thread(target=drain,daemon=True);reader.start()
        while True:
            evidence=capture(parent)
            record=next(r for r in evidence['runs'] if r['run_id']==parent)
            if record['status'] not in ('running','queued') and all(r['status'] not in ('running','queued') for r in evidence['runs']):break
            time.sleep(1)
        dump(sample+'-evidence.json',evidence)
        with request('/api/v1/skill-editor/previews/'+parent,auth=auth) as r:dump(sample+'-api-result.json',json.load(r))
        report=asdict(record['output_object_json'])
        # Same XLSX owner as production exports; include save/export in wall time.
        from app.services.check_items_contract import validate_saved
        from app.services.table_review_export_service import check_items_workbook_bytes
        validate_saved(report)
        with (PRIVATE/(sample+'.xlsx')).open('wb',opener=lambda p,f:os.open(p,f,0o600)) as out:
            out.write(check_items_workbook_bytes(report))
        wall=time.monotonic()-started
        objects=report['coverage_snapshot']['objects']
        refs=reference[sample]
        if len(objects)!=len(refs) or any(hashlib.sha256(o['object_id'].encode()).hexdigest()!=ref['object_id_hash'] for o,ref in zip(objects,refs)):
            raise RuntimeError('current_frozen_objects_differ_reference_acceptance_failed')
        scope=report.get('object_scope',{})
        excluded={d['object_id'] for d in scope.get('decisions',[]) if d['decision']=='out_of_scope'}
        wrongly_excluded=[i+1 for i,(o,ref) in enumerate(zip(objects,refs)) if ref['reference']!='outside' and o['object_id'] in excluded]
        audits=evidence['audits'];unknown=sum(a.get('prompt_tokens') is None for a in audits)
        summary[sample]=dict(status=record['status'],wall_seconds=wall,http_attempts=len(audits),
            prompt_tokens=None if unknown else sum(a['prompt_tokens'] for a in audits),unknown_usage_attempts=unknown,
            children=len(evidence['runs'])-1,completion=report['completion'],scope_call_usage=scope.get('call_usage'),
            excluded_object_nos=[i+1 for i,o in enumerate(objects) if o['object_id'] in excluded],
            wrongly_excluded_object_nos=wrongly_excluded,reference_passed=not wrongly_excluded,stream_errors=failures)
        manifest[sample]['wall_seconds']=wall;dump('manifest.json',manifest)
        # Public summary contains labels and ordinals only, no patient/source text.
        (HERE/'real-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
        print('finished',sample,'status',record['status'],'calls',len(audits),'wall_seconds',round(wall,2),'reference_passed',not wrongly_excluded,flush=True)

if __name__=='__main__':
    try:main()
    except Exception as exc:
        print('scope2a_runner_stopped',type(exc).__name__)
        raise SystemExit(1)
