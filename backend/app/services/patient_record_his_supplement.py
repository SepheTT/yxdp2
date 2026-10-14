"""One bounded, resumable narrative supplement per frozen HIS structure/mapping."""
import json
import time
import uuid
from app.core.database import execute, fetch_all, fetch_one, utc_now_iso
from app.core.config import get_settings
from app.services import patient_record_facts as facts, patient_record_his_mapping as mapping
from app.services import patient_record_job_process as jobs

REVISION = 'his-narrative-supplement/v1'
MAX_CALLS = 128
MAX_SECONDS = 840
MAX_ATTEMPTS = 3  # Initial execution plus two retries; never reset a version's receipt.
RETRY_SECONDS = 300  # Five minutes after attempt 1, ten after attempt 2.
CONTENT_TYPES = {'ValidationError','JSONDecodeError','ForbiddenModelError'}
RETRYABLE_CONFIG_CODES = {'PATIENT_RECORD_QWEN_NOT_REGISTERED','PATIENT_RECORD_MODEL_MISMATCH',
    'PATIENT_RECORD_QWEN_AMBIGUOUS','MODEL_MOCK_REJECTED'}
CONTENT_CODES = (set(facts.REASONS) - {'FACT_STEP_FAILED','FACT_WORKER_INTERRUPTED',
    'HIS_SUPPLEMENT_ENVIRONMENT_FAILED','HIS_SUPPLEMENT_RETRY_EXHAUSTED'} - RETRYABLE_CONFIG_CODES) | {'HIS_SUPPLEMENT_BUDGET_EXHAUSTED'}
ENVIRONMENT_TYPES = {'EncryptionKeyMissing','EncryptionKeyMalformed','EncryptionKeyMismatch',
    'ProviderTemporaryKeyCannotDecrypt','ProviderQuotaExhausted','ConnectError','ConnectTimeout',
    'ReadTimeout','WriteTimeout','PoolTimeout','ConnectionError','TimeoutError','RateLimitError',
    'APIConnectionError','APITimeoutError','InternalServerError'}


def failure_class(exc=None, *, code=None, failure_type=None):
    # Only allowlisted codes and exception class names; never save exception text.
    name=failure_type or (type(exc).__name__ if exc is not None else None)
    code=code or (facts.safe_error(exc) if exc is not None else None)
    if name in CONTENT_TYPES or code in CONTENT_CODES:return 'content'
    if name in ENVIRONMENT_TYPES:return 'environment'
    # Unknown legacy failures get finite retries: absence of evidence is not proof
    # of invalid content. Existing validation and the transport budget still apply.
    return 'environment'


def retry_filter(alias='n'):
    # Shared by the small dispatch scan and the version-locked preparation gate.
    return f"""{alias}.status='failed' AND GREATEST({alias}.attempts,1)<%s
        AND CASE WHEN COALESCE({alias}.state_json::jsonb->>'failure_code',{alias}.error_code)=ANY(%s)
            THEN 'environment' ELSE COALESCE({alias}.state_json::jsonb->>'failure_class',
            CASE WHEN {alias}.state_json::jsonb->>'failure_type'=ANY(%s)
                OR {alias}.error_code=ANY(%s) THEN 'content' ELSE 'environment' END) END='environment'
        AND COALESCE(({alias}.state_json::jsonb->>'next_retry_at')::double precision,
            EXTRACT(EPOCH FROM {alias}.updated_at::timestamptz)+%s*GREATEST({alias}.attempts,1))<=%s""", (MAX_ATTEMPTS,sorted(RETRYABLE_CONFIG_CODES),sorted(CONTENT_TYPES),sorted(CONTENT_CODES),RETRY_SECONDS,time.time())


def failed_state(state, attempts, *, code=None, exc=None):
    kind=failure_class(exc,code=code)
    state.update(decision='failed',failure_class=kind,
                 failure_code=code or facts.safe_error(exc),retry_attempts=max(1,attempts))
    if exc is not None:state['failure_type']=type(exc).__name__
    state['retry_exhausted']=kind=='environment' and attempts>=MAX_ATTEMPTS
    state['next_retry_at']=time.time()+RETRY_SECONDS*max(1,attempts)
    return ('HIS_SUPPLEMENT_RETRY_EXHAUSTED' if state['retry_exhausted'] else
            'HIS_SUPPLEMENT_ENVIRONMENT_FAILED' if kind=='environment' else state['failure_code'])


def recover_interrupted(conn, row):
    # Called under the existing generation lock after its lease expires. Killed
    # children cannot report; turn their expired receipt into the same retry gate.
    state=json.loads(row['state_json'])
    code=failed_state(state,row['attempts'],code='FACT_WORKER_INTERRUPTED')
    execute(conn,"""UPDATE encounter_fact_generations SET status='failed',state_json=%s,
        error_code=%s,lease_token=NULL,updated_at=%s WHERE generation_id=%s""",
        (facts.encode(state),code,utc_now_iso(),row['generation_id']))
NARRATIVE_SOURCES = {'ADMISSION_RECORD','COURSE_RECORD','DISCHARGE_RECORD','ULTRASOUND_REPORT'}


def pending_versions(factory, *, after=''):
    # No snapshots, writes or locks; retries share #934's ID-only queue keys.
    retry,params=retry_filter()
    with jobs.dispatch_connection(factory) as conn:
        return jobs.scan(conn,"""SELECT v.version_id FROM encounter_versions v
            JOIN encounter_fact_generations g ON g.generation_id=v.current_fact_generation_id
            LEFT JOIN encounter_fact_generations n ON n.version_id=v.version_id
                AND n.structure_id=g.structure_id AND n.state_json::jsonb->>'supplement_revision'=%s
            WHERE v.status='active' AND v.source_kind='mda_medcase' AND g.status='published'
            AND COALESCE(g.state_json::jsonb->>'mapping_version',
                g.coverage_json::jsonb->>'mapping_version')=%s
            AND (n.generation_id IS NULL OR ("""+retry+"""))""",
            (REVISION,mapping.MAPPING_VERSION,*params),key='version_id',after=after)


def gaps(snapshot, base_facts):
    """Source capability gaps, not arbitrary fact-count thresholds or hospital completeness."""
    sources={d['data_source'] for d in snapshot['details']}
    values={dim:[f for f in base_facts if f['dimension']==dim and
            f['fields'].get('value')!='缺' and f['fields'].get('name')!='缺']
            for dim in ('basic_info','diagnosis','procedure','vital_sign','lab_result','exam_report','medication_order')}
    missing={}
    if not sources & {'SUMMARY','CASE_INFO'}:
        missing['basic_info']='no_structured_summary'
        missing['vital_sign']='no_structured_measurements'
    elif not all(any(f['fields'].get('name')==n for f in values['vital_sign']) for n in ('体重','身高')):
        missing['vital_sign']='structured_measurements_incomplete'
    if not all(any(f['fields'].get('name')==n for f in values['basic_info']) for n in ('年龄','性别','药物过敏')):
        missing['basic_info']='structured_identity_or_allergy_incomplete'
    detail_sources={d.get('id'):d['data_source'] for d in snapshot['details']}
    outside_cover=any(detail_sources.get(s.get('locator',{}).get('detail_id')) not in (None,'CASE_COVER')
                      for f in values['diagnosis'] for s in f.get('sources',[]))
    if not sources & {'SUMMARY','CASE_INFO'} or not outside_cover:
        missing['diagnosis']='diagnoses_not_established_outside_cover'
    for dim in ('procedure','exam_report'):
        if not values[dim]:missing[dim]='no_structured_'+dim
    if 'LABORATORY_REPORT' not in sources or not values['lab_result'] or any(
            f['fields'].get('result') in (None,'缺') for f in values['lab_result']):
        missing['lab_result']='laboratory_source_absent_or_incomplete'
    # Order rows cannot establish prior/discharge/narrative medication mentions.
    if not sources & {'DISCHARGE_MEDICATION','ADMINISTRATION_RECORD'}:
        missing['medication_order']='orders_do_not_cover_narrative_medications'
    return missing


def build_work(snapshot):
    # Reuse v1 atom construction, grouping and validators; never feed structured rows to LLM.
    descriptor=snapshot['narrative_supplement']
    details=[d for d in snapshot['details'] if d['data_source'] in NARRATIVE_SOURCES]
    ids={d['id'] for d in details}
    legacy={**snapshot,'mapping_version':mapping.LEGACY_MAPPING_VERSION,'processing_mode':'full',
            'details':details,'units':[u for u in snapshot['units'] if u['source']['locator']['detail_id'] in ids]}
    works=[w for w in mapping.build_work(legacy) if w['kind']=='text' and
           w['detail']['data_source'] in NARRATIVE_SOURCES]
    for index,w in enumerate(works):
        w['narrative_dimensions']=sorted(descriptor['dimensions'])
        for atom in w['atoms']:atom['narrative_dimensions']=w['narrative_dimensions']
        w.update(work_index=index,input_hash=facts.digest(w))
    return works


def base_entries(conn, gid):
    rows=fetch_all(conn,'SELECT occurrence_id,payload_json FROM encounter_facts WHERE generation_id=%s ORDER BY occurrence_id',(gid,))
    entries=[]
    for row in rows:
        fact=json.loads(row['payload_json'])
        fact['sources']=[json.loads(s['payload_json']) for s in fetch_all(conn,
            'SELECT payload_json FROM encounter_fact_sources WHERE generation_id=%s AND occurrence_id=%s ORDER BY source_index',
            (gid,row['occurrence_id']))]
        fact['source']=fact['sources'][0]
        entries.append(('base:'+row['occurrence_id'],fact))
    return entries


def prepare(conn, version, manifest):
    if version.get('source_kind')!='mda_medcase' or not version.get('current_fact_generation_id'):return None
    base=fetch_one(conn,"SELECT * FROM encounter_fact_generations WHERE generation_id=%s AND status='published'",
                   (version['current_fact_generation_id'],))
    if not base or json.loads(base['coverage_json']).get('mapping_version')!=mapping.MAPPING_VERSION:return None
    if base['ruleset']!=facts.RULESET:return None
    retry,params=retry_filter()
    existing=fetch_one(conn,"""SELECT n.*, ("""+retry+""") AS retry_due
        FROM encounter_fact_generations n WHERE version_id=%s
        AND structure_id=%s AND state_json::jsonb->>'supplement_revision'=%s FOR UPDATE""",
        (*params,version['version_id'],base['structure_id'],REVISION))
    if existing:
        if existing['retry_due']:
            state=json.loads(existing['state_json'])
            state.update(decision='queued',failure_class='environment')
            # Keep call reservations, active seconds, successful work/group receipts.
            execute(conn,"""UPDATE encounter_fact_generations SET status='pending',state_json=%s,
                error_code=NULL,lease_token=NULL,updated_at=%s WHERE generation_id=%s""",
                (facts.encode(state),utc_now_iso(),existing['generation_id']))
        return existing['generation_id']
    snapshot=json.loads(base['snapshot_json'])
    _,verified,_=manifest(conn,version,pinned=snapshot)
    if verified!=base['input_hash']:raise ValueError('COVERAGE_INVALID')
    dimensions=gaps(snapshot,[f for _,f in base_entries(conn,base['generation_id'])])
    descriptor={'revision':REVISION,'base_generation_id':base['generation_id'],
                'dimensions':dimensions,'max_calls':MAX_CALLS,'max_seconds':MAX_SECONDS,
                'transport_attempts_per_call':max(1,get_settings().llm_retry_attempts+1)}
    snapshot['narrative_supplement']=descriptor
    _,digest,snapshot=manifest(conn,version,pinned=snapshot)
    work=build_work(snapshot) if dimensions else []
    state={'supplement_revision':REVISION,'mapping_version':mapping.MAPPING_VERSION,'model_call_attempts':0,
           'model_calls':0,'reserved_transport_attempts':0,'seconds_used':0,
           'decision':'queued' if work else 'no_missing_dimensions_or_narrative'}
    gid=uuid.uuid4().hex;now=utc_now_iso()
    execute(conn,"""INSERT INTO encounter_fact_generations
        (generation_id,version_id,parse_run_id,structure_id,input_hash,ruleset,model_name,snapshot_json,state_json,status,created_at,updated_at)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (gid,version['version_id'],base['parse_run_id'],base['structure_id'],digest,base['ruleset'],base['model_name'],
         facts.encode(snapshot),facts.encode(state),'pending' if work else 'superseded',now,now))
    for w in work:
        execute(conn,"""INSERT INTO encounter_fact_work_items(generation_id,work_index,document_id,input_hash,input_json)
            VALUES(%s,%s,%s,%s,%s)""",(gid,w['work_index'],w['atoms'][0]['document_id'],w['input_hash'],facts.encode(w)))
    return gid


def _leased(conn, job):
    # Claims fence every counter/checkpoint/publication, including timeout or concurrent void.
    return fetch_one(conn,"""SELECT g.generation_id,g.state_json FROM encounter_fact_generations g JOIN encounter_versions v USING(version_id)
        WHERE g.generation_id=%s AND g.status='running' AND g.lease_token=%s AND g.lease_until>%s
        AND v.status='active' FOR UPDATE OF g""",(job['generation_id'],job['lease_token'],time.time()))


def _audit_count(conn, version_id, task):
    return fetch_one(conn,"""SELECT count(*) n FROM llm_call_audit
        WHERE source_kind='patient_record' AND source_id=%s AND task_name=%s""",(version_id,task))['n']


def process(job, factory, manifest, model):
    frozen=json.loads(job['snapshot_json']);descriptor=frozen['narrative_supplement']
    allowance=max(1,get_settings().llm_retry_attempts+1)
    if allowance>descriptor['transport_attempts_per_call']:raise ValueError('COVERAGE_INVALID')
    started=time.monotonic();state=json.loads(job['state_json'])
    state['budget_started_at']=time.time()  # Backoff is not active model work.
    budget=min(descriptor['max_seconds']-state.get('seconds_used',0),
               state['budget_started_at']+descriptor['max_seconds']-time.time(),
               job['lease_until']-time.time()-60)
    deadline=started+max(0,budget)
    with factory() as conn:
        version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s',(job['version_id'],))
        _,digest,_=manifest(conn,version,pinned=frozen)
        if digest!=job['input_hash']:raise ValueError('COVERAGE_INVALID')
        from app.services.patient_record_processing import processing_policy
        policy=processing_policy(conn)
        rows=fetch_all(conn,'SELECT * FROM encounter_fact_work_items WHERE generation_id=%s ORDER BY work_index',(job['generation_id'],))
    works=build_work(frozen)
    if [facts.encode(w) for w in works]!=[r['input_json'] for r in rows]:raise ValueError('COVERAGE_INVALID')

    def persist_state(conn):
        state['seconds_used']=round(state.get('_prior_seconds',0)+time.monotonic()-started,6)
        execute(conn,'UPDATE encounter_fact_generations SET state_json=%s WHERE generation_id=%s',
                (facts.encode({k:v for k,v in state.items() if not k.startswith('_')}),job['generation_id']))

    state['_prior_seconds']=state.get('seconds_used',0)
    def bounded_call(*args,**kwargs):
        if state.get('_fatal_error'):raise state['_fatal_error']
        if state.get('_budget_exhausted') or time.monotonic()>=deadline:
            state['_budget_exhausted']=True
            raise ValueError('HIS_SUPPLEMENT_BUDGET_EXHAUSTED')
        with factory() as conn:
            live=_leased(conn,job)
            if not live:raise TimeoutError('HIS_NARRATIVE_LEASE_EXPIRED')
            saved=json.loads(live['state_json'])
            reserved=saved.get('reserved_transport_attempts',0)
            if reserved+allowance>descriptor['max_calls']:
                state['_budget_exhausted']=True
                raise ValueError('HIS_SUPPLEMENT_BUDGET_EXHAUSTED')
            state['model_call_attempts']=saved.get('model_call_attempts',0)+1
            state['reserved_transport_attempts']=reserved+allowance
            audit_before=_audit_count(conn,job['version_id'],args[0])
            persist_state(conn);conn.commit()  # Reserve before transport; kill cannot erase the cap.
        try:result=model(*args,**kwargs)
        except Exception as exc:
            if failure_class(exc)=='environment':
                state['_fatal_error']=exc
            raise
        state['model_calls']+=1
        # Exact calls synchronously persist every HTTP attempt. Return unused
        # retry reservations only when existing audits prove the smaller count;
        # failed/killed calls retain their full reservation. Concurrent audits
        # can only make this more conservative, never increase our allowance.
        with factory() as conn:
            actual=_audit_count(conn,job['version_id'],args[0])-audit_before
            if 0<actual<allowance:state['reserved_transport_attempts']-=allowance-actual
            state['audited_successful_transport_attempts']=state.get('audited_successful_transport_attempts',0)+actual
            if _leased(conn,job):persist_state(conn);conn.commit()
        return result

    try:
        for row,w in zip(rows,works):
            if row['status']!='pending':continue
            if time.monotonic()>=deadline or state.get('reserved_transport_attempts',0)+allowance>descriptor['max_calls']:
                state['_budget_exhausted']=True
                result={'status':'complete','facts':[],'audits':[],'outcomes':[{
                    **{k:a[k] for k in ('atom_id','unit_id','page_no','row_no')},
                    'status':'needs_review','reason_code':'HIS_SUPPLEMENT_BUDGET_EXHAUSTED'} for a in w['atoms']]}
            else:
                checkpoint=json.loads(row['result_json'] or '{}').get('group_results',{})
                def save_group(task,result):
                    if state.get('_fatal_error'):raise state['_fatal_error']
                    # Budget is a coverage gap, not a transport failure. Let the
                    # existing group merger retain verified sibling groups.
                    for outcome in result['outcomes']:
                        if outcome.get('reason_code')=='HIS_SUPPLEMENT_BUDGET_EXHAUSTED':
                            outcome['status']='needs_review'
                    if all(o['status']!='failed' for o in result['outcomes']):result['status']='complete'
                    checkpoint[task]=result
                    with factory() as conn:
                        if not _leased(conn,job):raise TimeoutError('HIS_NARRATIVE_LEASE_EXPIRED')
                        execute(conn,'UPDATE encounter_fact_work_items SET result_json=%s WHERE generation_id=%s AND work_index=%s',
                                (facts.encode({'group_results':checkpoint}),job['generation_id'],w['work_index']))
                        persist_state(conn);conn.commit()
                runtime={**w,'_narrative_group_results':checkpoint,'_narrative_group_checkpoint':save_group}
                result=facts.advance(runtime,{},job['version_id'],policy,bounded_call)
            if state.get('_fatal_error'):raise state['_fatal_error']
            with factory() as conn:
                if not _leased(conn,job):return
                execute(conn,"UPDATE encounter_fact_work_items SET status=%s,result_json=%s,attempts=attempts+1 WHERE generation_id=%s AND work_index=%s",
                    (result['status'],facts.encode(result),job['generation_id'],w['work_index']))
                persist_state(conn);conn.commit()
        with factory() as conn:
            # Follow parse-run -> version -> generation lock order for publication.
            version=jobs.locked_version(conn,job['version_id'])
            if not version:
                execute(conn,"""UPDATE encounter_fact_generations SET status='pending',
                    attempts=attempts-1,lease_token=NULL WHERE generation_id=%s
                    AND lease_token=%s AND status='running' AND lease_until>%s""",
                    (job['generation_id'],job['lease_token'],time.time()))
                conn.commit();return
            if not _leased(conn,job):return
            if version['current_fact_generation_id']!=descriptor['base_generation_id']:
                raise ValueError('COVERAGE_INVALID')
            _,digest,_=manifest(conn,version,pinned=frozen)
            if digest!=job['input_hash']:raise ValueError('COVERAGE_INVALID')
            rows=fetch_all(conn,'SELECT result_json FROM encounter_fact_work_items WHERE generation_id=%s ORDER BY work_index',(job['generation_id'],))
            results=[json.loads(r['result_json']) for r in rows]
            added=[]
            for w,result in zip(works,results):
                for occurrence,f in facts.revalidate_result(w,result):
                    if f['dimension'] not in descriptor['dimensions']:continue
                    f['extraction_method']='narrative_model'
                    for source in f['sources']:source['extraction_method']='narrative_model'
                    added.append(('supplement:'+occurrence,f))
            base=base_entries(conn,descriptor['base_generation_id'])
            # Exact identical fields already in base retain deterministic priority.
            keys={(f['dimension'],facts.encode(f['fields'])) for _,f in base}
            entries=base+[(o,f) for o,f in added if (f['dimension'],facts.encode(f['fields'])) not in keys]
            base_coverage=json.loads(fetch_one(conn,'SELECT coverage_json FROM encounter_fact_generations WHERE generation_id=%s',
                                              (descriptor['base_generation_id'],))['coverage_json'])
            cov={**base_coverage,'narrative_supplement':descriptor,'model_calls':state['model_calls'],
                 'model_call_attempts':state['model_call_attempts'],'supplement_coverage':facts.coverage(works,results)}
            cov['reserved_transport_attempts']=state['reserved_transport_attempts']
            from app.services.patient_record_fact_items import review_failures
            failures=review_failures(results)
            cov['narrative_status']='partial' if failures or any(r['status']=='failed' for r in results) else 'complete'
            # Read persisted receipts too: a busy publication lock may have
            # requeued a budget-limited result before this execution.
            budget_exhausted=any(o.get('reason_code')=='HIS_SUPPLEMENT_BUDGET_EXHAUSTED'
                                 for r in results for o in r['outcomes'])
            present={f['dimension'] for _,f in entries if f['fields'].get('name')!='缺' and f['fields'].get('value')!='缺'}
            filled=present & {'diagnosis','procedure','lab_result'}
            if any(f['dimension']=='vital_sign' and f['fields'].get('name')=='体重' and f['fields'].get('value')!='缺' for _,f in entries):filled.add('weight')
            if any(f['dimension']=='basic_info' and f['fields'].get('name')=='药物过敏' and f['fields'].get('value')!='缺' for _,f in entries):filled.add('allergy')
            cov['missing_sections']={k:v for k,v in base_coverage.get('missing_sections',{}).items() if k not in filled}
            # A completely failed supplement does not replace the usable base.
            if not added and cov['narrative_status']=='partial' and not budget_exhausted:
                codes=[o.get('reason_code') for r in results for o in r['outcomes'] if o.get('reason_code')]
                code=next((c for c in codes if c in CONTENT_CODES),'FACT_STEP_FAILED')
                failure_code=failed_state(state,job['attempts'],code=code)
                execute(conn,"UPDATE encounter_fact_generations SET status='failed',coverage_json=%s,failures_json=%s,error_code=%s,lease_token=NULL WHERE generation_id=%s",
                        (facts.encode(cov),facts.encode(failures),failure_code,job['generation_id']))
            else:
                for occurrence,f in entries:
                    execute(conn,'INSERT INTO encounter_facts(generation_id,occurrence_id,fact_id,dimension,quality,payload_json) VALUES(%s,%s,%s,%s,%s,%s)',
                        (job['generation_id'],occurrence,f['fact_id'],f['dimension'],f['quality'],facts.encode({k:v for k,v in f.items() if k not in {'source','sources'}})))
                    for index,source in enumerate(f['sources']):
                        source={**source,'source_id':facts.digest([job['generation_id'],occurrence,index]),
                                'version_id':job['version_id'],'parse_run_id':job['parse_run_id']}
                        execute(conn,'INSERT INTO encounter_fact_sources(generation_id,occurrence_id,source_index,source_id,unit_id,page_no,row_no,document_id,payload_json) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                            (job['generation_id'],occurrence,index,source['source_id'],source['unit_id'],source['page_no'],source['row_no'],source['document_id'],facts.encode(source)))
                execute(conn,"UPDATE encounter_fact_generations SET status='superseded' WHERE generation_id=%s",(descriptor['base_generation_id'],))
                execute(conn,'UPDATE encounter_versions SET current_fact_generation_id=%s WHERE version_id=%s',(job['generation_id'],job['version_id']))
                execute(conn,"UPDATE encounter_fact_generations SET status='published',coverage_json=%s,failures_json=%s,error_code=NULL,lease_token=NULL WHERE generation_id=%s",
                        (facts.encode(cov),facts.encode(failures),job['generation_id']))
            if state.get('decision')!='failed':
                state['decision']=cov['narrative_status']
                # A recovered retry must not keep reporting the earlier transient failure.
                for key in ('failure_type','failure_class','failure_code','next_retry_at','retry_exhausted'):
                    state.pop(key,None)
            persist_state(conn)
            if job['lease_until']<=time.time():conn.rollback();return
            conn.commit()
    except Exception as exc:
        # No error text: it may contain transport credentials or patient input.
        with factory() as conn:
            if _leased(conn,job):
                code=failed_state(state,job['attempts'],exc=exc)
                persist_state(conn)
                execute(conn,"UPDATE encounter_fact_generations SET status='failed',error_code=%s,lease_token=NULL,updated_at=%s WHERE generation_id=%s",(code,utc_now_iso(),job['generation_id']))
                conn.commit()
