"""Finalize narrow provenance and safety counts; never reads configuration or credentials."""
import hashlib
import json
import subprocess
from pathlib import Path
import reproof as r

def processes():
    active=Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
    names=['backend','review-worker','kb-worker','external-worker','document-distillation-worker','patient-record-worker','patient-record-facts-worker','sandbox-build-worker','scheduled-worker','scheduler-main','agent-runtime']
    items=[]
    for name in names:
        pid_file=int((active/'storage/dev-processes'/f'{name}.pid').read_text().strip())
        pid=pid_file
        if name=='backend':
            found=subprocess.check_output(['lsof','-t','-nP','-iTCP:8000','-sTCP:LISTEN'],text=True).split()
            assert len(set(found))==1
            pid=int(found[0])
        proc=subprocess.run(['lsof','-a','-p',str(pid),'-d','cwd','-Fn'],text=True,capture_output=True)
        cwd=next((line[1:] for line in proc.stdout.splitlines() if line.startswith('n')),None)
        expected=active/'agent-runtime' if name=='agent-runtime' else active
        items.append(dict(service=name,pid=pid,pid_file=pid_file,pid_file_stale=pid!=pid_file,cwd=cwd,cwd_matches=cwd==str(expected)))
    return items

def main():
    before=json.loads((r.OUT/'snapshot-before.json').read_text())
    assert r.snapshot('snapshot-after.json')==before
    r.dataset()
    after=processes();r.dump('processes-after.json',after)
    assert all(x['cwd_matches'] for x in after)
    prior=json.loads((r.OUT/'processes-before.json').read_text())
    assert all(x['pid']==next(y.get('listener_pid',y['pid']) for y in prior if y['service']==x['service']) for x in after)
    core=json.loads((r.OUT/'runtime-code-before.json').read_text())
    active=Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
    for path,digest in core.items():
        local=(r.ROOT/'backend/app/services'/path).read_bytes()
        assert hashlib.sha256(local).hexdigest()==digest
        assert local==(active/'backend/app/services'/path).read_bytes()
    r.dump('runtime-code-after.json',core)
    inventory=json.loads((r.OUT/'inventory.json').read_text())
    with r.db() as c:
        # The 10-24 replay identity is checked in memory and saved as booleans/hashes only.
        replays=json.loads((r.OUT/'replay-inputs.json').read_text())
        for item in replays:
            matches=[x for x in inventory if x.get('skill_id')==item['skill_id'] and x.get('skill_version_id')==item['skill_version_id'] and x.get('run_id')]
            hashes=[]
            for run in matches:
                inputs=r.obj(c.execute('SELECT inputs_json FROM general_runs WHERE run_id=%s',(run['run_id'],)).fetchone()['inputs_json'])
                digest=hashlib.sha256(json.dumps(inputs['general_input'],sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()
                if digest==item['general_input_hash']:hashes.append(run['run_id'])
            item['matching_new_run_ids']=hashes
            assert hashes
        r.dump('replay-inputs.json',replays)
        assets=json.loads((r.OUT/'assets-before.json').read_text())
        ids=sorted({x['skill_id'] for x in assets})
        rows=c.execute('SELECT s.skill_id,s.status,s.archived_at,v.skill_version_id,v.is_published,v.runtime_mode,v.execution_protocol FROM skills s JOIN skill_versions v USING(skill_id) WHERE s.skill_id=any(%s) ORDER BY s.skill_id,v.created_at',(ids,)).fetchall()
        normalized=json.loads(json.dumps(rows,default=str));assert normalized==assets
        r.dump('assets-after.json',normalized)
        readonly=c.execute('SHOW transaction_read_only').fetchone()['transaction_read_only']
    r.dump('verification.json',dict(snapshot_equal=True,dataset_equal=True,asset_metadata_equal=True,process_identity_equal=True,
        dependency_files=len(before['dependencies']),dependency_bytes_match=before['service_dependency_bytes_match'],
        supplemental_runtime_files=len(core),supplemental_bytes_equal=True,db_transaction_read_only=readonly,
        backend_pid_file_stale=True,actual_listener_verified=True,stale_bindings=r.BINDINGS,
        stale_check_skipped_sensitive_files=True,stale_check_settings_not_live=True,
        stale_check_note='stale_acceptance.py used YXDP2_TEST_MODE=1 plus synthetic non-auth secret and fail-closed sensitive-file helper patches; live catalog separately obtained from local API',
        ps_unavailable='sandbox operation not permitted; process identity from lsof and user restart assertion',
        priority_goal_document='tasks/skill-framework-v2/goal-2026-10-16.md missing; current AGENTS and developer guide read'))
    print('provenance and snapshots verified')
if __name__=='__main__':main()
