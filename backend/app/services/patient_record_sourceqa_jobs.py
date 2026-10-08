"""Bounded patient index jobs on the existing facts queue, outside OCR capacity."""
from __future__ import annotations
import asyncio
import logging
import multiprocessing
import time
import uuid
from psycopg.errors import UndefinedTable
from fastapi import HTTPException
from app.core.database import execute, fetch_all, fetch_one, get_conn
from app.core.config import get_settings
from app.core.forbidden_models import ForbiddenModelError
from app.services import patient_record_sourceqa_index as index
from app.services import patient_record_structure_storage as structures
from app.services import patient_record_processing as parsing
from app.services.patient_record_facts_storage import QUEUE

from app.services.patient_record_runtime_source import metadata

ATTEMPTS = 3


def schedule_version(conn, version_id):
    # Same version lock as build_index/manual rebuild/void; never wait on external work.
    version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s FOR UPDATE SKIP LOCKED',(version_id,))
    if not version or version['status']!='active': return None
    if version.get('source_kind')=='mda_medcase':
        if metadata(version).get('processing_mode')!='full': return None
    run=parsing.bound_run(conn,version)
    structure=structures.current_row(conn,version_id,run['parse_run_id'])
    if not structure or structure['status'] not in {'complete','failed'}: return None
    context,_=index.index_context(conn,version)
    projection=index.projection(context); collection=get_settings().qdrant_collection
    row=index.index_row(conn,version_id)
    if row:
        if row['status']=='running': return None
        # Authorization failures require deliberate operator repair/rebuild, even after reorganization.
        if row['status']=='failed' and row.get('error_code') in index.ERROR_REASONS and row.get('error_code') not in {
            'PATIENT_RECORD_INDEX_EMPTY','PATIENT_RECORD_INDEX_WORKER_INTERRUPTED'}: return None
        if row['projection_id']==projection and row['collection_name']==collection:
            if row['status']=='pending': return version_id
            if row['status']=='failed': return None
            if row['status']=='complete' and row['chunk_count']>0:
                # A structure write with the same projection has been checked; avoid
                # rereading its artifact on every fast scan.
                execute(conn,"""UPDATE patient_record_sourceqa_indexes SET updated_at=now()
                    WHERE version_id=%s AND status='complete' AND updated_at<%s::timestamptz""",
                    (version_id,structure['updated_at']))
                return None
    execute(conn,"""INSERT INTO patient_record_sourceqa_indexes
        (version_id,projection_id,chunk_count,collection_name,status)
        VALUES(%s,%s,0,%s,'pending') ON CONFLICT(version_id) DO UPDATE SET
        projection_id=EXCLUDED.projection_id,collection_name=EXCLUDED.collection_name,chunk_count=0,
        status='pending',attempts=0,error_code=NULL,lease_token=NULL,lease_until=0,updated_at=now()""",
        (version_id,projection,collection))
    return version_id


def schedule_terminal(conn, version_id):
    # Structure is already committed; a deferred index schedule cannot roll it back.
    try:
        schedule_version(conn,version_id)
        conn.commit()
    except Exception:
        conn.rollback()
        logging.getLogger(__name__).warning('PATIENT_RECORD_INDEX_SCHEDULE_DEFERRED')


def pending(*, full=False):
    with get_conn() as conn:
        # A killed child cannot publish later. Live builders hold the version lock.
        now=time.time()
        execute(conn,"""UPDATE patient_record_sourceqa_indexes SET
            status=CASE WHEN attempts>=%s THEN 'failed' ELSE 'pending' END,
            error_code='PATIENT_RECORD_INDEX_WORKER_INTERRUPTED',lease_token=NULL,updated_at=now()
            WHERE status='running' AND lease_until<%s AND version_id IN
            (SELECT v.version_id FROM encounter_versions v JOIN patient_record_sourceqa_indexes i
                ON i.version_id=v.version_id WHERE i.status='running' AND i.lease_until<%s
                FOR UPDATE OF v SKIP LOCKED)""",(ATTEMPTS,now,now))
        if full:
            # Hourly reconciliation catches revision and collection changes invisible
            # to the indexed database state.
            versions=fetch_all(conn,"""SELECT DISTINCT v.version_id FROM encounter_versions v
                JOIN patient_record_structures s ON s.version_id=v.version_id AND s.parse_run_id=v.parse_run_id
                WHERE v.status='active' AND s.status IN ('complete','failed') ORDER BY v.version_id""")
        else:
            versions=fetch_all(conn,"""SELECT DISTINCT v.version_id FROM encounter_versions v
                JOIN patient_record_structures s ON s.version_id=v.version_id AND s.parse_run_id=v.parse_run_id
                LEFT JOIN patient_record_sourceqa_indexes i ON i.version_id=v.version_id
                WHERE v.status='active' AND s.status IN ('complete','failed') AND
                (i.version_id IS NULL OR i.status='pending' OR
                 (i.status='running' AND i.lease_until<%s) OR
                 (i.status='complete' AND s.updated_at::timestamptz>i.updated_at))
                ORDER BY v.version_id""",(now,))
        conn.commit()
        jobs=[]
        # No first-page LIMIT: every candidate must remain reachable.
        for version in versions:
            try:
                vid=schedule_version(conn,version['version_id'])
                conn.commit()
                if vid: jobs.append({'version_id':vid})
            except Exception:
                conn.rollback()
                logging.getLogger(__name__).warning('PATIENT_RECORD_INDEX_SCAN_DEFERRED')
        return jobs


def claim(version_id):
    with get_conn() as conn:
        v=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s FOR UPDATE SKIP LOCKED',(version_id,))
        if not v or v['status']!='active': return None
        if v.get('source_kind')=='mda_medcase':
            import json
            if metadata(v).get('processing_mode')!='full': return None
        row=fetch_one(conn,"""UPDATE patient_record_sourceqa_indexes SET status='running',
            attempts=attempts+1,lease_token=%s,lease_until=%s,updated_at=now()
            WHERE version_id=%s AND status='pending' AND attempts<%s RETURNING *""",
            (uuid.uuid4().hex,time.time()+parsing.LEASE_SECONDS,version_id,ATTEMPTS))
        conn.commit(); return row


def failure(exc):
    # Store a closed taxonomy only: no URLs, credentials, provider messages or patient text.
    if isinstance(exc,ForbiddenModelError): return 'FORBIDDEN_MODEL_CONFIGURATION',False
    if isinstance(exc,HTTPException) and exc.status_code in {401,403,404}:
        return 'PATIENT_RECORD_INDEX_ACCESS_DENIED',False
    code=str(exc)
    if code in index.ERROR_REASONS: return code,False
    if isinstance(exc,ValueError):
        retryable=code in {'PATIENT_RECORD_INDEX_EMBEDDING_UNAVAILABLE','PATIENT_RECORD_INDEX_VECTOR_INCOMPLETE',
            'PATIENT_RECORD_INDEX_LEXICAL_INCOMPLETE','PATIENT_RECORD_CONTENT_CHANGED_RETRY'}
        return 'PATIENT_RECORD_INDEX_BUILD_FAILED',retryable
    return 'PATIENT_RECORD_INDEX_BUILD_FAILED',True


def process_index(version_id):
    job=claim(version_id)
    if not job: return
    try:
        with get_conn() as conn:
            version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s FOR UPDATE',(version_id,))
            if not version or version['status']!='active': raise ValueError('PATIENT_RECORD_VERSION_VOIDED')
            current=fetch_one(conn,"""SELECT * FROM patient_record_sourceqa_indexes
                WHERE version_id=%s AND status='running' AND lease_token=%s AND lease_until>%s FOR UPDATE""",
                (version_id,job['lease_token'],time.time()))
            if not current: return
            run=parsing.bound_run(conn,version)
            structure=structures.current_row(conn,version_id,run['parse_run_id'])
            if not structure or structure['status'] not in {'complete','failed'}:
                # Directory is being rebuilt: no outbound work, no consumed attempt.
                execute(conn,"""UPDATE patient_record_sourceqa_indexes SET status='pending',attempts=attempts-1,
                    lease_token=NULL,lease_until=0,updated_at=now() WHERE version_id=%s""",(version_id,))
                conn.commit(); return
            # Use the real, active uploader and the unchanged access.version ACL.
            user=index.load_user(conn,version['uploaded_by'])
            index.build_index(conn,version_id,user)
            if time.time()>=job['lease_until']:
                raise TimeoutError('index lease expired')
            conn.commit()
    except Exception as exc:
        error,retryable=failure(exc)
        with get_conn() as conn:
            execute(conn,"""UPDATE patient_record_sourceqa_indexes SET status=%s,error_code=%s,
                lease_token=NULL,lease_until=0,updated_at=now()
                WHERE version_id=%s AND status='running' AND lease_token=%s""",
                ('pending' if retryable and job['attempts']<ATTEMPTS else 'failed',error,version_id,job['lease_token']))
            conn.commit()


async def run_sourceqa_index(ctx,version_id):
    # Match structure/fact isolation: timeout kills outbound work before lease recovery.
    process=multiprocessing.get_context('spawn').Process(target=process_index,args=(version_id,))
    process.start()
    try:
        while process.is_alive(): await asyncio.sleep(.1)
    finally:
        if process.is_alive(): process.terminate()
        process.join(timeout=5)
        if process.is_alive(): process.kill(); process.join(timeout=5)
        process.close()


async def dispatch(ctx):
    try:
        jobs=await asyncio.to_thread(pending)
    except UndefinedTable:
        return
    for job in jobs:
        await ctx['redis'].enqueue_job('run_sourceqa_index',job['version_id'],_queue_name=QUEUE,
                                       _job_id='patient-sourceqa-index:'+job['version_id'])


async def dispatch_full(ctx):
    try:
        jobs=await asyncio.to_thread(pending,full=True)
    except UndefinedTable:
        return
    for job in jobs:
        await ctx['redis'].enqueue_job('run_sourceqa_index',job['version_id'],_queue_name=QUEUE,
                                       _job_id='patient-sourceqa-index:'+job['version_id'])


def progress(conn,run_id):
    version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE parse_run_id=%s',(run_id,))
    if not version: return {'status':'waiting','label':'问答索引'}
    row=index.index_row(conn,version['version_id'])
    status=row['status'] if row else 'pending'
    if status=='complete':
        try:
            context,_=index.index_context(conn,version)
            index.require_index(conn,context)
        except ValueError:
            status='pending'
    return {'status':status,'label':'问答索引',
            'error_code':row.get('error_code') if row else None,
            'reason':index.safe_error_reason(row.get('error_code')) if row and status=='failed' else None}
