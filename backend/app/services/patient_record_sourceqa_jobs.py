"""Bounded patient index jobs on the existing facts queue, outside OCR capacity."""
from __future__ import annotations
import asyncio
import logging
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

from app.services import patient_record_job_process as jobs

ATTEMPTS = 3
PREPARATION_FAILED_PROJECTION = 'pr-sourceqa-prepare-failed'


def _has_terminal_structure(conn, version_id, parse_run_id, *, newer_than=None):
    sql = """SELECT 1 FROM patient_record_structures
        WHERE version_id=%s AND parse_run_id=%s AND status IN ('complete','failed')"""
    params = (version_id, parse_run_id)
    if newer_than is not None:
        sql += ' AND updated_at::timestamptz>%s'
        params += (newer_than,)
    return fetch_one(conn, sql + ' LIMIT 1', params) is not None


def schedule_version(conn, version_id):
    if not jobs.preparation_lock(conn,version_id,kind='sourceqa'): return None
    version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s',(version_id,))
    if not version or version['status']!='active': return None
    if version.get('source_kind')=='mda_medcase':
        if metadata(version).get('processing_mode')!='full': return None
    run=parsing.bound_run(conn,version)
    parse_run_id = run['parse_run_id']
    stamp=index.metadata_stamp(conn,version)
    if conn is not None and not _has_terminal_structure(conn, version_id, parse_run_id):
        return None
    collection = get_settings().qdrant_collection
    preparation_error = None
    try:
        structure = (structures.readable_row(conn, version_id, parse_run_id)
                     or structures.current_row(conn, version_id, parse_run_id))
        if not structure or structure['status'] not in {'complete', 'failed'}:
            return None
        context, _ = index.index_context(conn, version)
        projection = index.projection(context)
    except Exception as exc:
        error, retryable = failure(exc)
        if error == 'STRUCTURE_ARTIFACT_MISSING_OR_CORRUPT' and isinstance(exc.__cause__, OSError):
            raise
        # At preparation there is no claim or retry budget yet. Wait for a
        # new structure when the current material reports that it is unreadable.
        unreadable = error == 'PATIENT_RECORD_NOT_READABLE' or (
            isinstance(exc, HTTPException) and exc.status_code == 409
            and exc.detail == 'PATIENT_RECORD_NOT_READABLE')
        if retryable and not unreadable:
            raise
        preparation_error = 'PATIENT_RECORD_NOT_READABLE' if unreadable else error
    # Projection may read a large immutable snapshot. Fence after that work,
    # without holding the QA publication row during artifact IO/CPU work.
    if conn is not None:
        locked=jobs.locked_version(conn,version_id)
        if not locked or index.metadata_stamp(conn,locked)!=stamp: return None
    row=index.index_row(conn,version_id)
    if row and row['status']=='running': return None
    if preparation_error:
        if row and conn is not None:
            complete = row['status'] == 'complete' and row['chunk_count'] > 0
            recorded_failure = (row['status'] == 'failed' and row['projection_id'] == PREPARATION_FAILED_PROJECTION
                                and row.get('error_code') == preparation_error)
            if (complete or recorded_failure) and not _has_terminal_structure(
                    conn, version_id, parse_run_id, newer_than=row['updated_at']):
                return None
        execute(conn, """INSERT INTO patient_record_sourceqa_indexes
            (version_id,projection_id,chunk_count,collection_name,status,error_code)
            VALUES(%s,%s,0,%s,'failed',%s) ON CONFLICT(version_id) DO UPDATE SET
            projection_id=EXCLUDED.projection_id,collection_name=EXCLUDED.collection_name,
            chunk_count=0,status='failed',error_code=EXCLUDED.error_code,
            lease_token=NULL,lease_until=0,updated_at=now()""",
            (version_id, PREPARATION_FAILED_PROJECTION, collection, preparation_error))
        return None
    if row:
        if row['status']=='failed' and row['projection_id']==projection:
            # A recovered interruption spends the remaining budget, never a new
            # budget for the same input. Other unchanged failures stay terminal.
            if row.get('error_code')=='PATIENT_RECORD_INDEX_WORKER_INTERRUPTED' and row['attempts']<ATTEMPTS:
                execute(conn,"""UPDATE patient_record_sourceqa_indexes SET status='pending',
                    lease_token=NULL,lease_until=0,updated_at=now()
                    WHERE version_id=%s AND status='failed' AND attempts<%s
                    AND error_code='PATIENT_RECORD_INDEX_WORKER_INTERRUPTED'""",(version_id,ATTEMPTS))
                return version_id
            return None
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


def pending(*, full=False, after=''):
    with jobs.dispatch_connection(get_conn) as conn:
        # Scheduling/projection reads happen only in the killable prepare task.
        sql="""SELECT DISTINCT v.version_id FROM encounter_versions v
            JOIN patient_record_structures s ON s.version_id=v.version_id AND s.parse_run_id=v.parse_run_id
            LEFT JOIN patient_record_sourceqa_indexes i ON i.version_id=v.version_id
            WHERE v.status='active' AND s.status IN ('complete','failed')"""
        params=()
        if not full:
            sql+=""" AND (i.version_id IS NULL OR i.status='pending' OR
                (i.status='running' AND i.lease_until<%s) OR
                (i.status IN ('complete','failed') AND s.updated_at::timestamptz>i.updated_at) OR
                (i.status='failed' AND i.error_code='PATIENT_RECORD_INDEX_WORKER_INTERRUPTED'
                 AND i.attempts<%s))"""
            params=(time.time(),ATTEMPTS)
        return jobs.scan(conn,sql,params,key='version_id',after=after)


def prepare_index(version_id):
    with get_conn() as conn:
        # Recovery is scoped to this one unlocked version, never a scan-wide write.
        version=fetch_one(conn,'SELECT version_id FROM encounter_versions WHERE version_id=%s FOR UPDATE SKIP LOCKED',
                          (version_id,))
        if not version: return
        execute(conn,"""UPDATE patient_record_sourceqa_indexes SET
            status=CASE WHEN attempts>=%s THEN 'failed' ELSE 'pending' END,
            error_code='PATIENT_RECORD_INDEX_WORKER_INTERRUPTED',lease_token=NULL,updated_at=now()
            WHERE version_id=%s AND status='running' AND lease_until<%s""",(ATTEMPTS,version_id,time.time()))
        conn.commit()  # Recovery owns only a short metadata transaction.
        schedule_version(conn,version_id)
        conn.commit()


async def run_schedule_sourceqa_index(ctx,version_id):
    await jobs.run_child(prepare_index,(version_id,),seconds=ctx.get('record_job_seconds',parsing.JOB_SECONDS))
    # An unconditional ID enqueue is cheap; claim decides if scheduling made work.
    await ctx['redis'].enqueue_job('run_sourceqa_index',version_id,_queue_name=QUEUE,
                                  _job_id='patient-sourceqa-index:'+version_id)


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
    if isinstance(exc,PermissionError): return 'PATIENT_RECORD_INDEX_ACCESS_DENIED',False
    if isinstance(exc,TimeoutError): return 'PATIENT_RECORD_INDEX_TIMEOUT',True
    if isinstance(exc,OSError): return 'PATIENT_RECORD_INDEX_IO_UNAVAILABLE',True
    code=str(exc)
    if code in index.ERROR_REASONS: return code,code in index.RETRYABLE_ERRORS
    if isinstance(exc,ValueError):
        return 'PATIENT_RECORD_INDEX_INVALID_INPUT',False
    return 'PATIENT_RECORD_INDEX_BUILD_FAILED',True


def process_index(version_id):
    job=claim(version_id)
    if not job: return
    try:
        with get_conn() as conn:
            version=fetch_one(conn,'SELECT * FROM encounter_versions WHERE version_id=%s FOR UPDATE SKIP LOCKED',(version_id,))
            if not version:
                # A scheduler/manual rebuild can take the version lock after claim.
                # Busy is not voided, and must not consume an execution attempt.
                execute(conn,"""UPDATE patient_record_sourceqa_indexes SET status='pending',
                    attempts=attempts-1,lease_token=NULL,lease_until=0,updated_at=now()
                    WHERE version_id IN (SELECT version_id FROM patient_record_sourceqa_indexes
                        WHERE version_id=%s AND status='running' AND lease_token=%s
                        FOR UPDATE SKIP LOCKED)""",(version_id,job['lease_token']))
                conn.commit(); return
            if version['status']!='active': raise ValueError('PATIENT_RECORD_VERSION_VOIDED')
            current=fetch_one(conn,"""SELECT * FROM patient_record_sourceqa_indexes
                WHERE version_id=%s AND status='running' AND lease_token=%s AND lease_until>%s FOR UPDATE""",
                (version_id,job['lease_token'],time.time()))
            if not current: return
            conn.commit()  # Artifact validation below can itself take minutes for HIS.
            run=parsing.bound_run(conn,version)
            structure=(structures.readable_row(conn,version_id,run['parse_run_id'])
                       or structures.current_row(conn,version_id,run['parse_run_id']))
            if not structure or structure['status'] not in {'complete','failed'}:
                # Directory is being rebuilt: no outbound work, no consumed attempt.
                execute(conn,"""UPDATE patient_record_sourceqa_indexes SET status='pending',attempts=attempts-1,
                    lease_token=NULL,lease_until=0,updated_at=now()
                    WHERE version_id=%s AND status='running' AND lease_token=%s""",
                    (version_id,job['lease_token']))
                conn.commit(); return
            # Use the real, active uploader and the unchanged access.version ACL.
            user=index.load_user(conn,version['uploaded_by'])
            index.build_index(conn,version_id,user,lease=job)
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
    await jobs.run_child(process_index,(version_id,),seconds=ctx.get('record_job_seconds',parsing.JOB_SECONDS))


async def dispatch(ctx):
    try:
        await jobs.enqueue_scan(ctx,pending,cursor='sourceqa_after',key='version_id',
            function='run_schedule_sourceqa_index',queue=QUEUE,prefix='patient-sourceqa-schedule:')
    except UndefinedTable: return


async def dispatch_full(ctx):
    try:
        await jobs.enqueue_scan(ctx,pending,cursor='sourceqa_full_after',key='version_id',
            function='run_schedule_sourceqa_index',queue=QUEUE,prefix='patient-sourceqa-schedule:',full=True)
    except UndefinedTable: return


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
