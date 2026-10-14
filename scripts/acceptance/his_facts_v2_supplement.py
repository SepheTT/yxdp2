"""Serial existing-version acceptance, real spawn/direct dispatch, aggregate output only.

No record import, worker or browser. This script never reads configuration files.
HIS_SUPPLEMENT_LIVE=1 lets the backend load its normal configuration; default
mode keeps the configuration-file guard. --self-check never calls a model.
The existing model runtime is used as-is; missing credentials are a measured blocker.
"""
import asyncio
import builtins
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import sys
import time
from unittest.mock import patch

LIVE=os.environ.get('HIS_SUPPLEMENT_LIVE')=='1'
# Spawn imports this file before the task target. Default remains restricted.
if not LIVE:
    for key in list(os.environ):
        if key.startswith('PG') or key in {'DATABASE_URL','TEST_DATABASE_URL'}:os.environ.pop(key,None)
    builtins._yxdp2_test_mode=True
_real_open=builtins.open
_real_io_open=io.open

def guarded(opener):
    def read(path,*args,**kwargs):
        if isinstance(path,(str,os.PathLike)):
            p=Path(path)
            if p.name=='.env' or p.name.startswith('.env.') or 'secrets' in p.parts:
                raise PermissionError('FORBIDDEN_CONFIGURATION_FILE')
        return opener(path,*args,**kwargs)
    return read

if not LIVE:
    builtins.open=guarded(_real_open)
    io.open=guarded(_real_io_open)
logging.disable(logging.CRITICAL)
sys.path.insert(0,str(Path(__file__).resolve().parent))
try:
    if LIVE and (getattr(builtins,'_yxdp2_test_mode',False) or os.environ.get('YXDP2_TEST_MODE')):
        raise RuntimeError('LIVE_TEST_MODE_REJECTED')
    saved_runtime_flags={k:os.environ.get(k) for k in ('LLM_MOCK_MODE','LLM_ENABLED')}
    import his_facts_v2_upgrade as first
    for key,value in saved_runtime_flags.items():
        if value is None:os.environ.pop(key,None)
        else:os.environ[key]=value
    from app.core import config
    from app.core.config import get_settings
    get_settings.cache_clear()
    from app.services import patient_record_his_supplement as supplement
    from app.services import patient_record_facts_storage as store, patient_record_job_process as jobs
    from app.services.patient_record_models import MODEL, FACT_GROUPS
    from app.core.forbidden_models import assert_model_allowed

except Exception as exc:
    print(json.dumps({'verdict':'BLOCKED','error_type':type(exc).__name__}))
    sys.exit(1)

OUTPUT=Path('tasks/platform-capability/his-facts-v2-supplement.live.evidence.json' if LIVE else
            'tasks/platform-capability/his-facts-v2-supplement.evidence.json')
CHILD_METRICS=Path('/private/tmp/his-facts-v2-supplement-child.json')
CASES=[('H2000','7e68b798-26d6-4bb7-a74d-20d61f598da9'),
       ('C00061','0407486c-adc5-44be-8690-04e2b2171341'),
       ('C00011','d4ef0dc2-3fd9-4d67-a348-3f7a2311a16a')]
_real_step=store.process_step
_real_prepare=store.prepare_facts


def measured_prepare(vid):
    started=time.monotonic()
    try:
        _real_prepare(vid)
        result={'status':'complete'}
    except Exception as exc:
        result={'status':'failed','error_type':type(exc).__name__}
    result['seconds']=round(time.monotonic()-started,6)
    CHILD_METRICS.write_text(json.dumps(result))


def measured_step(gid):
    started=time.monotonic()
    try:
        _real_step(gid)
        with first.local_connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            row=conn.execute('SELECT status,state_json FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
        state=json.loads(row['state_json'])
        result={'status':row['status'],'state':{k:state.get(k) for k in
            ('decision','failure_type','model_call_attempts','model_calls','reserved_transport_attempts',
             'seconds_used','failure_class','failure_code','retry_attempts','retry_exhausted','next_retry_at')}}
    except Exception as exc:
        # A multiprocessing target must not leak a traceback or exception body.
        result={'status':'failed','error_type':type(exc).__name__}
    result['seconds']=round(time.monotonic()-started,6)
    CHILD_METRICS.write_text(json.dumps(result))


def inspect_case(version_id,gid=None):
    first.VERSION=version_id
    with first.local_connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        v=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(version_id,)).fetchone()
    if v['encounter_id']:return first.inspect(gid,validate=True)
    # Existing C imports have no encounter binding; don't invent one for a medication scope.
    result=first.inspect(gid,validate=False)
    with first.local_connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        g=conn.execute('SELECT snapshot_json,input_hash FROM encounter_fact_generations WHERE generation_id=%s',(result['generation_id'],)).fetchone()
        frozen=json.loads(g['snapshot_json'])
        _,digest,_=store.manifest(conn,v,pinned=frozen)
        assert digest==g['input_hash']
        units={u['unit_id']:u for u in frozen['units']};details={d['id']:d for d in frozen['details']}
        rows=conn.execute('SELECT payload_json FROM encounter_fact_sources WHERE generation_id=%s',(result['generation_id'],)).fetchall()
        bindings=0
        for row in rows:
            source=json.loads(row['payload_json']);loc=source['locator'];u=units[source['unit_id']]
            assert loc['version_id']==version_id and source['parse_run_id']==v['parse_run_id']
            assert loc['detail_id']==u['source']['locator']['detail_id']
            assert source['document_id']==u['source']['locator']['record_document_id']
            body=details[loc['detail_id']]['data_content']
            for refs in source.get('field_sources',{}).values():
                for ref in refs if isinstance(refs,list) else [refs]:
                    bound=ref.get('locator',ref)
                    assert body[bound['detail_start']:bound['detail_end']]==ref['excerpt'];bindings+=1
        result.update(pinned_medication_facts=None,medication_scope='not_applicable_unconfirmed_import',
                      provenance={'sources':len(rows),'field_bindings':bindings,'validated':True,
                                  'immutable_original_units_manifest_directory_verified':True})
    return result


def audit_count(conn,version_id):
    return conn.execute("SELECT count(*) n FROM llm_call_audit WHERE source_kind='patient_record' AND source_id=%s AND task_name IN (%s,%s,%s)",
                        (version_id,*[t for t,_ in FACT_GROUPS])).fetchone()['n']


def legacy_baseline(conn,version_id):
    row=conn.execute("SELECT generation_id FROM encounter_fact_generations WHERE version_id=%s AND status IN ('published','superseded') AND COALESCE(coverage_json::jsonb->>'mapping_version','')<>%s AND snapshot_json::jsonb->>'mapping_version'=%s ORDER BY created_at DESC LIMIT 1",
                     (version_id,'mda-structured-facts/v2','mda-medication-treatment/v1')).fetchone()
    if not row:return {'available':False,'reason':'no_persisted_v1_generation'}
    gid=row['generation_id']
    dimensions={r['dimension']:r['n'] for r in conn.execute('SELECT dimension,count(*) n FROM encounter_facts WHERE generation_id=%s GROUP BY dimension',(gid,))}
    narrative={r['dimension']:r['n'] for r in conn.execute("SELECT f.dimension,count(*) n FROM encounter_facts f WHERE generation_id=%s AND EXISTS(SELECT 1 FROM encounter_fact_sources s WHERE s.generation_id=f.generation_id AND s.occurrence_id=f.occurrence_id AND s.payload_json::jsonb->>'source_role'='narrative_mention') GROUP BY f.dimension",(gid,))}
    return {'available':True,'generation_id':gid,'dimensions':dimensions,'narrative_dimensions':narrative}


async def main():
    previous=None
    if OUTPUT.exists():
        previous=json.loads(OUTPUT.read_text())
        if len(previous.get('cases',[]))==3:
            print(json.dumps({'verdict':previous['verdict'],'already_measured':True,'no_repeat':True}));return
    assert_model_allowed(MODEL,where='his_supplement_acceptance')
    settings=get_settings()
    if settings.llm_mock_mode:raise RuntimeError('MODEL_MOCK_REJECTED')
    with first.local_connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        routes=conn.execute("SELECT r.task_name,m.model_name,m.status model_status,p.status provider_status,(lower(p.api_base) LIKE '%%minimax%%') banned_endpoint FROM llm_task_routing r JOIN llm_model_registry m ON m.model_id=r.model_id JOIN llm_provider p ON p.provider_id=m.provider_id WHERE r.task_name IN (%s,%s,%s)",tuple(t for t,_ in FACT_GROUPS)).fetchall()
    if len(routes)!=3 or any(r['model_name']!=MODEL or r['banned_endpoint'] or r['model_status']!='enabled' or r['provider_status']!='enabled' for r in routes):raise RuntimeError('MODEL_ROUTE_NOT_ALLOWED')
    result=previous or {'verdict':'BLOCKED','model_name':MODEL,'routes_verified':routes,'cases':[],
            'measurement':'existing_versions_real_dispatch_and_spawn_serial_no_main_stack_queue',
            'limits':{'max_transport_attempts_per_version':supplement.MAX_CALLS,'soft_seconds':supplement.MAX_SECONDS,'child_hard_seconds':store.JOB_SECONDS,
                      'max_execution_attempts':supplement.MAX_ATTEMPTS,'retry_base_seconds':supplement.RETRY_SECONDS},
            'mode':'live' if LIVE else 'restricted'}
    for label,vid in CASES:
        if any(c['version_id']==vid for c in result['cases']):continue
        before=inspect_case(vid)
        with first.local_connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            baseline=legacy_baseline(conn,vid);audit_before=audit_count(conn,vid)
            existing=conn.execute("SELECT generation_id FROM encounter_fact_generations WHERE version_id=%s AND structure_id=(SELECT structure_id FROM encounter_fact_generations WHERE generation_id=%s) AND state_json::jsonb->>'supplement_revision'=%s",(vid,before['generation_id'],supplement.REVISION)).fetchone()
        if existing and not LIVE:raise RuntimeError('SUPPLEMENT_ALREADY_EXISTS_DO_NOT_REPEAT')
        queue=first.CaptureQueue();ctx={'redis':queue};await jobs.initialise_dispatch(ctx)
        started=time.monotonic()
        for _ in range(3):await store.dispatch(ctx)
        dispatch_seconds=round(time.monotonic()-started,6)
        assert any(fn=='run_schedule_facts' and key==vid for fn,key,_ in queue.jobs)
        started=time.monotonic()
        with patch.object(store,'prepare_facts',measured_prepare):await store.run_schedule_facts({},vid)
        if json.loads(CHILD_METRICS.read_text())['status']!='complete':raise RuntimeError('PREPARATION_FAILED')
        with first.local_connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            g=conn.execute("SELECT generation_id,snapshot_json FROM encounter_fact_generations WHERE version_id=%s AND state_json::jsonb->>'supplement_revision'=%s",(vid,supplement.REVISION)).fetchone()
        assert g
        descriptor=json.loads(g['snapshot_json'])['narrative_supplement']
        if existing:assert existing['generation_id']==g['generation_id']
        with first.local_connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            state_before=json.loads(conn.execute('SELECT state_json FROM encounter_fact_generations WHERE generation_id=%s',(g['generation_id'],)).fetchone()['state_json'])
        with patch.object(store,'process_step',measured_step):await store.run_facts({},g['generation_id'])
        elapsed=round(time.monotonic()-started,6)
        child=json.loads(CHILD_METRICS.read_text())
        if 'error_type' in child:raise RuntimeError('CHILD_MEASUREMENT_FAILED')
        after=inspect_case(vid);old_after=inspect_case(vid,before['generation_id'])
        for k in ('fingerprint','snapshot_sha256','dimensions','pinned_medication_facts','consumers','source_metadata_sha256','version_revision'):
            assert before[k]==old_after[k]
        with first.local_connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            audit_after=audit_count(conn,vid)
            generation_count=conn.execute("SELECT count(*) n FROM encounter_fact_generations WHERE version_id=%s AND state_json::jsonb->>'supplement_revision'=%s",(vid,supplement.REVISION)).fetchone()['n']
        assert vid not in {r['version_id'] for r in store.pending_narrative_versions()}
        record={'case_label':label,'version_id':vid,'base_generation_id':before['generation_id'],
                'supplement_generation_id':g['generation_id'],'before':before,'after':after,
                'legacy':baseline,'requested_dimensions':descriptor['dimensions'],
                'dispatch_seconds':dispatch_seconds,'wall_seconds':elapsed,'child':child,
                'actual_provider_audit_attempts':audit_after-audit_before,'deduplicated':generation_count==1,
                'model_entry_attempts_this_execution':child['state']['model_call_attempts']-state_before.get('model_call_attempts',0),
                'legacy_dimension_delta':{d:after['dimensions'].get(d,0)-baseline['dimensions'].get(d,0)
                    for d in first.store.DIMENSIONS} if baseline['available'] else None,
                'existing_receipt_reused':bool(existing),
                'frozen_base_and_consumer_hashes_unchanged':True,'published_new_generation':after['generation_id']==g['generation_id']}
        record['verdict']='READY' if record['published_new_generation'] and child['state']['decision']=='complete' else 'BLOCKED'
        result['cases'].append(record)
        OUTPUT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps({k:record[k] for k in ('case_label','verdict','dispatch_seconds','wall_seconds','actual_provider_audit_attempts','child')}))
    result['verdict']='READY' if all(c['verdict']=='READY' for c in result['cases']) else 'BLOCKED'
    OUTPUT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'verdict':result['verdict']}))


def self_check():
    if LIVE:raise RuntimeError('SELF_CHECK_REQUIRES_DEFAULT_MODE')
    receipts=[]
    with first.local_connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        predicate,params=supplement.retry_filter()
        for label,vid in CASES:
            row=conn.execute("SELECT n.status,n.attempts,n.error_code,n.state_json,("+predicate+") retry_due FROM encounter_fact_generations n WHERE version_id=%s AND state_json::jsonb->>'supplement_revision'=%s",(*params,vid,supplement.REVISION)).fetchone()
            assert row
            state=json.loads(row['state_json'])
            if row['status']=='published':
                # After external live acceptance the old failed-receipt
                # precondition no longer holds. Never rerun or rewrite it.
                assert state.get('decision') in ('complete','partial') and not row['retry_due']
                kind=None
            else:
                kind=state.get('failure_class') or supplement.failure_class(code=row['error_code'],failure_type=state.get('failure_type'))
                assert kind=='environment' and row['retry_due']
            receipts.append({'case_label':label,'status':row['status'],'failure_class':kind,'attempts':row['attempts'],
                             'retry_due':row['retry_due'],'receipt_unchanged':True})
    # Real isolated PG fixture and safe missing-configuration exception, no model
    # transport or writes to the three actual records. Old evidence stays intact.
    from tests.unit.test_his_narrative_supplement_pg import SupplementTests
    from app.llm.key_manager import EncryptionKeyMissing
    case=SupplementTests('test_runtime_configuration_failure_stops_after_one_attempt')
    case.setUpClass()
    try:
        case.setUp()
        try:
            version,base=case.create_base();gid=case.prepare(version)
            with patch.object(store,'call_model',side_effect=EncryptionKeyMissing('configuration unavailable')) as model:
                store.process_step(gid)
            row=case.generation(gid);state=json.loads(row['state_json'])
            assert row['status']=='failed' and state['failure_class']=='environment'
            assert model.call_count==1 and state['model_calls']==0
            assert not case.selected(version)  # Backoff applies immediately.
            case.due(gid);assert case.selected(version)
            assert case.prepare(version)==gid
            assert case.generation(gid)['status']=='pending'
            check={'failure_class':state['failure_class'],'actual_model_calls':0,
                   'backoff_enforced':True,'retryable_after_backoff':True,'same_receipt':True}
        finally:case.doCleanups()
    finally:case.tearDownClass()
    def synthetic_child_error(*args):raise RuntimeError('DO_NOT_EMIT_EXCEPTION_BODY')
    with patch.dict(globals(),{'_real_prepare':synthetic_child_error,'_real_step':synthetic_child_error}):
        for target in (measured_prepare,measured_step):
            target('synthetic')
            measured=json.loads(CHILD_METRICS.read_text())
            assert measured['error_type']=='RuntimeError'
            assert 'DO_NOT_EMIT_EXCEPTION_BODY' not in CHILD_METRICS.read_text()
    check['child_errors_sanitized']=True
    print(json.dumps({'self_check':'PASS','mode':'restricted','synthetic_missing_configuration':check,
                      'existing_receipts_read_only':receipts}))


if __name__=='__main__':
    try:
        if '--self-check' in sys.argv:self_check()
        else:asyncio.run(main())
    except Exception as exc:
        import traceback
        print(json.dumps({'verdict':'BLOCKED','error_type':type(exc).__name__,
            'frames':[{'file':Path(f.filename).name,'line':f.lineno} for f in traceback.extract_tb(exc.__traceback__)]}))
        sys.exit(1)
