"""Durable, fenced page batches for complete patient-record transcription.

No KB publication, retrieval filtering, identity dependency or whole-file job.
The page parser owns all recognition and grading decisions.
"""
from __future__ import annotations

import asyncio
from dataclasses import asdict, fields, is_dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import uuid

import fitz
from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso
from app.core.storage import require_local_path
from app.services import patient_record_pages as parser
from app.services.document_ir_repository_service import parse_run_dir
from app.services.patient_record_identity import _setting

QUEUE = 'arq:patient_record_parse'
LEASE_SECONDS = 960
JOB_SECONDS = 900
from app.services import patient_record_job_process as jobs

MAX_RETRIES = 2
TERMINAL = ('success', 'low_confidence', 'suspected_blank', 'failed')
SUCCESS = TERMINAL[:3]


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as f:
        for chunk in iter(lambda: f.read(1024*1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def processing_policy(conn):
    return _setting(conn, 'patient_record_processing_policy', {})


def _new_batch(conn, run, numbers, *, delay=0):
    execute(conn, """INSERT INTO patient_record_parse_batches
        (batch_id,parse_run_id,pages_json,status,available_at,updated_at)
        VALUES(%s,%s,%s,'pending',%s,%s)""",
        (str(uuid.uuid4()), run, encode(numbers), time.time()+delay, utc_now_iso()))


def schedule_parse(conn, version_id, total_pages):
    """Called inside the upload transaction; no OCR or queue availability needed."""
    version = fetch_one(conn, 'SELECT * FROM encounter_versions WHERE version_id=%s FOR UPDATE', (version_id,))
    if version['parse_run_id']:
        return version['parse_run_id']
    run, now = str(uuid.uuid4()), utc_now_iso()
    execute(conn, """INSERT INTO document_parse_runs(parse_run_id,source_document_id,source_file_id,
        source_file_sha256,parse_strategy,parse_status,created_by,created_at,updated_at)
        VALUES(%s,%s,%s,%s,'complete_transcription','queued',%s,%s,%s)""",
        (run, version['document_id'], version['file_id'], version['file_sha256'], version['uploaded_by'], now, now))
    execute(conn, 'UPDATE encounter_versions SET parse_run_id=%s WHERE version_id=%s', (run, version_id))
    for n in range(1, total_pages+1):
        execute(conn, 'INSERT INTO document_parse_pages(parse_run_id,page_no,updated_at) VALUES(%s,%s,%s)', (run,n,now))
    limit = min(parser.BATCH_MAX_PAGES, max(1, get_settings().vlm_ocr_max_pages))
    for start in range(1, total_pages+1, limit):
        _new_batch(conn, run, list(range(start, min(start+limit,total_pages+1))))
    return run


def _refresh_run(conn, run):
    rows = fetch_all(conn, 'SELECT status FROM document_parse_pages WHERE parse_run_id=%s', (run,))
    pending = any(r['status'] not in TERMINAL for r in rows)
    failures = sum(r['status']=='failed' for r in rows)
    status = 'running' if pending else ('failed' if failures==len(rows) else 'partial' if failures else 'success')
    execute(conn, 'UPDATE document_parse_runs SET parse_status=%s,updated_at=%s WHERE parse_run_id=%s', (status,utc_now_iso(),run))
    if not pending and rows:
        from app.services.patient_record_structure_storage import schedule_run
        schedule_run(conn, run)


def backfill_missing_parse_runs(conn, limit=5):
    """Uploads accepted before complete transcription existed get a parse run lazily.

    Without this, such versions stay readable only as originals and every progress,
    page and transcript read reports "not found". Unreadable originals are skipped
    here and surface through the normal original-access error path.
    """
    rows = fetch_all(conn, """SELECT v.version_id, f.* FROM encounter_versions v
        JOIN documents d ON d.document_id=v.document_id AND d.owner_kind='encounter'
        JOIN files f ON f.file_id=v.file_id AND f.source_channel='patient_record_upload'
        WHERE v.parse_run_id IS NULL AND v.status='active'
        ORDER BY v.created_at LIMIT %s""", (limit,))
    for row in rows:
        try:
            with fitz.open(str(require_local_path(row))) as pdf:
                total = len(pdf)
        except Exception:
            continue
        if total > 0:
            schedule_parse(conn, row['version_id'], total)


def pending_parse_versions(*, after=''):
    with jobs.dispatch_connection(get_conn) as conn:
        return jobs.scan(conn,"""SELECT v.version_id FROM encounter_versions v
            JOIN documents d ON d.document_id=v.document_id AND d.owner_kind='encounter'
            JOIN files f ON f.file_id=v.file_id AND f.source_channel='patient_record_upload'
            WHERE v.parse_run_id IS NULL AND v.status='active'""",key='version_id',after=after)


def prepare_parse_version(version_id):
    with get_conn() as conn:
        row=fetch_one(conn,"""SELECT v.version_id,f.* FROM encounter_versions v
            JOIN documents d ON d.document_id=v.document_id AND d.owner_kind='encounter'
            JOIN files f ON f.file_id=v.file_id AND f.source_channel='patient_record_upload'
            WHERE v.version_id=%s AND v.parse_run_id IS NULL AND v.status='active'
            FOR UPDATE OF v SKIP LOCKED""",(version_id,))
        if not row: return
        with fitz.open(str(require_local_path(row))) as pdf:
            total=len(pdf)
        if total>0: schedule_parse(conn,version_id,total)
        conn.commit()


async def run_schedule_parse(ctx,version_id):
    await jobs.run_child(prepare_parse_version,(version_id,),seconds=ctx.get('record_job_seconds',JOB_SECONDS))


def pending_batches(*, after=''):
    with jobs.dispatch_connection(get_conn) as conn:
        return jobs.scan(conn,"""SELECT batch_id FROM patient_record_parse_batches
            WHERE (status='pending' AND available_at<=%s) OR (status='running' AND lease_until<%s)""",
            (time.time(),time.time()),key='batch_id',after=after,limit=jobs.JOB_LIMIT)


def recover_batch(conn, batch_id):
    job=fetch_one(conn,"""SELECT * FROM patient_record_parse_batches WHERE batch_id=%s
        AND status='running' AND lease_until<%s FOR UPDATE SKIP LOCKED""",(batch_id,time.time()))
    if not job: return
    exhausted=job['deliveries']>=3
    execute(conn,"""UPDATE patient_record_parse_batches SET status=%s,lease_token=NULL,
        available_at=0,updated_at=%s WHERE batch_id=%s""",
        ('done' if exhausted else 'pending',utc_now_iso(),batch_id))
    for n in json.loads(job['pages_json']):
        execute(conn,"""UPDATE document_parse_pages SET status=%s,failure_reason=%s,
            quality_grade=%s,updated_at=%s WHERE parse_run_id=%s AND page_no=%s AND status='running'""",
            ('failed' if exhausted else 'pending','处理进程反复中断或超时，请重试' if exhausted else None,
             '识别失败' if exhausted else None,utc_now_iso(),job['parse_run_id'],n))
    _refresh_run(conn,job['parse_run_id'])
    conn.commit()


def claim_batch(batch_id):
    with get_conn() as conn:
        initial = fetch_one(conn,'SELECT parse_run_id FROM patient_record_parse_batches WHERE batch_id=%s',(batch_id,))
        if not initial:
            return None
        locked=fetch_one(conn,'SELECT parse_run_id FROM document_parse_runs WHERE parse_run_id=%s FOR UPDATE SKIP LOCKED',(initial['parse_run_id'],))
        if not locked: return None
        recover_batch(conn,batch_id)
        job = fetch_one(conn, """UPDATE patient_record_parse_batches SET status='running',lease_token=%s,
            lease_until=%s,deliveries=deliveries+1,updated_at=%s
            WHERE batch_id=%s AND status='pending' AND available_at<=%s RETURNING *""",
            (uuid.uuid4().hex,time.time()+LEASE_SECONDS,utc_now_iso(),batch_id,time.time()))
        if not job:
            return None
        numbers = []
        for n in json.loads(job['pages_json']):
            row = fetch_one(conn, """UPDATE document_parse_pages SET status='running',attempts=attempts+1,updated_at=%s
                WHERE parse_run_id=%s AND page_no=%s AND status IN ('pending','retry_pending') RETURNING page_no""",
                (utc_now_iso(),job['parse_run_id'],n))
            if row:
                numbers.append(n)
        # Persist exact claimed membership, so recovery cannot affect a peer job.
        job['pages_json'] = encode(numbers)
        execute(conn, 'UPDATE patient_record_parse_batches SET pages_json=%s WHERE batch_id=%s', (job['pages_json'],batch_id))
        _refresh_run(conn,job['parse_run_id'])
        conn.commit()
        return job


def parse_batch(path, numbers, digest, policy):
    """Reuse M2-A inspection, transport and response consumption without regrading."""
    with fitz.open(path) as pdf:
        result = parser.DocumentResult(digest,len(numbers),[])
        for n in numbers:
            try:
                page = parser.inspect_page(pdf[n-1],n,digest)
            except Exception:
                p = pdf[n-1]
                g = parser.Geometry(p.cropbox.width,p.cropbox.height,p.rect.width,p.rect.height,p.rotation,
                    list(p.rotation_matrix),list(p.derotation_matrix),list(p.transformation_matrix),list(p.cropbox),list(p.mediabox))
                page = parser.PageResult(n,digest,g)
                parser._fail(page,'页面文字层或几何读取失败')
            result.pages.append(page)
        def recognize(indices):
            if not indices:
                return
            try:
                parser._authorize_transmission(policy,'ocr',get_settings().vlm_ocr_api_base)
            except ValueError:
                for i in indices:
                    parser._fail(result.pages[i],'OCR 未授权')
                return
            with tempfile.TemporaryDirectory(prefix='patient-batch-') as directory:
                batch_path = Path(directory)/'batch.pdf'
                with fitz.open() as batch:
                    for i in indices:
                        batch.insert_pdf(pdf,from_page=numbers[i]-1,to_page=numbers[i]-1)
                    batch.save(batch_path,garbage=3,deflate=True)
                if len(indices)>1 and batch_path.stat().st_size > parser.BATCH_MAX_SIZE_MB*1024*1024:
                    middle = len(indices)//2
                    recognize(indices[:middle])
                    recognize(indices[middle:])
                    return
                try:
                    parsed = parser.parse_ocr_batch(batch_path,physical_pages=[numbers[i] for i in indices])
                except Exception:
                    for i in indices:
                        parser._fail(result.pages[i],'OCR 服务暂时不可用或调用失败')
                    return
                try:
                    parser._consume_batch(result,indices,parsed)
                except (TypeError,ValueError,KeyError,AttributeError):
                    for i in indices:
                        parser._fail(result.pages[i],'OCR 响应结构异常，保留原响应供核对',mapping=True)
        recognize([i for i,p in enumerate(result.pages) if p.needs_ocr])
        parser._assess_coverage(pdf, result)
        for raw in result.raw_responses.values():
            raw['batch_mappings'] = [[numbers[i-1] for i in mapping] for mapping in raw['batch_mappings']]
        return result


def content_units(page):
    """Preserve every M2-A collection member, including structure candidates.

    Table/region records are annotations alongside blocks, not deduplicated text.
    Collection + index gives a stable lossless identity and source reference.
    """
    payload = asdict(page)
    units = []
    for collection in ('blocks','tables','image_regions','unrecognized_regions'):
        for index, item in enumerate(payload[collection]):
            if collection == 'blocks' and page.inline_images.get(index):
                item['inline_images'] = page.inline_images[index]
            kind = ('table' if collection=='tables' or item.get('type')=='table' else
                    'image_region' if collection=='image_regions' or item.get('type') in ('image','chart') else
                    'unrecognized_region' if collection=='unrecognized_regions' or item.get('type') in ('unknown','unrecognized') else 'paragraph')
            raw_table = item.get('raw_structure')
            text = item.get('text','')
            if raw_table is not None:
                text = raw_table.get('text') or raw_table.get('html') or encode(raw_table)
            restrictions = list(page.quality_reasons)
            restrictions.extend(item.get('structure_issues',[]))
            if item.get('location_quality') in ('needs_review','unavailable'):
                restrictions.append('坐标仅供候选定位，需核对原页')
            units.append({'unit_id':f'{page.page_no}:{collection}:{index}', 'page_no':page.page_no,
                'order_index':len(units),'unit_type':kind,'full_text':text,
                'table_ref': {'collection':collection,'index':index,'raw_structure':raw_table} if kind=='table' else None,
                'coordinates':{'bbox':item.get('bbox'),'visual_bbox':item.get('visual_bbox'),
                    'coordinate_space':item.get('coordinate_space'), 'geometry':payload['geometry']},
                'quality':{'page_grade':page.quality_grade, 'transcription_status':item.get('transcription_status'),
                    'location_quality':item.get('location_quality'),'structure_quality':item.get('structure_quality')},
                'usage_restrictions':restrictions, 'source':{'page_no':page.page_no,'collection':collection,
                    'index':index,'method':item.get('source'), 'raw_response_ref':page.raw_response_ref,
                    'raw_response_page_no':page.raw_response_page_no},'content':item})
    if page.selected_text and not any(b.text for b in page.blocks if b.source==page.selected_source):
        # Some adapters return page text without layout blocks. Keep that text in
        # the read model too, without inventing coordinates or paragraph splits.
        units.append({'unit_id':f'{page.page_no}:page_text:0','page_no':page.page_no,
            'order_index':len(units),'unit_type':'paragraph','full_text':page.selected_text,
            'table_ref':None,'coordinates':None,'quality':{'page_grade':page.quality_grade},
            'usage_restrictions':['未返回文字块结构，仅能定位整页'],
            'source':{'page_no':page.page_no,'collection':'selected_text','method':page.selected_source,
                      'raw_response_ref':page.raw_response_ref,'raw_response_page_no':page.raw_response_page_no},
            'content':{'text':page.selected_text}})
    return units


def _artifact(root, value):
    body = encode(value).encode()
    sha = hashlib.sha256(body).hexdigest()
    path = root/(sha+'.json')
    path.parent.mkdir(parents=True,exist_ok=True)
    # Immutable content-addressed files; stale workers cannot overwrite winners.
    if not path.exists():
        temp = path.with_name('.'+uuid.uuid4().hex+'.tmp')
        try:
            with temp.open('wb') as f:
                f.write(body)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp,path)
        finally:
            temp.unlink(missing_ok=True)
    if file_hash(path)!=sha:
        raise ValueError('ARTIFACT_HASH_MISMATCH')
    return str(path),sha


def storage_page(value):
    """Derive one PostgreSQL-safe page before artifacts, units and hashes diverge.

    PostgreSQL text/jsonb reject U+0000; other control characters are valid.
    Raw response artifacts are written separately from the untouched parser result.
    """
    if isinstance(value, str):
        return value.replace('\x00', '')
    if is_dataclass(value):
        return replace(value, **{f.name: storage_page(getattr(value, f.name)) for f in fields(value)})
    if isinstance(value, dict):
        return {storage_page(k): storage_page(v) for k, v in value.items()}
    if isinstance(value, list):
        return [storage_page(v) for v in value]
    return value


def publish_batch(job, result):
    with get_conn() as conn:
        fetch_one(conn,'SELECT parse_run_id FROM document_parse_runs WHERE parse_run_id=%s FOR UPDATE',(job['parse_run_id'],))
        current = fetch_one(conn, """SELECT * FROM patient_record_parse_batches WHERE batch_id=%s
            AND status='running' AND lease_token=%s AND lease_until>%s FOR UPDATE""",
            (job['batch_id'],job['lease_token'],time.time()))
        if not current:
            return False
        numbers = json.loads(current['pages_json'])
        if sorted(p.page_no for p in result.pages)!=sorted(numbers):
            raise ValueError('BATCH_RESULT_MEMBERSHIP_MISMATCH')
        run = fetch_one(conn,'SELECT * FROM document_parse_runs WHERE parse_run_id=%s FOR UPDATE',(job['parse_run_id'],))
        root = parse_run_dir(run['source_document_id'],run['parse_run_id'])/'complete-transcription'
        raw_paths = {key:_artifact(root,raw) for key,raw in result.raw_responses.items()}
        for page in result.pages:
            if page.file_hash != run['source_file_sha256']:
                raise ValueError('PAGE_INPUT_HASH_MISMATCH')
            state = fetch_one(conn,'SELECT * FROM document_parse_pages WHERE parse_run_id=%s AND page_no=%s FOR UPDATE', (run['parse_run_id'],page.page_no))
            if state['status']!='running':
                raise ValueError('PAGE_CLAIM_LOST')
            raw_path,raw_sha = raw_paths.get(page.raw_response_hash,(None,None))
            response_hash = page.raw_response_hash
            if not response_hash:
                # Native parser responses also have an independently verifiable raw artifact.
                native = {'raw':page.text_layer_raw, 'blocks':[asdict(b) for b in page.blocks if b.source=='text_layer']}
                response_hash = parser._hash(native)
                raw_path,raw_sha = _artifact(root,{'hash_scope':'native_response','payload':native})
            page = storage_page(page)
            payload = asdict(page)
            payload['previous_artifact'] = {'path':state['artifact_path'],'sha256':state['artifact_sha256']} if state['artifact_path'] else None
            payload['raw_response_artifacts'] = {k:{'path':v[0],'sha256':v[1]} for k,v in raw_paths.items()}
            artifact,sha = _artifact(root,payload)
            retry = page.status=='failed' and state['retry_count']<MAX_RETRIES
            execute(conn,"""UPDATE document_parse_pages SET status=%s,recognition_method=%s,quality_grade=%s,
                quality_signals_json=%s,quality_reasons_json=%s,geometry_json=%s,artifact_path=%s,artifact_sha256=%s,
                raw_response_path=%s,raw_response_hash=%s,raw_response_sha256=%s,failure_reason=%s,
                retry_count=retry_count+%s,updated_at=%s WHERE parse_run_id=%s AND page_no=%s""",
                ('retry_pending' if retry else page.status,page.recognition_method,page.quality_grade,
                 encode(payload['quality_signals']),encode(page.quality_reasons),encode(payload['geometry']),artifact,sha,
                 raw_path,response_hash,raw_sha,page.failure_reason,int(retry),utc_now_iso(),run['parse_run_id'],page.page_no))
            execute(conn,'DELETE FROM document_content_units WHERE parse_run_id=%s AND page_no=%s',(run['parse_run_id'],page.page_no))
            for unit in content_units(page):
                execute(conn,"""INSERT INTO document_content_units(parse_run_id,unit_id,page_no,order_index,unit_type,
                    full_text,table_ref_json,coordinates_json,quality_json,usage_restrictions_json,source_json,content_json)
                    VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (run['parse_run_id'],unit['unit_id'],page.page_no,unit['order_index'],unit['unit_type'],unit['full_text'],
                     encode(unit['table_ref']),encode(unit['coordinates']),encode(unit['quality']),encode(unit['usage_restrictions']),
                     encode(unit['source']),encode(unit['content'])))
            if retry:
                _new_batch(conn,run['parse_run_id'],[page.page_no],delay=(15,60)[state['retry_count']])
        execute(conn,"UPDATE patient_record_parse_batches SET status='done',updated_at=%s WHERE batch_id=%s",(utc_now_iso(),job['batch_id']))
        _refresh_run(conn,run['parse_run_id'])
        conn.commit()
        return True


def process_batch(batch_id):
    job = claim_batch(batch_id)
    if not job:
        return
    numbers = json.loads(job['pages_json'])
    try:
        with get_conn() as conn:
            source = fetch_one(conn,"""SELECT f.*,r.source_file_sha256 FROM document_parse_runs r
            JOIN encounter_versions v ON v.parse_run_id=r.parse_run_id AND v.document_id=r.source_document_id
              AND v.file_id=r.source_file_id AND v.file_sha256=r.source_file_sha256
            JOIN documents d ON d.document_id=v.document_id AND d.owner_kind='encounter'
            JOIN files f ON f.file_id=v.file_id AND f.source_channel='patient_record_upload'
            WHERE r.parse_run_id=%s""",(job['parse_run_id'],))
            policy = processing_policy(conn)
        path = require_local_path(source)
        if file_hash(path)!=source['source_file_sha256']:
            raise ValueError('SOURCE_HASH_MISMATCH')
        result = parse_batch(path,numbers,source['source_file_sha256'],policy)
        publish_batch(job,result)
    except Exception as exc:
        # Durable readable failure; never pretend unreadable/mutated inputs are blank.
        with get_conn() as conn:
            fetch_one(conn,'SELECT parse_run_id FROM document_parse_runs WHERE parse_run_id=%s FOR UPDATE',(job['parse_run_id'],))
            current = fetch_one(conn,"""SELECT * FROM patient_record_parse_batches WHERE batch_id=%s
                AND lease_token=%s AND status='running' AND lease_until>%s FOR UPDATE""",
                (batch_id,job['lease_token'],time.time()))
            if current:
                for n in numbers:
                    state = fetch_one(conn, """SELECT retry_count FROM document_parse_pages
                        WHERE parse_run_id=%s AND page_no=%s AND status='running' FOR UPDATE""",
                        (job['parse_run_id'],n))
                    if not state:
                        continue
                    retry = state['retry_count'] < MAX_RETRIES
                    execute(conn,"""UPDATE document_parse_pages SET status=%s,quality_grade='识别失败',
                        failure_reason=%s,retry_count=retry_count+%s,updated_at=%s
                        WHERE parse_run_id=%s AND page_no=%s AND status='running'""",
                        ('retry_pending' if retry else 'failed',
                         f'页面处理或入库失败（{type(exc).__name__}），请核对原件后重试',
                         int(retry),utc_now_iso(),job['parse_run_id'],n))
                    if retry:
                        _new_batch(conn,job['parse_run_id'],[n],delay=(15,60)[state['retry_count']])
                execute(conn,"UPDATE patient_record_parse_batches SET status='done',updated_at=%s WHERE batch_id=%s",(utc_now_iso(),batch_id))
                _refresh_run(conn,job['parse_run_id'])
                conn.commit()
        return


async def run_batch(ctx,batch_id):
    await jobs.run_child(process_batch,(batch_id,),seconds=ctx.get('record_job_seconds',JOB_SECONDS))


async def dispatch_batches(ctx):
    from psycopg.errors import UndefinedTable
    try:
        await jobs.enqueue_scan(ctx,pending_parse_versions,cursor='parse_versions_after',key='version_id',
            function='run_schedule_parse',queue=QUEUE,prefix='patient-parse-schedule:')
        await jobs.enqueue_scan(ctx,pending_batches,cursor='parse_batches_after',key='batch_id',
            function='run_batch',queue=QUEUE,prefix='patient-parse:')
    except UndefinedTable: return


def bound_run(conn,version,requested=None):
    if version.get("source_kind","pdf") not in {"pdf","mda_medcase"}:
        raise ValueError("PATIENT_RECORD_SOURCE_UNSUPPORTED")
    run = fetch_one(conn,"""SELECT * FROM document_parse_runs WHERE parse_run_id=%s
        AND source_document_id=%s AND source_file_id=%s AND source_file_sha256=%s
        AND parse_strategy=%s""",
        (version['parse_run_id'],version['document_id'],version['file_id'],version['file_sha256'],
         'snapshot_transcription/v1' if version.get('source_kind')=='mda_medcase' else 'complete_transcription'))
    if not run or (requested and requested!=run['parse_run_id']):
        raise ValueError('PATIENT_RECORD_PARSE_NOT_FOUND')
    return run


def page_rows(conn,run):
    return fetch_all(conn,'SELECT * FROM document_parse_pages WHERE parse_run_id=%s ORDER BY page_no',(run,))


def progress(conn,run):
    if run.get('parse_strategy')=='snapshot_transcription/v1':
        from app.services.patient_record_snapshots import progress as snapshot_progress
        return snapshot_progress(conn,run)
    rows = page_rows(conn,run['parse_run_id'])
    success = sum(r['status'] in SUCCESS for r in rows)
    failed = sum(r['status']=='failed' for r in rows)
    processed = sum(bool(r['artifact_path']) or r['status']=='failed' for r in rows)
    pending = len(rows)-success-failed
    from app.services.patient_record_structure_storage import progress as structure_progress
    from app.services.patient_record_facts_storage import progress as facts_progress
    from app.services.patient_record_sourceqa_jobs import progress as index_progress
    return {'parse_run_id':run['parse_run_id'],'total_pages':len(rows),'processed_pages':processed,
        'document_structure':structure_progress(conn,run['parse_run_id']),
        'facts':facts_progress(conn,run['parse_run_id']),
        'sourceqa_index':index_progress(conn,run['parse_run_id']),
        'success_pages':success,'failed_pages':failed,'pending_pages':pending,
        'low_confidence_pages':sum(r['quality_grade']=='低可信度' for r in rows),
        'needs_review_pages':sum(r['quality_grade']=='需核对' for r in rows),
        'suspected_blank_pages':sum(r['status']=='suspected_blank' for r in rows),
        'stage':'readable' if not pending else 'partially_readable' if processed else 'recognizing' if any(r['attempts'] for r in rows) else 'received',
        'recognition_status':'running' if pending else 'complete',
        'updated_at':max([run['updated_at']]+[r['updated_at'] for r in rows])}


def retry_pages(conn,run,numbers):
    # Run lock serializes manual retry with publication; never steals live leases.
    fetch_one(conn,'SELECT parse_run_id FROM document_parse_runs WHERE parse_run_id=%s FOR UPDATE',(run,))
    rows = fetch_all(conn,'SELECT * FROM document_parse_pages WHERE parse_run_id=%s AND page_no=ANY(%s) ORDER BY page_no FOR UPDATE',(run,numbers))
    if {r['page_no'] for r in rows}!=set(numbers):
        raise ValueError('PAGE_NOT_FOUND')
    changed=[]
    for row in rows:
        if row['status']!='failed':
            continue  # pending/running already have durable work; successes immutable.
        execute(conn,"""UPDATE document_parse_pages SET status='retry_pending',retry_count=0,updated_at=%s
            WHERE parse_run_id=%s AND page_no=%s""",(utc_now_iso(),run,row['page_no']))
        _new_batch(conn,run,[row['page_no']])
        changed.append(row['page_no'])
    _refresh_run(conn,run)
    return changed
