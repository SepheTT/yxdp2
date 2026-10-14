"""One authorized existing HIS rebuild, through real bounded child functions.

Uses local Unix peer authentication. Never loads environment/secret files,
imports a record, starts a worker, or sends jobs to the running Redis queues.
Only aggregate facts/provenance metrics are emitted. Run from this worktree.
"""
import asyncio
import builtins
import contextlib
import hashlib
import json
import logging
import os
from pathlib import Path
import resource
import sys
import time
from unittest.mock import patch

if __name__=='__main__':
    task_path=os.environ.get('PATH','/usr/bin:/bin')
    os.environ.clear();os.environ['PATH']=task_path
if os.environ.get('HIS_SUPPLEMENT_LIVE')!='1':
    os.environ['LLM_MOCK_MODE']='true'
    builtins._yxdp2_test_mode=True  # Config skips environment files in parent/child.
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'backend'))
logging.disable(logging.CRITICAL)
import psycopg
from psycopg.rows import dict_row
from app.core import config, database
if os.environ.get('HIS_SUPPLEMENT_LIVE')!='1':
    config._auto_jwt_secret=lambda:'offline-verification-only'


@contextlib.contextmanager
def local_connection():
    if os.environ.get('HIS_SUPPLEMENT_LIVE')=='1':
        with database.get_conn() as conn:yield conn
    else:
        with psycopg.connect(dbname='pharmacy_review',user='postgres',row_factory=dict_row) as conn:
            yield conn


if os.environ.get('HIS_SUPPLEMENT_LIVE')!='1':database.get_conn=local_connection
from app.services import patient_record_facts_storage as store, patient_record_job_process as jobs
from app.services.patient_record_his_mapping import MAPPING_VERSION
from app.services.patient_record_medication_service import load_medication_snapshot
from app.services.patient_record_medication_contract import MedicationScope

VERSION='7e68b798-26d6-4bb7-a74d-20d61f598da9'
OLD_GENERATION='219c9ae39fb540b399cb9c3af9016bb9'
OUTPUT=Path('tasks/platform-capability/his-facts-v2-upgrade.evidence.json')
CHILD_METRICS=Path('/private/tmp/his-facts-v2-upgrade-child.json')
original_step=store.process_step


def peak(who=resource.RUSAGE_SELF):
    value=resource.getrusage(who).ru_maxrss
    return round(value/(1024*1024 if sys.platform=='darwin' else 1024),3)


def measured_step(gid):
    started=time.monotonic()
    with patch.object(store,'call_model',side_effect=AssertionError('LLM_FORBIDDEN')):
        original_step(gid)
    CHILD_METRICS.write_text(json.dumps(dict(seconds=round(time.monotonic()-started,6),peak_rss_mib=peak())))


def decode(raw):
    return json.loads(raw) if isinstance(raw,str) else raw


def consumers(conn):
    bindings=conn.execute('SELECT run_id,context_json FROM encounter_run_bindings WHERE version_id=%s ORDER BY run_id',(VERSION,)).fetchall()
    qas=conn.execute("SELECT qa_run_id,context_json FROM patient_record_qa_runs WHERE context_json::jsonb->>'version_id'=%s ORDER BY qa_run_id",(VERSION,)).fetchall()
    chats=conn.execute('SELECT binding_id,session_id,revision FROM chat_patient_record_bindings WHERE version_id=%s ORDER BY binding_id',(VERSION,)).fetchall()
    values=[bindings,qas,chats]
    return dict(run_bindings=len(bindings),qa_contexts=len(qas),chat_bindings=len(chats),sha256=hashlib.sha256(json.dumps(values,sort_keys=True,default=str).encode()).hexdigest())


def inspect(gid=None,validate=False):
    with local_connection() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute('SET LOCAL default_transaction_read_only=on')
        v=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(VERSION,)).fetchone()
        gid=gid or v['current_fact_generation_id']
        g=conn.execute('SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,)).fetchone()
        counts={r['dimension']:r['n'] for r in conn.execute('SELECT dimension,count(*) n FROM encounter_facts WHERE generation_id=%s GROUP BY dimension',(gid,))}
        named=conn.execute("SELECT count(*) FILTER(WHERE dimension='basic_info' AND payload_json::jsonb->'fields'->>'name'='药物过敏') allergy_records,count(*) FILTER(WHERE dimension='vital_sign' AND payload_json::jsonb->'fields'->>'name'='体重') weight_records,count(*) FILTER(WHERE dimension='vital_sign' AND payload_json::jsonb->'fields'->>'name'='身高') height_records FROM encounter_facts WHERE generation_id=%s",(gid,)).fetchone()
        fingerprint=conn.execute("SELECT md5(COALESCE(string_agg(md5(payload_json),'' ORDER BY occurrence_id),'')) facts_hash FROM encounter_facts WHERE generation_id=%s",(gid,)).fetchone()
        fingerprint.update(conn.execute("SELECT md5(COALESCE(string_agg(md5(payload_json),'' ORDER BY source_id),'')) sources_hash FROM encounter_fact_sources WHERE generation_id=%s",(gid,)).fetchone())
        frozen=decode(g['snapshot_json']);cov=decode(g['coverage_json'])
        result=dict(generation_id=gid,status=g['status'],current_generation=v['current_fact_generation_id'],mapping_version=frozen.get('mapping_version'),ruleset=g['ruleset'],attempts=g['attempts'],dimensions=counts,**named,details=len(frozen.get('details',[])),fingerprint=fingerprint,snapshot_sha256=hashlib.sha256(g['snapshot_json'].encode()).hexdigest(),version_revision=v['revision'],source_metadata_sha256=hashlib.sha256(json.dumps(v['source_metadata_json'],sort_keys=True).encode()).hexdigest(),consumers=consumers(conn),coverage={k:cov.get(k) for k in ('model_calls','uncovered','expected_detail_count','accounted_details')})
        if validate:
            scope=MedicationScope(**{k:v[k] for k in ('encounter_id','version_id','parse_run_id','file_sha256')},generation_id=gid,structure_id=g['structure_id'],source_kind='mda_medcase',expected_page_count=None,manifest_ref=frozen['manifest_ref'],expected_detail_count=frozen['expected_detail_count'])
            pinned=load_medication_snapshot(conn,scope)
            result['pinned_medication_facts']=len(pinned['facts'])
            units={u['unit_id']:u for u in frozen['units']};details={d['id']:d for d in frozen['details']}
            sources=conn.execute('SELECT payload_json FROM encounter_fact_sources WHERE generation_id=%s',(gid,)).fetchall()
            binding_count=0
            for r in sources:
                s=decode(r['payload_json']);loc=s['locator'];u=units[s['unit_id']]
                assert s['version_id']==VERSION and s['parse_run_id']==v['parse_run_id']
                assert loc['version_id']==VERSION and loc['detail_id'] in details
                assert s['document_id']==u['source']['locator']['record_document_id']
                assert loc['detail_id']==u['source']['locator']['detail_id']
                body=details[loc['detail_id']]['data_content']
                for bindings in s.get('field_sources',{}).values():
                    for b in ([bindings] if isinstance(bindings,dict) else bindings):
                        bound=b.get('locator',b)
                        assert body[bound['detail_start']:bound['detail_end']]==b['excerpt']
                        binding_count+=1
            result['provenance']=dict(sources=len(sources),field_bindings=binding_count,validated=True,immutable_original_units_manifest_directory_verified=True)
        return result


def candidates():
    with local_connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        rows=conn.execute("""SELECT DISTINCT v.version_id,(SELECT count(*) FROM document_content_units u WHERE u.parse_run_id=v.parse_run_id) AS unit_count
            FROM encounter_versions v JOIN patient_record_structures s ON s.version_id=v.version_id
            AND s.parse_run_id=v.parse_run_id AND s.status='complete'
            WHERE v.status='active' AND v.source_kind='mda_medcase' AND """+store.preparation_filter(),store.preparation_params()).fetchall()
    return dict(count=len(rows),unit_count=sum(r['unit_count'] for r in rows),unit_counts=sorted(r['unit_count'] for r in rows),target_candidate=any(r['version_id']==VERSION for r in rows))


class CaptureQueue:
    def __init__(self):self.jobs=[]
    async def enqueue_job(self,function,key,**kwargs):self.jobs.append((function,key,kwargs))


async def main():
    if OUTPUT.exists() and json.loads(OUTPUT.read_text()).get('verdict')=='READY' and '--inspect' not in sys.argv:
        print(json.dumps({'verdict':'READY','already_completed':True,'rebuild_executed':False}));return
    report=dict(version_id=VERSION,case_label='H2000',mapping_version=MAPPING_VERSION,measurement='existing_version_single_serial_child_rebuild_no_import')
    report['before']=inspect(OLD_GENERATION,validate=True)
    report['candidates_before']=candidates()
    if '--inspect' in sys.argv:
        print(json.dumps({'before':report['before'],'candidates':report['candidates_before']}));return
    OUTPUT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    assert report['before']['current_generation']==OLD_GENERATION
    assert report['candidates_before']['target_candidate']
    queue=CaptureQueue();ctx={'redis':queue};await jobs.initialise_dispatch(ctx)
    started=time.monotonic()
    for _ in range(1+report['candidates_before']['count']//jobs.SCAN_LIMIT):await store.dispatch(ctx)
    assert any(fn=='run_schedule_facts' and key==VERSION for fn,key,_ in queue.jobs)
    report['dispatch']=dict(scan_limit=jobs.SCAN_LIMIT,generation_limit=jobs.JOB_LIMIT,target_captured=True,seconds=round(time.monotonic()-started,6),queue='in_memory_capture_no_redis_enqueue')
    started=time.monotonic()
    await store.run_schedule_facts({},VERSION)
    with local_connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        g=conn.execute("SELECT generation_id,status FROM encounter_fact_generations WHERE version_id=%s AND state_json::jsonb->>'mapping_version'=%s ORDER BY created_at DESC LIMIT 1",(VERSION,MAPPING_VERSION)).fetchone()
    assert g and g['status']=='pending'
    with patch.object(store,'process_step',measured_step):await store.run_facts({},g['generation_id'])
    report['rebuild_wall_seconds']=round(time.monotonic()-started,6)
    report['child']=json.loads(CHILD_METRICS.read_text())
    report['script_peak_rss_mib']=peak()
    report['max_child_rss_mib']=peak(resource.RUSAGE_CHILDREN)
    report['after']=inspect(validate=True)
    report['old_after']=inspect(OLD_GENERATION,validate=True)
    report['candidates_after']=candidates()
    a,b=report['before'],report['old_after']
    for key in ('fingerprint','snapshot_sha256','dimensions','pinned_medication_facts','consumers','source_metadata_sha256','version_revision'):assert a[key]==b[key]
    assert b['status']=='superseded'
    assert report['after']['mapping_version']==MAPPING_VERSION and report['after']['status']=='published'
    assert report['after']['current_generation']==g['generation_id']
    assert report['after']['coverage']['model_calls']==0 and report['after']['coverage']['uncovered']==0
    assert not report['candidates_after']['target_candidate']
    report['estimate']=dict(method='single_serial_H2000_wall_time_per_version; unit_scaled_mapping_time_plus_two_spawn_overheads',equal_versions_seconds=round(report['candidates_before']['count']*report['rebuild_wall_seconds'],3),unit_scaled_seconds=round(report['candidates_before']['unit_count']/report['before']['details']*report['child']['seconds']+report['candidates_before']['count']*(report['rebuild_wall_seconds']-report['child']['seconds']),3),not_full_batch_benchmark=True)
    report['verdict']='READY'
    OUTPUT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'verdict':report['verdict'],'before':a['dimensions'],'after':report['after']['dimensions'],'candidates':report['candidates_before'],'seconds':report['rebuild_wall_seconds'],'child':report['child']}))


if __name__=='__main__':
    try:asyncio.run(main())
    except Exception as exc:
        failure=json.loads(OUTPUT.read_text()) if OUTPUT.exists() else {}
        frame=exc.__traceback__
        while frame.tb_next:frame=frame.tb_next
        failure.update(verdict='BLOCKED',error_type=type(exc).__name__,error_file=Path(frame.tb_frame.f_code.co_filename).name,error_line=frame.tb_lineno)
        OUTPUT.write_text(json.dumps(failure,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(dict(verdict='BLOCKED',error_type=type(exc).__name__)));sys.exit(1)
