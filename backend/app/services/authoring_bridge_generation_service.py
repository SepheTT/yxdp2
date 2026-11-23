"""Run a saved bridge confirmation on the existing worker.

The draft is the outbox and the formal PG version is the completion receipt.
Redis dispatch can be lost or replayed without changing either identity.
"""
from __future__ import annotations

import asyncio
import logging
from uuid import uuid4

from psycopg.errors import LockNotAvailable
from psycopg.types.json import Jsonb

from app.core.database import execute, fetch_all, fetch_one, get_conn
from app.services import authoring_form_compile_service as compiler
from app.services import authoring_form_service as forms
from app.services import authoring_runtime_bridge as bridge
from app.services.general_authoring_draft_store import DraftConflict
from app.services.general_authoring_session_service import AuthoringError
from app.services.runtime_capability_catalog_service import public_capability_blocking

logger = logging.getLogger(__name__)
ACTIVE = ('queued', 'running')


def _load(conn, draft_id, *, user_id, lock=False):
    row = fetch_one(conn, """SELECT owner_user_id, revision, state,
            form_json #>> '{authoring_questions,schema_version}' AS question_schema,
            generation_json #> '{runtime_bridge,revision}' AS bridge_revision,
            generation_json #> '{runtime_bridge,source_revision}' AS confirmed_revision,
            generation_json #>> '{runtime_bridge,confirmation,target,mode}' AS target_mode,
            generation_json #>> '{runtime_bridge,checkpoint_hash}' AS checkpoint_hash,
            generation_json #>> '{runtime_bridge,confirmation_hash}' AS confirmation_hash,
            generation_json -> 'bridge_generation_job' AS job
        FROM authoring_form_drafts WHERE form_draft_id=%s AND owner_user_id=%s"""
        + (' FOR UPDATE' if lock else ''), (draft_id, user_id))
    if row is None:
        raise forms.AuthoringFormError('form_not_found', 404)
    if row['question_schema'] != 'authoring_questions/v3' or row['state'] == 'archived':
        bridge.fail('bridge_checkpoint_required', '请先保存完整草稿，再生成版本。')
    return row


def _same_input(row, job):
    return (row['revision'] == job['source_revision']
        and row['checkpoint_hash'] == job['checkpoint_hash']
        and row['confirmation_hash'] == job['confirmation_hash'])


def _completed(conn, row, draft_id, *, user_id, is_admin):
    if not row['confirmation_hash'] or not row['checkpoint_hash']:
        return None
    # Project only apply anchors. A finished version can exist even if the
    # final draft update or the worker's acknowledgement never landed.
    job = row['job']
    generation_key = job.get('generation_key') if job and _same_input(row, job) else None
    generations = fetch_all(conn, """SELECT g->>'session_id' AS session_id,
            g->'base' AS base, g->'notices' AS notices
        FROM authoring_form_drafts d,
             jsonb_array_elements(d.generation_json -> 'generations') WITH ORDINALITY AS item(g, ord)
        WHERE d.form_draft_id=%s AND d.owner_user_id=%s AND g->>'bridge_version'=%s
          AND g->'started'='true'::jsonb
          AND (g->'source_revision'=to_jsonb(%s::int) OR %s::bool OR g->>'generation_key'=%s)
          AND g->>'checkpoint_hash'=%s AND g->>'confirmation_hash'=%s
        ORDER BY ord DESC""", (draft_id, user_id, bridge.VERSION, row['revision'],
        row['revision'] == row['confirmed_revision'], generation_key,
        row['checkpoint_hash'], row['confirmation_hash']))
    for generation in generations:
        result = compiler._result(conn, generation, user_id=user_id, is_admin=is_admin)
        if result:
            return dict(status='succeeded', source_revision=row['revision'], apply_result=bridge.trial_result(result, conn=conn))
    return None


def _project(conn, row, draft_id, *, user_id, is_admin):
    result = _completed(conn, row, draft_id, user_id=user_id, is_admin=is_admin)
    if result:
        return result
    job = row['job']
    if not job or not _same_input(row, job):
        return None
    if job['status'] == 'succeeded':
        return dict(status='failed', source_revision=job['source_revision'], error_code='bridge_version_unavailable')
    return {key: job[key] for key in ('status', 'source_revision', 'phase', 'error_code') if key in job}


def get_generation(conn, *, form_draft_id, user_id, is_admin=False):
    row = _load(conn, form_draft_id, user_id=user_id)
    return _project(conn, row, form_draft_id, user_id=user_id, is_admin=is_admin)


def _check_revision(row, expected_revision, expected_bridge_revision):
    if row['revision'] != expected_revision or row['bridge_revision'] != expected_bridge_revision:
        bridge.fail('bridge_revision_conflict', '检查要求或选择已经修改，请重新查看。')
    job = row['job']
    if job and job['status'] in ACTIVE and not _same_input(row, job):
        bridge.fail('bridge_other_generation_pending', '旧选择仍在处理中，请稍后再生成新版。')


def start_generation(conn, *, form_draft_id, expected_revision, expected_bridge_revision, user_id, is_admin=False):
    # The status fast path never waits for preparation's draft lock.
    row = _load(conn, form_draft_id, user_id=user_id)
    _check_revision(row, expected_revision, expected_bridge_revision)
    current = _project(conn, row, form_draft_id, user_id=user_id, is_admin=is_admin)
    if current and (current['status'] != 'failed' or current.get('error_code') == 'bridge_version_unavailable'):
        return current

    execute(conn, "SET LOCAL lock_timeout='1000ms'")
    try:
        row = _load(conn, form_draft_id, user_id=user_id, lock=True)
    except LockNotAvailable:
        bridge.fail('bridge_revision_conflict', '正在保存检查要求，请稍后重试。')
    _check_revision(row, expected_revision, expected_bridge_revision)
    current = _project(conn, row, form_draft_id, user_id=user_id, is_admin=is_admin)
    if current and current['status'] != 'failed':
        return current
    if current and current.get('error_code') == 'bridge_version_unavailable':
        return current
    if not row['confirmation_hash'] or not row['checkpoint_hash'] or row['target_mode'] != 'author_scope':
        bridge.fail('bridge_confirmation_required', '请先保存这一版的选择，再生成。')
    job = dict(job_id=uuid4().hex, status='queued', source_revision=row['revision'],
        checkpoint_hash=row['checkpoint_hash'], confirmation_hash=row['confirmation_hash'])
    execute(conn, """UPDATE authoring_form_drafts SET updated_at=now(),
        generation_json=jsonb_set(generation_json, '{bridge_generation_job}', %s)
        WHERE form_draft_id=%s AND owner_user_id=%s""", (Jsonb(job), form_draft_id, user_id))
    return dict(status='queued', source_revision=row['revision'])


def pending_jobs():
    with get_conn() as conn:
        return fetch_all(conn, """SELECT form_draft_id, owner_user_id,
                generation_json #>> '{bridge_generation_job,job_id}' AS job_id
            FROM authoring_form_drafts
            WHERE generation_json #>> '{bridge_generation_job,status}' IN ('queued', 'running')
            ORDER BY updated_at LIMIT 100""")


async def dispatch_authoring_bridge_generations(ctx):
    for row in await asyncio.to_thread(pending_jobs):
        await ctx['redis'].enqueue_job('run_authoring_bridge_generation', str(row['form_draft_id']),
            row['job_id'], row['owner_user_id'], _job_id='authoring-bridge:' + row['job_id'])


async def run_authoring_bridge_generation(ctx, draft_id, job_id, user_id):
    await asyncio.to_thread(execute_job, draft_id, job_id, user_id)


def _phase(conn, draft_id, job, *, status, **details):
    changed = fetch_one(conn, """UPDATE authoring_form_drafts SET updated_at=now(),
        generation_json=jsonb_set(generation_json, '{bridge_generation_job}', %s)
        WHERE form_draft_id=%s AND generation_json #>> '{bridge_generation_job,job_id}'=%s
        RETURNING 1""", (Jsonb({**job, 'status': status, **details}), draft_id, job['job_id']))
    conn.commit()
    return bool(changed)


def execute_job(draft_id, job_id, user_id):
    with get_conn() as conn:
        # The existing prepare/apply owners commit internally. Keep a session
        # lock across those commits without making status reads wait on PG.
        lock = 'authoring-bridge:' + draft_id
        if not fetch_one(conn, 'SELECT pg_try_advisory_lock(hashtextextended(%s,0)) AS held', (lock,))['held']:
            return
        try:
            _execute_owned(conn, draft_id, job_id, user_id)
        finally:
            if not conn.closed:
                conn.rollback()
                execute(conn, 'SELECT pg_advisory_unlock(hashtextextended(%s,0))', (lock,))
                conn.commit()


def _execute_owned(conn, draft_id, job_id, user_id):
    row = fetch_one(conn, """SELECT d.generation_json -> 'bridge_generation_job' AS job,
            u.role, u.is_active FROM authoring_form_drafts d LEFT JOIN users u ON u.user_id=d.owner_user_id
        WHERE d.form_draft_id=%s AND d.owner_user_id=%s""", (draft_id, user_id))
    job = row and row['job']
    if not job or job['job_id'] != job_id or job['status'] not in ACTIVE:
        return
    if row['is_active'] is not True or row['role'] not in ('admin', 'member'):
        _phase(conn, draft_id, job, status='failed', error_code='bridge_actor_inactive')
        return
    is_admin = row['role'] == 'admin'
    try:
        draft = _load(conn, draft_id, user_id=user_id)
        if _same_input(draft, job) and _completed(conn, draft, draft_id, user_id=user_id, is_admin=is_admin):
            _phase(conn, draft_id, job, status='succeeded')
            return
        if not _phase(conn, draft_id, job, status='running', phase='preparing'):
            return
        draft = _load(conn, draft_id, user_id=user_id, lock=True)
        if not _same_input(draft, job):
            bridge.fail('bridge_revision_conflict', '检查要求或选择已经修改，请重新查看。')
        kwargs = dict(form_draft_id=draft_id, expected_revision=job['source_revision'], user_id=user_id, is_admin=is_admin)
        prepared = bridge.prepare_bridge(conn, **kwargs)
        job = {**job, 'generation_key': prepared['generation_key']}
        if not _phase(conn, draft_id, job, status='running', phase='saving'):
            return
        bridge.generate_bridge(conn, **kwargs, prepared_hash=prepared['prepared_hash'], checks_review_hash=prepared['checks_review_hash'])
        _phase(conn, draft_id, job, status='succeeded')
    except Exception as exc:
        conn.rollback()
        draft = _load_for_recovery(conn, draft_id, user_id)
        if draft and _same_input(draft, job) and _completed(conn, draft, draft_id, user_id=user_id, is_admin=is_admin):
            _phase(conn, draft_id, job, status='succeeded')
            return
        if isinstance(exc, DraftConflict) and str(exc) == 'apply_in_progress' and draft and _same_input(draft, job):
            # A replaced worker can leave the existing Redis apply lease behind.
            # Dispatch will replay this same anchor after the lease expires.
            return
        if isinstance(exc, AuthoringError):
            code = exc.reason_code
            if not is_admin and code == 'candidate_invalid':
                blocking = public_capability_blocking(exc.detail)
                if (blocking and set(exc.detail.split('; ')) == set(blocking)
                        and all(reason == 'material_block_unavailable:record.original_pages'
                                or reason.startswith('packet_v2_capability_unavailable:') for reason in blocking)):
                    code = 'capability_admin_trial_only'
            logger.warning('Authoring bridge generation failed (%s)', exc.reason_code)
            _phase(conn, draft_id, job, status='failed', error_code=code, reason_code=exc.reason_code)
            return
        code = exc.code if isinstance(exc, forms.AuthoringFormError) else 'bridge_generation_failed'
        # The exception message and chained causes may contain author or record text.
        logger.exception('Authoring bridge generation failed (type=%s)', type(exc).__name__,
                         exc_info=(Exception, Exception(), exc.__traceback__))
        _phase(conn, draft_id, job, status='failed', error_code=code)


def _load_for_recovery(conn, draft_id, user_id):
    try:
        return _load(conn, draft_id, user_id=user_id)
    except forms.AuthoringFormError:
        return None
