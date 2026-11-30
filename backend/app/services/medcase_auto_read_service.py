"""Durable, owner-scoped continuation of platform-submitted hospital imports.

Remote success is required before freezing local rows. Remote responses never
supply platform users or confirmed identity; those come from the saved request
and the frozen snapshot. This module never creates/replays remote imports.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import uuid
from urllib.parse import quote
from datetime import datetime, timezone

import httpx
from fastapi import HTTPException
from app.core.config import get_settings
from app.core.database import execute, fetch_all, fetch_one, get_conn, utc_now_iso

logger = logging.getLogger(__name__)
REMOTE_STATES = ('waiting_remote', 'submission_unknown')
ACTIVE_SOURCE_STATES = ('submitting', 'submission_unknown', 'waiting_remote')
ACTIVE_READ_STATES = ('queued', 'running', 'waiting_source', 'processing')
LEASE_SECONDS = 1000
REMOTE_CHECK_SECONDS = 5
PROCESSING_STALL_SECONDS = 30 * 60
BATCH_DISPATCH_ID = 'auto-read:manual-batch'


def enabled():
    return get_settings().medcase_auto_read_enabled


def register_submission(conn, actor_id, account, kind, codes, inst_id, api_url):
    if not enabled():
        return None
    submission = str(uuid.uuid4())
    now = utc_now_iso()
    for code in codes:
        execute(conn, """INSERT INTO medcase_auto_read_jobs
            (job_id,submission_id,actor_id,ext_user_id,platform_owner_id,inst_id,api_url,kind,mc_code,status,created_at,updated_at)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'submitting',%s,%s)""",
            (str(uuid.uuid4()), submission, actor_id, account['external_id'], account['owner'],
             inst_id, api_url, kind, code, now, now))
    conn.commit()  # Preserve intent even if the upstream response is lost.
    return submission


def submission_unknown(conn, submission):
    if submission:
        execute(conn, """UPDATE medcase_auto_read_jobs SET status=CASE WHEN kind='inpatient'
            THEN 'needs_manual' ELSE 'submission_unknown' END,error_code='SUBMISSION_UNKNOWN',updated_at=%s
            WHERE submission_id=%s AND status='submitting'""", (utc_now_iso(), submission))
        conn.commit()


def submission_rejected(conn, submission):
    if submission:
        execute(conn, """UPDATE medcase_auto_read_jobs SET status='import_failed',error_code='REMOTE_SUBMISSION_REJECTED',
            updated_at=%s WHERE submission_id=%s AND status='submitting'""", (utc_now_iso(), submission))
        conn.commit()


def record_submission_result(conn, submission, kind, result):
    if not submission:
        return
    data = result.get('data')
    items = result.get('items') if kind == 'inpatient' else data.get('results') if isinstance(data, dict) else None
    if not isinstance(items, list):
        submission_unknown(conn, submission)
        return
    by_code = {item['mc_code']: item for item in items if isinstance(item, dict) and isinstance(item.get('mc_code'), str)}
    for job in fetch_all(conn, 'SELECT * FROM medcase_auto_read_jobs WHERE submission_id=%s', (submission,)):
        item = by_code.get(job['mc_code'])
        accepted = item and (bool(item.get('task_id')) if kind == 'inpatient' else item.get('status') == 'success')
        status = 'waiting_remote' if accepted else 'import_failed' if item and item.get('status') == 'failed' else 'needs_manual'
        execute(conn, """UPDATE medcase_auto_read_jobs SET status=%s,batch_id=%s,remote_task_id=%s,
            error_code=%s,updated_at=%s WHERE job_id=%s""", (status, result.get('batch_id'),
            item.get('task_id') if item else None, None if accepted else 'REMOTE_SUBMISSION_REJECTED' if status == 'import_failed' else 'REMOTE_CONTRACT_INVALID',
            utc_now_iso(), job['job_id']))
    conn.commit()


def actor(conn, job):
    from app.services.patient_record_run_context import load_user
    user = load_user(conn, job['actor_id'])
    if user.role not in {'member', 'admin'} or user.access_profile == 'chat_first':
        raise HTTPException(403, 'AUTO_READ_ACTOR_UNAVAILABLE')
    if job['kind'] == 'manual':
        return user  # HIS reads do not require an external import account.
    if user.access_profile != 'standard':
        raise HTTPException(403, 'AUTO_READ_ACTOR_UNAVAILABLE')
    row = fetch_one(conn, 'SELECT btrim(med_ext_id) AS ext,medcase_platform_user_id::text AS owner FROM users WHERE user_id=%s', (user.user_id,))
    if row['ext'] != job['ext_user_id'] or row['owner'] != job['platform_owner_id']:
        raise HTTPException(409, 'AUTO_READ_ACCOUNT_CHANGED')
    return user


def source_lock(conn, actor_id, inst_id, source_record_id):
    key = json.dumps([actor_id, inst_id, source_record_id])
    execute(conn, 'SELECT pg_advisory_xact_lock(hashtextextended(%s, 4034201))', (key,))


def enqueue_manual_read(conn, user, medcase_id):
    """Persist an actor-owned request; the existing dispatcher owns delivery."""
    return _enqueue_manual_read(conn, user, medcase_id, is_batch=False)[0]


def enqueue_manual_read_batch(conn, user, case_ids):
    """Use the single-read contract, with per-item rollback and ordered locks."""
    from app.services.medcase_service import can_read_medcases
    if not can_read_medcases(user):
        raise HTTPException(403, 'AUTO_READ_ACTOR_UNAVAILABLE')
    execute(conn, 'SELECT 1')  # Ensure each transaction() below is a savepoint.
    results = {}
    # Hold successful item locks until the caller commits; every overlapping
    # batch acquires them in the same order, regardless of checkbox order.
    for case_id in sorted(set(case_ids)):
        try:
            with conn.transaction():
                job, reused = _enqueue_manual_read(conn, user, case_id, is_batch=True)
            results[case_id] = dict(medcase_id=case_id, status='reused' if reused else 'accepted', job=job)
        except HTTPException as exc:
            results[case_id] = dict(medcase_id=case_id, status='failed', error_code=str(exc.detail))
    return {'items': [results[case_id] for case_id in dict.fromkeys(case_ids)]}


def _enqueue_manual_read(conn, user, medcase_id, *, is_batch):
    from app.services.medcase_service import can_read_medcases
    # Same read rule as the medcase list and detail reads.
    if not can_read_medcases(user):
        raise HTTPException(403, 'AUTO_READ_ACTOR_UNAVAILABLE')
    source = fetch_one(conn, """SELECT id,instid,mc_code,
        EXISTS(SELECT 1 FROM mda_medcase_data d WHERE d.mcid=i.id) AS has_details
        FROM mda_medcase_info i WHERE id=%s""", (medcase_id,))
    if not source:
        raise HTTPException(404, 'HIS_SOURCE_NOT_FOUND')
    if not source['instid']:
        raise HTTPException(409, 'AUTO_READ_SOURCE_IDENTITY_MISSING')
    if not source['has_details']:
        raise HTTPException(409, 'AUTO_READ_SOURCE_EMPTY')
    source_lock(conn, user.user_id, source['instid'], medcase_id)
    existing = fetch_one(conn, """SELECT * FROM medcase_auto_read_jobs WHERE actor_id=%s AND inst_id=%s
        AND (source_record_id=%s OR (source_record_id IS NULL AND kind<>'manual' AND mc_code=%s))
        AND status=ANY(%s) ORDER BY created_at DESC,job_id DESC LIMIT 1 FOR UPDATE""",
        (user.user_id, source['instid'], medcase_id, source['mc_code'],
         list(ACTIVE_READ_STATES + ACTIVE_SOURCE_STATES)))
    if existing:
        if existing['kind'] != 'manual' and not enabled():
            raise HTTPException(409, 'AUTO_READ_SOURCE_IMPORT_PENDING')
        actor(conn, existing)
        return job_view(existing), True
    from app.services.medcase_categories import identity
    account = identity(conn, user.user_id)
    job_id, now = str(uuid.uuid4()), utc_now_iso()
    job = dict(job_id=job_id, actor_id=user.user_id, kind='manual', inst_id=source['instid'],
               source_record_id=medcase_id, mc_code=source['mc_code'], source_mc_code=source['mc_code'],
               created_at=now)
    require_source_quiescent(conn, job)
    execute(conn, """INSERT INTO medcase_auto_read_jobs
        (job_id,submission_id,actor_id,ext_user_id,platform_owner_id,inst_id,api_url,kind,mc_code,
         source_record_id,source_mc_code,source_identity_verified,is_batch,status,created_at,updated_at)
        VALUES(%s,%s,%s,%s,%s,%s,'','manual',%s,%s,%s,true,%s,'queued',%s,%s)""",
        (job_id, job_id, user.user_id, account['external_id'] or '', account['owner'], source['instid'],
         source['mc_code'] or '', medcase_id, source['mc_code'], is_batch, now, now))
    return job_view(owned_job(conn, job_id, user.user_id)), False


def owned_job(conn, job_id, user_id, *, lock=False):
    row = fetch_one(conn, 'SELECT * FROM medcase_auto_read_jobs WHERE job_id=%s AND actor_id=%s' + (' FOR UPDATE' if lock else ''), (job_id, user_id))
    if not row:
        raise HTTPException(404, 'AUTO_READ_JOB_NOT_FOUND')
    return row


def job_view(job):
    return {**{k: job[k] for k in ('job_id', 'kind', 'mc_code', 'remote_task_id', 'status', 'error_code',
                                   'version_id', 'encounter_id', 'updated_at')},
            'can_retry': bool(job['source_record_id'] and job['status'] in {'failed', 'needs_manual'}
                              and job['error_code'] not in {'AUTO_READ_VERSION_VOIDED', 'AUTO_READ_SOURCE_UNCERTAIN',
                                                           'AUTO_READ_SOURCE_IDENTITY_UNKNOWN'})}


def query_jobs(conn, user_id, task_ids, kind):
    rows = fetch_all(conn, """SELECT * FROM medcase_auto_read_jobs WHERE actor_id=%s AND kind=%s
        AND (remote_task_id=ANY(%s) OR (remote_task_id IS NULL AND status IN ('needs_manual','submission_unknown')))
        ORDER BY created_at DESC LIMIT 200""", (user_id, kind, task_ids))
    return {'enabled': enabled(), 'items': [job_view(row) for row in rows]}


async def request_remote(client, job, path, *, method='GET'):
    from app.api.v1.medcase_import import remote_headers
    response = await client.request(method, job['api_url'] + '/aimcapi' + path,
        headers=remote_headers(job['ext_user_id'], job['inst_id']))
    response.raise_for_status()
    value = response.json()
    if not isinstance(value, dict) or value.get('success') is False:
        raise ValueError('REMOTE_CONTRACT_INVALID')
    return value


def require_task_context(task, job):
    data = task.get('task_data')
    context = data.get('category_context') if isinstance(data, dict) else None
    if (task.get('task_type') != 'import_medical_record_online' or not isinstance(context, dict)
            or context.get('auto_read_submission_id') != job['submission_id']
            or context.get('user_id') != job['platform_owner_id']
            or context.get('ext_user_id') != job['ext_user_id'] or context.get('inst_id') != job['inst_id']
            or context.get('kind') != job['kind'] or data.get('mc_code') != job['mc_code']):
        raise ValueError('REMOTE_TASK_CONTEXT_MISMATCH')


async def remote_state(client, job):
    if job['kind'] == 'inpatient':
        if not job['batch_id'] or not job['remote_task_id']:
            raise ValueError('SUBMISSION_UNKNOWN')
        batch = await request_remote(client, job, '/medical-record-import/batch/' + quote(job['batch_id'], safe=''))
        items = batch.get('items')
        if not isinstance(items, list):
            raise ValueError('REMOTE_CONTRACT_INVALID')
        matches = [i for i in items if isinstance(i, dict) and i.get('task_id') == job['remote_task_id'] and i.get('mc_code') == job['mc_code']]
        if len(matches) != 1:
            raise ValueError('REMOTE_TASK_CONTEXT_MISMATCH')
        item = matches[0]
        state = item.get('status')
        if state not in {'pending', 'running', 'success', 'failed'}:
            raise ValueError('REMOTE_CONTRACT_INVALID')
        return state, item.get('mcid'), item['mc_code'], job['remote_task_id'], job['discovery_page']
    if job['remote_task_id']:
        task = await request_remote(client, job, '/tasks/taskInfo?task_id=' + quote(job['remote_task_id'], safe='') + '&include_logs=false')
        require_task_context(task, job)
        tasks = [task]
        page = job['discovery_page']
    else:
        # Lists omit task_data. Fetch only candidates' detail, then require our
        # persisted submission nonce. Paging is resumable and ignores clock shifts.
        tasks = []
        page = job['discovery_page']
        listing = await request_remote(client, job, f'/tasks?scope=mine&page={page}&page_size=100')
        if not isinstance(listing.get('tasks'), list) or not isinstance(listing.get('total'), int):
            raise ValueError('REMOTE_CONTRACT_INVALID')
        for item in listing['tasks']:
            if (not isinstance(item, dict) or not isinstance(item.get('id'), str) or
                    item.get('task_type') != 'import_medical_record_online' or item.get('task_entity_key') != 'sdent-' + job['mc_code']):
                continue
            task = await request_remote(client, job, '/tasks/taskInfo?task_id=' + quote(item['id'], safe='') + '&include_logs=false')
            try:
                require_task_context(task, job)
            except ValueError:
                continue
            tasks.append(task)
        page = page + 1 if page * 100 < listing['total'] else 1
    if not tasks:
        return 'pending', None, None, None, page
    if len(tasks) != 1:
        raise ValueError('REMOTE_TASK_CONTEXT_MISMATCH')
    task = tasks[0]
    states = {0: 'pending', 1: 'running', 2: 'running', 3: 'cancelled', 4: 'failed', 5: 'success'}
    if type(task.get('status')) is not int or task['status'] not in states:
        raise ValueError('REMOTE_CONTRACT_INVALID')
    result = task.get('result') or {}
    if not isinstance(result, dict) or not isinstance(task.get('id'), str):
        raise ValueError('REMOTE_CONTRACT_INVALID')
    if job['remote_task_id'] and task['id'] != job['remote_task_id']:
        raise ValueError('REMOTE_TASK_CONTEXT_MISMATCH')
    return states[task['status']], result.get('mcid'), result.get('mc_code'), task['id'], page


def save_remote_state(conn, job, state, mcid, source_code, task_id, page):
    status = {'success': 'queued', 'failed': 'import_failed', 'cancelled': 'cancelled'}.get(state, 'waiting_remote')
    if not task_id and job['status'] == 'submission_unknown':
        status = 'submission_unknown'
    if state == 'success' and (not isinstance(mcid, str) or not mcid or len(mcid) > 40
                               or not isinstance(source_code, str) or not source_code):
        status = 'needs_manual'
    error = {'needs_manual': 'REMOTE_RESULT_MCID_MISSING', 'import_failed': 'REMOTE_IMPORT_FAILED',
             'submission_unknown': 'SUBMISSION_UNKNOWN'}.get(status)
    execute(conn, """UPDATE medcase_auto_read_jobs SET status=%s,remote_status=%s,source_record_id=%s,source_mc_code=%s,
        source_identity_verified=%s,
        remote_task_id=COALESCE(%s,remote_task_id),discovery_page=%s,error_code=%s,next_attempt_at=%s,
        attempts=0,updated_at=%s WHERE job_id=%s AND status=ANY(%s) AND updated_at=%s""",
        (status, state, mcid if status == 'queued' else None, source_code if status == 'queued' else None, status == 'queued',
         task_id, page, error, time.time() + 10, utc_now_iso(), job['job_id'], list(REMOTE_STATES), job['updated_at']))


def prepare_dispatch(conn):
    now = time.time()
    automatic = enabled()
    expired = fetch_all(conn, """SELECT * FROM medcase_auto_read_jobs WHERE status='running'
        AND (lease_token IS NULL OR lease_until<=%s) AND (kind='manual' OR %s) ORDER BY created_at,job_id LIMIT 30
        FOR UPDATE SKIP LOCKED""", (now, automatic))
    for job in expired:
        recover_interrupted(conn, job, now)
    execute(conn, """UPDATE medcase_auto_read_jobs SET status=CASE WHEN kind='inpatient' THEN 'needs_manual'
        ELSE 'submission_unknown' END,error_code='SUBMISSION_UNKNOWN' WHERE status='submitting'
        AND created_at<%s AND (kind='manual' OR %s)""", (datetime.fromtimestamp(now - 90, timezone.utc).isoformat(), automatic))
    execute(conn, """UPDATE medcase_auto_read_jobs SET status='queued' WHERE status='waiting_source' AND next_attempt_at<=%s
        AND (kind='manual' OR %s)""", (now, automatic))
    execute(conn, """UPDATE medcase_auto_read_jobs j SET status='processing',error_code=NULL,next_attempt_at=0,
        progress_at=%s,progress_signature=NULL,updated_at=%s
        FROM encounter_versions v,encounter_identity_confirmations c
        WHERE j.status='needs_manual' AND v.version_id=j.version_id AND c.version_id=v.version_id
        AND v.uploaded_by=j.actor_id AND v.encounter_id IS NOT NULL AND v.status='active'
        AND c.confirmed_by=j.actor_id AND c.confirmed_at>j.updated_at
        AND c.confirmation_id IS DISTINCT FROM j.manual_confirmation_id
        AND COALESCE(c.match_result_json::jsonb->>'automatic','false')<>'true'
        AND COALESCE(j.error_code,'') NOT IN ('AUTO_READ_VERSION_VOIDED','AUTO_READ_SOURCE_UNCERTAIN','AUTO_READ_SOURCE_IDENTITY_UNKNOWN')
        AND (j.kind='manual' OR %s)""", (now, utc_now_iso(), automatic))
    rows = fetch_all(conn, """SELECT * FROM medcase_auto_read_jobs WHERE status IN
        ('waiting_remote','submission_unknown','processing') AND next_attempt_at<=%s AND (kind='manual' OR %s)
        ORDER BY next_attempt_at,created_at LIMIT 12""", (now, automatic))
    conn.commit()
    return rows


def recover_interrupted(conn, job, now):
    """Reconcile committed work before spending an interruption retry."""
    operation = fetch_one(conn, """SELECT operation_id,version_id FROM patient_record_snapshot_imports
        WHERE actor_id=%s AND idempotency_key=%s AND version_id IS NOT NULL""",
        (job['actor_id'], 'auto-read:' + job['job_id']))
    version_id = job['version_id'] or (operation['version_id'] if operation else None)
    confirmed = fetch_one(conn, """SELECT v.encounter_id FROM encounter_versions v
        JOIN encounter_identity_confirmations c ON c.version_id=v.version_id
        WHERE v.version_id=%s AND v.uploaded_by=%s AND v.status='active' AND v.encounter_id IS NOT NULL
        AND v.source_kind='mda_medcase' AND v.source_metadata_json->'source'->>'inst_id'=%s
        AND v.source_metadata_json->'source'->>'source_record_key'=%s LIMIT 1""",
        (version_id, job['actor_id'], job['inst_id'], job['source_record_id'])) if version_id else None
    interruptions = job['interruption_count'] + 1
    status = 'processing' if confirmed else 'failed' if interruptions >= 3 else 'queued'
    error = None if confirmed else 'AUTO_READ_INTERRUPTED_EXHAUSTED' if interruptions >= 3 else 'AUTO_READ_INTERRUPTED'
    execute(conn, """UPDATE medcase_auto_read_jobs SET status=%s,error_code=%s,lease_token=NULL,lease_until=0,
        interruption_count=%s,version_id=%s,operation_id=COALESCE(operation_id,%s),
        encounter_id=COALESCE(%s,encounter_id),next_attempt_at=0,updated_at=%s
        WHERE job_id=%s AND status='running' AND (lease_token IS NULL OR lease_until<=%s)""",
        (status, error, interruptions, version_id, operation['operation_id'] if operation else None,
         confirmed['encounter_id'] if confirmed else None, utc_now_iso(), job['job_id'], now))


def record_poll_failure(conn, job, error, *, terminal=False):
    execute(conn, """UPDATE medcase_auto_read_jobs SET status=CASE WHEN %s THEN 'needs_manual' ELSE status END,
        manual_confirmation_id=CASE WHEN %s THEN (SELECT confirmation_id FROM encounter_identity_confirmations
            WHERE version_id=medcase_auto_read_jobs.version_id ORDER BY confirmed_at DESC,confirmation_id DESC LIMIT 1)
            ELSE manual_confirmation_id END,
        error_code=%s,attempts=attempts+1,next_attempt_at=%s,updated_at=%s WHERE job_id=%s AND status=%s AND updated_at=%s""",
        (terminal, terminal, error, time.time() + min(300, 10 * 2 ** min(job['attempts'], 5)), utc_now_iso(), job['job_id'], job['status'], job['updated_at']))
    conn.commit()


def check_processing(conn, job):
    from app.services.patient_record_access import version as load_version
    from app.services import patient_record_versions as versions
    from app.services.patient_record_facts_storage import schedule_version
    job = fetch_one(conn, "SELECT * FROM medcase_auto_read_jobs WHERE job_id=%s AND status='processing' FOR UPDATE",
                    (job['job_id'],))
    if not job:
        return
    user = actor(conn, job)
    row = load_version(conn, job['version_id'], user)
    if row['status'] != 'active':
        raise HTTPException(409, 'AUTO_READ_VERSION_VOIDED')
    if not row['encounter_id']:
        raise HTTPException(409, 'AUTO_READ_CONFIRMATION_MISSING')
    # Recover explicit manual confirmation too, without making another encounter.
    view = versions.list_processing_view(conn, row)
    generation = fetch_one(conn, """SELECT status FROM encounter_fact_generations WHERE version_id=%s
        AND parse_run_id=%s AND status<>'superseded' ORDER BY created_at DESC,generation_id DESC LIMIT 1""",
        (row['version_id'], row['parse_run_id']))
    status, error = 'processing', None
    if view['recognition'].get('is_readable') and view['classification'].get('run_ready'):
        status = 'succeeded'
    elif (view['recognition']['status'] == 'failed' or view['directory']['status'] == 'failed'
          or view['classification']['status'] == 'failed' or (generation and generation['status'] == 'failed')):
        status, error = 'failed', 'AUTO_READ_PROCESSING_FAILED'
    elif view['recognition']['status'] == 'success' and not generation:
        schedule_version(conn, row['version_id'])
    now = time.time()
    progress_at, signature = job['progress_at'], job['progress_signature']
    if status == 'processing':
        signature, runnable = processing_activity(conn, row, view['recognition']['status'], now)
        if not progress_at or signature != job['progress_signature']:
            progress_at = now
        if not runnable and now - progress_at >= PROCESSING_STALL_SECONDS:
            status, error = 'failed', 'AUTO_READ_PROCESSING_STALLED'
    execute(conn, """UPDATE medcase_auto_read_jobs SET status=%s,error_code=%s,encounter_id=%s,
        progress_at=%s,progress_signature=%s,next_attempt_at=%s,updated_at=%s
        WHERE job_id=%s AND status='processing'""",
        (status, error, versions.resolve(conn, row['encounter_id']), progress_at, signature, now + 10,
         utc_now_iso(), job['job_id']))
    conn.commit()


def processing_activity(conn, version, parse_status, now):
    """HIS parsing publishes the directory in the snapshot worker transaction."""
    from app.services.patient_record_snapshots import MAX_ATTEMPTS

    snapshots = fetch_all(conn, """SELECT operation_id,status,attempts,lease_token,lease_until
        FROM patient_record_snapshot_imports WHERE version_id=%s AND status IN ('queued','running')
        ORDER BY operation_id""", (version['version_id'],))
    generations = fetch_all(conn, """SELECT g.generation_id,g.status,g.attempts,g.lease_token,g.lease_until,
        (SELECT count(*) FROM encounter_fact_work_items w WHERE w.generation_id=g.generation_id
            AND w.status IN ('complete','failed')) AS finished
        FROM encounter_fact_generations g WHERE g.version_id=%s AND g.parse_run_id=%s
        AND g.status<>'superseded' ORDER BY g.generation_id""", (version['version_id'], version['parse_run_id']))
    # Checkpoints only. Renewing leases or polling the same rows never extends
    # the deadline. Queued rows and reclaimable running rows can still advance.
    checkpoint = (
        parse_status,
        [(row['operation_id'], row['status']) for row in snapshots],
        [(row['generation_id'], row['status'], row['finished']) for row in generations],
    )
    signature = hashlib.sha256(json.dumps(checkpoint).encode()).hexdigest()

    def running(row):
        return row['status'] == 'running' and row['lease_token'] and row['lease_until'] > now

    runnable = any(running(row) or row['attempts'] < MAX_ATTEMPTS for row in snapshots) or any(
        row['status'] == 'pending' or running(row) or (row['status'] == 'running' and row['attempts'] < 3)
        for row in generations
    )
    return signature, runnable


async def poll_one(client, job):
    try:
        with get_conn() as conn:
            actor(conn, job)
        if job['status'] == 'processing':
            await asyncio.to_thread(processing_one, job)
            return
        state, mcid, source_code, task_id, page = await asyncio.wait_for(remote_state(client, job), REMOTE_CHECK_SECONDS)
        with get_conn() as conn:
            save_remote_state(conn, job, state, mcid, source_code, task_id, page)
            conn.commit()
    except HTTPException as exc:
        with get_conn() as conn:
            record_poll_failure(conn, job, str(exc.detail), terminal=True)
    except ValueError:
        with get_conn() as conn:
            record_poll_failure(conn, job, 'REMOTE_CONTRACT_INVALID', terminal=True)
    except Exception:
        logger.warning('MEDCASE_AUTO_READ_POLL_DEFERRED job=%s', job['job_id'])
        with get_conn() as conn:
            record_poll_failure(conn, job, 'AUTO_READ_PROCESSING_DEFERRED' if job['status'] == 'processing' else 'REMOTE_UNAVAILABLE')


def processing_one(job):
    with get_conn() as conn:
        check_processing(conn, job)


async def dispatch_auto_reads(ctx):
    def pending():
        with get_conn() as conn:
            return prepare_dispatch(conn)
    rows = await asyncio.to_thread(pending)
    # Bound request fanout; a slow remote must not block parse workers indefinitely.
    sem = asyncio.Semaphore(3)
    async with httpx.AsyncClient(timeout=REMOTE_CHECK_SECONDS) as client:
        async def poll(job):
            async with sem:
                await poll_one(client, job)
        await asyncio.gather(*(poll(job) for job in rows))
    with get_conn() as conn:
        queued = fetch_all(conn, """SELECT job_id FROM medcase_auto_read_jobs WHERE status='queued'
            AND NOT is_batch AND next_attempt_at<=%s AND (kind='manual' OR %s)
            ORDER BY created_at,job_id LIMIT 30""", (time.time(), enabled()))
        batch = fetch_one(conn, """SELECT 1 FROM medcase_auto_read_jobs WHERE status='queued' AND is_batch
            AND kind='manual' AND next_attempt_at<=%s LIMIT 1""", (time.time(),))
    for row in queued:
        await ctx['redis'].enqueue_job('run_auto_read', row['job_id'], _queue_name='arq:patient_record_parse',
                                      _job_id='auto-read:' + row['job_id'])
    if batch:
        await ctx['redis'].enqueue_job('run_auto_read_batch', _queue_name='arq:patient_record_parse',
                                      _job_id=BATCH_DISPATCH_ID)


def require_source_quiescent(conn, job):
    # This query establishes the same repeatable-read view used to freeze source
    # rows. A new platform submission registers before any mirror writes.
    scope = (job['actor_id'], job['inst_id'], [job['mc_code'], job['source_mc_code']], job['job_id'])
    pending = fetch_one(conn, """SELECT 1 AS pending FROM medcase_auto_read_jobs WHERE actor_id=%s
        AND inst_id=%s AND mc_code=ANY(%s) AND job_id<>%s AND status=ANY(%s) LIMIT 1""",
        (*scope, list(ACTIVE_SOURCE_STATES)))
    if pending:
        raise HTTPException(425, 'AUTO_READ_SOURCE_NOT_READY')
    newer = fetch_one(conn, """SELECT remote_status,status,error_code FROM medcase_auto_read_jobs WHERE actor_id=%s
        AND inst_id=%s AND mc_code=ANY(%s) AND job_id<>%s AND kind<>'manual'
        AND (created_at>%s OR %s)
        AND (remote_task_id IS NOT NULL OR error_code='SUBMISSION_UNKNOWN')
        ORDER BY created_at DESC LIMIT 1""", (*scope, job['created_at'], job['kind'] == 'manual'))
    if newer and (newer['remote_status'] in {'failed', 'cancelled'} or (newer['status'] == 'needs_manual' and
            newer['error_code'] in {'SUBMISSION_UNKNOWN', 'REMOTE_CONTRACT_INVALID'})):
        # A later failed import may already have altered mirror rows. The older
        # success receipt no longer proves those rows came from a completed sync.
        raise HTTPException(409, 'AUTO_READ_SOURCE_UNCERTAIN')


def freeze_local_source(conn, job):
    from app.services import patient_record_snapshots as snapshots
    key = 'auto-read:' + job['job_id']
    operation = fetch_one(conn, """SELECT operation_id,version_id FROM patient_record_snapshot_imports
        WHERE actor_id=%s AND idempotency_key=%s AND version_id IS NOT NULL""", (job['actor_id'], key))
    if operation:
        return operation  # Recover a committed immutable snapshot, never reread it.
    if not job['source_identity_verified']:
        raise HTTPException(409, 'AUTO_READ_SOURCE_IDENTITY_UNKNOWN')
    return snapshots.import_snapshot(conn, job['actor_id'], job['source_record_id'], key,
        expected_source=(job['inst_id'], job['source_mc_code']),
        before_read=lambda read_conn: require_source_quiescent(read_conn, job),
        require_recoverable_reuse=True)


def run_auto_read_sync(job_id):
    from app.services.medcase_auto_read_identity import confirm_snapshot
    with get_conn() as conn:
        token = uuid.uuid4().hex
        candidate = fetch_one(conn, """SELECT actor_id,inst_id,source_record_id FROM medcase_auto_read_jobs
            WHERE job_id=%s AND status='queued' AND (kind='manual' OR %s)""", (job_id, enabled()))
        if not candidate:
            return
        source_lock(conn, candidate['actor_id'], candidate['inst_id'], candidate['source_record_id'])
        job = fetch_one(conn, """UPDATE medcase_auto_read_jobs SET status='running',lease_token=%s,
            lease_until=%s,attempts=attempts+1,updated_at=%s WHERE job_id=%s AND status='queued'
            AND NOT EXISTS (SELECT 1 FROM medcase_auto_read_jobs peer WHERE peer.actor_id=medcase_auto_read_jobs.actor_id
                AND peer.inst_id=medcase_auto_read_jobs.inst_id AND peer.source_record_id=medcase_auto_read_jobs.source_record_id
                AND peer.job_id<>medcase_auto_read_jobs.job_id AND peer.status='running') RETURNING *""",
            (token, time.time() + LEASE_SECONDS, utc_now_iso(), job_id))
        conn.commit()
        if not job:
            return
        try:
            user = actor(conn, job)
            if not job['version_id']:
                operation = freeze_local_source(conn, job)
                execute(conn, """UPDATE medcase_auto_read_jobs SET operation_id=%s,version_id=%s
                    WHERE job_id=%s AND status='running' AND lease_token=%s""", (operation['operation_id'], operation['version_id'], job_id, token))
                conn.commit()
            job = fetch_one(conn, """SELECT * FROM medcase_auto_read_jobs WHERE job_id=%s AND status='running'
                AND lease_token=%s AND lease_until>%s FOR UPDATE""", (job_id, token, time.time()))
            if not job:
                return
            resume_failed_version(conn, job, user.user_id)
            # Fence confirmation and its receipt in the same transaction. Import
            # owns commits, so never wrap snapshot creation in this transaction.
            eid = confirm_snapshot(conn, job, user)
            execute(conn, """UPDATE medcase_auto_read_jobs SET status='processing',encounter_id=%s,
                lease_token=NULL,error_code=NULL,next_attempt_at=0,progress_at=%s,progress_signature=NULL,
                updated_at=%s WHERE job_id=%s""", (eid, time.time(), utc_now_iso(), job_id))
            conn.commit()
        except Exception as exc:
            conn.rollback()
            error = str(exc.detail) if isinstance(exc, HTTPException) else 'AUTO_READ_FAILED'
            waiting = isinstance(exc, HTTPException) and (exc.status_code == 425 or error == 'HIS_SOURCE_NOT_FOUND')
            status = ('waiting_source' if waiting and job['attempts'] < 20 else 'failed') if waiting else (
                'needs_manual' if isinstance(exc, HTTPException) else 'queued' if job['attempts'] < 3 else 'failed')
            execute(conn, """UPDATE medcase_auto_read_jobs SET status=%s,error_code=%s,lease_token=NULL,
                manual_confirmation_id=(SELECT confirmation_id FROM encounter_identity_confirmations
                    WHERE version_id=medcase_auto_read_jobs.version_id ORDER BY confirmed_at DESC,confirmation_id DESC LIMIT 1),
                next_attempt_at=%s,updated_at=%s WHERE job_id=%s AND status='running' AND lease_token=%s""",
                (status, error, time.time() + 30, utc_now_iso(), job_id, token))
            conn.commit()
            logger.warning('MEDCASE_AUTO_READ_DEFERRED job=%s code=%s', job_id, error)


async def run_auto_read(ctx, job_id):
    from app.services.patient_record_job_process import run_child
    await run_child(run_auto_read_sync, (job_id,), seconds=ctx.get('record_job_seconds', 900))


async def run_auto_read_batch(ctx):
    # One fixed arq delivery occupies the unchanged max_jobs=1 worker while two
    # independent child processes run. Durable rows remain the recovery owner.
    with get_conn() as conn:
        rows = fetch_all(conn, """SELECT job_id FROM medcase_auto_read_jobs WHERE status='queued'
            AND is_batch AND kind='manual' AND next_attempt_at<=%s ORDER BY created_at,job_id LIMIT 2""",
            (time.time(),))
    results = await asyncio.gather(*(run_auto_read(ctx, row['job_id']) for row in rows), return_exceptions=True)
    for row, result in zip(rows, results):
        if isinstance(result, BaseException):
            logger.warning('MEDCASE_AUTO_READ_BATCH_CHILD_INTERRUPTED job=%s', row['job_id'])


def resume_failed_version(conn, job, user_id):
    if job['version_id']:
        from app.services import patient_record_snapshots as snapshots
        from app.services.patient_record_facts_storage import facts_enabled, organize_narrative
        op = fetch_one(conn, """SELECT operation_id FROM patient_record_snapshot_imports
            WHERE version_id=%s AND actor_id=%s AND status='failed' ORDER BY started_at LIMIT 1""", (job['version_id'], user_id))
        if op:
            snapshots.retry_snapshot(conn, op['operation_id'], user_id)
        else:
            version = fetch_one(conn, 'SELECT * FROM encounter_versions WHERE version_id=%s FOR UPDATE', (job['version_id'],))
            if version['status'] != 'active':
                raise HTTPException(409, 'AUTO_READ_VERSION_VOIDED')
            failed = fetch_one(conn, "SELECT 1 FROM encounter_fact_generations WHERE version_id=%s AND status='failed' LIMIT 1", (job['version_id'],))
            if failed and facts_enabled():
                organize_narrative(conn, version)


def retry_read(conn, job_id, user_id):
    job = owned_job(conn, job_id, user_id, lock=True)
    if job['kind'] != 'manual' and not enabled():
        raise HTTPException(409, 'AUTO_READ_DISABLED')
    actor(conn, job)
    if not job_view(job)['can_retry']:
        raise HTTPException(409, 'AUTO_READ_RETRY_NOT_AVAILABLE')
    resume_failed_version(conn, job, user_id)
    execute(conn, """UPDATE medcase_auto_read_jobs SET status='queued',attempts=0,interruption_count=0,error_code=NULL,
        lease_token=NULL,next_attempt_at=0,progress_at=0,progress_signature=NULL,updated_at=%s WHERE job_id=%s""",
        (utc_now_iso(), job_id))
    return job_view(owned_job(conn, job_id, user_id))
