"""Read colleague-owned rows; freeze private versions and fenced transcription jobs.

No PDF/OCR, model, KB, structure, fact or index work is scheduled in batch 1.
"""
from __future__ import annotations
import asyncio
import base64
from datetime import date, datetime
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import uuid

from fastapi import HTTPException
from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, utc_now_iso, get_conn
from app.core.private_file_sources import PATIENT_RECORD_SNAPSHOT
from app.core.storage import require_local_path
from app.schemas.patient_record_snapshots import (
    MAPPING_VERSION, SEGMENT_VERSION, SnapshotPayload, SourceLocator, normalized_rows,
)
from app.services.patient_record_processing import file_hash, LEASE_SECONDS

STRATEGY = 'snapshot_transcription/v1'
MAX_ATTEMPTS = 3


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def json_rows(value):
    """Freeze SQL scalar types in their lossless textual representation."""
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {k:json_rows(v) for k,v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_rows(v) for v in value]
    return value


def normalize_payload(raw, started, completed):
    raw = json_rows(raw)
    info, data = normalized_rows(raw)
    return SnapshotPayload.model_validate({
        'source': {'inst_id':info['inst_id'], 'source_record_key':info['id'], 'mc_code':info['mc_code'],
                   'source_read_started_at':started, 'source_read_completed_at':completed},
        'info':info, 'data':data, 'raw':raw})


def list_source_records(conn, actor_id, *, mc_code=None, visit_date=None, limit=50, offset=0):
    where, params = [], []
    if mc_code:
        where.append('i.mc_code=%s'); params.append(mc_code)
    if visit_date:
        where.append('i.visit_date=%s'); params.append(visit_date)
    predicate = ' AND '.join(where) or 'TRUE'
    total = fetch_one(conn, 'SELECT count(*) AS n FROM mda_medcase_info i WHERE '+predicate, tuple(params))['n']
    rows = fetch_all(conn, f"""SELECT i.id AS source_record_id,i.mc_code,i.visit_type,i.visit_date,
        (SELECT count(*) FROM mda_medcase_data d WHERE d.mcid=i.id) AS detail_count,
        (SELECT max(s.source_identity_json->>'read_completed_at') FROM patient_record_snapshot_imports s
         WHERE s.actor_id=%s AND s.version_id IS NOT NULL AND s.source_identity_json->>'source_record_key'=i.id
           AND s.source_identity_json->>'inst_id'=i.instid) AS last_read_at
        FROM mda_medcase_info i WHERE {predicate}
        ORDER BY i.visit_date DESC NULLS LAST,i.id LIMIT %s OFFSET %s""", (actor_id,*params,limit,offset))
    return {'items':json_rows(rows),'total':total}


def read_source(conn, source_id):
    """Own a complete read-only transaction; do not OR mcid with chart number."""
    conn.commit()
    try:
        execute(conn, 'SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        started = utc_now_iso()
        info = fetch_one(conn, 'SELECT * FROM mda_medcase_info WHERE id=%s', (source_id,))
        if not info:
            raise HTTPException(404, 'HIS_SOURCE_NOT_FOUND')
        rows = fetch_all(conn, 'SELECT * FROM mda_medcase_data WHERE mcid=%s ORDER BY id', (info['id'],))
        completed = utc_now_iso()
        raw = json_rows({'info':info,'data':rows})
        conn.commit()
        return raw, started, completed
    except Exception:
        conn.rollback()
        raise


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = encode(value).encode()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.snapshot-')
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(payload); out.flush(); os.fsync(out.fileno())
        if file_hash(tmp) != hashlib.sha256(payload).hexdigest():
            raise ValueError('SNAPSHOT_HASH_MISMATCH')
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return hashlib.sha256(payload).hexdigest()


def record_import_attempt(conn, actor_id, source_id, key):
    operation = str(uuid.uuid4())
    execute(conn, """INSERT INTO patient_record_snapshot_imports
        (operation_id,actor_id,idempotency_key,started_at,status,source_identity_json)
        VALUES(%s,%s,%s,%s,'started',%s::jsonb) ON CONFLICT(actor_id,idempotency_key) DO NOTHING""",
        (operation, actor_id, key, utc_now_iso(), encode({'source_record_key':source_id})))
    conn.commit()  # failed version transactions cannot erase this attempt
    row = fetch_one(conn, 'SELECT * FROM patient_record_snapshot_imports WHERE actor_id=%s AND idempotency_key=%s', (actor_id,key))
    conn.commit()
    if row['source_identity_json']['source_record_key'] != source_id:
        raise HTTPException(409, 'IDEMPOTENCY_KEY_REUSED')
    return row


def import_snapshot(conn, actor_id, source_id, key):
    if not key.strip() or len(key)>200:
        raise HTTPException(422, 'INVALID_IDEMPOTENCY_KEY')
    op = record_import_attempt(conn, actor_id, source_id, key.strip())
    saved = None
    try:
        raw, started, completed = read_source(conn, source_id)
        raw_hash = digest(raw)  # timestamps describing our read are excluded
        # Capture even rejected row sets: retries of an operation must use the same input.
        attempt = fetch_one(conn, 'SELECT * FROM patient_record_snapshot_imports WHERE operation_id=%s FOR UPDATE', (op['operation_id'],))
        if attempt['request_hash'] and attempt['request_hash'] != raw_hash:
            raise HTTPException(409, 'IDEMPOTENCY_KEY_REUSED')
        execute(conn, 'UPDATE patient_record_snapshot_imports SET request_hash=%s WHERE operation_id=%s', (raw_hash,op['operation_id']))
        conn.commit()
        payload = normalize_payload(raw, started, completed)
        identity = {'kind':'mda_medcase','inst_id':payload.source.inst_id,'source_record_key':source_id}
        # Serialize all reads of this source by this owner, including different keys.
        lock = int.from_bytes(hashlib.sha256(encode([actor_id,identity]).encode()).digest()[:8], 'big', signed=True)
        execute(conn, 'SELECT pg_advisory_xact_lock(%s)', (lock,))
        identity['read_completed_at']=completed
        op = fetch_one(conn, 'SELECT * FROM patient_record_snapshot_imports WHERE operation_id=%s FOR UPDATE', (op['operation_id'],))
        if op['request_hash'] and op['request_hash'] != raw_hash:
            raise HTTPException(409, 'IDEMPOTENCY_KEY_REUSED')
        if op['version_id']:
            # Retry never restores voided versions or creates another outbox.
            conn.commit()
            return operation_view(conn, op['operation_id'], actor_id)
        latest = fetch_one(conn, """SELECT * FROM encounter_versions WHERE uploaded_by=%s AND source_kind='mda_medcase'
            AND source_metadata_json->'source'->>'inst_id'=%s
            AND source_metadata_json->'source'->>'source_record_key'=%s
            ORDER BY created_at DESC,version_id DESC LIMIT 1""", (actor_id,payload.source.inst_id,source_id))
        metadata = {'source':payload.source.model_dump(), 'raw_sha256':raw_hash,
                    'mapping_version':MAPPING_VERSION,'segment_version':SEGMENT_VERSION,
                    'processing_mode':'readable_only','imported_at':utc_now_iso()}
        if latest and latest['source_metadata_json']['raw_sha256'] == raw_hash:
            version_id = latest['version_id']
            execute(conn, """UPDATE patient_record_snapshot_imports SET request_hash=%s,source_identity_json=%s::jsonb,
                version_id=%s,status='succeeded',completed_at=%s,error_code=NULL WHERE operation_id=%s""",
                (raw_hash,encode(identity),version_id,completed,op['operation_id']))
        else:
            version_id, document_id, file_id, run_id = [str(uuid.uuid4()) for _ in range(4)]
            saved = get_settings().storage_root/'patient_record_snapshots'/version_id/'original.json'
            original_hash = atomic_json(saved, raw)
            metadata.update(snapshot_sha256=original_hash,normalized_sha256=digest(payload.model_dump()))
            now = utc_now_iso()
            execute(conn, """INSERT INTO files(file_id,original_name,stored_path,storage_backend,storage_key,storage_status,
                file_sha256,file_size_bytes,uploaded_by,created_at,visibility_scope,owner_user_id,source_channel,lifecycle_status)
                VALUES(%s,'hospital-record.json',%s,'local',%s,'available',%s,%s,%s,%s,'user',%s,%s,'active')""",
                (file_id,str(saved),str(saved.relative_to(get_settings().storage_root)),original_hash,saved.stat().st_size,
                 actor_id,now,actor_id,PATIENT_RECORD_SNAPSHOT))
            execute(conn, "INSERT INTO documents(document_id,owner_kind,created_by,created_at) VALUES(%s,'encounter',%s,%s)", (document_id,actor_id,now))
            execute(conn, """INSERT INTO encounter_versions(version_id,document_id,file_id,file_sha256,uploaded_by,
                upload_sequence,idempotency_key,created_at,source_kind,source_metadata_json)
                VALUES(%s,%s,%s,%s,%s,1,%s,%s,'mda_medcase',%s::jsonb)""",
                (version_id,document_id,file_id,original_hash,actor_id,'his:'+op['operation_id'],now,encode(metadata)))
            execute(conn, """INSERT INTO document_parse_runs(parse_run_id,source_document_id,source_file_id,source_file_sha256,
                parse_strategy,parser_backend,parse_status,created_by,created_at,updated_at)
                VALUES(%s,%s,%s,%s,%s,'mda_snapshot_v1','queued',%s,%s,%s)""",
                (run_id,document_id,file_id,original_hash,STRATEGY,actor_id,now,now))
            execute(conn,'UPDATE encounter_versions SET parse_run_id=%s WHERE version_id=%s', (run_id,version_id))
            from app.services.patient_record_identity import snapshot_candidates
            result = snapshot_candidates(payload,version_id,original_hash)
            execute(conn,"""INSERT INTO encounter_identity_tasks(version_id,status,result_json,updated_at)
                VALUES(%s,%s,%s,%s)""", (version_id,result['status'],encode(result),now))
            execute(conn,"""UPDATE patient_record_snapshot_imports SET request_hash=%s,source_identity_json=%s::jsonb,
                version_id=%s,status='queued',completed_at=%s,error_code=NULL WHERE operation_id=%s""",
                (raw_hash,encode(identity),version_id,completed,op['operation_id']))
        conn.commit()
        saved = None  # committed assets must survive a subsequent response-read failure
        return operation_view(conn,op['operation_id'],actor_id)
    except Exception as exc:
        conn.rollback()
        if saved:
            saved.unlink(missing_ok=True)
        code = exc.detail if isinstance(exc,HTTPException) else 'HIS_READ_FAILED'
        # A conflicting retry must never overwrite a live/successful operation.
        if code != 'IDEMPOTENCY_KEY_REUSED':
            execute(conn,"""UPDATE patient_record_snapshot_imports SET status='failed',error_code=%s,completed_at=%s
                WHERE operation_id=%s AND version_id IS NULL AND status IN ('started','failed')""", (code,utc_now_iso(),op['operation_id']))
        conn.commit()
        if isinstance(exc,HTTPException):
            raise
        raise HTTPException(422,'HIS_READ_FAILED') from exc


def operation_view(conn, operation_id, actor_id, *, admin=False):
    row = fetch_one(conn,'SELECT * FROM patient_record_snapshot_imports WHERE operation_id=%s', (operation_id,))
    if not row or (not admin and row['actor_id'] != actor_id):
        raise HTTPException(404,'SNAPSHOT_OPERATION_NOT_FOUND')
    return {k:row[k] for k in ('operation_id','status','error_code','version_id','started_at','completed_at','attempts')}


def read_original(version):
    path = require_local_path(version)
    if file_hash(path) != version['file_sha256']:
        raise ValueError('SNAPSHOT_ORIGINAL_CORRUPT')
    raw = json.loads(path.read_text())
    meta = version['source_metadata_json']
    if digest(raw) != meta['raw_sha256']:
        raise ValueError('SNAPSHOT_ORIGINAL_CORRUPT')
    source = meta['source']
    payload = normalize_payload(raw,source['source_read_started_at'],source['source_read_completed_at'])
    if digest(payload.model_dump()) != meta['normalized_sha256']:
        raise ValueError('SNAPSHOT_NORMALIZED_CORRUPT')
    return payload


def segments(text, limit=4000):
    """Keep all code points, including whitespace and paragraph delimiters."""
    start = 0
    while start < len(text):
        end = min(start+limit,len(text))
        if end<len(text):
            boundary = text.rfind('\n',start,end)
            if boundary>=start:
                end=boundary+1
        yield start,end,text[start:end]
        start=end


def build_units(payload, version):
    units=[]
    for detail in payload.data:
        safe_id=base64.urlsafe_b64encode(detail['id'].encode()).decode().rstrip('=')
        for index,(start,end,text) in enumerate(segments(detail['data_content'])):
            uid=f'detail:{safe_id}:{index}'
            locator={'kind':'snapshot_detail','version_id':version['version_id'],'parse_run_id':version['parse_run_id'],
                     'snapshot_sha256':version['file_sha256'],'detail_id':detail['id'],'unit_id':uid,
                     'segment_index':index,'field':'data_content','start':0,'end':len(text),'detail_start':start,'detail_end':end}
            units.append({'unit_id':uid,'order_index':len(units),'unit_type':'text','full_text':text,
                          'page_no':None,'coordinates':None,'table_ref':None,
                          'source':{'method':'snapshot_text','locator':locator},
                          'content':{**{k:detail[k] for k in ('data_source','data_type','visit_date','source_order','decode_status')},
                                     'raw_metadata':{k:v for k,v in payload.raw['data'][detail['source_order']].items()
                                                     if k not in ('data_content','data_json','embedding')},
                                     'data_json':detail['data_json']}})
    return units


def build_manifest(payload, version, units):
    details=[]
    for detail in payload.data:
        selected=[u for u in units if u['source']['locator']['detail_id']==detail['id']]
        if ''.join(u['full_text'] for u in selected)!=detail['data_content']:
            raise ValueError('SNAPSHOT_COVERAGE_INVALID')
        details.append({'detail_id':detail['id'],'source_order':detail['source_order'],
                        'status':'transcribed' if selected else 'empty','text_sha256':hashlib.sha256(detail['data_content'].encode()).hexdigest(),
                        'decode_status':detail['decode_status'],'unit_ids':[u['unit_id'] for u in selected]})
    # Manifest does not embed its own hash; persisted units carry the artifact hash.
    return {'schema_version':'mda-manifest/v1','mapping_version':MAPPING_VERSION,'segment_version':SEGMENT_VERSION,
            'version_id':version['version_id'],'parse_run_id':version['parse_run_id'],'snapshot_sha256':version['file_sha256'],
            'completeness':payload.source.completeness,'detail_count':len(details),'unit_count':len(units),
            'empty_count':sum(d['status']=='empty' for d in details),'unreadable_count':0,'details':details,
            'units':[{'unit_id':u['unit_id'],'order_index':u['order_index'],
                      'text_sha256':hashlib.sha256(u['full_text'].encode()).hexdigest(),'locator':u['source']['locator'].copy()} for u in units]}


def pending_snapshots(conn):
    now=time.time()
    expired=fetch_all(conn,"SELECT * FROM patient_record_snapshot_imports WHERE status='running' AND lease_until<%s FOR UPDATE", (now,))
    for op in expired:
        exhausted=op['attempts']>=MAX_ATTEMPTS
        execute(conn,"""UPDATE patient_record_snapshot_imports SET status=%s,lease_token=NULL,error_code='SNAPSHOT_WORKER_INTERRUPTED'
            WHERE operation_id=%s""", ('failed' if exhausted else 'queued',op['operation_id']))
        if exhausted:
            execute(conn,"UPDATE document_parse_runs SET parse_status='failed',updated_at=%s WHERE parse_run_id=(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s)", (utc_now_iso(),op['version_id']))
    return fetch_all(conn,"SELECT operation_id FROM patient_record_snapshot_imports WHERE status='queued' ORDER BY started_at LIMIT 100")


def claim(conn, operation_id):
    return fetch_one(conn,"""UPDATE patient_record_snapshot_imports SET status='running',attempts=attempts+1,
        lease_token=%s,lease_until=%s,error_code=NULL WHERE operation_id=%s AND status='queued' AND attempts<%s RETURNING *""",
        (uuid.uuid4().hex,time.time()+LEASE_SECONDS,operation_id,MAX_ATTEMPTS))


def process_snapshot(conn, job, version, payload):
    units=build_units(payload,version)
    manifest=build_manifest(payload,version,units)
    # Lease-specific artifacts: an expired worker cannot replace published files.
    root=get_settings().storage_root/'patient_record_snapshots'/version['version_id']/job['lease_token']
    normalized=root/'normalized.json'; manifest_path=root/'manifest.json'
    normalized_hash=atomic_json(normalized,payload.model_dump()); manifest_hash=atomic_json(manifest_path,manifest)
    current=fetch_one(conn,"""SELECT * FROM patient_record_snapshot_imports WHERE operation_id=%s
        AND status='running' AND lease_token=%s AND lease_until>%s FOR UPDATE""", (job['operation_id'],job['lease_token'],time.time()))
    if not current:
        return False
    live=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s FOR UPDATE', (version['version_id'],))
    if (live['status']!='active' or live['source_kind']!='mda_medcase'
            or any(live[k]!=version[k] for k in ('file_sha256','parse_run_id','document_id','file_id'))):
        raise ValueError('SNAPSHOT_VERSION_CHANGED')
    read_original(version)  # check the private original again at publication
    for unit in units:
        unit['source']['locator']['manifest_sha256']=manifest_hash
        unit['source']['locator']=SourceLocator.model_validate(unit['source']['locator']).model_dump()
        execute(conn,"""INSERT INTO document_content_units(parse_run_id,unit_id,page_no,order_index,unit_type,full_text,
            table_ref_json,coordinates_json,quality_json,usage_restrictions_json,source_json,content_json)
            VALUES(%s,%s,NULL,%s,%s,%s,NULL,NULL,'{}','[]',%s,%s)""",
            (version['parse_run_id'],unit['unit_id'],unit['order_index'],unit['unit_type'],unit['full_text'],encode(unit['source']),encode(unit['content'])))
    paths={'normalized':{'path':str(normalized),'sha256':normalized_hash},'manifest':{'path':str(manifest_path),'sha256':manifest_hash}}
    execute(conn,"""UPDATE document_parse_runs SET parse_status='success',artifact_paths_json=%s,updated_at=%s
        WHERE parse_run_id=%s""", (encode(paths),utc_now_iso(),version['parse_run_id']))
    published=fetch_one(conn,"""UPDATE patient_record_snapshot_imports SET status='succeeded',completed_at=%s,lease_token=NULL,error_code=NULL
        WHERE operation_id=%s AND lease_token=%s AND status='running' AND lease_until>%s RETURNING operation_id""",
        (utc_now_iso(),job['operation_id'],job['lease_token'],time.time()))
    if not published:
        raise ValueError('SNAPSHOT_LEASE_EXPIRED')
    return True


def run_snapshot_sync(operation_id):
    with get_conn() as conn:
        job=claim(conn,operation_id)
        if not job:
            return
        execute(conn,"UPDATE document_parse_runs SET parse_status='running',updated_at=%s WHERE parse_run_id=(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s)",(utc_now_iso(),job['version_id']))
        conn.commit()
        try:
            version=fetch_one(conn,"""SELECT v.*,f.stored_path,f.storage_backend,f.storage_key FROM encounter_versions v
                JOIN files f ON f.file_id=v.file_id WHERE v.version_id=%s AND v.source_kind='mda_medcase'
                AND f.source_channel=%s""", (job['version_id'],PATIENT_RECORD_SNAPSHOT))
            payload=read_original(version)
            conn.commit()
            process_snapshot(conn,job,version,payload)
            conn.commit()
        except Exception:
            conn.rollback()
            exhausted=job['attempts']>=MAX_ATTEMPTS
            row=fetch_one(conn,"""UPDATE patient_record_snapshot_imports SET status=%s,error_code='SNAPSHOT_TRANSCRIPTION_FAILED',
                lease_token=NULL,completed_at=%s WHERE operation_id=%s AND status='running' AND lease_token=%s AND lease_until>%s RETURNING version_id""",
                ('failed' if exhausted else 'queued',utc_now_iso(),operation_id,job['lease_token'],time.time()))
            if row and exhausted:
                execute(conn,"UPDATE document_parse_runs SET parse_status='failed',updated_at=%s WHERE parse_run_id=(SELECT parse_run_id FROM encounter_versions WHERE version_id=%s)",(utc_now_iso(),row['version_id']))
            conn.commit()


async def run_snapshot(ctx, operation_id):
    await asyncio.to_thread(run_snapshot_sync,operation_id)


async def dispatch_snapshots(ctx):
    def pending():
        with get_conn() as conn:
            rows=pending_snapshots(conn); conn.commit(); return rows
    for row in await asyncio.to_thread(pending):
        await ctx['redis'].enqueue_job('run_snapshot',row['operation_id'],_queue_name='arq:patient_record_parse',_job_id='snapshot:'+row['operation_id'])


def retry_snapshot(conn,operation_id,actor_id,*,admin=False):
    operation_view(conn,operation_id,actor_id,admin=admin)
    op=fetch_one(conn,'SELECT * FROM patient_record_snapshot_imports WHERE operation_id=%s FOR UPDATE',(operation_id,))
    if op['status']!='failed' or not op['version_id']:
        raise HTTPException(409,'SNAPSHOT_RETRY_NOT_AVAILABLE')
    version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s FOR UPDATE',(op['version_id'],))
    if version['status']!='active':
        raise HTTPException(409,'SNAPSHOT_VERSION_VOIDED')
    execute(conn,"UPDATE patient_record_snapshot_imports SET status='queued',attempts=0,error_code=NULL,completed_at=NULL WHERE operation_id=%s",(operation_id,))
    execute(conn,"UPDATE document_parse_runs SET parse_status='queued',updated_at=%s WHERE parse_run_id=%s",(utc_now_iso(),version['parse_run_id']))
    return operation_view(conn,operation_id,actor_id,admin=admin)


def progress(conn,run):
    version=fetch_one(conn,'SELECT source_metadata_json FROM encounter_versions WHERE parse_run_id=%s',(run['parse_run_id'],))
    op=fetch_one(conn,"SELECT * FROM patient_record_snapshot_imports WHERE version_id=(SELECT version_id FROM encounter_versions WHERE parse_run_id=%s) AND request_hash IS NOT NULL ORDER BY started_at LIMIT 1",(run['parse_run_id'],))
    count=0; complete=run['parse_status']=='success'
    paths=json.loads(run['artifact_paths_json'] or '{}')
    if complete:
        item=paths['manifest']; path=Path(item['path'])
        if file_hash(path)!=item['sha256']:
            raise ValueError('SNAPSHOT_MANIFEST_CORRUPT')
        manifest=json.loads(path.read_text()); count=manifest['detail_count']
    else:
        info=fetch_one(conn,'SELECT f.* ,v.* FROM encounter_versions v JOIN files f ON f.file_id=v.file_id WHERE v.parse_run_id=%s',(run['parse_run_id'],))
        count=len(read_original(info).data)
    return {'source_kind':'mda_medcase','parse_run_id':run['parse_run_id'],'total_details':count,
            'processed_details':count if complete else 0,'unit_count':manifest['unit_count'] if complete else 0,
            'total_pages':0,'processed_pages':0,'success_pages':0,'failed_pages':0,'pending_pages':0,
            'low_confidence_pages':0,'needs_review_pages':0,'suspected_blank_pages':0,
            'operation_id':op['operation_id'],'operation_status':op['status'],'error_code':op['error_code'],
            'read_at':version['source_metadata_json']['source']['source_read_completed_at'],
            'recognition_status':'complete' if complete or run['parse_status']=='failed' else 'running',
            'stage':'transcribed' if complete else 'failed' if run['parse_status']=='failed' else 'received',
            'updated_at':run['updated_at'],'is_readable':False}
