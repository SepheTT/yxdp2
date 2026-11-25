"""Leased bounded fact jobs; publish all receipts and switch the pointer atomically."""
from __future__ import annotations
import asyncio
import json
import hashlib
import time
import uuid
import logging
from app.llm.provider_quota import find_quota_error, CODE as QUOTA_CODE, MESSAGE as QUOTA_MESSAGE
from pathlib import Path
from queue import Queue, Empty
from threading import Thread, Event
from app.core.config import get_settings
from psycopg.errors import UndefinedTable
from psycopg import Error as DatabaseError
from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso
from app.services import patient_record_processing as parsing
from app.services import patient_record_structure_storage as structures
from app.services import patient_record_facts as facts
from app.services.patient_record_models import call_model

# Historical generation identity/label only; calls always use exact task routing.
LEGACY_MODEL_LABEL = 'qwen3.8-27b'
from app.services.patient_record_reading import page_reading_view
from app.services.patient_record_fact_schema import DIMENSIONS
from app.services import terminology_store as vocabulary, patient_record_terminology as terms
from app.services import patient_record_fact_maintenance as maintenance


from app.services import patient_record_job_process as jobs

WORK_ATTEMPTS = 3
QUEUE = 'arq:patient_record_facts'
# Same hard timeout/lease as before; the soft deadline reserves cleanup time.
JOB_SECONDS = parsing.JOB_SECONDS
PAUSED = 'PATIENT_RECORD_FACTS_PAUSED'
_SELECT_STRUCTURE = object()


def facts_enabled():
    """False pauses model fact extraction; HIS rule mapping still publishes."""
    return get_settings().patient_record_facts_enabled


def _rule_mapping(snapshot):
    from app.services.patient_record_his_mapping import MAPPING_VERSION
    return snapshot.get('source_kind')=='mda_medcase' and snapshot.get('mapping_version')==MAPPING_VERSION


def manifest(conn,version,*,pinned=None,_encoded=None,mapping_version=None,maintenance_request_id=None):
    run=parsing.bound_run(conn,version)
    if version.get('source_kind')=='mda_medcase':
        from app.services import patient_record_snapshots as his
        frozen=his.load_snapshot(conn,version);directory=his.snapshot_directory(conn,version,frozen)
        row=fetch_one(conn,"SELECT * FROM patient_record_structures WHERE version_id=%s AND parse_run_id=%s AND input_hash=%s AND status='complete'",
            (version['version_id'],run['parse_run_id'],frozen['input_hash']))
    # New fact generations wait for the current input's structure. Read gates
    # below may still serve a previously published generation during rebuilding.
    else: row=structures.current_row(conn,version['version_id'],run['parse_run_id'])
    if not row or row['status']!='complete': return None,None,None
    # HIS snapshot_directory already checked this exact immutable artifact.
    if version.get('source_kind')!='mda_medcase': structures.read_artifact(row)
    snapshot=dict(load_input(conn,version,row,**({'frozen':frozen,'directory':directory,
        'mapping_version':pinned.get('mapping_version') if pinned is not None else mapping_version}
        if version.get('source_kind')=='mda_medcase' else {})))
    if pinned is None:
        selected=vocabulary.select_for_version(conn,version['version_id'])
        snapshot['terminology_context']=terms.freeze(selected['snapshot'],selected['identity'])
    elif pinned.get('terminology_context') is not None:
        context=pinned['terminology_context']
        vocabulary.resolve_snapshot(conn,context['ref'])
        terms.restore(context)
        snapshot['terminology_context']=context
    else:
        # Historical generations keep their pre-S3 input and lexical behaviour.
        snapshot.pop('terminology_context',None)
    if pinned and pinned.get('narrative_supplement'):
        snapshot['narrative_supplement']=pinned['narrative_supplement']
    # A revived directory can have a retired, already-published input hash.
    # Give the explicitly authorized rebuild its own stable input identity;
    # never reopen/overwrite that historical publication or copy its facts.
    rebuild_id=pinned.get('fact_maintenance_request_id') if pinned is not None else maintenance_request_id
    if rebuild_id:snapshot['fact_maintenance_request_id']=rebuild_id
    if pinned is not None and pinned.get('mapping_version')=='mda-structured-facts/v2':
        # Early v2 imports predate this provenance marker. Frozen verification
        # must not inject a later metadata field and change their input hash.
        if 'structured_fields_revision' not in pinned:snapshot.pop('structured_fields_revision',None)
        else:snapshot['structured_fields_revision']=pinned['structured_fields_revision']
    serialized=facts.encode(snapshot)
    if _encoded is not None:_encoded.append(serialized)
    return row,facts.digest({'snapshot_hash':hashlib.sha256(serialized.encode()).hexdigest(),'version':version['version_id'],'run':run['parse_run_id'],
        'structure':row['structure_id'],'structure_input':row['input_hash'],'result':json.loads(row['result_json']),
        'ruleset':facts.RULESET,'model':LEGACY_MODEL_LABEL}),snapshot


def load_input(conn,version,row,*,frozen=None,directory=None,mapping_version=None):
    if version.get('source_kind')=='mda_medcase':
        from app.services import patient_record_snapshots as his
        from app.services.patient_record_his_mapping import MAPPING_VERSION
        frozen=frozen or his.load_snapshot(conn,version)
        directory=directory or his.snapshot_directory(conn,version,frozen)
        if any(not d['document_id'].startswith(row['structure_id']+':') for d in directory['items']): raise ValueError('COVERAGE_INVALID')
        metadata=version['source_metadata_json']
        if isinstance(metadata,str): metadata=json.loads(metadata)
        mapping_version=mapping_version or metadata.get('fact_mapping_version',MAPPING_VERSION)
        mode=metadata.get('processing_mode')
        if mode not in ('readable_only','full'): raise ValueError('PROCESSING_MODE_INVALID')
        owners={uid:d['document_id'] for d in directory['items'] for uid in d['unit_ids']}
        units=[]
        for u in frozen['units']:
            unit={**u,'source':{**u['source'],'locator':{**u['source']['locator'],'record_document_id':owners[u['unit_id']]}}}
            if mapping_version==MAPPING_VERSION:
                # Raw row JSON is already in details and the immutable original.
                # Atoms use unit text/locator; retaining a second row copy here
                # exhausted memory on the 128,754-detail acceptance case.
                unit.pop('content',None)
            units.append(unit)
        return dict(version_id=version['version_id'],parse_run_id=row['parse_run_id'],structure_id=row['structure_id'],
            source_kind='mda_medcase',mapping_version=mapping_version,processing_mode=mode,
            **({'structured_fields_revision':'2026-10-14/1','unit_payload_policy':'text_locator_only/v1'} if mapping_version==MAPPING_VERSION else {}),
            **({'narrative_retry':metadata['narrative_retry']} if 'narrative_retry' in metadata else {}),
            manifest_ref=frozen['units'][0]['source']['locator']['manifest_sha256'] if frozen['units'] else his.digest(frozen['manifest']),
            source_manifest=frozen['manifest'],expected_detail_count=len(frozen['payload'].data),details=frozen['payload'].data,
            units=units,documents=directory['items'],selected_sources={},roles={},failed_pages=[])
    snapshot=structures.read_artifact(row)
    units=[]; selected_sources={}
    for page in parsing.page_rows(conn,row['parse_run_id']):
        transcript={}
        if page['artifact_path']:
            path=Path(page['artifact_path'])
            if parsing.file_hash(path)!=page['artifact_sha256']: raise ValueError('PAGE_ARTIFACT_MISSING_OR_CORRUPT')
            transcript=json.loads(path.read_text())
        raw=fetch_all(conn,'SELECT * FROM document_content_units WHERE parse_run_id=%s AND page_no=%s ORDER BY order_index,unit_id',
                      (row['parse_run_id'],page['page_no']))
        decoded=[]
        for u in raw:
            item={k:v for k,v in u.items() if not k.endswith('_json')}
            item.update({k[:-5]:json.loads(v) if v is not None else None for k,v in u.items() if k.endswith('_json')})
            decoded.append(item)
        selected_sources[str(page['page_no'])]=transcript.get('selected_source')
        units.extend(page_reading_view(transcript,decoded)['units'])
    return {'version_id':version['version_id'],'parse_run_id':row['parse_run_id'],
            'structure_id':row['structure_id'],'units':units,'selected_sources':selected_sources,
            'roles':json.loads(row['result_json']).get('roles',{}),
            'documents':json.loads(row['result_json'])['items'],'failed_pages':snapshot['failed_pages']}


def schedule(conn,version,*,preparation=None):
    if not version: return None
    if version.get('source_kind') == 'mda_medcase':
        # Original HIS order: lock and re-read the live version before anything else.
        live=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s FOR UPDATE',(version['version_id'],))
        if not live or live['status']!='active': return None
        version={**version,**live}
        if parsing.bound_run(conn,version)['parse_status']!='success': return None
    elif version.get('status')!='active': return None
    target=structures.readable_row(conn,version['version_id'],version['parse_run_id'])
    receipt=maintenance.permit(conn,version,target) if target else None
    saved=maintenance.request(target)
    if saved and saved['status'] in ('failed','cancelled','superseded'): return None
    if not facts_enabled() and version.get('source_kind')!='mda_medcase' and not receipt: return None
    if receipt:
        usable=fetch_one(conn,"""SELECT g.generation_id FROM encounter_fact_generations g
            JOIN encounter_versions v ON v.current_fact_generation_id=g.generation_id
            WHERE v.version_id=%s AND g.version_id=v.version_id AND g.parse_run_id=v.parse_run_id
            AND g.structure_id=%s AND g.status='published'""",(version['version_id'],target['structure_id']))
        if usable:
            receipt.update(status='completed',generation_id=usable['generation_id'])
            maintenance.save(conn,target['structure_id'],receipt)
            return usable['generation_id']
    serialized=[]
    row,digest,snapshot=manifest(conn,version,maintenance_request_id=receipt['request_id'] if receipt else None,**({'_encoded':serialized,
        **({'mapping_version':json.loads(preparation['state_json'])['mapping_version']} if preparation else {})}
        if version.get('source_kind')=='mda_medcase' else {}))
    if not row: return None
    # Paused: only deterministic HIS rule mapping (no model calls) may be scheduled.
    if receipt and row['structure_id']!=receipt['target_structure_id']: return None
    if not facts_enabled() and not _rule_mapping(snapshot) and not receipt: return None
    if receipt:
        # Same lock order as publication/cancellation: structure, then generation.
        target=fetch_one(conn,'SELECT * FROM patient_record_structures WHERE structure_id=%s FOR UPDATE',(row['structure_id'],))
        receipt=maintenance.permit(conn,version,target)
        if not receipt: return None
    existing=fetch_one(conn,'SELECT generation_id FROM encounter_fact_generations WHERE version_id=%s AND input_hash=%s',
                       (version['version_id'],digest))
    if existing:
        if preparation:
            execute(conn,"UPDATE encounter_fact_generations SET status='superseded',lease_token=NULL WHERE generation_id=%s",(preparation['generation_id'],))
        if receipt:
            gid=existing['generation_id']
            generation=fetch_one(conn,'SELECT * FROM encounter_fact_generations WHERE generation_id=%s',(gid,))
            # Existing terminal work is never implicitly restarted by dispatch.
            state=json.loads(generation['state_json']);state[maintenance.KEY]=receipt
            execute(conn,'UPDATE encounter_fact_generations SET state_json=%s WHERE generation_id=%s', (facts.encode(state),gid))
            receipt.update(generation_id=gid,status='completed' if generation['status']=='published' else generation['status'])
            maintenance.save(conn,row['structure_id'],receipt)
        return existing['generation_id']
    work=facts.build_work(snapshot)
    gid=preparation['generation_id'] if preparation else uuid.uuid4().hex; now=utc_now_iso()
    if preparation:
        execute(conn,'UPDATE encounter_fact_generations SET input_hash=%s,snapshot_json=%s WHERE generation_id=%s',
            (digest,serialized[0],gid))
    else:
        inserted=fetch_one(conn,"""INSERT INTO encounter_fact_generations
            (generation_id,version_id,parse_run_id,structure_id,input_hash,ruleset,model_name,snapshot_json,created_at,updated_at)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(version_id,input_hash) DO NOTHING RETURNING generation_id""",
            (gid,version['version_id'],row['parse_run_id'],row['structure_id'],digest,facts.RULESET,LEGACY_MODEL_LABEL,serialized[0] if serialized else facts.encode(snapshot),now,now))
        if not inserted:
            return fetch_one(conn,'SELECT generation_id FROM encounter_fact_generations WHERE version_id=%s AND input_hash=%s',
                             (version['version_id'],digest))['generation_id']
    if _rule_mapping(snapshot):
        from app.services.patient_record_his_facts_publish import publish as publish_his
        publish_his(conn,version,gid,snapshot,work)
        if receipt:
            receipt.update(generation_id=gid,status='completed')
            maintenance.save(conn,row['structure_id'],receipt)
        execute(conn,"UPDATE encounter_fact_generations SET status='superseded',lease_token=NULL WHERE version_id=%s AND generation_id<>%s AND status IN ('pending','running','failed')",(version['version_id'],gid))
        return gid
    if receipt:
        receipt.update(generation_id=gid,status='pending')
        execute(conn,"UPDATE encounter_fact_generations SET state_json=(state_json::jsonb || %s::jsonb)::text WHERE generation_id=%s",
                (facts.encode({maintenance.KEY:receipt}),gid))
        maintenance.save(conn,row['structure_id'],receipt)
    for w in work:
        execute(conn,"""INSERT INTO encounter_fact_work_items(generation_id,work_index,document_id,input_hash,input_json)
            VALUES(%s,%s,%s,%s,%s)""",(gid,w['work_index'],w['atoms'][0]['document_id'],w['input_hash'],facts.encode(w)))
    # The old published generation remains readable until this one publishes.
    execute(conn,"""UPDATE encounter_fact_generations SET status='superseded',lease_token=NULL,updated_at=%s
        WHERE version_id=%s AND generation_id<>%s AND status IN ('pending','running','failed')""",(now,version['version_id'],gid))
    return gid


def organize_narrative(conn, version):
    """Upgrade the frozen snapshot in place; queue work without any outbound calls.

    Caller holds the version lock. The published generation is never rewritten.
    Repeated pending requests reuse the input hash. Failed jobs resume; partial
    published results retry in a fresh generation.
    """
    from app.services import patient_record_snapshots as his, patient_record_sourceqa_jobs as indexes
    if version.get('source_kind') != 'mda_medcase': raise ValueError('PATIENT_RECORD_SNAPSHOT_REQUIRED')
    if version['status'] != 'active': raise ValueError('PATIENT_RECORD_VERSION_VOIDED')
    if not facts_enabled(): raise ValueError(PAUSED)
    if not his.snapshot_readiness(conn, version): raise ValueError('SNAPSHOT_NOT_READY')
    meta = dict(version['source_metadata_json'])
    if meta.get('processing_mode') not in ('readable_only', 'full'): raise ValueError('PROCESSING_MODE_INVALID')
    latest=fetch_one(conn,"""SELECT generation_id,status FROM encounter_fact_generations
        WHERE version_id=%s AND status<>'superseded' ORDER BY created_at DESC LIMIT 1""",(version['version_id'],))
    if meta['processing_mode']=='full' and latest and latest['status']=='published':
        failed=fetch_one(conn,"SELECT count(*) AS n FROM encounter_fact_work_items WHERE generation_id=%s AND status='failed'",(latest['generation_id'],))
        if failed['n']:
            # Published partial results are immutable. Retry in a fresh generation,
            # distinguished in the frozen input, rather than editing old receipts.
            meta['narrative_retry']=latest['generation_id']
    meta['processing_mode'] = 'full'
    execute(conn, "UPDATE encounter_versions SET source_metadata_json=%s::jsonb WHERE version_id=%s",
            (facts.encode(meta), version['version_id']))
    generation = schedule(conn, {**version, 'source_metadata_json':meta})
    if not generation: raise ValueError('SNAPSHOT_NOT_READY')
    execute(conn, """UPDATE encounter_fact_generations SET status='pending',attempts=0,
        error_code=NULL,lease_token=NULL,updated_at=%s WHERE generation_id=%s AND status='failed'""",
        (utc_now_iso(), generation))
    indexes.schedule_version(conn, version['version_id'])
    return {'generation_id':generation, 'status':'queued'}


def schedule_version(conn,version_id):
    version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s',(version_id,))
    return schedule(conn,version)


def preparation_filter():
    # Published HIS generations carry the mapping in small coverage metadata;
    # queued preparations carry it in state. Never parse the large snapshot here.
    return """NOT EXISTS (SELECT 1 FROM encounter_fact_generations g
        WHERE g.structure_id=s.structure_id AND g.version_id=v.version_id AND
        ((v.source_kind='mda_medcase' AND COALESCE(g.state_json::jsonb->>'mapping_version',
            g.coverage_json::jsonb->>'mapping_version')=%s) OR
         (v.source_kind<>'mda_medcase' AND g.ruleset=%s)))"""


def preparation_params():
    from app.services.patient_record_his_mapping import MAPPING_VERSION
    return (MAPPING_VERSION,facts.RULESET)


def pending_versions(*, after=''):
    with jobs.dispatch_connection(get_conn) as conn:
        return jobs.scan(conn, """SELECT DISTINCT v.version_id FROM encounter_versions v
            JOIN patient_record_structures s ON s.version_id=v.version_id
                AND s.parse_run_id=v.parse_run_id AND s.status='complete'
            WHERE v.status='active' AND COALESCE(s.state_json::jsonb->'facts_maintenance'->>'status','')
                NOT IN ('failed','cancelled','superseded') AND """+
            ('' if facts_enabled() else "(v.source_kind='mda_medcase' OR "+maintenance.permission_sql("(s.state_json::jsonb->'facts_maintenance')")+") AND ")+"("+preparation_filter()+
            " OR s.state_json::jsonb->'facts_maintenance'->>'status'='requested')",
            preparation_params(), key='version_id', after=after)


def prepare_facts(version_id):
    with get_conn() as conn:
        version=jobs.locked_version(conn,version_id)
        if not version: return
        row=fetch_one(conn, """SELECT s.structure_id FROM patient_record_structures s
            JOIN encounter_versions v ON v.version_id=s.version_id
            WHERE s.version_id=%s AND s.parse_run_id=%s AND s.status='complete'
            AND ("""+preparation_filter()+" OR s.state_json::jsonb->'facts_maintenance'->>'status'='requested')",
            (version_id,version['parse_run_id'],*preparation_params()))
        if not row:
            if facts_enabled():
                from app.services.patient_record_his_supplement import prepare
                prepare(conn,version,manifest)
            conn.commit();return
        target=fetch_one(conn,'SELECT * FROM patient_record_structures WHERE structure_id=%s',(row['structure_id'],))
        receipt=maintenance.permit(conn,version,target)
        if maintenance.request(target) and maintenance.request(target)['status']!='completed' and not receipt:
            saved=maintenance.request(target)
            if saved['status'] in maintenance.ACTIVE:
                saved['status']='superseded';maintenance.save(conn,target['structure_id'],saved)
            conn.commit();return
        if receipt:
            try:
                # Persist a visible terminal receipt even if preparation fails
                # before a generation exists. The periodic scan must not storm.
                with conn.transaction():schedule(conn,version)
            except DatabaseError:
                raise
            except Exception as exc:
                receipt.update(status='failed',error_code=facts.safe_error(exc))
                maintenance.save(conn,target['structure_id'],receipt)
        elif version.get('source_kind')=='mda_medcase':
            # Reuse generation leases/attempts for heavy deterministic mapping.
            # This committed small receipt survives child failure/timeout; a
            # failed generation is not recreated on every dispatch round.
            mapping_version=preparation_params()[0];now=utc_now_iso()
            state=facts.encode({'his_mapping_preparation':True,'mapping_version':mapping_version})
            digest=facts.digest(['his_mapping_preparation',version_id,version['parse_run_id'],row['structure_id'],mapping_version])
            execute(conn,"""INSERT INTO encounter_fact_generations
                (generation_id,version_id,parse_run_id,structure_id,input_hash,ruleset,model_name,snapshot_json,state_json,created_at,updated_at)
                VALUES(%s,%s,%s,%s,%s,%s,%s,'{}',%s,%s,%s)
                ON CONFLICT(version_id,input_hash) DO NOTHING""",
                (uuid.uuid4().hex,version_id,version['parse_run_id'],row['structure_id'],digest,facts.RULESET,LEGACY_MODEL_LABEL,state,now,now))
        else: schedule(conn,version)
        conn.commit()


async def run_schedule_facts(ctx,version_id):
    await jobs.run_child(prepare_facts,(version_id,),seconds=ctx.get('record_job_seconds',JOB_SECONDS))


def pending(*, after=''):
    with jobs.dispatch_connection(get_conn) as conn:
        return jobs.scan(conn, """SELECT g.generation_id FROM encounter_fact_generations g
            JOIN encounter_versions v ON v.version_id=g.version_id
            WHERE v.status='active' AND (g.status='pending' OR
                (g.status='running' AND g.lease_until<%s))"""+
            ('' if facts_enabled() else " AND (g.state_json::jsonb->>'his_mapping_preparation'='true' OR EXISTS (SELECT 1 FROM patient_record_structures s WHERE s.structure_id=g.structure_id AND "+maintenance.permission_sql("(s.state_json::jsonb->'facts_maintenance')",generation='g')+"))"), (time.time(),),
            key='generation_id', after=after, limit=jobs.JOB_LIMIT)


def claim(gid):
    with get_conn() as conn:
        row=fetch_one(conn,"""SELECT g.* FROM encounter_fact_generations g
            JOIN encounter_versions v ON v.version_id=g.version_id
            WHERE g.generation_id=%s AND v.status='active' FOR UPDATE OF g SKIP LOCKED""",(gid,))
        if not row: return None
        if (json.loads(row['state_json']).get('supplement_revision') and row['status']=='running'
                and row['lease_until']<time.time()):
            from app.services.patient_record_his_supplement import recover_interrupted
            recover_interrupted(conn,row);conn.commit();return None
        execute(conn,"""UPDATE encounter_fact_generations SET
            status=CASE WHEN attempts>=3 THEN 'failed' ELSE 'pending' END,
            lease_token=NULL,error_code='FACT_WORKER_INTERRUPTED',updated_at=%s
            WHERE generation_id=%s AND status='running' AND lease_until<%s""",
            (utc_now_iso(),gid,time.time()))
        row=fetch_one(conn,"""UPDATE encounter_fact_generations SET status='running',lease_token=%s,lease_until=%s,
            attempts=attempts+1,updated_at=%s WHERE generation_id=%s AND status='pending' RETURNING *""",
            (uuid.uuid4().hex,time.time()+parsing.LEASE_SECONDS,utc_now_iso(),gid))
        conn.commit(); return row


def publish(job,work_results=None,cache=None,*,finalize=True):
    with get_conn() as conn:
        fetch_one(conn,'SELECT parse_run_id FROM document_parse_runs WHERE parse_run_id=%s FOR UPDATE',(job['parse_run_id'],))
        version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s FOR UPDATE',(job['version_id'],))
        if json.loads(job['state_json']).get(maintenance.KEY):
            fetch_one(conn,'SELECT structure_id FROM patient_record_structures WHERE structure_id=%s FOR UPDATE',(job['structure_id'],))
        current=fetch_one(conn,"""SELECT * FROM encounter_fact_generations WHERE generation_id=%s AND status='running'
            AND lease_token=%s AND lease_until>%s FOR UPDATE""",(job['generation_id'],job['lease_token'],time.time()))
        if not current: return False
        def commit_if_leased():
            # Locks fence other owners; elapsed time must also fence a long
            # validation/publication transaction before it becomes durable.
            if current['lease_until']<=time.time():
                conn.rollback(); return False
            conn.commit(); return True
        if json.loads(job['state_json']).get(maintenance.KEY) and not maintenance.generation_permit(conn,current):
            maintenance.transition(conn,current,'superseded')
            execute(conn,"UPDATE encounter_fact_generations SET status='superseded',lease_token=NULL WHERE generation_id=%s",(job['generation_id'],))
            commit_if_leased();return False
        _,digest,_=manifest(conn,version,pinned=json.loads(job['snapshot_json']))
        if version['status']!='active' or digest!=job['input_hash']:
            maintenance.transition(conn,current,'superseded')
            execute(conn,"UPDATE encounter_fact_generations SET status='superseded',lease_token=NULL WHERE generation_id=%s",(job['generation_id'],))
            commit_if_leased(); return False
        # Every checkpoint is fenced; only the final checkpoint releases the
        # lease. Model threads never write results themselves.
        if isinstance(work_results,tuple): work_results=[work_results]
        for index,result in work_results or []:
            # Transient failures stay pending until the third attempt; only then is the gap recorded.
            execute(conn,"""UPDATE encounter_fact_work_items SET
                status=CASE WHEN %s AND attempts+1<%s THEN 'pending' ELSE %s END,
                result_json=%s,attempts=attempts+1,error_code=%s
                WHERE generation_id=%s AND work_index=%s AND status='pending'""",
                (bool(result.get('retryable')),WORK_ATTEMPTS,result['status'],facts.encode(result),
                 next((o['reason_code'] for o in result['outcomes'] if o['reason_code'] and o['status']!='no_fact'),None),job['generation_id'],index))
        if not finalize:
            execute(conn,'UPDATE encounter_fact_generations SET state_json=%s,updated_at=%s WHERE generation_id=%s',
                    (facts.encode({**json.loads(current['state_json']),'maps':cache or {}}),utc_now_iso(),job['generation_id']))
            return commit_if_leased()
        rows=fetch_all(conn,'SELECT * FROM encounter_fact_work_items WHERE generation_id=%s ORDER BY work_index',(job['generation_id'],))
        complete=all(r['status']!='pending' for r in rows)
        if complete:
            snapshot=json.loads(current['snapshot_json']); work=facts.build_work(snapshot)
            if [facts.encode(w) for w in work]!=[r['input_json'] for r in rows]: raise ValueError('COVERAGE_INVALID')
            results=[json.loads(r['result_json']) for r in rows]
            # Revalidate before computing coverage/review receipts. One rejected
            # candidate must not roll back verified siblings or the generation.
            checked_entries=[]
            for w,result in zip(work,results):
                checked_entries.extend(facts.revalidate_result(w,result))
                if result.get('revalidation_failures'):
                    execute(conn,"""UPDATE encounter_fact_work_items SET status=%s,result_json=%s,error_code=%s
                        WHERE generation_id=%s AND work_index=%s""",
                        (result['status'],facts.encode(result),result['revalidation_failures'][0]['reason_code'],
                         job['generation_id'],w['work_index']))
            coverage=facts.coverage(work,results)
            if snapshot.get('source_kind')=='mda_medcase':
                from app.services.patient_record_his_mapping import attach_daily_rows
                coverage.update(source_kind='mda_medcase',expected_detail_count=snapshot['expected_detail_count'],
                    accounted_details=len(snapshot['details']),daily_decisions=attach_daily_rows(snapshot['details']),
                    processing_mode=snapshot['processing_mode'],hospital_completeness='not_established')
            from app.services.patient_record_fact_items import review_failures
            failures=review_failures(results)
            failures += [{'page_no':p,'reason_code':'PAGE_PARSE_FAILED','message':facts.REASONS['PAGE_PARSE_FAILED']} for p in snapshot['failed_pages']]
            for occurrence,f in facts.merge_identity_facts(checked_entries):
                execute(conn,'INSERT INTO encounter_facts (generation_id,occurrence_id,fact_id,dimension,quality,payload_json) VALUES(%s,%s,%s,%s,%s,%s)',
                        (job['generation_id'],occurrence,f['fact_id'],f['dimension'],f['quality'],facts.encode({k:v for k,v in f.items() if k not in {'source','sources'}})))
                for source_index,source in enumerate(f['sources']):
                    source={**source,'source_id':facts.digest([job['generation_id'],occurrence,source_index]),
                            'version_id':job['version_id'],'parse_run_id':job['parse_run_id']}
                    execute(conn,'INSERT INTO encounter_fact_sources (generation_id,occurrence_id,source_index,source_id,unit_id,page_no,row_no,document_id,payload_json) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                        (job['generation_id'],occurrence,source_index,source['source_id'],source['unit_id'],source['page_no'],source['row_no'],source['document_id'],facts.encode(source)))
            execute(conn,"""UPDATE encounter_fact_generations SET status='superseded' WHERE generation_id=%s
                AND generation_id<>%s""",(version['current_fact_generation_id'],job['generation_id']))
            execute(conn,'UPDATE encounter_versions SET current_fact_generation_id=%s WHERE version_id=%s',
                    (job['generation_id'],job['version_id']))
            execute(conn,'UPDATE encounter_fact_generations SET coverage_json=%s,failures_json=%s WHERE generation_id=%s',
                    (facts.encode(coverage),facts.encode(failures),job['generation_id']))
        execute(conn,"""UPDATE encounter_fact_generations SET status=%s,state_json=%s,attempts=0,error_code=NULL,
            lease_token=NULL,updated_at=%s WHERE generation_id=%s""",
            ('published' if complete else 'pending',facts.encode({**json.loads(current['state_json']),'maps':cache or {}}),utc_now_iso(),job['generation_id']))
        maintenance.transition(conn,current,'completed' if complete else 'pending')
        return commit_if_leased()


def process_step(gid):
    started=time.monotonic()
    job=claim(gid)
    if not job: return
    with get_conn() as conn:
        allowed=maintenance.generation_permit(conn,job)
        if json.loads(job['state_json']).get(maintenance.KEY) and not allowed:
            fetch_one(conn,'SELECT structure_id FROM patient_record_structures WHERE structure_id=%s FOR UPDATE',(job['structure_id'],))
            maintenance.transition(conn,job,'superseded')
            execute(conn,"UPDATE encounter_fact_generations SET status='superseded',lease_token=NULL WHERE generation_id=%s AND lease_token=%s",(gid,job['lease_token']))
            conn.commit();return
    if not facts_enabled() and not json.loads(job['state_json']).get('his_mapping_preparation') and not allowed:
        # Paused: hand the lease back unconsumed; model work (incl. narrative) waits.
        with get_conn() as conn:
            execute(conn,"""UPDATE encounter_fact_generations SET status='pending',attempts=attempts-1,lease_token=NULL
                WHERE generation_id=%s AND lease_token=%s AND status='running'""",(gid,job['lease_token']))
            conn.commit()
        return
    try:
        if json.loads(job['state_json']).get('supplement_revision'):
            from app.services.patient_record_his_supplement import process
            process(job,get_conn,manifest,call_model)
            return
        with get_conn() as conn:
            if json.loads(job['state_json']).get('his_mapping_preparation'):
                version=jobs.locked_version(conn,job['version_id'])
                if not version:
                    # A busy version has not consumed mapping work.
                    execute(conn,"UPDATE encounter_fact_generations SET status='pending',attempts=attempts-1,lease_token=NULL WHERE generation_id=%s AND lease_token=%s",(gid,job['lease_token']))
                    conn.commit();return
                leased=fetch_one(conn,"SELECT generation_id FROM encounter_fact_generations WHERE generation_id=%s AND lease_token=%s AND status='running' AND lease_until>%s FOR UPDATE SKIP LOCKED",(gid,job['lease_token'],time.time()))
                if not leased:return
                if not schedule(conn,version,preparation=job):raise ValueError('COVERAGE_INVALID')
                execute(conn,'UPDATE encounter_fact_generations SET lease_token=NULL WHERE generation_id=%s',(gid,))
                # Publication, facts and pointer must all roll back on expiry.
                if job['lease_until']<=time.time():raise ValueError('FACT_WORKER_INTERRUPTED')
                conn.commit();return
            version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s',(job['version_id'],))
            _,digest,_=manifest(conn,version,pinned=json.loads(job['snapshot_json']))
            if digest!=job['input_hash']:
                execute(conn,"UPDATE encounter_fact_generations SET status='superseded',lease_token=NULL WHERE generation_id=%s AND lease_token=%s",(gid,job['lease_token']))
                schedule(conn,version); conn.commit(); return
            works=fetch_all(conn,"SELECT * FROM encounter_fact_work_items WHERE generation_id=%s AND status='pending' ORDER BY work_index",(gid,))
            frozen=json.loads(job['snapshot_json'])
            if frozen.get('source_kind')=='mda_medcase':
                expected={w['work_index']:facts.encode(w) for w in facts.build_work(frozen)}
                if any(expected.get(w['work_index'])!=w['input_json'] for w in works):
                    raise ValueError('COVERAGE_INVALID')
            policy=parsing.processing_policy(conn)
        cache=json.loads(job['state_json']).get('maps',{})
        settings=get_settings()
        deadline=min(started+settings.patient_record_fact_run_seconds,started+JOB_SECONDS-60,
                     time.monotonic()+max(0,job['lease_until']-time.time()-60))
        completed=Queue(); stop=Event(); quota_stop={}; active=0; remaining=iter(works)
        # Daemon threads cannot keep the isolated arq child alive after its soft
        # deadline. Only this coordinator writes DB/cache; late results are ignored.
        # Each work item has at most one synchronous model call in flight.
        def run(work,local_cache):
            def bounded_call(*args,**kwargs):
                if quota_stop: raise quota_stop['error']
                if stop.is_set() or time.monotonic()>=deadline: raise TimeoutError('fact deadline')
                return call_model(*args,**kwargs)
            try:
                model_call=bounded_call
                if settings.patient_record_fact_record_calls:
                    from app.services.patient_record_facts_replay import Recorder
                    path=Path(settings.storage_root)/'patient_record_facts'/gid/'calls.jsonl'
                    model_call=Recorder(path,bounded_call,work['work_index'])
                result=facts.advance(json.loads(work['input_json']),local_cache,job['version_id'],policy,model_call)
                completed.put((work['work_index'],result,local_cache,None))
            except Exception as exc:
                if find_quota_error(exc):
                    quota_stop['error']=find_quota_error(exc)
                    stop.set()
                completed.put((work['work_index'],None,local_cache,exc))
        def launch():
            nonlocal active
            if stop.is_set() or time.monotonic()>=deadline: return False
            work=next(remaining,None)
            if work is None: return False
            Thread(target=run,args=(work,dict(cache)),daemon=True).start()
            active+=1; return True
        try:
            for _ in range(settings.patient_record_fact_concurrency):
                if not launch(): break
            while active:
                budget=deadline-time.monotonic()
                if budget<=0: break
                try: index,result,local_cache,error=completed.get(timeout=min(budget,1))
                except Empty: continue
                active-=1
                if quota_stop: raise quota_stop['error']
                if error: raise error
                cache.update(local_cache)
                if not publish(job,[(index,result)],cache,finalize=False): return
                launch()
        finally:
            stop.set()
        # Do not wait for slow network calls. Uncommitted items retain pending
        # status and zero extra attempts, and are picked up by the next lease.
        if quota_stop: raise quota_stop['error']
        publish(job,cache=cache)

    except Exception as exc:
        if json.loads(job['state_json']).get('supplement_revision'):
            from app.services.patient_record_his_supplement import failed_state, _leased
            with get_conn() as conn:
                live=_leased(conn,job)
                if live:
                    state=json.loads(live['state_json']);code=failed_state(state,job['attempts'],exc=exc)
                    execute(conn,"""UPDATE encounter_fact_generations SET status='failed',state_json=%s,
                        error_code=%s,lease_token=NULL,updated_at=%s WHERE generation_id=%s""",
                        (facts.encode(state),code,utc_now_iso(),gid))
                    conn.commit()
            return
        # Configuration errors fail at once (the published batch stays current);
        # other step errors retry, since claim counts consecutive attempts.
        quota_error=find_quota_error(exc)
        code=QUOTA_CODE if quota_error else facts.safe_error(exc)
        terminal=quota_error is not None or code in facts.CONFIG_ERRORS or job['attempts']>=WORK_ATTEMPTS
        with get_conn() as conn:
            if json.loads(job['state_json']).get(maintenance.KEY):
                fetch_one(conn,'SELECT structure_id FROM patient_record_structures WHERE structure_id=%s FOR UPDATE',(job['structure_id'],))
                leased=fetch_one(conn,"SELECT generation_id FROM encounter_fact_generations WHERE generation_id=%s AND lease_token=%s AND status='running' AND lease_until>%s FOR UPDATE",(gid,job['lease_token'],time.time()))
                if not leased:return
                maintenance.transition(conn,job,'failed' if terminal else 'pending',code)
            execute(conn,"""UPDATE encounter_fact_generations SET status=%s,error_code=%s,lease_token=NULL,updated_at=%s
                WHERE generation_id=%s AND lease_token=%s AND status='running' AND lease_until>%s""",
                ('failed' if terminal else 'pending',code,utc_now_iso(),gid,job['lease_token'],time.time()))
            conn.commit()


def progress(conn,run):
    version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE parse_run_id=%s',(run,))
    availability=current_selection(conn,version,{'parse_run_id':run},light=True) if version else {}
    if availability.get('reason')=='stale_structure':
        state=availability['maintenance_status']
        status='pending' if state=='requested' else 'paused' if state in ('cancelled','superseded') else 'not_started' if state=='required' else state
        counts=dict(completed=0,total=0,failed=0)
        target=structures.readable_row(conn,version['version_id'],run)
        receipt=maintenance.request(target)
        if receipt and receipt.get('generation_id'):
            counts=fetch_one(conn,"""SELECT count(*) AS total,count(*) FILTER(WHERE status<>'pending') AS completed,
                count(*) FILTER(WHERE status='failed') AS failed FROM encounter_fact_work_items WHERE generation_id=%s""",(receipt['generation_id'],))
        return {'status':status,'label':'用药整理',**counts,**{k:v for k,v in availability.items() if k!='generation'}}
    row=fetch_one(conn,"""SELECT g.* FROM encounter_fact_generations g JOIN encounter_versions v ON v.version_id=g.version_id
        WHERE v.parse_run_id=%s AND g.parse_run_id=%s AND g.status<>'superseded' ORDER BY g.created_at DESC LIMIT 1""",(run,run))
    # Paused; a queued HIS rule mapping still runs and keeps its real status.
    if not facts_enabled() and (not row or (row['status']!='published'
            and not json.loads(row['state_json'] or '{}').get('his_mapping_preparation'))):
        return {'status':'paused','label':'整理分类信息（已暂停）','completed':0,'total':0,'failed':0}
    if not row: return {'status':'not_started','label':'整理分类信息','completed':0,'total':0,'failed':0}
    counts=fetch_one(conn,"""SELECT count(*) AS total,count(*) FILTER(WHERE status<>'pending') AS completed,
        count(*) FILTER(WHERE status='failed') AS failed FROM encounter_fact_work_items WHERE generation_id=%s""",(row['generation_id'],))
    coverage=json.loads(row['coverage_json'] or '{}')
    if coverage.get('mapping_version')=='mda-structured-facts/v2' and not coverage.get('narrative_supplement'):
        counts={'total':coverage['expected_detail_count'],'completed':coverage['accounted_details'],'failed':0}
    return {'status':row['status'],'label':'整理分类信息','error_code':row['error_code'],**counts}


def current(conn,version,run,*,light=False):
    # No pointer, no query (lists of huge records must not touch the DB for facts).
    if not version.get('current_fact_generation_id'): return None
    # light: lists/progress must not load the large snapshot_json column.
    columns='generation_id,version_id,parse_run_id,structure_id,status' if light else '*'
    return fetch_one(conn,"SELECT "+columns+""" FROM encounter_fact_generations WHERE generation_id=%s AND version_id=%s
        AND parse_run_id=%s AND status='published'""",(version.get('current_fact_generation_id'),version['version_id'],run['parse_run_id']))


def current_for_run(conn, version, run):
    """Only published facts for the selected version's current completed structure."""
    return current_selection(conn,version,run)['generation']


def current_selection(conn,version,run,*,directory=None,structure=_SELECT_STRUCTURE,light=False):
    """Bind facts to THIS selected directory, never a second directory lookup.

    No new locks: publication uses parse -> structure while callers may already
    hold a version lock. A final complete-row check catches a concurrent switch.
    """
    if structure is _SELECT_STRUCTURE and directory is not None:
        items=directory.get('items') or []
        sid=directory.get('structure_id') or next((d['document_id'].split(':')[0] for d in items),None)
        if any(not d['document_id'].startswith((sid or '')+':') for d in items):
            raise ValueError('medication_generation_scope_mismatch')
        structure=fetch_one(conn,"SELECT * FROM patient_record_structures WHERE structure_id=%s AND version_id=%s AND parse_run_id=%s AND status='complete'",
            (sid,version['version_id'],run['parse_run_id'])) if sid else None
        if sid and not structure: raise ValueError('PATIENT_RECORD_CONTENT_CHANGED_RETRY')
    generation=current(conn,version,run,light=light)
    result=dict(generation=None)
    if directory is not None and structure and not fetch_one(conn,"SELECT structure_id FROM patient_record_structures WHERE structure_id=%s AND status='complete'",(structure['structure_id'],)):
        raise ValueError('PATIENT_RECORD_CONTENT_CHANGED_RETRY')
    if not generation:return result
    if generation['version_id']!=version['version_id'] or generation['parse_run_id']!=run['parse_run_id']:
        raise ValueError('medication_generation_scope_mismatch')
    if structure is _SELECT_STRUCTURE:
        # Like the original current_for_run: no generation, no directory lookup.
        # readable_row may hash a large snapshot manifest; lists must not pay it.
        structure=structures.readable_row(conn,version['version_id'],run['parse_run_id'])
    if not structure or structure['status']!='complete': return result
    if generation['structure_id']==structure['structure_id']:
        if generation['status']=='published':result['generation']=generation
        return result
    old=fetch_one(conn,"SELECT structure_id FROM patient_record_structures WHERE structure_id=%s AND version_id=%s AND parse_run_id=%s AND status='superseded'",
        (generation['structure_id'],version['version_id'],run['parse_run_id']))
    if not old: raise ValueError('medication_generation_scope_mismatch')
    return {**result,**maintenance.view(conn,structure)}


def validate_frozen(conn,context):
    """Reject an old mixed tuple; never rewrite consistent historical bindings."""
    sid=context.get('structure_id')
    if context.get('directory',{}).get('structure_id',sid)!=sid:
        raise ValueError('medication_generation_scope_mismatch')
    if sid and any(not d['document_id'].startswith(sid+':') for d in context.get('directory',{}).get('items',[])):
        raise ValueError('medication_generation_scope_mismatch')
    if not context.get('generation_id'):return
    row=fetch_one(conn,"""SELECT structure_id FROM encounter_fact_generations WHERE generation_id=%s
        AND version_id=%s AND parse_run_id=%s AND structure_id=%s AND status IN ('published','superseded')""",
        (context['generation_id'],context['version_id'],context['parse_run_id'],sid))
    if not row:raise ValueError('medication_generation_scope_mismatch')


def summary(conn,version,run):
    availability=current_selection(conn,version,run)
    row=availability['generation']
    counts={d:{'count':0,'needs_review':0} for d in DIMENSIONS}
    if row:
        for r in fetch_all(conn,"""SELECT dimension,count(*) AS count,count(*) FILTER(WHERE quality='needs_review') AS needs_review
            FROM encounter_facts WHERE generation_id=%s GROUP BY dimension""",(row['generation_id'],)):
            counts[r['dimension']]={k:r[k] for k in ('count','needs_review')}
    stage=progress(conn,run['parse_run_id'])
    failures=json.loads(row['failures_json']) if row else []
    if stage.get('error_code'):
        failures=failures+[{'page_no':None,'reason_code':stage['error_code'],
                           'message':QUOTA_MESSAGE if stage['error_code']==QUOTA_CODE else facts.REASONS.get(stage['error_code'],'整理失败，请查看原件')} ]
    extra={}
    if version.get('source_kind')=='mda_medcase':
        mode=version['source_metadata_json']['processing_mode']
        narrative_status=('not_started' if mode=='readable_only' else
                          'partial' if stage['status']=='failed' or (stage['status']=='published' and stage['failed']) else
                          'complete' if stage['status']=='published' else 'running')
        extra=dict(source_kind='mda_medcase',processing_mode=mode,narrative_status=narrative_status,
                   can_organize_narrative=version['status']=='active' and run['parse_status']=='success'
                       and (mode=='readable_only' or stage['status']=='failed' or
                            (stage['status']=='published' and stage['failed']>0)))
        deterministic=bool(row and json.loads(row['snapshot_json']).get('mapping_version')=='mda-structured-facts/v2')
        if deterministic:
            from app.services.patient_record_snapshots import load_snapshot
            load_snapshot(conn,version)
            extra['can_organize_narrative']=False
            coverage=json.loads(row['coverage_json'])
            extra['narrative_status']=coverage.get('narrative_status',
                'partial' if stage['status']=='failed' else 'running' if stage['status'] in ('pending','running') else 'not_started')
            if extra['narrative_status']=='not_started':
                from app.services.patient_record_his_supplement import REVISION
                skipped=fetch_one(conn,"""SELECT generation_id FROM encounter_fact_generations
                    WHERE version_id=%s AND structure_id=%s AND state_json::jsonb->>'supplement_revision'=%s
                    AND state_json::jsonb->>'decision'='no_missing_dimensions_or_narrative'""",
                    (version['version_id'],row['structure_id'],REVISION))
                if skipped:extra['narrative_status']='complete'
        if not facts_enabled(): extra['can_organize_narrative']=False
        if row and version.get('encounter_id') and not deterministic:
            from app.services.patient_record_medication_service import compute_medication_list
            from app.services.patient_record_medication_projection import catalog_from_text
            frozen=json.loads(row['snapshot_json'])
            manifest(conn,version,pinned=frozen) # Verify original/unit/directory, without following fact pointers.
            values=list_facts(conn,version,run,'medication_order',page_size=100000,generation_id=row['generation_id'])['items']
            root=Path(__file__).resolve().parents[1]/'retrieval/linearrag/resources'
            catalog=catalog_from_text((root/'drug_names.txt').read_text(),(root/'drug_aliases.txt').read_text())
            frozen.update(encounter_id=version['encounter_id'],file_sha256=version['file_sha256'],generation_id=row['generation_id'],
                facts=values,facts_status='published',fact_coverage=json.loads(row['coverage_json']),fact_failures=failures,page_count=None)
            extra['medications']=compute_medication_list(frozen,catalog)
    return {**extra,**{k:v for k,v in availability.items() if k!='generation'},'dimensions':counts,'facts':stage,
            'batch_status':row['status'] if row else None,'coverage':json.loads(row['coverage_json']) if row else None,
            'failures':failures,'has_published':bool(row)}


def run_ready(conn,version,run):
    """Published facts, or (paused) a complete directory: original-only skills can run."""
    if current_for_run(conn,version,run): return True
    if facts_enabled(): return False
    if version.get('source_kind')=='mda_medcase':
        from app.services.patient_record_snapshots import snapshot_readiness
        return run['parse_status']=='success' and snapshot_readiness(conn,version)
    row=structures.readable_row(conn,version['version_id'],run['parse_run_id'])
    return bool(row and row['status']=='complete')


def list_facts(conn,version,run,dimension=None,page=1,needs_review_only=False,page_size=50,*,generation_id=None):
    row = (fetch_one(conn, """SELECT * FROM encounter_fact_generations WHERE generation_id=%s
        AND version_id=%s AND parse_run_id=%s AND status IN ('published','superseded')""",
        (generation_id,version['version_id'],run['parse_run_id'])) if generation_id else current_for_run(conn,version,run))
    if generation_id and not row:
        raise ValueError('PATIENT_RECORD_GENERATION_CHANGED')
    if not row: return {'items':[],'total':None,'status':'classification_unavailable','page':page,'page_size':page_size,**summary(conn,version,run)}
    where='f.generation_id=%s'; args=[row['generation_id']]
    if dimension: where+=' AND f.dimension=%s'; args.append(dimension)
    if needs_review_only: where+=" AND f.quality='needs_review'"
    counts = fetch_one(conn, "SELECT count(*) AS total, count(*) FILTER (WHERE f.quality='needs_review') AS needs_review_total"
                      " FROM encounter_facts f WHERE "+where, tuple(args))
    rows=fetch_all(conn,"""SELECT f.occurrence_id,f.payload_json,(SELECT json_agg(t.payload_json ORDER BY t.source_index) FROM encounter_fact_sources t
            WHERE t.generation_id=f.generation_id AND t.occurrence_id=f.occurrence_id) AS source_json FROM encounter_facts f
        JOIN encounter_fact_sources s USING(generation_id,occurrence_id) WHERE s.source_index=0 AND """+where+
        (" ORDER BY (SELECT u.order_index FROM document_content_units u WHERE u.parse_run_id=(s.payload_json::jsonb->>'parse_run_id') AND u.unit_id=s.unit_id),s.row_no NULLS FIRST,f.occurrence_id LIMIT %s OFFSET %s" if version.get('source_kind')=='mda_medcase' else ' ORDER BY s.page_no,s.unit_id,s.row_no NULLS FIRST,f.occurrence_id LIMIT %s OFFSET %s'),tuple(args+[page_size,(page-1)*page_size]))
    items=[]
    for r in rows:
        item=json.loads(r['payload_json'])
        if generation_id: item['occurrence_id']=r['occurrence_id']
        item['sources']=[json.loads(x) for x in r['source_json']]
        if item['dimension']=='lab_result':
            fields=item['fields']; normalized=item['normalized']
            item['timeline']={'group_key':[fields['name'],fields['unit']] if fields.get('unit') else None,
                              'time':normalized.get('sampling_time') or normalized.get('report_time'),
                              'unknown_time':not (normalized.get('sampling_time') or normalized.get('report_time'))}
        items.append(item)
    return {'items':items, **counts, 'page':page,'page_size':page_size}


async def run_facts(ctx,gid):
    await jobs.run_child(process_step,(gid,),seconds=ctx.get('record_job_seconds',JOB_SECONDS))


def pending_narrative_versions(*,after=''):
    from app.services.patient_record_his_supplement import pending_versions
    return pending_versions(get_conn,after=after)


async def dispatch(ctx):
    for scan,cursor,key,function,prefix in (
        (pending_versions,'facts_versions_after','version_id','run_schedule_facts','patient-facts-schedule:'),
        (pending_narrative_versions,'facts_narrative_after','version_id','run_schedule_facts','patient-facts-schedule:'),
        (pending,'facts_generations_after','generation_id','run_facts','patient-facts:')):
        if scan is pending_narrative_versions and not facts_enabled(): continue  # Paused: no narrative model work.
        try:
            await jobs.enqueue_scan(ctx,scan,cursor=cursor,key=key,function=function,queue=QUEUE,prefix=prefix)
        except UndefinedTable:
            # Bootstrap without these tables remains a silent no-op per scan.
            continue
        except DatabaseError as exc:
            # Exception bodies may contain SQL parameters; log metadata only.
            logging.getLogger(__name__).warning('Fact dispatch scan skipped: scan=%s error_type=%s sqlstate=%s',
                cursor,type(exc).__name__,exc.sqlstate)


def main():
    import argparse
    parser=argparse.ArgumentParser(description='Process exact-model facts for an existing version; no OCR.')
    parser.add_argument('--version',required=True); parser.add_argument('--once',action='store_true')
    args=parser.parse_args()
    with get_conn() as conn:
        gid=schedule_version(conn,args.version); conn.commit()
    if not gid: raise SystemExit('Document directory is not complete')
    while True:
        # The CLI uses the same process boundary: unfinished network calls must
        # be gone before starting another lease in this invocation.
        asyncio.run(run_facts({},gid))
        with get_conn() as conn:
            row=fetch_one(conn,'SELECT status,error_code FROM encounter_fact_generations WHERE generation_id=%s',(gid,))
        if args.once or row['status']!='pending':
            print(facts.encode(row)); return

if __name__=='__main__': main()


def resume_quota(conn, version, run):
    """Resume this exact generation; keep successes and all pending work."""
    if version['status'] != 'active': raise ValueError('PATIENT_RECORD_VERSION_VOIDED')
    target=structures.readable_row(conn,version['version_id'],run['parse_run_id'])
    receipt=maintenance.request(target)
    if receipt and maintenance.verified(conn,version,target,receipt,active=False) and receipt.get('generation_id'):
        generation=fetch_one(conn,'SELECT status,error_code FROM encounter_fact_generations WHERE generation_id=%s',(receipt['generation_id'],))
        if generation and generation['status']=='failed' and generation['error_code']==QUOTA_CODE and receipt['status']!='cancelled':
            maintenance.control(conn,version['version_id'],receipt['request_id'],action='resume',origin=receipt['origin'])
            conn.commit();return {'resumed':True}
    if not facts_enabled(): return {'resumed': False, 'paused': True}
    row=fetch_one(conn,"""UPDATE encounter_fact_generations SET status='pending',attempts=0,
        error_code=NULL,lease_token=NULL,updated_at=%s WHERE version_id=%s AND parse_run_id=%s
        AND status='failed' AND error_code=%s RETURNING generation_id""",
        (utc_now_iso(),version['version_id'],run['parse_run_id'],QUOTA_CODE))
    conn.commit()
    return {'resumed': bool(row)}
