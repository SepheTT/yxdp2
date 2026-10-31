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
        listeners=[]
        if name=='backend':
            found=subprocess.check_output(['lsof','-t','-nP','-iTCP:8000','-sTCP:LISTEN'],text=True).split()
            for found_pid in sorted(set(map(int,found))):
                details=subprocess.check_output(['lsof','-R','-a','-p',str(found_pid),'-d','cwd','-FpcRn'],text=True)
                fields=details.splitlines()
                listeners.append(dict(pid=found_pid,ppid=int(next(x[1:] for x in fields if x.startswith('R'))),
                    cwd=next(x[1:] for x in fields if x.startswith('n'))))
            assert listeners and all(x['cwd']==str(active) for x in listeners)
            # Uvicorn reload parent and its serving child can share one socket.
            assert len(listeners)==1 or all(x['pid']==pid_file or x['ppid']==pid_file for x in listeners)
            pid=pid_file if any(x['pid']==pid_file for x in listeners) else listeners[0]['pid']
        proc=subprocess.run(['lsof','-a','-p',str(pid),'-d','cwd','-Fn'],text=True,capture_output=True)
        cwd=next((line[1:] for line in proc.stdout.splitlines() if line.startswith('n')),None)
        expected=active/'agent-runtime' if name=='agent-runtime' else active
        items.append(dict(service=name,pid=pid,pid_file=pid_file,pid_file_stale=pid!=pid_file,cwd=cwd,cwd_matches=cwd==str(expected)))
        if listeners:items[-1]['listeners']=listeners
    return items

def main():
    before=json.loads((r.OUT/'snapshot-before.json').read_text())
    assert r.snapshot('snapshot-after.json')==before
    r.dataset()
    after=processes();r.dump('processes-after.json',after)
    assert all(x['cwd_matches'] for x in after)
    prior=json.loads((r.OUT/'processes-before.json').read_text())
    assert all(x['pid']==next(y.get('listener_pid',y['pid']) for y in prior if y['service']==x['service']) for x in after)
    assert next(x for x in after if x['service']=='backend')['listeners']==next(x for x in prior if x['service']=='backend')['listeners']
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
        baseline=json.loads((r.OUT.with_name('record-real-acceptance-2026-10-30.evidence')/'replay-inputs.json').read_text())
        identity=lambda x:(x['prior_run_id'],x['skill_id'],x['skill_version_id'],x['general_input_hash'])
        assert sorted(map(identity,replays))==sorted(map(identity,baseline))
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
    protected=json.loads((r.OUT/'protected-before.json').read_text())
    protected_matches={p:hashlib.sha256((r.ROOT/p).read_bytes()).hexdigest()==v for p,v in protected.items()}
    assert all(protected_matches.values())
    assert subprocess.check_output(['git','diff','--name-only','HEAD','--','backend','frontend','agent-runtime'],cwd=r.ROOT,text=True)==''
    status,_=r.api('/health');assert status==200
    r.dump('health-after.json',dict(http=status))
    r.dump('verification.json',dict(snapshot_equal=True,dataset_equal=True,asset_metadata_equal=True,process_identity_equal=True,replay_input_hashes_equal_1030=True,
        dependency_files=len(before['dependencies']),dependency_bytes_match=before['service_dependency_bytes_match'],
        protected_files_unchanged=protected_matches,production_tracked_diff_empty=True,
        supplemental_runtime_files=len(core),supplemental_bytes_equal=True,db_transaction_read_only=readonly,
        backend_pid_file_stale=next(x for x in after if x['service']=='backend')['pid_file_stale'],actual_listener_verified=True,stale_bindings=r.BINDINGS,
        stale_check_skipped_sensitive_files=True,stale_check_settings_not_live=True,
        stale_check_note='stale_acceptance.py used YXDP2_TEST_MODE=1 plus synthetic non-auth secret and fail-closed sensitive-file helper patches; live catalog separately obtained from local API',
        ps_unavailable='sandbox operation not permitted; process identity from lsof and user restart assertion',
        priority_goal_document='tasks/skill-framework-v2/goal-2026-10-16.md exists and was read'))
    print('provenance and snapshots verified')
if __name__=='__main__':main()
